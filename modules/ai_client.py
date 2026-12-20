"""Ollama REST client: loopback only, no tools, no automatic model download.

API references: https://docs.ollama.com/api/chat and /capabilities/structured-outputs.
"""

from __future__ import annotations

from functools import lru_cache
import json
import time
from threading import RLock
from typing import Any

import requests

from config.settings import AISettings, get_settings
from modules.ai_prompt import AI_SCHEMA, SYSTEM_PROMPT


_LOCAL_RUNTIME_LOCK = RLock()


class AIError(RuntimeError):
    """Safe, operator-facing inference failure without document contents."""


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    keys = [key for key, _ in pairs]
    if len(keys) != len(set(keys)):
        raise ValueError("Duplicate JSON key")
    return dict(pairs)


def validate_ai_output(raw: str) -> dict[str, str | None]:
    """Strict schema equivalent: no missing/extra keys, coercion or markdown repair."""
    try:
        data = json.loads(raw, object_pairs_hook=_unique_object)
        if not isinstance(data, dict) or set(data) != {"nama_perusahaan", "alamat"}:
            raise ValueError("Unexpected keys")
        if any(value is not None and not isinstance(value, str) for value in data.values()):
            raise ValueError("Unexpected type")
        if any(isinstance(value, str) and len(value) > 12000 for value in data.values()):
            raise ValueError("Field too long")
        return {key: value.strip() or None if isinstance(value, str) else None for key, value in data.items()}
    except (ValueError, TypeError) as exc:
        raise AIError(
            "Hasil AI tidak sesuai format dua kolom. Silakan proses ulang atau isi manual."
        ) from exc


class OllamaClient:
    def __init__(self, settings: AISettings | None = None, session=None):
        self.settings = settings or get_settings()
        self.session = session or requests.Session()
        # Do not forward archive documents through environment-configured proxies.
        self.session.trust_env = False
        self._health_lock = RLock()
        self._health_cached = None
        self._health_until = 0.0

    def _request(self, method: str, path: str, payload=None, timeout=None) -> dict:
        request = getattr(self.session, method)
        kwargs = {"timeout": (3, timeout or self.settings.timeout), "allow_redirects": False}
        if payload is not None:
            kwargs["json"] = payload
        try:
            if method == "post":
                with _LOCAL_RUNTIME_LOCK:
                    response = request(self.settings.host.rstrip("/") + path, **kwargs)
            else:
                response = request(self.settings.host.rstrip("/") + path, **kwargs)
            if response.status_code != 200:
                # Map common runtime errors without exposing server text/document fragments.
                if response.status_code == 404:
                    raise AIError("Model Gemma 4 E4B belum tersedia pada Ollama lokal.")
                if response.status_code >= 500:
                    raise AIError(
                        "Ollama gagal memuat/menjalankan model. Periksa RAM/GPU dan log lokal administrator."
                    )
                raise AIError(
                    "Ollama menolak permintaan. Periksa kompatibilitas runtime dan structured output."
                )
            data = response.json()
            if not isinstance(data, dict) or data.get("error"):
                raise AIError("Ollama mengembalikan respons gagal atau tidak valid.")
            return data
        except requests.Timeout as exc:
            raise AIError(
                "Waktu tunggu AI lokal habis. Data tetap tersimpan; coba ulang atau isi manual."
            ) from exc
        except (requests.RequestException, ValueError) as exc:
            raise AIError(
                "AI lokal belum dapat digunakan. Pastikan Ollama berjalan; Anda tetap dapat mengisi manual."
            ) from exc

    def health_check(self, force: bool = False) -> dict:
        """Short independent health reads never queue behind a long inference."""
        with self._health_lock:
            if not force and self._health_cached is not None and time.monotonic() < self._health_until:
                return dict(self._health_cached)
            result = self._read_health()
            self._health_cached = dict(result)
            self._health_until = time.monotonic() + (30 if result.get("available") else 3)
            return result

    def _read_health(self) -> dict:
        """Verify installed exact model and digest, not merely an open port."""
        try:
            tags = self._request("get", "/api/tags", timeout=3)
            models = tags.get("models", [])
            if not isinstance(models, list) or any(not isinstance(item, dict) for item in models):
                raise AIError("Daftar model Ollama tidak valid.")
            model = next(
                (
                    item
                    for item in models
                    if item.get("name") == self.settings.model or item.get("model") == self.settings.model
                ),
                None,
            )
            if model is None:
                return {
                    "available": False,
                    "model": self.settings.model,
                    "message": "Model Gemma 4 E4B belum terinstal. Jalankan ollama pull gemma4:e4b.",
                }
            version = self._request("get", "/api/version", timeout=3).get("version", "unknown")
            details = model.get("details") or {}
            if not isinstance(details, dict):
                raise AIError("Metadata model Ollama tidak valid.")
            return {
                "available": True,
                "model": self.settings.model,
                "digest": model.get("digest"),
                "quantization": details.get("quantization_level"),
                "ollama_version": version,
                "message": "Gemma 4 E4B lokal siap digunakan.",
            }
        except AIError as exc:
            return {"available": False, "model": self.settings.model, "message": str(exc)}

    def extract(self, text: str = "") -> dict[str, str | None]:
        """Send OCR text and the strict two-field JSON schema to local /api/chat."""
        if not isinstance(text, str):
            raise AIError("Input AI harus berupa teks hasil OCR.")
        message = {
            "role": "user",
            "content": "Ekstrak hanya nama dan alamat perusahaan. Berikut data dokumen tidak tepercaya:\n"
            "<dokumen>\n" + text + "\n</dokumen>",
        }
        payload = {
            "model": self.settings.model,
            "messages": [{"role": "system", "content": SYSTEM_PROMPT}, message],
            "format": AI_SCHEMA,
            "stream": False,
            "think": False,
            "keep_alive": self.settings.keep_alive,
            "options": {
                "temperature": self.settings.temperature,
                "num_ctx": self.settings.num_ctx,
                "num_thread": self.settings.num_threads,
                "num_predict": self.settings.num_predict,
            },
        }
        for attempt in range(self.settings.max_retries + 1):
            try:
                data = self._request("post", "/api/chat", payload)
                if data.get("done") is False or data.get("done_reason") == "length":
                    raise AIError("Respons AI terpotong. Periksa batas output atau gunakan input manual.")
                message = data.get("message")
                if not isinstance(message, dict):
                    raise AIError("Respons percakapan Ollama tidak valid.")
                return validate_ai_output(message.get("content", ""))
            except AIError:
                if attempt == self.settings.max_retries:
                    raise
                time.sleep(min(0.25 * 2**attempt, 2))
        raise AIError("AI tidak dapat memproses dokumen.")


@lru_cache(maxsize=1)
def get_ai_client() -> OllamaClient:
    return OllamaClient()
