# Before-and-after comparison of amended sections, for the change log page.
#
# changelog.py calls compare() for every changed section number and stores the
# result in redlines.json; build.py embeds that in changes.html. The format is
# compact because it is kept for good:
#   {date: {section number: [version, ...]}}
#   version: {"of": "1 of 2"}               only when the number is shared
#            plus one of
#            {"hunks": [0 | [pinpoint, depth, [[op, text], ...]], ...]}
#            {"note": [old, new]}           only the history note changed
#            {"gone": note} / {"new": note} a version left or joined
# In hunks, 0 marks skipped, unchanged paragraphs; op is "=", "-" or "+".
import difflib
import json
from collections import Counter

import scrape

KEEP = 14           # unchanged words shown on each side of a change
SIMILAR = 0.5       # paragraphs sharing this much are the same one, edited


def squash(text):
    """Whitespace is presentation here, not statute text (see changelog.py)."""
    return "".join(text.split())


def overlap(a, b):
    """Share of words two word counts have in common, 0 to 1."""
    total = sum(a.values()) + sum(b.values())
    return 2 * sum((a & b).values()) / total if total else 1.0


def pair_up(old, new):
    """Match edited paragraphs with their originals, in order. Yields
    (i, j), (i, None) for a deletion, (None, j) for an insertion."""
    a, b = ([Counter(p.split()) for p in side] for side in (old, new))
    n, m = len(a), len(b)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    sim = [[overlap(x, y) for y in b] for x in a]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            best[i][j] = max(best[i + 1][j], best[i][j + 1],
                             best[i + 1][j + 1] + sim[i][j]
                             if sim[i][j] >= SIMILAR else 0.0)
    i = j = 0
    while i < n and j < m:
        if (sim[i][j] >= SIMILAR
                and best[i][j] == best[i + 1][j + 1] + sim[i][j]):
            yield i, j
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            yield i, None
            i += 1
        else:
            yield None, j
            j += 1
    yield from ((k, None) for k in range(i, n))
    yield from ((None, k) for k in range(j, m))


def word_diff(old, new):
    """[[op, text], ...] turning one paragraph into the other. Stray one- and
    two-word matches between changes are folded in, so an edit reads as one
    replacement rather than confetti."""
    a, b = old.split(), new.split()
    runs = []           # [old words, new words, is_equal]
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, a, b, autojunk=False).get_opcodes():
        equal = tag == "equal"
        inner = equal and runs and j2 < len(b) and i2 < len(a)
        if runs and not runs[-1][2] and (not equal or (inner and i2 - i1 <= 2)):
            runs[-1][0] += a[i1:i2]
            runs[-1][1] += b[j1:j2]
        else:
            runs.append([a[i1:i2], b[j1:j2], equal])
    out = []
    for was, now, equal in runs:
        if equal:
            out.append(["=", " ".join(now)])
        else:
            out += [[op, " ".join(w)] for op, w in (("-", was), ("+", now)) if w]
    return out


def elide(segs):
    """Shorten long unchanged runs to the words around each change."""
    out = []
    for k, (op, text) in enumerate(segs):
        words = text.split()
        first, last = k == 0, k == len(segs) - 1
        if op == "=" and len(words) > 2 * KEEP + 6:
            # Keep a paragraph's opening words: its label is there.
            head, tail = words[:KEEP], words[-KEEP:]
            text = " ".join(head) + " … " + ("" if last else " ".join(tail))
        out.append([op, text.strip()])
    return out


def hunks(old, new):
    old_lines, new_lines = old.split("\n"), new.split("\n")
    old_pins, new_pins = scrape.pinpoints(old), scrape.pinpoints(new)
    strip = lambda ln: ln.lstrip("\t")
    depth = lambda ln: len(ln) - len(strip(ln))
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(
            None, [squash(p) for p in old_lines], [squash(p) for p in new_lines],
            autojunk=False).get_opcodes():
        if tag == "equal":
            out.append(0)
            continue
        for i, j in pair_up([strip(p) for p in old_lines[i1:i2]],
                            [strip(p) for p in new_lines[j1:j2]]):
            if j is None:
                ln = old_lines[i1 + i]
                out.append([old_pins[i1 + i], depth(ln), [["-", strip(ln)]]])
            elif i is None:
                ln = new_lines[j1 + j]
                out.append([new_pins[j1 + j], depth(ln), [["+", strip(ln)]]])
            else:
                was, ln = old_lines[i1 + i], new_lines[j1 + j]
                if squash(was) == squash(ln):
                    out.append(0)
                    continue
                out.append([new_pins[j1 + j], depth(ln),
                            elide(word_diff(strip(was), strip(ln)))])
    return [h for k, h in enumerate(out) if h or k == 0 or out[k - 1]]


def compare(old, new):
    """What changed between two lists of versions of one section number
    (nearly always one each); [] if nothing did."""
    if len(old) == len(new):
        pairs = list(zip(old, new))
    else:
        # Identical text first, then whatever is left, in order.
        pairs, left = [], list(old)
        for n in new:
            o = next((o for o in left if squash(o["text"]) == squash(n["text"])),
                     None)
            pairs.append((o, n))
            if o:
                left.remove(o)
        pairs += [(o, None) for o in left]
    out = []
    for k, (o, n) in enumerate(pairs):
        if o is None:
            v = {"new": n["history"]}
        elif n is None:
            v = {"gone": o["history"]}
        elif squash(o["text"]) != squash(n["text"]):
            v = {"hunks": hunks(o["text"], n["text"])}
        elif o["history"] != n["history"]:
            v = {"note": [o["history"], n["history"]]}
        else:
            continue
        if n and len(new) > 1:
            v["of"] = f"{k + 1} of {len(new)}"
        out.append(v)
    return out


def dumps(redlines):
    """redlines.json: newest date first, one section number per line."""
    pack = lambda v: json.dumps(v, ensure_ascii=False, separators=(",", ":"))
    return "{" + ",".join(
        f'\n{pack(date)}:{{'
        + ",".join(f"\n {pack(num)}:{pack(v)}" for num, v in secs.items())
        + "\n}" for date, secs in sorted(redlines.items(), reverse=True)
    ) + "\n}\n"
