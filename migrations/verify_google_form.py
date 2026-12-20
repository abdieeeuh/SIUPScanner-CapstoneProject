"""Read-only verification of public field IDs. Never posts archive data."""
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
import requests
from modules.google_form_handler import form_mapping, LABELS


def verify():
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parents[1] / '.env', override=False)
    mapping = form_mapping()
    response = requests.get(mapping['url'], timeout=30)
    response.raise_for_status()
    match = re.search(r'FB_PUBLIC_LOAD_DATA_\s*=\s*(.*?);\s*</script>', response.text, re.S)
    if not match:
        raise ValueError('Form tidak dapat dibaca; gunakan konfigurasi dari pemilik form.')
    questions = json.loads(match.group(1))[1][1]
    entries = {q[1].strip(): 'entry.' + str(q[4][0][0]) for q in questions}
    if any(entries.get(label) != mapping['entries'][label] for label in LABELS):
        raise ValueError('Field form berubah. Periksa mapping sebelum submission berikutnya.')
    choices = [option[0] for q in questions if q[1].strip() == 'Petugas' for option in q[4][0][1]]
    path = Path(os.getenv('GOOGLE_FORM_OFFICERS_PATH', '.local/google_form_officers.json'))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({'verified_at': datetime.now(timezone.utc).isoformat(), 'choices': choices}, ensure_ascii=False), encoding='utf-8')
    path.chmod(0o600)
    print(f'8 field terverifikasi; {len(choices)} pilihan Petugas disimpan privat. Tidak ada respons dikirim.')


if __name__ == '__main__':
    verify()
