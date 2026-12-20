"""Regression contracts for bounded reading and extraction quality; synthetic only."""
import io
from unittest.mock import Mock, patch

from PIL import Image
import pytest

from modules import preprocessor as prep
from modules import extractor


def png(size=(64, 80), color='white'):
    stream = io.BytesIO()
    Image.new('RGB', size, color).save(stream, format='PNG')
    return stream.getvalue()


def test_page_iterator_is_lazy_and_keeps_selected_order():
    import pymupdf
    doc = pymupdf.open()
    for _ in range(3):
        doc.new_page()
    raw = doc.tobytes()
    doc.close()
    with patch.object(prep, '_render_page', return_value=Image.new('RGB', (64, 80))) as render:
        pages = prep.iter_document_pages(raw, 'synthetic.pdf', [2, 0])
        render.assert_not_called()
        next(pages)
        assert render.call_count == 1
        next(pages)
        assert render.call_count == 2
        with pytest.raises(StopIteration):
            next(pages)


@pytest.mark.parametrize('pages', [[], [True], [-1], [1], [0, 0]])
def test_iterator_rejects_invalid_selection(pages):
    with pytest.raises(ValueError):
        list(prep.iter_document_pages(png(), 'page.png', pages))


def test_normal_adapts_dark_image_without_modifying_original():
    original = Image.new('RGB', (64, 80), (35, 35, 35))
    enhanced, metadata = prep.prepare_ocr_image(original)
    assert metadata['mode'] == 'dark'
    assert enhanced.getpixel((0, 0)) != original.getpixel((0, 0))
    assert original.getpixel((0, 0)) == (35, 35, 35)


def test_normal_clear_page_keeps_pixels_and_reports_no_invented_orientation():
    original = Image.new('RGB', (64, 80), 'white')
    enhanced, metadata = prep.prepare_ocr_image(original)
    assert enhanced.tobytes() == original.tobytes()
    assert metadata['mode'] == 'normal'
    assert metadata['orientation'] == 'EXIF_ORIGINAL'


def test_extractor_marks_quality_independent_of_technical_completion():
    fields, metadata = extractor.extract_document('')
    assert metadata['extraction_quality'] == 'MANUAL_REQUIRED'
    client = Mock()
    client.health_check.return_value = {'available': True}
    client.settings.relevant_text_selection = False
    client.settings.ocr_chunk_chars = 1000
    for response, expected in [({'nama_perusahaan': 'PT A', 'alamat': 'Jl. A'}, 'COMPLETE'),
                               ({'nama_perusahaan': 'PT A', 'alamat': None}, 'PARTIAL'),
                               ({'nama_perusahaan': None, 'alamat': None}, 'EMPTY')]:
        client.extract.return_value = response
        assert extractor.extract_document('Nama Perusahaan PT A', client=client)[1]['extraction_quality'] == expected


def test_address_substring_candidates_preserve_complete_original_not_concatenate():
    candidates = [{'data': {'nama_perusahaan': 'PT A', 'alamat': address}} for address in
                  ['Jl. A No. 1', 'Jl. A No. 1, Kecamatan B, Kota C, 12345']]
    merged, conflicts = extractor._merge_candidates(candidates)
    assert merged['alamat'] == candidates[1]['data']['alamat']
    assert conflicts == []


def test_production_loader_rejects_paddle_configuration(monkeypatch):
    from modules import ocr_engine
    monkeypatch.setenv('OCR_ENGINE', 'paddle')
    ocr_engine.get_ocr_engine.clear()
    with patch.object(ocr_engine, '_load_paddle') as load:
        with pytest.raises(RuntimeError):
            ocr_engine.get_ocr_engine()
        load.assert_not_called()
    ocr_engine.get_ocr_engine.clear()


@pytest.mark.parametrize('color,expected', [((210, 205, 140), 'yellowed'), ((190, 190, 190), 'normal')])
def test_adaptive_sample_modes(color, expected):
    image, metadata = prep.prepare_ocr_image(Image.new('RGB', (64, 80), color))
    assert metadata['mode'] == expected
    image.close()


def test_faded_low_contrast_uses_light_contrast_enhancement():
    image = Image.new('RGB', (64, 80), (220, 220, 220))
    image.paste((190, 190, 190), (0, 0, 32, 80))
    result, metadata = prep.prepare_ocr_image(image)
    assert metadata['mode'] == 'faded'
    assert image.getpixel((0, 0)) == (190, 190, 190)
    result.close()


def test_address_prefix_not_resolved_without_identified_company_or_on_word_collision():
    for company, values in [(None, ['Jl. A', 'Jl. A, Kota B']),
                            ('PT A', ['Jl. A No. 1', 'Jl. A No. 12, Kota B'])]:
        merged, conflicts = extractor._merge_candidates([
            {'data': {'nama_perusahaan': company, 'alamat': value}} for value in values])
        assert merged['alamat'] is None
        assert 'alamat' in conflicts


def test_lazy_originals_stream_one_source_at_a_time_and_close_iterator(tmp_path):
    from modules.processing_worker import _OriginalPages
    path = tmp_path / 'source.pdf'
    path.write_bytes(b'synthetic')
    produced = []
    closed = []

    def decode(raw, name, selected):
        try:
            for index in selected:
                produced.append(index)
                yield Image.new('RGB', (64, 80))
        finally:
            closed.append(name)

    pages = _OriginalPages([(path, 0), (path, 1), (path, 2)])
    with patch.object(prep, 'iter_document_pages', side_effect=decode) as decoder:
        selected = pages.selected([2, 0])
        assert produced == []
        assert next(selected)[0] == 2
        assert produced == [2]
        selected.close()
        assert closed == ['source.pdf']
        decoder.assert_called_once_with(b'synthetic', 'source.pdf', [2, 0])


def test_worker_releases_decoded_page_before_next_and_records_separate_timings(tmp_path):
    from modules.processing_worker import process_document, _OriginalPages
    path = tmp_path / 'source.pdf'
    path.write_bytes(b'synthetic')
    produced = []

    def decode(*_):
        for _ in range(2):
            if produced:
                with pytest.raises(ValueError):
                    produced[-1].getpixel((0, 0))
            image = Image.new('RGB', (64, 80), 'white')
            produced.append(image)
            yield image

    pages = _OriginalPages([(path, 0), (path, 1)])
    job = {'id': 7, 'options_json': '{}', 'preprocessing': 'normal'}
    with (patch('modules.processing_worker.read_original_pages', return_value=pages),
          patch.object(prep, 'iter_document_pages', side_effect=decode),
          patch('modules.ocr_engine.run_ocr_with_metadata', return_value=('OCR synthetic', 'RapidOCR')),
          patch.object(extractor, 'extract_document', return_value=({}, {'extraction_quality': 'EMPTY'}))):
        _, metadata, text = process_document({}, job)
    assert metadata['page_count'] == 2
    assert metadata['extraction_quality'] == 'EMPTY'
    for key in ('preprocessing_seconds', 'ocr_seconds', 'inference_seconds', 'processing_seconds'):
        assert metadata[key] >= 0
    assert 'original 2' in text


def test_worker_does_not_silently_truncate_excessive_ocr_output(monkeypatch):
    from modules import processing_worker as worker
    monkeypatch.setattr(worker, 'MAX_OCR_CHARS', 5)
    job = {'id': 7, 'options_json': '{}', 'preprocessing': 'normal'}
    with (patch.object(worker, 'read_original_pages', return_value=[Image.new('RGB', (64, 80))]),
          patch('modules.ocr_engine.run_ocr_with_metadata', return_value=('too much text', 'RapidOCR')),
          patch.object(extractor, 'extract_document') as infer):
        with pytest.raises(ValueError, match='batas aman'):
            worker.process_document({}, job)
        infer.assert_not_called()


@pytest.mark.parametrize('which', ['pages', 'bytes'])
def test_original_hardfile_resource_limits_fail_before_decoding(tmp_path, monkeypatch, which):
    import uuid
    from modules import processing_worker as worker
    from modules.storage_manager import save_draft_documents
    saved = save_draft_documents(1, str(uuid.uuid4()), [('synthetic.png', png())], root=tmp_path)
    monkeypatch.setattr(worker, 'MAX_HARDFILE_PAGES' if which == 'pages' else 'MAX_HARDFILE_BYTES', 0)
    with patch('modules.storage_manager.STORAGE_ROOT', tmp_path):
        with pytest.raises(ValueError, match='batas'):
            worker.read_original_pages({'folder_arsip': saved['folder']})


def test_unknown_ocr_diagnostics_no_longer_advertise_vision(monkeypatch):
    from modules import ocr_engine
    monkeypatch.setenv('OCR_ENGINE', 'paddle')
    with patch.object(ocr_engine.importlib.util, 'find_spec') as probe:
        assert ocr_engine.peek_available_ocr_engine() == 'Tidak Tersedia'
        probe.assert_not_called()


@pytest.mark.parametrize('budget', [0, -1, True])
def test_page_iterator_rejects_invalid_pixel_budget(budget):
    with pytest.raises(ValueError, match='raster'):
        list(prep.iter_document_pages(png(), 'page.png', pixel_budget=budget))


def test_lazy_pdf_preserves_per_page_resolution_while_eager_compatibility_caps_total():
    import pymupdf
    doc = pymupdf.open()
    for _ in range(5):
        doc.new_page()
    raw = doc.tobytes()
    doc.close()
    with patch.object(prep, '_render_page', return_value=Image.new('RGB', (64, 80))) as render:
        list(prep.iter_document_pages(raw, 'synthetic.pdf'))
        assert render.call_args.args[1] == prep.MAX_RENDER_PIXELS
        prep.load_document_pages(raw, 'synthetic.pdf')
        assert render.call_args.args[1] == prep.MAX_TOTAL_RENDER_PIXELS // 5


def test_worker_binds_manifest_identity_to_database_record(tmp_path):
    import uuid
    from modules import processing_worker as worker
    from modules.storage_manager import save_draft_documents
    saved = save_draft_documents(1, str(uuid.uuid4()), [('page.png', png())], root=tmp_path)
    with patch('modules.storage_manager.STORAGE_ROOT', tmp_path):
        with pytest.raises(ValueError, match='integritas'):
            worker.read_original_pages({'folder_arsip': saved['folder'], 'draft_id': str(uuid.uuid4())})
