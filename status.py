# Reads a section's history note for the dates that decide whether its text
# is in force. build.py embeds the result; the viewer compares it with
# today's date, so labels change on the right day without a rebuild.
import datetime
import re

KINDS = {"effective": "eff", "operative": "op", "inoperative": "inop",
         "repealed as of": "rep"}
DATED = re.compile(r"\b(Effective|[Oo]perative|[Ii]noperative|Repealed as of) "
                   r"([A-Z][a-z]+ \d{1,2}, \d{4})")
# "Conditionally inoperative as provided in ...", "conditionally operative as
# prescribed in subd. (c)", "operative whenever Section 65997 is inoperative"
CONDITIONAL = re.compile(r"\bconditionally (in)?operative\b"
                         r"|\boperative whenever\b", re.I)


def status(history, as_of):
    """[[kind, ISO date], ...] for one history note, plus ["cond"] when being
    in force turns on a condition. Start dates (effective, operative) that
    had passed by as_of say nothing and are dropped; end dates (inoperative,
    repealed) always matter, since expired sections can stay on the books."""
    out = []
    for word, date in DATED.findall(history or ""):
        kind = KINDS[word.lower()]
        iso = datetime.datetime.strptime(date, "%B %d, %Y").date().isoformat()
        if kind in ("inop", "rep") or iso > as_of:
            out.append([kind, iso])
    if CONDITIONAL.search(history or ""):
        out.append(["cond"])
    return out
