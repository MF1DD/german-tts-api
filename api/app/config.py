"""Konfiguration aus Umgebungsvariablen (.env).

Alle globalen Einstellungen und jedes Modell werden ueber Env-Variablen
gesteuert. Ein Modell-Eintrag heisst ``MODEL_<SLUG>_<SETTING>``; der Slug
wird in Grossbuchstaben umgewandelt, alles ausser A-Z/0-9 wird zu ``_``.

Beispiel:
    MODELS=higgs,fish-s2
    MODEL_HIGGS_BACKEND=audiocpp
    MODEL_HIGGS_MODEL_ID=higgs3
    MODEL_HIGGS_VOICE=default
    MODEL_HIGGS_CHUNK=true
    MODEL_HIGGS_CHUNK_CHARS=400
    MODEL_HIGGS_CONCAT=true
"""

from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DEFAULT_MODEL_IDS = [
    "higgs",
    "voxtral-4b",
    "omnivoice",
    "qwen3-base",
    "fish-s2",
]

VALID_FORMATS = ("wav", "mp3", "flac", "ogg", "opus", "aac", "pcm")
VALID_BACKENDS = ("audiocpp",)

OPENAI_STANDARD_MODELS = ("tts-1", "tts-1-hd", "gpt-4o-mini-tts")
OPENAI_STANDARD_VOICES = (
    "alloy",
    "ash",
    "ballad",
    "coral",
    "echo",
    "fable",
    "onyx",
    "nova",
    "sage",
    "shimmer",
    "verse",
)
OPENAI_SPEECH_FORMATS = ("mp3", "opus", "aac", "flac", "wav", "pcm")
OPENAI_ASR_FORMATS = ("json", "text", "srt", "verbose_json", "vtt")


def _raw(name: str) -> str | None:
    value = os.getenv(name)
    if value is None:
        return None
    value = value.strip()
    return value or None


def _get(name: str, default: str) -> str:
    value = _raw(name)
    return default if value is None else value


def _bool(name: str, default: bool) -> bool:
    value = _raw(name)
    if value is None:
        return default
    return value.lower() in ("1", "true", "yes", "on", "ja")


def _int(name: str, default: int) -> int:
    value = _raw(name)
    if value is None:
        return default
    try:
        return int(value)
    except ValueError as exc:
        raise ValueError(f"{name} muss eine Ganzzahl sein, ist aber {value!r}") from exc


def _float(name: str, default: float) -> float:
    value = _raw(name)
    if value is None:
        return default
    try:
        return float(value)
    except ValueError as exc:
        raise ValueError(f"{name} muss eine Zahl sein, ist aber {value!r}") from exc


def _json_object(name: str, default: dict[str, Any]) -> dict[str, Any]:
    value = _raw(name)
    if value is None:
        return dict(default)
    try:
        parsed = json.loads(value)
    except json.JSONDecodeError as exc:
        raise ValueError(f"{name} ist kein gueltiges JSON: {value!r}") from exc
    if not isinstance(parsed, dict):
        raise ValueError(f"{name} muss ein JSON-Objekt sein, ist aber {type(parsed).__name__}")
    return parsed


def _pairs(name: str, default: dict[str, str] | None = None) -> dict[str, str]:
    """Parst ``a=b,c=d`` aus einer Env-Variable."""
    value = _raw(name)
    if value is None:
        return dict(default or {})
    result: dict[str, str] = {}
    for item in value.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" not in item:
            raise ValueError(f"{name} muss Paare in der Form a=b enthalten (ist {item!r})")
        key, target = (part.strip() for part in item.split("=", 1))
        if not key or not target:
            raise ValueError(f"{name} enthaelt ein leeres Paar: {item!r}")
        result[key] = target
    return result


def slug_prefix(slug: str) -> str:
    return "MODEL_" + re.sub(r"[^A-Za-z0-9]+", "_", slug).strip("_").upper()


@dataclass
class ModelConfig:
    slug: str
    label: str
    backend: str
    model_id: str
    cloning: bool
    voice: str
    language: str
    enabled: bool
    chunk: bool
    chunk_chars: int
    concat: bool
    pause_ms: int
    verify: bool
    verify_threshold: float
    retries: int
    max_tokens: int
    normalize: bool
    format: str
    timeout_s: int
    extra: dict[str, Any] = field(default_factory=dict)
    voices: list[str] | None = None

    def public(self) -> dict[str, Any]:
        return {
            "name": self.slug,
            "label": self.label,
            "backend": self.backend,
            "model_id": self.model_id,
            "cloning": self.cloning,
            "default_voice": self.voice,
            "voices": self.voices,
            "language": self.language,
            "chunk": self.chunk,
            "chunk_chars": self.chunk_chars,
            "concat": self.concat,
            "pause_ms": self.pause_ms,
            "verify": self.verify,
            "verify_threshold": self.verify_threshold,
            "retries": self.retries,
            "max_tokens": self.max_tokens,
            "normalize": self.normalize,
            "format": self.format,
            "timeout_s": self.timeout_s,
            "extra": self.extra,
        }


@dataclass
class Settings:
    output_dir: Path
    api_key: str
    cors_origins: list[str]
    workers: int
    max_text_chars: int
    sync_timeout_s: int
    job_retention_days: int
    default_format: str
    asr_url: str
    asr_timeout_s: int
    normalize_lufs: float
    normalize_tp: float
    normalize_lra: float
    backend_urls: dict[str, str]
    models: dict[str, ModelConfig]
    voices_dir: Path
    voice_text_required: bool
    voice_cache_dir: Path
    log_level: str
    default_model: str
    model_aliases: dict[str, str]
    openai_voice_map: dict[str, str]
    max_audio_upload_mb: int

    @classmethod
    def from_env(cls) -> "Settings":
        model_ids = [
            item.strip()
            for item in _get("MODELS", ",".join(DEFAULT_MODEL_IDS)).split(",")
            if item.strip()
        ]
        if not model_ids:
            raise ValueError("MODELS ist leer")

        models: dict[str, ModelConfig] = {}
        for slug in model_ids:
            prefix = slug_prefix(slug)
            backend = _get(f"{prefix}_BACKEND", "")
            if backend not in VALID_BACKENDS:
                raise ValueError(
                    f"{prefix}_BACKEND muss einer von {', '.join(VALID_BACKENDS)} sein "
                    f"(ist {backend!r})"
                )
            model_id = _get(f"{prefix}_MODEL_ID", "")
            if not model_id:
                raise ValueError(f"{prefix}_MODEL_ID fehlt")
            fmt = _get(f"{prefix}_FORMAT", _get("DEFAULT_FORMAT", "wav")).lower()
            if fmt not in VALID_FORMATS:
                raise ValueError(
                    f"{prefix}_FORMAT muss einer von {', '.join(VALID_FORMATS)} sein (ist {fmt!r})"
                )
            cfg = ModelConfig(
                slug=slug,
                label=_get(f"{prefix}_LABEL", slug),
                backend=backend,
                model_id=model_id,
                cloning=_bool(f"{prefix}_CLONING", True),
                voice=_get(f"{prefix}_VOICE", ""),
                language=_get(f"{prefix}_LANGUAGE", "de"),
                enabled=_bool(f"{prefix}_ENABLED", True),
                chunk=_bool(f"{prefix}_CHUNK", True),
                chunk_chars=_int(f"{prefix}_CHUNK_CHARS", 400),
                concat=_bool(f"{prefix}_CONCAT", True),
                pause_ms=_int(f"{prefix}_PAUSE_MS", 350),
                verify=_bool(f"{prefix}_VERIFY", False),
                verify_threshold=_float(f"{prefix}_VERIFY_THRESHOLD", 0.18),
                retries=_int(f"{prefix}_RETRIES", 1),
                max_tokens=_int(f"{prefix}_MAX_TOKENS", 4096),
                normalize=_bool(f"{prefix}_NORMALIZE", True),
                format=fmt,
                timeout_s=_int(f"{prefix}_TIMEOUT_S", 1800),
                extra=_json_object(f"{prefix}_EXTRA_JSON", {}),
                voices=[
                    item.strip()
                    for item in _get(f"{prefix}_VOICES", "").split(",")
                    if item.strip()
                ]
                or None,
            )
            if cfg.chunk_chars < 0:
                raise ValueError(f"{prefix}_CHUNK_CHARS darf nicht negativ sein")
            if cfg.pause_ms < 0:
                raise ValueError(f"{prefix}_PAUSE_MS darf nicht negativ sein")
            if cfg.retries < 0:
                raise ValueError(f"{prefix}_RETRIES darf nicht negativ sein")
            models[slug] = cfg

        backend_urls = {
            "audiocpp": _get("BACKEND_AUDIOCPP_URL", "http://audiocpp:8080").rstrip("/"),
        }
        for cfg in models.values():
            if cfg.enabled and cfg.backend not in backend_urls:
                raise ValueError(f"Backend {cfg.backend!r} hat keine URL")

        enabled = [slug for slug, cfg in models.items() if cfg.enabled]
        default_model = _get("DEFAULT_MODEL", "").strip()
        if not default_model:
            default_model = enabled[0] if enabled else next(iter(models), "")
        if default_model and (
            default_model not in models or not models[default_model].enabled
        ):
            raise ValueError(
                f"DEFAULT_MODEL {default_model!r} ist kein aktives Modell "
                f"(verfuegbar: {', '.join(enabled) or '-'})"
            )
        default_aliases = (
            {name: default_model for name in OPENAI_STANDARD_MODELS}
            if default_model
            else {}
        )
        model_aliases = _pairs("MODEL_ALIASES", default_aliases)
        for alias, target in model_aliases.items():
            if target not in models or not models[target].enabled:
                raise ValueError(
                    f"MODEL_ALIASES: {alias!r} verweist auf kein aktives Modell ({target!r})"
                )

        cors = _get("CORS_ORIGINS", "*")
        return cls(
            output_dir=Path(_get("OUTPUT_DIR", "/output")),
            api_key=_get("API_KEY", ""),
            cors_origins=[item.strip() for item in cors.split(",") if item.strip()],
            workers=max(1, _int("WORKERS", 1)),
            max_text_chars=max(1, _int("MAX_TEXT_CHARS", 200_000)),
            sync_timeout_s=max(1, _int("SYNC_TIMEOUT_S", 1800)),
            job_retention_days=max(0, _int("JOB_RETENTION_DAYS", 0)),
            default_format=_get("DEFAULT_FORMAT", "wav").lower(),
            asr_url=_get("ASR_URL", ""),
            asr_timeout_s=max(1, _int("ASR_TIMEOUT_S", 1800)),
            normalize_lufs=_float("NORMALIZE_LUFS", -16.0),
            normalize_tp=_float("NORMALIZE_TP", -1.5),
            normalize_lra=_float("NORMALIZE_LRA", 11.0),
            backend_urls=backend_urls,
            models=models,
            voices_dir=Path(_get("VOICES_DIR", "/voices")),
            voice_text_required=_bool("VOICE_TEXT_REQUIRED", True),
            voice_cache_dir=Path(_get("VOICE_CACHE_DIR", "/voice-cache")),
            log_level=_get("LOG_LEVEL", "INFO").upper(),
            default_model=default_model,
            model_aliases=model_aliases,
            openai_voice_map=_pairs("OPENAI_VOICE_MAP", {}),
            max_audio_upload_mb=max(1, _int("MAX_AUDIO_UPLOAD_MB", 25)),
        )

    def active_models(self) -> dict[str, ModelConfig]:
        return {slug: cfg for slug, cfg in self.models.items() if cfg.enabled}
