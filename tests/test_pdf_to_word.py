from __future__ import annotations

import io
import tempfile
import unittest
from pathlib import Path

from docx import Document
import pypdf

from tools.pdf_to_word import convert_pdf_file_to_word, convert_pdf_to_word


class TestPdfToWord(unittest.TestCase):
    def test_convert_pdf_to_word_empty(self) -> None:
        writer = pypdf.PdfWriter()
        writer.add_blank_page(width=200, height=200)
        buf = io.BytesIO()
        writer.write(buf)
        docx_bytes = convert_pdf_to_word(buf.getvalue())
        self.assertGreater(len(docx_bytes), 0)
        doc = Document(io.BytesIO(docx_bytes))
        self.assertIsNotNone(doc)

    def test_convert_pdf_file_to_word_writes_valid_docx(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            pdf_file = root / "sample.pdf"
            out_file = root / "sample.docx"
            writer = pypdf.PdfWriter()
            writer.add_blank_page(width=200, height=200)
            with pdf_file.open("wb") as fh:
                writer.write(fh)

            res = convert_pdf_file_to_word(str(pdf_file), str(out_file))
            self.assertIn("Converted sample.pdf", res)
            self.assertTrue(out_file.is_file())
            doc = Document(str(out_file))
            self.assertIsNotNone(doc)


if __name__ == "__main__":
    unittest.main()
