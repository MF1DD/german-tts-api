"""Erzeugt die vollstaendige API-Dokumentation unter /docu.

Die Doku wird aus der laufenden Konfiguration gebaut: Modell-Liste, aktuelle
Stimmen, Chunking-/Concat-/Verify-Werte und die globalen Einstellungen kommen
aus ``Settings``. Damit kann die Doku nicht von der .env abweichen.
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from .config import ModelConfig, Settings, slug_prefix

UNUSABLE_MODELS = [
    {
        "name": "voxcpm2-python",
        "label": "VoxCPM2 Python (ROCm/PyTorch, 48 kHz)",
        "removed": "2026-12-19",
        "reason": (
            "Speed-Test am 2026-12-19: Der eigene Python/ROCm-Dienst antwortete "
            "nicht (Backend-Container `voxcpm2` nicht gestartet, `voxcpm2:8000` "
            "nicht aufloesbar, HTTP 500). Ausserdem der langsamste Kandidat; der "
            "separate ROCm-Stack lohnt den Wartungsaufwand nicht."
        ),
        "alternative": "`omnivoice` oder `qwen3-base`",
    },
    {
        "name": "voxcpm2-gguf",
        "label": "VoxCPM2 GGUF (Vulkan)",
        "removed": "2026-12-19",
        "reason": (
            "Speed-Test am 2026-12-19: audio.cpp lehnt gecachte Voice-IDs ab "
            "(`VoxCPM2 C++ session requires speaker reference audio, not a "
            "cached voice id`), HTTP 500 bei jedem Versuch. Mit den "
            "vorhandenen Voice-Namen nicht nutzbar."
        ),
        "alternative": "`qwen3-base` oder `omnivoice`",
    },
]


def _unusable_rows() -> str:
    return "\n".join(
        f"| `{item['name']}` | {item['label']} | {item['removed']} | "
        f"{item['reason']} | {item['alternative']} |"
        for item in UNUSABLE_MODELS
    )


def _mask(value: str) -> str:
    return "(gesetzt)" if value else "(leer)"


def _model_rows(models: dict[str, ModelConfig]) -> str:
    rows = []
    for cfg in models.values():
        chunk = f"{cfg.chunk_chars}" if cfg.chunk else "aus"
        rows.append(
            f"| `{cfg.slug}` | {cfg.label} | `{cfg.backend}` | `{cfg.model_id}` | "
            f"{'ja' if cfg.cloning else 'nein'} | `{cfg.voice or '-'}` | "
            f"{chunk} | {'ja' if cfg.concat else 'nein'} | "
            f"`{cfg.format}` | {cfg.timeout_s} s |"
        )
    return "\n".join(rows)


def _global_rows(settings: Settings) -> str:
    rows = [
        ("API_PORT", f"`{_env('API_PORT', '8300')}`", "Host-Port der API (Compose-Mapping)."),
        ("API_KEY", f"`{_mask(settings.api_key)}`", "Optionaler Key fuer `/v1/*` (`X-API-Key` oder Bearer). Leer = keine Auth."),
        ("CORS_ORIGINS", f"`{', '.join(settings.cors_origins) or '(leer)'}`", "Erlaubte Browser-Origins (Komma-Liste)."),
        ("OUTPUT_DIR", f"`{settings.output_dir}`", "Job-Verzeichnis im Container (Host: `./output`)."),
        ("VOICES_DIR", f"`{settings.voices_dir}`", "Zentraler Voice-Ordner mit `<name>.<audio>` + `<name>.txt`."),
        ("VOICE_TEXT_REQUIRED", f"`{settings.voice_text_required}`", "Referenztext aus `<name>.txt` ist Pflicht fuer Cloning."),
        ("VOICE_CACHE_DIR", f"`{settings.voice_cache_dir}`", "Cache fuer WAV-Konvertierungen (MP3/FLAC/…)."),
        ("WORKERS", f"`{settings.workers}`", "Parallele Jobs. 1 empfohlen; audio.cpp laedt nur ein Modell."),
        ("MAX_TEXT_CHARS", f"`{settings.max_text_chars}`", "Maximale Textlaenge pro Job."),
        ("SYNC_TIMEOUT_S", f"`{settings.sync_timeout_s}`", "Wartezeit fuer `POST /v1/tts`, danach `202`."),
        ("JOB_RETENTION_DAYS", f"`{settings.job_retention_days}`", "Automatische Loeschung fertiger Jobs (0 = nie)."),
        ("DEFAULT_FORMAT", f"`{settings.default_format}`", "Fallback-Format, wenn ein Modell nichts anderes vorgibt."),
        ("DEFAULT_MODEL", f"`{settings.default_model}`", "Standardmodell, wenn im Request kein `model` angegeben ist."),
        ("MODEL_ALIASES", f"`{', '.join(f'{k}={v}' for k, v in settings.model_aliases.items()) or '(leer)'}`", "OpenAI-Modellnamen -> interner Slug."),
        ("OPENAI_VOICE_MAP", f"`{', '.join(f'{k}={v}' for k, v in settings.openai_voice_map.items()) or '(leer)'}`", "OpenAI-Stimmen -> eigene Stimme."),
        ("MAX_AUDIO_UPLOAD_MB", f"`{settings.max_audio_upload_mb}`", "Maximale Uploadgroesse fuer `/v1/audio/transcriptions` und `/v1/audio/translations`."),
        ("MODELS", f"`{','.join(settings.models)}`", "Aktive Modell-Eintraege (Komma-Liste)."),
        ("ASR_URL", f"`{settings.asr_url or '(leer)'}`", "Whisper-ASR-Webservice fuer `verify=true` und die OpenAI-Transkriptionsendpunkte."),
        ("ASR_TIMEOUT_S", f"`{settings.asr_timeout_s}`", "Timeout pro ASR-Anfrage."),
        ("NORMALIZE_LUFS", f"`{settings.normalize_lufs}`", "Ziel-Lautheit der Loudness-Normalisierung."),
        ("NORMALIZE_TP", f"`{settings.normalize_tp}`", "True Peak (dBTP)."),
        ("NORMALIZE_LRA", f"`{settings.normalize_lra}`", "Loudness Range."),
        ("BACKEND_AUDIOCPP_URL", f"`{settings.backend_urls.get('audiocpp', '-')}`", "audio.cpp/Vulkan-Server."),
        ("LOG_LEVEL", f"`{settings.log_level}`", "Log-Level der API."),
        ("GID_RENDER", f"`{_env('GID_RENDER', '983')}`", "Render-Gruppen-ID des Hosts fuer `/dev/dri`."),
        ("GID_VIDEO", f"`{_env('GID_VIDEO', '987')}`", "Video-Gruppen-ID des Hosts fuer `/dev/dri`."),
    ]
    return "\n".join(f"| `{name}` | {value} | {desc} |" for name, value, desc in rows)


def _env(name: str, default: str) -> str:
    value = os.getenv(name)
    return value if value else default


def _model_blocks(models: dict[str, ModelConfig]) -> str:
    blocks = []
    for cfg in models.values():
        payload = json.dumps(cfg.public(), ensure_ascii=False, indent=2)
        blocks.append(
            f"### `{cfg.slug}`\n\n"
            f"Env-Präfix: `{slug_prefix(cfg.slug)}_*`\n\n"
            f"```json\n{payload}\n```"
        )
    return "\n\n".join(blocks)


def build_docu(settings: Settings, version: str) -> str:
    models = settings.active_models()
    generated = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    doc = TEMPLATE
    replacements = {
        "%%VERSION%%": version,
        "%%GENERATED%%": generated,
        "%%API_PORT%%": _env("API_PORT", "8300"),
        "%%MODEL_COUNT%%": str(len(models)),
        "%%MODELS_ROOT%%": _env("MODELS_ROOT", "./models"),
        "%%MODEL_ROWS%%": _model_rows(models),
        "%%GLOBAL_ROWS%%": _global_rows(settings),
        "%%MODEL_BLOCKS%%": _model_blocks(models),
        "%%UNUSABLE_ROWS%%": _unusable_rows(),
    }
    for token, value in replacements.items():
        doc = doc.replace(token, value)
    return doc


TEMPLATE = r"""# TTS-API – vollständige Dokumentation

Version: %%VERSION%% · erzeugt: %%GENERATED%%
Basis-URL: `http://localhost:%%API_PORT%%` (im Container lauscht die API auf Port 8000)
Konfigurierte Modelle: %%MODEL_COUNT%%

Diese Dokumentation ist aus der **laufenden Konfiguration** erzeugt. Die
Tabellen unter „Modelle“ und „Konfiguration“ zeigen deshalb die aktuellen
Werte aus der `.env`. Alle Angaben gelten für die API, nicht für die Engines
im Hintergrund.

Schnellzugriff:

```bash
curl -s http://localhost:%%API_PORT%%/docu        # Markdown (diese Datei)
curl -s http://localhost:%%API_PORT%%/docu.txt    # reiner Text
curl -s http://localhost:%%API_PORT%%/openapi.json
curl -s http://localhost:%%API_PORT%%/health
```

Swagger UI: `http://localhost:%%API_PORT%%/docs`

## Inhalt

1. Überblick
2. Schnellstart
3. Authentifizierung
4. Endpunkt-Übersicht
5. Jobs im Detail (inkl. Status und Download)
6. Modelle und Stimmen
7. Chunking, Concat, ASR-Prüfung und Normalisierung
8. Konfiguration (`.env`, inkl. neuer Modelle)
9. Vollständige curl-Beispiele
10. Betrieb, Speicherung und Aufräumen
11. Fehlercodes
12. Troubleshooting
13. Modell-Zuordnung und Lizenzen
14. Support-Pfade

---

## 1. Überblick

Die API nimmt **Modellname + Text** entgegen und erzeugt daraus eine oder
mehrere Audiodateien. Sie kann:

- lange Texte satzweise chunken und die Chunks zu einer Datei verbinden,
- Chunks alternativ als ZIP ausliefern (ohne Zusammenfügen),
- jeden Chunk optional per ASR prüfen und bei schlechtem WER wiederholen,
- die fertige Datei auf −16 LUFS normalisieren,
- WAV, MP3, FLAC oder OGG ausgeben,
- den Fortschritt asynchron über eine Job-ID bereitstellen,
- kurze Texte auch synchron in einem Request beantworten.

Die Verarbeitung läuft in einem Hintergrund-Worker. Ein Job bleibt über
API-Neustarts hinweg erhalten; fertige Jobs können erneut heruntergeladen
werden, solange die Dateien nicht gelöscht wurden.

## 2. Schnellstart

```bash
# 1) Job anlegen (asynchron)
curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Ein kurzer Beispielsatz."}'

# 2) Job-ID aus der Antwort nehmen, z. B. jq
ID=$(curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Ein kurzer Beispielsatz."}' | jq -r .id)

# 3) Fortschritt beobachten
curl -s http://localhost:%%API_PORT%%/v1/jobs/$ID | jq '{status, phase, progress}'

# 4) Fertige Datei herunterladen
curl -f -o beispiel.wav http://localhost:%%API_PORT%%/v1/jobs/$ID/audio
```

Synchron (für kurze Texte):

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/tts \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Guten Tag, hier spricht die Standardstimme."}' \
  -o hallo.wav
```

Ohne `jq` geht die ID auch mit Python:

```bash
ID=$(curl -s ... | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
```

## 3. Authentifizierung

Ist `API_KEY` in der `.env` gesetzt, verlangt jeder Endpunkt unter `/v1/*`
einen Key. Zwei Schreibweisen sind erlaubt:

```bash
curl -H "X-API-Key: DEIN_KEY"      http://localhost:%%API_PORT%%/v1/models
curl -H "Authorization: Bearer DEIN_KEY" http://localhost:%%API_PORT%%/v1/models
```

Ohne oder mit falschem Key antwortet die API mit `401`.

Nicht geschützt sind: `/`, `/health`, `/docs`, `/openapi.json`, `/docu`,
`/docu.txt`. Ist `API_KEY` leer, ist die gesamte API offen. Der Zugriff sollte
dann auf das lokale Netz beschränkt bleiben.

## 4. Endpunkt-Übersicht

| Methode | Pfad | Auth | Zweck |
|---|---|---|---|
| `GET` | `/` | nein | Kurzinfo + Links |
| `GET` | `/health` | nein | API- und Backend-Status, Job-Zähler |
| `GET` | `/docu` | nein | Diese Dokumentation (Markdown) |
| `GET` | `/docu.txt` | nein | Diese Dokumentation (Plaintext) |
| `GET` | `/docs` | nein | Swagger UI |
| `GET` | `/openapi.json` | nein | OpenAPI-Schema |
| `POST` | `/v1/jobs` | ja | Job anlegen (`202`) |
| `GET` | `/v1/jobs` | ja | Jobs auflisten (`status`, `limit`) |
| `GET` | `/v1/jobs/{id}` | ja | Status, Fortschritt, Ergebnis |
| `GET` | `/v1/jobs/{id}/audio` | ja | Fertige Datei oder ZIP |
| `GET` | `/v1/jobs/{id}/chunks/{n}` | ja | Einzelnen Chunk laden (1-basiert) |
| `POST` | `/v1/jobs/{id}/cancel` | ja | Job abbrechen |
| `DELETE` | `/v1/jobs/{id}` | ja | Fertigen Job inkl. Dateien löschen |
| `POST` | `/v1/tts` | ja | Synchron: Text rein, Audio raus |
| `POST` | `/v1/audio/speech` | ja | OpenAI-kompatibel: TTS |
| `POST` | `/v1/audio/transcriptions` | ja | OpenAI-kompatibel: Audio zu Text (ASR) |
| `POST` | `/v1/audio/translations` | ja | OpenAI-kompatibel: Audio zu englischem Text |
| `GET` | `/v1/audio/voices` | ja | Erweiterung: Stimmenliste (Music Assistant) |
| `GET` | `/v1/models` | ja | OpenAI-Modellliste + Legacy-Metadaten |
| `GET` | `/v1/models/{name}` | ja | Ein Modell im Detail (inkl. Aliasse) |
| `GET` | `/v1/models/{name}/voices` | ja | Erweiterung: verfuegbare Stimmen |
| `GET` | `/v1/voices` | ja | Erweiterung: alle Stimmen der Bibliothek |
| `GET` | `/v1/voices/{name}` | ja | Erweiterung: eine Stimme inkl. Transkript |

### 4.1 `GET /health`

Öffentlich, ohne Auth. Prüft die Backends (Ergebnis wird 5 Sekunden
gecacht) und liefert die Job-Zähler.

| Feld | Bedeutung |
|---|---|
| `status` | `ok`, wenn alle Backends antworten, sonst `degraded` |
| `version` | API-Version |
| `jobs` | Zähler für `queued`, `running`, `done`, `failed`, `canceled` |
| `backends` | pro Engine: `ok`, `url` und engine-spezifische Felder |
| `models` | Anzahl aktiver Modell-Einträge |

Beispiel:

```json
{
  "status": "ok",
  "version": "1.0.0",
  "jobs": {"queued": 0, "running": 1, "done": 4, "failed": 0, "canceled": 1},
  "backends": {
    "audiocpp": {
      "ok": true, "status": "ok", "backend": "vulkan",
      "models": 5, "url": "http://audiocpp:8080"
    }
  },
  "models": 5
}
```

### 4.2 `GET /v1/models` und `GET /v1/models/{name}`

`/v1/models` liefert die OpenAI-Standardfelder (`object: "list"`,
`data: [{id, object, created, owned_by}]`) sowie rückwärtskompatibel `count`
und `models` mit den vollständigen Metadaten. Mit Namen kommt ein einzelnes
Objekt (Standardfelder + Detailfelder). Die Werte sind die **wirksamen
Defaults** aus der `.env` (nicht die Request-Überschreibungen). Modell-Aliase
aus `MODEL_ALIASES` (Standard: `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts` →
`DEFAULT_MODEL`) werden aufgelöst.

| Feld | Bedeutung |
|---|---|
| `name` | API-Name (für `model` im Request) |
| `label` | Anzeigename |
| `backend` | `audiocpp` |
| `cloning` | `true` = Zero-Shot-Cloning aus der Voice-Bibliothek; `false` = eingebaute Stimmen |
| `model_id` | Modell-ID der Engine |
| `default_voice` | Standardstimme |
| `voices` | optionale statische Stimmenliste (`null` = live abfragen) |
| `language` | Sprache für die ASR-Prüfung |
| `chunk` | Chunking-Default |
| `chunk_chars` | Zeichen pro Chunk |
| `concat` | Concat-Default |
| `pause_ms` | Pause zwischen Chunks |
| `verify` | ASR-Prüfung-Default |
| `verify_threshold` | maximaler WER |
| `retries` | Wiederholungen pro Chunk |
| `max_tokens` | Token-Limit |
| `normalize` | Loudness-Normalisierung |
| `format` | Standardformat |
| `timeout_s` | Engine-Timeout pro Chunk |
| `extra` | Backend-Zusatzfelder |

Diese Felder können teilweise im Request überschrieben werden: `voice`
(überschreibt `default_voice`), `chunk`, `chunk_chars`, `concat`, `pause_ms`,
`verify`, `verify_threshold`, `retries`, `max_tokens`, `normalize`, `format`,
`language` und `extra`. Nicht per Request änderbar sind `backend`,
`model_id`, `timeout_s` und `voices`.

### 4.3 Stimmen: `GET /v1/voices` und `GET /v1/models/{name}/voices`

`GET /v1/voices` listet die zentrale Voice-Bibliothek (`VOICES_DIR`):

| Feld | Bedeutung |
|---|---|
| `count` | Anzahl der gefundenen Stimmen |
| `directory` | Pfad im Container (Standard `/voices`) |
| `text_required` | ob `<name>.txt` verpflichtend ist |
| `voices[]` | `name`, `audio`, `audio_format`, `text`, `transcript`, `text_chars`, `ready`, `error` |

`GET /v1/voices/{name}` liefert eine einzelne Stimme (auch wenn sie wegen
fehlendem Transkript `ready: false` ist).

`GET /v1/models/{name}/voices` liefert die für das Modell nutzbaren Stimmen:

| Feld | Bedeutung |
|---|---|
| `model` | API-Name |
| `backend` | Engine |
| `cloning` | `true` = zentrale Voice-Bibliothek, `false` = eingebaute Stimmen |
| `default_voice` | Standardstimme |
| `source` | `voices`, `config` oder `backend` |
| `voices` | Liste der Stimmenamen |
| `details` | bei Cloning: vollständige Voice-Objekte inkl. Transkript |

Beispiel Cloning-Modell:

```json
{
  "model": "higgs",
  "backend": "audiocpp",
  "cloning": true,
  "default_voice": "default",
  "source": "voices",
  "voices": ["default"],
  "details": [
    {
      "name": "default",
      "audio": "default.wav",
      "audio_format": "wav",
      "text": "default.txt",
      "transcript": "Guten Tag. Dies ist die Standardstimme ...",
      "text_chars": 225,
      "ready": true,
      "error": null
    }
  ]
}
```

Beispiel Voxtral (kein Cloning):

```json
{
  "model": "voxtral-4b",
  "backend": "audiocpp",
  "cloning": false,
  "default_voice": "de_female",
  "voices": ["de_female", "casual_male", "casual_female",
             "neutral_male", "neutral_female", "de_male"],
  "source": "config"
}
```

## 5. Jobs im Detail

### 5.1 Job anlegen: `POST /v1/jobs`

Request-Body (`application/json`):

| Feld | Typ | Pflicht | Bedeutung |
|---|---|---|---|
| `model` | string | ja | API-Name aus der Modelltabelle |
| `text` | string | ja | Zu sprechender Text (nicht leer) |
| `voice` | string | nein | Name aus der Voice-Bibliothek (bzw. eingebaute Stimme bei Voxtral); überschreibt den Modell-Default |
| `chunk` | bool | nein | Chunking an/aus (Default aus der `.env`) |
| `chunk_chars` | int ≥ 0 | nein | Maximale Zeichen pro Chunk (`0` = nicht teilen) |
| `concat` | bool | nein | Chunks zu einer Datei verbinden; `false` → ZIP |
| `pause_ms` | int ≥ 0 | nein | Pause zwischen Chunks in Millisekunden |
| `verify` | bool | nein | Chunks per ASR prüfen und ggf. wiederholen |
| `verify_threshold` | float 0–1 | nein | Maximaler WER für `verify` |
| `retries` | int 0–10 | nein | Wiederholungen pro Chunk bei `verify` |
| `max_tokens` | int ≥ 1 | nein | Token-Limit pro Engine-Request |
| `normalize` | bool | nein | Loudness-Normalisierung auf den Zielwert |
| `format` | string | nein | `wav`, `mp3`, `flac` oder `ogg` |
| `language` | string | nein | Sprache für die ASR-Prüfung (Default `de`) |
| `extra` | object | nein | Backend-spezifische Zusatzfelder |

Unbekannte Felder werden mit `422` abgelehnt. `text` darf maximal
`MAX_TEXT_CHARS` Zeichen lang sein (`413`).

Minimalbeispiel:

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"model":"fish-s2","text":"Ein kurzer Beispielsatz."}'
```

Mit Überschreibungen:

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "voxtral-4b",
    "text": "Guten Tag, hier spricht Voxtral.",
    "voice": "casual_male",
    "chunk": false,
    "format": "mp3",
    "normalize": false
  }'
```

Antwort `202 Accepted` – Beispiel:

```json
{
  "id": "20261124-131500-1a2b3c4d",
  "model": "higgs",
  "status": "queued",
  "phase": "queued",
  "progress": {
    "percent": 0.0,
    "chunks_done": 0,
    "chunks_total": 2,
    "current_chunk": null,
    "eta_seconds": null
  },
  "created_at": "2026-11-24T13:15:00Z",
  "started_at": null,
  "finished_at": null,
  "options": {
    "voice": "default",
    "chunk": true,
    "chunk_chars": 400,
    "concat": true,
    "pause_ms": 350,
    "verify": false,
    "verify_threshold": 0.18,
    "retries": 1,
    "max_tokens": 4096,
    "normalize": true,
    "format": "wav",
    "language": "de",
    "extra": {}
  },
  "text_chars": 28,
  "chunks": [],
  "result": null,
  "error": null,
  "warnings": [],
  "status_url": "/v1/jobs/20261124-131500-1a2b3c4d",
  "audio_url": null
}
```

`options` zeigt die **tatsächlich verwendeten** Werte nach dem Merge aus
`.env`, Modell-Default und Request-Überschreibungen.

### 5.2 Jobs auflisten: `GET /v1/jobs`

Query-Parameter:

| Parameter | Default | Bedeutung |
|---|---|---|
| `status` | – | Filter: `queued`, `running`, `done`, `failed`, `canceled` |
| `limit` | `50` | 1–500, neueste zuerst |

```bash
curl -s 'http://localhost:%%API_PORT%%/v1/jobs?status=done&limit=10' | jq
```

Antwort: `{ "count": N, "jobs": [ JobInfo, ... ] }`.

### 5.3 Job-Status: `GET /v1/jobs/{id}`

```bash
curl -s http://localhost:%%API_PORT%%/v1/jobs/20261124-131500-1a2b3c4d | jq
```

Liefert immer den vollständigen Job. Wichtige Felder:

| Feld | Bedeutung |
|---|---|
| `status` | `queued`, `running`, `done`, `failed`, `canceled` |
| `phase` | aktuelle Phase (siehe unten) |
| `progress.percent` | Gesamtfortschritt 0–100 |
| `progress.chunks_done` | fertige Chunks |
| `progress.chunks_total` | geplante Chunks |
| `progress.current_chunk` | aktuell laufender Chunk (1-basiert) |
| `progress.eta_seconds` | Schätzung für die restliche Synthese |
| `chunks[]` | pro Chunk: `index`, `chars`, `duration_seconds`, `wer`, `attempts`, `download_url` |
| `result` | fertiges Artefakt (siehe 5.4) |
| `warnings[]` | nicht-fatale Hinweise (z. B. ASR nicht erreichbar) |
| `error` | Fehlermeldung bei `failed` |
| `status_url` | relativer Status-Pfad |
| `audio_url` | relativer Download-Pfad, sobald `done` |

Phasen:

| Phase | Bedeutung |
|---|---|
| `queued` | Job wartet auf einen Worker |
| `preparing` | Text wird geprüft und aufgeteilt |
| `synthesizing` | Chunks werden erzeugt (inkl. optionaler ASR-Prüfung) |
| `concatenating` | Chunks werden mit Pausen verbunden |
| `normalizing` | Loudness-Normalisierung |
| `packaging` | finale Datei / ZIP wird geschrieben |
| `done` | fertig |
| `failed` | Fehler, Details in `error` |
| `canceled` | abgebrochen |

### 5.4 Ergebnis und Download

`result` hat folgende Felder:

| Feld | Bedeutung |
|---|---|
| `artifact` | `audio` (eine Datei) oder `archive` (ZIP) |
| `file` | Dateiname im Job-Verzeichnis |
| `format` | `wav`, `mp3`, `flac`, `ogg` oder `zip` |
| `duration_seconds` | Audiodauer (bei ZIP: Summe der Chunks) |
| `sample_rate` | Samplerate (bei ZIP: `null`) |
| `size_bytes` | Dateigröße |
| `generation_seconds` | Rechenzeit des Jobs |
| `rtf` | Rechenzeit / Audiodauer |
| `download_url` | `/v1/jobs/{id}/audio` |

Download:

```bash
# inline (Content-Type passend zum Format)
curl -f -o out.wav http://localhost:%%API_PORT%%/v1/jobs/$ID/audio

# als Attachment mit Dateinamen
curl -f -OJ 'http://localhost:%%API_PORT%%/v1/jobs/$ID/audio?download=true'
```

- `409`, solange der Job nicht `done` ist (Antwort enthält den aktuellen Status).
- `410`, wenn die Datei nicht mehr existiert (z. B. Retention oder manuell gelöscht).
- Bei `artifact=archive` ist die Antwort ein ZIP mit `0001.wav`, `0002.wav`, …
  und `chunks.json` (inkl. Chunk-Texten, Dauer und WER).
- Auf dem Host: `output/<job-id>/final.<format>` bzw. `output/<job-id>/final.zip`.

Einzelne Chunks (immer WAV):

```bash
curl -f -o chunk1.wav http://localhost:%%API_PORT%%/v1/jobs/$ID/chunks/1
```

### 5.5 Job abbrechen und löschen

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs/$ID/cancel | jq '{status, phase}'
curl -s -X DELETE http://localhost:%%API_PORT%%/v1/jobs/$ID
```

- `cancel` bei `queued`: sofort `canceled`.
- `cancel` bei `running`: der Worker stoppt nach dem aktuellen Chunk.
- `DELETE` ist nur für `done`, `failed` oder `canceled` erlaubt; ein laufender
  Job muss zuerst abgebrochen werden (`409`).
- `DELETE` entfernt auch das Job-Verzeichnis mit allen Chunks.

### 5.6 Synchron: `POST /v1/tts`

Nimmt denselben Body wie `POST /v1/jobs`, wartet bis zu `SYNC_TIMEOUT_S`
und liefert dann direkt die Audiodatei (Content-Type passend zum Format,
`Content-Disposition: attachment`).

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/tts \
  -H 'Content-Type: application/json' \
  -d '{"model":"omnivoice","voice":"default","text":"Ein kurzer Satz.","chunk":false}' \
  -o kurz.wav
```

Antworten:

| Code | Bedeutung |
|---|---|
| `200` | fertige Datei im Body |
| `202` | Job läuft nach dem Timeout noch; Body = JobInfo mit `status_url` |
| `409` | Job wurde abgebrochen |
| `500` | Job fehlgeschlagen (Body enthält `error` und `id`) |

Für lange Hörbuch-Texte ist die asynchrone Job-API die bessere Wahl, weil
Reverse-Proxies und Clients oft keine 30-Minuten-Verbindungen mögen.

## 6. Modelle und Stimmen

### 6.1 Aktuelle Modelle

| API-Name | Label | Backend | Model-ID | Klonen | Stimme | Chunk-Zeichen | Concat | Format | Timeout |
|---|---|---|---|---|---|---|---|---:|---:|---:|
%%MODEL_ROWS%%

`Chunk-Zeichen = aus` bedeutet, dass der ganze Text in einem Request gesendet
wird. Die Werte lassen sich pro Request überschreiben.

### 6.2 Geschwindigkeit (Speed-Test)

Gemessen am 2026-12-19 auf diesem Host (Vulkan/audio.cpp, ein Request,
identischer deutscher Text mit rund 190 Zeichen, kein Chunking). Sequenziell
gemessen, ein Warm-up-Lauf verworfen. **Wandzeit** ist die reine
Synthesezeit, **Audio** die Laenge der fertigen Datei und **RTF**
(Echtzeit-Faktor) = Audio / Wandzeit. Werte unter 1,0 sind schneller als die
Aufnahme lang ist.

| Modell | Wandzeit | Audio | RTF |
|---|---:|---:|---:|
| `qwen3-base` | 6,5 s | 11,44 s | 0,57 |
| `omnivoice` | 7,0 s | 14,23 s | **0,49** |
| `voxtral-4b` | 8,0 s | 12,80 s | 0,63 |
| `higgs` | 11,0 s | 12,56 s | 0,88 |
| `fish-s2` | 21,0 s | 11,98 s | 1,75 |

Ergebnis: `qwen3-base` antwortet am schnellsten, `omnivoice` erzeugt pro
Sekunde Rechenzeit die meiste Sprachausgabe. `fish-s2` ist mit Abstand am
langsamsten. Die beiden VoxCPM2-Eintraege antworteten beim Test gar nicht
und wurden entfernt (Abschnitt 6.3). Die API quantisiert Antworten auf 0,5 s;
die Werte haben daher rund ±0,5 s Unsicherheit.

### 6.3 Nicht nutzbare Modelle

Die folgenden Einträge sind bewusst **nicht** in `MODELS` enthalten und werden
von der API nicht angeboten. Sie bleiben hier dokumentiert, damit sie nicht
versehentlich wieder aufgenommen werden.

| Modell | Label | Entfernt | Grund | Alternative |
|---|---|---|---|---|
%%UNUSABLE_ROWS%%

### 6.4 Voice-Bibliothek (Zero-Shot-Cloning)

Alle Cloning-Modelle nutzen einen zentralen Ordner (`VOICES_DIR`, im Container
`/voices`, im Projekt `./voices`). Jede Stimme besteht aus zwei Dateien mit
gleichem Namen:

| Datei | Inhalt |
|---|---|
| `<name>.<audio>` | Referenzaudio: WAV, MP3, FLAC, M4A, OGG oder AAC (5–30 s) |
| `<name>.txt` | exaktes Transkript des gesprochenen Inhalts (UTF-8) |

Beispiel:

```text
voices/
├── default.wav
├── default.txt
├── meine_stimme.mp3
└── meine_stimme.txt
```

Nicht-WAV-Dateien werden für audio.cpp einmalig per ffmpeg in
`VOICE_CACHE_DIR` (`/voice-cache/<name>.wav`) konvertiert. Die Originaldatei
bleibt unverändert; der Cache ist ableitbar und kann gelöscht werden. WAV wird
direkt verwendet (keine Konvertierung).

Der Referenztext wird automatisch aus `<name>.txt` gelesen und an die Engine
übergeben. Bei fehlender oder leerer Textdatei wird die Stimme als
`ready: false` gelistet und für Cloning-Modelle abgelehnt
(`VOICE_TEXT_REQUIRED=true`).

**Alle Stimmen auflisten:**

```bash
curl -s http://localhost:%%API_PORT%%/v1/voices | jq
curl -s http://localhost:%%API_PORT%%/v1/voices/default | jq
```

Antwort (gekürzt):

```json
{
  "count": 4,
  "directory": "/voices",
  "text_required": true,
  "voices": [
    {
      "name": "default",
      "audio": "default.wav",
      "audio_format": "wav",
      "text": "default.txt",
      "transcript": "Guten Tag. Dies ist die Standardstimme ...",
      "text_chars": 225,
      "ready": true,
      "error": null
    }
  ]
}
```

**Stimmen pro Modell:**

```bash
curl -s http://localhost:%%API_PORT%%/v1/models/higgs/voices | jq
curl -s http://localhost:%%API_PORT%%/v1/models/voxtral-4b/voices | jq
```

- Cloning-Modelle (`cloning: true`) listen **alle** Stimmen aus `VOICES_DIR`
  (`source: "voices"`) und akzeptieren jeden Namen im Request-Feld `voice`.
- Voxtral 4B klont nicht und nutzt die eingebauten Stimmen aus
  `MODEL_VOXTRAL_4B_VOICES` (`source: "config"`).
- Neue Audio/TXT-Paare werden von audio.cpp **ohne Neustart** erkannt; die API
  scannt den Ordner bei jeder Anfrage.

**Verwendung im Request:**

```bash
curl -s -X POST http://localhost:%%API_PORT%%/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","voice":"default","text":"Ein kurzer Beispielsatz."}'
```

Wird `voice` weggelassen, gilt `MODEL_*_VOICE` (Standardstimme des Eintrags).
Der Name wird ohne `.wav` angegeben; `.wav` wird zur Bequemlichkeit akzeptiert.
Bei unbekannter Stimme oder fehlendem Transkript antwortet die API mit `422`
und listet die verfügbaren Stimmen in `detail.available`.

**Neue Stimme hinzufügen:**

1. `voices/meine_stimme.wav` (PCM WAV) ablegen.
2. Exakten Text nach `voices/meine_stimme.txt` schreiben.
3. `curl -s .../v1/voices` prüfen und sofort verwenden:
   `{"model":"higgs","voice":"meine_stimme","text":"..."}`.

Für Voxtral ist keine Voice-Datei nötig; dort gilt die Liste der eingebauten
Stimmen.

### 6.5 Aktuelle Werte je Modell

Diese Blöcke zeigen die vollständige, wirksame Konfiguration jedes Modells
(inkl. `extra`). Sie sind die Referenz für alle Modell-Einstellungen.

%%MODEL_BLOCKS%%

## 7. Chunking, Concat, ASR-Prüfung und Normalisierung

### 7.1 Chunking

- `chunk=true` teilt zuerst an Satzgrenzen (`. ! ? …`), wenn danach ein
  Großbuchstabe, Anführungszeichen oder eine öffnende Klammer folgt.
- Ist ein einzelner Satz länger als `chunk_chars`, wird er an der letzten
  Wort-, Komma-, Semikolon- oder Doppelpunktgrenze im Fenster getrennt.
- `chunk=false` oder `chunk_chars=0` sendet den gesamten Text als einen Chunk.
- Die Anzahl steht bereits in der ersten Job-Antwort (`progress.chunks_total`).

### 7.2 Concat

- `concat=true`: Chunks werden mit `pause_ms` Stille verbunden.
  Die Pause wird als mono-Signal in der Samplerate des ersten Chunks erzeugt.
- `concat=false`: Es entsteht ein ZIP mit allen Chunks und `chunks.json`.
  `normalize` wird in diesem Fall **nicht** angewandt.
- `chunk=false`: `concat` ist ohne Wirkung; es entsteht eine Einzeldatei.

### 7.3 ASR-Prüfung (`verify`)

- `verify=true` lässt jeden Chunk über `ASR_URL` transkribieren
  (Whisper-Webservice, `POST /asr` mit `language`, `task=transcribe`).
- Der WER wird gegen den Chunk-Text berechnet.
- Liegt der WER über `verify_threshold`, wird der Chunk bis zu `retries`-mal
  wiederholt; der Versuch mit dem niedrigsten WER wird verwendet.
- Bei Wiederholungen wird – falls nicht in `extra` gesetzt – ein Seed
  (`1000 + chunk*17 + versuch`) mitgegeben.
- Ist die ASR nicht erreichbar, bricht der Job **nicht** ab: es gibt eine
  Warnung in `warnings`, und der erste Versuch wird verwendet.
- `chunks[].wer` und `chunks[].attempts` dokumentieren das Ergebnis.

### 7.4 Normalisierung

- `normalize=true` wendet ffmpeg `loudnorm` auf die fertige Datei an
  (`NORMALIZE_LUFS`, `NORMALIZE_TP`, `NORMALIZE_LRA`).
- Die Samplerate bleibt erhalten (kein Hochskalieren auf 192 kHz).
- Bei `concat=false` (ZIP) werden die Chunks nicht normalisiert.
- Schlägt die Normalisierung fehl, bleibt die Datei unnormalisiert und der
  Job erhält eine Warnung.

### 7.5 Formate

`format` kann pro Request gesetzt werden: `wav`, `mp3`, `flac`, `ogg`.
Die Konvertierung erfolgt nach Concat und Normalisierung per ffmpeg.
`wav` bleibt PCM 16-bit, mono; die Samplerate der Engine bleibt erhalten.

## 8. Konfiguration (`.env`)

Alle Einstellungen liegen in der `.env` im Projektverzeichnis. Nach Änderungen
muss die API neu erzeugt werden:

```bash
make restart          # docker compose up -d --no-build
```

### 8.1 Globale Einstellungen (aktuelle Werte)

| Variable | Aktuell | Bedeutung |
|---|---|---|
%%GLOBAL_ROWS%%

Zusätzliche Deployment-Variablen (nur Compose, nicht von der API gelesen):

| Variable | Aktuell | Bedeutung |
|---|---|---|
| `API_PORT` | `%%API_PORT%%` | Host-Port, der auf API-Port 8000 gemappt wird |
| `MODELS_ROOT` | `%%MODELS_ROOT%%` | Host-Pfad der Modellgewichte, read-only nach `/models` gemountet |

### 8.2 Einstellungen pro Modell

Jeder Eintrag in `MODELS` (Komma-Liste) hat folgende Variablen. Der Präfix
ist `MODEL_` + Slug in Großbuchstaben, wobei alle Zeichen außer `A-Z` und
`0-9` zu `_` werden. Beispiel: `fish-s2` → `MODEL_FISH_S2_*`.

| Suffix | Typ | Bedeutung |
|---|---|---|
| `_ENABLED` | bool | Modell in der API anbieten (`false` = ausblenden) |
| `_LABEL` | string | Anzeigename |
| `_BACKEND` | string | `audiocpp` |
| `_MODEL_ID` | string | Modell-ID der Engine (z. B. `higgs3`) |
| `_CLONING` | bool | Zero-Shot-Cloning (`true` = Stimme aus `VOICES_DIR`; `false` = eingebaute Stimmen) |
| `_VOICE` | string | Standardstimme (Name aus `voices/`; Voxtral: eingebaute ID) |
| `_VOICES` | CSV | Optionale statische Stimmenliste (überschreibt Engine-Abfrage) |
| `_LANGUAGE` | string | Sprache für die ASR-Prüfung (Default `de`) |
| `_CHUNK` | bool | Chunking an/aus |
| `_CHUNK_CHARS` | int | Maximale Zeichen pro Chunk (0 = nicht teilen) |
| `_CONCAT` | bool | Chunks zu einer Datei verbinden (bei `CHUNK=true`) |
| `_PAUSE_MS` | int | Pause zwischen Chunks in ms |
| `_VERIFY` | bool | ASR-Prüfung an/aus |
| `_VERIFY_THRESHOLD` | float | Maximaler WER (0–1) |
| `_RETRIES` | int | Wiederholungen pro Chunk (0–10) |
| `_MAX_TOKENS` | int | Token-Limit pro Engine-Request |
| `_NORMALIZE` | bool | Loudness-Normalisierung |
| `_FORMAT` | string | `wav`, `mp3`, `flac`, `ogg` |
| `_TIMEOUT_S` | int | Engine-Timeout pro Chunk in Sekunden |
| `_EXTRA_JSON` | JSON-Objekt | Zusatzfelder, die an jede Engine-Anfrage angehängt werden |

Beispiele:

```dotenv
# Fish ohne Chunking, direkt eine Datei
MODEL_FISH_S2_CHUNK=false
MODEL_FISH_S2_CONCAT=true

# OmniVoice mit eigener Referenzstimme
MODEL_OMNIVOICE_VOICE=default

# Higgs mit ASR-Prüfung und drei Versuchen
MODEL_HIGGS_VERIFY=true
MODEL_HIGGS_RETRIES=3
MODEL_HIGGS_VERIFY_THRESHOLD=0.15

# Voxtral-Stimmenliste (statisch)
MODEL_VOXTRAL_4B_VOICES=de_female,casual_male,casual_female,neutral_male,neutral_female,de_male
```

### 8.3 `extra` / engine-spezifische Felder

`extra` wird unverändert an die Engine-Anfrage angehängt. Verifiziert ist
`seed` (audio.cpp); weitere Felder sind engine-abhängig. Beispiele:

```json
{"extra": {"seed": 42}}
```

```json
{"extra": {"speaking_rate": 0.95}}
```

Bei audio.cpp werden die `extra`-Felder direkt in den Request übernommen;
ein ungültiges Feld führt zu einem Job-Fehler mit der Engine-Meldung.

### 8.4 Compose und Container

| Bereich | Aktuell | Bedeutung |
|---|---|---|
| Services | `api`, `audiocpp` | ein Compose-File, zwei Container |
| API-Port | `%%API_PORT%%:8000` | einziger nach außen veröffentlichter Port |
| API-Image | `tts-api:latest` | FastAPI-Orchestrator (dieses Projekt) |
| audio.cpp-Image | `ghcr.io/0xshug0/audio.cpp:full-vulkan` | GGUF-Server für Higgs, Voxtral, OmniVoice, Qwen3, Fish |
| Modell-Volume | `%%MODELS_ROOT%%:/models:ro` | Gewichte, read-only |
| Voice-Bibliothek | `./voices:/voices:ro` | `<name>.<audio>` + `<name>.txt` (zentral, hot-reload) |
| Voice-Cache | `./voice-cache:/voice-cache` | WAV-Konvertierungen fuer MP3/FLAC/… |
| audio.cpp-Config | `./config/server.json:/config/server.json:ro` | Modellliste des GGUF-Servers |
| Output | `./output:/output` | Jobs, Chunks, fertige Dateien |
| GPU audio.cpp | `/dev/dri` | Vulkan |
| Gruppen | `983`, `987` | video/render (bei anderer Hardware anpassen) |

Wichtige Befehle:

| Befehl | Wirkung |
|---|---|
| `make build` | API-Image bauen |
| `make up` | Stack mit vorhandenen Images starten |
| `make restart` | `.env`-Änderungen anwenden (Container neu erzeugen) |
| `make logs` | API-Logs verfolgen |
| `make health` | Health inkl. Backends |
| `make smoke` | kurzer End-to-End-Test |
| `make down` | Stack stoppen |

### 8.5 Neues Modell hinzufügen

1. Slug in `MODELS` ergänzen, z. B. `higgs-kurz`.
2. Block `MODEL_HIGGS_KURZ_*` anlegen (Backend, Model-ID, Stimme, Verhalten).
3. Für eine neue Engine zusätzlich `config/server.json` (audio.cpp) ergänzen.
4. `make restart`; danach `curl -s .../v1/models | jq` prüfen.

## 9. Vollständige curl-Beispiele

### 9.1 Asynchron mit Fortschritt

```bash
BASE=http://localhost:%%API_PORT%%

ID=$(curl -s -X POST "$BASE/v1/jobs" \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Ein kurzer Beispielsatz. Ein zweiter Satz folgt."}' \
  | jq -r .id)

while true; do
  J=$(curl -s "$BASE/v1/jobs/$ID")
  echo "$J" | jq -r '"\(.status) \(.phase) \(.progress.percent)% (\(.progress.chunks_done)/\(.progress.chunks_total))"'
  S=$(echo "$J" | jq -r .status)
  [ "$S" = done ] || [ "$S" = failed ] || [ "$S" = canceled ] && break
  sleep 2
done

curl -f -o ausgabe.wav "$BASE/v1/jobs/$ID/audio"
```

### 9.2 Nur Chunks als ZIP

```bash
ID=$(curl -s -X POST "$BASE/v1/jobs" \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-base","text":"Erster Satz. Zweiter Satz. Dritter Satz.","chunk_chars":20,"concat":false}' \
  | jq -r .id)
# ... warten ...
curl -f -o chunks.zip "$BASE/v1/jobs/$ID/audio"
unzip -l chunks.zip
```

### 9.3 Bestimmte Stimme und Format

```bash
curl -s -X POST "$BASE/v1/tts" \
  -H 'Content-Type: application/json' \
  -d '{"model":"voxtral-4b","text":"Guten Tag.","voice":"casual_male","format":"mp3","chunk":false}' \
  -o voxtral.mp3
```

### 9.4 ASR-Prüfung

```bash
curl -s -X POST "$BASE/v1/jobs" \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Ein Satz. Noch ein Satz.","chunk_chars":200,"verify":true,"retries":2}' \
  | jq
```

Danach in `chunks[]` `wer` und `attempts` prüfen.

### 9.5 Health und Modelle

```bash
curl -s "$BASE/health" | jq
curl -s "$BASE/v1/models" | jq
curl -s "$BASE/v1/voices" | jq
curl -s "$BASE/v1/models/fish-s2/voices" | jq
```

## 10. Betrieb, Speicherung und Aufräumen

- Jobs liegen unter `OUTPUT_DIR` (Container `/output`, Host `./output`).
  Pro Job: `job.json`, `chunks/0001.wav`, …, `final.<format>` oder `final.zip`.
- `JOB_RETENTION_DAYS > 0` löscht fertige/fehlgeschlagene/abgebrochene Jobs
  stündlich, sobald sie älter sind.
- Ein API-Neustart lässt fertige Jobs und Dateien unangetastet. Jobs, die beim
  Neustart `queued` oder `running` waren, werden als `failed` mit
  „Durch Neustart der API unterbrochen“ markiert.
- `WORKERS=1` ist die sichere Voreinstellung: audio.cpp lädt immer nur ein
  Modell, zwei parallele Jobs konkurrieren darum.
- Der audio.cpp-Server lädt immer nur ein Modell (`max_loaded_models: 1`).
  Modellwechsel innerhalb eines Jobs sind selten; Chunks eines Jobs nutzen
  dasselbe Modell.

## 11. Fehlercodes

| Code | Bedeutung |
|---|---|
| `200` | OK (Datei oder JSON) |
| `202` | Job angelegt bzw. Sync-Job läuft noch |
| `400` | ungültiger Request |
| `401` | API-Key fehlt/falsch |
| `404` | Job, Modell oder Chunk nicht gefunden |
| `409` | Job noch nicht fertig, Modell deaktiviert, laufender Job löschen, Sync abgebrochen |
| `410` | Datei/Chunk nicht mehr vorhanden |
| `413` | Text länger als `MAX_TEXT_CHARS` |
| `422` | Validierungsfehler (Feld, Typ, Format, unbekanntes Feld) |
| `500` | Job fehlgeschlagen (Sync) |
| `502` | Backend-Fehler, z. B. Stimmenliste nicht abrufbar |
| `503` | Backend fehlt/nicht erreichbar |

Bei Job-Fehlern steht die konkrete Ursache in `error`; die Antwort enthält
zusätzlich die Job-ID, sodass Teil-Chunks weiter untersucht werden können.

## 12. Troubleshooting

### Unbekannte Voice / `voice` wird abgelehnt

`GET /v1/voices` prüfen. Die Antwort enthält `ready` und `error`; bei
`ready: false` fehlt die `<name>.txt` oder sie ist leer. Der Name wird ohne
`.wav` angegeben (mit `.wav` wird er ebenfalls akzeptiert).

### Neue Stimme erscheint nicht

Prüfen, ob das Paar im gemounteten Ordner liegt (`VOICES_DIR`, Host
`./voices`). audio.cpp und die API scannen pro Anfrage. Bei einem anderen
Mount-Pfad `make restart` ausführen.

### MP3/FLAC/OGG-Voice schlägt fehl

Nicht-WAV-Dateien werden nach `VOICE_CACHE_DIR` (`/voice-cache`) konvertiert.
Das Verzeichnis muss für die API schreibbar sein, und `ffmpeg` muss im
API-Image vorhanden sein. Die konkrete Ursache steht im Job unter `error`.
Der Cache kann jederzeit gelöscht werden; er wird neu erzeugt.

### Voxtral akzeptiert keine Cloning-Stimmen

Voxtral klont nicht. Es nutzt die eingebauten Stimmen aus
`MODEL_VOXTRAL_4B_VOICES` (`de_female`, `casual_male`, …). Diese Liste steht
in `GET /v1/models/voxtral-4b/voices`.

### `503 ... busy ... wedged` von audio.cpp

Der Server hängt an einer Inferenz. Die API bricht den Job nach dem
Engine-Timeout ab. Server neu starten:

```bash
docker compose restart audiocpp
```

Teil-Chunks bleiben unter `output/<job-id>/chunks/` erhalten.

### Kein Audio / `410`

Die Datei wurde manuell gelöscht oder per `JOB_RETENTION_DAYS` entfernt.
Der Job-Status bleibt `done`, der Download liefert aber `410`.

### `verify=true`, aber keine ASR

`ASR_URL` prüfen. Im Compose-Netz ist der Host über
`host.docker.internal` erreichbar (`extra_hosts` ist gesetzt). Ohne ASR läuft
der Job mit Warnung weiter.

### Modell fehlt

`MODEL_*_ENABLED=true` und `MODELS` prüfen; danach `make restart`.
Für audio.cpp zusätzlich den Eintrag in `config/server.json` prüfen.

### Port belegt

`API_PORT` in der `.env` ändern und `make restart`.

### GPU-Gruppen

Die Compose-Datei nutzt `group_add: 983,987` (video/render). Bei anderer
Hardware die IDs mit `docker compose exec audiocpp id` prüfen und anpassen.

## 13. Modell-Zuordnung und Lizenzen

Zuordnung (so bestätigt):

- „Qwen4-TTS 1.7B Base“ → **Qwen3-TTS 1.7B Base** (`qwen3-base`).
- Die VoxCPM2-Einträge (`voxcpm2-python`, `voxcpm2-gguf`) wurden am
  2026-12-19 ausgebaut; siehe Abschnitt 6.3.
- Voxtral 4B kann nicht klonen; die Stimme kommt aus der eingebauten Liste.
- Alle Cloning-Modelle nutzen dieselbe zentrale Voice-Bibliothek (`voices/`);
  `voice` ist der Name ohne `.wav`. Der Referenztext kommt aus `<name>.txt`.

Lizenzen (Stand der Lab-Notizen, vor Produktion prüfen):

- **Higgs Audio v3**, **Fish Audio S2 Pro**, **Voxtral 4B** (CC BY-NC) und
  **OmniVoice**: nur Forschung / nicht-kommerziell.
- **Qwen3-TTS**: Apache 2.0, kommerziell nutzbar.
- Die entfernten VoxCPM2-Varianten waren Apache 2.0 (kommerziell nutzbar),
  sind aber nicht mehr im Projekt.

## 14. Support-Pfade

| Pfad | Inhalt |
|---|---|
| `/docu` | diese Dokumentation (Markdown) |
| `/docu.txt` | dieselbe Dokumentation als Plaintext |
| `/docs` | interaktive Swagger UI |
| `/openapi.json` | OpenAPI-Schema für Generatoren |
| `/health` | Status von API und Engines |
| `/v1/models` | aktuelle Modell- und Default-Konfiguration |

Viel Erfolg – und wenn ein Feld fehlt: Die Doku wird aus derselben
Konfiguration erzeugt, die auch die API verwendet. Ein Blick in
`/v1/models/{name}` zeigt den vollständigen, wirksamen Stand.
"""
