"""Prepare authorized Google Forms links. Never submit responses or log links."""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from urllib.parse import urlencode, urlparse

ROOT = Path(__file__).resolve().parent.parent
MAPPING_PATH = ROOT / 'config' / 'google_form.json'
LABELS = ('Petugas', 'JENIS ARSIP / URAIAN INFORMASI', 'ALAMAT', 'TAHUN',
          'TINGKAT PERKEMBANGAN', 'JUMLAH', 'NOMOR BOKS', 'NOMOR BERKAS')


def officer_choices() -> tuple[str, ...]:
    """Read local verified choices; absence deliberately disables submission."""
    path = Path(os.getenv('GOOGLE_FORM_OFFICERS_PATH', str(ROOT / '.local/google_form_officers.json')))
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        return tuple(x for x in data['choices'] if isinstance(x, str) and x.strip())
    except (OSError, ValueError, KeyError, TypeError):
        return ()


def form_mapping(mapping_path: Path = MAPPING_PATH) -> dict:
    try:
        data = json.loads(Path(mapping_path).read_text(encoding='utf-8'))
        parsed = urlparse(data['url'])
        entries = data['entries']
        valid = (parsed.scheme == 'https' and parsed.netloc == 'docs.google.com'
                 and parsed.path.startswith('/forms/d/e/') and parsed.path.endswith('/viewform')
                 and not parsed.query and set(entries) == set(LABELS)
                 and all(re.fullmatch(r'entry\.\d+', x) for x in entries.values())
                 and len(set(entries.values())) == 8)
        if not valid:
            raise ValueError
        return data
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise ValueError('Mapping Google Form belum lengkap atau belum valid. Hubungi administrator; salin data secara manual bila diperlukan.') from exc


def validate_record(record: dict) -> dict[str, str]:
    """Validate final metadata against actual form constraints and local choices."""
    officer = str(record.get('officer_form_mapping_snapshot') or '').strip()
    if not officer or officer not in officer_choices():
        raise ValueError('Mapping Petugas belum sesuai pilihan Google Form. Draft lokal tetap tersimpan; hubungi administrator.')
    company = str(record.get('uraian_informasi') or '').strip()
    address = str(record.get('alamat') or '').strip()
    year = str(record.get('tahun') or '').strip()
    condition = str(record.get('tingkat_perkembangan') or '')
    box = str(record.get('nomor_boks') or '').strip()
    number = record.get('provisional_file_number') or record.get('nomor_berkas')
    if not company or not address or len(company) > 2000 or len(address) > 10000:
        raise ValueError('Nama perusahaan dan alamat wajib diisi serta diperiksa.')
    if not re.fullmatch(r'[0-9]{4}', year):
        raise ValueError('Tahun dokumen harus berupa empat angka.')
    if condition not in ('BAIK', 'RUSAK', 'SOBEK') or record.get('jumlah') != 1:
        raise ValueError('Kondisi harus BAIK, RUSAK, atau SOBEK; jumlah harus 1 per hardfile.')
    if not re.fullmatch(r'[0-9]+', box):
        raise ValueError('Google Form saat ini hanya menerima nomor boks berupa angka. Identitas boks lokal tetap dipertahankan; koordinasikan format dengan pemilik form.')
    if not isinstance(number, int) or isinstance(number, bool) or number < 1:
        raise ValueError('Nomor berkas sementara belum dialokasikan.')
    return dict(zip(LABELS, (officer, company, address, year, condition, '1', box, str(number))))


def build_prefilled_url(record: dict, mapping_path: Path = MAPPING_PATH) -> str:
    mapping = form_mapping(mapping_path)
    payload = validate_record(record)
    query = {'usp': 'pp_url', **{mapping['entries'][key]: value for key, value in payload.items()}}
    return mapping['url'] + '?' + urlencode(query)


def copy_payload(record: dict) -> str:
    """Text for Streamlit code block copy button, including incomplete drafts."""
    values = (record.get('officer_form_mapping_snapshot') or '', record.get('uraian_informasi') or '',
              record.get('alamat') or '', record.get('tahun') or '', record.get('tingkat_perkembangan') or '',
              record.get('jumlah', 1), record.get('nomor_boks') or '',
              record.get('provisional_file_number') or record.get('nomor_berkas') or '')
    return '\n'.join(f'{label}: {value}' for label, value in zip(LABELS, values))
