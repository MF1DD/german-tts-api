#!/usr/bin/env python3
"""Kommandozeilen-Client fuer die TTS-API.

Beispiele:
  python3 client/tts_client.py "Hallo, hier spricht die Standardstimme." --model higgs
  python3 client/tts_client.py --file kapitel.txt --model fish-s2 --out kapitel.wav
  python3 client/tts_client.py "Kurz." --model qwen3-base --voice default --no-chunk --sync
  python3 client/tts_client.py --list-models
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

import requests


def _headers(api_key: str | None) -> dict[str, str]:
    return {"X-API-Key": api_key} if api_key else {}


def _show_models(base: str, headers: dict[str, str]) -> int:
    response = requests.get(f"{base}/v1/models", headers=headers, timeout=15)
    response.raise_for_status()
    for model in response.json()["models"]:
        print(
            f"{model['name']:<28} {model['backend']:<14} voice={model['default_voice']:<12} "
            f"chunk={str(model['chunk']):<5} concat={str(model['concat']):<5} "
            f"{model['label']}"
        )
    return 0


def _wait(base: str, headers: dict[str, str], job_id: str, quiet: bool) -> dict:
    last = ""
    while True:
        job = requests.get(f"{base}/v1/jobs/{job_id}", headers=headers, timeout=30).json()
        progress = job["progress"]
        line = (
            f"{job['status']:<8} {job['phase']:<14} "
            f"{progress['percent']:5.1f}% {progress['chunks_done']}/{progress['chunks_total']}"
        )
        if not quiet and line != last:
            print(line, file=sys.stderr, flush=True)
            last = line
        if job["status"] in ("done", "failed", "canceled"):
            return job
        time.sleep(1)


def main() -> int:
    parser = argparse.ArgumentParser(description="TTS-API Client")
    parser.add_argument("text", nargs="?", help="Text (oder --file)")
    parser.add_argument("--file", "-f", help="Textdatei (UTF-8)")
    parser.add_argument("--model", "-m", default="higgs")
    parser.add_argument("--server", default=os.getenv("TTS_API", "http://localhost:8300"))
    parser.add_argument("--api-key", default=os.getenv("TTS_API_KEY"))
    parser.add_argument("--voice")
    parser.add_argument("--format", choices=("wav", "mp3", "flac", "ogg"))
    parser.add_argument("--chunk", dest="chunk", action="store_true", default=None)
    parser.add_argument("--no-chunk", dest="chunk", action="store_false")
    parser.add_argument("--concat", dest="concat", action="store_true", default=None)
    parser.add_argument("--no-concat", dest="concat", action="store_false")
    parser.add_argument("--pause-ms", type=int)
    parser.add_argument("--chunk-chars", type=int)
    parser.add_argument("--verify", dest="verify", action="store_true", default=None)
    parser.add_argument("--no-verify", dest="verify", action="store_false")
    parser.add_argument("--out", "-o")
    parser.add_argument("--sync", action="store_true", help="POST /v1/tts statt Job-API")
    parser.add_argument("--quiet", "-q", action="store_true")
    parser.add_argument("--list-models", action="store_true")
    args = parser.parse_args()

    base = args.server.rstrip("/")
    headers = _headers(args.api_key)

    if args.list_models:
        return _show_models(base, headers)

    text = args.text
    if args.file:
        text = Path(args.file).read_text(encoding="utf-8")
    if text is None and not sys.stdin.isatty():
        text = sys.stdin.read()
    if not text or not text.strip():
        parser.error("Kein Text angegeben")

    payload = {
        "model": args.model,
        "text": text,
        "chunk": args.chunk,
        "concat": args.concat,
        "pause_ms": args.pause_ms,
        "chunk_chars": args.chunk_chars,
        "voice": args.voice,
        "format": args.format,
        "verify": args.verify,
    }
    payload = {key: value for key, value in payload.items() if value is not None}

    if args.sync:
        response = requests.post(
            f"{base}/v1/tts", json=payload, headers=headers, timeout=6 * 3600
        )
        if response.status_code == 202:
            job = response.json()
            print(f"Job laeuft weiter: {job['id']} ({job['status_url']})", file=sys.stderr)
            job = _wait(base, headers, job["id"], args.quiet)
            if job["status"] != "done":
                print(f"Fehlgeschlagen: {job.get('error')}", file=sys.stderr)
                return 1
            response = requests.get(
                f"{base}{job['result']['download_url']}", headers=headers, timeout=300
            )
        if response.status_code >= 400:
            print(f"Fehler {response.status_code}: {response.text}", file=sys.stderr)
            return 1
        suffix = response.headers.get("content-type", "").split("/")[-1]
        target = Path(args.out or f"tts-output.{suffix or 'wav'}")
        target.write_bytes(response.content)
        print(target)
        return 0

    response = requests.post(f"{base}/v1/jobs", json=payload, headers=headers, timeout=30)
    if response.status_code >= 400:
        print(f"Fehler {response.status_code}: {response.text}", file=sys.stderr)
        return 1
    job = response.json()
    if not args.quiet:
        print(f"Job {job['id']}: {job['progress']['chunks_total']} Chunk(s)", file=sys.stderr)
    job = _wait(base, headers, job["id"], args.quiet)
    if job["status"] != "done":
        print(f"Fehlgeschlagen: {job.get('error')}", file=sys.stderr)
        return 1
    result = job["result"]
    target = Path(args.out or f"tts-output-{job['id']}.{result['format']}")
    audio = requests.get(f"{base}{result['download_url']}", headers=headers, timeout=300)
    audio.raise_for_status()
    target.write_bytes(audio.content)
    if not args.quiet:
        print(
            f"{target}  {result.get('duration_seconds')}s  "
            f"{result.get('sample_rate')} Hz  RTF {result.get('rtf')}",
            file=sys.stderr,
        )
        if job.get("warnings"):
            print("Warnungen: " + " | ".join(job["warnings"]), file=sys.stderr)
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main())
