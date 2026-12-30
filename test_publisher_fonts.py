from unittest import TestCase
from unittest.mock import Mock, patch

import pymupdf

from zotero_pdf_toolkit.miner import advent, pdf_hints


def decoder(name, *, unicode=False, names=None, differences=None):
    doc, page = Mock(), Mock()
    page.get_fonts.return_value = [(5, "cff", "Type1", "ABCDEF+" + name, "F1", "")]
    doc.xref_get_key.return_value = ("xref", "6 0 R") if unicode else ("null", "null")
    with (patch.object(advent, "_builtin_names", return_value=names or {}),
          patch.object(advent, "_differences", return_value=differences or {})):
        return advent.PageDecoder(doc, page)


class PublisherFontTests(TestCase):
    def test_caret_decodes_only_in_unmapped_pi_subset(self):
        font = "AdvPS48994E"
        info = decoder(font)
        self.assertEqual(info.decode(font, "^"), "±")
        self.assertIsNone(info.decode("Helvetica", "^"))
        self.assertIsNone(info.decode(font, "+"))
        self.assertIsNone(decoder(font, unicode=True).decode(font, "^"))

    def test_caret_is_bound_to_the_actual_span(self):
        # Simulate the publisher's /BaseFont entry without embedding its font.
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((32, 54), "2 ^ 3", fontname="helv")
            page.insert_text((32, 90), "9 ^ 1", fontname="cour")
            xref = next(f[0] for f in page.get_fonts() if f[4] == "cour")
            doc.xref_set_key(xref, "BaseFont", "/ABCDEF+AdvPS48994E")
            data = doc.tobytes()
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            hints = pdf_hints.collect_hints(doc)
            self.assertEqual(len(hints.glyph_edits[0]), 1)
            edit = hints.glyph_edits[0][0]
            self.assertEqual(edit.replacement, "±")
            self.assertGreater(edit.point[1], 70)

    def test_second_subset_tag_preserves_encoding_differences(self):
        font = "AbcdefAdvP4C4E74"
        info = decoder(font, differences={2: "C1", 3: "C2", 188: "onequarter"})
        self.assertEqual(info.decode(font, "\x02"), "·")
        self.assertEqual(info.decode(font, "\x03"), "×")
        self.assertEqual(info.decode(font, "¼"), "=")
        self.assertIsNone(advent.family_of("UnrelatedAdvP4C4E74"))
        self.assertIsNone(advent.family_of("AbcdefAdvP4C4E74Other"))

    def test_tex_font_requires_legacy_encoding_evidence(self):
        font = "TeX_CM_Maths_Symbols"
        legacy = decoder(font, unicode=True, names={i: f"C{i}" for i in range(128)})
        self.assertEqual(legacy.decode(font, "\x00"), "−")
        self.assertEqual(legacy.decode(font, "\x01"), "·")
        self.assertEqual(legacy.decode(font, "þ"), "+")
        self.assertEqual(legacy.decode(font, "¼"), "=")
        self.assertIsNone(legacy.decode(font, "+"))
        self.assertIsNone(legacy.decode(font, "="))
        mapped = decoder(font, unicode=True, names={14: "uni25E6", 135: "uni002B", 136: "uni003D"})
        for value in ("+", "=", "−", "◦", "þ", "¼"):
            self.assertIsNone(mapped.decode(font, value))
