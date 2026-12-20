"""Owner-authorized Google Apps Script transport with signed durable receipts.

Never posts to undocumented Google Forms endpoints. The caller persists its UUID
and payload hash before submit, and finalizes numbering only for SUBMITTED.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import hmac
import json
import os
import re
import time
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import requests

from modules.google_form_handler import validate_record

_MESSAGES = {
    'SUBMITTED': 'Google Form menerima data dan mengembalikan ID respons.',
    'NOT_FOUND': 'Belum ada tanda terima untuk permintaan ini. Periksa status sebelum mencoba kembali.',
    'UNCERTAIN': 'Status pengiriman belum dapat dipastikan. Nomor dipertahankan; lakukan pemeriksaan status atau rekonsiliasi.',
    'REJECTED': 'Endpoint menolak data atau konfigurasi. Periksa mapping dan konfigurasi melalui administrator.',
    'UNAVAILABLE': 'Pengiriman otomatis belum tersedia. Gunakan prefilled form atau hubungi administrator.',
}


@dataclass(frozen=True)
class AutoSubmissionSettings:
    enabled: bool = False
    endpoint: str = ''
    secret: str = field(default='', repr=False)
    timeout: float = 30

    def __post_init__(self):
        if not 1 <= self.timeout <= 120:
            raise ValueError('Timeout pengiriman otomatis harus 1–120 detik.')
        if self.enabled:
            parsed = urlsplit(self.endpoint)
            if (parsed.scheme != 'https' or parsed.netloc != 'script.google.com'
                    or not re.fullmatch(r'/macros/s/[A-Za-z0-9_-]+/exec', parsed.path)
                    or parsed.query or parsed.fragment):
                raise ValueError('Endpoint harus URL deployment HTTPS Google Apps Script yang disetujui pemilik form.')
            if len(self.secret) < 32:
                raise ValueError('Secret pengiriman otomatis harus minimal 32 karakter dan disimpan privat.')

    @classmethod
    def from_env(cls):
        return cls(
            enabled=os.getenv('GOOGLE_FORM_AUTO_ENABLED', 'false').lower() in {'true', '1', 'yes'},
            endpoint=os.getenv('GOOGLE_FORM_AUTO_ENDPOINT', '').strip(),
            secret=os.getenv('GOOGLE_FORM_AUTO_SECRET', ''),
            timeout=float(os.getenv('GOOGLE_FORM_AUTO_TIMEOUT', '30')),
        )


@dataclass(frozen=True)
class SubmissionResult:
    status: str
    idempotency_key: str
    payload_hash: str
    remote_response_id: str | None = None
    message: str = ''


def canonical_payload(record: dict) -> tuple[dict[str, str], str]:
    payload = validate_record(record)
    raw = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return payload, hashlib.sha256(raw.encode('utf-8')).hexdigest()


class AutomaticFormClient:
    """No blanket retries: a timed-out submit is reconciled through status only."""
    def __init__(self, settings: AutoSubmissionSettings | None = None, session=None):
        self.settings = settings or AutoSubmissionSettings.from_env()
        self.session = session or requests.Session()
        self.session.trust_env = False

    @staticmethod
    def _identity(key, payload_hash):
        try:
            canonical_key = str(UUID(str(key)))
        except (ValueError, TypeError, AttributeError) as exc:
            raise ValueError('Identitas pengiriman otomatis harus UUID yang tersimpan.') from exc
        if canonical_key != key or not re.fullmatch(r'[0-9a-f]{64}', payload_hash):
            raise ValueError('Identitas atau fingerprint submission tidak valid.')

    @staticmethod
    def _result(status, key, payload_hash, remote_id=None):
        return SubmissionResult(status, key, payload_hash, remote_id, _MESSAGES[status])

    def _exchange(self, action: str, key: str, payload_hash: str, payload=None) -> SubmissionResult:
        nonce = uuid4().hex
        request = {'version': 1, 'action': action, 'idempotency_key': key,
                   'payload_hash': payload_hash, 'issued_at': int(time.time()), 'nonce': nonce}
        if payload is not None:
            request['payload'] = payload
        raw = json.dumps(request, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
        envelope = {'body': raw, 'signature': hmac.new(self.settings.secret.encode(), raw.encode(), hashlib.sha256).hexdigest()}
        try:
            response = self.session.post(self.settings.endpoint, json=envelope,
                                         timeout=(5, self.settings.timeout), allow_redirects=False)
            # ContentService uses a one-time response URL. Only GET that response;
            # never forward the signed POST body or metadata to redirect targets.
            if response.status_code in (302, 303):
                redirect = response.headers.get('Location', '')
                target = urlsplit(redirect)
                if target.scheme != 'https' or target.netloc != 'script.googleusercontent.com':
                    raise ValueError('Unexpected response redirect')
                response = self.session.get(redirect, timeout=(5, self.settings.timeout), allow_redirects=False)
            if response.status_code != 200:
                raise ValueError('Unexpected response status')
            envelope = response.json()
            if not isinstance(envelope, dict) or not isinstance(envelope.get('body'), str):
                raise ValueError('Invalid response envelope')
            body = envelope['body']
            signature = envelope.get('signature')
            if not isinstance(signature, str) or not hmac.compare_digest(
                    signature, hmac.new(self.settings.secret.encode(), body.encode(), hashlib.sha256).hexdigest()):
                raise ValueError('Invalid response signature')
            data = json.loads(body)
            if (not isinstance(data, dict) or data.get('version') != 1
                    or data.get('idempotency_key') != key or data.get('payload_hash') != payload_hash
                    or data.get('request_nonce') != nonce or data.get('status') not in _MESSAGES):
                raise ValueError('Receipt does not match this request')
            status, remote_id = data['status'], data.get('remote_response_id')
            if status == 'SUBMITTED' and (not isinstance(remote_id, str) or not remote_id.strip() or len(remote_id) > 256):
                raise ValueError('Missing actual response identifier')
            if status != 'SUBMITTED' and remote_id is not None:
                raise ValueError('Unexpected response identifier')
            return self._result(status, key, payload_hash, remote_id)
        except (requests.RequestException, ValueError, TypeError):
            return self._result('UNCERTAIN' if action == 'submit' else 'UNAVAILABLE', key, payload_hash)

    def submit(self, record: dict, idempotency_key: str) -> SubmissionResult:
        if not self.settings.enabled:
            return self._result('UNAVAILABLE', idempotency_key, '')
        if record.get('verification_status') != 'TERVERIFIKASI':
            raise ValueError('Data wajib diverifikasi sebelum pengiriman otomatis.')
        payload, payload_hash = canonical_payload(record)
        self._identity(idempotency_key, payload_hash)
        result = self._exchange('submit', idempotency_key, payload_hash, payload)
        if result.status == 'UNCERTAIN':
            receipt = self.lookup(idempotency_key, payload_hash)
            # NOT_FOUND after a timeout is not proof that the delayed POST cannot
            # arrive later. Leave the local reservation unresolved in that case.
            return receipt if receipt.status == 'SUBMITTED' else result
        return result

    def lookup(self, idempotency_key: str, payload_hash: str) -> SubmissionResult:
        self._identity(idempotency_key, payload_hash)
        if not self.settings.enabled:
            return self._result('UNAVAILABLE', idempotency_key, payload_hash)
        return self._exchange('status', idempotency_key, payload_hash)
