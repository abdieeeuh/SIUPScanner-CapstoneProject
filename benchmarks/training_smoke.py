"""Private, resumable local extraction checks on manually reviewed source images.

Never submits Google Forms. Original images, references, OCR and model outputs stay
local. Printed progress contains sample IDs/timing only, not archive contents.
"""

from __future__ import annotations

import argparse
from dataclasses import asdict
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import platform
import tempfile
import threading
import time

from benchmarks.evaluate import (
    METRICS_VERSION,
    component_metrics,
    field_metrics,
    processing_status,
    read_ocr_paths,
    summarize as summarize_metrics,
    validate_annotations,
    validate_pages,
    validate_reference,
)

FIELDS = ("nama_perusahaan", "alamat")
MODES = ("ocr",)
PIPELINE_CONTRACT = "rapidocr_gemma_text_only_v1"
ALLOWED = {".jpg", ".jpeg", ".png"}


def discover_images(directory: Path) -> list[Path]:
    return sorted(
        path
        for path in Path(directory).iterdir()
        if path.is_file() and not path.name.startswith((".", "._")) and path.suffix.lower() in ALLOWED
    )


def _page_path(source: Path, value: str) -> Path:
    return validate_pages(source, [value])[0]


def load_manifest(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("approved_for_local_testing") is not True:
        raise ValueError("Manifest memerlukan izin nyata melalui approved_for_local_testing=true.")
    if data.get("split") != "development_smoke":
        raise ValueError("Dokumen contoh ini menggunakan split development_smoke, bukan test set penelitian.")
    if not isinstance(data.get("source_directory"), str) or not data["source_directory"].strip():
        raise ValueError("Direktori dan sampel manifest wajib tersedia.")
    source = Path(data["source_directory"]).resolve()
    samples = data.get("samples")
    if not source.is_dir() or not isinstance(samples, list) or not samples:
        raise ValueError("Direktori dan sampel manifest wajib tersedia.")
    identifiers = []
    for item in samples:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or not item["id"].strip():
            raise ValueError("Setiap sampel memerlukan ID dan halaman.")
        identifiers.append(item["id"])
        validate_pages(source, item.get("pages"))
        references = item.get("reference", {})
        if not isinstance(references, dict) or set(references) != set(FIELDS):
            raise ValueError("Dua referensi field wajib tersedia; tandai ambigu sebagai scorable=false.")
        for reference in references.values():
            if not isinstance(reference, dict) or type(reference.get("scorable")) is not bool:
                raise ValueError("Format referensi manual belum lengkap.")
            validate_reference(reference)
        validate_annotations(item)
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("ID sampel harus unik.")
    return {**data, "source_directory": str(source)}


def _source_hashes(manifest: dict) -> dict:
    source = Path(manifest["source_directory"])
    hashes = {}
    for sample in manifest["samples"]:
        for name in sample["pages"]:
            with _page_path(source, name).open("rb") as stream:
                hashes[name] = hashlib.file_digest(stream, "sha256").hexdigest()
    return hashes


def write_private_json(path: Path, value: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor, temporary = tempfile.mkstemp(prefix=".evaluation-", dir=path.parent)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as stream:
            json.dump(value, stream, ensure_ascii=False, indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.chmod(temporary, 0o600)
        os.replace(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)


class ResourceSampler:
    """Sample real system CPU and Ollama RSS; these are host metrics, not UI timings."""

    def __init__(self):
        self.stop = threading.Event()
        self.cpu = []
        self.ollama_rss = []
        self.available_memory = []
        self.thread = None

    def _sample(self):
        import psutil

        psutil.cpu_percent(interval=None)
        while not self.stop.wait(0.5):
            self.cpu.append(psutil.cpu_percent(interval=None))
            self.available_memory.append(psutil.virtual_memory().available / 1024**2)
            memory = 0
            for process in psutil.process_iter(["name", "memory_info"]):
                try:
                    if any(
                        name in (process.info["name"] or "").lower() for name in ("ollama", "llama-server")
                    ):
                        memory += process.info["memory_info"].rss
                except (psutil.NoSuchProcess, psutil.AccessDenied, TypeError):
                    continue
            self.ollama_rss.append(memory / 1024**2)

    def __enter__(self):
        self.thread = threading.Thread(target=self._sample, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.stop.set()
        self.thread.join(timeout=2)

    def summary(self):
        return {
            "host_cpu_percent_mean": sum(self.cpu) / len(self.cpu) if self.cpu else None,
            "host_cpu_percent_peak": max(self.cpu) if self.cpu else None,
            "ollama_rss_mib_peak_sampled": max(self.ollama_rss) if self.ollama_rss else None,
            "host_available_memory_mib_min": min(self.available_memory) if self.available_memory else None,
            "sample_interval_seconds": 0.5,
            "note": "Host CPU includes other concurrent work; RSS sum includes shared pages and is not exclusive model RAM.",
        }


def summarize(measurements: list[dict]) -> dict:
    """Share v2 denominators with research evaluator, including failed attempts."""
    converted = [
        {
            **row,
            "company": row["fields"]["nama_perusahaan"],
            "address": row["fields"]["alamat"],
            "document_processing_seconds": row.get("document_processing_seconds", row["inference_seconds"]),
        }
        for row in measurements
    ]
    summary = summarize_metrics(converted)
    for mode, values in summary.items():
        rows = [row for row in measurements if row["requested_mode"] == mode]
        scored = [v for row in rows for v in row["fields"].values() if v["scored"]]
        conditional = [
            v for row in rows if row["approach_available"] for v in row["fields"].values() if v["scored"]
        ]
        timings = [row["inference_seconds"] for row in rows]
        available_timings = [row["inference_seconds"] for row in rows if row["approach_available"]]
        summary[mode] = {
            **values,
            "requested_samples": len(rows),
            "available_samples": values["available_documents"],
            "scored_fields": len(scored),
            "conditional_scored_fields": len(conditional),
            "address_text_similarity_mean": values["address_similarity"],
            "address_character_error_rate_mean": values["address_character_error_rate"],
            "address_word_error_rate_mean": values["address_word_error_rate"],
            "exact_match_rate_scorable_fields": sum(v["exact_match"] for v in conditional) / len(conditional)
            if conditional
            else None,
            "normalized_match_rate_scorable_fields": sum(v["normalized_match"] for v in conditional)
            / len(conditional)
            if conditional
            else None,
            "mean_inference_seconds": sum(timings) / len(timings) if timings else None,
            "maximum_inference_seconds": max(timings) if timings else None,
            "conditional_mean_inference_seconds": sum(available_timings) / len(available_timings)
            if available_timings
            else None,
            "denominators": {
                **values["denominators"],
                "exact_match_rate_scorable_fields": len(conditional),
                "normalized_match_rate_scorable_fields": len(conditional),
                "mean_inference_seconds": len(timings),
                "maximum_inference_seconds": len(timings),
                "conditional_mean_inference_seconds": len(available_timings),
                "address_text_similarity_mean": values["denominators"]["address_similarity"],
                "address_character_error_rate_mean": values["denominators"]["address_character_error_rate"],
                "address_word_error_rate_mean": values["denominators"]["address_word_error_rate"],
            },
            "note": "Development smoke only. Conditional accuracy excludes unavailable jobs; overall metrics include failures. Ambiguous references are UNSCORABLE. No research accuracy claim.",
        }
    return summary


def ocr_runtime_metadata() -> dict:
    """Capture the only supported OCR runtime without initializing its models."""
    from importlib.metadata import PackageNotFoundError, version

    if os.getenv("OCR_ENGINE", "rapidocr").lower() != "rapidocr":
        raise ValueError("Benchmark hanya mendukung RapidOCR + Gemma lokal.")
    versions = {}
    for package in ("rapidocr", "onnxruntime"):
        try:
            versions[package] = version(package)
        except PackageNotFoundError:
            versions[package] = None
    model_hashes = {}
    for kind in ("det", "rec"):
        path = Path(os.getenv(f"RAPIDOCR_{kind.upper()}_MODEL_PATH", ""))
        model_hashes[kind] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    return {
        "engine": "rapidocr",
        "package_versions": versions,
        "model_version": os.getenv("RAPIDOCR_MODEL_VERSION", "PP-OCRv5"),
        "model_type": os.getenv("RAPIDOCR_MODEL_TYPE", "mobile"),
        "recognition_language": os.getenv("RAPIDOCR_REC_LANG", "en"),
        "model_sha256": model_hashes,
        "cpu_threads": os.getenv("OCR_CPU_THREADS", "2"),
        "preprocessing": "normal",
    }


def _score_fields(fields: dict, references: dict, review: dict | None = None) -> dict:
    return {
        key: field_metrics(
            fields.get("uraian_informasi" if key == "nama_perusahaan" else key),
            references[key].get("value"),
            scorable=references[key]["scorable"],
            **(review or {}).get(key, {}),
        )
        for key in FIELDS
    }


def run_evaluation(
    manifest_path: Path,
    output_path: Path,
    modes=None,
    *,
    client=None,
    extractor=None,
    resume: bool = True,
    progress=None,
) -> dict:
    from config.settings import get_settings
    from modules.ai_client import get_ai_client
    from modules.extractor import extract_document
    from modules.preprocessor import preprocess_image

    manifest_path, output_path = Path(manifest_path), Path(output_path)
    manifest = load_manifest(manifest_path)
    selected_modes = list(MODES if modes is None else modes)
    if selected_modes != list(MODES):
        raise ValueError("Satu-satunya metode pembacaan adalah OCR + Gemma lokal (ocr).")
    if manifest.get("ocr_engine", "RapidOCR") != "RapidOCR":
        raise ValueError("Manifest baru hanya mendukung RapidOCR + Gemma lokal.")
    engine = client or get_ai_client()
    extract = extractor or extract_document
    try:
        model = engine.health_check()
    except Exception as exc:
        model = {"available": False, "error_type": type(exc).__name__}
    source = Path(manifest["source_directory"])
    manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    source_hashes = _source_hashes(manifest)
    settings = {**asdict(get_settings()), "ocr_runtime": ocr_runtime_metadata()}
    signature = hashlib.sha256(
        json.dumps(
            {
                "pipeline_contract": PIPELINE_CONTRACT,
                "manifest": manifest_sha,
                "source_hashes": source_hashes,
                "model": model.get("digest"),
                "settings": settings,
            },
            sort_keys=True,
        ).encode()
    ).hexdigest()
    result = {
        "metrics_version": METRICS_VERSION,
        "evaluation_type": "development_smoke",
        "evaluation_unit": manifest.get("evaluation_unit", "source_image"),
        "pipeline_contract": PIPELINE_CONTRACT,
        "manifest_sha256": manifest_sha,
        "source_sha256": source_hashes,
        "run_signature": signature,
        "measured_at": datetime.now(timezone.utc).isoformat(),
        "model": model,
        "settings": settings,
        "hardware": {
            "platform": platform.platform(),
            "processor": platform.processor(),
            "cpu_count": os.cpu_count(),
            "gpu_measurement": None,
        },
        "grouping_note": manifest.get("grouping_note"),
        "ocr": {},
        "measurements": [],
    }
    if resume and output_path.exists():
        previous = json.loads(output_path.read_text(encoding="utf-8"))
        if (
            previous.get("metrics_version") != METRICS_VERSION
            or previous.get("run_signature") != signature
            or previous.get("pipeline_contract") != PIPELINE_CONTRACT
            or any(row.get("requested_mode") != "ocr" for row in previous.get("measurements", []))
        ):
            raise ValueError(
                "Konfigurasi/model/manifest/metode berubah; gunakan output baru agar hasil lama tidak tercampur."
            )
        result = previous
    for sample in manifest["samples"]:
        if any(
            row["sample_id"] == sample["id"] and row["requested_mode"] == "ocr"
            for row in result["measurements"]
        ):
            continue
        ocr = result["ocr"].get(sample["id"])
        if ocr is None:
            ocr = read_ocr_paths(validate_pages(source, sample["pages"]), preprocess_image)
            result = {**result, "ocr": {**result["ocr"], sample["id"]: ocr}}
            write_private_json(output_path, result)
        started = time.perf_counter()
        with ResourceSampler() as resources:
            if ocr["error_type"] or not ocr["text"].strip():
                fields, metadata = (
                    {"uraian_informasi": "", "alamat": ""},
                    {"method": "manual", "warnings": ["OCR belum terbaca; isi data secara manual."]},
                )
            else:
                try:
                    fields, metadata = extract(ocr["text"], mode="ocr", client=engine)
                except Exception as exc:
                    fields, metadata = (
                        {},
                        {"method": "manual", "warnings": [f"Ekstraksi gagal: {type(exc).__name__}"]},
                    )
        elapsed = time.perf_counter() - started
        row = {
            "sample_id": sample["id"],
            "requested_mode": "ocr",
            "actual_method": metadata["method"],
            "approach_available": metadata["method"] == "ocr_gemma" and bool(model.get("available")),
            "actual_ocr_engines": ocr["engines"],
            "result": fields,
            "fields": _score_fields(fields, sample["reference"], sample.get("human_review")),
            "processing_status": processing_status(
                metadata["method"] == "ocr_gemma" and bool(model.get("available")), fields
            ),
            "address_components": component_metrics(
                fields.get("alamat"), sample.get("address_components", {})
            ),
            "inference_seconds": elapsed,
            "ocr_seconds": ocr["seconds"],
            "document_processing_seconds": elapsed + ocr["seconds"],
            "resources": resources.summary(),
            "extraction_metadata": metadata,
        }
        measurements = [*result["measurements"], row]
        result = {**result, "measurements": measurements, "summary": summarize(measurements)}
        write_private_json(output_path, result)
        if progress:
            progress(
                {
                    "sample_id": sample["id"],
                    "mode": "ocr",
                    "seconds": round(elapsed, 2),
                    "available": row["approach_available"],
                }
            )
    result = {**result, "summary": summarize(result["measurements"])}
    write_private_json(output_path, result)
    return result


def rescore_results(manifest_path: Path, output_path: Path) -> dict:
    """Apply independently reviewed references without rerunning or changing AI outputs."""
    manifest = load_manifest(manifest_path)
    result = json.loads(Path(output_path).read_text(encoding="utf-8"))
    source_hashes = _source_hashes(manifest)
    if result.get("source_sha256") != source_hashes:
        raise ValueError("Dokumen sumber berubah; hasil inferensi lama tidak dapat diberi skor ulang.")
    samples = {sample["id"]: sample for sample in manifest["samples"]}
    rows = []
    for row in result["measurements"]:
        if row["sample_id"] not in samples:
            raise ValueError("Sampel hasil tidak tersedia dalam referensi yang ditinjau.")
        sample = samples[row["sample_id"]]
        rows.append(
            {
                **row,
                "fields": _score_fields(row["result"], sample["reference"], sample.get("human_review")),
                "address_components": component_metrics(
                    row["result"].get("alamat"), sample.get("address_components", {})
                ),
            }
        )
    history = {
        "metrics_version": result.get("metrics_version", "legacy-v1"),
        "summary": result.get("summary"),
        "reference_manifest_sha256": result.get("reference_manifest_sha256", result.get("manifest_sha256")),
        "field_scores": [
            {"sample_id": row["sample_id"], "requested_mode": row["requested_mode"], "fields": row["fields"]}
            for row in result["measurements"]
        ],
    }
    rescored = {
        **result,
        "metrics_version": METRICS_VERSION,
        "rescored_at": datetime.now(timezone.utc).isoformat(),
        "inference_manifest_sha256": result.get("inference_manifest_sha256", result["manifest_sha256"]),
        "reference_manifest_sha256": hashlib.sha256(Path(manifest_path).read_bytes()).hexdigest(),
        "reference_review_note": manifest.get("annotation_status"),
        "measurements": rows,
        "scoring_history": [*result.get("scoring_history", []), history],
        "summary": summarize(rows),
    }
    write_private_json(Path(output_path), rescored)
    return rescored


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--modes", nargs="+", choices=MODES, default=list(MODES))
    parser.add_argument("--no-resume", action="store_true")
    parser.add_argument("--rescore-only", action="store_true")
    args = parser.parse_args()
    result = (
        rescore_results(args.manifest, args.output)
        if args.rescore_only
        else run_evaluation(
            args.manifest,
            args.output,
            args.modes,
            resume=not args.no_resume,
            progress=lambda value: print(json.dumps(value), flush=True),
        )
    )
    print(
        json.dumps(
            {
                "samples": len({r["sample_id"] for r in result["measurements"]}),
                "measurements": len(result["measurements"]),
                "private_output_saved": True,
            }
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
