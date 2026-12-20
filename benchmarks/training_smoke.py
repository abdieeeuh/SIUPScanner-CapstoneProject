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

from benchmarks.evaluate import field_metrics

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
    relative = Path(value)
    path = (source / relative).resolve()
    if (
        relative.is_absolute()
        or source not in path.parents
        or any(part == "__MACOSX" or part.startswith("._") for part in relative.parts)
        or path.suffix.lower() not in ALLOWED
        or not path.is_file()
    ):
        raise ValueError("Halaman manifest tidak aman, tidak didukung, atau tidak tersedia.")
    return path


def load_manifest(path: Path) -> dict:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("approved_for_local_testing") is not True:
        raise ValueError("Manifest memerlukan izin nyata melalui approved_for_local_testing=true.")
    if data.get("split") != "development_smoke":
        raise ValueError("Dokumen contoh ini menggunakan split development_smoke, bukan test set penelitian.")
    source = Path(data.get("source_directory", "")).resolve()
    if not source.is_dir() or not data.get("samples"):
        raise ValueError("Direktori dan sampel manifest wajib tersedia.")
    identifiers = []
    for item in data["samples"]:
        if not isinstance(item.get("id"), str) or not item["id"].strip() or not item.get("pages"):
            raise ValueError("Setiap sampel memerlukan ID dan halaman.")
        identifiers.append(item["id"])
        for page in item["pages"]:
            _page_path(source, page)
        references = item.get("reference", {})
        if set(references) != set(FIELDS):
            raise ValueError("Dua referensi field wajib tersedia; tandai ambigu sebagai scorable=false.")
        for reference in references.values():
            if (
                not isinstance(reference, dict)
                or not isinstance(reference.get("scorable"), bool)
                or (reference["scorable"] and not isinstance(reference.get("value"), str))
                or (reference["scorable"] and not reference["value"].strip())
            ):
                raise ValueError("Format referensi manual belum lengkap.")
    if len(identifiers) != len(set(identifiers)):
        raise ValueError("ID sampel harus unik.")
    return {**data, "source_directory": str(source)}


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
    summary = {}
    for mode in tuple(dict.fromkeys(row["requested_mode"] for row in measurements)) or MODES:
        rows = [r for r in measurements if r["requested_mode"] == mode]
        available = [r for r in rows if r["approach_available"]]
        scored = [value for row in available for value in row["fields"].values() if value["scored"]]
        timings = [row["inference_seconds"] for row in available]
        company = [
            row["fields"]["nama_perusahaan"]
            for row in available
            if row["fields"]["nama_perusahaan"]["scored"]
        ]
        addresses = [row["fields"]["alamat"] for row in available if row["fields"]["alamat"]["scored"]]
        summary[mode] = {
            "requested_samples": len(rows),
            "available_samples": len(available),
            "scored_fields": len(scored),
            "company_exact_match_rate": sum(m["exact_match"] for m in company) / len(company)
            if company
            else None,
            "company_normalized_match_rate": sum(m["normalized_match"] for m in company) / len(company)
            if company
            else None,
            "address_exact_match_rate": sum(m["exact_match"] for m in addresses) / len(addresses)
            if addresses
            else None,
            "address_text_similarity_mean": sum(m["text_similarity"] for m in addresses) / len(addresses)
            if addresses
            else None,
            "address_character_error_rate_mean": sum(m["character_error_rate"] for m in addresses)
            / len(addresses)
            if addresses
            else None,
            "address_word_error_rate_mean": sum(m["word_error_rate"] for m in addresses) / len(addresses)
            if addresses
            else None,
            "exact_match_rate_scorable_fields": sum(m["exact_match"] for m in scored) / len(scored)
            if scored
            else None,
            "normalized_match_rate_scorable_fields": sum(m["normalized_match"] for m in scored) / len(scored)
            if scored
            else None,
            "field_completion_rate": sum(bool(v) for row in available for v in row["result"].values())
            / (2 * len(available))
            if available
            else None,
            "mean_inference_seconds": sum(timings) / len(timings) if timings else None,
            "maximum_inference_seconds": max(timings) if timings else None,
            "hallucination_rate": None,
            "human_correction_rate": None,
            "note": "Small development smoke sample; ambiguous manual references are excluded. No research accuracy claim.",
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


def _read_ocr(pages, preprocess_image) -> dict:
    started = time.perf_counter()
    try:
        from modules.ocr_engine import run_ocr_with_metadata

        readings = [run_ocr_with_metadata(preprocess_image(page, mode="normal")) for page in pages]
        if any(label != "RapidOCR" for _, label in readings):
            raise RuntimeError("Backend OCR tidak sesuai RapidOCR.")
        result = {
            "text": "\n\n".join(text for text, _ in readings),
            "engines": [label for _, label in readings],
            "error_type": None,
        }
    except Exception as exc:
        result = {"text": "", "engines": [], "error_type": type(exc).__name__}
    return {**result, "seconds": time.perf_counter() - started}


def _score_fields(fields: dict, references: dict) -> dict:
    return {
        key: {
            "scored": references[key]["scorable"],
            **(
                field_metrics(
                    fields.get("uraian_informasi" if key == "nama_perusahaan" else key),
                    references[key]["value"],
                )
                if references[key]["scorable"]
                else {}
            ),
        }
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
    from modules.preprocessor import load_document_pages, preprocess_image

    manifest_path, output_path = Path(manifest_path), Path(output_path)
    manifest = load_manifest(manifest_path)
    selected_modes = list(MODES if modes is None else modes)
    if selected_modes != list(MODES):
        raise ValueError("Satu-satunya metode pembacaan adalah OCR + Gemma lokal (ocr).")
    if manifest.get("ocr_engine", "RapidOCR") != "RapidOCR":
        raise ValueError("Manifest baru hanya mendukung RapidOCR + Gemma lokal.")
    engine = client or get_ai_client()
    extract = extractor or extract_document
    model = engine.health_check()
    source = Path(manifest["source_directory"])
    manifest_sha = hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    source_hashes = {
        name: hashlib.sha256(_page_path(source, name).read_bytes()).hexdigest()
        for sample in manifest["samples"]
        for name in sample["pages"]
    }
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
            previous.get("run_signature") != signature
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
            pages = []
            for name in sample["pages"]:
                path = _page_path(source, name)
                pages.extend(load_document_pages(path.read_bytes(), path.name))
            ocr = _read_ocr(pages, preprocess_image)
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
                fields, metadata = extract(ocr["text"], mode="ocr", client=engine)
        elapsed = time.perf_counter() - started
        row = {
            "sample_id": sample["id"],
            "requested_mode": "ocr",
            "actual_method": metadata["method"],
            "approach_available": metadata["method"] == "ocr_gemma" and bool(model.get("available")),
            "actual_ocr_engines": ocr["engines"],
            "result": fields,
            "fields": _score_fields(fields, sample["reference"]),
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
    source = Path(manifest["source_directory"])
    source_hashes = {
        name: hashlib.sha256(_page_path(source, name).read_bytes()).hexdigest()
        for sample in manifest["samples"]
        for name in sample["pages"]
    }
    if result.get("source_sha256") != source_hashes:
        raise ValueError("Dokumen sumber berubah; hasil inferensi lama tidak dapat diberi skor ulang.")
    references = {sample["id"]: sample["reference"] for sample in manifest["samples"]}
    for row in result["measurements"]:
        if row["sample_id"] not in references:
            raise ValueError("Sampel hasil tidak tersedia dalam referensi yang ditinjau.")
        fields = {}
        for key in FIELDS:
            reference = references[row["sample_id"]][key]
            prediction = row["result"].get("uraian_informasi" if key == "nama_perusahaan" else key)
            fields[key] = {
                "scored": reference["scorable"],
                **(field_metrics(prediction, reference["value"]) if reference["scorable"] else {}),
            }
        row["fields"] = fields
    result["inference_manifest_sha256"] = result.get("inference_manifest_sha256", result["manifest_sha256"])
    result["reference_manifest_sha256"] = hashlib.sha256(Path(manifest_path).read_bytes()).hexdigest()
    result["reference_review_note"] = manifest.get("annotation_status")
    result["summary"] = summarize(result["measurements"])
    write_private_json(Path(output_path), result)
    return result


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
