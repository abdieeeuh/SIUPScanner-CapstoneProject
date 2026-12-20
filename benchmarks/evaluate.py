"""Evaluate RapidOCR + local Gemma on an approved, annotated image manifest.

Run: python -m benchmarks.evaluate manifest.json --output evaluation.json
No real documents, inference outputs or research numbers are included by default.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
from pathlib import Path
import platform
import re
import resource
import time


def normalize(value: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", value or "").casefold()).strip()


def edit_distance(left, right) -> int:
    previous = list(range(len(right) + 1))
    for i, item in enumerate(left, 1):
        row = [i]
        for j, other in enumerate(right, 1):
            row.append(min(row[-1] + 1, previous[j] + 1, previous[j - 1] + (item != other)))
        previous = row
    return previous[-1]


def field_metrics(predicted: str | None, truth: str | None) -> dict:
    actual, expected = predicted or "", truth or ""
    words_actual, words_expected = actual.split(), expected.split()
    return {
        "exact_match": actual == expected,
        "normalized_match": normalize(actual) == normalize(expected),
        "text_similarity": SequenceMatcher(None, actual, expected).ratio(),
        "character_error_rate": edit_distance(actual, expected) / max(1, len(expected)),
        "word_error_rate": edit_distance(words_actual, words_expected) / max(1, len(words_expected)),
        "completed": bool(actual.strip()),
        # Wrong nonempty values may be OCR/correction differences, not necessarily hallucinations.
        "hallucination": None,
        "human_corrected": None,
    }


def efficiency(manual_seconds: float, assisted_seconds: float) -> float:
    if manual_seconds <= 0 or assisted_seconds < 0:
        raise ValueError("Durasi manual harus positif dan durasi berbantuan tidak negatif.")
    return (manual_seconds - assisted_seconds) / manual_seconds * 100


def summarize(rows: list[dict]) -> dict:
    """Aggregate measured rows only; unavailable approaches are explicitly excluded."""
    summary = {}
    for mode in ("ocr",):
        requested = [row for row in rows if row["requested_mode"] == mode]
        measured = [row for row in requested if row["approach_available"]]
        count = len(measured)

        def average(field, metric):
            return sum(row[field][metric] for row in measured) / count if count else None

        summary[mode] = {
            "requested_documents": len(requested),
            "available_documents": count,
            "company_exact_match_rate": average("company", "exact_match"),
            "company_normalized_match_rate": average("company", "normalized_match"),
            "address_exact_match_rate": average("address", "exact_match"),
            "address_similarity": average("address", "text_similarity"),
            "address_character_error_rate": average("address", "character_error_rate"),
            "address_word_error_rate": average("address", "word_error_rate"),
            "field_completion_rate": (
                sum(row["company"]["completed"] + row["address"]["completed"] for row in measured)
                / (2 * count)
            )
            if count
            else None,
            "extraction_failure_rate": sum(
                not row["company"]["completed"] and not row["address"]["completed"] for row in measured
            )
            / count
            if count
            else None,
            "average_processing_seconds": sum(row["document_processing_seconds"] for row in measured) / count
            if count
            else None,
            "hallucination_rate": None,
            "human_correction_rate": None,
        }
    return summary


def evaluate_manifest(manifest_path: Path) -> dict:
    from PIL import Image, ImageOps
    from config.settings import get_settings
    from dataclasses import asdict
    from modules.ai_client import get_ai_client
    from modules.extractor import extract_document
    from modules.preprocessor import preprocess_image

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("approved_for_research") is not True:
        raise ValueError("Manifest harus menyatakan approved_for_research=true berdasarkan izin nyata.")
    if manifest.get("split") not in {"development", "test"}:
        raise ValueError("Pisahkan development dan test menggunakan atribut split.")
    model_info = get_ai_client().health_check()
    rows = []
    preprocessing = manifest.get("preprocessing", "original")
    for sample in manifest.get("documents", []):
        # Pages must be explicitly grouped by physical hardfile in the manifest.
        pages = []
        for image_path in sample["pages"]:
            path = (manifest_path.parent / image_path).resolve()
            with Image.open(path) as image:
                pages.append(ImageOps.exif_transpose(image).convert("RGB"))
        if not pages:
            raise ValueError("Setiap hardfile harus memiliki setidaknya satu halaman.")
        ocr_text, ocr_error, ocr_label = "", None, None
        ocr_start = time.perf_counter()
        try:
            from modules.ocr_engine import get_ocr_engine, run_ocr_with_metadata

            engine = get_ocr_engine()
            ocr_label = engine["label"]
            if engine["engine"] != "rapidocr":
                raise RuntimeError("Benchmark hanya menggunakan RapidOCR + Gemma lokal.")
            readings = [run_ocr_with_metadata(preprocess_image(page, mode=preprocessing)) for page in pages]
            if any(label != "RapidOCR" for _, label in readings):
                raise RuntimeError("Backend OCR tidak sesuai RapidOCR yang dikonfigurasi.")
            ocr_text = "\n\n".join(text for text, _ in readings)
        except Exception as exc:
            # Error types only: avoid copying document fragments or credentials into metadata.
            ocr_error = type(exc).__name__
        ocr_seconds = time.perf_counter() - ocr_start
        started = time.perf_counter()
        cpu_started = time.process_time()
        if ocr_error or not ocr_text.strip():
            result, metadata = (
                {},
                {
                    "method": "manual",
                    "warnings": [f"OCR gagal: {ocr_error}" if ocr_error else "Teks OCR kosong; isi manual."],
                },
            )
        else:
            result, metadata = extract_document(ocr_text, mode="ocr")
        elapsed = time.perf_counter() - started
        expected = sample["ground_truth"]
        measured_mode = metadata["method"]
        rows.append(
            {
                "document_id": sample["id"],
                "requested_mode": "ocr",
                "actual_method": measured_mode,
                "approach_available": measured_mode == "ocr_gemma" and bool(model_info.get("available")),
                "result": result,
                "company": field_metrics(result.get("uraian_informasi"), expected.get("nama_perusahaan")),
                "address": field_metrics(result.get("alamat"), expected.get("alamat")),
                "ocr_engine": ocr_label,
                "preprocessing": preprocessing,
                "inference_and_validation_seconds": elapsed,
                "document_processing_seconds": elapsed + ocr_seconds,
                "cpu_process_seconds": time.process_time() - cpu_started,
                "process_peak_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                if platform.system() == "Linux"
                else None,
                "manual_workflow_seconds": sample.get("manual_workflow_seconds"),
                "assisted_workflow_seconds": sample.get("assisted_workflow_seconds"),
                "efficiency_percent": efficiency(
                    sample["manual_workflow_seconds"], sample["assisted_workflow_seconds"]
                )
                if sample.get("manual_workflow_seconds")
                and sample.get("assisted_workflow_seconds") is not None
                else None,
                "warnings": metadata.get("warnings", []),
            }
        )
    return {
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "dataset_split": manifest["split"],
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "hardware_notes": manifest.get("hardware_notes"),
            "gpu_usage": None,
        },
        "pipeline_contract": "rapidocr_gemma_text_only_v1",
        "model_info": model_info,
        "inference_settings": asdict(get_settings()),
        "summary": summarize(rows),
        "measurements": rows,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.output.is_symlink():
        raise ValueError("Output benchmark tidak boleh berupa tautan simbolik.")
    from benchmarks.training_smoke import write_private_json

    output = evaluate_manifest(args.manifest)
    write_private_json(args.output, output)


if __name__ == "__main__":
    main()
