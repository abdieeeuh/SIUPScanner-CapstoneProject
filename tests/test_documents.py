import io
import pytest
from PIL import Image
from modules.preprocessor import load_document_pages, validate_document, image_quality_warnings, preprocess_image


def png_bytes():
    out = io.BytesIO()
    Image.new('RGB', (120, 100), 'white').save(out, 'PNG')
    return out.getvalue()


def test_upload_rejects_mismatched_extension():
    with pytest.raises(ValueError, match='format'):
        validate_document(png_bytes(), 'scan.jpg')


def test_upload_rejects_empty_corrupt_and_unknown():
    for raw, name in [(b'', 'scan.png'), (b'broken', 'scan.png'), (png_bytes(), 'scan.exe')]:
        with pytest.raises(ValueError):
            validate_document(raw, name)


def test_load_image_and_quality_warning():
    pages = load_document_pages(png_bytes(), 'scan.png')
    assert len(pages) == 1 and pages[0].size == (120, 100)
    assert image_quality_warnings(pages[0])


@pytest.mark.parametrize('mode', ['normal','faded','dark','yellowed','manual','adaptive','otsu','clahe','original'])
def test_preprocess_modes_preserve_input(mode):
    image = Image.new('RGB', (120, 100), 'yellow')
    original = image.tobytes()
    assert preprocess_image(image, mode).size == image.size
    assert image.tobytes() == original


def test_pdf_loads_all_selected_pages():
    pymupdf = pytest.importorskip('pymupdf')
    doc = pymupdf.open()
    doc.new_page(width=100,height=200)
    doc.new_page(width=100,height=200)
    raw = doc.tobytes()
    doc.close()
    assert len(load_document_pages(raw, 'scan.pdf')) == 2
    assert len(load_document_pages(raw, 'scan.pdf', [1])) == 1
    with pytest.raises(ValueError):
        load_document_pages(raw, 'scan.pdf', [2])


def test_exif_orientation():
    image = Image.new('RGB', (100, 200), 'white')
    exif = Image.Exif()
    exif[274] = 6
    out = io.BytesIO()
    image.save(out, 'JPEG', exif=exif)
    assert load_document_pages(out.getvalue(), 'scan.jpg')[0].size == (200,100)


def test_file_size_dimension_and_page_selection_limits():
    from modules.preprocessor import MAX_UPLOAD_BYTES
    with pytest.raises(ValueError):
        validate_document(b'x' * (MAX_UPLOAD_BYTES + 1), 'scan.png')
    small = io.BytesIO()
    Image.new('RGB',(1,1)).save(small,'PNG')
    with pytest.raises(ValueError):
        validate_document(small.getvalue(),'scan.png')
    for selection in ([], [0,0],[-1]):
        with pytest.raises(ValueError):
            load_document_pages(png_bytes(),'scan.png',selection)


def test_legacy_preview_handles_absent_corrupt_and_source():
    from modules.preprocessor import load_image_from_source,get_pdf_page_count,render_pdf_page
    assert load_image_from_source(None) is None
    assert load_image_from_source(1) is None
    assert load_image_from_source(b'corrupt') is None
    assert load_image_from_source(io.BytesIO(png_bytes())).size == (120,100)
    assert get_pdf_page_count(b'invalid') == 0
    assert render_pdf_page(b'invalid') is None


def test_pdf_legacy_navigation():
    from modules.preprocessor import get_pdf_page_count, render_pdf_page, load_image_from_source
    import pymupdf
    doc=pymupdf.open()
    doc.new_page()
    raw=doc.tobytes()
    doc.close()
    assert get_pdf_page_count(raw)==1
    assert render_pdf_page(raw) is not None
    assert render_pdf_page(raw,10) is None
    assert load_image_from_source(raw) is not None


def test_rotation_crop_resize_and_deskew():
    from PIL import ImageDraw
    from modules.preprocessor import rotate_image,crop_image_margins,resize_for_display,deskew_image
    image=Image.new('RGB',(1000,600),'white')
    drawing=ImageDraw.Draw(image)
    for y in range(100,500,25):
        drawing.text((100,y),'PT MAJU BERSAMA INDONESIA',fill='black',font_size=24)
    assert rotate_image(image,90).size == (600,1000)
    assert crop_image_margins(image,10,10,10,10).size == (800,480)
    assert crop_image_margins(image,40,40,40,40).width >=200
    assert resize_for_display(image,500).size==(500,300)
    assert resize_for_display(image,2000).size==image.size
    corrected,angle=deskew_image(image.rotate(5))
    assert corrected.size==image.size and abs(angle)<=15
    assert deskew_image(Image.new('RGB',(100,100),'white'))[1]==0
    assert preprocess_image(image,'unknown').size==image.size
    for function in (rotate_image,crop_image_margins,deskew_image,preprocess_image):
        with pytest.raises(ValueError):
            function(None)


def test_dark_image_warning():
    assert any('gelap' in item for item in image_quality_warnings(Image.new('RGB',(800,800),'black')))
