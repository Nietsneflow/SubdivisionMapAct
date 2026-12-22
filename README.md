# Planning and Land Use (Gov. Code Title 7) — Searchable Reference

A fast, searchable, single-page mirror of **California Government Code Title 7,
Planning and Land Use** (Divisions 1–3, §§ 65000–66499.58) — the Planning and
Zoning Law, the Subdivision Map Act, and Official Maps — built for day-to-day
lookup work that the official site makes painful.

**Live page:** https://nietsneflow.github.io/SubdivisionMapAct/

## Features

- Instant full-text search — multiple words (AND), `"quoted phrases"`, or type a
  section number (e.g. `66412`) to jump straight to it. Press `/` to focus search.
- Persistent results panel with highlighted snippets; clicking a result scrolls
  the reader to that section with every match marked (Prev/Next navigation).
- Collapsible division/chapter/article table of contents.
- Every section links back to its official page on leginfo.legislature.ca.gov,
  plus a copy-to-clipboard citation button.
- Cross-references in the text are clickable: "Section 66424" jumps in-page;
  references to other California codes and the Constitution open the official
  text. Ambiguous references (federal law, Statutes chapters, Code of
  Regulations) are left unlinked rather than linked wrong.
- Hovering an in-page cross-reference or a TOC entry previews the target
  section in a small popover, so you can decide whether to follow it without
  losing your place.
- The browser's Back button works after every jump — cross-references, TOC
  clicks, and search results all push history entries.
- Labels beside a section number when its text is not in force yet, is set to
  expire, has expired, or depends on a condition. They follow the reader's own
  date, so they change on the right day without a rebuild.
- Every labeled paragraph has its own link (`#sec-66452.6-a-1`): the `#` in the
  margin copies it, and typing a citation such as `66452.6(a)(1)` in the search
  box goes there. Selecting text offers "Copy with citation".
- Search results can be narrowed to one division.
- The change log shows the before-and-after text of each amended section.
- Automatic staleness banner once a January 1 passes whose amendments the text
  doesn't include yet (California amendments generally take effect Jan 1).
- Light/dark theme, mobile layout, print-friendly.
- Clean exports, rebuilt at every refresh: `print.html` (statute text only —
  print it or save as PDF), `title7.pdf` (bookmark outline of every
  division/chapter/article/section), `title7.docx` (real Word document with a
  navigable heading structure), `title7.md` (Markdown, drops straight into
  NotebookLM).
- Print packet: collect sections via "+ Packet" in the hover tools or tick
  whole divisions/chapters in the contents tree ("Select for packet"); the
  floating bar then opens the packet for printing or downloads it as a
  bookmarked PDF, a Word document, or Markdown — all generated in the
  browser, no server involved.

## Updating the text

The text comes from the Legislature's official bulk data export
(<https://downloads.leginfo.legislature.ca.gov/>, the "pubinfo" files),
which it rebuilds weekly. leginfo.legislature.ca.gov itself refuses
automated requests (a Cloudflare bot challenge since October 2026), so the
pages are not scraped. `scrape.py` reads only the parts of the ~1.2 GB zip
that Title 7 needs, using HTTP Range requests (about 20 requests, ~30 MB).

A GitHub Action (`.github/workflows/refresh.yml`) checks the export daily,
logs any statute changes to the change-log page (`changes.html`), and
commits when something changed (plus a monthly retrieval-date bump on the
2nd); GitHub Pages then redeploys. Nothing to do by hand. To refresh
manually anyway:

```
pip install fpdf2    # one-time; build.py needs it for title7.pdf
python -m unittest   # all tests (the Action runs them too)
python scrape.py     # reads Title 7 from the weekly export -> title7.json
python changelog.py  # diffs against the last committed data -> changelog.json, redlines.json
python build.py      # builds index.html, changes.html, and the exports
```

Commit and push; GitHub Pages redeploys automatically.

The change-log page has two feeds in `changelog.json`: `statute` (written by
`changelog.py` from scrape diffs — never edit by hand) and `app` (site
updates — when shipping a user-visible change, prepend an entry there and
rebuild).

## Files

| File | Purpose |
| --- | --- |
| `scrape.py` | Builds `title7.json` from the Legislature's bulk data export |
| `test_scrape.py` | Tests for the parser (indent inference, text rendering, the data reader) and change-log ordering |
| `redline.py` | Before-and-after text of amended sections, called by `changelog.py` |
| `redlines.json` | Its results by date and section (written by `changelog.py`, never by hand) |
| `status.py` | Reads the dates in a history note that decide whether a section is in force |
| `test_redline.py` | Tests for the comparisons, in-force dates, and citation paths |
| `title7.json` | Extracted text (all sections, with history notes) |
| `viewer_template.html` | The viewer app (search UI, TOC, reader) |
| `build.py` | Embeds the JSON into the template, producing `index.html` |
| `export.py` | Builds the clean exports: `print.html`, `title7.pdf`, `title7.docx`, `title7.md` |
| `fonts/` | DejaVu Serif faces embedded in `title7.pdf` (see `fonts/LICENSE`) |
| `index.html` | The self-contained page served by GitHub Pages |

The text is mirrored verbatim from the official source and is not legal advice;
verify anything load-bearing against the linked official pages.
