"""Deterministic archive numbering policy. Uploads never allocate official numbers."""
from __future__ import annotations

import re
from datetime import date


class WorkflowError(ValueError):
    """An actionable Indonesian error safe to display to an officer."""


def valid_year(value: str | int) -> str:
    year = str(value).strip()
    if not re.fullmatch(r'\d{4}', year) or not 1800 <= int(year) <= date.today().year + 1:
        raise WorkflowError('Tahun harus empat digit dalam rentang 1800 hingga tahun depan.')
    return year


def valid_box(value: str) -> str:
    box = str(value).strip()
    if not box or len(box) > 64 or any(ord(c) < 32 for c in box):
        raise WorkflowError('Nomor boks wajib diisi, maksimal 64 karakter tanpa karakter kontrol.')
    return box


def valid_condition(value: str | None, optional: bool = False) -> str | None:
    if optional and not value:
        return None
    if value not in ('BAIK', 'RUSAK', 'SOBEK'):
        raise WorkflowError('Pilih tingkat perkembangan BAIK, RUSAK, atau SOBEK.')
    return value
