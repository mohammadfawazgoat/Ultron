"""Tool for converting PDF files to Word documents."""

from __future__ import annotations

import io
from pathlib import Path
import pypdf
from docx import Document

from core.safety import RiskLevel, get_safety_gate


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


def convert_pdf_file_to_word(pdf_path: str, output_docx_path: str = "") -> str:
    """Convert a PDF file on disk into an editable Word (.docx) document.

    Args:
        pdf_path: Path to the source `.pdf` file.
        output_docx_path: Optional destination `.docx` path; defaults alongside the PDF.

    Returns:
        Confirmation message with the output `.docx` file path, or an error notice.
    """
    src = Path(pdf_path).expanduser().resolve()
    if not src.is_file():
        return f"PDF file not found: {src}"

    dst = (
        Path(output_docx_path).expanduser().resolve()
        if output_docx_path.strip()
        else src.with_suffix(".docx")
    )
    if dst.exists():
        gate = get_safety_gate()
        if not gate.confirm(
            "overwrite_file",
            f"Overwrite existing Word document '{dst.name}'?",
            details=str(dst),
            risk_hint=RiskLevel.CONFIRM_REQUIRED,
        ):
            return f"Cancelled overwrite of {dst}."

    docx_bytes = convert_pdf_to_word(src.read_bytes())
    dst.parent.mkdir(parents=True, exist_ok=True)
    dst.write_bytes(docx_bytes)
    return f"Converted {src.name} to {dst}"
