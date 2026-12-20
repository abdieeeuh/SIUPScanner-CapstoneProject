"""
modules/excel_handler.py
------------------------
Manages persistence of archive records to an Excel (.xlsx) file.

- Creates file with header on first call.
- Appends new rows without overwriting existing data.
- Provides byte-stream reader for Streamlit download button.
"""

from __future__ import annotations

import io
from pathlib import Path

import pandas as pd
from openpyxl import load_workbook


# ---------------------------------------------------------------------------
# Column definitions (preserves order as per the specification)
# ---------------------------------------------------------------------------

COLUMNS = [
    "PETUGAS",
    "JENIS ARSIP / URAIAN INFORMASI",
    "ALAMAT",
    "TAHUN",
    "TINGKAT PERKEMBANGAN",
    "JUMLAH",
    "NOMOR BOKS",
    "NOMOR BERKAS",
    "FOLDER_ARSIP",          # relative path to the archive folder on disk
]


def safe_spreadsheet_value(value):
    """Neutralize spreadsheet formulas in untrusted text without altering numbers."""
    if isinstance(value, str) and value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _safe_frame(frame: pd.DataFrame) -> pd.DataFrame:
    return frame.apply(lambda column: column.map(safe_spreadsheet_value))


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def append_to_excel(data: dict, filepath: str | Path) -> None:
    """
    Append a single record (dict) to the Excel file at *filepath*.

    If the file does not yet exist, it is created with the correct headers
    and column formatting.  No existing rows are modified.

    Parameters
    ----------
    data     : dict — keys must match COLUMNS (extras are silently ignored)
    filepath : str | Path — path to the .xlsx file
    """
    filepath = Path(filepath)

    # Build a one-row DataFrame in the correct column order
    row_data = {col: [safe_spreadsheet_value(data.get(col, ""))] for col in COLUMNS}
    new_row_df = pd.DataFrame(row_data)

    if filepath.exists():
        _append_openpyxl(new_row_df, filepath)
    else:
        _create_with_header(new_row_df, filepath)


def get_excel_bytes(filepath: str | Path) -> bytes | None:
    """
    Read the Excel file at *filepath* and return its contents as bytes,
    suitable for `st.download_button(data=...)`.

    Returns None if the file does not exist.
    """
    filepath = Path(filepath)
    if not filepath.exists():
        return None

    # Older workbooks may contain unsafe values saved before sanitization.
    workbook = load_workbook(filepath)
    for sheet in workbook.worksheets:
        for row in sheet.iter_rows():
            for cell in row:
                cell.value = safe_spreadsheet_value(cell.value)
    output = io.BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def get_record_count(filepath: str | Path) -> int:
    """Return the number of data rows (excluding header) in the Excel file."""
    filepath = Path(filepath)
    if not filepath.exists():
        return 0
    try:
        df = pd.read_excel(filepath, engine="openpyxl")
        return len(df)
    except Exception:
        return 0


def get_records_df(filepath: str | Path) -> pd.DataFrame:
    """Read all saved records from *filepath*, returning an empty DataFrame if absent."""
    filepath = Path(filepath)
    if not filepath.exists():
        return pd.DataFrame(columns=COLUMNS)
    try:
        df = pd.read_excel(filepath, engine="openpyxl", dtype={"TAHUN": str, "NOMOR BOKS": str})
        return df.astype(object).where(pd.notna(df), "")
    except Exception:
        return pd.DataFrame(columns=COLUMNS)


def get_next_berkas_number(filepath: str | Path) -> int:
    """Return max(NOMOR BERKAS) + 1 from *filepath*, or 1 if empty/absent."""
    df = get_records_df(filepath)
    if df.empty or "NOMOR BERKAS" not in df.columns:
        return 1
    nums = pd.to_numeric(df["NOMOR BERKAS"], errors="coerce").dropna()
    return int(nums.max()) + 1 if not nums.empty else 1


def check_duplicate_record(filepath: str | Path, uraian: str, tahun: str) -> bool:
    """Return True if an identical (uraian, tahun) entry already exists in *filepath*."""
    df = get_records_df(filepath)
    if df.empty:
        return False
    u_norm = uraian.strip().casefold()
    t_norm = (tahun.strip() or "-")
    if not u_norm:
        return False
    col_u = df["JENIS ARSIP / URAIAN INFORMASI"].astype(str).str.strip().str.casefold()
    col_t = df["TAHUN"].astype(str).str.strip().replace("", "-")
    return bool(((col_u == u_norm) & (col_t == t_norm)).any())


def append_eval_log(entry: dict, log_path: str | Path = "evaluasi_log.csv") -> None:
    """Append a processing & HITL evaluation metrics row to *log_path* (CSV)."""
    log_path = Path(log_path)
    row_df = _safe_frame(pd.DataFrame([entry]))
    if log_path.exists():
        try:
            existing_df = pd.read_csv(log_path, encoding="utf-8")
            combined = pd.concat([existing_df, row_df], ignore_index=True)
            _safe_frame(combined).to_csv(log_path, index=False, encoding="utf-8")
            return
        except Exception:
            pass
    row_df.to_csv(log_path, mode="a", header=not log_path.exists(), index=False, encoding="utf-8")


def rebuild_excel_from_records(records: list[dict], filepath: str | Path, *, include_pending: bool = False) -> None:
    """
    Rebuild *filepath* (.xlsx) cleanly from a list of MySQL arsip_siup dicts
    (ascending order), preserving exact COLUMNS and header styling.
    """
    filepath = Path(filepath)
    rows_out = []
    for r in records:
        status = r.get("google_form_status", "LEGACY")
        if not include_pending and (status not in ("SUBMISSION_CONFIRMED", "LEGACY")
                                    or (status == "SUBMISSION_CONFIRMED" and not r.get("nomor_berkas"))):
            continue
        rows_out.append(dict(zip(COLUMNS, _record_values(r))))
        if include_pending:
            rows_out[-1]["STATUS GOOGLE FORM"] = status
    output_columns = COLUMNS + (["STATUS GOOGLE FORM"] if include_pending else [])
    df = pd.DataFrame(rows_out, columns=output_columns)
    _create_with_header(df, filepath)


def dataframe_to_excel_bytes(df: pd.DataFrame) -> bytes:
    """Serialize any archive DataFrame (e.g. filtered view) into styled .xlsx bytes."""
    out_df = df.copy()
    for col in COLUMNS:
        if col not in out_df.columns:
            out_df[col] = ""
    out_df = _safe_frame(out_df[COLUMNS + (["STATUS GOOGLE FORM"] if "STATUS GOOGLE FORM" in out_df.columns else [])])
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        out_df.to_excel(writer, index=False, sheet_name="Rekap Arsip")
        _style_worksheet(writer.sheets["Rekap Arsip"])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _create_with_header(df: pd.DataFrame, filepath: Path) -> None:
    """Create a brand-new Excel file with header row and auto-fitted columns."""
    filepath.parent.mkdir(parents=True, exist_ok=True)

    import os
    import tempfile
    fd, temp_name = tempfile.mkstemp(suffix=".xlsx", prefix=".rekap-", dir=filepath.parent)
    os.close(fd)
    try:
        with pd.ExcelWriter(temp_name, engine="openpyxl") as writer:
            _safe_frame(df).to_excel(writer, index=False, sheet_name="Rekap Arsip")
            _style_worksheet(writer.sheets["Rekap Arsip"])
        os.replace(temp_name, filepath)
    finally:
        Path(temp_name).unlink(missing_ok=True)


def _append_openpyxl(df: pd.DataFrame, filepath: Path) -> None:
    """
    Append rows to an existing .xlsx file using openpyxl directly.

    Auto-migration: if the existing file was created with an older schema
    (fewer columns), missing column headers are added to the header row
    so the file stays consistent after a schema update (e.g. adding
    FOLDER_ARSIP).
    """
    from openpyxl.styles import Font, PatternFill, Alignment

    wb = load_workbook(filepath)
    ws = wb.active

    # --- Schema migration: add any missing column headers ---
    existing_col_count = ws.max_column
    if existing_col_count < len(COLUMNS):
        header_fill  = PatternFill("solid", fgColor="1F4E79")
        header_font  = Font(bold=True, color="FFFFFF", size=11)
        center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)
        from openpyxl.utils import get_column_letter

        for col_idx in range(existing_col_count + 1, len(COLUMNS) + 1):
            col_name = COLUMNS[col_idx - 1]
            cell = ws.cell(row=1, column=col_idx)
            cell.value     = col_name
            cell.font      = header_font
            cell.fill      = header_fill
            cell.alignment = center_align
            # Set column width
            col_widths = {"FOLDER_ARSIP": 55}
            ws.column_dimensions[get_column_letter(col_idx)].width = (
                col_widths.get(col_name, 20)
            )

    # --- Append data row ---
    for _, row in df.iterrows():
        ws.append([safe_spreadsheet_value(row.get(col, "")) for col in COLUMNS])

    import os
    import tempfile
    fd, temp_name = tempfile.mkstemp(suffix=".xlsx", prefix=".rekap-", dir=filepath.parent)
    os.close(fd)
    try:
        wb.save(temp_name)
        os.replace(temp_name, filepath)
    finally:
        wb.close()
        Path(temp_name).unlink(missing_ok=True)



def _style_worksheet(ws) -> None:
    """Apply basic formatting: bold header, auto-width columns."""
    from openpyxl.styles import Font, PatternFill, Alignment
    from openpyxl.utils import get_column_letter

    header_fill  = PatternFill("solid", fgColor="1F4E79")   # dark blue
    header_font  = Font(bold=True, color="FFFFFF", size=11)
    center_align = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for col_idx, col_name in enumerate(COLUMNS, start=1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font      = header_font
        cell.fill      = header_fill
        cell.alignment = center_align

    # Set reasonable column widths
    col_widths = {
        "PETUGAS": 30,
        "JENIS ARSIP / URAIAN INFORMASI": 45,
        "ALAMAT": 45,
        "TAHUN": 10,
        "TINGKAT PERKEMBANGAN": 22,
        "JUMLAH": 10,
        "NOMOR BOKS": 15,
        "NOMOR BERKAS": 15,
        "FOLDER_ARSIP": 55,
    }
    for col_idx, col_name in enumerate(COLUMNS, start=1):
        letter = get_column_letter(col_idx)
        ws.column_dimensions[letter].width = col_widths.get(col_name, 20)

    # Freeze the header row
    ws.freeze_panes = "A2"


def _record_values(record: dict) -> list:
    """Canonical export representation, shared with independent workbook checks."""
    return [record.get("petugas", ""), record.get("uraian_informasi", ""),
            record.get("alamat", ""), record.get("tahun", "-") or "-",
            record.get("tingkat_perkembangan", "BAIK"), int(record.get("jumlah", 1)),
            record.get("nomor_boks", ""), record.get("nomor_berkas") or "",
            record.get("folder_arsip", "")]


def validate_recap(path_or_bytes, records: list[dict] | None = None, *, box_number=None) -> bool:
    """Validate actual recap data, optionally against authoritative MySQL rows.

    Header-only files, pending records and duplicated official identities fail.
    Accept bytes for restore validation before writing files to the filesystem.
    """
    source = io.BytesIO(path_or_bytes) if isinstance(path_or_bytes, bytes) else path_or_bytes
    workbook = None
    try:
        workbook = load_workbook(source, read_only=True, data_only=False)
        sheet = workbook.active
        rows = sheet.iter_rows(values_only=True)
        if list(next(rows)) != COLUMNS:
            return False
        values = list(rows)
        if not values or not _valid_recap_rows(values, box_number):
            return False
        if records is None:
            return True
        if not records or any(r.get("google_form_status") != "SUBMISSION_CONFIRMED"
                              or not r.get("nomor_berkas") for r in records):
            return False
        expected = [tuple(safe_spreadsheet_value(v) if v != "" else None
                          for v in _record_values(record)) for record in records]
        return sorted(values, key=lambda row: row[7]) == sorted(expected, key=lambda row: row[7])
    except Exception:
        # openpyxl exposes multiple archive/XML corruption exception types.
        # Validation intentionally fails closed; callers provide the recovery state.
        return False
    finally:
        if workbook is not None:
            workbook.close()


def _valid_recap_rows(rows, box_number) -> bool:
    identities = set()
    for row in rows:
        if len(row) != len(COLUMNS):
            return False
        box, number = row[6:8]
        if (not isinstance(box, str) or not box or type(number) is not int or number < 1
                or row[5] != 1 or (box_number is not None and box != str(box_number))
                or (box, number) in identities):
            return False
        if any(isinstance(value, str) and value.lstrip(" \t\r\n\ufeff").startswith(("=", "+", "-", "@"))
               for value in row if value != "-"):
            return False
        identities.add((box, number))
    return len({identity[0] for identity in identities}) == 1
