# Builds title7.json: California Government Code Title 7, "Planning and
# Land Use" (Divisions 1-3, Sections 65000-66499.58), from the Legislature's
# official bulk data export at downloads.leginfo.legislature.ca.gov.
#
# This used to scrape the leginfo.legislature.ca.gov pages directly; in
# October 2026 leginfo put a Cloudflare bot challenge in front of the site
# that refuses every non-browser client. The export ("pubinfo") is the
# Legislature's sanctioned route for machine access: a zip of its database
# tables, rebuilt weekly, holding every code section as CAML (an XML
# dialect) plus the table-of-contents tree. The whole zip is ~1.2 GB, so
# zipfile reads it through HTTP Range requests and pulls only what Title 7
# needs: the zip directory, three law tables, and ~1,080 section files
# (about 20 requests, ~30 MB).
import bisect
import datetime
import email.utils
import html as htmllib
import http.client
import io
import json
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile

EXPORTS = "https://downloads.leginfo.legislature.ca.gov/"
# Human-facing link for the viewer ("official current text"); leginfo's
# pages still work in a browser.
SOURCE = ("https://leginfo.legislature.ca.gov/faces/"
          "codes_displayexpandedbranch.xhtml"
          "?tocCode=GOV&division=&title=7.&part=&chapter=&article=")
UA = {"User-Agent": "SubdivisionMapAct-refresh "
                    "(+https://github.com/Nietsneflow/SubdivisionMapAct)"}

# Column order of the export's tab-delimited .dat files, from the LOAD DATA
# statements in pubinfo_load.zip.
COLUMNS = {
    "LAW_SECTION_TBL": (
        "id law_code section_num op_statues op_chapter op_section "
        "effective_date version_id division title part chapter article "
        "history lob active_flg trans_uid trans_update").split(),
    "LAW_TOC_TBL": (
        "law_code division title part chapter article heading active_flg "
        "trans_uid trans_update node_sequence node_level node_position "
        "node_treepath contains_law_sections history_note op_statues "
        "op_chapter op_section").split(),
    "LAW_TOC_SECTIONS_TBL": (
        "id law_code node_treepath section_num section_order title "
        "op_statues op_chapter op_section trans_uid trans_update "
        "version_id seq_num").split(),
}


class ExportChanged(Exception):
    """The export was replaced (weekly rebuild) partway through a read."""


def fetch(url, byte_range=None, if_range=None, attempts=7):
    """GET url (optionally one or more byte ranges), retrying transient
    failures: read timeouts, dropped connections, 5xx. A 60s read timeout
    and backoff from 15s doubling to a 4-minute cap ride out roughly 19
    minutes of outage per request. Returns (headers, body)."""
    headers = dict(UA)
    if byte_range:
        headers["Range"] = "bytes=" + byte_range
    if if_range:
        # Ranges only from this exact build of the file; a rebuilt export
        # answers with the whole new file (HTTP 200) instead.
        headers["If-Range"] = if_range
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(1, attempts + 1):
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                # Stop before reading a full-file answer: 1.2 GB.
                if byte_range and r.status != 206:
                    if if_range:
                        raise ExportChanged(f"{url} changed during the read")
                    raise RuntimeError(f"{url}: Range request answered "
                                       f"with HTTP {r.status}, not 206")
                return r.headers, r.read()
        except urllib.error.HTTPError as e:
            if (e.code < 500 and e.code != 429) or attempt == attempts:
                raise
            err = e
        except (OSError, http.client.HTTPException) as e:
            if attempt == attempts:
                raise
            err = e
        wait = min(15 * 2 ** (attempt - 1), 240)
        print(f"  fetch failed ({err!r}); retry {attempt}/{attempts - 1} "
              f"in {wait}s: {url}", flush=True)
        time.sleep(wait)


class RemoteFile(io.RawIOBase):
    """Seekable, read-only view of a remote file backed by HTTP Range
    requests, so zipfile can open the export without downloading it.
    Reads are served from cached spans; prefetch() fills many small spans
    in a few multi-range requests."""

    def __init__(self, url):
        self.url, self.pos = url, 0
        self.starts, self.blobs = [], []
        headers, _ = fetch(url, "0-0")
        self.etag = headers["ETag"]
        self.size = int(headers["Content-Range"].rsplit("/", 1)[1])
        self.modified = email.utils.parsedate_to_datetime(
            headers["Last-Modified"]).date()

    def readable(self):
        return True

    def seekable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, offset, whence=io.SEEK_SET):
        self.pos = (offset, self.pos + offset, self.size + offset)[whence]
        return self.pos

    def _keep(self, lo, data):
        i = bisect.bisect(self.starts, lo)
        self.starts.insert(i, lo)
        self.blobs.insert(i, data)

    def _cached(self, lo, n):
        i = bisect.bisect(self.starts, lo) - 1
        if i >= 0 and lo + n <= self.starts[i] + len(self.blobs[i]):
            off = lo - self.starts[i]
            return self.blobs[i][off:off + n]
        return None

    def readinto(self, buf):
        n = min(len(buf), self.size - self.pos)
        if n <= 0:
            return 0
        data = self._cached(self.pos, n)
        if data is None:
            # zipfile probes headers a few bytes at a time; fetch a little
            # extra so neighbouring probes hit the cache.
            hi = min(self.pos + max(n, 1 << 16), self.size)
            _, blob = fetch(self.url, f"{self.pos}-{hi - 1}", self.etag)
            self._keep(self.pos, blob)
            data = blob[:n]
        buf[:n] = data
        self.pos += n
        return n

    def prefetch(self, spans, per_request=100):
        # Apache refuses (with the whole file) past MaxRanges, default 200.
        spans = sorted(spans)
        for k in range(0, len(spans), per_request):
            batch = spans[k:k + per_request]
            headers, body = fetch(
                self.url, ",".join(f"{lo}-{hi - 1}" for lo, hi in batch),
                self.etag)
            ctype = headers.get("Content-Type", "")
            if not ctype.startswith("multipart/byteranges"):
                lo = int(re.search(r"bytes (\d+)-",
                                   headers["Content-Range"]).group(1))
                self._keep(lo, body)
                continue
            boundary = b"--" + ctype.split("boundary=")[1].strip('"').encode()
            for part in body.split(boundary)[1:-1]:
                head, _, payload = part.partition(b"\r\n\r\n")
                m = re.search(rb"bytes (\d+)-(\d+)/", head, re.I)
                lo, hi = int(m.group(1)), int(m.group(2))
                self._keep(lo, payload[:hi - lo + 1])


def member_span(info):
    # Local header (30 bytes + name + extra field) then the data; 64 bytes
    # of slack covers the extra field, which the central directory doesn't
    # size. An undersized guess just costs one more Range request.
    start = info.header_offset
    return start, start + 30 + len(info.filename) + 64 + info.compress_size


def open_export():
    """The newest session export that carries the code tables."""
    _, index = fetch(EXPORTS)
    years = sorted(set(re.findall(rb'href="pubinfo_(\d{4})\.zip"', index)),
                   reverse=True)
    for year in years[:2]:
        url = f"{EXPORTS}pubinfo_{year.decode()}.zip"
        remote = RemoteFile(url)
        z = zipfile.ZipFile(remote)
        if "LAW_SECTION_TBL.dat" in z.namelist():
            print(f"{url} (exported {remote.modified})")
            return remote, z
        print(f"{url} has no code tables; trying the previous session")
    sys.exit("No pubinfo export with code tables found at " + EXPORTS)


MYSQL_ESCAPES = {"0": "\0", "b": "\b", "n": "\n", "r": "\r", "t": "\t",
                 "Z": "\x1a"}


def field(raw):
    # LOAD DATA format: optional backtick enclosure, backslash escapes
    # (\n, \t, \\ ...), NULL or \N for null. Escaped newlines turn up in
    # some history notes elsewhere in the codes.
    if raw in ("NULL", "\\N"):
        return None
    return re.sub(r"\\(.)", lambda m: MYSQL_ESCAPES.get(m.group(1), m.group(1)),
                  raw.strip("`"))


def read_table(z, name, keep):
    """Rows of one .dat file as dicts, filtered by keep(row)."""
    cols = COLUMNS[name]
    rows = []
    # errors="replace": the tables hold every California code, and one bad
    # byte in some other code must not stop the Title 7 refresh.
    for line in z.read(name + ".dat").decode("utf-8", "replace").split("\n"):
        if not line:
            continue
        cells = line.split("\t")
        if len(cells) != len(cols):
            sys.exit(f"{name}.dat: expected {len(cols)} columns, found "
                     f"{len(cells)}; the export format has changed")
        row = dict(zip(cols, map(field, cells)))
        if keep(row):
            rows.append(row)
    return rows


# --- CAML section text -> the viewer's plain-text encoding ----------------
#
# One line per paragraph; leading tabs give a nested subdivision's indent
# depth; statute tables become pipe-delimited lines ("| a | b |"). The
# rules below reproduce what leginfo's pages render (checked section by
# section against the last HTML scrape: identical except where leginfo
# mis-indented a clause). test_scrape.py covers the indent rules.


def _roman(n):
    out = ""
    for value, numeral in ((10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= value:
            out, n = out + numeral, n - value
    return out


ROMAN = [_roman(n) for n in range(1, 40)]   # (i)..(xxxix); (l) is a letter
# Subdivision labels only: digits, one or two letters, roman numerals, and
# roman-plus-letter ((ia), (Ia)), each optionally inserted (".5"). Form
# placeholders such as "(Signature)" are text, not labels.
LABEL = re.compile(
    r"\((\d+|[a-z]{1,2}|[A-Z]{1,2}|[ivx]+[a-z]?|[IVX]+[a-z]?)(?:\.\d+)?\)")

# Label tiers, outermost first, and the indent depth leginfo gives each:
# (a) subdivision, (1) paragraph, (A) subparagraph, (i) clause,
# (I) subclause, (ia) and (Ia) below that.
SUBDIV, PARA, SUBPARA, CLAUSE, SUBCLAUSE, SUB5, SUB6 = range(7)
DEPTH = [0, 0, 1, 2, 3, 4, 5]


def leading_labels(line):
    """(label, label as printed) pairs that open a line: "(a) (1.5) x" gives
    [("a", "a"), ("1", "1.5")]."""
    found, rest = [], line
    while (m := LABEL.match(rest)):
        found.append((m.group(1), m.group()[1:-1]))
        rest = rest[m.end():].lstrip()
    return found


def is_sub_shape(low):
    # (ia), (iib): a roman numeral plus a letter
    return (len(low) > 1 and low not in ROMAN and low[:-1] in ROMAN
            and low[-1].isalpha())


def next_letter(low):
    if len(low) == 1:
        return "aa" if low == "z" else chr(ord(low) + 1)
    return low[0] + chr(ord(low[1]) + 1)      # (aa) -> (ab), as Title 7 does


def letter_after(low, last):
    """low can follow letter label last in its sequence. Gaps are allowed:
    repealed subdivisions often leave them. Double letters continue
    after (z) in either style, (aa) (ab) or (aa) (bb)."""
    if last is None:
        return False
    if len(low) == 1:
        return len(last) == 1 and low > last
    return len(low) == 2 and (last == "z" or (len(last) == 2 and low > last))


def roman_next(last):
    if last is None:
        return "i"
    k = ROMAN.index(last) + 1 if last in ROMAN else len(ROMAN)
    return ROMAN[k] if k < len(ROMAN) else None


def label_tiers(lines):
    """The leading labels of each paragraph as (label as printed, tier)
    pairs; an unlabeled paragraph gets an empty list.

    CAML doesn't record nesting, so each tier keeps its running sequence
    (reset whenever an enclosing tier moves on) and a label is read as
    whichever sequence it continues. (i), (v), (x) and their capitals can
    continue both a letter and a roman sequence; roman_by_lookahead()
    settles those from the labels that follow."""
    flat = [(k, lab, printed) for k, line in enumerate(lines)
            for lab, printed in leading_labels(line)]
    last = [None] * len(DEPTH)
    tiers = [[] for _ in lines]
    for pos, (k, lab, printed) in enumerate(flat):
        tier = classify(lab, last, [f[1] for f in flat[pos + 1:]])
        last[tier] = lab.lower()
        last[tier + 1:] = [None] * (len(DEPTH) - tier - 1)
        tiers[k].append((printed, tier))
    return tiers


def label_depths(lines):
    """Indent depth for each paragraph, from its first label:
    (a)/(1) -> 0, (A) -> 1, (i) -> 2, (I) -> 3, (ia) -> 4, (Ia) -> 5."""
    return [DEPTH[t[0][1]] if t else 0 for t in label_tiers(lines)]


def pinpoints(text):
    """The citation path of each line of a section's text: "(a)(1)(A)".

    Unlabeled lines (lead-ins, flush text, table rows) can only be cited to
    what certainly contains them: "~(a)" when a later subdivision shows (a)
    is still open there, otherwise "", the section as a whole. So is a list
    inside a quoted notice that restarts at (a): those are not subdivisions."""
    lines = [ln.lstrip("\t") for ln in text.split("\n")]
    tiers = label_tiers(lines)
    seen, open_quotes, quoted = set(), 0, False
    for k, (line, ts) in enumerate(zip(lines, tiers)):
        if ts and ts[0][1] == SUBDIV:
            quoted = open_quotes > 0 and (quoted or ts[0][0] in seen)
            seen.add(ts[0][0])
        if quoted:
            tiers[k] = []
        # A quoted passage opens each of its paragraphs with a quote mark but
        # closes only once, at its end.
        if line.startswith("“"):
            open_quotes = 0
        open_quotes = max(0, open_quotes + line.count("“") - line.count("”"))
        quoted = quoted and open_quotes > 0
    last_subdiv = max((k for k, ts in enumerate(tiers)
                       if any(t == SUBDIV for _, t in ts)), default=-1)
    path, out = [None] * len(DEPTH), []
    for k, ts in enumerate(tiers):
        for printed, tier in ts:
            path[tier:] = [printed] + [None] * (len(DEPTH) - tier - 1)
        if ts:
            out.append("".join(f"({p})" for p in path if p))
        else:
            out.append(f"~({path[SUBDIV]})"
                       if path[SUBDIV] and k < last_subdiv else "")
    return out


def classify(lab, last, after):
    if lab.isdigit():
        return PARA
    low = lab.lower()
    if lab[0].isupper():
        letter, roman, sub = SUBPARA, SUBCLAUSE, SUB6
    else:
        letter, roman, sub = SUBDIV, CLAUSE, SUB5
    letter_ok = letter_after(low, last[letter])
    # A subclause (I) needs a clause to sit under.
    roman_ok = (low in ROMAN and low == roman_next(last[roman])
                and (roman == CLAUSE or last[CLAUSE] is not None))
    sub_ok = is_sub_shape(low) and last[sub - 1] is not None
    if letter_ok and roman_ok:
        verdict = roman_by_lookahead(lab, after)
        if verdict is None:
            # No evidence either way. Continuing a list ((iv) -> (v))
            # reads as roman. A list's first item reads as the very next
            # letter ((h) -> (i), a sunset subdivision say); if the letter
            # reading needs a gap, a clause list opening under a
            # subparagraph is likelier.
            verdict = low != "i" or (
                next_letter(last[letter]) != low
                and (roman != CLAUSE or last[SUBPARA] is not None))
        return roman if verdict else letter
    for tier, ok in ((letter, letter_ok), (roman, roman_ok), (sub, sub_ok)):
        if ok:
            return tier
    # Continues no running sequence (odd numbering): go by shape.
    if low in ROMAN:
        return roman
    if is_sub_shape(low):
        return sub
    return letter


def roman_by_lookahead(lab, after):
    """Read an ambiguous (i)/(v)/(x)/(I)/(V)/(X) from the labels after it,
    by what may legally come next: True = roman, False = letter, None =
    no evidence."""
    low = lab.lower()
    nr, nl = roman_next(low), next_letter(low)
    if lab.islower():
        for n in after:
            if n.isdigit():
                # (1) opens a subdivision's paragraphs; any other number
                # means a clause list just ended inside a paragraph.
                return n != "1"
            if n[0].isupper():
                if n == "I":
                    return True               # a clause's first subclause
                if not n.isupper() or n.lower() in ROMAN or n == "A":
                    continue
                return True                   # (B): next subparagraph
            if n == nr:
                return True
            if n == nl or (n not in ROMAN and not is_sub_shape(n)
                           and letter_after(n, low)):
                return False                  # next (or a later) letter
            if n == low:
                return True                   # the real letter comes later
        return None
    for n in after:
        if n.isdigit():
            return None                       # both readings allow it
        if n.islower():
            if n == "i":
                return False                  # a subparagraph's first clause
            if n in ROMAN or is_sub_shape(n):
                return True                   # clause list goes on / (ia)
            return None                       # a subdivision: both allow
        if not n.isupper():
            continue                          # (Ia)
        if n == nr.upper():
            return True
        if n == nl.upper() or (n.lower() not in ROMAN
                               and letter_after(n.lower(), low)):
            return False
        if n == lab:
            return True
    return None


def table_lines(m):
    """Turn a <table> into pipe-delimited lines, one per row: | a | b |
    (the viewer renders runs of these as a real table)."""
    rows = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", m.group(1), re.S):
        cells = [re.sub(r"<[^>]+>", "", c).strip()
                 for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)]
        if any(cells):
            rows.append("| " + " | ".join(cells) + " |")
    return "\n" + "\n".join(rows) + "\n"


def section_text(xml):
    # Whitespace in the source is line-wrapping, not structure; only
    # <p>/<br> become line breaks.
    x = re.sub(r"[\r\n\t]+", " ", xml)
    x = x.replace('<span class="EnSpace"/>', " ")
    x = x.replace('<span class="EmSpace"/>', " ")
    x = x.replace('<span class="ThinSpace"/>', " ")
    x = x.replace('<span class="SpacedLeaders"/>', " _____ ")   # form blanks
    x = x.replace('<span class="UnderlinedLeaders"/>', "")
    x = x.replace("</caml:Numerator><caml:Denominator>", "/")   # 2/3
    x = re.sub(r"<table[^>]*>(.*?)</table>", table_lines, x, flags=re.S)
    x = re.sub(r"<br\s*/?>|<p[^>]*/>|<p[^>]*>|</p>", "\n", x)
    x = re.sub(r"<[^>]+>", "", x)
    text = htmllib.unescape(x).replace("\xa0", " ")
    lines = [ln for ln in (re.sub(r"[ \t]+", " ", raw).strip()
                           for raw in text.split("\n")) if ln]
    return "\n".join("\t" * depth + ln
                     for depth, ln in zip(label_depths(lines), lines))


def heading(h):
    # "ARTICLE 1. Name [66499.11. - 66499.20.3.]" -> "... [66499.11 - 66499.20.3]"
    return re.sub(r"\.(?=\]| -)", "", h) if h else None


def build():
    remote, z = open_export()
    names = ["LAW_TOC_TBL.dat", "LAW_TOC_SECTIONS_TBL.dat",
             "LAW_SECTION_TBL.dat"]
    remote.prefetch([member_span(z.getinfo(n)) for n in names])

    toc = read_table(z, "LAW_TOC_TBL", lambda r: r["law_code"] == "GOV"
                     and r["title"] == "7." and r["active_flg"] == "Y")
    # Where each section sits comes from the table of contents; the text
    # row is then found by version id alone, so a quirk in its own
    # division/title columns can't drop it.
    paths = {r["node_treepath"] for r in toc}
    by_node = {}
    for p in read_table(z, "LAW_TOC_SECTIONS_TBL", lambda r:
                        r["law_code"] == "GOV" and r["node_treepath"] in paths):
        by_node.setdefault(p["node_treepath"], []).append(p)
    law = {r["version_id"]: r for r in read_table(
        z, "LAW_SECTION_TBL",
        lambda r: r["law_code"] == "GOV" and r["active_flg"] == "Y")}
    placed = [p for ps in by_node.values() for p in ps]
    missing = sorted({p["section_num"] for p in placed
                      if p["version_id"] not in law})
    if missing:
        # Writing title7.json without them would log them as repealed.
        sys.exit("The export's table of contents lists Title 7 sections it "
                 "has no text for: " + ", ".join(missing))
    remote.prefetch([member_span(z.getinfo(law[p["version_id"]]["lob"]))
                     for p in placed])

    heads = {(r["division"], r["chapter"], r["article"]): heading(r["heading"])
             for r in toc}

    # ordered: divisions -> chapters -> articles -> sections; a level with
    # no heading (e.g. Division 3 has no chapters) is kept as a single
    # unnamed child so the shape stays uniform. A section with two
    # versions (conditional amendments) appears twice, as on leginfo.
    divisions = []
    for node in sorted(toc, key=lambda r: int(r["node_sequence"])):
        if node["contains_law_sections"] != "Y":
            continue
        secs = []
        for p in sorted(by_node.get(node["node_treepath"], []),
                        key=lambda p: int(p["section_order"])):
            row = law[p["version_id"]]
            xml = z.read(row["lob"]).decode("utf-8", "replace")
            secs.append({
                "num": row["section_num"].rstrip("."),
                "text": section_text(xml),
                # An escaped newline in a note is line-wrapping, not
                # structure.
                "history": re.sub(r"\s*\n\s*", " ", row["history"] or "")})
        if not secs:
            continue
        div, chap, art = node["division"], node["chapter"], node["article"]
        div_h = heads[(div, None, None)]
        chap_h = heads[(div, chap, None)] if chap else None
        art_h = heads[(div, chap, art)] if art else None
        print(f"division={div} chapter={chap or '-'} "
              f"article={art or '-'} -> {len(secs)} sections")
        if not divisions or divisions[-1]["heading"] != div_h:
            divisions.append({"heading": div_h, "chapters": []})
        chaps = divisions[-1]["chapters"]
        if not chaps or chaps[-1]["heading"] != chap_h:
            chaps.append({"heading": chap_h, "articles": []})
        chaps[-1]["articles"].append({"heading": art_h, "sections": secs})

    all_secs = [s for d in divisions for c in d["chapters"]
                for a in c["articles"] for s in a["sections"]]
    if not all_secs:
        sys.exit("No Title 7 sections found in the export")
    data = {
        "title": "Planning and Land Use",
        "citation": ("California Government Code, Title 7, Divisions 1-3 "
                     f"(Sections {all_secs[0]['num']}-{all_secs[-1]['num']})"),
        "source": SOURCE,
        # The day the text was fetched (the export's own build date is in
        # the log above). Same meaning as when leginfo's pages were
        # scraped, which the "retrieved" wording and the January 1
        # staleness banner rely on.
        "scraped": datetime.date.today().isoformat(),
        "divisions": divisions,
    }
    with open("title7.json", "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print(f"TOTAL: {len(all_secs)} sections -> title7.json")


def main():
    try:
        build()
    except ExportChanged as e:
        # The weekly rebuild landed mid-read; start over on the new file.
        print(f"{e}; starting over in 5 minutes", flush=True)
        time.sleep(300)
        build()


if __name__ == "__main__":
    main()
