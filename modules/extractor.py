"""Two-field local extraction using OCR text and Gemma only.

AI schema uses nama_perusahaan; database compatibility uses uraian_informasi.
Metadata is application-generated and stored separately from the model output.
"""

from __future__ import annotations

import re
import time
from typing import Any

from modules.ai_client import AIError, get_ai_client, validate_ai_output

DOCUMENT_TYPES = {
    "SIUP": {"label": "SIUP (Izin Usaha Perdagangan)"},
    "NIB": {"label": "NIB / OSS"},
    "TDP_AKTA": {"label": "TDP / Akta Perusahaan"},
    "SK_UMUM": {"label": "Dokumen Umum (hanya nama dan alamat perusahaan)"},
}

_COMPANY_LABEL = r"(?:Nama\s+(?:Perusahaan|Badan\s+Usaha|Perseroan|Usaha|Pelaku\s+Usaha))"
_ADDRESS_LABEL = r"(?:(?:Alamat|Domisili)\s+(?:Kantor\s+Perusahaan|Badan\s+Usaha|Perusahaan|Usaha|Kantor))"


def chunk_ocr_text(text: str, max_chars: int = 10000) -> list[str]:
    """Cover every line with neighboring context; never silently truncate a document.

    Two-line overlap preserves labels split from their values. Oversized individual
    lines are split with overlap to stay within the configured request budget.
    """
    if max_chars < 100:
        raise ValueError("Ukuran chunk minimal 100 karakter.")
    pieces = []
    for line in text.splitlines():
        if len(line) <= max_chars:
            pieces.append(line)
        else:
            step = max_chars - min(100, max_chars // 4)
            pieces.extend(line[i : i + max_chars] for i in range(0, len(line), step))
    chunks, current = [], []
    for line in pieces:
        if current and len("\n".join([*current, line])) > max_chars:
            chunks.append("\n".join(current))
            overlap = current[-2:]
            while overlap and len("\n".join([*overlap, line])) > max_chars:
                overlap = overlap[1:]
            current = [*overlap, line]
        else:
            current = [*current, line]
    if current and any(current):
        chunks.append("\n".join(current))
    return chunks


def relevant_ocr_text(text: str) -> str:
    """Select complete labelled business blocks; unknown layouts keep all text.

    Every company/address label is retained, including late and ambiguous
    candidates. Blocks end at explicit unrelated field labels, never at a
    character count or arbitrary number of address lines.
    """
    lines = text.splitlines()
    company = re.compile(_COMPANY_LABEL, re.I)
    address = re.compile(_ADDRESS_LABEL, re.I)
    names = [i for i, line in enumerate(lines) if company.search(line)]
    addresses = [i for i, line in enumerate(lines) if address.search(line)]
    if not names or not addresses:
        return text
    starts = set(names + addresses)
    other = re.compile(
        r"^\s*(?:\d+[.)]?\s*)?(?:Nama\s+(?:Pemilik|Direktur|Penanggung|Pengurus)|Alamat\s+(?:Pemilik|Rumah)|Nomor\s+(?:SIUP|Induk|Pokok|Telepon)|NIB|NPWP|Modal|Kegiatan\s+Usaha|Jenis\s+Usaha|Barang|Berlaku|Diterbitkan|Tanggal)\b",
        re.I,
    )
    keep = set()
    for start in sorted(starts):
        keep.add(max(0, start - 1))
        for index in range(start, len(lines)):
            if index > start and (index in starts or other.search(lines[index])):
                break
            keep.add(index)
    selected = "\n".join(lines[i] for i in sorted(keep))
    return selected if len(selected) < len(text) * 0.8 else text


def _merge_candidates(candidates: list[dict]) -> tuple[dict, list[str]]:
    merged, conflicts = {}, []
    for field in ("nama_perusahaan", "alamat"):
        values = [item["data"][field] for item in candidates if item["data"].get(field)]
        unique = {" ".join(value.casefold().split()) for value in values}
        merged[field] = values[0] if len(unique) == 1 else None
        # Prefer a complete *existing* address when every other reading is its
        # contiguous prefix. Never concatenate unrelated chunk fragments, and
        # never resolve addresses when company identity itself is ambiguous.
        if field == "alamat" and len(unique) > 1 and merged.get("nama_perusahaan"):
            longest = max(values, key=len)
            complete = " ".join(longest.casefold().split())
            if all(complete.startswith(value) and
                   (len(complete) == len(value) or complete[len(value)] in " ,.;")
                   for value in unique):
                merged[field] = longest
        if len(unique) > 1 and merged[field] is None:
            conflicts.append(field)
    return merged, conflicts


def _db_fields(data: dict) -> dict:
    return {"uraian_informasi": data.get("nama_perusahaan") or "", "alamat": data.get("alamat") or ""}


def extract_document(ocr_text: str = "", mode: str = "ocr", *, client=None) -> tuple[dict, dict]:
    """Read business fields from OCR text through local Gemma only.

    Missing OCR or unavailable/failed AI leaves empty fields for human entry.
    Conflicting chunks retain their candidates and leave disputed fields empty.
    This call never receives or transmits document images.
    """
    if mode != "ocr":
        raise ValueError("Pembacaan hanya menggunakan OCR + Gemma lokal.")
    if not isinstance(ocr_text, str):
        raise ValueError("Input pembacaan harus berupa teks hasil OCR.")
    started = time.perf_counter()
    warnings, candidates = [], []
    metadata: dict[str, Any] = {"method": "manual", "model_info": {}, "conflicts": []}
    if not ocr_text.strip():
        warnings.append(
            "Teks hasil OCR belum terbaca. Perbaiki gambar lalu proses ulang atau isi data manual."
        )
    else:
        engine = client or get_ai_client()
        model_info = engine.health_check()
        metadata["model_info"] = model_info
        if model_info.get("available"):
            selected_text = (
                relevant_ocr_text(ocr_text) if engine.settings.relevant_text_selection else ocr_text
            )
            metadata = {
                **metadata,
                "ocr_original_chars": len(ocr_text),
                "ocr_selected_chars": len(selected_text),
                "relevant_text_selection": selected_text != ocr_text,
            }
            for index, chunk in enumerate(chunk_ocr_text(selected_text, engine.settings.ocr_chunk_chars)):
                try:
                    candidates.append({"source": f"ocr:{index + 1}", "data": engine.extract(chunk)})
                except AIError as exc:
                    warnings.append(str(exc))
        else:
            warnings.append(model_info.get("message", "AI lokal belum tersedia."))
    if candidates:
        merged, conflicts = _merge_candidates(candidates)
        result = _db_fields(merged)
        metadata = {**metadata, "method": "ocr_gemma", "conflicts": conflicts}
        if conflicts:
            warnings.append(
                "Hasil pembacaan berbeda. Bandingkan kandidat dengan dokumen asli sebelum verifikasi."
            )
    else:
        result = _db_fields({})
        warnings.append("Pembacaan OCR + Gemma belum berhasil. Isi data secara manual atau proses ulang.")
    assessment = assess_extraction_confidence(result, ocr_text, metadata["method"])
    return result, {
        **metadata,
        "extraction_quality": (
            "MANUAL_REQUIRED" if not candidates else
            "COMPLETE" if all(result.values()) else
            "PARTIAL" if any(result.values()) else "EMPTY"
        ),
        "original_ai_output": candidates,
        "alternatives": candidates,
        "duration_seconds": time.perf_counter() - started,
        "warnings": list(dict.fromkeys([*warnings, *assessment["warnings"]])),
        "verification_status": "Perlu Input Manual"
        if not any(result.values())
        else "Perlu Diperiksa"
        if metadata["conflicts"] or warnings
        else assessment["overall_label"],
    }


def extract_entities(ocr_text: str, doc_type: str = "SIUP") -> tuple[dict, str]:
    """Compatibility API: only company and address, never infer a document year."""
    result, metadata = extract_document(ocr_text, mode="ocr")
    return result, metadata["method"]


def _parse_json_robust(raw: str) -> dict | None:
    """Legacy caller compatibility; intentionally strict, no malformed JSON repair."""
    try:
        return _db_fields(validate_ai_output(raw))
    except AIError:
        return None


def assess_extraction_confidence(extracted: dict | None, ocr_text: str, extract_method: str = "") -> dict:
    """Human review hints only. No invented AI accuracy/confidence percentage."""
    data = extracted or {}
    warnings, fields = [], {}
    for key, label, old_key in (
        ("uraian_informasi", "Nama perusahaan", "uraian"),
        ("alamat", "Alamat perusahaan", "alamat"),
    ):
        value = data.get(key) or ""
        if not value:
            fields[old_key] = {"level": "low", "note": "Belum terbaca; isi manual"}
            warnings.append(f"{label} belum terbaca.")
        else:
            fields[old_key] = {"level": "high", "note": "Data terbaca; cocokkan dengan dokumen"}
    address = data.get("alamat") or ""
    if address and len(address) < 15:
        warnings.append("Alamat mungkin belum lengkap; cocokkan dengan dokumen asli.")
        fields["alamat"] = {"level": "medium", "note": "Periksa kelengkapan alamat"}
    if extract_method == "regex":
        warnings.append("Pembacaan cadangan digunakan; hasil wajib diperiksa.")
    complete = all(data.get(key) for key in ("uraian_informasi", "alamat"))
    label = (
        "Data Terbaca"
        if complete and not warnings
        else "Perlu Diperiksa"
        if any(data.values())
        else "Perlu Input Manual"
    )
    return {
        "overall": "high" if label == "Data Terbaca" else "medium" if any(data.values()) else "low",
        "overall_label": label,
        "fields": fields,
        "warnings": warnings,
    }
