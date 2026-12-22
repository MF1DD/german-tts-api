"""Job-Queue, Hintergrund-Worker, Fortschritt und Persistenz."""

from __future__ import annotations

import json
import logging
import queue
import shutil
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from . import audio, chunking
from .backends import Backend, BackendError
from .config import ModelConfig, Settings

log = logging.getLogger("tts-api.jobs")


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


class JobCanceled(Exception):
    pass


@dataclass
class ChunkState:
    index: int
    chars: int
    text: str
    file: str | None = None
    duration_s: float | None = None
    wer: float | None = None
    attempts: int = 0


@dataclass
class Job:
    id: str
    model: str
    text: str
    options: dict[str, Any]
    model_cfg: ModelConfig | None = None
    status: str = "queued"
    phase: str = "queued"
    created_at: datetime = field(default_factory=_now)
    started_at: datetime | None = None
    finished_at: datetime | None = None
    chunks: list[ChunkState] = field(default_factory=list)
    chunks_total: int = 0
    chunks_done: int = 0
    current_chunk: int | None = None
    percent: float = 0.0
    eta_s: float | None = None
    result: dict[str, Any] | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)
    cancel_requested: bool = False
    started_monotonic: float | None = None

    @property
    def dir(self) -> Path:
        return self._dir

    @dir.setter
    def dir(self, value: Path) -> None:
        self._dir = value

    def progress(self) -> dict[str, Any]:
        return {
            "percent": round(self.percent, 1),
            "chunks_done": self.chunks_done,
            "chunks_total": self.chunks_total,
            "current_chunk": self.current_chunk,
            "eta_seconds": round(self.eta_s, 1) if self.eta_s is not None else None,
        }

    def public(self) -> dict[str, Any]:
        chunks = [
            {
                "index": chunk.index,
                "chars": chunk.chars,
                "duration_seconds": chunk.duration_s,
                "wer": chunk.wer,
                "attempts": chunk.attempts,
                "download_url": (
                    f"/v1/jobs/{self.id}/chunks/{chunk.index}" if chunk.file else None
                ),
            }
            for chunk in self.chunks
        ]
        result = None
        if self.result:
            result = dict(self.result)
            result["download_url"] = f"/v1/jobs/{self.id}/audio"
        return {
            "id": self.id,
            "model": self.model,
            "status": self.status,
            "phase": self.phase,
            "progress": self.progress(),
            "created_at": _iso(self.created_at),
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "options": self.options,
            "text_chars": len(self.text),
            "chunks": chunks,
            "result": result,
            "error": self.error,
            "warnings": self.warnings,
            "status_url": f"/v1/jobs/{self.id}",
            "audio_url": f"/v1/jobs/{self.id}/audio" if self.status == "done" else None,
        }


class JobManager:
    def __init__(self, settings: Settings, backends: dict[str, Backend]) -> None:
        self.settings = settings
        self.backends = backends
        self.output = settings.output_dir
        self.output.mkdir(parents=True, exist_ok=True)
        self._jobs: dict[str, Job] = {}
        self._lock = threading.RLock()
        self._queue: queue.Queue[str] = queue.Queue()
        self._stop = threading.Event()
        self._threads: list[threading.Thread] = []
        self._load_existing()

    # ---------------------------------------------------------------- lifecycle

    def start(self) -> None:
        for index in range(self.settings.workers):
            thread = threading.Thread(
                target=self._worker,
                name=f"tts-worker-{index + 1}",
                daemon=True,
            )
            thread.start()
            self._threads.append(thread)
        if self.settings.job_retention_days > 0:
            thread = threading.Thread(
                target=self._cleanup_loop, name="tts-cleanup", daemon=True
            )
            thread.start()
            self._threads.append(thread)
        log.info(
            "JobManager gestartet (%d Worker, Ausgabe %s)",
            self.settings.workers,
            self.output,
        )

    def stop(self) -> None:
        self._stop.set()
        self._queue.put("")
        for thread in self._threads:
            thread.join(timeout=5)

    # --------------------------------------------------------------------- API

    def submit(
        self,
        cfg: ModelConfig,
        text: str,
        overrides: dict[str, Any],
        reference_text: str | None = None,
        voice_ref: str | None = None,
    ) -> Job:
        options = {
            "voice": overrides.get("voice") or cfg.voice,
            "chunk": cfg.chunk if overrides.get("chunk") is None else bool(overrides["chunk"]),
            "chunk_chars": cfg.chunk_chars
            if overrides.get("chunk_chars") is None
            else int(overrides["chunk_chars"]),
            "concat": cfg.concat if overrides.get("concat") is None else bool(overrides["concat"]),
            "pause_ms": cfg.pause_ms
            if overrides.get("pause_ms") is None
            else int(overrides["pause_ms"]),
            "verify": cfg.verify if overrides.get("verify") is None else bool(overrides["verify"]),
            "verify_threshold": cfg.verify_threshold
            if overrides.get("verify_threshold") is None
            else float(overrides["verify_threshold"]),
            "retries": cfg.retries
            if overrides.get("retries") is None
            else int(overrides["retries"]),
            "max_tokens": cfg.max_tokens
            if overrides.get("max_tokens") is None
            else int(overrides["max_tokens"]),
            "normalize": cfg.normalize
            if overrides.get("normalize") is None
            else bool(overrides["normalize"]),
            "format": (
                (overrides.get("format") or cfg.format).lower()
            ),
            "language": overrides.get("language") or cfg.language,
            "extra": {**cfg.extra, **(overrides.get("extra") or {})},
        }
        if reference_text:
            options["reference_text"] = reference_text
        if voice_ref:
            options["voice_ref"] = voice_ref
        job_id = time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:8]
        job = Job(
            id=job_id,
            model=cfg.slug,
            text=text,
            options=options,
            model_cfg=cfg,
        )
        job.chunks_total = (
            len(chunking.split_text(text, options["chunk_chars"]))
            if options["chunk"]
            else 1
        )
        job.dir = self.output / job_id
        (job.dir / "chunks").mkdir(parents=True, exist_ok=True)
        with self._lock:
            self._jobs[job.id] = job
        self._save(job)
        self._queue.put(job.id)
        log.info("Job %s fuer %s eingereiht (%d Zeichen)", job.id, cfg.slug, len(text))
        return job

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def list(self, status: str | None = None, limit: int = 50) -> list[Job]:
        with self._lock:
            jobs = list(self._jobs.values())
        if status:
            jobs = [job for job in jobs if job.status == status]
        jobs.sort(key=lambda job: job.created_at, reverse=True)
        return jobs[: max(1, min(limit, 500))]

    def counts(self) -> dict[str, int]:
        result = {"queued": 0, "running": 0, "done": 0, "failed": 0, "canceled": 0}
        with self._lock:
            for job in self._jobs.values():
                result[job.status] = result.get(job.status, 0) + 1
        return result

    def cancel(self, job_id: str) -> Job | None:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return None
            if job.status in ("done", "failed", "canceled"):
                return job
            job.cancel_requested = True
            if job.status == "queued":
                job.status = "canceled"
                job.phase = "canceled"
                job.finished_at = _now()
        self._save(job)
        return job

    def delete(self, job_id: str) -> bool:
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            if job.status == "running":
                raise ValueError("Laufender Job kann nicht geloescht werden; erst abbrechen")
            self._jobs.pop(job_id, None)
        shutil.rmtree(job.dir, ignore_errors=True)
        return True

    def wait(self, job_id: str, timeout_s: int) -> Job | None:
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            job = self.get(job_id)
            if job is None:
                return None
            if job.status in ("done", "failed", "canceled"):
                return job
            time.sleep(0.5)
        return self.get(job_id)

    # ---------------------------------------------------------------- worker

    def _worker(self) -> None:
        while not self._stop.is_set():
            try:
                job_id = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if not job_id:
                self._queue.task_done()
                continue
            job = self.get(job_id)
            if job is None or job.status != "queued" or job.cancel_requested:
                self._queue.task_done()
                continue
            try:
                self._run(job)
            except JobCanceled:
                self._mark_canceled(job)
            except Exception as exc:  # noqa: BLE001 - Fehler im Job festhalten
                log.exception("Job %s fehlgeschlagen", job.id)
                self._mark_failed(job, exc)
            finally:
                self._queue.task_done()

    def _run(self, job: Job) -> None:
        cfg = job.model_cfg
        if cfg is None:
            raise RuntimeError(f"Modell {job.model!r} ist nicht mehr konfiguriert")
        backend = self.backends.get(cfg.backend)
        if backend is None:
            raise RuntimeError(f"Backend {cfg.backend!r} ist nicht konfiguriert")

        options = job.options
        job.status = "running"
        job.started_at = _now()
        job.started_monotonic = time.monotonic()
        job.phase = "preparing"
        job.percent = 2.0
        self._save(job)

        max_chars = options["chunk_chars"] if options["chunk"] else 0
        texts = chunking.split_text(job.text, max_chars)
        if not texts:
            raise RuntimeError("Der Text ist leer")
        job.chunks_total = len(texts) if options["chunk"] else 1
        job.chunks = [
            ChunkState(index=index, chars=len(text), text=text)
            for index, text in enumerate(texts, 1)
        ]

        verify = bool(options["verify"])
        asr_url = self.settings.asr_url
        if verify and not asr_url:
            verify = False
            job.warnings.append(
                "ASR-Pruefung angefordert, aber ASR_URL ist leer; Chunks werden ungeprueft verwendet."
            )

        chunk_dir = job.dir / "chunks"
        job.phase = "synthesizing"
        job.percent = 5.0
        self._save(job)
        synth_started = time.monotonic()

        for index, text in enumerate(texts, 1):
            if job.cancel_requested:
                raise JobCanceled()
            job.current_chunk = index
            state = job.chunks[index - 1]
            best_bytes: bytes | None = None
            best_wer: float | None = None
            attempts = (options["retries"] + 1) if verify else 1

            for attempt in range(attempts):
                extra = dict(options["extra"])
                if attempt > 0 and "seed" not in extra:
                    extra["seed"] = 1000 + index * 17 + attempt
                state.attempts = attempt + 1
                data = backend.synth(
                    text=text,
                    model_id=cfg.model_id,
                    voice=options["voice"],
                    max_tokens=options["max_tokens"],
                    extra=extra,
                    timeout_s=cfg.timeout_s,
                    reference_text=options.get("reference_text"),
                    voice_ref=options.get("voice_ref"),
                )
                take = chunk_dir / f"{index:04d}.take{attempt}.wav"
                take.write_bytes(data)

                if not verify:
                    best_bytes = data
                    take.unlink(missing_ok=True)
                    break

                try:
                    transcript = chunking.transcribe(
                        take, asr_url, options["language"], self.settings.asr_timeout_s
                    )
                    wer = chunking.word_error_rate(text, transcript)
                    log.info(
                        "Job %s Chunk %d/%d Versuch %d: WER %.1f%%",
                        job.id, index, len(texts), attempt + 1, wer * 100,
                    )
                except Exception as exc:  # noqa: BLE001 - ASR ist optional
                    job.warnings.append(f"ASR-Pruefung fuer Chunk {index} fehlgeschlagen: {exc}")
                    wer = None

                if best_bytes is None or (
                    wer is not None and (best_wer is None or wer < best_wer)
                ):
                    best_bytes = data
                    best_wer = wer
                take.unlink(missing_ok=True)

                if wer is not None and wer <= options["verify_threshold"]:
                    break

            if best_bytes is None:
                raise RuntimeError(f"Chunk {index} konnte nicht erzeugt werden")
            target = chunk_dir / f"{index:04d}.wav"
            target.write_bytes(best_bytes)
            state.file = target.name
            state.wer = round(best_wer, 4) if best_wer is not None else None
            try:
                state.duration_s, _ = audio.probe(target)
            except audio.AudioError as exc:
                job.warnings.append(f"Dauer von Chunk {index} nicht lesbar: {exc}")

            job.chunks_done = index
            job.percent = 5.0 + 85.0 * (index / len(texts))
            elapsed = time.monotonic() - synth_started
            remaining = len(texts) - index
            job.eta_s = (elapsed / index) * remaining if remaining > 0 else 0.0
            self._save(job)

        if job.cancel_requested:
            raise JobCanceled()

        job.current_chunk = None
        job.eta_s = None
        job.phase = "concatenating"
        job.percent = 92.0
        self._save(job)

        files = [chunk_dir / state.file for state in job.chunks if state.file]
        fmt = options["format"]
        if options["chunk"] and not options["concat"]:
            archive = job.dir / "final.zip"
            manifest = {
                "job": job.id,
                "model": job.model,
                "chunks": [
                    {
                        "index": state.index,
                        "chars": state.chars,
                        "file": state.file,
                        "duration_seconds": state.duration_s,
                        "wer": state.wer,
                        "text": state.text,
                    }
                    for state in job.chunks
                ],
            }
            audio.write_zip(chunk_dir, files, archive, manifest)
            total = sum(state.duration_s or 0.0 for state in job.chunks)
            job.result = {
                "artifact": "archive",
                "file": archive.name,
                "format": "zip",
                "duration_seconds": round(total, 2),
                "sample_rate": None,
                "size_bytes": archive.stat().st_size,
            }
        else:
            job.phase = "normalizing"
            job.percent = 96.0
            self._save(job)
            raw = job.dir / "final_raw.wav"
            audio.concat(files, raw, options["pause_ms"])
            if options["normalize"]:
                try:
                    audio.normalize(
                        raw,
                        self.settings.normalize_lufs,
                        self.settings.normalize_tp,
                        self.settings.normalize_lra,
                    )
                except audio.AudioError as exc:
                    job.warnings.append(f"Loudness-Normalisierung fehlgeschlagen: {exc}")
            job.phase = "packaging"
            job.percent = 98.0
            self._save(job)
            target = job.dir / f"final.{fmt}"
            raw_duration: float | None = None
            if fmt == "pcm":
                raw_duration, _ = audio.probe(raw)
            if fmt == "wav":
                raw.replace(target)
            else:
                audio.convert(raw, target, fmt)
                raw.unlink(missing_ok=True)
            if fmt == "pcm":
                duration, rate = raw_duration or 0.0, 24000
            else:
                duration, rate = audio.probe(target)
            job.result = {
                "artifact": "audio",
                "file": target.name,
                "format": fmt,
                "duration_seconds": round(duration, 2),
                "sample_rate": rate,
                "size_bytes": target.stat().st_size,
            }

        generation = time.monotonic() - (job.started_monotonic or time.monotonic())
        job.result["generation_seconds"] = round(generation, 1)
        duration = job.result.get("duration_seconds") or 0.0
        job.result["rtf"] = round(generation / duration, 3) if duration else None
        job.status = "done"
        job.phase = "done"
        job.percent = 100.0
        job.finished_at = _now()
        self._save(job)
        log.info(
            "Job %s fertig: %s (%ss Audio, RTF %s)",
            job.id, job.result["file"], job.result["duration_seconds"], job.result["rtf"],
        )

    # ------------------------------------------------------------------ state

    def _mark_failed(self, job: Job, exc: Exception) -> None:
        job.status = "failed"
        job.phase = "failed"
        job.error = str(exc)
        job.finished_at = _now()
        self._save(job)

    def _mark_canceled(self, job: Job) -> None:
        job.status = "canceled"
        job.phase = "canceled"
        job.finished_at = _now()
        job.eta_s = None
        self._save(job)
        log.info("Job %s abgebrochen", job.id)

    def _serialize(self, job: Job) -> dict[str, Any]:
        return {
            "id": job.id,
            "model": job.model,
            "text": job.text,
            "options": job.options,
            "status": job.status,
            "phase": job.phase,
            "created_at": _iso(job.created_at),
            "started_at": _iso(job.started_at),
            "finished_at": _iso(job.finished_at),
            "chunks_total": job.chunks_total,
            "chunks_done": job.chunks_done,
            "current_chunk": job.current_chunk,
            "percent": job.percent,
            "eta_seconds": job.eta_s,
            "result": job.result,
            "error": job.error,
            "warnings": job.warnings,
            "chunks": [
                {
                    "index": chunk.index,
                    "chars": chunk.chars,
                    "text": chunk.text,
                    "file": chunk.file,
                    "duration_seconds": chunk.duration_s,
                    "wer": chunk.wer,
                    "attempts": chunk.attempts,
                }
                for chunk in job.chunks
            ],
        }

    def _save(self, job: Job) -> None:
        job.dir.mkdir(parents=True, exist_ok=True)
        target = job.dir / "job.json"
        tmp = target.with_suffix(".json.tmp")
        with self._lock:
            tmp.write_text(
                json.dumps(self._serialize(job), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            tmp.replace(target)

    def _load_existing(self) -> None:
        for path in sorted(self.output.glob("*/job.json")):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except Exception as exc:  # noqa: BLE001
                log.warning("job.json %s nicht lesbar: %s", path, exc)
                continue
            job = Job(
                id=data["id"],
                model=data.get("model", "?"),
                text=data.get("text", ""),
                options=data.get("options", {}),
                model_cfg=self.settings.models.get(data.get("model", "")),
                status=data.get("status", "failed"),
                phase=data.get("phase", "failed"),
                created_at=_parse_dt(data.get("created_at")) or _now(),
                started_at=_parse_dt(data.get("started_at")),
                finished_at=_parse_dt(data.get("finished_at")),
                chunks_total=data.get("chunks_total", 0),
                chunks_done=data.get("chunks_done", 0),
                current_chunk=data.get("current_chunk"),
                percent=data.get("percent", 0.0),
                eta_s=data.get("eta_seconds"),
                result=data.get("result"),
                error=data.get("error"),
                warnings=list(data.get("warnings") or []),
            )
            job.dir = path.parent
            job.chunks = [
                ChunkState(
                    index=chunk["index"],
                    chars=chunk.get("chars", 0),
                    text=chunk.get("text", ""),
                    file=chunk.get("file"),
                    duration_s=chunk.get("duration_seconds"),
                    wer=chunk.get("wer"),
                    attempts=chunk.get("attempts", 0),
                )
                for chunk in data.get("chunks", [])
            ]
            if job.status in ("queued", "running"):
                job.status = "failed"
                job.phase = "failed"
                job.error = "Durch Neustart der API unterbrochen"
                job.finished_at = _now()
                self._save(job)
            self._jobs[job.id] = job

    def _cleanup_loop(self) -> None:
        interval = 3600
        while not self._stop.wait(interval):
            cutoff = _now() - timedelta(days=self.settings.job_retention_days)
            with self._lock:
                doomed = [
                    job
                    for job in self._jobs.values()
                    if job.finished_at is not None
                    and job.finished_at < cutoff
                    and job.status in ("done", "failed", "canceled")
                ]
            for job in doomed:
                shutil.rmtree(job.dir, ignore_errors=True)
                with self._lock:
                    self._jobs.pop(job.id, None)
                log.info("Job %s wegen Retention geloescht", job.id)


def _parse_dt(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
