"""Environment configuration for local document inference; no cloud endpoint allowed."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import os
from pathlib import Path
from dotenv import load_dotenv
from urllib.parse import urlsplit


load_dotenv(Path(__file__).resolve().parents[1] / ".env", override=False)


@dataclass(frozen=True)
class AISettings:
    host: str = "http://127.0.0.1:11434"
    model: str = "gemma4:e4b"
    timeout: float = 120
    max_retries: int = 2
    temperature: float = 0.0
    num_threads: int = 2
    num_ctx: int = 8192
    num_predict: int = 512
    keep_alive: str = "5m"
    ocr_chunk_chars: int = 10000
    relevant_text_selection: bool = True
    default_extraction_mode: str = "ocr"

    def __post_init__(self) -> None:
        if self.default_extraction_mode != "ocr":
            raise ValueError("Pembacaan hanya menggunakan OCR + Gemma lokal.")
        url = urlsplit(self.host)
        if (
            url.scheme != "http"
            or url.hostname not in {"127.0.0.1", "localhost", "::1"}
            or url.username
            or url.password
            or url.path not in {"", "/"}
            or url.query
            or url.fragment
        ):
            raise ValueError("OLLAMA_HOST harus berupa endpoint HTTP loopback lokal.")
        if self.model != "gemma4:e4b":
            raise ValueError("Model dokumen harus gemma4:e4b lokal; varian cloud tidak diizinkan.")
        if not 1 <= self.num_threads <= 128:
            raise ValueError("Jumlah thread AI harus 1–128.")
        if not 1 <= self.timeout <= 1800 or not 0 <= self.max_retries <= 5:
            raise ValueError("Timeout atau jumlah retry Ollama di luar batas.")
        if not 0 <= self.temperature <= 2 or not 4096 <= self.num_ctx <= 131072:
            raise ValueError("Parameter sampling/context Ollama tidak valid.")
        if not 128 <= self.num_predict <= 4096 or not 100 <= self.ocr_chunk_chars <= 100000:
            raise ValueError("Batas output/chunk Ollama tidak valid.")


@lru_cache(maxsize=1)
def get_settings() -> AISettings:
    """Read once per process. Restart after changing environment configuration."""
    return AISettings(
        host=os.getenv("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/"),
        model=os.getenv("OLLAMA_MODEL", "gemma4:e4b"),
        timeout=float(os.getenv("OLLAMA_TIMEOUT", "120")),
        max_retries=int(os.getenv("OLLAMA_MAX_RETRIES", "2")),
        temperature=float(os.getenv("OLLAMA_TEMPERATURE", "0.0")),
        num_threads=int(os.getenv("OLLAMA_NUM_THREADS", "2")),
        num_ctx=int(os.getenv("OLLAMA_NUM_CTX", "8192")),
        num_predict=int(os.getenv("OLLAMA_NUM_PREDICT", "512")),
        keep_alive=os.getenv("OLLAMA_KEEP_ALIVE", "5m"),
        ocr_chunk_chars=int(os.getenv("OLLAMA_OCR_CHUNK_CHARS", "10000")),
        relevant_text_selection=os.getenv("OLLAMA_RELEVANT_TEXT_SELECTION", "true").lower()
        in {"1", "true", "yes"},
    )
