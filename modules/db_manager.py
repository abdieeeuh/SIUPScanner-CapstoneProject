"""
modules/db_manager.py
---------------------
Manages connection, schema initialization, and archive CRUD on XAMPP MySQL
(database: arsip_vision, tables: users & arsip_siup).
"""

from __future__ import annotations

import os
import re
from dotenv import load_dotenv

load_dotenv()
from contextlib import contextmanager
from typing import TYPE_CHECKING, Iterator

if TYPE_CHECKING:
    import pandas as pd

MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("MYSQL_USER", "arsip_app")
MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "arsip_vision")


def _import_pymysql():
    try:
        import pymysql
        import pymysql.cursors
        return pymysql
    except ImportError as exc:
        raise RuntimeError(
            "Library 'pymysql' belum terpasang. Jalankan: pip install pymysql"
        ) from exc


@contextmanager
def get_connection(use_db: bool = True, timeout: int = 5) -> Iterator:
    """Yield a PyMySQL DictCursor connection to XAMPP MySQL."""
    if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,63}", MYSQL_DATABASE):
        raise ValueError("Nama database tidak valid.")
    pymysql = _import_pymysql()
    conn = pymysql.connect(
        host=MYSQL_HOST,
        port=MYSQL_PORT,
        user=MYSQL_USER,
        password=MYSQL_PASSWORD,
        database=MYSQL_DATABASE if use_db else None,
        charset="utf8mb4",
        cursorclass=pymysql.cursors.DictCursor,
        connect_timeout=timeout,
        autocommit=False,
    )
    try:
        yield conn
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def mysql_online() -> bool:
    """Return True if XAMPP MySQL is reachable and database exists/connectable."""
    try:
        with get_connection(use_db=False, timeout=2) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT 1")
        return True
    except Exception:
        return False


def init_mysql_schema() -> None:
    """Compatibility facade; deployment uses the backed-up migrations runner."""
    from modules.db_schema import init_mysql_schema as initialize
    initialize()


def insert_arsip_record(
    data: dict,
    user_id: int | None = None,
    jenis_dokumen: str = "SIUP",
    ocr_text: str = "",
    file_sha256: str = "",
) -> int:
    """Retired write path: local save must not allocate an official file number."""
    raise ValueError("Gunakan ArchiveService untuk draft, verifikasi, dan konfirmasi submission.")


def get_mysql_record_count(nomor_boks: str | None = None) -> int:
    """Return count of archive rows in arsip_siup (filtered by boks if provided)."""
    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            if nomor_boks:
                cur.execute(
                    "SELECT COUNT(*) AS cnt FROM arsip_siup WHERE nomor_boks = %s",
                    (nomor_boks.strip(),),
                )
            else:
                cur.execute("SELECT COUNT(*) AS cnt FROM arsip_siup")
            row = cur.fetchone()
    return int(row["cnt"]) if row else 0


def get_mysql_next_berkas_number(nomor_boks: str) -> int:
    """Return max(nomor_berkas) + 1 in arsip_siup for *nomor_boks*, or 1 if empty."""
    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT COALESCE(MAX(nomor_berkas), 0) AS max_no FROM arsip_siup WHERE nomor_boks = %s",
                (nomor_boks.strip(),),
            )
            row = cur.fetchone()
    max_no = int(row["max_no"]) if row and row["max_no"] is not None else 0
    return max_no + 1


def check_mysql_duplicate(nomor_boks: str, uraian: str, tahun: str) -> bool:
    """Return True if an identical (uraian, tahun) entry exists in *nomor_boks*."""
    u_norm = uraian.strip().casefold()
    t_norm = tahun.strip() or "-"
    if not u_norm:
        return False
    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT 1 FROM arsip_siup
                WHERE nomor_boks = %s
                  AND LOWER(TRIM(uraian_informasi)) = %s
                  AND COALESCE(NULLIF(TRIM(tahun), ''), '-') = %s
                LIMIT 1
                """,
                (nomor_boks.strip(), u_norm, t_norm),
            )
            return cur.fetchone() is not None


def get_arsip_df(nomor_boks: str | None = None, limit: int | None = None) -> "pd.DataFrame":
    """Query arsip_siup into a DataFrame matching Excel COLUMNS order."""
    import pandas as pd
    from modules.excel_handler import COLUMNS

    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            base_sql = (
                "SELECT petugas AS `PETUGAS`, "
                "uraian_informasi AS `JENIS ARSIP / URAIAN INFORMASI`, "
                "alamat AS `ALAMAT`, "
                "tahun AS `TAHUN`, "
                "tingkat_perkembangan AS `TINGKAT PERKEMBANGAN`, "
                "jumlah AS `JUMLAH`, "
                "nomor_boks AS `NOMOR BOKS`, "
                "nomor_berkas AS `NOMOR BERKAS`, "
                "folder_arsip AS `FOLDER_ARSIP` "
                "FROM arsip_siup "
            )
            params = []
            if nomor_boks:
                base_sql += "WHERE nomor_boks = %s "
                params.append(nomor_boks.strip())
            base_sql += "ORDER BY id ASC"
            if limit is not None:
                base_sql += " LIMIT %s"
                params.append(max(1,int(limit)))
            cur.execute(base_sql,tuple(params))
            rows = cur.fetchall()
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    return pd.DataFrame(rows, columns=COLUMNS).fillna("")


def get_arsip_records(nomor_boks: str | None = None, limit: int | None = None) -> list[dict]:
    """Return archive rows (including primary key id & metadata) ordered newest first."""
    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            sql = "SELECT * FROM arsip_siup"
            params = []
            if nomor_boks:
                sql += " WHERE nomor_boks = %s"
                params.append(nomor_boks.strip())
            sql += " ORDER BY id DESC"
            if limit is not None:
                sql += " LIMIT %s"
                params.append(max(1, int(limit)))
            cur.execute(sql, tuple(params))
            return list(cur.fetchall())


def get_arsip_by_id(record_id: int) -> dict | None:
    """Return one archive record by ID, or None if not found."""
    with get_connection(use_db=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT id, user_id, petugas, uraian_informasi, alamat, tahun, "
                "tingkat_perkembangan, jumlah, nomor_boks, nomor_berkas, folder_arsip, "
                "jenis_dokumen, ocr_text, file_sha256, created_at "
                "FROM arsip_siup WHERE id = %s LIMIT 1",
                (int(record_id),),
            )
            return cur.fetchone()


def update_arsip_record(record_id: int, data: dict, admin_user_id: int | None = None) -> tuple[bool, str]:
    """Update editable fields of an existing arsip_siup record."""
    if admin_user_id is None:
        return False, "Perubahan data lama memerlukan administrator. Gunakan alur verifikasi untuk draft sesi."
    uraian = str(data.get("uraian_informasi", "")).strip()
    tahun = str(data.get("tahun", "-") or "-").strip() or "-"
    if not uraian:
        return False, "Uraian Informasi tidak boleh kosong."
    if tahun != "-" and not (tahun.isdigit() and len(tahun) == 4):
        return False, "Tahun harus berupa angka 4 digit atau '-'."

    tingkat = str(data.get("tingkat_perkembangan", "BAIK")).upper()
    if tingkat not in ("BAIK", "RUSAK", "SOBEK"):
        tingkat = "BAIK"

    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT role,is_active FROM users WHERE id=%s", (admin_user_id,))
                actor = cur.fetchone()
                if not actor or actor['role'] != 'admin' or not actor['is_active']:
                    return False, "Akses administrator diperlukan."
                cur.execute("SELECT archive_session_id FROM arsip_siup WHERE id=%s FOR UPDATE", (record_id,))
                existing = cur.fetchone()
                if not existing or existing.get('archive_session_id'):
                    return False, "Record sesi dikelola melalui alur verifikasi dan rekonsiliasi; histori terkonfirmasi dikunci."
                cur.execute(
                    """
                    UPDATE arsip_siup
                    SET petugas = %s,
                        uraian_informasi = %s,
                        alamat = %s,
                        tahun = %s,
                        tingkat_perkembangan = %s,
                        jumlah = %s
                    WHERE id = %s
                    """,
                    (
                        str(data.get("petugas", "")).strip(),
                        uraian,
                        str(data.get("alamat", "")).strip(),
                        tahun,
                        tingkat,
                        max(1, int(data.get("jumlah", 1))),
                        int(record_id),
                    ),
                )
                if cur.rowcount == 0:
                    return False, "Data arsip tidak ditemukan."
            conn.commit()
    except Exception:
        return False, "Gagal memperbarui arsip. Periksa layanan database lokal."

    return True, "Data arsip berhasil diperbarui dan disinkronkan ke Excel."


def delete_arsip_record(record_id: int) -> tuple[bool, dict | None, str]:
    """Keep historical records; unreserved mistakes use the audited discard workflow."""
    return False, None, "Penghapusan arsip dinonaktifkan untuk menjaga histori dan urutan berkas."


# ---------------------------------------------------------------------------
# Audit Trail (audit_logs table) & Archive Analytics
# ---------------------------------------------------------------------------

def log_audit(
    user_id: int | None,
    username: str,
    action: str,
    target: str = "",
    detail: str = "",
) -> None:
    """Record an employee/admin activity event into MySQL audit_logs (best-effort)."""
    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    INSERT INTO audit_logs (user_id, username, action, target, detail)
                    VALUES (%s, %s, %s, %s, %s)
                    """,
                    (
                        int(user_id) if user_id is not None else None,
                        str(username or "").strip()[:64],
                        str(action or "EVENT").strip().upper()[:48],
                        str(target or "").strip()[:160],
                        str(detail or "").strip()[:1000],
                    ),
                )
            conn.commit()
    except Exception:
        pass


def get_audit_logs(limit: int = 120, action_filter: str | None = None) -> list[dict]:
    """Return latest audit trail rows ordered newest first."""
    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                if action_filter and action_filter != "SEMUA":
                    cur.execute(
                        """
                        SELECT id, username, action, target, detail, created_at
                        FROM audit_logs
                        WHERE action = %s
                        ORDER BY id DESC LIMIT %s
                        """,
                        (action_filter.strip().upper(), int(limit)),
                    )
                else:
                    cur.execute(
                        """
                        SELECT id, username, action, target, detail, created_at
                        FROM audit_logs
                        ORDER BY id DESC LIMIT %s
                        """,
                        (int(limit),),
                    )
                return list(cur.fetchall())
    except Exception:
        return []


def get_archive_analytics(
    active_years: int = 5,
    inactive_years: int = 10,
) -> dict:
    """Aggregate archive distribution by boks, condition, year, petugas, JRA & loans."""
    summary = {
        "total": 0,
        "by_boks": [],
        "by_condition": {"BAIK": 0, "RUSAK": 0, "SOBEK": 0},
        "by_year": [],
        "by_petugas": [],
        "by_jra": {"AKTIF": 0, "INAKTIF": 0, "USUL MUSNAH": 0, "TIDAK DIKETAHUI": 0},
        "loans": {"dipinjam": 0, "terlambat": 0},
    }
    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT COUNT(*) AS cnt FROM arsip_siup")
                row = cur.fetchone()
                summary["total"] = int(row["cnt"]) if row else 0

                cur.execute(
                    "SELECT nomor_boks AS label, COUNT(*) AS cnt "
                    "FROM arsip_siup GROUP BY nomor_boks ORDER BY cnt DESC LIMIT 6"
                )
                summary["by_boks"] = [
                    {"label": str(r["label"]), "cnt": int(r["cnt"])} for r in cur.fetchall()
                ]

                cur.execute(
                    "SELECT tingkat_perkembangan AS label, COUNT(*) AS cnt "
                    "FROM arsip_siup GROUP BY tingkat_perkembangan"
                )
                for r in cur.fetchall():
                    k = str(r["label"]).upper()
                    if k in summary["by_condition"]:
                        summary["by_condition"][k] = int(r["cnt"])

                cur.execute(
                    "SELECT COALESCE(NULLIF(TRIM(tahun), ''), '-') AS label, COUNT(*) AS cnt "
                    "FROM arsip_siup GROUP BY label ORDER BY cnt DESC LIMIT 6"
                )
                summary["by_year"] = [
                    {"label": str(r["label"]), "cnt": int(r["cnt"])} for r in cur.fetchall()
                ]

                cur.execute(
                    "SELECT COALESCE(NULLIF(TRIM(petugas), ''), '-') AS label, COUNT(*) AS cnt "
                    "FROM arsip_siup GROUP BY label ORDER BY cnt DESC LIMIT 5"
                )
                summary["by_petugas"] = [
                    {"label": str(r["label"]), "cnt": int(r["cnt"])} for r in cur.fetchall()
                ]

                cur.execute("SELECT tahun FROM arsip_siup")
                for r in cur.fetchall():
                    j_status, _ = compute_jra_status(
                        r.get("tahun", "-"),
                        active_years=active_years,
                        inactive_years=inactive_years,
                    )
                    summary["by_jra"][j_status] = summary["by_jra"].get(j_status, 0) + 1

                cur.execute(
                    """
                    SELECT
                        SUM(CASE WHEN status = 'DIPINJAM' THEN 1 ELSE 0 END) AS dipinjam,
                        SUM(CASE WHEN status = 'DIPINJAM' AND jatuh_tempo < CURDATE() THEN 1 ELSE 0 END) AS terlambat
                    FROM peminjaman_arsip
                    """
                )
                lrow = cur.fetchone()
                if lrow:
                    summary["loans"]["dipinjam"] = int(lrow.get("dipinjam") or 0)
                    summary["loans"]["terlambat"] = int(lrow.get("terlambat") or 0)
    except Exception:
        pass
    return summary


# ---------------------------------------------------------------------------
# JRA (Jadwal Retensi Arsip)
# ---------------------------------------------------------------------------

def compute_jra_status(
    tahun: str | int | None,
    active_years: int = 5,
    inactive_years: int = 10,
) -> tuple[str, int | None]:
    """
    Compute archival retention status from document year:
      - age <= active_years                  -> 'AKTIF'
      - active_years < age <= inactive_years -> 'INAKTIF'
      - age > inactive_years                 -> 'USUL MUSNAH'
    """
    from datetime import datetime

    t_str = str(tahun or "").strip()
    if not (t_str.isdigit() and len(t_str) == 4):
        return "TIDAK DIKETAHUI", None
    yr = int(t_str)
    cur_yr = datetime.now().year
    age = max(0, cur_yr - yr)
    act = max(1, int(active_years))
    inact = max(act + 1, int(inactive_years))
    if age <= act:
        return "AKTIF", age
    if age <= inact:
        return "INAKTIF", age
    return "USUL MUSNAH", age


# ---------------------------------------------------------------------------
# Fuzzy Duplicate & File SHA-256 Detection
# ---------------------------------------------------------------------------

def _norm_company(text: str) -> str:
    import re

    cleaned = re.sub(r"[^a-z0-9\s]+", " ", (text or "").lower())
    return " ".join(cleaned.split())


def find_similar_or_file_duplicates(
    uraian: str,
    tahun: str,
    file_sha256: str = "",
    threshold: float = 0.84,
) -> list[dict]:
    """
    Detect either:
      1. Exact file fingerprint match (SHA-256) across all boxes, OR
      2. Fuzzy company/title similarity (>= *threshold*) with same year (or unknown year).
    """
    from difflib import SequenceMatcher

    matches: list[dict] = []
    seen_ids: set[int] = set()
    sha = (file_sha256 or "").strip().lower()
    norm_u = _norm_company(uraian)
    norm_t = (str(tahun or "-").strip() or "-")

    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                if sha:
                    cur.execute(
                        "SELECT id, nomor_boks, nomor_berkas, uraian_informasi, tahun "
                        "FROM arsip_siup WHERE file_sha256 = %s LIMIT 3",
                        (sha,),
                    )
                    for r in cur.fetchall():
                        rid = int(r["id"])
                        seen_ids.add(rid)
                        matches.append(
                            {
                                "type": "file_exact",
                                "similarity": 100,
                                "id": rid,
                                "nomor_boks": r["nomor_boks"],
                                "nomor_berkas": r["nomor_berkas"],
                                "uraian_informasi": r["uraian_informasi"],
                                "tahun": r["tahun"],
                            }
                        )

                if norm_u and len(norm_u) >= 4:
                    cur.execute(
                        "SELECT id, nomor_boks, nomor_berkas, uraian_informasi, tahun "
                        "FROM arsip_siup ORDER BY id DESC LIMIT 1000"
                    )
                    for r in cur.fetchall():
                        rid = int(r["id"])
                        if rid in seen_ids:
                            continue
                        r_t = str(r.get("tahun", "-") or "-").strip() or "-"
                        if norm_t != "-" and r_t != "-" and norm_t != r_t:
                            continue
                        r_norm = _norm_company(str(r.get("uraian_informasi", "")))
                        if not r_norm:
                            continue
                        ratio = SequenceMatcher(None, norm_u, r_norm).ratio()
                        if ratio >= threshold:
                            seen_ids.add(rid)
                            matches.append(
                                {
                                    "type": "fuzzy_name",
                                    "similarity": int(round(ratio * 100)),
                                    "id": rid,
                                    "nomor_boks": r["nomor_boks"],
                                    "nomor_berkas": r["nomor_berkas"],
                                    "uraian_informasi": r["uraian_informasi"],
                                    "tahun": r_t,
                                }
                            )
                            if len(matches) >= 5:
                                break
    except Exception:
        pass
    return matches


# ---------------------------------------------------------------------------
# Full-Text OCR Search
# ---------------------------------------------------------------------------

def search_arsip_fulltext(
    keyword: str,
    nomor_boks: str | None = None,
    limit: int = 100,
) -> list[dict]:
    """Search archive metadata AND stored full OCR text in MySQL."""
    q = (keyword or "").strip()
    if not q:
        return []
    like_pat = f"%{q}%"
    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                sql = (
                    "SELECT id, petugas, uraian_informasi, alamat, tahun, "
                    "tingkat_perkembangan, jumlah, nomor_boks, nomor_berkas, "
                    "folder_arsip, jenis_dokumen, ocr_text "
                    "FROM arsip_siup WHERE ("
                    "uraian_informasi LIKE %s OR alamat LIKE %s OR tahun LIKE %s "
                    "OR nomor_boks LIKE %s OR jenis_dokumen LIKE %s OR ocr_text LIKE %s"
                    ") "
                )
                params: list = [like_pat, like_pat, like_pat, like_pat, like_pat, like_pat]
                if nomor_boks:
                    sql += "AND nomor_boks = %s "
                    params.append(nomor_boks.strip())
                sql += "ORDER BY id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
    except Exception:
        return []

    q_low = q.lower()
    for r in rows:
        raw_ocr = " ".join(str(r.get("ocr_text") or "").split())
        snippet = ""
        if raw_ocr and q_low in raw_ocr.lower():
            idx = raw_ocr.lower().find(q_low)
            start = max(0, idx - 40)
            end = min(len(raw_ocr), idx + len(q) + 60)
            snippet = ("..." if start > 0 else "") + raw_ocr[start:end] + ("..." if end < len(raw_ocr) else "")
        r["ocr_snippet"] = snippet
    return rows


# ---------------------------------------------------------------------------
# Peminjaman & Pengembalian Berkas Fisik (Checkout / Return Tracking)
# ---------------------------------------------------------------------------

def create_peminjaman(
    arsip_id: int,
    peminjam_nama: str,
    peminjam_unit: str,
    petugas_serah: str,
    jatuh_tempo: str,
    catatan: str = "",
) -> tuple[bool, str]:
    """Record a physical archive checkout."""
    from datetime import date

    nama = " ".join((peminjam_nama or "").split()).strip()
    if len(nama) < 2:
        return False, "Nama peminjam wajib diisi (minimal 2 karakter)."

    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT id FROM peminjaman_arsip WHERE arsip_id = %s AND status = 'DIPINJAM' LIMIT 1",
                    (int(arsip_id),),
                )
                if cur.fetchone() is not None:
                    return False, "Berkas ini sedang berstatus DIPINJAM. Tandai kembali terlebih dahulu."

                cur.execute(
                    """
                    INSERT INTO peminjaman_arsip (
                        arsip_id, peminjam_nama, peminjam_unit, petugas_serah,
                        tanggal_pinjam, jatuh_tempo, status, catatan
                    ) VALUES (%s, %s, %s, %s, %s, %s, 'DIPINJAM', %s)
                    """,
                    (
                        int(arsip_id),
                        nama,
                        str(peminjam_unit or "").strip()[:150],
                        str(petugas_serah or "").strip()[:150],
                        date.today().isoformat(),
                        str(jatuh_tempo),
                        str(catatan or "").strip()[:500],
                    ),
                )
            conn.commit()
    except Exception as exc:
        return False, f"Gagal mencatat peminjaman: {exc}"

    return True, f"Peminjaman berkas atas nama '{nama}' berhasil dicatat."


def list_peminjaman(status_filter: str | None = None, limit: int = 200) -> list[dict]:
    """Return physical archive loan records joined with archive identity."""
    from datetime import date

    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                sql = (
                    "SELECT p.id, p.arsip_id, p.peminjam_nama, p.peminjam_unit, p.petugas_serah, "
                    "p.tanggal_pinjam, p.jatuh_tempo, p.tanggal_kembali, p.status, p.catatan, "
                    "a.nomor_boks, a.nomor_berkas, a.uraian_informasi, a.tahun "
                    "FROM peminjaman_arsip p "
                    "JOIN arsip_siup a ON a.id = p.arsip_id "
                )
                params: list = []
                if status_filter in ("DIPINJAM", "DIKEMBALIKAN"):
                    sql += "WHERE p.status = %s "
                    params.append(status_filter)
                sql += "ORDER BY p.id DESC LIMIT %s"
                params.append(int(limit))
                cur.execute(sql, tuple(params))
                rows = list(cur.fetchall())
    except Exception:
        return []

    today = date.today()
    for r in rows:
        jt = r.get("jatuh_tempo")
        overdue = False
        if r.get("status") == "DIPINJAM" and jt is not None:
            try:
                jt_date = jt if isinstance(jt, date) else date.fromisoformat(str(jt)[:10])
                overdue = jt_date < today
            except Exception:
                overdue = False
        r["status_display"] = "TERLAMBAT" if overdue else str(r.get("status", "DIPINJAM"))
    return rows


def mark_peminjaman_returned(loan_id: int) -> tuple[bool, str]:
    """Mark an active physical loan as returned today."""
    from datetime import date

    try:
        with get_connection(use_db=True) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE peminjaman_arsip
                    SET status = 'DIKEMBALIKAN', tanggal_kembali = %s
                    WHERE id = %s AND status = 'DIPINJAM'
                    """,
                    (date.today().isoformat(), int(loan_id)),
                )
                if cur.rowcount == 0:
                    return False, "Catatan peminjaman tidak ditemukan atau sudah dikembalikan."
            conn.commit()
    except Exception as exc:
        return False, f"Gagal memperbarui status pengembalian: {exc}"

    return True, "Berkas berhasil ditandai DIKEMBALIKAN."


# ---------------------------------------------------------------------------
# Bulk Legacy Excel Import (.xlsx -> MySQL arsip_siup)
# ---------------------------------------------------------------------------

from modules.legacy_import import import_excel_records as import_excel_records
