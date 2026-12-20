"""Synthetic contract tests: never contact Ollama or external services."""

import json
import unittest
from unittest.mock import Mock

from config.settings import AISettings
from modules.ai_client import AIError, OllamaClient, validate_ai_output
from modules.extractor import chunk_ocr_text, extract_document


class ContractTests(unittest.TestCase):
    def test_two_fields_only_and_null_supported(self):
        self.assertEqual(
            validate_ai_output('{"nama_perusahaan": null, "alamat": "Jalan A"}'),
            {"nama_perusahaan": None, "alamat": "Jalan A"},
        )

    def test_reject_extra_missing_nonstring_markdown_and_duplicate_keys(self):
        values = [
            dict(nama_perusahaan="PT A", alamat="A", tahun="2015"),
            dict(nama_perusahaan="PT A"),
            dict(nama_perusahaan=1, alamat="A"),
            [],
        ]
        for value in values:
            with self.subTest(value=value), self.assertRaises(AIError):
                validate_ai_output(json.dumps(value))
        for raw in [
            '```json\n{"nama_perusahaan": null,"alamat":null}\n```',
            '{"nama_perusahaan":"A","nama_perusahaan":"B","alamat":null}',
        ]:
            with self.assertRaises(AIError):
                validate_ai_output(raw)

    def test_local_only_and_cloud_model_rejected(self):
        for host in [
            "https://ollama.com",
            "http://example.org",
            "http://localhost.evil",
            "http://localhost/x",
            "http://u:p@127.0.0.1",
        ]:
            with self.subTest(host=host), self.assertRaises(ValueError):
                AISettings(host=host)
        with self.assertRaises(ValueError):
            AISettings(model="gemma4:31b-cloud")

    def test_empty_ocr_requires_manual_entry_without_calling_gemma(self):
        client = Mock()
        result, meta = extract_document(" \n", client=client)
        self.assertEqual(result, {"uraian_informasi": "", "alamat": ""})
        self.assertEqual(meta["method"], "manual")
        self.assertEqual(meta["verification_status"], "Perlu Input Manual")
        client.health_check.assert_not_called()
        client.extract.assert_not_called()

    def test_chunking_covers_late_fields_without_cutoff(self):
        text = "\n".join([f"Baris {i}" for i in range(2000)]) + "\nNama Perusahaan: PT AKHIR"
        chunks = chunk_ocr_text(text, max_chars=900)
        self.assertGreater(len(chunks), 1)
        self.assertIn("Nama Perusahaan: PT AKHIR", chunks[-1])
        for line in text.splitlines():
            self.assertTrue(any(line in chunk for chunk in chunks))

    def test_ocr_chunk_conflicts_require_verification(self):
        client = Mock()
        client.settings = AISettings(ocr_chunk_chars=100)
        client.health_check.return_value = {"available": True, "model": "gemma4:e4b"}
        client.extract.side_effect = [
            {"nama_perusahaan": "PT A", "alamat": None},
            {"nama_perusahaan": "PT B", "alamat": "Jalan B"},
        ]
        result, meta = extract_document("A" * 90 + "\n" + "B" * 90, client=client)
        self.assertEqual(result["uraian_informasi"], "")
        self.assertEqual(result["alamat"], "Jalan B")
        self.assertIn("nama_perusahaan", meta["conflicts"])
        self.assertEqual(len(meta["original_ai_output"]), 2)
        self.assertEqual(meta["verification_status"], "Perlu Diperiksa")
        self.assertEqual(meta["method"], "ocr_gemma")
        self.assertTrue(
            all(len(call.args) == 1 and not call.kwargs for call in client.extract.call_args_list)
        )

    def test_service_down_keeps_fields_empty_even_with_explicit_ocr_labels(self):
        client = Mock()
        client.settings = AISettings()
        client.health_check.return_value = {"available": False, "message": "AI tidak tersedia"}
        result, meta = extract_document("Nama Perusahaan: PT A\nAlamat Usaha: Jalan B", client=client)
        self.assertEqual(result, {"uraian_informasi": "", "alamat": ""})
        self.assertEqual(meta["method"], "manual")
        self.assertEqual(meta["verification_status"], "Perlu Input Manual")
        self.assertNotIn("tahun", result)
        client.extract.assert_not_called()

    def test_health_check_requires_exact_installed_model(self):
        session = Mock()
        session.get.return_value.json.return_value = {"models": [{"name": "gemma4:31b-cloud"}]}
        session.get.return_value.status_code = 200
        client = OllamaClient(AISettings(), session=session)
        self.assertFalse(client.health_check()["available"])

    def test_chat_uses_schema_and_ocr_text_only(self):
        session = Mock()
        response = session.post.return_value
        response.status_code = 200
        response.json.return_value = {
            "done": True,
            "message": {"content": '{"nama_perusahaan":"PT A","alamat":null}'},
        }
        client = OllamaClient(AISettings(max_retries=0), session=session)
        self.assertEqual(client.extract("OCR")["nama_perusahaan"], "PT A")
        payload = session.post.call_args.kwargs["json"]
        self.assertFalse(payload["stream"])
        self.assertFalse(payload["format"]["additionalProperties"])
        self.assertIn("OCR", payload["messages"][-1]["content"])
        self.assertTrue(all("images" not in message for message in payload["messages"]))
        self.assertNotIn("tools", payload)


if __name__ == "__main__":
    unittest.main()


class RuntimeFailureTests(unittest.TestCase):
    def setUp(self):
        self.session = Mock()
        self.session.get.return_value.status_code = 200
        self.session.post.return_value.status_code = 200
        self.client = OllamaClient(AISettings(max_retries=0), session=self.session)

    def test_health_metadata(self):
        self.session.get.return_value.json.side_effect = [
            {
                "models": [
                    {"name": "gemma4:e4b", "digest": "digest", "details": {"quantization_level": "Q4_K_M"}}
                ]
            },
            {"version": "test-runtime"},
        ]
        status = self.client.health_check()
        self.assertTrue(status["available"])
        self.assertEqual(status["digest"], "digest")
        self.assertEqual(status["ollama_version"], "test-runtime")
        self.assertFalse(self.session.trust_env)

    def test_unavailable_and_timeout_safe_message(self):
        import requests

        self.session.get.side_effect = requests.Timeout("sensitive text")
        status = self.client.health_check()
        self.assertFalse(status["available"])
        self.assertNotIn("sensitive", status["message"])
        self.session.post.side_effect = requests.ConnectionError("secret")
        with self.assertRaises(AIError) as caught:
            self.client.extract("private OCR")
        self.assertNotIn("secret", str(caught.exception))
        self.assertNotIn("private", str(caught.exception))

    def test_http_errors_no_remote_text(self):
        for code in (302, 404, 400, 500):
            self.session.post.return_value.status_code = code
            with self.subTest(code=code), self.assertRaises(AIError):
                self.client.extract("test")
        self.assertFalse(self.session.post.call_args.kwargs["allow_redirects"])

    def test_invalid_incomplete_and_error_response(self):
        responses = [
            {"error": "private internal error"},
            {"done": False, "message": {"content": "{}"}},
            {"done_reason": "length", "message": {"content": "{}"}},
            {"message": {"content": "not json"}},
            [],
        ]
        for response in responses:
            self.session.post.return_value.json.return_value = response
            with self.subTest(response=response), self.assertRaises(AIError):
                self.client.extract()

    def test_retries_bounded(self):
        from unittest.mock import patch

        self.session.post.return_value.json.side_effect = [
            {"message": {"content": "invalid"}},
            {"message": {"content": '{"nama_perusahaan":null,"alamat":null}'}},
        ]
        client = OllamaClient(AISettings(max_retries=1), session=self.session)
        with patch("modules.ai_client.time.sleep"):
            self.assertEqual(client.extract(), {"nama_perusahaan": None, "alamat": None})
        self.assertEqual(self.session.post.call_count, 2)

    def test_manual_fallback_on_all_ai_failure(self):
        self.client.health_check = Mock(return_value={"available": True})
        self.client.extract = Mock(side_effect=AIError("Tidak terbaca"))
        result, meta = extract_document("DINAS PERDAGANGAN\nJalan Merdeka", client=self.client)
        self.assertEqual(result, {"uraian_informasi": "", "alamat": ""})
        self.assertEqual(meta["verification_status"], "Perlu Input Manual")

    def test_removed_modes_are_rejected_before_inference(self):
        self.client.health_check = Mock()
        for mode in ("vision", "hybrid", "regex", "cloud", ""):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                extract_document("Nama Perusahaan: PT A", mode=mode, client=self.client)
        self.client.health_check.assert_not_called()

    def test_images_cannot_be_sent_through_extraction_apis(self):
        with self.assertRaises(TypeError):
            extract_document("OCR", images=[b"private image"], client=self.client)
        with self.assertRaises(TypeError):
            self.client.extract("OCR", images=[b"private image"])
        self.session.post.assert_not_called()

    def test_single_oversized_line_no_loss(self):
        text = "A" * 501
        chunks = chunk_ocr_text(text, 100)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(len(c) <= 100 for c in chunks))
        with self.assertRaises(ValueError):
            chunk_ocr_text(text, 10)

    def test_environment_and_parameter_validation(self):
        from unittest.mock import patch
        from config.settings import get_settings

        with patch.dict(
            "os.environ",
            {"OLLAMA_TIMEOUT": "60", "OLLAMA_MAX_RETRIES": "0", "ENABLE_VISION_FALLBACK": "false"},
            clear=True,
        ):
            get_settings.cache_clear()
            settings = get_settings()
            self.assertEqual(settings.timeout, 60)
            self.assertEqual(settings.max_retries, 0)
            self.assertEqual(settings.default_extraction_mode, "ocr")
            self.assertFalse(hasattr(settings, "enable_vision_fallback"))
        get_settings.cache_clear()
        for kwargs in [
            {"timeout": 0},
            {"temperature": 4},
            {"num_predict": 1},
            {"num_ctx": 100},
            {"ocr_chunk_chars": 50},
        ]:
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                AISettings(**kwargs)

    def test_benchmark_metrics_and_efficiency(self):
        from benchmarks.evaluate import field_metrics, efficiency

        self.assertEqual(field_metrics("PT. A", "pt a")["normalized_match"], True)
        self.assertEqual(field_metrics("abcd", "abc")["character_error_rate"], 1 / 3)
        self.assertEqual(field_metrics("a b c", "a c")["word_error_rate"], 0.5)
        self.assertEqual(efficiency(120, 60), 50)
        with self.assertRaises(ValueError):
            efficiency(0, 30)


class MalformedRuntimeTests(unittest.TestCase):
    def test_bad_message_shape_fails_safely(self):
        session = Mock()
        session.post.return_value.status_code = 200
        session.post.return_value.json.return_value = {"message": ["private"]}
        with self.assertRaises(AIError):
            OllamaClient(AISettings(max_retries=0), session=session).extract()

    def test_bad_model_inventory_fails_safely(self):
        session = Mock()
        session.get.return_value.status_code = 200
        session.get.return_value.json.return_value = {"models": ["private"]}
        self.assertFalse(OllamaClient(session=session).health_check()["available"])


def test_obsolete_mode_environment_cannot_reenable_other_reading_methods(monkeypatch):
    from config.settings import get_settings

    for mode in ("vision", "hybrid", "regex", "ocr", "cloud"):
        monkeypatch.setenv("DEFAULT_EXTRACTION_MODE", mode)
        monkeypatch.setenv("ENABLE_VISION_FALLBACK", "true")
        get_settings.cache_clear()
        assert get_settings().default_extraction_mode == "ocr"
    get_settings.cache_clear()
    for mode in ("vision", "hybrid", "regex"):
        with unittest.TestCase().assertRaises(ValueError):
            AISettings(default_extraction_mode=mode)


def test_relevant_text_selection_preserves_late_labeled_fields_and_layout():
    from modules.extractor import relevant_ocr_text

    noise = "\n".join("Keterangan administratif tambahan " + str(i) for i in range(200))
    source = (
        noise
        + "\nNama Perusahaan:\nPT UJI\nAlamat Kantor Perusahaan:\nJl. Raya Uji 1\nKota Test\nNama Pemilik: Budi\n"
        + noise
    )
    selected = relevant_ocr_text(source)
    assert "Nama Perusahaan:\nPT UJI" in selected
    assert "Alamat Kantor Perusahaan:\nJl. Raya Uji 1\nKota Test" in selected
    assert len(selected) < len(source) / 2
    assert relevant_ocr_text(noise) == noise
    assert relevant_ocr_text("Nama Perusahaan: PT UJI\n" + noise) == "Nama Perusahaan: PT UJI\n" + noise


def test_failed_ocr_chunk_preserves_other_valid_candidates_and_requests_review():
    client = Mock()
    client.settings = AISettings(ocr_chunk_chars=100, relevant_text_selection=False)
    client.health_check.return_value = {"available": True}
    client.extract.side_effect = [
        AIError("Pembacaan lokal terputus"),
        {"nama_perusahaan": "PT TEST", "alamat": "Jl. Pengujian Nomor 1"},
    ]
    result, meta = extract_document("A" * 90 + "\n" + "B" * 90, client=client)
    assert result == {"uraian_informasi": "PT TEST", "alamat": "Jl. Pengujian Nomor 1"}
    assert meta["method"] == "ocr_gemma" and meta["verification_status"] == "Perlu Diperiksa"
    assert len(meta["original_ai_output"]) == 1 and meta["original_ai_output"][0]["source"] == "ocr:2"
    assert "Pembacaan lokal terputus" in meta["warnings"]


def test_ai_null_results_do_not_trigger_regex_or_guess_from_readable_labels():
    client = Mock()
    client.settings = AISettings()
    client.health_check.return_value = {"available": True}
    client.extract.return_value = {"nama_perusahaan": None, "alamat": None}
    text = "Nama Perusahaan: PT TEST\nAlamat Perusahaan: Jl. Pengujian Nomor 1"
    result, meta = extract_document(text, client=client)
    assert result == {"uraian_informasi": "", "alamat": ""}
    assert meta["method"] == "ocr_gemma" and meta["verification_status"] == "Perlu Input Manual"
    assert meta["original_ai_output"][0]["data"] == {"nama_perusahaan": None, "alamat": None}
    client.extract.assert_called_once_with(text)


def test_ocr_text_selection_can_be_disabled_without_losing_document_text():
    client = Mock()
    client.settings = AISettings(relevant_text_selection=False)
    client.health_check.return_value = {"available": True}
    client.extract.return_value = {"nama_perusahaan": "PT TEST", "alamat": "Jl. Pengujian Nomor 1"}
    text = "Catatan administratif\n" * 100 + "Nama Perusahaan: PT TEST\nAlamat Usaha: Jl. Pengujian Nomor 1"
    result, meta = extract_document(text, client=client)
    client.extract.assert_called_once_with(text)
    assert meta["relevant_text_selection"] is False and meta["ocr_original_chars"] == len(text)
    assert meta["ocr_selected_chars"] == len(text)
    assert result["uraian_informasi"] == "PT TEST" and meta["verification_status"] == "Data Terbaca"


def test_matching_ocr_chunks_preserve_original_spelling_without_false_conflicts():
    client = Mock()
    client.settings = AISettings(ocr_chunk_chars=100)
    client.health_check.return_value = {"available": True}
    client.extract.side_effect = [
        {"nama_perusahaan": "PT Test", "alamat": "Jl. Pengujian Nomor 1"},
        {"nama_perusahaan": "PT TEST", "alamat": "Jl.  Pengujian Nomor 1"},
    ]
    result, meta = extract_document("A" * 90 + "\n" + "B" * 90, client=client)
    assert result == {"uraian_informasi": "PT Test", "alamat": "Jl. Pengujian Nomor 1"}
    assert meta["conflicts"] == [] and len(meta["alternatives"]) == 2


def test_nontext_input_is_rejected_before_any_request():
    client = OllamaClient(AISettings(), session=Mock())
    for text in (b"image data", None, {"text": "private OCR"}):
        with unittest.TestCase().assertRaises(AIError):
            client.extract(text)
        with unittest.TestCase().assertRaises(ValueError):
            extract_document(text)
    client.session.post.assert_not_called()


def test_compatibility_entity_api_uses_same_text_only_gemma_contract():
    from unittest.mock import patch
    from modules.extractor import extract_entities, _parse_json_robust

    fields = {"uraian_informasi": "PT TEST", "alamat": "Jl. Pengujian Nomor 1"}
    with patch(
        "modules.extractor.extract_document", return_value=(fields, {"method": "ocr_gemma"})
    ) as extract:
        result, method = extract_entities("OCR text", "SIUP")
    assert result == fields and method == "ocr_gemma"
    extract.assert_called_once_with("OCR text", mode="ocr")
    assert _parse_json_robust('{"nama_perusahaan": "PT TEST", "alamat": null}') == {
        "uraian_informasi": "PT TEST",
        "alamat": "",
    }
    assert _parse_json_robust('{"nama_perusahaan": "PT TEST", "alamat": null, "tahun": 2015}') is None
