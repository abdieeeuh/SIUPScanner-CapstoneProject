"""Prepare/apply private officer accounts; never print passwords or identifiers."""

from __future__ import annotations
import argparse
import json
from pathlib import Path

from modules.officer_provisioning import prepare_package, apply_package
from modules.officer_sql import export_officer_sql


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prepare = commands.add_parser("prepare", help="Buat paket privat, tanpa koneksi database")
    prepare.add_argument("--output-dir", type=Path, required=True)
    apply = commands.add_parser("apply", help="Impor transaksional dengan administrator aktif")
    apply.add_argument("package", type=Path)
    apply.add_argument("--admin-id", type=int, required=True)
    apply.add_argument("--backup-dir", type=Path, default=Path(".local/backups/provisioning"))
    export = commands.add_parser("export-sql", help="Ekspor SQL privat dari paket terverifikasi yang sama")
    export.add_argument("package", type=Path)
    export.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.action == "prepare":
            result = prepare_package(args.output_dir)
        elif args.action == "export-sql":
            result = export_officer_sql(args.package, args.output)
        else:
            receipt = apply_package(args.package, args.admin_id, args.backup_dir)
            result = {
                "database": receipt["database"],
                "counts": receipt["counts"],
                "receipt_path": str(args.package.parent / "apply-receipt.json"),
            }
        print(json.dumps(result, ensure_ascii=False))
        return 0
    except ValueError as exc:
        print(str(exc))
    except Exception as exc:
        # SQL/OS exception messages may contain names, hashes, or private paths.
        print(
            f"Paket belum dapat diproses ({type(exc).__name__}). Periksa konfigurasi, akses, dan receipt sebelum mencoba ulang."
        )
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
