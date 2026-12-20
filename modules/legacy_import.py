"""Administrator-only import of legacy archives; never marks remote submissions confirmed."""
from __future__ import annotations

def import_excel_records(
    excel_bytes: bytes,
    user_id: int | None = None,
    default_petugas: str = "",
    default_boks: str = "BOKS-01",
    default_doc_type: str = "SIUP",
) -> tuple[bool, int, int, str]:
    """
    Bulk-import legacy archive rows from an .xlsx byte payload into MySQL arsip_siup.
    Maps standard SKIP headers as well as common legacy aliases and skips exact duplicates.
    """
    from modules.db_manager import get_connection
    import io
    import pandas as pd

    if not excel_bytes:
        return False, 0, 0, "File Excel kosong."

    try:
        df = pd.read_excel(io.BytesIO(excel_bytes), engine="openpyxl", dtype=str).fillna("")
    except Exception as exc:
        return False, 0, 0, f"Gagal membaca file Excel: {exc}"

    if df.empty:
        return False, 0, 0, "Sheet Excel tidak memiliki baris data."

    # Normalize column lookup map (case-insensitive)
    col_map = {str(c).strip().upper(): c for c in df.columns}

    def _pick(row_dict: dict, candidates: tuple[str, ...], fallback: str = "") -> str:
        for cand in candidates:
            if cand in col_map:
                v = str(row_dict.get(col_map[cand], "")).strip()
                if v:
                    return v
        return fallback

    if user_id is None:
        return False, 0, 0, "Impor data lama memerlukan administrator aktif."
    with get_connection() as conn, conn.cursor() as cur:
        cur.execute("SELECT role,is_active FROM users WHERE id=%s", (user_id,))
        actor = cur.fetchone()
        if not actor or actor['role'] != 'admin' or not actor['is_active']:
            return False, 0, 0, "Akses administrator diperlukan."
    inserted = 0
    skipped = 0
    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                # Track next berkas per boks dynamically
                next_berkas_cache: dict[str, int] = {}

                for _, row in df.iterrows():
                    rd = row.to_dict()
                    uraian = _pick(
                        rd,
                        (
                            "JENIS ARSIP / URAIAN INFORMASI",
                            "URAIAN INFORMASI",
                            "URAIAN",
                            "NAMA PERUSAHAAN",
                            "PERUSAHAAN",
                            "JUDUL",
                        ),
                    )
                    if not uraian:
                        skipped += 1
                        continue

                    boks = _pick(rd, ("NOMOR BOKS", "NO BOKS", "BOKS"), default_boks.strip() or "BOKS-01")
                    tahun_raw = _pick(rd, ("TAHUN", "THN", "YEAR"), "-")
                    tahun = tahun_raw[:4] if tahun_raw[:4].isdigit() else "-"
                    alamat = _pick(rd, ("ALAMAT", "LOKASI", "ADDRESS"), "")
                    petugas = _pick(rd, ("PETUGAS", "OPERATOR", "PEGAWAI"), default_petugas)
                    tingkat = _pick(rd, ("TINGKAT PERKEMBANGAN", "KONDISI", "STATUS FISIK"), "BAIK").upper()
                    if tingkat not in ("BAIK", "RUSAK", "SOBEK"):
                        tingkat = "BAIK"
                    jml_str = _pick(rd, ("JUMLAH", "JML", "QTY"), "1")
                    try:
                        jumlah = max(1, int(float(jml_str)))
                    except Exception:
                        jumlah = 1

                    # Duplicate check in same boks
                    cur.execute(
                        """
                        SELECT 1 FROM arsip_siup
                        WHERE nomor_boks = %s
                          AND LOWER(TRIM(uraian_informasi)) = %s
                          AND COALESCE(NULLIF(TRIM(tahun), ''), '-') = %s
                        LIMIT 1
                        """,
                        (boks, uraian.casefold(), tahun),
                    )
                    if cur.fetchone() is not None:
                        skipped += 1
                        continue

                    berkas_str = _pick(rd, ("NOMOR BERKAS", "NO BERKAS", "BERKAS", "NO"), "")
                    try:
                        berkas_no = int(float(berkas_str)) if berkas_str else 0
                    except Exception:
                        berkas_no = 0
                    if berkas_no <= 0:
                        if boks not in next_berkas_cache:
                            cur.execute(
                                "SELECT COALESCE(MAX(nomor_berkas), 0) AS mx FROM arsip_siup WHERE nomor_boks = %s",
                                (boks,),
                            )
                            mx_r = cur.fetchone()
                            next_berkas_cache[boks] = int(mx_r["mx"] or 0) + 1
                        berkas_no = next_berkas_cache[boks]
                        next_berkas_cache[boks] += 1

                    cur.execute(
                        """
                        INSERT INTO arsip_siup (
                            user_id, petugas, uraian_informasi, alamat, tahun,
                            tingkat_perkembangan, jumlah, nomor_boks, nomor_berkas,
                            folder_arsip, jenis_dokumen
                        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                        """,
                        (
                            user_id,
                            petugas,
                            uraian,
                            alamat,
                            tahun,
                            tingkat,
                            jumlah,
                            boks,
                            berkas_no,
                            _pick(rd, ("FOLDER_ARSIP", "FOLDER"), ""),
                            default_doc_type,
                        ),
                    )
                    inserted += 1
            conn.commit()
    except Exception:
        return False, 0, skipped, "Impor belum berhasil. Periksa konflik nomor dan layanan database."

    return (
        True,
        inserted,
        skipped,
        f"Impor selesai: {inserted} arsip ditambahkan ke MySQL ({skipped} baris kosong/duplikat dilewati).",
    )
