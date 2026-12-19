"""Pydantic-Schemata fuer die HTTP-API."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class TTSRequest(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "example": {
                "model": "higgs",
                "text": "Es war einmal ein altes Radio, das nie ganz verstummte.",
                "voice": "default",
                "chunk": True,
                "concat": True,
                "format": "wav",
            }
        },
    )

    model: str = Field(description="Name des Modell-Eintrags, z. B. higgs")
    text: str = Field(min_length=1, description="Zu sprechender Text")
    voice: str | None = Field(
        default=None,
        description="Stimme/Referenz-ID; ueberschreibt den Standard aus der .env",
    )
    chunk: bool | None = Field(
        default=None, description="Text satzweise chunken (ueberschreibt .env)"
    )
    chunk_chars: int | None = Field(
        default=None, ge=0, description="Maximale Zeichen pro Chunk"
    )
    concat: bool | None = Field(
        default=None, description="Chunks zu einer Datei zusammenfuegen"
    )
    pause_ms: int | None = Field(
        default=None, ge=0, description="Pause zwischen Chunks in Millisekunden"
    )
    verify: bool | None = Field(
        default=None, description="Chunks per ASR pruefen und ggf. wiederholen"
    )
    verify_threshold: float | None = Field(
        default=None, ge=0.0, le=1.0, description="Maximaler WER fuer die ASR-Pruefung"
    )
    retries: int | None = Field(
        default=None, ge=0, le=10, description="Wiederholungen pro Chunk bei ASR-Pruefung"
    )
    max_tokens: int | None = Field(
        default=None, ge=1, description="Maximale Audio-Tokens pro Anfrage"
    )
    normalize: bool | None = Field(
        default=None, description="Loudness-Normalisierung (-16 LUFS) an/aus"
    )
    format: str | None = Field(
        default=None, description="Ausgabeformat: wav, mp3, flac, ogg"
    )
    language: str | None = Field(
        default=None, description="Sprache fuer ASR-Pruefung (Standard: de)"
    )
    extra: dict[str, Any] | None = Field(
        default=None, description="Backend-spezifische Zusatzfelder (z. B. seed, cfg)"
    )


class ProgressInfo(BaseModel):
    percent: float
    chunks_done: int
    chunks_total: int
    current_chunk: int | None
    eta_seconds: float | None


class ChunkInfo(BaseModel):
    index: int
    chars: int
    duration_seconds: float | None
    wer: float | None
    attempts: int
    download_url: str | None


class ResultInfo(BaseModel):
    artifact: str
    file: str
    format: str
    duration_seconds: float | None
    sample_rate: int | None
    size_bytes: int | None
    generation_seconds: float | None
    rtf: float | None
    download_url: str


class SpeechRequest(BaseModel):
    """OpenAI-kompatibles Schema fuer POST /v1/audio/speech.

    Bewusst tolerant: OpenAI-Clients schicken je nach Version zusaetzliche
    Felder (z. B. ``speed`` oder ``instructions``). Unbekannte Felder werden
    angenommen und ignoriert.
    """

    model_config = ConfigDict(
        extra="allow",
        json_schema_extra={
            "example": {
                "model": "higgs",
                "input": "Guten Abend, hier spricht dein Radio.",
                "voice": "default",
                "response_format": "mp3",
            }
        },
    )

    model: str | None = Field(
        default=None,
        description="Name des Modell-Eintrags; ohne Angabe das erste aktive Modell",
    )
    input: str = Field(min_length=1, description="Zu sprechender Text")
    voice: str | None = Field(default=None, description="Stimme/Referenz-ID")
    response_format: str | None = Field(
        default=None, description="wav, mp3, flac oder ogg (Standard: mp3)"
    )
    speed: float | None = Field(default=None, description="Wird ignoriert")
    instructions: str | None = Field(default=None, description="Wird ignoriert")


class JobInfo(BaseModel):
    id: str
    model: str
    status: str
    phase: str
    progress: ProgressInfo
    created_at: str
    started_at: str | None
    finished_at: str | None
    options: dict[str, Any]
    text_chars: int
    chunks: list[ChunkInfo]
    result: ResultInfo | None
    error: str | None
    warnings: list[str]
    status_url: str
    audio_url: str | None


class JobList(BaseModel):
    count: int
    jobs: list[JobInfo]


class ModelList(BaseModel):
    count: int
    models: list[dict[str, Any]]


class HealthInfo(BaseModel):
    status: str
    version: str
    jobs: dict[str, int]
    backends: dict[str, Any]
    models: int
