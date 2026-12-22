# Tests for the change log's before-and-after text (redline.py), the in-force
# dates (status.py), and subdivision citation paths (scrape.pinpoints).
#   python -m unittest -v test_redline
import json
import unittest

import redline
import scrape
import status


def sec(text, history="Added."):
    return {"num": "1", "text": text, "history": history}


class WordDiff(unittest.TestCase):
    def test_single_word(self):
        self.assertEqual(
            redline.word_diff("shall expire 24 months after approval",
                              "shall expire 48 months after approval"),
            [["=", "shall expire"], ["-", "24"], ["+", "48"],
             ["=", "months after approval"]])

    def test_stray_matches_are_folded_in(self):
        self.assertEqual(
            redline.word_diff("apply to a b of c d now and then",
                              "apply to w x of y z now and then"),
            [["=", "apply to"], ["-", "a b of c d"], ["+", "w x of y z"],
             ["=", "now and then"]])

    def test_both_sides_can_be_rebuilt(self):
        old = "(a) The city may, by ordinance, waive the fee of any person."
        new = "(a) (1) The county shall waive any fee of a person by rule."
        segs = redline.word_diff(old, new)
        side = lambda op: " ".join(t for o, t in segs if o in ("=", op))
        self.assertEqual((side("-"), side("+")), (old, new))


class Hunks(unittest.TestCase):
    def test_insertion_and_relettering(self):
        old = "(a) First rule applies here.\n(b) Second rule applies there."
        new = ("(a) First rule applies here.\n(b) An entirely new provision.\n"
               "(c) Second rule applies there.")
        self.assertEqual(redline.hunks(old, new), [
            0,
            ["(b)", 0, [["+", "(b) An entirely new provision."]]],
            ["(c)", 0, [["-", "(b)"], ["+", "(c)"],
                        ["=", "Second rule applies there."]]]])

    def test_deletion_keeps_its_old_address(self):
        self.assertEqual(
            redline.hunks("(a) Stay.\n(b) Leave now.", "(a) Stay."),
            [0, ["(b)", 0, [["-", "(b) Leave now."]]]])

    def test_long_unchanged_runs_are_shortened(self):
        words = " ".join(f"w{k}" for k in range(100))
        (_, _, segs), = redline.hunks(f"{words} old", f"{words} new")
        self.assertIn(" … ", segs[0][1])
        self.assertTrue(segs[0][1].startswith("w0 "))
        self.assertTrue(segs[0][1].endswith(" w99"))


class Compare(unittest.TestCase):
    def test_whitespace_is_not_a_change(self):
        self.assertEqual(redline.compare([sec("(a)One\n\t(A) Two")],
                                         [sec("(a) One\n(A) Two")]), [])

    def test_history_note_only(self):
        self.assertEqual(redline.compare([sec("x", "Old.")], [sec("x", "New.")]),
                         [{"note": ["Old.", "New."]}])

    def test_expired_version_dropped(self):
        # 65040.12 in December 2026: two versions became one
        self.assertEqual(
            redline.compare([sec("first", "Expired."), sec("second", "Now.")],
                            [sec("second", "Now.")]),
            [{"gone": "Expired."}])

    def test_change_in_one_of_two_versions(self):
        got = redline.compare([sec("a b c", "1"), sec("d e f", "2")],
                              [sec("a b x", "1"), sec("d e f", "2")])
        self.assertEqual([v["of"] for v in got], ["1 of 2"])

    def test_dumps_round_trip(self):
        data = {"2026-10-04": {"1": [{"gone": "“x”"}]},
                "2026-12-22": {"2.5": [], "3": [{"new": "y"}]}}
        text = redline.dumps(data)
        self.assertEqual(json.loads(text), data)
        self.assertLess(text.index("2026-12-22"), text.index("2026-10-04"))


class Pinpoints(unittest.TestCase):
    def test_paths(self):
        self.assertEqual(
            scrape.pinpoints("(a) (1) x\n\t(A) x\n\t\t(i) x\n\t(B) x\n(1.5) x\n(b) x"),
            ["(a)(1)", "(a)(1)(A)", "(a)(1)(A)(i)", "(a)(1)(B)", "(a)(1.5)",
             "(b)"])

    def test_unlabeled_text_is_cited_only_as_far_as_certain(self):
        # The last flush line may belong to (b) or to the whole section.
        self.assertEqual(
            scrape.pinpoints("Intro:\n(a) x\n(1) y\nflush\n(b) z\nflush"),
            ["", "(a)", "(a)(1)", "~(a)", "(b)", ""])

    def test_list_restarting_inside_a_quoted_notice(self):
        # 66342: the notice's own (a), (b) are not subdivisions
        self.assertEqual(
            scrape.pinpoints("(a) x\n(b) Include this notice:\n“NOTICE: do this:\n"
                             "(a) pay\n(b) ask\nand wait.”\n(c) y"),
            ["(a)", "(b)", "~(b)", "~(b)", "~(b)", "~(b)", "(c)"])


class Status(unittest.TestCase):
    def test_future_start_and_sunset(self):
        self.assertEqual(status.status(
            "Added by Stats. 2026, Ch. 348, Sec. 2. (AB 1820) Effective January "
            "1, 2027. Operative July 1, 2027, by its own provisions. Repealed as "
            "of January 1, 2036, by its own provisions.", "2026-12-22"),
            [["eff", "2027-01-01"], ["op", "2027-07-01"], ["rep", "2036-01-01"]])

    def test_past_start_says_nothing_but_past_end_does(self):
        self.assertEqual(status.status(
            "Effective March 25, 2024. Inoperative January 1, 2007, as "
            "prescribed by its own provisions.", "2026-12-22"),
            [["inop", "2007-01-01"]])

    def test_repealed_and_added_is_not_an_end_date(self):
        self.assertEqual(status.status(
            "Repealed (in Sec. 2) and added by Stats. 2024, Ch. 493, Sec. 3. "
            "Effective January 1, 2025.", "2026-12-22"), [])

    def test_conditional(self):
        self.assertEqual(status.status(
            "Effective January 1, 2018. Conditionally inoperative as provided "
            "in Stats. 2017, Ch. 371, Sec. 4.", "2026-12-22"), [["cond"]])


if __name__ == "__main__":
    unittest.main()
