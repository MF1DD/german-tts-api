#!/usr/bin/env python3
"""Langform-Test gegen alle Modelle der TTS-API.

Der Test laeuft sequenziell (ein Job nach dem anderen), laedt die fertigen
Audiodateien herunter, prueft den Inhalt per Whisper-ASR (WER) und schreibt
results.json, RESULTS.md und index.html.

Beispiel:
  python3 scripts/longform_test.py
  python3 scripts/longform_test.py --out tests/lauf-20260101-1600
  python3 scripts/longform_test.py --models higgs,fish-s2 --no-asr
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_TEXT = ROOT / "text.txt"
sys.path.insert(0, str(ROOT / "api"))
from app.chunking import transcribe, word_error_rate  # noqa: E402

# Schnelle Modelle zuerst.
ORDER = [
    "higgs",
    "qwen3-base",
    "omnivoice",
    "voxtral-4b",
    "fish-s2",
]


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return "–"
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d} min"


def probe(path: Path) -> tuple[float | None, int | None]:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=sample_rate:format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None, None
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration") or 0.0)
    streams = data.get("streams") or [{}]
    rate = int(streams[0].get("sample_rate") or 0)
    return duration, rate


def api_headers(key: str | None) -> dict[str, str]:
    return {"X-API-Key": key} if key else {}


def get_json(base: str, path: str, headers: dict[str, str], timeout: int = 60) -> dict:
    response = requests.get(f"{base}{path}", headers=headers, timeout=timeout)
    if response.status_code >= 400:
        raise RuntimeError(f"GET {path}: {response.status_code} {response.text[:400]}")
    return response.json()


def save_results(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def write_status(out: Path, payload: dict) -> None:
    tmp = out / "status.json.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out / "status.json")


def run_asr(
    path: Path,
    text: str,
    asr_url: str,
    language: str,
    timeout: int,
) -> dict:
    if path.suffix.lower() != ".wav":
        return {"asr_error": "ASR nur fuer WAV implementiert"}
    try:
        transcript = transcribe(path, asr_url, language, timeout)
        return {
            "wer": round(word_error_rate(text, transcript), 4),
            "transcript": transcript,
        }
    except Exception as exc:  # noqa: BLE001 - Test soll weiterlaufen
        return {"asr_error": str(exc)}


def wait_for_job(
    base: str,
    headers: dict[str, str],
    job_id: str,
    out: Path,
    model: str,
    index: int,
    total: int,
    max_wait_s: int,
    poll_s: float,
) -> dict:
    started = time.time()
    last_signature = None
    last_print = 0.0
    while True:
        try:
            job = get_json(base, f"/v1/jobs/{job_id}", headers)
        except Exception as exc:  # noqa: BLE001
            print(f"[{model}] Status-Abfrage fehlgeschlagen: {exc}", flush=True)
            time.sleep(poll_s)
            continue
        progress = job["progress"]
        signature = (
            job["status"],
            job["phase"],
            progress["chunks_done"],
            progress["chunks_total"],
            round(progress["percent"]),
        )
        if signature != last_signature or time.time() - last_print > 30:
            print(
                f"[{index}/{total}] {model:<24} {job['status']:<8} {job['phase']:<14} "
                f"{progress['percent']:5.1f}%  {progress['chunks_done']}/{progress['chunks_total']}"
                + (f"  ETA {fmt_time(progress['eta_seconds'])}" if progress["eta_seconds"] else ""),
                flush=True,
            )
            last_signature = signature
            last_print = time.time()
        write_status(
            out,
            {
                "updated": now_iso(),
                "current": model,
                "index": index,
                "total": total,
                "job_id": job_id,
                "status": job["status"],
                "phase": job["phase"],
                "percent": progress["percent"],
                "chunks_done": progress["chunks_done"],
                "chunks_total": progress["chunks_total"],
                "elapsed_s": round(time.time() - started, 1),
            },
        )
        if job["status"] in ("done", "failed", "canceled"):
            return job
        if time.time() - started > max_wait_s:
            raise TimeoutError(f"Job {job_id} nach {max_wait_s}s noch nicht fertig")
        time.sleep(poll_s)


def download(base: str, headers: dict[str, str], job: dict, target_base: Path) -> Path:
    result = job["result"]
    suffix = result["format"]
    target = target_base.with_suffix(f".{suffix}")
    response = requests.get(
        f"{base}{result['download_url']}", headers=headers, timeout=900
    )
    response.raise_for_status()
    target.write_bytes(response.content)
    return target


def entry_from_job(job: dict, path: Path | None) -> dict:
    result = job.get("result") or {}
    return {
        "status": job["status"],
        "job_id": job["id"],
        "finished_at": job.get("finished_at"),
        "options": job.get("options", {}),
        "audio_s": result.get("duration_seconds"),
        "gen_s": result.get("generation_seconds"),
        "rtf": result.get("rtf"),
        "sample_rate": result.get("sample_rate"),
        "size_bytes": result.get("size_bytes"),
        "chunks": job.get("progress", {}).get("chunks_total"),
        "file": path.name if path else None,
        "error": job.get("error"),
        "warnings": job.get("warnings", []),
    }


def write_reports(out: Path, data: dict, text: str) -> None:
    models = data["models"]
    order = data["meta"]["models"]
    rows = []
    for index, model in enumerate(order, 1):
        entry = models.get(model, {})
        wer = entry.get("wer")
        rows.append(
            "| {i} | `{model}` | {audio} | {gen} | {rtf} | {rate} | {wer} | {chunks} | `{file}` |".format(
                i=index,
                model=model,
                audio=fmt_time(entry.get("audio_s")),
                gen=fmt_time(entry.get("gen_s")),
                rtf=f"{entry['rtf']:.2f}" if entry.get("rtf") is not None else "–",
                rate=f"{entry['sample_rate']} Hz" if entry.get("sample_rate") else "–",
                wer=f"{wer * 100:.1f} %" if wer is not None else "–",
                chunks=entry.get("chunks") or "–",
                file=entry.get("file") or "–",
            )
        )
    afailed = [
        m for m in order
        if models.get(m, {}).get("status") in ("failed", "canceled")
    ]
    notes = "\n".join(
        f"- `{model}`: {models[model].get('error') or models[model].get('status')}"
        for model in afailed
    ) or "- keine"

    markdown = f"""# Langformtest – alle Modelle

- **Text:** `{data['meta']['text_file']}` ({data['meta']['text_chars']} Zeichen)
- **Start:** {data['meta']['started_at']}
- **Ende:** {data['meta'].get('finished_at') or 'läuft noch'}
- **API:** {data['meta']['base']}
- **Methode:** Standardwerte je Modell aus der `.env` (Chunking/Concat), ASR-Prüfung mit Whisper large-v3 gegen den Volltext.

| # | Modell | Audio | Rechenzeit | RTF | Rate | WER | Chunks | Datei |
|---:|---|---:|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

Fehlgeschlagene/abgebrochene Modelle:

{notes}

WER misst die Inhaltstreue (Whisper-Transkript gegen den Referenztext), nicht
die Natürlichkeit. Die Audiodateien liegen im selben Verzeichnis.
"""
    (out / "RESULTS.md").write_text(markdown, encoding="utf-8")

    cards = []
    table_rows = []
    for index, model in enumerate(order, 1):
        entry = models.get(model, {})
        file = entry.get("file")
        wer = entry.get("wer")
        meta = (
            f"{fmt_time(entry.get('audio_s'))} Audio · "
            f"{fmt_time(entry.get('gen_s'))} Rechenzeit · "
            f"RTF {entry['rtf']:.2f}" if entry.get("rtf") is not None else "–"
        )
        player = (
            f'<audio controls preload="none" src="{html.escape(file)}"></audio>'
            if file and (out / file).exists()
            else '<span class="muted">keine Datei</span>'
        )
        table_rows.append(
            "<tr>"
            f"<td>{index}</td><td><code>{html.escape(model)}</code></td>"
            f"<td>{html.escape(meta)}</td>"
            f"<td>{f'{wer * 100:.1f} %' if wer is not None else '–'}</td>"
            f"<td>{entry.get('chunks') or '–'}</td>"
            f"<td>{player}</td>"
            "</tr>"
        )
        if entry.get("error"):
            cards.append(
                f"<p class=\"error\"><strong>{html.escape(model)}:</strong> "
                f"{html.escape(str(entry['error']))}</p>"
            )

    page = f"""<!doctype html>
<html lang="de">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Langformtest – TTS-API</title>
<style>
  body {{ font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 1100px;
         padding: 0 1rem; background: #14161a; color: #e8e8e8; }}
  h1 {{ font-weight: 600; }}
  a {{ color: #7cc4ff; }}
  table {{ border-collapse: collapse; width: 100%; margin: 1.5rem 0; }}
  th, td {{ padding: .55rem .6rem; border-bottom: 1px solid #2a2f37; text-align: left;
            vertical-align: middle; }}
  th {{ color: #9aa4b2; font-weight: 500; }}
  audio {{ width: 260px; max-width: 100%; }}
  code {{ color: #ffd479; }}
  .muted {{ color: #8b93a1; }}
  .error {{ color: #ff8b8b; }}
  details {{ margin-top: 2rem; }}
  pre {{ white-space: pre-wrap; background: #1c2027; padding: 1rem; border-radius: 6px; }}
</style>
</head>
<body>
<h1>Langformtest – alle Modelle</h1>
<p class="muted">
  Text: {data['meta']['text_chars']} Zeichen · Start: {html.escape(data['meta']['started_at'])}
  · Ende: {html.escape(str(data['meta'].get('finished_at') or 'läuft noch'))}
</p>
<table>
<thead><tr><th>#</th><th>Modell</th><th>Audio / Rechenzeit</th><th>WER</th><th>Chunks</th><th>Hörprobe</th></tr></thead>
<tbody>
{chr(10).join(table_rows)}
</tbody>
</table>
{chr(10).join(cards)}
<details>
<summary>Verwendeter Text</summary>
<pre>{html.escape(text)}</pre>
</details>
<p class="muted">WER = Whisper-Transkript gegen den Referenztext. Kein Maß für Natürlichkeit.</p>
</body>
</html>
"""
    (out / "index.html").write_text(page, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Langformtest gegen alle TTS-Modelle")
    parser.add_argument("--base", default=os.getenv("TTS_API", "http://localhost:8300"))
    parser.add_argument("--api-key", default=os.getenv("TTS_API_KEY"))
    parser.add_argument("--text-file", default=str(DEFAULT_TEXT))
    parser.add_argument("--out", default=None)
    parser.add_argument("--models", default=None, help="Komma-Liste; Default: alle")
    parser.add_argument("--skip", default=None, help="Komma-Liste")
    parser.add_argument("--asr", dest="asr", action="store_true", default=True)
    parser.add_argument("--no-asr", dest="asr", action="store_false")
    parser.add_argument("--asr-url", default="http://localhost:9000/asr")
    parser.add_argument("--language", default="de")
    parser.add_argument("--asr-timeout", type=int, default=3600)
    parser.add_argument("--verify", action="store_true", help="ASR-Pruefung pro Chunk in der API")
    parser.add_argument("--no-chunk", action="store_true")
    parser.add_argument("--chunk-chars", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=None)
    parser.add_argument("--extra-json", default=None)
    parser.add_argument("--format", default="wav", choices=("wav", "mp3", "flac", "ogg"))
    parser.add_argument("--max-wait", type=int, default=14400)
    parser.add_argument("--poll", type=float, default=5.0)
    parser.add_argument("--force", action="store_true", help="bereits fertige Modelle erneut testen")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    base = args.base.rstrip("/")
    headers = api_headers(args.api_key)
    text_path = Path(args.text_file).resolve()
    text = text_path.read_text(encoding="utf-8").strip()
    if not text:
        print("Textdatei ist leer", file=sys.stderr)
        return 1

    try:
        model_payload = get_json(base, "/v1/models", headers)
    except Exception as exc:  # noqa: BLE001
        print(f"API nicht erreichbar: {exc}", file=sys.stderr)
        return 1
    available = [item["name"] for item in model_payload["models"]]
    if args.models:
        wanted = [item.strip() for item in args.models.split(",") if item.strip()]
    else:
        wanted = [item for item in ORDER if item in available]
        wanted += [item for item in available if item not in wanted]
    skip = {item.strip() for item in (args.skip or "").split(",") if item.strip()}
    models = [item for item in wanted if item in available and item not in skip]
    if not models:
        print("Keine passenden Modelle gefunden", file=sys.stderr)
        return 1

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = Path(args.out) if args.out else ROOT / "tests" / f"lauf-{stamp}"
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "text.txt").write_text(text, encoding="utf-8")

    text_sha = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
    results_path = out / "results.json"
    if results_path.exists():
        data = json.loads(results_path.read_text(encoding="utf-8"))
        previous_sha = data.get("meta", {}).get("text_sha256_12")
        if previous_sha not in (None, text_sha) and not args.force:
            print(
                "Die vorhandene results.json gehoert zu einem anderen Text. "
                "Bitte neues --out verwenden oder --force setzen.",
                file=sys.stderr,
            )
            return 1
    else:
        data = {
            "meta": {
                "base": base,
                "text_file": str(text_path),
                "text_chars": len(text),
                "text_sha256_12": text_sha,
                "started_at": now_iso(),
                "finished_at": None,
                "models": models,
                "asr": args.asr,
                "asr_url": args.asr_url,
                "verify": args.verify,
            },
            "models": {},
        }
    data.setdefault("meta", {})["text_sha256_12"] = text_sha
    existing_order = list(data["meta"].get("models") or [])
    for item in models:
        if item not in existing_order:
            existing_order.append(item)
    data["meta"]["models"] = existing_order

    print(f"API:     {base}")
    print(f"Text:    {text_path} ({len(text)} Zeichen)")
    print(f"Ausgabe: {out}")
    print(f"Modelle: {', '.join(models)}")
    print(f"ASR:     {'an' if args.asr else 'aus'} ({args.asr_url})")
    print(flush=True)

    if args.dry_run:
        return 0

    def persist() -> None:
        save_results(results_path, data)
        write_reports(out, data, text)

    overrides = {}
    if args.verify:
        overrides["verify"] = True
    if args.no_chunk:
        overrides["chunk"] = False
    if args.chunk_chars is not None:
        overrides["chunk_chars"] = args.chunk_chars
    if args.max_tokens is not None:
        overrides["max_tokens"] = args.max_tokens
    if args.extra_json:
        extra = json.loads(args.extra_json)
        if not isinstance(extra, dict):
            raise SystemExit("--extra-json muss ein JSON-Objekt sein")
        overrides["extra"] = extra
    if args.format:
        overrides["format"] = args.format

    failures = 0
    for index, model in enumerate(models, 1):
        entry = data["models"].get(model)
        target_base = out / model
        existing = None
        if entry and entry.get("file"):
            existing = out / entry["file"]

        if (
            not args.force
            and entry
            and entry.get("status") == "done"
            and existing
            and existing.exists()
        ):
            if args.asr and entry.get("wer") is None and not entry.get("asr_error") and existing.suffix == ".wav":
                print(f"[{index}/{len(models)}] {model}: Audio vorhanden, ASR nachholen", flush=True)
                entry.update(run_asr(existing, text, args.asr_url, args.language, args.asr_timeout))
                persist()
            else:
                print(f"[{index}/{len(models)}] {model}: fertig, uebersprungen", flush=True)
            continue

        job = None
        if (
            not args.force
            and entry
            and entry.get("job_id")
            and entry.get("status") in ("queued", "running")
        ):
            try:
                job = get_json(base, f"/v1/jobs/{entry['job_id']}", headers)
                if job["status"] in ("failed", "canceled"):
                    print(f"[{index}/{len(models)}] {model}: alter Job {job['status']}, neu starten", flush=True)
                    job = None
                else:
                    print(f"[{index}/{len(models)}] {model}: setze Job {entry['job_id']} fort", flush=True)
            except Exception as exc:  # noqa: BLE001
                print(f"[{index}/{len(models)}] {model}: alter Job nicht lesbar ({exc}), neu starten", flush=True)
                job = None

        if job is None:
            payload = {"model": model, "text": text, **overrides}
            try:
                response = requests.post(
                    f"{base}/v1/jobs", json=payload, headers=headers, timeout=60
                )
                if response.status_code >= 400:
                    raise RuntimeError(f"{response.status_code}: {response.text[:400]}")
                job = response.json()
            except Exception as exc:  # noqa: BLE001
                print(f"[{index}/{len(models)}] {model}: Job-Anlage fehlgeschlagen: {exc}", flush=True)
                data["models"][model] = {"status": "failed", "error": str(exc)}
                persist()
                failures += 1
                continue
            print(
                f"[{index}/{len(models)}] {model}: Job {job['id']} "
                f"({job['progress']['chunks_total']} Chunks)",
                flush=True,
            )
            data["models"][model] = {
                "status": job["status"],
                "job_id": job["id"],
                "started_at": now_iso(),
                "options": job.get("options", {}),
            }
            persist()

        job_id = job["id"]
        try:
            final = wait_for_job(
                base, headers, job_id, out, model, index, len(models),
                args.max_wait, args.poll,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"[{index}/{len(models)}] {model}: Warten fehlgeschlagen: {exc}", flush=True)
            data["models"][model] = {
                **(data["models"].get(model) or {}),
                "status": "failed",
                "error": str(exc),
                "job_id": job_id,
            }
            persist()
            failures += 1
            continue

        path = None
        if final["status"] == "done":
            try:
                path = download(base, headers, final, target_base)
            except Exception as exc:  # noqa: BLE001
                print(f"[{index}/{len(models)}] {model}: Download fehlgeschlagen: {exc}", flush=True)
                final = {**final, "status": "failed", "error": f"Download: {exc}"}

        entry = entry_from_job(final, path)
        entry["started_at"] = (data["models"].get(model) or {}).get("started_at")
        if path is not None:
            duration, rate = probe(path)
            if duration is not None:
                entry["audio_s"] = round(duration, 2)
            if rate is not None:
                entry["sample_rate"] = rate
            if args.asr:
                print(f"[{index}/{len(models)}] {model}: ASR-Pruefung ...", flush=True)
                entry.update(run_asr(path, text, args.asr_url, args.language, args.asr_timeout))
        data["models"][model] = entry
        persist()

        if entry["status"] != "done":
            failures += 1
            print(
                f"[{index}/{len(models)}] {model}: {entry['status']} – {entry.get('error')}",
                flush=True,
            )
        else:
            wer = f"{entry['wer'] * 100:.1f}%" if entry.get("wer") is not None else "–"
            print(
                f"[{index}/{len(models)}] {model}: fertig  "
                f"{fmt_time(entry.get('audio_s'))} Audio  "
                f"RTF {entry.get('rtf')}  WER {wer}  -> {path}",
                flush=True,
            )

    data["meta"]["finished_at"] = now_iso()
    data["meta"]["failures"] = failures
    persist()
    print(f"\nFertig: {out}")
    print(f"  {out / 'RESULTS.md'}")
    print(f"  {out / 'index.html'}")
    print(f"  {out / 'results.json'}")
    if failures:
        print(f"  {failures} Modell(e) fehlgeschlagen/abgebrochen")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
