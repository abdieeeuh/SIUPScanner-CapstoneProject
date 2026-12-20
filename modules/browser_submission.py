"""Authorized Google Form browser interaction after human verification.

The caller must persist an attempt key/state before calling submit and never
replay an uncertain attempt. This module never bypasses login/CAPTCHA, calls an
undocumented response endpoint, or invents a Google response identifier.
"""
from __future__ import annotations

from dataclasses import dataclass
import importlib.util
import logging
import os
from pathlib import Path
import re
import shutil
from threading import BoundedSemaphore
from urllib.parse import urlsplit
from uuid import UUID

from modules.automatic_submission import canonical_payload
from modules.google_form_handler import LABELS, build_prefilled_url, form_mapping

_BROWSER_SLOT = BoundedSemaphore(1)
_SUBMIT_NAME = re.compile(r'^(?:Kirim|Submit)$', re.IGNORECASE)
_CONFIRMATION = re.compile(
    r'^(?:Your response has been recorded|Jawaban Anda telah direkam|'
    r'Respons Anda telah direkam|Tanggapan Anda telah direkam)\.?$', re.IGNORECASE,
)
_MESSAGES = {
    'SUBMITTED': 'Browser melihat konfirmasi Google Form berhasil. Nomor dapat difinalisasi; ID respons API tidak tersedia.',
    'NOT_SENT': 'Pengiriman otomatis belum dilakukan. Periksa form atau gunakan pengisian manual.',
    'UNCERTAIN': 'Tombol Kirim telah dicoba, tetapi hasil belum pasti. Jangan kirim ulang sebelum rekonsiliasi.',
    'REJECTED': 'Data atau status pengiriman belum memenuhi syarat. Verifikasi dan periksa mapping terlebih dahulu.',
}


@dataclass(frozen=True)
class BrowserSubmissionSettings:
    enabled: bool = False
    executable_path: str = ''
    timeout_seconds: float = 30
    slot_wait_seconds: float = 3

    def __post_init__(self):
        if not 1 <= self.timeout_seconds <= 120 or not 0 <= self.slot_wait_seconds <= 30:
            raise ValueError('Batas waktu browser tidak valid.')
        if self.executable_path and not Path(self.executable_path).is_absolute():
            raise ValueError('Lokasi browser harus berupa path absolut lokal.')

    @classmethod
    def from_env(cls):
        return cls(
            enabled=os.getenv('GOOGLE_FORM_BROWSER_ENABLED', 'false').lower() in {'true', '1', 'yes'},
            executable_path=os.getenv('GOOGLE_FORM_BROWSER_EXECUTABLE', ''),
            timeout_seconds=float(os.getenv('GOOGLE_FORM_BROWSER_TIMEOUT', '30')),
        )


@dataclass(frozen=True)
class BrowserSubmissionResult:
    status: str
    idempotency_key: str
    payload_hash: str
    remote_response_id: None = None
    method: str = 'BROWSER_CONFIRMED'
    attempted: bool = False
    message: str = ''


class _BeforeClickError(RuntimeError):
    pass


class BrowserFormClient:
    def __init__(self, settings: BrowserSubmissionSettings | None = None):
        self.settings = settings or BrowserSubmissionSettings.from_env()

    def _browser_path(self) -> str | None:
        path = self.settings.executable_path or shutil.which('chromium') or shutil.which('google-chrome')
        return str(path) if path and Path(path).is_file() and os.access(path, os.X_OK) else None

    def available(self) -> dict:
        """Lightweight readiness; never launches browsers during a Streamlit rerun."""
        try:
            installed = importlib.util.find_spec('playwright.sync_api') is not None
        except (ImportError, ModuleNotFoundError, ValueError):
            installed = False
        ready = bool(self.settings.enabled and installed and self._browser_path())
        return {'available': ready, 'transport': 'browser',
                'message': 'Pengiriman browser tersedia.' if ready else 'Aktifkan browser otomatis dan pasang Playwright/Chromium lokal.'}

    @staticmethod
    def _result(status, key, payload_hash='', attempted=False):
        return BrowserSubmissionResult(status, key, payload_hash, attempted=attempted, message=_MESSAGES[status])

    @staticmethod
    def _form_origin(url: str) -> tuple[str, str]:
        parsed = urlsplit(url)
        return parsed.scheme, parsed.netloc

    @staticmethod
    def _heading_text(text: str) -> str:
        return ' '.join(re.sub(r'\s*\*\s*$', '', text).split())

    @classmethod
    def _check_destination(cls, page, expected_url: str, after_submit=False) -> bool:
        target, actual = urlsplit(expected_url), urlsplit(page.url)
        suffix = '/formResponse' if after_submit else '/viewform'
        path = target.path.removesuffix('/viewform') + suffix
        return cls._form_origin(page.url) == cls._form_origin(expected_url) and actual.path == path

    @staticmethod
    def _has_challenge(page) -> bool:
        # Hidden reCAPTCHA support scripts alone are not a challenge to bypass.
        challenges = page.locator('iframe[title="reCAPTCHA"],iframe[title*="challenge" i],input[type="password"]')
        return any(challenges.nth(i).is_visible() for i in range(challenges.count()))

    @classmethod
    def _readback(cls, page, payload: dict[str, str]) -> None:
        from playwright.sync_api import expect
        if cls._has_challenge(page):
            raise _BeforeClickError('Authentication or challenge requires a human')
        questions = page.get_by_role('listitem')
        if questions.count() != len(LABELS):
            raise _BeforeClickError('Form questions changed')
        seen = set()
        for index in range(questions.count()):
            item = questions.nth(index)
            heading = item.get_by_role('heading')
            if heading.count() != 1:
                raise _BeforeClickError('Question label is ambiguous')
            label = cls._heading_text(heading.inner_text())
            if label not in payload or label in seen:
                raise _BeforeClickError('Question label changed')
            seen.add(label)
            text = item.locator('input[type="text"],textarea')
            listbox = item.get_by_role('listbox')
            radios = item.get_by_role('radiogroup')
            if text.count() == 1:
                expect(text).to_have_value(payload[label])
                value = text.input_value().replace('\r\n', '\n')
            elif listbox.count() == 1:
                expected_option = listbox.get_by_role('option', name=payload[label], exact=True, include_hidden=True)
                expect(expected_option).to_have_attribute('aria-selected', 'true')
                selected = listbox.locator('[role="option"][aria-selected="true"]')
                if selected.count() != 1:
                    raise _BeforeClickError('Dropdown has no exact selection')
                value = selected.get_attribute('data-value')
                if value is None:
                    value = selected.inner_text()
            elif radios.count() == 1:
                expected_radio = radios.get_by_role('radio', name=payload[label], exact=True)
                expect(expected_radio).to_have_attribute('aria-checked', 'true')
                selected = radios.locator('[role="radio"][aria-checked="true"]')
                if selected.count() != 1:
                    raise _BeforeClickError('Radio has no exact selection')
                value = selected.get_attribute('data-value') or selected.get_attribute('aria-label')
            else:
                raise _BeforeClickError('Question control changed')
            if value != payload[label]:
                raise _BeforeClickError('Prefilled answer differs from verified metadata')
        if seen != set(payload) or page.locator('[aria-invalid="true"]').count():
            raise _BeforeClickError('Required field validation failed')

    @classmethod
    def _confirmed(cls, page, expected_url):
        if not cls._check_destination(page, expected_url, after_submit=True):
            return False
        if cls._has_challenge(page) or page.get_by_role('listitem').count():
            return False
        if page.get_by_role('button', name=_SUBMIT_NAME).count():
            return False
        matches = page.get_by_text(_CONFIRMATION)
        return any(matches.nth(i).is_visible() for i in range(matches.count()))

    def submit(self, record: dict, persisted_uuid_key: str) -> BrowserSubmissionResult:
        key, payload_hash = str(persisted_uuid_key), ''
        if not self.settings.enabled:
            return self._result('NOT_SENT', key)
        try:
            if str(UUID(key)) != key or record.get('verification_status') != 'TERVERIFIKASI':
                raise ValueError('Unverified attempt')
            if record.get('google_form_status') not in {'VERIFIED', 'SUBMISSION_PENDING', 'AUTO_SUBMITTING'}:
                raise ValueError('Submission is not fresh')
            payload, payload_hash = canonical_payload(record)
            url = build_prefilled_url(record)
            expected_url = form_mapping()['url']
            parsed = urlsplit(url)
            expected = urlsplit(expected_url)
            if (parsed.scheme, parsed.netloc, parsed.path) != (expected.scheme, expected.netloc, expected.path):
                raise ValueError('Form destination differs from verified mapping')
        except (ValueError, TypeError, AttributeError, KeyError):
            return self._result('REJECTED', key, payload_hash)
        if not self.available()['available']:
            return self._result('NOT_SENT', key, payload_hash)
        if not _BROWSER_SLOT.acquire(timeout=self.settings.slot_wait_seconds):
            return self._result('NOT_SENT', key, payload_hash)
        attempted = False
        try:
            from playwright.sync_api import sync_playwright
            with sync_playwright() as playwright:
                browser = playwright.chromium.launch(
                    headless=True, executable_path=self._browser_path(), chromium_sandbox=True
                )
                try:
                    context = browser.new_context(accept_downloads=False, service_workers='block')
                    context.set_default_timeout(self.settings.timeout_seconds * 1000)
                    page = context.new_page()
                    page.goto(url, wait_until='domcontentloaded')
                    if not self._check_destination(page, expected_url):
                        raise _BeforeClickError('Login, unavailable form, or redirect')
                    self._readback(page, payload)
                    button = page.get_by_role('button', name=_SUBMIT_NAME)
                    if button.count() != 1 or not button.is_visible() or not button.is_enabled():
                        raise _BeforeClickError('Submit control changed')
                    # From this boundary onward even click() timeout can mean accepted.
                    attempted = True
                    button.click(no_wait_after=True)
                    confirmation_url = re.compile('^' + re.escape(expected_url.removesuffix('/viewform') + '/formResponse') + r'(?:[?#].*)?$')
                    page.wait_for_url(confirmation_url, wait_until='domcontentloaded')
                    if self._confirmed(page, expected_url):
                        return self._result('SUBMITTED', key, payload_hash, True)
                finally:
                    browser.close()
        except Exception as exc:
            # Browser exception text can contain a private prefill URL; keep only type/stage.
            logging.getLogger('arsip_vision').warning('Browser form stopped (%s; after_click=%s)', type(exc).__name__, attempted)
        finally:
            _BROWSER_SLOT.release()
        return self._result('UNCERTAIN' if attempted else 'NOT_SENT', key, payload_hash, attempted)
