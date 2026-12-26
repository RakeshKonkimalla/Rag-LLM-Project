"""PDF page extraction and chunking for the private subject library."""
import io


def extract_pages(data):
    from pypdf import PdfReader
    return [page.extract_text() or '' for page in PdfReader(io.BytesIO(data)).pages]


def page_chunks(pages, size=1000, overlap=200):
    if not 0 <= overlap < size:
        raise ValueError('overlap must be less than chunk size')
    for page_number, text in enumerate(pages, 1):
        for start in range(0, len(text), size - overlap):
            chunk = text[start:start + size].strip()
            if chunk:
                yield page_number, chunk
            if start + size >= len(text):
                break
