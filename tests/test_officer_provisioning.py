"""Synthetic provisioning guarantees; no employee credentials in test output."""

import json
from unittest.mock import patch
import pytest
from modules.officer_provisioning import prepare_package, load_package, officer_usernames
from modules.auth_manager import _verify_password

CHOICES = ("PETUGAS CONTOH A-123456789012345678-PNS", "PETUGAS CONTOH B-123456789012345679-PPPK")


def test_package_preserves_exact_mapping_but_keeps_identifiers_out_of_credentials(tmp_path):
    folder = tmp_path / "accounts"
    result = prepare_package(folder, choices=CHOICES, verified_at="2026-12-10T00:00:00+00:00")
    package = load_package(folder / "accounts.json", choices=CHOICES)
    assert result["prepared"] == 2
    assert [r["google_form_officer"] for r in package["accounts"]] == list(CHOICES)
    credentials = (folder / "credentials.md").read_text()
    assert "123456789012345678" not in credentials and "PPPK" not in credentials
    for row in package["accounts"]:
        assert row["role"] == "petugas" and row["must_change_password"] is True
        assert row["username"] in credentials
        assert "password" not in row and not any(char.isdigit() for char in row["full_name"])
        line = next(line for line in credentials.splitlines() if f"| {row['username']} |" in line)
        password = line.split("|")[3].strip()
        assert len(password) >= 20 and _verify_password(password, row["password_hash"])
    for name in ("accounts.json", "credentials.md"):
        assert (folder / name).stat().st_mode & 0o777 == 0o600
    assert folder.stat().st_mode & 0o777 == 0o700


def test_prepare_never_overwrites_prepared_passwords(tmp_path):
    target = tmp_path / "accounts"
    prepare_package(target, choices=CHOICES[:1], verified_at="2026-12-10T00:00:00+00:00")
    original = (target / "credentials.md").read_bytes()
    with pytest.raises(ValueError):
        prepare_package(target, choices=CHOICES[:1], verified_at="2026-12-10T00:00:00+00:00")
    assert (target / "credentials.md").read_bytes() == original


def test_name_collisions_are_unique_stable_and_do_not_expose_employee_id():
    choices = (
        "NAMA SAMA-123456789012345678-PNS",
        "NAMA SAMA-923456789012345678-PNS",
        "NAMA LAIN-223456789012345678-PNS",
    )
    names = officer_usernames(choices)
    assert len(set(names.values())) == 3
    assert names == officer_usernames(tuple(reversed(choices)))
    assert all(3 <= len(value) <= 32 and "1234567890" not in value for value in names.values())


@pytest.mark.parametrize("choices", [(), ("X",), ("A" * 151,), ("NAMA-123456789012345678-PNS",) * 2])
def test_invalid_choices_do_not_write_partial_package(tmp_path, choices):
    with pytest.raises(ValueError):
        prepare_package(tmp_path / "accounts", choices=choices, verified_at="2026-12-10T00:00:00+00:00")
    assert not (tmp_path / "accounts").exists()


def test_changed_mapping_or_tampered_hash_rejected_before_database(tmp_path):
    folder = tmp_path / "accounts"
    prepare_package(folder, choices=CHOICES[:1], verified_at="2026-12-10T00:00:00+00:00")
    path = folder / "accounts.json"
    with pytest.raises(ValueError):
        load_package(path, choices=CHOICES[1:])
    data = json.loads(path.read_text())
    data["accounts"][0]["password_hash"] = "plaintext-password"
    path.write_text(json.dumps(data))
    with pytest.raises(ValueError):
        load_package(path, choices=CHOICES)


def test_missing_verified_cache_is_not_an_inferred_mapping(tmp_path, monkeypatch):
    monkeypatch.setenv("GOOGLE_FORM_OFFICERS_PATH", str(tmp_path / "missing.json"))
    with pytest.raises(ValueError):
        prepare_package(tmp_path / "accounts")


def test_prepare_cli_never_prints_credentials(tmp_path, capsys):
    from scripts.provision_officers import main

    with patch(
        "scripts.provision_officers.prepare_package",
        return_value={
            "prepared": 40,
            "package_path": "private/accounts.json",
            "credentials_path": "private/credentials.md",
        },
    ):
        assert main(["prepare", "--output-dir", str(tmp_path / "accounts")]) == 0
    output = capsys.readouterr().out
    assert "40" in output and "AV-" not in output and "123456789012345678" not in output


@pytest.mark.parametrize("changed", [{"username": "renamed.user"}, {"role": "admin"}])
def test_prepared_credentials_not_marked_valid_for_changed_username_or_role(changed):
    from modules.officer_provisioning import _account_plan

    account = {
        "username": "petugas.test",
        "google_form_officer": CHOICES[0],
        "password_hash": "same-hash",
        "role": "petugas",
    }
    existing = {**account, "is_active": 1, **changed}
    assert _account_plan([account], [existing])[0]["status"] == "EXISTING_ACCOUNT"


@pytest.mark.parametrize(
    "choice", ["Petugas Contoh (NIP 123456789012345678)", "Petugas Contoh NIP 1234 5678 9012 3456"]
)
def test_unrecognized_identifier_format_never_reaches_name_or_credentials(tmp_path, choice):
    with pytest.raises(ValueError):
        prepare_package(tmp_path / "accounts", choices=[choice], verified_at="2026-12-10T00:00:00+00:00")
    assert not (tmp_path / "accounts").exists()
