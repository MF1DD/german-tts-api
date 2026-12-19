"""HTTP-API fuer den deutschen TTS-Orchestrator."""

from __future__ import annotations

import logging
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import APIRouter, Depends, FastAPI, Header, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, Response

from .backends import BackendError, build_backends
from .config import VALID_FORMATS, Settings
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
    "zip": "application/zip",
}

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


@router.get("/models", response_model=ModelList, tags=["Modelle"])
def list_models():
    models = [cfg.public() for cfg in settings.active_models().values()]
    return {"count": len(models), "models": models}


@router.get("/models/{name}", tags=["Modelle"])
def get_model(name: str):
    return _model_or_404(name).public()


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
    tags=["OpenAI-kompatibel"],
    summary="OpenAI-kompatibel: verfuegbare Stimmen",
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
        404: {"description": "Unbekanntes Modell"},
        422: {"description": "Ungueltige Anfrage oder unbekannte Stimme"},
        500: {"description": "Synthese fehlgeschlagen"},
        504: {"description": "Zeitlimit erreicht"},
    },
)
def openai_speech(request: SpeechRequest):
    """OpenAI-kompatibler Endpunkt, u. a. fuer Music Assistant.

    Bildet das OpenAI-Schema auf die vorhandene Job-Pipeline ab und liefert
    die Audiodaten direkt im Response-Body (HTTP 200).
    """
    model = (request.model or "").strip()
    if not model:
        active = sorted(settings.active_models())
        if not active:
            raise HTTPException(status_code=503, detail="Kein aktives Modell konfiguriert")
        model = active[0]
    fmt = (request.response_format or "mp3").lower()
    if fmt not in VALID_FORMATS:
        raise HTTPException(
            status_code=422,
            detail=f"response_format muss einer von {', '.join(VALID_FORMATS)} sein",
        )
    job = _create_job(
        TTSRequest(model=model, text=request.input, voice=request.voice, format=fmt)
    )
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
        raise HTTPException(
            status_code=504,
            detail={
                "message": "Zeitlimit erreicht",
                "status_url": job.public()["status_url"],
                "id": job.id,
            },
        )
    return _artifact_response(job, download=False)


app.include_router(router)
