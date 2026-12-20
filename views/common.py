"""Presentation helpers; official sequencing remains in the transactional service."""

from __future__ import annotations

import logging

CONFIRMED = "SUBMISSION_CONFIRMED"
LOCKED = {
    "SUBMISSION_PENDING",
    "FORM_OPENED",
    "SUBMISSION_FAILED",
    "AUTO_QUEUED",
    "AUTO_SUBMITTING",
    "AUTO_UNCERTAIN",
    "BATCH_READY",
}
STATUS_LABELS = {
    "BATCH_READY": "Tervalidasi · menunggu batch boks",
    "AUTO_QUEUED": "Menunggu pengiriman otomatis",
    "AUTO_SUBMITTING": "Sedang mengirim ke Google Form",
    "AUTO_UNCERTAIN": "Pengiriman otomatis perlu rekonsiliasi",
    "DRAFT": "Draft lokal",
    "EXTRACTED": "Perlu Diperiksa",
    "VERIFIED": "Terverifikasi",
    "SUBMISSION_PENDING": "Menunggu pengiriman",
    "FORM_OPENED": "Perlu konfirmasi pengiriman",
    "SUBMISSION_FAILED": "Pengiriman perlu ditangani",
    CONFIRMED: "Pengiriman terkonfirmasi",
    "DISCARDED": "Draft dibatalkan",
    "LEGACY_UNRECONCILED": "Data lama · belum direkonsiliasi",
}


def session_progress(session: dict, records: list[dict]) -> dict:
    records = [r for r in records if r.get("google_form_status") != "DISCARDED"]
    confirmed = sum(row.get("google_form_status") == CONFIRMED for row in records)
    pending = len(records) - confirmed
    estimate = session.get("estimated_document_count")
    estimate = int(estimate) if estimate else None
    validated = sum(
        row.get("verification_status") == "TERVERIFIKASI" or row.get("google_form_status") == CONFIRMED
        for row in records
    )
    return {
        "confirmed": confirmed,
        "pending": pending,
        "total": len(records),
        "validated": validated,
        "needs_validation": len(records) - validated,
        "validation_progress": min(validated / estimate, 1.0) if estimate else None,
        "validation_remaining": max(0, estimate - validated) if estimate else None,
        "validated_over_estimate": bool(estimate and validated > estimate),
        "submission_progress": confirmed / len(records) if records else None,
        "remaining": max(0, estimate - confirmed) if estimate else None,
        "progress": min(confirmed / estimate, 1.0) if estimate else None,
        "over_estimate": bool(estimate and confirmed > estimate),
    }


def initialize_record_widgets(state, record: dict) -> None:
    values = {
        "company": record.get("uraian_informasi") or "",
        "address": record.get("alamat") or "",
        "year": str(record.get("tahun") or ""),
        "condition": record.get("tingkat_perkembangan") or "BAIK",
        "version": record.get("row_version", 0),
    }
    for name, value in values.items():
        state.setdefault(f"record:{record['id']}:{name}", value)


def clear_record_widgets(state, record_id: int) -> None:
    for key in list(state):
        if str(key).startswith(f"record:{record_id}:"):
            del state[key]


def advance_document(state, records: list[dict], *, skip_verified: bool = False) -> None:
    previous = state.get("selected_record")
    if previous is not None:
        clear_record_widgets(state, previous)
    state.pop("pending_upload", None)
    state["upload_generation"] = state.get("upload_generation", 0) + 1
    state["selected_record"] = next(
        (
            row["id"]
            for row in records
            if row.get("google_form_status") not in {CONFIRMED, "DISCARDED"}
            and not (skip_verified and row.get("verification_status") == "TERVERIFIKASI")
        ),
        None,
    )


def show_error(exc: Exception) -> None:
    import streamlit as st

    # Business validation messages are safe; DB/runtime text can contain private values.
    if isinstance(exc, ValueError):
        st.error(str(exc))
    else:
        logging.getLogger("arsip_vision").warning("Operasi gagal (%s)", type(exc).__name__)
        st.error(
            "Operasi belum berhasil. Data tersimpan tetap tersedia. Periksa layanan lokal atau hubungi administrator."
        )


def flash(message: str) -> None:
    import streamlit as st

    st.session_state["flash_message"] = message
    st.rerun()
