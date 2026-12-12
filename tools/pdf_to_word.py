"""Tool for converting PDF files to Word documents."""

from __future__ import annotations

import io
import pypdf
from docx import Document


def convert_pdf_to_word(pdf_bytes: bytes) -> bytes:
    """Convert a PDF file given as bytes into a Word document (.docx) returned as bytes.

    Args:
        pdf_bytes: The binary content of the source PDF file.

    Returns:
        The binary content of the generated Word document.
    """
    reader = pypdf.PdfReader(io.BytesIO(pdf_bytes))
    doc = Document()

    for page_idx, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        if page_idx > 0:
            doc.add_page_break()
        for line in text.splitlines():
            doc.add_paragraph(line)

    output = io.BytesIO()
    doc.save(output)
    return output.getvalue()
