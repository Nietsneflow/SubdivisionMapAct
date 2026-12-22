# Tests for scrape.py's parsing: indent inference from subdivision labels,
# CAML-to-text rendering, the .dat reader, and the Range-backed zip reader;
# plus changelog.py's section ordering.
#   python -m unittest -v test_scrape
import io
import re
import unittest
import zipfile

import changelog
import scrape


def depths(*lines):
    return scrape.label_depths(list(lines))


def roman_list(first, last):
    return [f"({r}) c" for r in scrape.ROMAN[first - 1:last]]


class LabelDepths(unittest.TestCase):
    def test_ladder(self):
        self.assertEqual(
            depths("(a) x", "(1) x", "(A) x", "(i) x", "(ii) x", "(I) x",
                   "(II) x", "(ia) x", "(ib) x", "(Ia) x", "(b) x"),
            [0, 0, 1, 2, 2, 3, 3, 4, 4, 5, 0])

    def test_unlabeled_lines_stay_flush(self):
        self.assertEqual(depths("Intro text:", "(a) x", "| a | b |"), [0, 0, 0])

    def test_letter_i_followed_by_j(self):
        self.assertEqual(depths("(h) x", "(i) y", "(j) z"), [0, 0, 0])

    def test_lone_letter_i_at_end(self):
        # A sunset subdivision after paragraphs: one (i) with no (ii) is a
        # letter, not a one-item clause list.
        self.assertEqual(
            depths("(h) x", "(1) a", "(2) b", "(i) This section shall remain"),
            [0, 0, 0, 0])

    def test_letter_i_with_paragraphs(self):
        self.assertEqual(depths("(h) x", "(i) (1) a", "(2) b", "(j) c"),
                         [0, 0, 0, 0])

    def test_roman_i_under_subparagraph(self):
        self.assertEqual(depths("(h) x", "(1) a", "(A) b", "(i) c", "(ii) d"),
                         [0, 0, 1, 2, 2])

    def test_clause_v_ends_list_inside_u(self):
        # Review finding: (v) continues (iv) and is followed by (B).
        lines = ["(u) T", "(1) P", "(A) S"] + roman_list(1, 5) + ["(B) next"]
        self.assertEqual(depths(*lines), [0, 0, 1, 2, 2, 2, 2, 2, 1])

    def test_clause_x_ends_list_inside_w(self):
        lines = ["(w) T", "(1) P", "(A) S"] + roman_list(1, 10) + ["(2) P2"]
        self.assertEqual(depths(*lines)[-2:], [2, 0])

    def test_clause_v_continues_without_lookahead(self):
        lines = ["(u) T", "(1) P", "(A) S"] + roman_list(1, 5)
        self.assertEqual(depths(*lines)[-1], 2)

    def test_subdivision_v_after_clause_list_elsewhere(self):
        # 65913.4's ending: (t) resets the clause list, so (v) after (u)
        # is the next subdivision.
        self.assertEqual(
            depths("(s) (1) (A) (i) a", "(ii) b", "(iii) c", "(iv) d",
                   "(t) e", "(u) f", "(v) This section shall remain"),
            [0, 2, 2, 2, 0, 0, 0])

    def test_clause_v_with_inline_subclause(self):
        # 65589.5's shape: "(v) (I) ..." continues a clause list.
        lines = ["(j) x", "(2) y", "(B) z"] + roman_list(1, 4) + [
            "(I) e", "(II) f", "(v) (I) g", "(II) h", "(vi) k"]
        self.assertEqual(depths(*lines)[-5:], [3, 3, 2, 3, 2])

    def test_childless_subparagraph_I_after_H(self):
        # Review finding: no clause in scope, so (I) can't be a subclause,
        # however the later "(B) (i) (I)" line reads.
        lines = ["(a) x", "(1) p"] + [f"({c}) s" for c in "ABCDEFGH"] + [
            "(I) S9", "(2) P", "(A) S", "(B) (i) (I) text", "(II) more"]
        self.assertEqual(depths(*lines)[-5:], [1, 0, 1, 1, 3])

    def test_subparagraph_I_with_clause_child(self):
        lines = ["(1) y"] + [f"({c}) s" for c in "ABCDEFGH"] + [
            "(i) c1", "(ii) c2", "(I) next subparagraph", "(i) c", "(J) j"]
        self.assertEqual(depths(*lines)[-5:], [2, 2, 1, 2, 1])

    def test_subclause_V_continues_before_paragraph(self):
        lines = ["(a) x", "(1) y", "(A) z", "(i) c", "(I) s1", "(II) s2",
                 "(III) s3", "(IV) s4", "(V) s5", "(2) p"]
        self.assertEqual(depths(*lines)[-2:], [3, 0])

    def test_double_letters(self):
        # Review finding: (ii), (vv), (xx) as subdivisions after (z).
        self.assertEqual(depths("(hh) T", "(ii) next", "(jj) more"), [0, 0, 0])
        self.assertEqual(depths("(uu) a", "(vv) b", "(ww) c"), [0, 0, 0])
        self.assertEqual(depths("(ww) a", "(xx) b"), [0, 0])
        self.assertEqual(depths("(z) a", "(aa) b", "(ab) c"), [0, 0, 0])

    def test_long_clause_lists(self):
        lines = ["(a) x", "(1) y", "(A) z"] + roman_list(1, 35)
        self.assertEqual(set(depths(*lines)[3:]), {2})

    def test_gap_from_repealed_subdivision(self):
        # (h) repealed: (i) still reads as the next subdivision.
        self.assertEqual(depths("(g) x", "(i) y", "(j) z"), [0, 0, 0])
        self.assertEqual(depths("(g) x", "(1) a", "(i) y"), [0, 0, 0])

    def test_form_placeholders_are_not_labels(self):
        self.assertEqual(
            depths("(a) The form:", "(Signature)", "(Name) of applicant",
                   "(address)", "(b) next"),
            [0, 0, 0, 0, 0])
        self.assertEqual(scrape.leading_labels("(Signature) x"), [])
        self.assertEqual(scrape.leading_labels("(b) (1.5) (A) x"),
                         [("b", "b"), ("1", "1.5"), ("A", "A")])


class SectionText(unittest.TestCase):
    def caml(self, body):
        return ('<caml:Content xmlns:caml="http://lc.ca.gov/legalservices/'
                'schemas/caml.1#">' + body + "</caml:Content>")

    def test_label_spacing(self):
        text = scrape.section_text(self.caml(
            '<p>(a)<span class="EmSpace"/>Notwithstanding x.</p>'
            '<p>(b)<span class="EnSpace"/>Then y.</p>'))
        self.assertEqual(text, "(a) Notwithstanding x.\n(b) Then y.")

    def test_fraction_leaders_and_wrapping(self):
        text = scrape.section_text(self.caml(
            '<p>by a <caml:Fraction><caml:Numerator>2</caml:Numerator>'
            '<caml:Denominator>3</caml:Denominator></caml:Fraction> vote,\n'
            '\t\tsigned <span class="SpacedLeaders"/> on '
            '<span class="UnderlinedLeaders"/>.</p>'))
        self.assertEqual(text, "by a 2/3 vote, signed _____ on .")

    def test_table(self):
        text = scrape.section_text(self.caml(
            "<p>Rates:</p><table><tbody><tr><td><p>Units</p></td>"
            "<td><p>Bonus</p></td></tr><tr><td>10</td><td>20%</td></tr>"
            "</tbody></table>"))
        self.assertEqual(text, "Rates:\n| Units | Bonus |\n| 10 | 20% |")

    def test_nested_indent(self):
        text = scrape.section_text(self.caml(
            "<p>(a) x</p><p>(1) y</p><p>(A) z</p><p>(i) w</p>"))
        self.assertEqual(text, "(a) x\n(1) y\n\t(A) z\n\t\t(i) w")


class DatReader(unittest.TestCase):
    def zip_with(self, name, text):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name, text.encode("utf-8"))
        return zipfile.ZipFile(io.BytesIO(buf.getvalue()))

    def test_field_escapes(self):
        self.assertIsNone(scrape.field("NULL"))
        self.assertIsNone(scrape.field("\\N"))
        self.assertEqual(scrape.field("`Repealed\\nconditionally`"),
                         "Repealed\nconditionally")
        self.assertEqual(scrape.field("`a\\\\b\\tc`"), "a\\b\tc")

    def test_rows_and_filter(self):
        cols = scrape.COLUMNS["LAW_TOC_SECTIONS_TBL"]
        rows = ["\t".join(["`GOV`" if c == "law_code" else f"`{c}`"
                           for c in cols]),
                "\t".join(["`PEN`" if c == "law_code" else "NULL"
                           for c in cols])]
        z = self.zip_with("LAW_TOC_SECTIONS_TBL.dat", "\n".join(rows) + "\n")
        got = scrape.read_table(z, "LAW_TOC_SECTIONS_TBL",
                                lambda r: r["law_code"] == "GOV")
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["section_num"], "section_num")

    def test_column_count_change_stops_the_run(self):
        z = self.zip_with("LAW_TOC_SECTIONS_TBL.dat", "`GOV`\t`x`\n")
        with self.assertRaises(SystemExit):
            scrape.read_table(z, "LAW_TOC_SECTIONS_TBL", lambda r: True)


class FakeServer:
    """Answers fetch() like Apache: single ranges, multipart/byteranges,
    and a full-file 200 when If-Range no longer matches."""

    def __init__(self, data, etag='"v1"'):
        self.data, self.etag, self.requests = data, etag, 0

    def fetch(self, url, byte_range=None, if_range=None, attempts=7):
        self.requests += 1
        if if_range and if_range != self.etag:
            raise scrape.ExportChanged(f"{url} changed during the read")
        size = len(self.data)
        spans = [tuple(map(int, r.split("-"))) for r in byte_range.split(",")]
        head = {"ETag": self.etag,
                "Last-Modified": "Mon, 05 Oct 2026 04:26:12 GMT"}
        if len(spans) == 1:
            lo, hi = spans[0]
            hi = min(hi, size - 1)
            head["Content-Range"] = f"bytes {lo}-{hi}/{size}"
            head["Content-Type"] = "application/zip"
            return head, self.data[lo:hi + 1]
        body = b""
        for lo, hi in spans:
            hi = min(hi, size - 1)
            body += (b"\r\n--BND\r\nContent-type: application/zip\r\n"
                     + f"Content-range: bytes {lo}-{hi}/{size}".encode()
                     + b"\r\n\r\n" + self.data[lo:hi + 1])
        head["Content-Type"] = "multipart/byteranges; boundary=BND"
        return head, body + b"\r\n--BND--\r\n"


class RemoteZip(unittest.TestCase):
    def setUp(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("BIG.bin", bytes(range(256)) * 2000)
            for k in range(30):
                z.writestr(f"LAW_SECTION_TBL_{k}.lob", f"<p>section {k}</p>")
        self.server = FakeServer(buf.getvalue())
        self.real_fetch = scrape.fetch
        scrape.fetch = self.server.fetch

    def tearDown(self):
        scrape.fetch = self.real_fetch

    def test_prefetched_members_need_no_more_requests(self):
        remote = scrape.RemoteFile("https://example.test/p.zip")
        z = zipfile.ZipFile(remote)
        names = [f"LAW_SECTION_TBL_{k}.lob" for k in range(30)]
        remote.prefetch([scrape.member_span(z.getinfo(n)) for n in names],
                        per_request=7)
        before = self.server.requests
        texts = [z.read(n).decode() for n in names]   # CRC-checked
        self.assertEqual(texts[29], "<p>section 29</p>")
        self.assertEqual(self.server.requests, before)

    def test_rebuilt_export_is_detected(self):
        remote = scrape.RemoteFile("https://example.test/p.zip")
        z = zipfile.ZipFile(remote)
        self.server.etag = '"v2"'
        with self.assertRaises(scrape.ExportChanged):
            z.read("BIG.bin")


class SectionOrder(unittest.TestCase):
    def test_statutory_order(self):
        # 65913.4.5 is not a valid float; its first amendment since the
        # change log began (December 2026) stopped the refresh
        order = ["65852", "65852.15", "65852.2", "65913.16", "65913.4",
                 "65913.4.5", "65913.5", "66499.58"]
        self.assertEqual(sorted(reversed(order), key=changelog.num_key), order)

    def test_unnumbered_sorts_last(self):
        self.assertEqual(sorted(["x", "65000"], key=changelog.num_key),
                         ["65000", "x"])


if __name__ == "__main__":
    unittest.main()
