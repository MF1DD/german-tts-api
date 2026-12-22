"""Audio-Hilfsfunktionen: Probe, Zusammenfuegen, Loudness, Konvertierung."""

from __future__ import annotations

import json
import shutil
import subprocess
import zipfile
from pathlib import Path


class AudioError(RuntimeError):
    pass


def _run(args: list[str]) -> None:
    result = subprocess.run(args, capture_output=True, text=True)
    if result.returncode != 0:
        raise AudioError(
            f"{' '.join(args[:3])} ... fehlgeschlagen ({result.returncode}): "
            f"{result.stderr.strip()[-800:]}"
        )


def probe(path: Path) -> tuple[float, int]:
    """Dauer in Sekunden und Samplerate."""
    result = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "stream=sample_rate:format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        raise AudioError(f"ffprobe fehlgeschlagen: {result.stderr.strip()[-500:]}")
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration") or 0.0)
    streams = data.get("streams") or [{}]
    rate = int(streams[0].get("sample_rate") or 0)
    return duration, rate


def concat(files: list[Path], target: Path, pause_ms: int) -> None:
    if not files:
        raise AudioError("Keine Audiodateien zum Zusammenfuegen")
    if len(files) == 1:
        shutil.copyfile(files[0], target)
        return

    _, rate = probe(files[0])
    rate = rate or 24000
    work = target.parent
    silence = work / "_pause.wav"
    _run(
        [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "lavfi", "-i", f"anullsrc=r={rate}:cl=mono",
            "-t", f"{pause_ms / 1000:.3f}", str(silence),
        ]
    )
    listing = work / "_concat.txt"
    lines: list[str] = []
    for file in files:
        lines.append(f"file '{file.resolve()}'")
        if pause_ms > 0:
            lines.append(f"file '{silence.resolve()}'")
    listing.write_text("\n".join(lines) + "\n", encoding="utf-8")
    try:
        _run(
            [
                "ffmpeg", "-y", "-loglevel", "error",
                "-f", "concat", "-safe", "0", "-i", str(listing),
                "-c:a", "pcm_s16le", "-ar", str(rate), "-ac", "1", str(target),
            ]
        )
    finally:
        silence.unlink(missing_ok=True)
        listing.unlink(missing_ok=True)


def normalize(path: Path, lufs: float, tp: float, lra: float) -> None:
    _, rate = probe(path)
    tmp = path.with_suffix(".norm" + path.suffix)
    try:
        _run(
            [
                "ffmpeg", "-y", "-loglevel", "error", "-i", str(path),
                "-af", f"loudnorm=I={lufs}:TP={tp}:LRA={lra}",
                "-ar", str(rate or 24000), "-ac", "1", str(tmp),
            ]
        )
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def convert(source: Path, target: Path, fmt: str) -> None:
    if fmt == "wav":
        shutil.copyfile(source, target)
        return
    codec = {
        "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
        "flac": ["-c:a", "flac"],
        "ogg": ["-c:a", "libvorbis", "-q:a", "4"],
        "opus": ["-c:a", "libopus", "-b:a", "64k"],
        "aac": ["-c:a", "aac", "-b:a", "128k", "-f", "adts"],
        "pcm": ["-f", "s16le", "-acodec", "pcm_s16le", "-ar", "24000", "-ac", "1"],
    }.get(fmt)
    if codec is None:
        raise AudioError(f"Unbekanntes Format: {fmt}")
    _run(
        [
            "ffmpeg", "-y", "-loglevel", "error", "-i", str(source),
            "-vn", *codec, str(target),
        ]
    )


def write_zip(folder: Path, files: list[Path], target: Path, manifest: dict) -> None:
    manifest_path = folder / "chunks.json"
    manifest_path.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    with zipfile.ZipFile(target, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for file in files:
            archive.write(file, arcname=file.name)
        archive.write(manifest_path, arcname="chunks.json")
    manifest_path.unlink(missing_ok=True)
