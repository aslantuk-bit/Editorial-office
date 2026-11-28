import unittest
from unittest.mock import patch
from studio import sources

PHRASE = "Court decision on state liability for harm caused by officials"


def tiny_pdf(text):
    stream = ("BT /F1 12 Tf 40 700 Td (" + text + ") Tj ET").encode()
    objects = [b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
               b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
               b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream",
               b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>"]
    out, offsets = bytearray(b"%PDF-1.4\n"), []
    for i, body in enumerate(objects, 1):
        offsets.append(len(out))
        out += str(i).encode() + b" 0 obj\n" + body + b"\nendobj\n"
    xref = len(out)
    out += b"xref\n0 " + str(len(objects) + 1).encode() + b"\n0000000000 65535 f \n"
    out += b"".join(b"%010d 00000 n \n" % o for o in offsets)
    out += b"trailer\n<< /Size " + str(len(objects) + 1).encode() + b" /Root 1 0 R >>\nstartxref\n" + str(xref).encode() + b"\n%%EOF\n"
    return bytes(out)


class PdfSourceTests(unittest.TestCase):
    def fetched(self, raw):
        return {"url": "https://curia.example.org/docs/flash-news-3-26.pdf", "content_type": "application/pdf", "text": "", "raw": raw}

    def test_pdf_source_is_read_as_text(self):
        with patch.object(sources, "fetch_public", return_value=self.fetched(tiny_pdf(PHRASE))):
            source = sources.read_source("https://curia.example.org/docs/flash-news-3-26.pdf", prefer_article=True)
        self.assertIn(PHRASE, source["text"])
        self.assertEqual(source["title"], "flash-news-3-26.pdf")
        self.assertEqual((source["read_status"], source["provenance"], source["links"]), ("read", "direct", []))

    def test_broken_pdf_is_a_clear_error(self):
        for raw in (b"%PDF-1.4 garbage", b"not a pdf"):
            with patch.object(sources, "fetch_public", return_value=self.fetched(raw)):
                with self.assertRaisesRegex(ValueError, "PDF"):
                    sources.read_source("https://curia.example.org/docs/x.pdf")


if __name__ == "__main__":
    unittest.main()
