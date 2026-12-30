from unittest import TestCase
from unittest.mock import Mock, patch

import pymupdf

from zotero_pdf_toolkit.miner import advent, equations, pdf_hints


def decoder(name, *, unicode=False, names=None, differences=None, cff=b""):
    doc, page = Mock(), Mock()
    page.get_fonts.return_value = [(5, "cff", "Type1", "ABCDEF+" + name, "F1", "")]
    doc.xref_get_key.return_value = ("xref", "6 0 R") if unicode else ("null", "null")
    doc.extract_font.return_value = (name, "cff", "Type1", cff)
    with (patch.object(advent, "_builtin_names", return_value=names or {}),
          patch.object(advent, "_differences", return_value=differences or {})):
        return advent.PageDecoder(doc, page)


def synthetic_one(points):
    """Build a test font whose glyph called 'one' draws the given polygon."""
    from fontTools.fontBuilder import FontBuilder
    from fontTools.pens.t2CharStringPen import T2CharStringPen

    builder = FontBuilder(1000, isTTF=False)
    builder.setupGlyphOrder([".notdef", "one"])
    builder.setupCharacterMap({49: "one"})
    pen = T2CharStringPen(800, None)
    pen.moveTo(points[0])
    for point in points[1:]:
        pen.lineTo(point)
    pen.closePath()
    builder.setupCFF("Synthetic", {}, {
        ".notdef": T2CharStringPen(800, None).getCharString(),
        "one": pen.getCharString(),
    }, {})
    return builder.font["CFF "].compile(builder.font)


class PublisherFontTests(TestCase):
    def test_digit_one_needs_physical_plus_in_verified_font(self):
        plus = synthetic_one([(0, 200), (200, 200), (200, 0), (300, 0), (300, 200), (500, 200),
                              (500, 300), (300, 300), (300, 500), (200, 500), (200, 300), (0, 300)])
        stem = synthetic_one([(0, 0), (100, 0), (100, 500), (0, 500)])
        font = "AdvPS7DED"
        opts = {"unicode": True, "differences": {49: "one"}}
        info = decoder(font, cff=plus, **opts)
        self.assertEqual(info.decode(font, "1"), "+")
        self.assertIsNone(info.decode(font, "2"))
        for data in (stem, b"", b"broken"):
            self.assertIsNone(decoder(font, cff=data, **opts).decode(font, "1"))
        self.assertIsNone(decoder("Helvetica", cff=plus, **opts).decode("Helvetica", "1"))
        self.assertIsNone(decoder(font, cff=plus, differences={50: "one"}).decode(font, "1"))

    def test_fraction_requires_verified_glyph_and_face(self):
        for font in ("AdvPS_TINR", "AbcdefAdvPS_TINR"):
            info = decoder(font, differences={3: "C144", 4: "C145"})
            self.assertEqual(info.decode(font, "\x03"), "¼")
            self.assertIsNone(info.decode(font, "\x04"))
        for font in ("AdvPS_TINR-Bold", "Helvetica"):
            self.assertIsNone(decoder(font, differences={3: "C144"}).decode(font, "\x03"))
        mapped = decoder("AdvPS_TINR", unicode=True, differences={65: "C144"})
        self.assertIsNone(mapped.decode("AdvPS_TINR", "A"))

    def test_optional_guessing_respects_real_fraction(self):
        hints = pdf_hints.PdfHints()
        for font, glyph, raw in (("AdvMT_SY", "onequarter", "¼"), ("AdvPS_TINR", "C144", "\x02")):
            info = decoder(font, differences={ord(raw): glyph})
            line = {"spans": [{"font": font, "chars": [{"c": raw}]}]}
            pdf_hints.decode_line(line, hints, info)
            if font == "AdvMT_SY":
                self.assertEqual(hints.residual_map()["¼"], "=")
        self.assertEqual(line["spans"][0]["text"], "¼")
        self.assertNotIn("¼", hints.residual_map())

    def test_equation_bar_requires_physical_overlap(self):
        font = "AdvMT_RM"
        info = decoder(font, differences={1: "C22"})
        self.assertIsNone(decoder(font, differences={1: "C21"}).decode(font, "\x01"))
        self.assertIsNone(decoder("Helvetica", differences={1: "C22"}).decode("Helvetica", "\x01"))

        def part(face, ch, x, y):
            char = {"c": ch, "bbox": (x, y-8, x+5, y+1), "origin": (x, y)}
            return {"font": face, "size": 10, "origin": (x, y), "chars": [char]}

        page = Mock()
        for x, expected in ((10, "V\u0304"), (22, "¯V")):
            line = {"spans": [part(font, "\x01", x, 18), part("Times", "V", 10, 20)]}
            page.get_text.return_value = {"blocks": [{"lines": [line]}]}
            with patch.object(advent, "PageDecoder", return_value=info):
                result = equations.formula_text(page, (0, 0, 50, 30), set())
            self.assertEqual(result, expected)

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
