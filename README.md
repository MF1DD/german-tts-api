# TTS-API (Deutsch)

Ein Docker-Compose-Projekt, das deutsche TTS-Modelle hinter einer einheitlichen
HTTP-API bündelt. Ein Request übergibt **Modell + Text**; die API chunkt den
Text bei Bedarf, synthetisiert jeden Chunk, prüft optional per ASR, fügt die
Teile mit Pausen zusammen, normalisiert die Loudness und stellt die fertige
Datei bereit. Lange Jobs laufen asynchron mit Fortschrittsanzeige.

Das Compose-File startet und verwaltet alle benötigten Engines selbst.

## Architektur

```
┌─────────────┐   HTTP    ┌──────────────────────┐
│  Client     │ ────────► │  api (FastAPI)       │  Port 8300
└─────────────┘           │  Jobs, Chunking,     │
                          │  ffmpeg, Status      │
                          └──────────┬───────────┘
                                     │
                          ┌──────────▼───────────┐
                          │ audiocpp (Vulkan)    │
                          │ higgs3, voxtral,     │
                          │ omnivoice, qwen3,    │
                          │ fish-s2              │
                          └──────────────────────┘
```

- **api** – Orchestrator, einziger nach außen veröffentlichter Port (`8300`).
- **audiocpp** – ein gemeinsamer GGUF-Server für Higgs, Voxtral, OmniVoice,
  Qwen3-TTS und Fish Audio S2; lädt immer nur ein Modell.

Die Modellgewichte liegen unter `./models` (oder einem eigenen Pfad) und werden
read-only gemountet (`MODELS_ROOT` in der `.env`) – siehe
[docs/models.md](docs/models.md). Die Referenzstimmen liegen unter `voices/` als
Paar `<name>.<audio>` + `<name>.txt` und werden von allen Cloning-Modellen
gemeinsam genutzt – siehe [docs/voices.md](docs/voices.md).

## Voraussetzungen

- **GPU-Betrieb (Standard):** Linux mit **Vulkan-fähiger GPU** (AMD oder Intel
  über `/dev/dri`). Der mitgelieferte audio.cpp-Build ist ein Vulkan-Image;
  **NVIDIA ist nicht abgedeckt**.
- **CPU-Betrieb:** ohne GPU lauffähig, aber deutlich langsamer. Dafür die
  CPU-Override-Compose verwenden (siehe [Container und Plattform](#container-und-plattform)).
- Docker + Docker Compose v2
- ca. **60 GB** freier Platz für die Modellgewichte
- Die Render-/Video-Gruppen-IDs des Hosts (`GID_RENDER`, `GID_VIDEO` in `.env`),
  ermitteln mit:
  ```bash
  stat -c '%g' /dev/dri/renderD128   # GID_RENDER
  stat -c '%g' /dev/dri/card0        # GID_VIDEO
  ```
  Die UID/GID des Host-Users (`TTS_UID`, `TTS_GID`) bei Bedarf mit `id -u` /
  `id -g` setzen.

## Container und Plattform

Der Stack besteht aus **zwei Containern**:

| Service | Aufgabe | Architektur |
|---|---|---|
| `api` | FastAPI-Orchestrator (`python:3.12-slim`) | linux/amd64 + linux/arm64 (lokal gebaut) |
| `audiocpp` | TTS-Engine `ghcr.io/0xshug0/audio.cpp:full-vulkan` | linux/amd64 + linux/arm64 (Vulkan **oder** CPU) |

Die `api` ist plattformunabhängig (Python/FastAPI). Der GPU-Pfad von
`audiocpp` benötigt Linux mit Vulkan und `/dev/dri`; auf macOS, Windows oder
Systemen ohne GPU funktioniert der Stack über die CPU-Override-Datei:

```bash
# GPU (Standard, Linux + Vulkan):
docker compose up -d --build

# CPU (überall, wo Docker läuft; deutlich langsamer):
docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build
```

Auf dem Host müssen keine Python-Pakete installiert werden; alles läuft in
Docker. Für den optionalen ASR-Betrieb (`VERIFY=true` bzw. `/v1/audio/transcriptions`)
wird zusätzlich ein Whisper-Dienst unter `ASR_URL` benötigt (nicht Teil der
Compose-Datei).

## Schnellstart

```bash
git clone https://github.com/MF1DD/german-tts-api.git && cd german-tts-api
cp .env.example .env
# Modellgewichte nach ./models legen (siehe docs/models.md)
make build                    # API-Image bauen
make up                       # Stack starten (GPU/Vulkan)
make health                   # API + Backends prüfen
make smoke                    # kurzer End-to-End-Test (higgs)
```

CPU statt GPU: `make up-cpu` bzw.
`docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build`.

Logs: `make logs` · Status: `make ps` · Stoppen: `make down`

Sofort ohne eigene Stimme loslegen: `qwen3-customvoice` nutzt neun eingebaute
Sprecher und braucht keine Datei in `voices/`.

```bash
curl -s -X POST http://localhost:8300/v1/tts \
  -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-customvoice","voice":"vivian","text":"Hallo Welt."}' \
  -o hallo.wav
```

## OpenAI-Kompatibilität

Die API spricht die OpenAI-Audio-API für die Standard-Endpunkte. Jeder
OpenAI-SDK-Client kann mit `base_url=http://localhost:8300/v1` und einem
beliebigen `api_key` (bzw. `API_KEY` aus der `.env`) genutzt werden:

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:8300/v1", api_key="local")

audio = client.audio.speech.create(
    model="tts-1",          # Alias auf DEFAULT_MODEL (Standard: higgs)
    voice="alloy",          # Standard-Stimme -> Standardstimme des Modells
    input="Guten Tag, hier spricht die lokale TTS-API.",
    response_format="mp3",
)
audio.write_to_file("hallo.mp3")
```

### Standard-Endpunkte

| Endpoint | Beschreibung |
|---|---|
| `POST /v1/audio/speech` | TTS; `model`, `input`, `voice`, `response_format` (`mp3`, `opus`, `aac`, `flac`, `wav`, `pcm`), `speed`/`instructions` werden akzeptiert und ignoriert |
| `GET /v1/models` | OpenAI-Modellliste (`object: "list"`, `data: [{id, object, created, owned_by}]`) |
| `GET /v1/models/{model}` | Ein Modell (Standardfelder + Erweiterungs-Metadaten) |
| `POST /v1/audio/transcriptions` | Speech-to-Text über `ASR_URL` (Multipart: `file`, `model`, `language`, `prompt`, `response_format`, `temperature`) |
| `POST /v1/audio/translations` | Speech-to-Text nach Englisch über `ASR_URL` |

`/v1/audio/transcriptions` und `/v1/audio/translations` unterstützen
`response_format`: `json`, `text`, `srt`, `verbose_json`, `vtt` und benötigen
einen erreichbaren Whisper-Dienst unter `ASR_URL`. Der Modellname wird
akzeptiert (z. B. `whisper-1`); das Backend ist immer `ASR_URL`.

### Modell- und Stimmen-Aliase

- `DEFAULT_MODEL` (Standard: erstes aktives Modell aus `MODELS`, Beispiel `higgs`)
- `MODEL_ALIASES` (Standard: `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts` → `DEFAULT_MODEL`)
- `OPENAI_VOICE_MAP` (z. B. `alloy=meine_stimme,nova=andere_stimme`);
  ohne Mapping nutzen die Standard-Stimmen `alloy`, `echo`, `fable`, `onyx`,
  `nova`, `shimmer`, … die Standardstimme des gewählten Modells.
- Fehler unter `/v1/*` kommen im OpenAI-Format:
  `{"error": {"message", "type", "param", "code"}}`.

Die Standard-Endpunkte sind um projekt-eigene **Erweiterungen** ergänzt:
asynchrone Jobs (`/v1/jobs`), synchrones `/v1/tts`, Voice-Bibliothek
(`/v1/voices`, `/v1/audio/voices`, `/v1/models/{name}/voices`) und `/health`.
Diese Erweiterungen sind kein OpenAI-Standard und in der Tabelle unten
dokumentiert.

## Modelle

Jeder Eintrag bündelt eine Engine mit Standardverhalten. Die Stimme ist pro
Request frei wählbar; die Spalte **Stimme** zeigt nur den Default.
Der Name in der Spalte **API-Name** wird im Request-Feld `model` verwendet.
Die Voreinstellungen lassen sich pro Request überschreiben (siehe unten).

| API-Name | Engine | Standardstimme | Zero-Shot | Chunking | Concat | Kommerziell | Hinweis |
|---|---|---:|---:|---:|---|---|
| `higgs` | Higgs Audio v3 4B (Vulkan) | `default` | ja | 400 Zeichen | ja | nein | Referenzstimme aus `voices/` |
| `voxtral-4b` | Voxtral 4B (Vulkan) | `de_female` | nein | 500 Zeichen | ja | nein | kein Cloning; 6 eingebaute Stimmen |
| `omnivoice` | OmniVoice (Vulkan) | `default` | ja | 400 Zeichen | ja | nein | bestes Tempo (RTF 0,49) |
| `qwen3-base` | Qwen3-TTS 1.7B Base (Vulkan) | `default` | ja | 500 Zeichen | ja | **ja** | schnellste Antwortzeit |
| `qwen3-customvoice` | Qwen3-TTS 1.7B CustomVoice (Vulkan) | `vivian` | nein | 500 Zeichen | ja | **ja** | 9 eingebaute Sprecher, **keine Voice-Datei nötig** |
| `fish-s2` | Fish Audio S2 Pro (Vulkan) | `default` | ja | 400 Zeichen | ja | nein | langsamstes Modell |

Die Spalte **Kommerziell** bezieht sich auf die Lizenz der Modellgewichte, nicht
auf den Code. Details und Quellen: [docs/models.md](docs/models.md).

## Geschwindigkeit (Speed-Test)

Gemessen am 2026-12-19 auf dem Referenz-Host (Vulkan/audio.cpp, ein Request,
identischer deutscher Text mit rund 190 Zeichen, kein Chunking, jeweils dieselbe
Referenzstimme). Sequenziell gemessen, ein Warm-up-Lauf verworfen. **Wandzeit**
ist die reine Synthesezeit, **Audio** die Länge der fertigen Datei, **RTF**
(Echtzeit-Faktor) = Audio / Wandzeit. Werte unter 1,0 sind schneller als die
Aufnahme lang ist.

| Modell | Wandzeit | Audio | RTF |
|---|---:|---:|---:|
| `qwen3-base` | 6,5 s | 11,44 s | 0,57 |
| `omnivoice` | 7,0 s | 14,23 s | **0,49** |
| `voxtral-4b` | 8,0 s | 12,80 s | 0,63 |
| `higgs` | 11,0 s | 12,56 s | 0,88 |
| `fish-s2` | 21,0 s | 11,98 s | 1,75 |

**`qwen3-base` antwortet am schnellsten**, `omnivoice` erzeugt pro Sekunde
Rechenzeit die meiste Sprachausgabe. `fish-s2` ist mit Abstand am langsamsten.
Die API quantisiert Antworten auf 0,5 s; die Werte haben daher rund ±0,5 s
Unsicherheit. Die Zahlen sind host- und hardwareabhängig.

## Nicht nutzbar / ausgebaut

Diese Einträge sind bewusst **nicht** in `MODELS` und werden von der API nicht
angeboten. Sie bleiben hier dokumentiert, damit sie nicht versehentlich wieder
aufgenommen werden.

| Modell | Label | Entfernt | Grund | Alternative |
|---|---|---|---|---|
| `voxcpm2-python` | VoxCPM2 Python (ROCm/PyTorch, 48 kHz) | 2026-12-19 | Speed-Test: eigener Python/ROCm-Dienst antwortete nicht (Backend-Container nicht gestartet, HTTP 500) und war der langsamste Kandidat. | `omnivoice` oder `qwen3-base` |
| `voxcpm2-gguf` | VoxCPM2 GGUF (Vulkan) | 2026-12-19 | Speed-Test: audio.cpp lehnt gecachte Voice-IDs ab („VoxCPM2 C++ session requires speaker reference audio, not a cached voice id“), HTTP 500 bei jedem Versuch. | `qwen3-base` oder `omnivoice` |

Hinweise zur Modell-Zuordnung (so bestätigt):

- „Qwen4-TTS 1.7B Base“ → **Qwen3-TTS 1.7B Base** (GGUF im audio.cpp-Server).
- Modellnamen enthalten keine Stimme mehr; die Stimme wird pro Request über
  `voice` gewählt. Die Spalte „Standardstimme“ ist nur der Default.
- Voxtral kann nicht klonen. Verfügbare eingebaute Stimmen:
  `de_female`, `casual_male`, `casual_female`, `neutral_male`, `neutral_female`,
  `de_male` (per `voice` im Request oder `MODEL_VOXTRAL_4B_VOICE` änderbar).
- `qwen3-customvoice` klont ebenfalls nicht und nutzt die eingebauten Sprecher
  `aiden`, `dylan`, `eric`, `ono_anna`, `ryan`, `serena`, `sohee`, `uncle_fu`,
  `vivian` (per `voice` oder `MODEL_QWEN3_CUSTOMVOICE_VOICE` änderbar).

## Voice-Bibliothek (Zero-Shot-Cloning)

Alle Cloning-Modelle nutzen denselben zentralen Ordner `voices/`. Jede Stimme
besteht aus zwei Dateien mit gleichem Namen:

- `<name>.<audio>` – Referenzaudio (WAV, MP3, FLAC, M4A, OGG oder AAC; 5–30 s)
- `<name>.txt` – exaktes Transkript des gesprochenen Inhalts (UTF-8)

```
voices/
├── default.wav     # mitgelieferte Beispielstimme
├── default.txt
├── meine_stimme.mp3
└── meine_stimme.txt
```

Eine Anleitung zum Hinzufügen eigener Stimmen (inkl. Rechte-Hinweis) steht in
[docs/voices.md](docs/voices.md).

Nicht-WAV-Dateien werden für audio.cpp einmalig per ffmpeg nach
`VOICE_CACHE_DIR` (`/voice-cache/<name>.wav`) konvertiert. Die Originaldatei
bleibt unverändert; der Cache ist ableitbar und kann gelöscht werden. WAV wird
direkt verwendet.

Der Referenztext aus `<name>.txt` wird automatisch an die Engine übergeben.
Fehlt die `.txt`, wird die Stimme als `ready: false` gelistet und für
Cloning-Modelle abgelehnt.

```bash
# alle Stimmen inkl. Transkript
curl -s http://localhost:8300/v1/voices | jq

# Stimmen eines Modells
curl -s http://localhost:8300/v1/models/higgs/voices | jq
curl -s http://localhost:8300/v1/models/voxtral-4b/voices | jq

# Modell + Voice + Text
curl -s -X POST http://localhost:8300/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","voice":"default","text":"Ein kurzer Beispielsatz."}'
```

- `voice` ist der Dateiname **ohne** Audio-Endung; `.wav`, `.mp3` usw. werden
  auch akzeptiert.
- Ohne `voice` gilt `MODEL_*_VOICE` (Standardstimme des Eintrags).
- Neue Paare werden von audio.cpp ohne Neustart erkannt; die API scannt den
  Ordner bei jeder Anfrage.
- `voxtral-4b` klont nicht und nutzt die eingebauten Stimmen aus
  `MODEL_VOXTRAL_4B_VOICES`.

## API

Basis-URL: `http://<host>:8300` · Interaktive Doku: `/docs` ·
Vollständige Text-Doku: `/docu` (Markdown) bzw. `/docu.txt` (Plaintext) ·
OpenAPI: `/openapi.json`

Die Doku unter `/docu` wird aus der laufenden Konfiguration erzeugt und
enthält alle Endpunkte, Request-/Response-Felder, Statuswerte, Beispiele und
sämtliche `.env`-Einstellungen inklusive der aktuellen Werte:

```bash
curl -s http://localhost:8300/docu
curl -s http://localhost:8300/docu.txt
```

### Authentifizierung

Ist `API_KEY` in der `.env` gesetzt, muss jeder `/v1/*`-Request den Key
mitschicken – als Header `X-API-Key: <key>` oder `Authorization: Bearer <key>`.
`/health`, `/` und `/docs` bleiben offen. Ist `API_KEY` leer, ist keine Auth aktiv.

### Übersicht

| Methode | Pfad | Zweck |
|---|---|---|
| `POST` | `/v1/jobs` | Job anlegen, `202` + Job-ID |
| `GET` | `/v1/jobs/{id}` | Status, Phase, Fortschritt, Ergebnis |
| `GET` | `/v1/jobs/{id}/audio` | Fertige Datei (WAV/MP3/FLAC/OGG/Opus/AAC/PCM/ZIP) |
| `GET` | `/v1/jobs/{id}/chunks/{n}` | Einzelnen Chunk laden (1-basiert) |
| `GET` | `/v1/jobs` | Jobs auflisten (`?status=`, `?limit=`) |
| `POST` | `/v1/jobs/{id}/cancel` | Job abbrechen |
| `DELETE` | `/v1/jobs/{id}` | Fertigen Job inkl. Dateien löschen |
| `POST` | `/v1/tts` | Synchron: Text rein, Audiodatei raus |
| `GET` | `/v1/models` | OpenAI-Modellliste + Defaults (Legacy-Felder) |
| `GET` | `/v1/models/{name}` | Ein Modell im Detail (inkl. Alias-Auflösung) |
| `GET` | `/v1/models/{name}/voices` | Verfügbare Stimmen des Modells |
| `GET` | `/v1/voices` | Alle Stimmen der zentralen Voice-Bibliothek |
| `GET` | `/v1/voices/{name}` | Eine Stimme inkl. Transkript |
| `POST` | `/v1/audio/speech` | OpenAI-kompatibel: Text rein, Audio raus |
| `POST` | `/v1/audio/transcriptions` | OpenAI-kompatibel: Audio zu Text (Whisper/ASR) |
| `POST` | `/v1/audio/translations` | OpenAI-kompatibel: Audio zu englischem Text |
| `GET` | `/v1/audio/voices` | Erweiterung: Stimmenliste für Music Assistant |
| `GET` | `/health` | API- und Backend-Status + Job-Zähler |
| `GET` | `/docu` | Vollständige Doku (Markdown) |
| `GET` | `/docu.txt` | Vollständige Doku (Plaintext) |

OpenAI-kompatibel sind `/v1/audio/speech`, `/v1/audio/transcriptions`,
`/v1/audio/translations`, `/v1/models` und `/v1/models/{model}`. Alle übrigen
Endpunkte (`/v1/jobs*`, `/v1/tts`, `/v1/voices*`, `/v1/audio/voices`,
`/v1/models/{name}/voices`) sind dokumentierte Erweiterungen dieses Projekts.

### Job anlegen

`POST /v1/jobs`

```bash
curl -s -X POST http://localhost:8300/v1/jobs \
  -H 'Content-Type: application/json' \
  -d '{
    "model": "higgs",
    "text": "Ein kurzer Beispielsatz für die Sprachausgabe."
  }'
```

Antwort `202 Accepted`:

```json
{
  "id": "20261124-131500-1a2b3c4d",
  "model": "higgs",
  "status": "queued",
  "phase": "queued",
  "progress": {
    "percent": 0.0,
    "chunks_done": 0,
    "chunks_total": 0,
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
  "text_chars": 58,
  "chunks": [],
  "result": null,
  "error": null,
  "warnings": [],
  "status_url": "/v1/jobs/20261124-131500-1a2b3c4d",
  "audio_url": null
}
```

#### Request-Felder

| Feld | Typ | Bedeutung |
|---|---|---|
| `model` | string (Pflicht) | API-Name aus der Modelltabelle |
| `text` | string (Pflicht) | Zu sprechender Text |
| `voice` | string | Stimme aus `voices/` (bzw. eingebaute Stimme bei Voxtral/Qwen3-CustomVoice), überschreibt `.env` |
| `chunk` | bool | Chunking an/aus |
| `chunk_chars` | int | Maximale Zeichen pro Chunk (`0` = nicht teilen) |
| `concat` | bool | Chunks zu einer Datei verbinden; `false` → ZIP |
| `pause_ms` | int | Pause zwischen Chunks (Standard 350 ms) |
| `verify` | bool | Chunks per ASR prüfen und ggf. wiederholen |
| `verify_threshold` | float | Maximaler WER für die ASR-Prüfung (0–1) |
| `retries` | int | Wiederholungen pro Chunk bei ASR-Prüfung (0–10) |
| `max_tokens` | int | Maximale Audio-Tokens pro Chunk |
| `normalize` | bool | Loudness-Normalisierung auf −14 LUFS |
| `format` | string | `wav`, `mp3`, `flac`, `ogg`, `opus`, `aac`, `pcm` |
| `language` | string | Sprache für die ASR-Prüfung (Standard `de`) |
| `extra` | object | Backend-spezifische Felder (z. B. `seed`, `cfg_value`) |

Unbekannte Felder werden mit `422` abgelehnt.

### Status und Fortschritt

`GET /v1/jobs/{id}`

```bash
curl -s http://localhost:8300/v1/jobs/20261124-131500-1a2b3c4d | jq
```

Beispiel während der Synthese:

```json
{
  "id": "20261124-131500-1a2b3c4d",
  "model": "higgs",
  "status": "running",
  "phase": "synthesizing",
  "progress": {
    "percent": 48.0,
    "chunks_done": 9,
    "chunks_total": 20,
    "current_chunk": 10,
    "eta_seconds": 112.5
  },
  "chunks": [
    {
      "index": 1,
      "chars": 398,
      "duration_seconds": 25.4,
      "wer": null,
      "attempts": 1,
      "download_url": "/v1/jobs/20261124-131500-1a2b3c4d/chunks/1"
    }
  ],
  "status_url": "/v1/jobs/20261124-131500-1a2b3c4d",
  "audio_url": null
}
```

**Status:** `queued` → `running` → `done` | `failed` | `canceled`

**Phasen:** `queued`, `preparing`, `synthesizing`, `concatenating`,
`normalizing`, `packaging`, `done`, `failed`, `canceled`

`progress.percent` ist der Gesamtfortschritt, `eta_seconds` eine Schätzung aus
der bisherigen Synthesezeit (nur während `synthesizing`). Bei Fehlern steht die
Ursache in `error`; Teil-Chunks bleiben erhalten.

Am Ende:

```json
{
  "status": "done",
  "result": {
    "artifact": "audio",
    "file": "final.wav",
    "format": "wav",
    "duration_seconds": 433.4,
    "sample_rate": 24000,
    "size_bytes": 20803244,
    "generation_seconds": 241.2,
    "rtf": 0.557,
    "download_url": "/v1/jobs/20261124-131500-1a2b3c4d/audio"
  }
}
```

### Audiodatei herunterladen

```bash
curl -s -o beispiel.wav http://localhost:8300/v1/jobs/<id>/audio
# als Download mit Dateinamen im Content-Disposition:
curl -s -OJ 'http://localhost:8300/v1/jobs/<id>/audio?download=true'
```

- `result.artifact = "audio"` → eine Datei im gewünschten Format.
- `result.artifact = "archive"` → ZIP mit allen Chunks und `chunks.json`
  (wenn `chunk=true` und `concat=false`).
- Auf dem Host liegen die Dateien unter `output/<job-id>/final.<format>`
  bzw. `output/<job-id>/final.zip`; die einzelnen Chunks unter
  `output/<job-id>/chunks/`.
- Solange der Job nicht `done` ist: `409` mit aktuellem Status.
- Einzelne Chunks: `GET /v1/jobs/{id}/chunks/1` … `chunks/N` (immer WAV).

### Synchron (kurze Texte)

`POST /v1/tts` wartet bis zu `SYNC_TIMEOUT_S` (Standard 1800 s) und liefert
direkt die Audiodatei:

```bash
curl -s -X POST http://localhost:8300/v1/tts \
  -H 'Content-Type: application/json' \
  -d '{"model":"higgs","text":"Guten Tag, hier spricht die Standardstimme."}' \
  -o hallo.wav
```

Läuft der Job nach dem Timeout noch, kommt `202` mit der Job-Beschreibung
(inkl. `status_url`); danach normal über die Job-API weiterarbeiten. Für lange
Hörbuch-Texte ist die asynchrone Job-API die bessere Wahl.

### Modelle und Stimmen

```bash
curl -s http://localhost:8300/v1/models | jq
curl -s http://localhost:8300/v1/models/fish-s2 | jq
curl -s http://localhost:8300/v1/voices | jq
curl -s http://localhost:8300/v1/models/higgs/voices | jq
```

`/v1/voices` listet den zentralen Ordner `voices/` inkl. Transkript und
`ready`-Status. Cloning-Modelle listen dort alle Stimmen; ihre
`/v1/models/{name}/voices`-Antwort enthält zusätzlich `details` mit den
Transkripten. Voxtral nutzt die statische Liste aus `MODEL_VOXTRAL_4B_VOICES`
(`de_female`, `casual_male`, …).

### Health

`GET /health` (ohne Auth):

```json
{
  "status": "ok",
  "version": "1.0.0",
  "jobs": {"queued": 0, "running": 0, "done": 3, "failed": 0, "canceled": 0},
  "backends": {
    "audiocpp": {"ok": true, "backend": "vulkan", "models": 5, "url": "http://audiocpp:8080"}
  },
  "models": 5
}
```

`status` ist `degraded`, sobald eine Engine nicht antwortet. Jobs werden
trotzdem angenommen und schlagen ggf. mit einer klaren Fehlermeldung fehl.

## Chunking, Concat und ASR-Prüfung

- **Chunking** teilt zuerst an Satzgrenzen (`. ! ? …`), danach an Wort- und
  Kommagrenzen, wenn ein einzelner Satz länger als `CHUNK_CHARS` ist.
- **Concat** fügt die Chunks mit `PAUSE_MS` Stille zusammen. Das Ergebnis wird
  bei `NORMALIZE=true` auf −14 LUFS normalisiert.
- **CONCAT=false** liefert ein ZIP. `NORMALIZE` wird dabei nicht angewandt.
- **CHUNK=false** sendet den ganzen Text in einem Request; `CONCAT` ist dann
  ohne Wirkung.
- **VERIFY=true** transkribiert jeden Chunk über `ASR_URL` (Whisper-
  Webservice), berechnet den WER gegen den Chunk-Text und wiederholt den Chunk
  bis zu `RETRIES`-mal, wenn der WER über `VERIFY_THRESHOLD` liegt. Ist die ASR
  nicht erreichbar, läuft der Job ohne Prüfung weiter und vermerkt eine Warnung.
- Der fertige Job enthält pro Chunk `wer` und `attempts` zur Kontrolle.

## Konfiguration (`.env`)

Alle Einstellungen liegen in `.env`. Nach Änderungen: `make restart`.

### Global

| Variable | Standard | Bedeutung |
|---|---|---|
| `API_PORT` | `8300` | Host-Port der API |
| `API_KEY` | leer | Optionaler API-Key (`X-API-Key`/Bearer) |
| `CORS_ORIGINS` | `*` | Erlaubte Browser-Origins (Komma-Liste) |
| `OUTPUT_DIR` | `/output` | Job-Verzeichnis im Container |
| `TTS_UID` / `TTS_GID` | `1000` / `1000` | Host-UID/GID für die Container-Prozesse und Bind-Mounts |
| `VOICES_DIR` | `/voices` | Zentraler Voice-Ordner (`<name>.<audio>` + `<name>.txt`) |
| `VOICE_TEXT_REQUIRED` | `true` | Transkript aus `<name>.txt` ist Pflicht für Cloning |
| `VOICE_CACHE_DIR` | `/voice-cache` | Cache für WAV-Konvertierungen (MP3/FLAC/…) |
| `WORKERS` | `1` | Parallele Jobs (1 empfohlen, audio.cpp lädt nur ein Modell) |
| `MAX_TEXT_CHARS` | `200000` | Maximale Textlänge |
| `MAX_AUDIO_UPLOAD_MB` | `25` | Maximale Uploadgröße für Transkription/Übersetzung |
| `SYNC_TIMEOUT_S` | `1800` | Wartezeit für `POST /v1/tts` |
| `JOB_RETENTION_DAYS` | `0` | Automatische Löschung fertiger Jobs (0 = nie) |
| `DEFAULT_FORMAT` | `wav` | Fallback-Format |
| `DEFAULT_MODEL` | erstes aktives Modell | Standardmodell für OpenAI-Requests ohne `model` |
| `MODEL_ALIASES` | `tts-1`, `tts-1-hd`, `gpt-4o-mini-tts` → `DEFAULT_MODEL` | OpenAI-Modellnamen → interner Slug |
| `OPENAI_VOICE_MAP` | leer | OpenAI-Stimmen → eigene Stimme (`alloy=Debi_Derryberry,…`) |
| `LOG_LEVEL` | `INFO` | Log-Level |
| `AUDIOCPP_IMAGE` | `ghcr.io/0xshug0/audio.cpp:full-vulkan` | Engine-Image |
| `AUDIOCPP_BACKEND` | `vulkan` | Engine-Backend (`vulkan` oder `cpu`) |
| `AUDIOCPP_DEVICE_PATH` | `/dev/dri` | Host-Gerät für den GPU-Betrieb |
| `AUDIOCPP_DEVICE_ID` | `0` | audio.cpp-Geräte-ID |
| `GID_RENDER` | `983` | Render-Gruppen-ID des Hosts für `/dev/dri` |
| `GID_VIDEO` | `987` | Video-Gruppen-ID des Hosts für `/dev/dri` |
| `BACKEND_AUDIOCPP_URL` | `http://audiocpp:8080` | audio.cpp-Adresse |
| `MODELS_ROOT` | `./models` | Host-Pfad der Modellgewichte (read-only nach `/models`) |
| `ASR_URL` | `http://host.docker.internal:9000/asr` | Whisper-ASR für `VERIFY` sowie `/v1/audio/transcriptions` und `/v1/audio/translations` |
| `ASR_TIMEOUT_S` | `1800` | ASR-Timeout |
| `NORMALIZE_LUFS` | `-14` | Ziel-Lautheit |
| `NORMALIZE_TP` | `-1.5` | True Peak |
| `NORMALIZE_LRA` | `11` | Loudness Range |

### Pro Modell

Jeder Eintrag in `MODELS` hat folgende Variablen (Slug in Großbuchstaben,
Sonderzeichen → `_`):

| Suffix | Beispiel | Bedeutung |
|---|---|---|
| `_ENABLED` | `true` | Modell in der API anbieten |
| `_LABEL` | `Higgs Audio v3 4B` | Anzeigename |
| `_BACKEND` | `audiocpp` | Engine-Backend |
| `_MODEL_ID` | `higgs3` | Modell-ID der Engine |
| `_CLONING` | `true` | Zero-Shot-Cloning aus `voices/`; `false` = eingebaute Stimmen |
| `_VOICE` | `default` | Standardstimme (Name aus `voices/`; Voxtral/Qwen3-CustomVoice: eingebaute ID) |
| `_LANGUAGE` | `de` | Sprache (ASR-Prüfung) |
| `_CHUNK` | `true` | Chunking |
| `_CHUNK_CHARS` | `400` | Zeichen pro Chunk |
| `_CONCAT` | `true` | Zusammenfügen |
| `_PAUSE_MS` | `350` | Pause zwischen Chunks |
| `_VERIFY` | `false` | ASR-Prüfung |
| `_VERIFY_THRESHOLD` | `0.18` | Maximaler WER |
| `_RETRIES` | `1` | Wiederholungen |
| `_MAX_TOKENS` | `4096` | Token-Limit pro Request |
| `_NORMALIZE` | `true` | Loudness-Normalisierung |
| `_FORMAT` | `wav` | Standardformat |
| `_TIMEOUT_S` | `1800` | Engine-Timeout pro Chunk |
| `_EXTRA_JSON` | `{}` | Zusatzfelder für die Engine |
| `_VOICES` | `de_female,casual_male,…` | Statische Stimmenliste für Modelle ohne Cloning (Voxtral, Qwen3-CustomVoice) |

Beispiel: `MODEL_FISH_S2_CHUNK=false` schaltet Chunking für `fish-s2` ab.

### Neues Modell hinzufügen

1. Slug in `MODELS` ergänzen, z. B. `higgs-kurz`.
2. Block `MODEL_HIGGS_KURZ_*` anlegen (Backend, Model-ID, Stimme, …).
3. `make restart`.
4. `curl -s http://localhost:8300/v1/models | jq` prüfen.

Für ein neues Engine-Modell zusätzlich einen Eintrag in `config/server.json`
(audio.cpp) ergänzen und den Container neu starten.

## Projektstruktur

```
tts-api/
├── api/                 FastAPI-Anwendung + Dockerfile
│   └── app/
│       ├── main.py      Endpunkte
│       ├── jobs.py      Queue, Worker, Fortschritt
│       ├── backends.py  audio.cpp-Adapter
│       ├── chunking.py  Satz-Splitter, WER, ASR
│       ├── audio.py     ffmpeg: concat, loudnorm, Konvertierung
│       ├── config.py    .env-Parser + Modell-Registry
│       ├── voices.py    zentrale Voice-Bibliothek (Audio+TXT, WAV-Cache)
│       ├── docu.py     Doku-Generator für /docu
│       └── schemas.py   Request/Response-Modelle
├── config/server.json   Modelle des audio.cpp-Servers
├── voices/              <name>.<audio> + <name>.txt (zentral, hot-reload)
├── voice-cache/         WAV-Konvertierungen (ableitbar, löschbar)
├── client/tts_client.py CLI-Client
├── docs/models.md       Modellquellen und Lizenzen
├── docs/voices.md       Anleitung: eigene Stimmen hinzufügen
├── scripts/smoke.py     End-to-End-Test
├── scripts/voice_test.py Voice-Test (alle/neue Stimmen)
├── scripts/longform_test.py Langformtest gegen alle Modelle
├── output/              Jobs, Chunks, fertige Dateien
├── docker-compose.yml
├── docker-compose.cpu.yml CPU-Override ohne GPU
├── .env / .env.example
├── LICENSE              MIT (nur der Code, nicht die Modellgewichte)
└── Makefile
```

## Client

```bash
# asynchron, mit Fortschritt
python3 client/tts_client.py "Ein kurzer Beispielsatz." --model higgs --out beispiel.wav

# langes Kapitel
python3 client/tts_client.py --file kapitel.txt --model fish-s2 --out kapitel.wav

# nur Chunks als ZIP
python3 client/tts_client.py --file kapitel.txt --model qwen3-base --no-concat --out chunks.zip

# synchron
python3 client/tts_client.py "Kurzer Satz." --model qwen3-base --voice default --sync

# Modelle auflisten
python3 client/tts_client.py --list-models
```

## Langformtest

`scripts/longform_test.py` schickt einen langen Text (Standard: `text.txt` im
Projektwurzelverzeichnis, per `--text-file` änderbar) nacheinander an alle
Modelle, lädt die Audios herunter, prüft den Inhalt per Whisper (WER) und
erzeugt `RESULTS.md`, `index.html` (Player) und `results.json`.

```bash
python3 scripts/longform_test.py                 # alle Modelle, mit ASR
python3 scripts/longform_test.py --no-asr        # ohne WER-Messung
python3 scripts/longform_test.py --models higgs,fish-s2
python3 scripts/longform_test.py --out tests/lauf1   # fortsetzbar
```

Der Lauf ist fortsetzbar: Ein erneuter Aufruf mit demselben `--out` setzt
laufende/fertige Jobs fort und überspringt fertige Modelle. Fortschritt:
`tests/*/status.json`, `run.log` und `index.html` werden während des Laufs
aktualisiert.

## Voice-Test

`scripts/voice_test.py` testet alle Stimmen der zentralen Bibliothek (oder nur
die neuen) mit einem Modell und erzeugt WAVs, `RESULTS.md`, `index.html`
(Player) und `results.json`:

```bash
# alle Stimmen
python3 scripts/voice_test.py --model omnivoice --text-file text.txt

# nur neu hinzugefügte Stimmen
python3 scripts/voice_test.py --model omnivoice --new-only --text-file text.txt

# ohne ASR/WER
python3 scripts/voice_test.py --model omnivoice --new-only --no-asr --text "..."
```

Oder per Make:

```bash
make voicetest MODEL=omnivoice TEXT="..."
```

Optionen: `--voices name1,name2`, `--no-chunk`, `--chunk-chars N`,
`--format wav|mp3|flac|ogg`, `--no-asr`, `--out DIR`.

## Betrieb und Troubleshooting

- **`503 ... busy ... wedged` von audio.cpp:** Der Server hängt an einer
  Inferenz. `docker compose restart audiocpp`. Die API markiert den Job als
  fehlgeschlagen; Teil-Chunks bleiben erhalten.
- **Kein Audio / `410`:** Die Datei wurde manuell gelöscht oder per Retention
  entfernt (`JOB_RETENTION_DAYS`).
- **`409` beim Download:** Job noch nicht `done`; Status abfragen.
- **ASR-Prüfung:** `VERIFY=true` benötigt eine erreichbare Whisper-API unter
  `ASR_URL`. Ohne sie wird ohne Prüfung weitergearbeitet (Warnung im Job).
- **GPU-Gruppen:** Die Compose-Datei nutzt `GID_RENDER`/`GID_VIDEO` aus der
  `.env` (Standard `983`/`987`). Die IDs des Hosts mit
  `docker compose exec audiocpp id` prüfen und in der `.env` anpassen.
- **Kein Vulkan-Gerät:** Der GPU-Stack braucht `/dev/dri` (AMD/Intel); NVIDIA
  wird vom mitgelieferten Vulkan-Image nicht unterstützt. Ohne GPU den
  CPU-Override nutzen: `make up-cpu` bzw.
  `docker compose -f docker-compose.yml -f docker-compose.cpu.yml up -d --build`.
- **Voice fehlt / `422`:** `curl -s http://localhost:8300/v1/voices | jq`
  prüfen. Jede Stimme braucht `<name>.<audio>` und `<name>.txt` in `voices/`
  (bzw. unter `VOICES_DIR`). Neue Paare werden ohne Neustart erkannt.
- **MP3/FLAC/OGG-Voice:** Wird für audio.cpp automatisch nach `VOICE_CACHE_DIR`
  (`/voice-cache`) konvertiert. Das Verzeichnis muss für die API schreibbar
  sein; `ffmpeg` ist im API-Image enthalten. Der Cache kann gelöscht werden.
- **Voxtral / Qwen3-CustomVoice:** klonen nicht; sie nutzen nur die eingebauten
  Stimmen (`MODEL_VOXTRAL_4B_VOICES`, `MODEL_QWEN3_CUSTOMVOICE_VOICES`), nicht
  den `voices/`-Ordner.
- **Modelle fehlen:** `MODELS_ROOT` zeigt standardmäßig auf `./models`. Pfad in
  `.env` anpassen, dann `make up`. Siehe [docs/models.md](docs/models.md).
- **Port belegt:** `API_PORT` in `.env` ändern, dann `make up`.

## Sicherheit und Fairness

- **`API_KEY` leer = keine Authentifizierung.** Für einen öffentlich
  erreichbaren Port immer einen Key setzen (siehe oben) und den Dienst hinter
  einen Reverse-Proxy legen.
- **Voice-Cloning nur mit Rechten.** Klone ausschließlich Stimmen, an denen du
  die nötigen Rechte hast, und weise auf künstlich erzeugte Sprache hin. Keine
  Nachahmung realer Personen zu Täuschungszwecken.
- **Keine Stimmen im Repo.** `voices/` ist von `.gitignore` ausgenommen (außer
  der mitgelieferten `default.*`). Lade keine fremden Stimmaufnahmen hoch.

## Lizenz

Der **Quellcode** dieses Projekts steht unter der **MIT-Lizenz** (siehe
[`LICENSE`](LICENSE)).

**Weiterverwendung ist ausdrücklich erlaubt** – Nutzung, Veränderung und
Weitergabe sind frei, solange der Copyright-Hinweis und der Lizenztext
mitgeführt werden. Bitte nennt das Projekt in abgeleiteten Werken zusätzlich
mit Link auf dieses Repository (Namensnennung:
**MF1DD / german-tts-api**, https://github.com/MF1DD/german-tts-api).

Die **Modellgewichte** werden nicht mitgeliefert und behalten ihre jeweiligen
Lizenzen – die Engine audio.cpp ist Apache-2.0, die Modelle nicht:

- **Nicht kommerziell:** Higgs Audio v3 (Boson Research & Non-Commercial),
  Fish Audio S2 Pro (Fish Audio Research License), Voxtral 4B (CC-BY-NC-4.0),
  OmniVoice (CC-BY-NC).
- **Kommerziell nutzbar:** Qwen3-TTS Base und CustomVoice (Apache-2.0).

Quellen und Stand: [docs/models.md](docs/models.md). Lizenzstand vor
produktivem Einsatz immer selbst prüfen.
