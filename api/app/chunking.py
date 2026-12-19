"""Text-Chunking und optionale ASR-Pruefung (WER)."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path

import requests

_SENTENCE_BREAK = re.compile(r"(?<=[.!?…])\s+(?=[„»\"'(\[]?[A-ZÄÖÜ])")


def split_text(text: str, max_chars: int) -> list[str]:
    """Satzweise teilen, ohne ``max_chars`` zu ueberschreiten.

    ``max_chars <= 0`` liefert den ganzen Text als einen Chunk.
    """
    text = re.sub(r"\s+", " ", text.strip())
    if not text:
        return []
    if max_chars <= 0:
        return [text]

    sentences = [part.strip() for part in _SENTENCE_BREAK.split(text) if part.strip()]
    pieces: list[str] = []
    for sentence in sentences:
        if len(sentence) <= max_chars:
            pieces.append(sentence)
        else:
            pieces.extend(_hard_split(sentence, max_chars))

    chunks: list[str] = []
    current = ""
    for piece in pieces:
        if current and len(current) + 1 + len(piece) > max_chars:
            chunks.append(current.strip())
            current = piece
        elif current:
            current = f"{current} {piece}"
        else:
            current = piece
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _hard_split(text: str, max_chars: int) -> list[str]:
    """Ueberlange Einzelsaetze an Wort-/Kommagrenzen zerlegen."""
    parts: list[str] = []
    rest = text.strip()
    while len(rest) > max_chars:
        window = rest[:max_chars]
        cut = max(window.rfind(" "), window.rfind(","), window.rfind(";"), window.rfind(":"))
        if cut < max_chars // 2:
            cut = max_chars
        parts.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        parts.append(rest)
    return parts


def normalize_words(text: str) -> list[str]:
    text = text.lower().replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(char for char in text if not unicodedata.combining(char))
    return re.findall(r"[a-z0-9]+", text)


def levenshtein(a: list[str], b: list[str]) -> int:
    previous = list(range(len(b) + 1))
    for i, word_a in enumerate(a, 1):
        current = [i]
        for j, word_b in enumerate(b, 1):
            current.append(
                min(
                    previous[j] + 1,
                    current[j - 1] + 1,
                    previous[j - 1] + (word_a != word_b),
                )
            )
        previous = current
    return previous[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref = normalize_words(reference)
    hyp = normalize_words(hypothesis)
    return levenshtein(ref, hyp) / max(1, len(ref))


def transcribe(path: Path, asr_url: str, language: str, timeout_s: int) -> str:
    """Whisper-ASR-Webservice (``/asr``) aufrufen und Text zurueckgeben."""
    with path.open("rb") as handle:
        response = requests.post(
            asr_url,
            params={
                "task": "transcribe",
                "language": language,
                "output": "json",
                "encode": "true",
            },
            files={"audio_file": (path.name, handle, "audio/wav")},
            timeout=(10, timeout_s),
        )
    response.raise_for_status()
    payload = response.json()
    return str(payload.get("text", "")).strip()
