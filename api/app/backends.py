"""Adapter fuer die TTS-Engines."""

from __future__ import annotations

from typing import Any

import requests


class BackendError(RuntimeError):
    pass


class Backend:
    name = ""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url.rstrip("/")

    def synth(
        self,
        text: str,
        model_id: str,
        voice: str,
        max_tokens: int,
        extra: dict[str, Any],
        timeout_s: int,
        reference_text: str | None = None,
        voice_ref: str | None = None,
    ) -> bytes:
        raise NotImplementedError

    def health(self) -> dict[str, Any]:
        raise NotImplementedError

    def voices(self, model_id: str) -> list[str]:
        raise NotImplementedError

    def _health(self, timeout: float = 3.0) -> dict[str, Any]:
        try:
            response = requests.get(f"{self.base_url}/health", timeout=timeout)
            response.raise_for_status()
            payload = response.json()
            return {"ok": True, **payload}
        except Exception as exc:  # noqa: BLE001 - Status soll immer antworten
            return {"ok": False, "error": str(exc)}


class AudiocppBackend(Backend):
    """Gemeinsamer audio.cpp-Server (Vulkan) fuer mehrere Modelle."""

    name = "audiocpp"

    def synth(
        self,
        text: str,
        model_id: str,
        voice: str,
        max_tokens: int,
        extra: dict[str, Any],
        timeout_s: int,
        reference_text: str | None = None,
        voice_ref: str | None = None,
    ) -> bytes:
        payload: dict[str, Any] = {
            "input": text,
            "model": model_id,
            "max_tokens": max_tokens,
        }
        if voice:
            payload["voice"] = voice
        if voice_ref:
            payload["voice_ref"] = voice_ref
        if reference_text:
            payload["reference_text"] = reference_text
        payload.update(extra)
        try:
            response = requests.post(
                f"{self.base_url}/v1/audio/speech",
                json=payload,
                timeout=(10, timeout_s),
            )
        except requests.RequestException as exc:
            raise BackendError(f"audio.cpp nicht erreichbar: {exc}") from exc
        if response.status_code >= 400:
            raise BackendError(
                f"audio.cpp {response.status_code}: {response.text[:600]}"
            )
        content_type = response.headers.get("content-type", "")
        if "audio" not in content_type:
            raise BackendError(
                f"audio.cpp lieferte kein Audio ({content_type}): {response.text[:300]}"
            )
        return response.content

    def health(self) -> dict[str, Any]:
        return self._health()

    def voices(self, model_id: str) -> list[str]:
        try:
            response = requests.get(
                f"{self.base_url}/v1/audio/voices",
                params={"model": model_id},
                timeout=5,
            )
            if response.status_code == 404:
                return []
            response.raise_for_status()
            return list(response.json().get("voices", []))
        except Exception as exc:  # noqa: BLE001
            raise BackendError(f"Stimmen konnten nicht geladen werden: {exc}") from exc


def build_backends(urls: dict[str, str]) -> dict[str, Backend]:
    backends: dict[str, Backend] = {}
    if "audiocpp" in urls:
        backends["audiocpp"] = AudiocppBackend(urls["audiocpp"])
    return backends
