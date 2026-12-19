# Eigene Stimmen hinzufügen

Alle Cloning-Modelle (`higgs`, `omnivoice`, `qwen3-base`, `fish-s2`) nutzen eine
gemeinsame Voice-Bibliothek im Ordner `voices/`. Neue Stimmen werden **ohne
Neustart** erkannt – die API scannt den Ordner bei jeder Anfrage.

Die Modelle `voxtral-4b` und `qwen3-customvoice` klonen **nicht**; sie verwenden
fest eingebaute Stimmen und ignorieren diesen Ordner.

## Aufbau einer Stimme

Jede Stimme besteht aus zwei Dateien mit **gleichem Namen**:

| Datei | Inhalt |
|---|---|
| `<name>.<audio>` | Referenzaudio: WAV, MP3, FLAC, M4A, OGG oder AAC |
| `<name>.txt` | exaktes Transkript des gesprochenen Inhalts (UTF-8) |

```
voices/
├── default.wav        # mitgelieferte Beispielstimme
├── default.txt
├── meine_stimme.mp3
└── meine_stimme.txt
```

Regeln:

- Der Name darf nur `A-Z a-z 0-9 . _ -` enthalten und muss mit einem
  Buchstaben oder einer Ziffer beginnen.
- Empfohlene Länge: **5–30 Sekunden** ruhige, saubere Sprache ohne Musik,
  Rauschen oder Hall.
- Das Transkript in `<name>.txt` muss **wortgleich** dem entsprechen, was im
  Audio gesprochen wird. Fehlt oder leert die Datei, gilt die Stimme als
  `ready: false` und wird von Cloning-Modellen abgelehnt
  (`VOICE_TEXT_REQUIRED=true`).
- Nicht-WAV-Dateien werden einmalig per ffmpeg nach `voice-cache/<name>.wav`
  konvertiert. Der Cache ist ableitbar und kann jederzeit gelöscht werden.

## Schritt für Schritt

1. Aufnahme erstellen (Smartphone, Mikrofon oder `ffmpeg`):

   ```bash
   ffmpeg -i roh.m4a -ac 1 -ar 24000 -c:a pcm_s16le voices/meine_stimme.wav
   ```

2. Transkript anlegen – exakt der gesprochene Text:

   ```bash
   printf 'Guten Tag. Dies ist meine Referenzaufnahme für die Sprachausgabe.\n' \
     > voices/meine_stimme.txt
   ```

3. Prüfen, ob die API die Stimme sieht:

   ```bash
   curl -s http://localhost:8300/v1/voices | jq
   curl -s http://localhost:8300/v1/voices/meine_stimme | jq
   ```

4. Verwenden – pro Request über `voice` oder als Standard in der `.env`
   (`MODEL_HIGGS_VOICE=meine_stimme`):

   ```bash
   curl -s -X POST http://localhost:8300/v1/tts \
     -H 'Content-Type: application/json' \
     -d '{"model":"higgs","voice":"meine_stimme","text":"Hallo Welt."}' \
     -o hallo.wav
   ```

Der Name wird **ohne** Audio-Endung angegeben; `.wav` wird zur Bequemlichkeit
ebenfalls akzeptiert.

## Die mitgelieferte `default`-Stimme

`voices/default.wav` + `default.txt` sind eine **künstlich erzeugte**
Referenzstimme (mit dem Apache-2.0-Modell Qwen3-TTS CustomVoice generiert) und
dürfen frei weiterverwendet werden. Sie dient als Beispiel und als
Standardstimme in `.env.example`, damit das Projekt direkt nach dem Start
funktioniert.

## Rechtliches und Fairness

- **Nur Stimmen verwenden, an denen du die nötigen Rechte hast.** Fremde
  Aufnahmen (Podcasts, Videos, Sprachassistenten, reale Personen) ohne
  Einwilligung zu klonen ist rechtlich und ethisch nicht in Ordnung.
- **Keine Nachahmung realer Personen zu Täuschungszwecken** (Deepfakes).
- Kennzeichne künstlich erzeugte Sprache dort, wo es erwartet oder
  vorgeschrieben ist.
- Eigene Stimmen sind **nicht** Teil des Repositories – `voices/` ist bis auf
  die `default.*`-Dateien in `.gitignore` ausgenommen. Lade keine fremden
  Stimmaufnahmen hoch.
