#!/usr/bin/env python3
"""Kurzer End-to-End-Test gegen die laufende TTS-API.

Legt einen Job an, zeigt den Fortschritt, wartet auf das Ergebnis und laedt
die Audiodatei herunter. Standard: higgs, Text mit ~2 Chunks.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import requests

BASE = os.getenv("TTS_API", "http://localhost:8300").rstrip("/")
KEY = os.getenv("TTS_API_KEY", "")
MODEL = os.getenv("SMOKE_MODEL", "higgs")
TEXT = os.getenv(
    "SMOKE_TEXT",
    "Dies ist ein kurzer Test der Sprachausgabe. Der Text wird in mehrere "
    "Saetze zerlegt, einzeln synthetisiert und anschliessend mit einer kurzen "
    "Pause wieder zusammengefuegt. So laesst sich pruefen, ob Chunking, "
    "Zusammenfuegen und Lautheitsnormalisierung richtig arbeiten.",
)
HEADERS = {"X-API-Key": KEY} if KEY else {}


def main() -> int:
    print(f"API:    {BASE}")
    print(f"Modell: {MODEL}")
    try:
        health = requests.get(f"{BASE}/health", timeout=10).json()
    except Exception as exc:  # noqa: BLE001
        print(f"Health nicht erreichbar: {exc}", file=sys.stderr)
        return 1
    print("Health:", health.get("status"), health.get("backends"))

    response = requests.post(
        f"{BASE}/v1/jobs",
        json={"model": MODEL, "text": TEXT},
        headers=HEADERS,
        timeout=30,
    )
    if response.status_code >= 400:
        print(f"Job-Anlage fehlgeschlagen: {response.status_code} {response.text}", file=sys.stderr)
        return 1
    job = response.json()
    job_id = job["id"]
    print(f"Job:    {job_id} ({job['progress']['chunks_total']} Chunks geplant)")

    started = time.time()
    last = ""
    while True:
        job = requests.get(f"{BASE}/v1/jobs/{job_id}", headers=HEADERS, timeout=30).json()
        progress = job["progress"]
        line = (
            f"  {job['status']:<8} {job['phase']:<14} "
            f"{progress['percent']:5.1f}%  {progress['chunks_done']}/{progress['chunks_total']}"
        )
        if job.get("error"):
            line += f"  FEHLER: {job['error']}"
        if line != last:
            print(line, flush=True)
            last = line
        if job["status"] in ("done", "failed", "canceled"):
            break
        if time.time() - started > 1800:
            print("Zeitlimit erreicht", file=sys.stderr)
            return 1
        time.sleep(1)

    if job["status"] != "done":
        print(f"Job {job['status']}: {job.get('error')}", file=sys.stderr)
        return 1

    result = job["result"]
    suffix = result["format"]
    target = Path(f"smoke-{job_id}.{suffix}")
    audio = requests.get(f"{BASE}{result['download_url']}", headers=HEADERS, timeout=120)
    audio.raise_for_status()
    target.write_bytes(audio.content)

    print(
        f"Fertig: {target} ({target.stat().st_size} Bytes, "
        f"{result.get('duration_seconds')}s Audio, {result.get('sample_rate')} Hz, "
        f"RTF {result.get('rtf')})"
    )
    if job.get("warnings"):
        print("Warnungen:", *job["warnings"], sep="\n  ")
    return 0


if __name__ == "__main__":
    sys.exit(main())
