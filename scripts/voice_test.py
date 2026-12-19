#!/usr/bin/env python3
"""Testet alle Stimmen der zentralen Voice-Bibliothek mit einem Modell.

Beispiel:
  python3 scripts/voice_test.py --model omnivoice \
      --text-file /tmp/text.txt --out tests/omnivoice-voices-20261124

Erzeugt WAVs, results.json, RESULTS.md und index.html (Player).
"""

from __future__ import annotations

import argparse
import html
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "api"))
from app.chunking import transcribe, word_error_rate  # noqa: E402

# Stimmen, die als bekannt gelten (nicht als "neu" markiert werden).
KNOWN_VOICES = {"default"}


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def fmt_time(seconds: float | None) -> str:
    if seconds is None:
        return "–"
    seconds = int(round(seconds))
    return f"{seconds // 60}:{seconds % 60:02d} min"


def probe(path: Path) -> tuple[float | None, int | None]:
    result = subprocess.run(
        [
            "ffprobe", "-v", "error",
            "-show_entries", "stream=sample_rate:format=duration",
            "-of", "json", str(path),
        ],
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        return None, None
    data = json.loads(result.stdout)
    duration = float(data.get("format", {}).get("duration") or 0.0)
    streams = data.get("streams") or [{}]
    rate = int(streams[0].get("sample_rate") or 0)
    return duration, rate


def get_json(base: str, path: str, headers: dict[str, str]) -> dict:
    response = requests.get(f"{base}{path}", headers=headers, timeout=60)
    if response.status_code >= 400:
        raise RuntimeError(f"GET {path}: {response.status_code} {response.text[:400]}")
    return response.json()


def save_results(path: Path, data: dict) -> None:
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)


def write_status(out: Path, payload: dict) -> None:
    tmp = out / "status.json.tmp"
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(out / "status.json")


def run_asr(path: Path, text: str, url: str, language: str, timeout: int) -> dict:
    if path.suffix.lower() != ".wav":
        return {"asr_error": "ASR nur fuer WAV implementiert"}
    try:
        transcript = transcribe(path, url, language, timeout)
        return {"wer": round(word_error_rate(text, transcript), 4), "transcript": transcript}
    except Exception as exc:  # noqa: BLE001
        return {"asr_error": str(exc)}


def write_reports(out: Path, data: dict, text: str) -> None:
    order = data["meta"]["voices"]
    results = data["voices"]
    rows = []
    cards = []
    for index, name in enumerate(order, 1):
        entry = results.get(name, {})
        new = name not in KNOWN_VOICES
        wer = entry.get("wer")
        status = entry.get("status", "–")
        rows.append(
            "| {i} | `{name}` | {new} | {audio} | {gen} | {rtf} | {rate} | {wer} | {status} |".format(
                i=index,
                name=name,
                new="ja" if new else "nein",
                audio=fmt_time(entry.get("audio_s")),
                gen=fmt_time(entry.get("gen_s")),
                rtf=f"{entry['rtf']:.2f}" if entry.get("rtf") is not None else "–",
                rate=f"{entry['sample_rate']} Hz" if entry.get("sample_rate") else "–",
                wer=f"{wer * 100:.1f} %" if wer is not None else "–",
                status=status,
            )
        )
        file = entry.get("file")
        player = (
            f'<audio controls preload="none" src="{html.escape(file)}"></audio>'
            if file and (out / file).exists()
            else '<span class="muted">keine Datei</span>'
        )
        meta = (
            f"{fmt_time(entry.get('audio_s'))} · RTF "
            f"{entry['rtf']:.2f}" if entry.get("rtf") is not None else "–"
        )
        cards.append(
            "<tr>"
            f"<td>{index}</td><td><code>{html.escape(name)}</code>"
            + (" <span class=\"new\">neu</span>" if new else "")
            + f"</td><td>{html.escape(meta)}</td>"
            f"<td>{f'{wer * 100:.1f} %' if wer is not None else '–'}</td>"
            f"<td>{entry.get('audio_format', '–')}</td>"
            f"<td>{player}</td></tr>"
        )
        if entry.get("error"):
            cards.append(
                f"<tr><td></td><td colspan=\"5\" class=\"error\">"
                f"{html.escape(str(entry['error']))}</td></tr>"
            )

    markdown = f"""# Voice-Test – {data['meta']['model']}

- **Text:** {data['meta']['text_chars']} Zeichen
- **Stimmen:** {len(order)} ({sum(1 for n in order if n not in KNOWN_VOICES)} neu)
- **Start:** {data['meta']['started_at']}
- **Ende:** {data['meta'].get('finished_at') or 'läuft noch'}
- **ASR:** {'an' if data['meta']['asr'] else 'aus'}
- **Hinweis:** WER vergleicht den erkannten Text mit der Vorgabe und ist
  nur ein grober Inhaltstest, kein Qualitätsurteil.

| # | Voice | Neu | Audio | Rechenzeit | RTF | Rate | WER | Status |
|---:|---|---|---:|---:|---:|---:|---:|---|
{chr(10).join(rows)}

WER misst die Inhaltstreue, nicht die Natürlichkeit. Die WAVs liegen im
selben Verzeichnis; `index.html` hat Player.
"""
    (out / "RESULTS.md").write_text(markdown, encoding="utf-8")

    page = f"""<!doctype html>
<html lang="de"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Voice-Test – {html.escape(data['meta']['model'])}</title>
<style>
 body {{ font-family: system-ui, sans-serif; margin: 2rem auto; max-width: 1250px;
        padding: 0 1rem; background: #14161a; color: #e8e8e8; }}
 a {{ color: #7cc4ff; }}
 table {{ border-collapse: collapse; width: 100%; margin: 1.5rem 0; }}
 th, td {{ padding: .5rem .55rem; border-bottom: 1px solid #2a2f37; text-align: left; }}
 th {{ color: #9aa4b2; font-weight: 500; }}
 audio {{ width: 260px; max-width: 100%; }}
 code {{ color: #ffd479; }}
 .muted {{ color: #8b93a1; }}
 .new {{ color: #70e0a0; font-size: .8em; }}
 .error {{ color: #ff8b8b; }}
 details {{ margin-top: 2rem; }}
 pre {{ white-space: pre-wrap; background: #1c2027; padding: 1rem; border-radius: 6px; }}
</style></head><body>
<h1>Voice-Test – {html.escape(data['meta']['model'])}</h1>
<p class="muted">Text: {data['meta']['text_chars']} Zeichen · Start:
{html.escape(data['meta']['started_at'])} · Ende:
{html.escape(str(data['meta'].get('finished_at') or 'läuft noch'))}</p>
<table><thead><tr><th>#</th><th>Voice</th><th>Audio / RTF</th><th>WER</th>
<th>Format</th><th>Hörprobe</th></tr></thead><tbody>
{chr(10).join(cards)}
</tbody></table>
<details><summary>Verwendeter Text</summary><pre>{html.escape(text)}</pre></details>
</body></html>
"""
    (out / "index.html").write_text(page, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Alle Voices mit einem Modell testen")
    parser.add_argument("--base", default=os.getenv("TTS_API", "http://localhost:8300"))
    parser.add_argument("--api-key", default=os.getenv("TTS_API_KEY"))
    parser.add_argument("--model", default="omnivoice")
    parser.add_argument("--text", default=None)
    parser.add_argument("--text-file", default=None)
    parser.add_argument("--out", default=None)
    parser.add_argument("--voices", default=None, help="Komma-Liste; Default: alle")
    parser.add_argument("--new-only", action="store_true")
    parser.add_argument("--asr", dest="asr", action="store_true", default=True)
    parser.add_argument("--no-asr", dest="asr", action="store_false")
    parser.add_argument("--asr-url", default="http://localhost:9000/asr")
    parser.add_argument("--language", default="de")
    parser.add_argument("--asr-timeout", type=int, default=1800)
    parser.add_argument("--chunk", dest="chunk", action="store_true", default=None)
    parser.add_argument("--no-chunk", dest="chunk", action="store_false")
    parser.add_argument("--chunk-chars", type=int, default=None)
    parser.add_argument("--max-tokens", type=int, default=4096)
    parser.add_argument("--format", default="wav", choices=("wav", "mp3", "flac", "ogg"))
    parser.add_argument("--poll", type=float, default=3.0)
    parser.add_argument("--max-wait", type=int, default=1800)
    args = parser.parse_args()

    base = args.base.rstrip("/")
    headers = {"X-API-Key": args.api_key} if args.api_key else {}
    if args.text:
        text = args.text
    elif args.text_file:
        text = Path(args.text_file).read_text(encoding="utf-8").strip()
    else:
        text = sys.stdin.read().strip()
    if not text:
        print("Kein Text angegeben", file=sys.stderr)
        return 1

    try:
        payload = get_json(base, "/v1/voices", headers)
    except Exception as exc:  # noqa: BLE001
        print(f"API/voices nicht erreichbar: {exc}", file=sys.stderr)
        return 1
    all_voices = {voice["name"]: voice for voice in payload["voices"]}
    wanted = (
        [v.strip() for v in args.voices.split(",") if v.strip()]
        if args.voices
        else list(all_voices)
    )
    if args.new_only:
        wanted = [v for v in wanted if v not in KNOWN_VOICES]
    voices = [v for v in wanted if v in all_voices]
    missing = [v for v in wanted if v not in all_voices]
    not_ready = [v for v in voices if not all_voices[v].get("ready")]
    runnable = [v for v in voices if all_voices[v].get("ready")]
    # Neue Stimmen zuerst, dann die bekannten; jeweils alphabetisch.
    runnable.sort(key=lambda v: (v in KNOWN_VOICES, v.lower()))

    stamp = datetime.now().strftime("%Y%m%d-%H%M")
    out = Path(args.out) if args.out else ROOT / "tests" / f"{args.model}-voices-{stamp}"
    out = out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    (out / "text.txt").write_text(text, encoding="utf-8")
    results_path = out / "results.json"
    data = {
        "meta": {
            "base": base,
            "model": args.model,
            "text_chars": len(text),
            "started_at": now_iso(),
            "finished_at": None,
            "asr": args.asr,
            "asr_url": args.asr_url,
            "voices": runnable,
            "missing": missing,
            "not_ready": not_ready,
        },
        "voices": {},
    }
    save_results(results_path, data)

    print(f"API:     {base}")
    print(f"Modell:  {args.model}")
    print(f"Text:    {len(text)} Zeichen")
    print(f"Ausgabe: {out}")
    print(f"Stimmen: {len(runnable)} ({sum(1 for v in runnable if v not in KNOWN_VOICES)} neu)")
    if missing:
        print(f"Fehlend: {', '.join(missing)}")
    if not_ready:
        print(f"Nicht bereit: {', '.join(not_ready)}")
    print(flush=True)

    failures = 0
    for index, voice in enumerate(runnable, 1):
        info = all_voices[voice]
        payload = {
            "model": args.model,
            "voice": voice,
            "text": text,
            "max_tokens": args.max_tokens,
            "format": args.format,
            "normalize": True,
        }
        if args.chunk is not None:
            payload["chunk"] = args.chunk
        if args.chunk_chars is not None:
            payload["chunk_chars"] = args.chunk_chars
        t0 = time.time()
        try:
            response = requests.post(
                f"{base}/v1/jobs", json=payload, headers=headers, timeout=60
            )
            if response.status_code >= 400:
                raise RuntimeError(f"{response.status_code}: {response.text[:400]}")
            job = response.json()
        except Exception as exc:  # noqa: BLE001
            print(f"[{index}/{len(runnable)}] {voice}: Job-Anlage fehlgeschlagen: {exc}", flush=True)
            data["voices"][voice] = {"status": "failed", "error": str(exc)}
            failures += 1
            save_results(results_path, data)
            continue

        job_id = job["id"]
        print(
            f"[{index}/{len(runnable)}] {voice:<28} Job {job_id} "
            f"({job['progress']['chunks_total']} Chunks)",
            flush=True,
        )
        last = None
        final = job
        while True:
            try:
                final = get_json(base, f"/v1/jobs/{job_id}", headers)
            except Exception as exc:  # noqa: BLE001
                print(f"  Status-Fehler: {exc}", flush=True)
                time.sleep(args.poll)
                continue
            progress = final["progress"]
            line = (
                f"  {final['status']:<8} {final['phase']:<14} "
                f"{progress['percent']:5.1f}% {progress['chunks_done']}/{progress['chunks_total']}"
            )
            if line != last:
                print(line, flush=True)
                last = line
            write_status(
                out,
                {
                    "updated": now_iso(),
                    "current": voice,
                    "index": index,
                    "total": len(runnable),
                    "job_id": job_id,
                    "status": final["status"],
                    "phase": final["phase"],
                    "percent": progress["percent"],
                    "chunks_done": progress["chunks_done"],
                    "chunks_total": progress["chunks_total"],
                },
            )
            if final["status"] in ("done", "failed", "canceled"):
                break
            if time.time() - t0 > args.max_wait:
                final = {**final, "status": "failed", "error": "Zeitlimit erreicht"}
                break
            time.sleep(args.poll)

        result = final.get("result") or {}
        entry = {
            "status": final["status"],
            "job_id": job_id,
            "audio_s": result.get("duration_seconds"),
            "gen_s": result.get("generation_seconds"),
            "rtf": result.get("rtf"),
            "sample_rate": result.get("sample_rate"),
            "size_bytes": result.get("size_bytes"),
            "audio_format": info.get("audio_format"),
            "error": final.get("error"),
            "file": None,
        }
        path = None
        if final["status"] == "done":
            suffix = result.get("format", "wav")
            path = out / f"{voice}.{suffix}"
            try:
                audio = requests.get(
                    f"{base}{result['download_url']}", headers=headers, timeout=300
                )
                audio.raise_for_status()
                path.write_bytes(audio.content)
                entry["file"] = path.name
                duration, rate = probe(path)
                if duration is not None:
                    entry["audio_s"] = round(duration, 2)
                if rate is not None:
                    entry["sample_rate"] = rate
                if args.asr:
                    print(f"  ASR ...", flush=True)
                    entry.update(
                        run_asr(path, text, args.asr_url, args.language, args.asr_timeout)
                    )
            except Exception as exc:  # noqa: BLE001
                entry["error"] = f"Download: {exc}"
                failures += 1
        else:
            failures += 1
        data["voices"][voice] = entry
        save_results(results_path, data)
        write_reports(out, data, text)
        if entry["status"] == "done":
            wer = f"{entry['wer'] * 100:.1f}%" if entry.get("wer") is not None else "–"
            print(
                f"  fertig: {fmt_time(entry.get('audio_s'))} Audio, "
                f"RTF {entry.get('rtf')}, WER {wer} -> {path}",
                flush=True,
            )
        else:
            print(f"  {entry['status']}: {entry.get('error')}", flush=True)

    data["meta"]["finished_at"] = now_iso()
    data["meta"]["failures"] = failures
    save_results(results_path, data)
    write_reports(out, data, text)
    print(f"\nFertig: {out}")
    print(f"  {out / 'RESULTS.md'}")
    print(f"  {out / 'index.html'}")
    print(f"  {out / 'results.json'}")
    if failures:
        print(f"  {failures} Stimme(n) fehlgeschlagen/abgebrochen")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
