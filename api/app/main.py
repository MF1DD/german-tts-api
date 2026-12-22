"""HTTP-API fuer den deutschen TTS-Orchestrator."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

import requests
from fastapi import (
    APIRouter,
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from .backends import BackendError, build_backends
from .config import (
    OPENAI_ASR_FORMATS,
    OPENAI_SPEECH_FORMATS,
    OPENAI_STANDARD_VOICES,
    VALID_FORMATS,
    Settings,
)
from .docu import build_docu
from .jobs import JobManager
from .schemas import HealthInfo, JobInfo, JobList, ModelList, SpeechRequest, TTSRequest
from .voices import VoiceError, VoiceLibrary

settings = Settings.from_env()
logging.basicConfig(
    level=getattr(logging, settings.log_level, logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
log = logging.getLogger("tts-api")

manager = JobManager(settings, build_backends(settings.backend_urls))
voice_library = VoiceLibrary(
    settings.voices_dir,
    settings.voice_text_required,
    settings.voice_cache_dir,
)

MEDIA_TYPES = {
    "wav": "audio/wav",
    "mp3": "audio/mpeg",
    "flac": "audio/flac",
    "ogg": "audio/ogg",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "pcm": "audio/pcm",
    "zip": "application/zip",
}


def openai_error(
    status_code: int,
    message: str,
    *,
    error_type: str = "invalid_request_error",
    param: str | None = None,
    code: str | None = None,
) -> HTTPException:
    """HTTPException mit OpenAI-Fehlerobjekt (wird vom Exception-Handler geformt)."""
    detail = {
        "__openai_error__": True,
        "message": str(message),
        "type": error_type,
        "param": param,
        "code": code,
    }
    return HTTPException(status_code=status_code, detail=detail)


def _detail_message(detail: object) -> tuple[str, str | None]:
    """Menschenlesbare Nachricht + optionales Feld aus einem HTTPException-Detail."""
    if isinstance(detail, dict):
        message = detail.get("message") or detail.get("error") or str(detail)
        param = detail.get("param")
        if detail.get("available") and not any(
            marker in message.lower() for marker in ("available:", "verfuegbar", "verfügbar")
        ):
            available = detail["available"]
            if isinstance(available, (list, tuple)):
                available = ", ".join(str(item) for item in available)
            message = f"{message} (available: {available})"
        return str(message), str(param) if param else None
    if isinstance(detail, list):
        return "; ".join(str(item) for item in detail), None
    return str(detail), None


def _openai_type_for_status(status_code: int) -> str:
    return {
        401: "authentication_error",
        403: "permission_error",
        404: "not_found_error",
        429: "rate_limit_error",
    }.get(status_code, "server_error" if status_code >= 500 else "invalid_request_error")

_health_cache: dict[str, tuple[float, dict]] = {}


def _backend_health() -> dict:
    now = time.monotonic()
    result = {}
    for name, url in settings.backend_urls.items():
        cached = _health_cache.get(name)
        if cached and now - cached[0] < 5:
            result[name] = cached[1]
            continue
        backend = manager.backends.get(name)
        payload = backend.health() if backend else {"ok": False, "error": "nicht gebaut"}
        payload = {**payload, "url": url}
        _health_cache[name] = (now, payload)
        result[name] = payload
    return result


@asynccontextmanager
async def lifespan(app: FastAPI):
    manager.start()
    log.info(
        "API bereit: %d Modelle, Backends %s",
        len(settings.active_models()),
        ", ".join(settings.backend_urls),
    )
    yield
    manager.stop()


app = FastAPI(
    title="TTS-API (Deutsch)",
    version="1.0.0",
    description=(
        "Asynchrone TTS-Jobs mit Chunking, optionaler ASR-Pruefung, "
        "Zusammenfuegen und Loudness-Normalisierung. Modelle und Verhalten "
        "werden ueber die .env konfiguriert. Vollstaendige Dokumentation: "
        "/docu (Markdown) und /docu.txt (Text)."
    ),
    lifespan=lifespan,
)
if settings.cors_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["*"],
        allow_headers=["*"],
    )


def _is_v1_request(request: Request) -> bool:
    return request.url.path.startswith("/v1/")


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    if _is_v1_request(request):
        detail = exc.detail
        if isinstance(detail, dict) and detail.get("__openai_error__"):
            error = {key: value for key, value in detail.items() if key != "__openai_error__"}
        else:
            message, param = _detail_message(detail)
            error = {
                "message": message,
                "type": _openai_type_for_status(exc.status_code),
                "param": param,
                "code": "invalid_api_key" if exc.status_code == 401 else None,
            }
        return JSONResponse(
            status_code=exc.status_code,
            content={"error": error},
            headers=getattr(exc, "headers", None),
        )
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
        headers=getattr(exc, "headers", None),
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    errors = exc.errors()
    if _is_v1_request(request):
        first = errors[0] if errors else {}
        loc = [
            str(part)
            for part in first.get("loc", ())
            if part not in ("body", "query", "path", "header", "form")
        ]
        param = ".".join(loc) or None
        message = first.get("msg") or "Invalid request"
        if first.get("type") == "missing" and param:
            message = f"Missing required parameter: {param}"
        return JSONResponse(
            status_code=400,
            content={
                "error": {
                    "message": message,
                    "type": "invalid_request_error",
                    "param": param,
                    "code": "missing_required_parameter"
                    if first.get("type") == "missing"
                    else "invalid_value",
                }
            },
        )
    return JSONResponse(status_code=422, content={"detail": jsonable_encoder(errors)})


def require_api_key(
    x_api_key: str | None = Header(default=None, alias="X-API-Key"),
    authorization: str | None = Header(default=None),
) -> None:
    if not settings.api_key:
        return
    token = x_api_key
    if not token and authorization and authorization.lower().startswith("bearer "):
        token = authorization[7:].strip()
    if token != settings.api_key:
        raise HTTPException(status_code=401, detail="Ungueltiger oder fehlender API-Key")


router = APIRouter(prefix="/v1", dependencies=[Depends(require_api_key)])


def _model_or_404(name: str):
    cfg = settings.models.get(name)
    if cfg is None:
        raise HTTPException(
            status_code=404,
            detail={
                "message": f"Unbekanntes Modell: {name}",
                "available": sorted(settings.active_models()),
            },
        )
    if not cfg.enabled:
        raise HTTPException(status_code=409, detail=f"Modell {name!r} ist deaktiviert")
    return cfg


def _openai_model_object(cfg) -> dict:
    return {
        "id": cfg.slug,
        "object": "model",
        "created": 0,
        "owned_by": "tts-api",
    }


def _resolve_openai_model(name: str | None):
    raw = (name or "").strip() or settings.default_model
    slug = raw if raw in settings.models else settings.model_aliases.get(raw, raw)
    cfg = settings.models.get(slug)
    if cfg is None or not cfg.enabled:
        raise openai_error(
            404,
            f"The model '{raw}' does not exist or is not available.",
            error_type="not_found_error",
            param="model",
            code="model_not_found",
        )
    return cfg


def _resolve_openai_voice(voice: str | None, cfg) -> str | None:
    raw = (voice or "").strip()
    if not raw:
        return cfg.voice or None
    if raw in settings.openai_voice_map:
        return settings.openai_voice_map[raw]
    if raw in OPENAI_STANDARD_VOICES:
        if cfg.cloning:
            return cfg.voice or None
        if cfg.voices:
            return cfg.voice or cfg.voices[0]
        return cfg.voice or None
    return raw


def _create_job(request: TTSRequest):
    cfg = _model_or_404(request.model)
    if not request.text.strip():
        raise HTTPException(status_code=422, detail="text ist leer")
    if len(request.text) > settings.max_text_chars:
        raise HTTPException(
            status_code=413,
            detail=f"Text zu lang ({len(request.text)} > {settings.max_text_chars} Zeichen)",
        )
    fmt = (request.format or cfg.format).lower()
    if fmt not in VALID_FORMATS:
        raise HTTPException(
            status_code=422,
            detail=f"format muss einer von {', '.join(VALID_FORMATS)} sein",
        )
    overrides = request.model_dump(exclude_none=True, exclude={"model", "text"})
    overrides["format"] = fmt

    voice_name = (request.voice or cfg.voice or "").strip()
    reference_text = None
    voice_ref = None
    if cfg.cloning:
        if not voice_name:
            raise HTTPException(
                status_code=422,
                detail={
                    "message": "voice fehlt; dieses Modell braucht eine Referenzstimme",
                    "available": voice_library.names(),
                },
            )
        try:
            voice = voice_library.get(voice_name)
            voice_ref = voice_library.ensure_wav(voice)
        except VoiceError as exc:
            raise HTTPException(
                status_code=422,
                detail={"message": str(exc), "available": voice_library.names()},
            ) from exc
        voice_name = voice.name
        reference_text = voice.transcript
    elif cfg.voices and voice_name and voice_name not in cfg.voices:
        raise HTTPException(
            status_code=422,
            detail={
                "message": f"Unbekannte Stimme {voice_name!r} fuer {cfg.slug}",
                "available": cfg.voices,
            },
        )
    if voice_name:
        overrides["voice"] = voice_name
    return manager.submit(
        cfg,
        request.text,
        overrides,
        reference_text=reference_text,
        voice_ref=str(voice_ref) if voice_ref else None,
    )


def _artifact_response(job, download: bool = False) -> FileResponse:
    if job.status != "done" or not job.result:
        raise HTTPException(
            status_code=409,
            detail={
                "message": "Audiodatei noch nicht fertig",
                "status": job.status,
                "progress": job.progress(),
            },
        )
    path = Path(job.dir) / job.result["file"]
    if not path.exists():
        raise HTTPException(status_code=410, detail="Audiodatei ist nicht mehr vorhanden")
    fmt = job.result.get("format", "wav")
    return FileResponse(
        path,
        media_type=MEDIA_TYPES.get(fmt, "application/octet-stream"),
        filename=f"{job.id}.{fmt}" if download else None,
        headers={"X-Job-Id": job.id},
    )


@app.get("/", include_in_schema=False)
def root():
    return {
        "service": "tts-api",
        "version": app.version,
        "docs": "/docs",
        "docu": "/docu",
        "docu_text": "/docu.txt",
        "openapi": "/openapi.json",
        "health": "/health",
        "models": "/v1/models",
        "voices": "/v1/voices",
    }


@app.api_route("/docu", methods=["GET", "HEAD"], include_in_schema=False)
def docu():
    """Vollstaendige API-Dokumentation als Markdown (curl-freundlich)."""
    return Response(
        content=build_docu(settings, app.version),
        media_type="text/markdown; charset=utf-8",
    )


@app.api_route("/docu.txt", methods=["GET", "HEAD"], include_in_schema=False)
def docu_text():
    """Vollstaendige API-Dokumentation als reiner Text."""
    return PlainTextResponse(build_docu(settings, app.version))


@app.get("/health", response_model=HealthInfo, tags=["System"])
def health():
    backends = _backend_health()
    ok = all(item.get("ok") for item in backends.values())
    return {
        "status": "ok" if ok else "degraded",
        "version": app.version,
        "jobs": manager.counts(),
        "backends": backends,
        "models": len(settings.active_models()),
    }


@router.get("/models", tags=["OpenAI-kompatibel", "Modelle"])
def list_models():
    """OpenAI-kompatible Modellliste (plus Legacy-Felder fuer bestehende Clients)."""
    active = settings.active_models()
    data = [_openai_model_object(cfg) for cfg in active.values()]
    legacy = [cfg.public() for cfg in active.values()]
    return {
        "object": "list",
        "data": data,
        "count": len(legacy),
        "models": legacy,
    }


@router.get("/models/{name}", tags=["OpenAI-kompatibel", "Modelle"])
def get_model(name: str):
    cfg = _resolve_openai_model(name)
    return {**_openai_model_object(cfg), **cfg.public()}


@router.get("/voices", tags=["Stimmen"])
def list_voices():
    voices = voice_library.scan()
    return {
        "count": len(voices),
        "directory": str(settings.voices_dir),
        "text_required": settings.voice_text_required,
        "voices": [voice.public() for voice in voices],
    }


@router.get("/voices/{name}", tags=["Stimmen"])
def get_voice(name: str):
    wanted = name[:-4] if name.lower().endswith(".wav") else name
    for voice in voice_library.scan():
        if voice.name == wanted:
            return voice.public()
    raise HTTPException(
        status_code=404,
        detail={
            "message": f"Unbekannte Voice {wanted!r}",
            "available": voice_library.names(),
        },
    )


@router.get("/models/{name}/voices", tags=["Modelle"])
def model_voices(name: str):
    cfg = _model_or_404(name)
    if cfg.cloning:
        voices = voice_library.scan()
        return {
            "model": name,
            "backend": cfg.backend,
            "cloning": True,
            "default_voice": cfg.voice,
            "source": "voices",
            "directory": str(settings.voices_dir),
            "voices": [voice.name for voice in voices],
            "details": [voice.public() for voice in voices],
        }
    if cfg.voices:
        return {
            "model": name,
            "backend": cfg.backend,
            "cloning": False,
            "default_voice": cfg.voice,
            "voices": cfg.voices,
            "source": "config",
        }
    backend = manager.backends.get(cfg.backend)
    if backend is None:
        raise HTTPException(status_code=503, detail=f"Backend {cfg.backend!r} fehlt")
    try:
        voices = backend.voices(cfg.model_id)
    except BackendError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return {
        "model": name,
        "backend": cfg.backend,
        "cloning": False,
        "default_voice": cfg.voice,
        "voices": voices,
        "source": "backend",
    }


@router.post(
    "/jobs",
    response_model=JobInfo,
    status_code=202,
    tags=["Jobs"],
    summary="TTS-Job anlegen (asynchron)",
)
def create_job(request: TTSRequest):
    job = _create_job(request)
    return job.public()


@router.get("/jobs", response_model=JobList, tags=["Jobs"])
def list_jobs(
    status: str | None = Query(default=None, description="queued|running|done|failed|canceled"),
    limit: int = Query(default=50, ge=1, le=500),
):
    jobs = manager.list(status=status, limit=limit)
    return {"count": len(jobs), "jobs": [job.public() for job in jobs]}


@router.get("/jobs/{job_id}", response_model=JobInfo, tags=["Jobs"])
def get_job(job_id: str):
    job = manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    return job.public()


@router.get("/jobs/{job_id}/audio", tags=["Jobs"], summary="Fertige Audiodatei herunterladen")
def get_audio(job_id: str, download: bool = Query(default=False)):
    job = manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    return _artifact_response(job, download=download)


@router.get(
    "/jobs/{job_id}/chunks/{index}",
    tags=["Jobs"],
    summary="Einzelnen Chunk herunterladen (1-basiert)",
)
def get_chunk(job_id: str, index: int, download: bool = Query(default=False)):
    job = manager.get(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    chunk = next((item for item in job.chunks if item.index == index), None)
    if chunk is None or not chunk.file:
        raise HTTPException(status_code=404, detail=f"Chunk {index} nicht gefunden")
    path = Path(job.dir) / "chunks" / chunk.file
    if not path.exists():
        raise HTTPException(status_code=410, detail="Chunk ist nicht mehr vorhanden")
    return FileResponse(
        path,
        media_type="audio/wav",
        filename=f"{job.id}-chunk-{index:03d}.wav" if download else None,
        headers={"X-Job-Id": job.id},
    )


@router.post("/jobs/{job_id}/cancel", response_model=JobInfo, tags=["Jobs"])
def cancel_job(job_id: str):
    job = manager.cancel(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    return job.public()


@router.delete("/jobs/{job_id}", tags=["Jobs"])
def delete_job(job_id: str):
    try:
        deleted = manager.delete(job_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if not deleted:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    return {"deleted": job_id}


@router.post(
    "/tts",
    tags=["Jobs"],
    summary="Synchron: Text senden und Audiodatei direkt zurueckbekommen",
    responses={
        200: {"description": "Fertige Audiodatei (WAV/MP3/FLAC/OGG/ZIP)"},
        202: {"description": "Job laeuft noch; Status ueber status_url abfragen"},
        500: {"description": "Job fehlgeschlagen"},
    },
)
def tts_sync(request: TTSRequest):
    job = _create_job(request)
    job = manager.wait(job.id, settings.sync_timeout_s)
    if job is None:
        raise HTTPException(status_code=404, detail="Job nicht gefunden")
    if job.status == "failed":
        raise HTTPException(
            status_code=500,
            detail={"message": "TTS fehlgeschlagen", "error": job.error, "id": job.id},
        )
    if job.status == "canceled":
        raise HTTPException(status_code=409, detail={"message": "Job abgebrochen", "id": job.id})
    if job.status != "done":
        payload = job.public()
        payload["hint"] = "Zeitlimit erreicht; Status ueber status_url abfragen"
        return JSONResponse(status_code=202, content=payload)
    return _artifact_response(job, download=True)


@router.get(
    "/audio/voices",
    tags=["Erweiterung"],
    summary="Verfuegbare Stimmen (Extension fuer Music Assistant)",
)
def openai_voices():
    """Listet die Stimmen der zentralen Voice-Bibliothek.

    Music Assistant fragt diesen Endpunkt beim Einrichten ab und legt daraus
    eine TTS-Engine pro Stimme an.
    """
    return {"voices": voice_library.names()}


@router.post(
    "/audio/speech",
    tags=["OpenAI-kompatibel"],
    summary="OpenAI-kompatibel: Text rein, Audio raus",
    responses={
        200: {"description": "Fertige Audiodatei (Standard: MP3)"},
        400: {"description": "Ungueltige Anfrage oder Stimme"},
        404: {"description": "Unbekanntes Modell"},
        500: {"description": "Synthese fehlgeschlagen"},
        504: {"description": "Zeitlimit erreicht"},
    },
)
def openai_speech(request: SpeechRequest):
    """OpenAI-kompatibler Speech-Endpunkt.

    Unterstuetzt Standard-Modellnamen (tts-1, tts-1-hd, gpt-4o-mini-tts),
    Standard-Stimmen (alloy, nova, ...) und die Standard-Formate
    mp3, opus, aac, flac, wav, pcm. Die Zuordnung erfolgt ueber
    DEFAULT_MODEL, MODEL_ALIASES und OPENAI_VOICE_MAP.
    """
    cfg = _resolve_openai_model(request.model)
    fmt = (request.response_format or "mp3").strip().lower()
    if fmt not in OPENAI_SPEECH_FORMATS:
        raise openai_error(
            400,
            f"Invalid response_format {fmt!r}. Allowed: {', '.join(OPENAI_SPEECH_FORMATS)}.",
            param="response_format",
            code="invalid_value",
        )
    voice = _resolve_openai_voice(request.voice, cfg)
    try:
        job = _create_job(
            TTSRequest(
                model=cfg.slug,
                text=request.input,
                voice=voice,
                format=fmt,
            )
        )
    except HTTPException as exc:
        message, param = _detail_message(exc.detail)
        if exc.status_code == 404:
            raise openai_error(
                404, message, error_type="not_found_error", param="model", code="model_not_found"
            ) from exc
        if exc.status_code in (400, 413, 422):
            raise openai_error(
                400, message, param=param or "voice", code="invalid_value"
            ) from exc
        raise openai_error(
            exc.status_code,
            message,
            error_type=_openai_type_for_status(exc.status_code),
            param=param,
        ) from exc
    job = manager.wait(job.id, settings.sync_timeout_s)
    if job is None:
        raise openai_error(404, "Job not found.", error_type="not_found_error", code="job_not_found")
    if job.status == "failed":
        raise openai_error(
            500,
            f"Speech synthesis failed: {job.error or 'unknown error'}",
            error_type="server_error",
            code="speech_failed",
        )
    if job.status == "canceled":
        raise openai_error(409, "Speech synthesis was canceled.", code="speech_canceled")
    if job.status != "done":
        raise openai_error(
            504,
            "Speech synthesis timed out; the job is still running.",
            error_type="server_error",
            code="speech_timeout",
        )
    return _artifact_response(job, download=False)


def _normalize_asr_language(language: str | None) -> str | None:
    raw = (language or "").strip().lower().replace("_", "-")
    if not raw:
        return None
    code = raw.split("-", 1)[0]
    return code or None


def _call_whisper_asr(
    filename: str,
    content_type: str | None,
    data: bytes,
    *,
    task: str,
    language: str | None,
    prompt: str | None,
    response_format: str,
    temperature: float | None,
) -> requests.Response:
    output = {
        "json": "json",
        "verbose_json": "json",
        "text": "txt",
        "srt": "srt",
        "vtt": "vtt",
    }[response_format]
    params: dict[str, object] = {"task": task, "output": output, "encode": "true"}
    if language and task == "transcribe":
        params["language"] = language
    if prompt:
        params["initial_prompt"] = prompt
    if temperature is not None:
        params["temperature"] = temperature
    if response_format == "verbose_json":
        params["word_timestamps"] = "true"
    return requests.post(
        settings.asr_url,
        params=params,
        files={"audio_file": (filename, data, content_type or "application/octet-stream")},
        timeout=(10, settings.asr_timeout_s),
    )


async def _openai_transcribe(
    file: UploadFile,
    *,
    model: str,
    language: str | None,
    prompt: str | None,
    response_format: str,
    temperature: float | None,
    task: str,
):
    fmt = (response_format or "json").strip().lower()
    if fmt not in OPENAI_ASR_FORMATS:
        raise openai_error(
            400,
            f"Invalid response_format {fmt!r}. Allowed: {', '.join(OPENAI_ASR_FORMATS)}.",
            param="response_format",
            code="invalid_value",
        )
    if not settings.asr_url:
        raise openai_error(
            503,
            "Speech-to-text backend is not configured (ASR_URL).",
            error_type="server_error",
            code="transcription_unavailable",
        )
    data = await file.read()
    if not data:
        raise openai_error(400, "The audio file is empty.", param="file", code="invalid_value")
    max_bytes = settings.max_audio_upload_mb * 1024 * 1024
    if len(data) > max_bytes:
        raise openai_error(
            413,
            f"Audio file is too large (max {settings.max_audio_upload_mb} MB).",
            param="file",
            code="file_too_large",
        )
    lang = _normalize_asr_language(language)
    try:
        response = await run_in_threadpool(
            _call_whisper_asr,
            file.filename or "audio",
            file.content_type,
            data,
            task=task,
            language=lang,
            prompt=prompt,
            response_format=fmt,
            temperature=temperature,
        )
    except requests.RequestException as exc:
        raise openai_error(
            503,
            f"Speech-to-text backend is unreachable: {exc}",
            error_type="server_error",
            code="transcription_unavailable",
        ) from exc
    if response.status_code >= 400:
        detail = (response.text or "").strip()[:500] or f"HTTP {response.status_code}"
        if response.status_code == 400:
            raise openai_error(400, f"Speech-to-text request rejected: {detail}", param="file")
        raise openai_error(
            502,
            f"Speech-to-text backend error: {detail}",
            error_type="server_error",
            code="transcription_failed",
        )
    if fmt in ("text", "srt", "vtt"):
        return Response(content=response.text, media_type="text/plain; charset=utf-8")
    try:
        payload = response.json()
    except ValueError:
        payload = {"text": response.text.strip()}
    if not isinstance(payload, dict):
        payload = {"text": str(payload)}
    text = str(payload.get("text") or "").strip()
    if fmt == "json":
        return {"text": text}
    segments = payload.get("segments") or []
    duration = payload.get("duration") or 0
    if not duration and isinstance(segments, list) and segments:
        try:
            duration = max(float(item.get("end", 0)) for item in segments if isinstance(item, dict))
        except (TypeError, ValueError):
            duration = 0
    result: dict[str, object] = {
        "task": task,
        "language": payload.get("language") or (lang if task == "transcribe" else None),
        "duration": duration,
        "text": text,
        "segments": segments,
    }
    if payload.get("words") is not None:
        result["words"] = payload["words"]
    return result


@router.post(
    "/audio/transcriptions",
    tags=["OpenAI-kompatibel"],
    summary="OpenAI-kompatibel: Audio zu Text (Whisper)",
)
async def openai_transcriptions(
    file: UploadFile = File(..., description="Audiodatei (mp3, wav, flac, ogg, m4a ...)"),
    model: str = Form(default="whisper-1", description="Modellname (wird akzeptiert, Backend ist ASR_URL)"),
    language: str | None = Form(default=None, description="ISO-639-1-Sprachcode, z. B. de"),
    prompt: str | None = Form(default=None, description="Optionaler Kontext/Prompt"),
    response_format: str = Form(default="json", description="json, text, srt, verbose_json oder vtt"),
    temperature: float | None = Form(default=None, description="Sampling-Temperatur 0-1"),
):
    return await _openai_transcribe(
        file,
        model=model,
        language=language,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        task="transcribe",
    )


@router.post(
    "/audio/translations",
    tags=["OpenAI-kompatibel"],
    summary="OpenAI-kompatibel: Audio zu englischem Text (Whisper)",
)
async def openai_translations(
    file: UploadFile = File(..., description="Audiodatei (mp3, wav, flac, ogg, m4a ...)"),
    model: str = Form(default="whisper-1", description="Modellname (wird akzeptiert, Backend ist ASR_URL)"),
    prompt: str | None = Form(default=None, description="Optionaler Kontext/Prompt"),
    response_format: str = Form(default="json", description="json, text, srt, verbose_json oder vtt"),
    temperature: float | None = Form(default=None, description="Sampling-Temperatur 0-1"),
):
    return await _openai_transcribe(
        file,
        model=model,
        language=None,
        prompt=prompt,
        response_format=response_format,
        temperature=temperature,
        task="translate",
    )


app.include_router(router)
