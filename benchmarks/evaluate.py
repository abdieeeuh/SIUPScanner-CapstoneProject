"""Evaluate approved, annotated hardfiles using RapidOCR + local Gemma only.

Metrics v2 distinguish technical availability, conditional accuracy and overall
success. Empty/unknown references are UNSCORABLE, never perfect matches.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from difflib import SequenceMatcher
import json
import math
from pathlib import Path
import platform
import re
import resource
import time

METRICS_VERSION = "2.0.0"
FIELDS = ("nama_perusahaan", "alamat")
ADDRESS_COMPONENTS = {
    "street",
    "building_number",
    "rt_rw",
    "hamlet",
    "village",
    "district",
    "city",
    "province",
    "postal_code",
}
MAX_PAGE_BYTES = 25 * 1024 * 1024
MAX_DOCUMENT_BYTES = 100 * 1024 * 1024
MAX_PAGE_PIXELS = 40_000_000
MAX_DOCUMENT_PAGES = 100
MAX_OCR_CHARACTERS = 1_000_000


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


def field_metrics(
    predicted: str | None,
    truth: str | None,
    *,
    scorable: bool = True,
    hallucination: bool | None = None,
    human_corrected: bool | None = None,
) -> dict:
    if any(value is not None and not isinstance(value, str) for value in (predicted, truth)):
        raise ValueError("Prediksi dan referensi harus berupa teks atau null.")
    if type(scorable) is not bool or any(
        type(v) is not bool and v is not None for v in (hallucination, human_corrected)
    ):
        raise ValueError("Penilaian manusia harus berupa boolean atau null.")
    actual, expected = predicted or "", truth or ""
    scored = scorable and bool(expected.strip())
    return {
        "score_status": "SCORABLE" if scored else "UNSCORABLE",
        "scored": scored,
        "unscorable_reason": None
        if scored
        else "empty_ground_truth"
        if scorable
        else "explicitly_unscorable",
        "exact_match": actual == expected if scored else None,
        "normalized_match": normalize(actual) == normalize(expected) if scored else None,
        "text_similarity": SequenceMatcher(None, actual, expected).ratio() if scored else None,
        "character_error_rate": edit_distance(actual, expected) / len(expected) if scored else None,
        "word_error_rate": edit_distance(actual.split(), expected.split()) / len(expected.split())
        if scored
        else None,
        "completed": bool(actual.strip()),
        # Text mismatch alone is not evidence of hallucination or human correction.
        "hallucination": hallucination,
        "human_corrected": human_corrected,
    }


def efficiency(manual_seconds: float, assisted_seconds: float) -> float:
    if (
        any(type(v) not in (int, float) or not math.isfinite(v) for v in (manual_seconds, assisted_seconds))
        or manual_seconds <= 0
        or assisted_seconds < 0
    ):
        raise ValueError("Durasi manual harus positif dan durasi berbantuan tidak negatif dan finite.")
    return (manual_seconds - assisted_seconds) / manual_seconds * 100


def _mean(values: list) -> float | None:
    return sum(values) / len(values) if values else None


def _rate(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def _scored(value: dict) -> bool:
    return value.get("scored", value.get("exact_match") is not None) is True


def _summarize_mode(rows: list[dict]) -> dict:
    available = [row for row in rows if row["approach_available"]]
    scorable = [row for row in rows if all(_scored(row[f]) for f in ("company", "address"))]
    conditional = [row for row in scorable if row["approach_available"]]
    successes = sum(
        row["approach_available"] and all(row[f]["normalized_match"] for f in ("company", "address"))
        for row in scorable
    )
    result = {
        "metrics_version": METRICS_VERSION,
        "requested_documents": len(rows),
        "available_documents": len(available),
        "processing_availability_rate": _rate(len(available), len(rows)),
        "conditional_extraction_accuracy": _rate(successes, len(conditional)),
        "overall_extraction_success_rate": _rate(successes, len(scorable)),
        "field_completion_rate": _rate(
            sum(row[f]["completed"] for row in rows for f in ("company", "address")), 2 * len(rows)
        ),
        "extraction_failure_rate": _rate(
            sum(
                not row["approach_available"] or not any(row[f]["completed"] for f in ("company", "address"))
                for row in rows
            ),
            len(rows),
        ),
        "incomplete_extraction_rate": _rate(
            sum(not all(row[f]["completed"] for f in ("company", "address")) for row in rows), len(rows)
        ),
        "average_processing_seconds": _mean([r["document_processing_seconds"] for r in rows]),
        "conditional_average_processing_seconds": _mean(
            [r["document_processing_seconds"] for r in available]
        ),
        "denominators": {
            "processing_availability_rate": len(rows),
            "conditional_extraction_accuracy": len(conditional),
            "overall_extraction_success_rate": len(scorable),
            "field_completion_rate": 2 * len(rows),
            "extraction_failure_rate": len(rows),
            "incomplete_extraction_rate": len(rows),
            "average_processing_seconds": len(rows),
            "conditional_average_processing_seconds": len(available),
        },
    }
    for field in ("company", "address"):
        eligible = [row for row in rows if _scored(row[field])]
        measured = [row[field] for row in eligible if row["approach_available"]]
        for metric in (
            "exact_match",
            "normalized_match",
            "text_similarity",
            "character_error_rate",
            "word_error_rate",
        ):
            suffix = {
                "exact_match": "exact_match_rate",
                "normalized_match": "normalized_match_rate",
                "text_similarity": "similarity",
            }.get(metric, metric)
            key = f"{field}_{suffix}"
            result[key] = _mean([m[metric] for m in measured])
            result["denominators"][key] = len(measured)
        for metric in ("exact_match", "normalized_match"):
            key = f"{field}_overall_{metric}_rate"
            result[key] = _rate(
                sum(row["approach_available"] and bool(row[field][metric]) for row in eligible), len(eligible)
            )
            result["denominators"][key] = len(eligible)
        result[f"{field}_unscorable_documents"] = len(rows) - len(eligible)
    for metric, label in (
        ("hallucination", "hallucination_rate"),
        ("human_corrected", "human_correction_rate"),
    ):
        annotated = [
            row[f][metric] for row in rows for f in ("company", "address") if type(row[f].get(metric)) is bool
        ]
        result[label] = _mean(annotated)
        result["denominators"][label] = len(annotated)
    components = {}
    for component in sorted({key for row in rows for key in row.get("address_components", {})}):
        observations = [
            row["address_components"][component]
            for row in rows
            if component in row.get("address_components", {})
            and row["address_components"][component]["scored"]
        ]
        components[component] = {
            "surface_text_coverage": _mean([v["text_present"] for v in observations]),
            "denominator": len(observations),
        }
    result["address_component_metrics"] = components
    return result


def summarize(rows: list[dict]) -> dict:
    """Never discard failures; legacy accuracy keys are conditional and have denominators."""
    return {
        mode: _summarize_mode([r for r in rows if r["requested_mode"] == mode])
        for mode in tuple(dict.fromkeys(r["requested_mode"] for r in rows)) or ("ocr",)
    }


def validate_reference(reference) -> dict:
    if reference is None or isinstance(reference, str):
        return {"value": reference, "scorable": bool(reference and reference.strip())}
    if (
        not isinstance(reference, dict)
        or type(reference.get("scorable")) is not bool
        or reference.get("value") is not None
        and not isinstance(reference["value"], str)
        or reference["scorable"]
        and not (reference.get("value") or "").strip()
    ):
        raise ValueError("Format referensi manual belum lengkap; gunakan scorable=false untuk data ambigu.")
    return reference


def validate_pages(source: Path, pages) -> list[Path]:
    if not isinstance(pages, list) or not 1 <= len(pages) <= MAX_DOCUMENT_PAGES:
        raise ValueError("Setiap hardfile memerlukan satu halaman atau lebih (maksimum 100).")
    paths = []
    for value in pages:
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Halaman manifest harus berupa path relatif.")
        relative = Path(value)
        path = (source / relative).resolve()
        if (
            relative.is_absolute()
            or source.resolve() not in path.parents
            or any(part == "__MACOSX" or part.startswith("._") for part in relative.parts)
            or path.suffix.lower() not in {".jpg", ".jpeg", ".png"}
            or not path.is_file()
        ):
            raise ValueError("Halaman manifest tidak aman, tidak didukung, atau tidak tersedia.")
        paths.append(path)
    if len(paths) != len(set(paths)):
        raise ValueError("Halaman dalam satu hardfile harus unik.")
    return paths


def component_metrics(address: str | None, components: dict) -> dict:
    """Text presence of human-annotated components; no inferred geographic enrichment."""
    normalized = f" {normalize(address)} "
    return {
        key: {
            "scored": ref["scorable"],
            "score_status": "SCORABLE" if ref["scorable"] else "UNSCORABLE",
            "text_present": f" {normalize(ref['value'])} " in normalized if ref["scorable"] else None,
        }
        for key, value in components.items()
        for ref in (validate_reference(value),)
    }


def validate_annotations(sample: dict) -> None:
    components = sample.get("address_components", {})
    if not isinstance(components, dict) or not set(components) <= ADDRESS_COMPONENTS:
        raise ValueError("Komponen alamat harus menggunakan nama komponen anotasi yang didukung.")
    for value in components.values():
        validate_reference(value)
    review = sample.get("human_review", {})
    if not isinstance(review, dict) or not set(review) <= set(FIELDS):
        raise ValueError("Penilaian manusia harus dipetakan ke dua field ekstraksi.")
    for value in review.values():
        if (
            not isinstance(value, dict)
            or not set(value) <= {"hallucination", "human_corrected"}
            or any(type(v) is not bool and v is not None for v in value.values())
        ):
            raise ValueError("Penilaian manusia harus berupa boolean atau null.")


def load_research_manifest(manifest_path: Path) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or manifest.get("approved_for_research") is not True:
        raise ValueError("Manifest harus menyatakan approved_for_research=true berdasarkan izin nyata.")
    if manifest.get("split") not in {"development", "test"}:
        raise ValueError("Pisahkan development dan test menggunakan atribut split.")
    documents = manifest.get("documents")
    if not isinstance(documents, list) or not documents:
        raise ValueError("Manifest harus memiliki daftar hardfile yang tidak kosong.")
    if manifest.get("preprocessing", "original") not in {
        "original",
        "normal",
        "faded",
        "dark",
        "yellowed",
        "clahe",
        "otsu",
        "adaptive",
    }:
        raise ValueError("Mode preprocessing benchmark tidak didukung.")
    identifiers = []
    for sample in documents:
        if not isinstance(sample, dict) or not isinstance(sample.get("id"), str) or not sample["id"].strip():
            raise ValueError("Setiap hardfile memerlukan ID teks yang unik.")
        identifiers.append(sample["id"])
        validate_pages(manifest_path.parent.resolve(), sample.get("pages"))
        truth = sample.get("ground_truth")
        if not isinstance(truth, dict) or set(truth) != set(FIELDS):
            raise ValueError("Dua referensi ground_truth wajib tersedia.")
        for value in truth.values():
            validate_reference(value)
        validate_annotations(sample)
        manual, assisted = sample.get("manual_workflow_seconds"), sample.get("assisted_workflow_seconds")
        if manual is not None or assisted is not None:
            efficiency(manual, assisted)
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("ID hardfile harus unik.")
    return manifest


def read_ocr_paths(paths: list[Path], preprocess_image, mode: str = "normal") -> dict:
    """Decode/preprocess/OCR one bounded page at a time and release its images."""
    from PIL import Image, ImageOps
    from modules.ocr_engine import run_ocr_with_metadata

    started = time.perf_counter()
    texts, engines, characters, byte_count = [], [], 0, 0
    try:
        for path in paths:
            size = path.stat().st_size
            byte_count += size
            if not 0 < size <= MAX_PAGE_BYTES or byte_count > MAX_DOCUMENT_BYTES:
                raise ValueError("Batas ukuran dokumen benchmark terlampaui.")
            with Image.open(path) as original:
                expected = "PNG" if path.suffix.lower() == ".png" else "JPEG"
                if original.format != expected or original.width * original.height > MAX_PAGE_PIXELS:
                    raise ValueError("Format atau dimensi gambar tidak didukung.")
                oriented = ImageOps.exif_transpose(original)
                page = oriented.convert("RGB")
                if oriented is not original:
                    oriented.close()
            processed = None
            try:
                processed = preprocess_image(page, mode=mode)
                text, label = run_ocr_with_metadata(processed)
                if label != "RapidOCR":
                    raise RuntimeError("Backend OCR tidak sesuai RapidOCR.")
                characters += len(text)
                if characters > MAX_OCR_CHARACTERS:
                    raise ValueError("Batas teks OCR benchmark terlampaui.")
                texts.append(text)
                engines.append(label)
            finally:
                if processed is not None and processed is not page:
                    processed.close()
                page.close()
        return {
            "text": "\n\n".join(texts),
            "engines": engines,
            "error_type": None,
            "seconds": time.perf_counter() - started,
        }
    except Exception as exc:
        return {
            "text": "",
            "engines": engines,
            "error_type": type(exc).__name__,
            "seconds": time.perf_counter() - started,
        }


def processing_status(available: bool, result: dict) -> str:
    if not available:
        return "FAILED"
    completed = sum(bool((result.get(key) or "").strip()) for key in ("uraian_informasi", "alamat"))
    return ("EMPTY", "PARTIAL", "COMPLETE")[completed]


def evaluate_manifest(manifest_path: Path) -> dict:
    from config.settings import get_settings
    from dataclasses import asdict
    from modules.ai_client import get_ai_client
    from modules.extractor import extract_document
    from modules.preprocessor import preprocess_image

    manifest_path = Path(manifest_path)
    manifest = load_research_manifest(manifest_path)  # complete preflight before model/service access
    try:
        model_info = get_ai_client().health_check()
    except Exception as exc:
        model_info = {"available": False, "error_type": type(exc).__name__}
    rows = []
    preprocessing = manifest.get("preprocessing", "original")
    for sample in manifest["documents"]:
        cpu_started = time.process_time()
        ocr = {"text": "", "engines": [], "seconds": 0, "error_type": None}
        try:
            from modules.ocr_engine import get_ocr_engine

            engine = get_ocr_engine()
            if engine["engine"] != "rapidocr":
                raise RuntimeError("Benchmark hanya menggunakan RapidOCR + Gemma lokal.")
            ocr = read_ocr_paths(
                validate_pages(manifest_path.parent.resolve(), sample["pages"]),
                preprocess_image,
                preprocessing,
            )
        except Exception as exc:
            ocr = {**ocr, "error_type": type(exc).__name__}
        started = time.perf_counter()
        result, metadata = {}, {"method": "manual", "warnings": []}
        if ocr["error_type"] or not ocr["text"].strip():
            metadata = {
                **metadata,
                "warnings": [
                    f"OCR gagal: {ocr['error_type']}" if ocr["error_type"] else "Teks OCR kosong; isi manual."
                ],
            }
        else:
            try:
                result, metadata = extract_document(ocr["text"], mode="ocr")
            except Exception as exc:
                metadata = {**metadata, "warnings": [f"Ekstraksi gagal: {type(exc).__name__}"]}
        elapsed = time.perf_counter() - started
        available = metadata["method"] == "ocr_gemma" and bool(model_info.get("available"))
        scores = {}
        for key, label in (("nama_perusahaan", "company"), ("alamat", "address")):
            reference = validate_reference(sample["ground_truth"][key])
            scores[label] = field_metrics(
                result.get("uraian_informasi" if label == "company" else "alamat"),
                reference["value"],
                scorable=reference["scorable"],
                **sample.get("human_review", {}).get(key, {}),
            )
        rows.append(
            {
                "document_id": sample["id"],
                "requested_mode": "ocr",
                "actual_method": metadata["method"],
                "approach_available": available,
                "processing_status": processing_status(available, result),
                "result": result,
                **scores,
                "address_components": component_metrics(
                    result.get("alamat"), sample.get("address_components", {})
                ),
                "ocr_engine": "RapidOCR" if ocr["engines"] else None,
                "preprocessing": preprocessing,
                "ocr_seconds": ocr["seconds"],
                "inference_and_validation_seconds": elapsed,
                "document_processing_seconds": elapsed + ocr["seconds"],
                "cpu_process_seconds": time.process_time() - cpu_started,
                "process_peak_rss_kib_linux": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
                if platform.system() == "Linux"
                else None,
                "manual_workflow_seconds": sample.get("manual_workflow_seconds"),
                "assisted_workflow_seconds": sample.get("assisted_workflow_seconds"),
                "efficiency_percent": efficiency(
                    sample["manual_workflow_seconds"], sample["assisted_workflow_seconds"]
                )
                if sample.get("manual_workflow_seconds") is not None
                else None,
                "warnings": metadata.get("warnings", []),
            }
        )
    return {
        "metrics_version": METRICS_VERSION,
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

    write_private_json(args.output, evaluate_manifest(args.manifest))


if __name__ == "__main__":
    main()
