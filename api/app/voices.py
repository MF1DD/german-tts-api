"""Zentrale Voice-Bibliothek: `<name>.<audio>` + `<name>.txt`.

Unterstuetzte Audioformate: WAV, MP3, FLAC, M4A, OGG, AAC. Fuer Engines, die
zwingend WAV brauchen (audio.cpp), werden Nicht-WAV-Dateien einmalig per
ffmpeg in den Cache (`VOICE_CACHE_DIR`) konvertiert.
"""

from __future__ import annotations

import os
import re
import subprocess
import threading
from dataclasses import dataclass
from pathlib import Path

VOICE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
AUDIO_SUFFIXES = (".wav", ".mp3", ".flac", ".m4a", ".ogg", ".aac")
_SUFFIX_PRIORITY = {suffix: index for index, suffix in enumerate(AUDIO_SUFFIXES)}


class VoiceError(ValueError):
    pass


@dataclass(frozen=True)
class Voice:
    name: str
    audio: Path
    text: Path | None
    transcript: str
    ready: bool
    error: str | None = None

    def public(self) -> dict:
        return {
            "name": self.name,
            "audio": self.audio.name,
            "audio_format": self.audio.suffix.lower().lstrip("."),
            "text": self.text.name if self.text else None,
            "transcript": self.transcript,
            "text_chars": len(self.transcript),
            "ready": self.ready,
            "error": self.error,
        }


class VoiceLibrary:
    """Scannt den Voice-Ordner bei jedem Zugriff (hot-add ohne Neustart)."""

    def __init__(
        self,
        directory: Path,
        text_required: bool = True,
        cache_dir: Path | None = None,
    ) -> None:
        self.directory = Path(directory)
        self.text_required = text_required
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self._lock = threading.Lock()

    def scan(self) -> list[Voice]:
        if not self.directory.exists():
            return []
        chosen: dict[str, Path] = {}
        for path in sorted(self.directory.iterdir(), key=lambda p: p.name.lower()):
            if not path.is_file():
                continue
            suffix = path.suffix.lower()
            if suffix not in AUDIO_SUFFIXES:
                continue
            name = path.stem
            if not VOICE_NAME_RE.match(name):
                continue
            existing = chosen.get(name)
            if existing is None or _SUFFIX_PRIORITY[suffix] < _SUFFIX_PRIORITY[existing.suffix.lower()]:
                chosen[name] = path

        voices: list[Voice] = []
        for name in sorted(chosen, key=str.lower):
            audio = chosen[name]
            text_path = audio.with_suffix(".txt")
            transcript = ""
            error: str | None = None
            if text_path.exists():
                try:
                    transcript = " ".join(
                        text_path.read_text(encoding="utf-8").split()
                    )
                except Exception as exc:  # noqa: BLE001 - im Listing sichtbar machen
                    error = f"Textdatei nicht lesbar: {exc}"
            else:
                error = "Textdatei fehlt"
            if not transcript and error is None:
                error = "Textdatei ist leer"
            ready = bool(transcript) or not self.text_required
            voices.append(
                Voice(
                    name=name,
                    audio=audio,
                    text=text_path if text_path.exists() else None,
                    transcript=transcript,
                    ready=ready,
                    error=error,
                )
            )
        return voices

    def names(self, ready_only: bool = True) -> list[str]:
        return [
            voice.name
            for voice in self.scan()
            if voice.ready or not ready_only
        ]

    def get(self, name: str) -> Voice:
        name = (name or "").strip()
        for suffix in AUDIO_SUFFIXES:
            if name.lower().endswith(suffix):
                name = name[: -len(suffix)]
                break
        if not VOICE_NAME_RE.match(name):
            raise VoiceError(f"Ungueltiger Voice-Name: {name!r}")
        for voice in self.scan():
            if voice.name == name:
                if self.text_required and not voice.ready:
                    raise VoiceError(
                        f"Voice {name!r} ist nicht einsatzbereit: {voice.error}"
                    )
                return voice
        available = ", ".join(self.names()) or "(keine)"
        raise VoiceError(f"Unbekannte Voice {name!r}. Verfuegbar: {available}")

    def ensure_wav(self, voice: Voice) -> Path:
        """WAV-Pfad fuer Engines, die kein MP3/FLAC/etc. lesen."""
        if voice.audio.suffix.lower() == ".wav":
            return voice.audio
        if self.cache_dir is None:
            raise VoiceError(
                f"Voice {voice.name!r} ist {voice.audio.suffix.upper()} und "
                "VOICE_CACHE_DIR ist nicht gesetzt"
            )
        target = self.cache_dir / f"{voice.name}.wav"
        with self._lock:
            try:
                self.cache_dir.mkdir(parents=True, exist_ok=True)
                if (
                    target.exists()
                    and target.stat().st_mtime >= voice.audio.stat().st_mtime
                ):
                    return target
                tmp = target.with_name(f".{target.stem}.{os.getpid()}.tmp.wav")
                result = subprocess.run(
                    [
                        "ffmpeg", "-y", "-loglevel", "error",
                        "-i", str(voice.audio),
                        "-ac", "1", "-ar", "44100", "-c:a", "pcm_s16le",
                        str(tmp),
                    ],
                    capture_output=True,
                    text=True,
                )
                if result.returncode != 0:
                    raise VoiceError(
                        f"Voice {voice.name!r} konnte nicht nach WAV konvertiert "
                        f"werden: {result.stderr.strip()[-500:]}"
                    )
                tmp.replace(target)
                return target
            except OSError as exc:
                raise VoiceError(
                    f"Voice-Cache {self.cache_dir} nicht schreibbar: {exc}"
                ) from exc

    def public(self) -> list[dict]:
        return [voice.public() for voice in self.scan()]
