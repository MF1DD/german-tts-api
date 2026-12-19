# Modelle

Diese API lädt ihre Modelle über den [audio.cpp](https://github.com/0xShug0/audio.cpp)-Server.
Die **Gewichte werden nicht mitgeliefert** – du lädst sie einmalig herunter.

## Bezugsquelle

Alle hier genutzten GGUF-Pakete stammen aus dem HuggingFace-Repository
**[audio-cpp/audio.cpp-gguf](https://huggingface.co/audio-cpp/audio.cpp-gguf)**
(ein Sammel-Repository mit allen audio.cpp-Paketen).

```bash
# huggingface-cli (pip install -U "huggingface_hub[cli]")
export MODELS_ROOT=./models
huggingface-cli download audio-cpp/audio.cpp-gguf \
  --local-dir "$MODELS_ROOT" \
  --include "lab/Higgs-Audio-v3-TTS-4B-GGUF/*" \
            "lab/Voxtral-4B-TTS-2603-GGUF/*" \
            "lab/OmniVoice-GGUF/*" \
            "lab/Qwen3-TTS-12Hz-1.7B-Base-GGUF/*" \
            "lab/Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/*" \
            "lab/Fish-Audio-S2-Pro-GGUF/*"
```

## Erwartete Ordnerstruktur

`MODELS_ROOT` (Standard `./models`) wird read-only nach `/models` in den
audio.cpp-Container gemountet. Die Pfade in `config/server.json` beginnen mit
`/models/…`:

```
models/
└── lab/
    ├── Higgs-Audio-v3-TTS-4B-GGUF/
    │   └── higgs-audio-v3-tts-4b-q8_0.gguf
    ├── Voxtral-4B-TTS-2603-GGUF/
    │   └── voxtral-4b-tts-2603-q8_0.gguf
    ├── OmniVoice-GGUF/
    │   └── omnivoice-q8_0.gguf
    ├── Qwen3-TTS-12Hz-1.7B-Base-GGUF/
    │   └── qwen3-tts-12hz-1.7b-base-q8_0_v2.gguf
    ├── Qwen3-TTS-12Hz-1.7B-CustomVoice-GGUF/
    │   └── qwen3-tts-12hz-1.7b-customvoice-q8_0.gguf
    └── Fish-Audio-S2-Pro-GGUF/
        └── fish-audio-s2-pro-q8_0.gguf
```

Platzbedarf: rund **60 GB** für die sechs Pakete (Q8_0).

## Modelle, Lizenzen, kommerzielle Nutzung

Die **Engine** audio.cpp steht unter **Apache-2.0**. Die **Gewichte** behalten
dagegen ihre jeweilige Lizenz:

| API-Name | Engine-Familie | Gewichte | Lizenz | Kommerziell |
|---|---|---|---|---|
| `higgs` | `higgs_audio_tts` | [bosonai/higgs-tts-3-4b](https://huggingface.co/bosonai/higgs-tts-3-4b) | Boson Higgs TTS 3 Research & Non-Commercial | **nein** |
| `voxtral-4b` | `voxtral_tts` | [mistralai/Voxtral-4B-TTS-2603](https://huggingface.co/mistralai/Voxtral-4B-TTS-2603) | CC-BY-NC-4.0 | **nein** |
| `omnivoice` | `omnivoice` | [k2-fsa/OmniVoice](https://huggingface.co/k2-fsa/OmniVoice) | CC-BY-NC | **nein** |
| `qwen3-base` | `qwen3_tts` | [Qwen/Qwen3-TTS-12Hz-1.7B-Base](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-Base) | Apache-2.0 | **ja** |
| `qwen3-customvoice` | `qwen3_tts` | [Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice](https://huggingface.co/Qwen/Qwen3-TTS-12Hz-1.7B-CustomVoice) | Apache-2.0 | **ja** |
| `fish-s2` | `fish_audio` | [fishaudio/s2-pro](https://huggingface.co/fishaudio/s2-pro) | Fish Audio Research License | **nein** |

Stand: 2026-12-19. Die maßgebliche Quelle ist die Lizenz auf der jeweiligen
Modellkarte; audio.cpp führt zusätzlich eine gepflegte Übersicht unter
[docs/model_licenses.md](https://github.com/0xShug0/audio.cpp/blob/main/docs/model_licenses.md).
**Lizenzstand vor produktivem Einsatz immer selbst prüfen.**

Wer kommerziell arbeiten will, nutzt die Qwen3-TTS-Varianten (Apache-2.0) oder
trägt ein eigenes, passend lizenziertes GGUF in `config/server.json` ein.

## Neues Modell ergänzen

1. GGUF-Paket herunterladen (siehe oben) und in `models/lab/…` ablegen.
2. Eintrag in `config/server.json` ergänzen (`id`, `family`, `task`, `mode`,
   `path`) – die Werte stehen im audio.cpp-Modellguide der jeweiligen Familie.
3. Eintrag in `.env` ergänzen: Slug in `MODELS` plus `MODEL_<SLUG>_*`-Block
   (`_BACKEND=audiocpp`, `_MODEL_ID=<id aus server.json>`, …).
4. `make up` – danach `curl -s localhost:8300/v1/models | jq` prüfen.
