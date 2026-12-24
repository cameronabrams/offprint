#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31", "pymupdf>=1.24"]
# ///
"""Offline tests for mirror.py -- pure functions + a stubbed API."""
import ast, copy, errno, json, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent))
import mirror as mm

DOCS = [
    {   # ordinary journal article, TeX-hostile title, accented author, 100% fields
        "id": "d1", "created": "2020-01-01T00:00:00Z", "type": "journal",
        "title": "Yield & selectivity of 50% H_2SO_4 catalysis in CO$_2$ streams #1",
        "authors": [{"first_name": "Jörg", "last_name": "Müller"},
                    {"first_name": "A. B.", "last_name": "Smith"}],
        "year": 2020, "source": "AIChE Journal", "volume": "66", "issue": "4",
        "pages": "1234-1245", "identifiers": {"doi": "10.1002/aic.16789", "issn": "0001-1541"},
        "abstract": "We show 90% conversion at 5% loading.",
        "keywords": ["catalysis", "CO2"], "websites": ["https://example.org/a"],
    },
    {   # book chapter
        "id": "d2", "created": "2021-02-01T00:00:00Z", "type": "book_section",
        "title": "The transport of momentum", "authors": [{"first_name": "R B", "last_name": "Bird"}],
        "year": 2021, "source": "Transport Phenomena", "publisher": "Wiley",
        "city": "New York", "pages": "10-40", "identifiers": {"isbn": "9780470115398"},
    },
    {   # collides with d2 on surname+year+title word -> must get a suffix
        "id": "d3", "created": "2021-03-01T00:00:00Z", "type": "conference_proceedings",
        "title": "The transport of momentum, revisited",
        "authors": [{"first_name": "R B", "last_name": "Bird"}],
        "year": 2021, "source": "AIChE Annual Meeting",
    },
    {   # thesis with institution
        "id": "d4", "created": "2019-05-01T00:00:00Z", "type": "thesis",
        "title": "A study of packed beds", "authors": [{"last_name": "Nguyen", "first_name": "Linh"}],
        "year": 2019, "institution": "Drexel University",
    },
    {   # web page, corporate author, no year
        "id": "d5", "created": "2022-06-01T00:00:00Z", "type": "web_page",
        "title": "Steam tables", "authors": [{"name": "NIST"}],
        "websites": ["https://webbook.nist.gov"],
    },
    {   # degenerate: no author, no year, no title
        "id": "d6", "created": "2023-06-01T00:00:00Z", "type": "generic",
    },
    {   # publisher unicode: U+2010 in the name, U+2013 page range, curly quotes,
        # a non-breaking space and a zero-width space -- all of it ASCII-lookalike
        "id": "d8", "created": "2024-07-01T00:00:00Z", "type": "journal",
        "title": "Curing at 50\u00b0C \u00b1 2: the \u201cinert\u201d case \u2013 a 5\u2009min study\u200b",
        "authors": [{"first_name": "Jean\u2010Pierre", "last_name": "Pascault"}],
        "year": 2024, "source": "J.\u00a0Appl. Polym. Sci.", "volume": "49",
        "pages": "1441\u20131452", "identifiers": {"doi": "10.1002/app.1993.070490812"},
    },
]

ANNOTATIONS = [
    {"id": "a1", "document_id": "d1", "type": "note", "text": "Compare with Fig. 4 of Bird.",
     "positions": [{"page": 3, "top_left": {"x": 10, "y": 100}}]},
    {"id": "a2", "document_id": "d1", "type": "highlight", "text": "conversion plateaus above 5 bar",
     "positions": [{"page": 2, "top_left": {"x": 10, "y": 50}}]},
    {"id": "a3", "document_id": "d1", "type": "highlight",  # no text -- the awkward case
     "positions": [{"page": 2, "top_left": {"x": 10, "y": 400}}]},
]

FOLDERS = [
    {"id": "f1", "name": "Substack"},
    {"id": "f2", "name": "week 3", "parent_id": "f1"},
]
FOLDER_DOCS = {"f1": ["d1", "d2"], "f2": ["d1"]}
FILES_BY_DOC = {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]}

fails = []


import hashlib as _hashlib


def check(cond, msg):
    print(("  ok   " if cond else "  FAIL ") + msg)
    if not cond:
        fails.append(msg)


def fetch_via(client):
    """Adapt a stub client to the `fetch(file_id) -> bytes` interface.

    `harvest_attachments` takes the fetch and nothing else -- that function is
    the entire backend interface -- so the stubs below stay exactly as they
    were and this wraps them. It lives here rather than in the tool because a
    helper that locates bytes belongs beside the backend it reads, and the
    tool has only one real one.
    """
    def fetch(file_id: str) -> bytes:
        resp = client.get(f"/files/{file_id}", accept="*/*", allow_redirects=False)
        resp.raise_for_status()
        return resp.content
    return fetch


def main():
    tmp = Path(tempfile.mkdtemp())
    cfgdir = tmp / "cfg"
    cfgdir.mkdir()
    out = tmp / "out"
    out.mkdir()

    print("citation keys")
    keymap = mm.assign_citekeys(DOCS, cfgdir / "citekeys.json", backend="zotero")
    print("   ", keymap)
    def q(raw):                          # ids are stored namespaced: 'zotero:d1'
        return mm.qualify(raw, "zotero")
    check(keymap[q("d1")] == "Muller2020Yield", "accents folded, stopword-free title word")
    check(keymap[q("d2")] == "Bird2021Transport", "stopword 'the' skipped")
    check(keymap[q("d3")] == "Bird2021Transporta", "collision gets a suffix")
    check(keymap[q("d5")] == "NISTndSteam", f"corporate acronym keeps its case -> {keymap[q('d5')]}")
    check(len(set(keymap.values())) == len(DOCS), "all keys unique")
    check(all(k.startswith("zotero:") for k in keymap),
          "every stored id names the backend it came from")

    # stability: re-running with a new document must not renumber existing keys
    more = DOCS + [{"id": "d7", "created": "2018-01-01T00:00:00Z", "type": "journal",
                    "title": "The transport of heat", "year": 2021,
                    "authors": [{"last_name": "Bird", "first_name": "R"}]}]
    keymap2 = mm.assign_citekeys(more, cfgdir / "citekeys.json", backend="zotero")
    check(all(keymap2[k] == v for k, v in keymap.items()), "keys stable across runs")

    # Stability the other way: CORRECTING a field on a document already keyed must
    # not renumber it either. This is the contract, not an accident of ordering --
    # the live library holds Lordi2011Molecular over year = 2000 and
    # Pincus2002Excluded over year = 1976, keys frozen before the years were fixed
    # and 11 and 26 years adrift. A key is a handle; read the year off the field.
    corrected = copy.deepcopy(DOCS)
    corrected[0]["year"] = 1976
    corrected[0]["authors"] = [{"last_name": "Pincus", "first_name": "P"}]
    keymap3 = mm.assign_citekeys(corrected, cfgdir / "citekeys.json", backend="zotero")
    check(keymap3[q("d1")] == "Muller2020Yield",
          "a corrected year and author do not renumber a key already assigned")
    check(len(keymap3) == len(keymap2), "and no second key is minted for the same id")

    print("\nidentifier namespaces (ROADMAP 1)")

    check(mm.qualify("abc", "zotero") == "zotero:abc", "a bare id gets the named backend")
    check(mm.qualify(mm.qualify("abc", "zotero"), "zotero") == "zotero:abc",
          "and qualifying twice is a no-op")
    check(mm.split_id("zotero:abc") == ("zotero", "abc"), "and splits back apart")

    # `backend` has no default, and that IS the safety property: the only way to
    # namespace an id is to say whose it is. A default is what would let a run
    # mint a fresh citation key over one already cited in a manuscript.
    for fn, args in ((mm.qualify, ("abc",)), (mm.local_id, ("zotero:abc",)),
                     (mm.assign_citekeys, ([], Path("x")))):
        try:
            fn(*args)
            check(False, f"{fn.__name__} still has a default backend")
        except TypeError:
            check(True, f"{fn.__name__} refuses to guess which backend an id is")

    check(mm.LEGACY_BACKEND == "mendeley",
          "a bare id still means the backend that wrote it, which is what keeps "
          "the entries already on disk readable")
    check(mm.split_id("abc") == (mm.LEGACY_BACKEND, "abc"),
          "a bare id reads as the legacy backend's, which makes old files readable")
    # A colon alone is not a namespace, or a DOI-ish or URL-ish id would be eaten.
    check(mm.is_qualified("http://example.org/x") is False, "a URL is not a namespaced id")
    check(mm.split_id("http://example.org/x") == (mm.LEGACY_BACKEND, "http://example.org/x"),
          "and survives a round trip unchanged")

    check(mm.local_id("mendeley:abc", "mendeley") == "abc", "a backend's own id comes back raw")
    check(mm.local_id("zotero:abc", "mendeley") is None,
          "another backend's id resolves to nothing rather than to a wrong paper")
    check(mm.local_id("zotero:abc", "zotero") == "abc", "and to itself under its own backend")

    # The collision the namespace exists to prevent: the same raw id from two
    # services is two different papers.
    check(mm.qualify("X1", "mendeley") != mm.qualify("X1", "zotero"),
          "one raw id from two backends does not collide")

    migrated, n = mm.qualify_map({"a": "Key1", "b": "Key2"})
    check(migrated == {"mendeley:a": "Key1", "mendeley:b": "Key2"} and n == 2,
          "an old map migrates whole")
    again, n2 = mm.qualify_map(migrated)
    check(again == migrated and n2 == 0, "and migrating twice changes nothing")
    mixed, n3 = mm.qualify_map({"zotero:z": "Key3", "a": "Key1"})
    check(mixed == {"zotero:z": "Key3", "mendeley:a": "Key1"} and n3 == 1,
          "a map holding both backends migrates only what needs it")
    # qualify_map takes NO backend, deliberately: a bare id belongs to whoever
    # wrote it, which can never be a backend added later. It looks exactly like
    # an omission, which is why it is asserted.
    try:
        mm.qualify_map({"a": "Key1"}, "zotero")
        check(False, "qualify_map lets a caller claim bare ids for a later backend")
    except TypeError:
        check(True, "qualify_map cannot be told which backend a bare id is")
    check(list(mixed) == ["zotero:z", "mendeley:a"], "and keeps its order, so the file diffs cleanly")

    # THE ACCEPTANCE CRITERION for namespacing: a key already cited in a
    # manuscript, or naming a file under findings/, must still mean the same
    # paper. The ids in a pre-namespacing file are BARE, so this is the legacy
    # backend's run -- qualifying them as anything else is the failure the whole
    # scheme exists to prevent, and it is asserted separately below.
    def ql(raw):
        return mm.qualify(raw, mm.LEGACY_BACKEND)
    premigration = tmp / "premigration.json"
    bare = {d["id"]: keymap[q(d["id"])] for d in DOCS}
    premigration.write_text(json.dumps(bare), encoding="utf-8")
    after = mm.assign_citekeys(DOCS, premigration, backend=mm.LEGACY_BACKEND)
    check(all(after[ql(doc_id)] == key for doc_id, key in bare.items()),
          "every pre-namespacing key still resolves to the same paper")
    check(sorted(after.values()) == sorted(bare.values()),
          "and no key was added, dropped or renumbered by the migration")

    # And the failure itself: the same file read by a run that names a DIFFERENT
    # backend matches nothing and mints a fresh key for every record -- silently,
    # and indistinguishably from a first run. This is why `backend` is required.
    wrong = mm.assign_citekeys(DOCS, premigration, backend="zotero")
    check(all(wrong[q(d["id"])] != bare[d["id"]] for d in DOCS),
          "a run naming the wrong backend mints a second key for every record")
    check(len(wrong) == len(bare) + len(DOCS),
          "and leaves the originals in place, so the file doubles rather than errors")

    # Adding a second backend afterwards must not disturb what is already assigned.
    with_zot = dict(after)
    with_zot["zotero:ZZZ"] = "Somebody2030New"
    premigration.write_text(json.dumps(with_zot), encoding="utf-8")
    after2 = mm.assign_citekeys(DOCS, premigration, backend=mm.LEGACY_BACKEND)
    check(all(after2[ql(doc_id)] == key for doc_id, key in bare.items()),
          "a second backend's entries do not renumber the first's")
    check(after2["zotero:ZZZ"] == "Somebody2030New", "and are themselves left alone")

    # But `taken` is built from VALUES and is deliberately namespace-blind, so a
    # citekey spoken for by EITHER half is spoken for. That is what stops a Zotero
    # record being handed a key the legacy half already owns while both halves
    # describe the same corpus -- and it is also why a half-finished deletion is
    # worse than none: dropping the mendeley: entry alone does not release the key.
    solo = tmp / "solo.json"
    twin = {"id": "d9", "created": "2030-01-01T00:00:00Z", "type": "journal",
            "title": "New results", "year": 2030,
            "authors": [{"last_name": "Somebody", "first_name": "A"}]}
    solo.write_text(json.dumps({"zotero:ZZZ": "Somebody2030New"}), encoding="utf-8")
    check(mm.assign_citekeys([twin], solo, backend="zotero")[q("d9")] == "Somebody2030Newa",
          "a key held only by one half still blocks a new key in the other")
    solo.write_text(json.dumps({}), encoding="utf-8")
    check(mm.assign_citekeys([twin], solo, backend="zotero")[q("d9")] == "Somebody2030New",
          "and the same document takes the unsuffixed key when nothing holds it")

    # state.json is keyed by FILE id and gets the same treatment. The property that
    # matters is that migration must not make the extractor think a file is new:
    # 2,700 re-extractions is what "just re-run it" would cost.
    old_state = {"files": {"f1": {"filehash": "abc", "status": "ok"}}}
    known, moved = mm.qualify_map(old_state["files"])
    check(moved == 1 and known["mendeley:f1"]["filehash"] == "abc",
          "attachment state migrates with its filehash intact")
    check(known.get(mm.qualify("f1", mm.LEGACY_BACKEND), {}).get("filehash") == "abc",
          "and is still found by the id the API reports, so nothing re-extracts")

    print("\nzotero: the readers every caller shares")

    import zotero as zmig

    check(zmig.norm_doi("https://doi.org/10.1/A") == "10.1/a", "a DOI URL reduces to the DOI")
    check(zmig.norm_doi("doi: 10.1/a.") == "10.1/a", "as does a doi: prefix with trailing stop")
    check(zmig.norm_doi(None) == "", "and a missing DOI is empty, not an error")

    # parse_bib reads what write_bibtex writes; the hard part is braces INSIDE
    # values -- protected titles and abstracts that contain them.
    sample = (
        "@article{Key2020Sample,\n"
        "  author    = {Doe, J.},\n"
        "  title     = {{A {braced} title}},\n"
        "  abstract  = {Contains {nested} braces and a brace-balanced {clause}},\n"
        "  doi       = {10.1/x},\n"
        "}\n"
    )
    ents = zmig.parse_bib(sample)
    check(len(ents) == 1 and ents[0][0] == "Key2020Sample", "one entry, keyed correctly")
    check(ents[0][2]["title"] == "{A {braced} title}", "a brace-protected title comes back whole")
    check(ents[0][2]["doi"] == "10.1/x", "and a later field is still found after it")
    check("{clause}" in ents[0][2]["abstract"], "braces inside an abstract do not end the field")

    # `norm_title` and the pairing itself (`Row`, `match`, and the two row
    # builders) were removed on 2026-11-13 with the one-time migration they
    # served. Their result is durable in `.mirror/citekeys.json` and the
    # backend they paired against is gone, so the code went rather than
    # staying as a path nobody can exercise. `norm_doi`, `parse_bib` and
    # `year_of` stay: they are read by live callers.

    print("\nbibtex")
    mm.write_bibtex(DOCS, keymap, out, include_abstract=True, backend="zotero")
    bib = (out / "library.bib").read_text(encoding="utf-8")
    # Captured HERE rather than read off `bib` at the end, so the closing
    # sample cannot depend on a name staying unshadowed for 3,400 lines.
    sample_entry = bib.split("@")[1][:600] if "@" in bib else ""
    check("@article{Muller2020Yield," in bib, "journal -> @article")
    check("@incollection{Bird2021Transport," in bib, "book_section -> @incollection")
    check("@phdthesis" in bib and "school" in bib, "thesis -> @phdthesis with school")
    check(r"\&" in bib and r"\%" in bib and r"\_" in bib and r"\$" in bib and r"\#" in bib,
          "TeX specials escaped")
    check("{1234--1245}" in bib, "page range converted to --")
    check("Müller, Jörg and Smith, A. B." in bib, "author list formatted")
    check(bib.count("\n@") == len(DOCS), "one entry per document")

    print("\nthe venue survives every entry type (ROADMAP 7)")

    def entry(**kw):
        d = {"id": "x", "title": "T", "authors": [{"last_name": "Doe"}], "year": 2000}
        d.update(kw)
        return mm.bib_entry(d, "Doe2000T", include_abstract=False)

    # The types that already had a home for it keep using it, and gain no note.
    e = entry(type="journal", source="AIChE Journal")
    check("journal   = {AIChE Journal}" in e or "journal = {AIChE Journal}" in e,
          "an article still puts source in journal")
    check("note" not in e, "and gains no note, so 2,660 bibliographies do not change")
    e = entry(type="book_section", source="Transport Phenomena")
    check("booktitle" in e and "note" not in e, "a book section still uses booktitle")

    # The four that dropped it on the floor. 66 records here, 28 of them holding
    # volume/pages/DOI and no venue at all -- complete-looking and uncitable.
    # NB: not `bib` as the loop name -- this script is flat, and `bib` holds the
    # generated BibTeX that later checks read.
    for kind, bibtype in (("report", "techreport"), ("patent", "misc"),
                          ("web_page", "misc"), ("book", "book")):
        e = entry(type=kind, source="NRL Memorandum Report 6848 (DTIC ADA239276)")
        check(f"@{bibtype}{{" in e and "NRL Memorandum Report 6848 (DTIC ADA239276)" in e,
              f"a {kind} keeps its venue, in note ({bibtype})")

    # This is the case <out>/CLAUDE.md's grey-literature procedure creates: the
    # accession number is put in `source` because no identifier field exists.
    e = entry(type="report", source="DTIC ADA239276", volume="12", pages="1-9")
    check("note" in e and "DTIC ADA239276" in e,
          "an accession number filed per the documented procedure reaches the .bib")

    # A thesis must not claim a doctorate the source never stated.
    e = entry(type="thesis", institution="Johannes Gutenberg University")
    check("@phdthesis{" in e, "a thesis is still @phdthesis, which is what styles know")
    check("type" in e and "{Thesis}" in e,
          "but carries type = {Thesis}, so no style prints a degree nobody recorded")
    check("school" in e, "and institution still lands in school")

    # Both notes coexist rather than one overwriting the other.
    e = mm.bib_entry({"id": "d9", "type": "generic", "source": "Some venue"},
                     "Anonnd", include_abstract=False)
    check("Some venue" in e and "Untitled record" in e,
          "an untitled record with a venue reports both, not whichever was added last")

    # No source, no note: the fix must not add an empty field to every entry.
    e = entry(type="report")
    check("note" not in e, "a record with no source gains nothing")
    e = entry(type="report", source="")
    check("note" not in e, "and neither does one whose source is empty")

    print("\nunicode punctuation (non-UTF-8 LaTeX safety)")
    check(mm.tex_escape("Jean\u2010Pierre") == "Jean-Pierre", "U+2010 hyphen -> ASCII hyphen")
    check(mm.tex_escape("Jean\u2011Pierre") == "Jean-Pierre", "U+2011 non-breaking hyphen -> ASCII")
    check(mm.tex_escape("a \u2013 b") == "a -- b", "en dash -> --")
    check(mm.tex_escape("a \u2014 b") == "a --- b", "em dash -> ---")
    check(mm.tex_escape("\u201cq\u201d") == "``q''", "curly double quotes -> TeX quotes")
    check(mm.tex_escape("\u2018q\u2019") == "`q'", "curly single quotes -> TeX quotes")
    check(mm.tex_escape("a\u00a0b") == "a b", "non-breaking space -> ordinary space")
    check(mm.tex_escape("a\u200bb") == "ab", "zero-width space dropped")
    check(mm.tex_escape("50\u00b0C") == r"50\textdegree{}C", "degree sign -> \\textdegree")
    check(mm.tex_escape("\u00b1 2") == "$\\pm$ 2", "plus-minus -> math mode")
    # the replacement must not be escaped a second time
    check("textbackslash" not in mm.tex_escape("50\u00b0C"), "LaTeX replacement not re-escaped")
    # accented letters are legitimate UTF-8 and must survive untouched
    check(mm.tex_escape("M\u00fcller, J\u00f6rg") == "M\u00fcller, J\u00f6rg", "accents left alone")
    # TeX specials still escaped alongside the new rules
    check(mm.tex_escape("50% \u2013 a_b") == r"50\% -- a\_b", "specials still escaped")

    check(mm.format_pages("1441\u20131452") == "1441--1452", "en dash page range -> --")
    check(mm.format_pages("1441-1452") == "1441--1452", "hyphen page range -> --")
    check(mm.format_pages("1441--1452") == "1441--1452", "already-correct page range unchanged")

    d8 = bib[bib.index("@article{Pascault2024"):]
    d8 = d8[:d8.index("\n@")] if "\n@" in d8 else d8
    check("Jean-Pierre" in d8, "U+2010 gone from the author field in library.bib")
    check("{1441--1452}" in d8, "en dash page range fixed in library.bib")
    check(not any(ord(c) > 127 for c in d8), f"entry is pure ASCII -> {[c for c in d8 if ord(c) > 127]}")
    check("title    = {{Yield" in bib, "title double-braced for case protection")
    check("author = {{NIST}}" in bib, "corporate author double-braced")
    check(bib.count("institution") == 0, "thesis uses school, not institution")
    check("Untitled record" in bib and "key  = {AnonndUntitled}" in bib,
          "degenerate record still yields a sortable, traceable entry")

    print("\nbibtex round-trip (real bibtex binary)")
    tex = tmp / "t.tex"
    cites = ",".join(keymap[mm.qualify(d["id"], backend="zotero")] for d in DOCS)
    tex.write_text(
        "\\documentclass{article}\\usepackage[utf8]{inputenc}\\begin{document}\n"
        f"\\nocite{{{cites}}}\n\\bibliographystyle{{plain}}\\bibliography{{library}}\n"
        "\\end{document}\n", encoding="utf-8")
    shutil.copy(out / "library.bib", tmp / "library.bib")
    subprocess.run(["pdflatex", "-interaction=nonstopmode", "t.tex"], cwd=tmp, capture_output=True)
    r = subprocess.run(["bibtex", "t"], cwd=tmp, capture_output=True, text=True)
    blg = (tmp / "t.blg").read_text(errors="replace")
    check("error message" not in blg.lower() and "I was expecting" not in blg,
          "bibtex parses library.bib without errors")
    warns = [l for l in blg.splitlines() if l.startswith("Warning--")]
    print("    bibtex warnings:", len(warns))
    for w in warns[:6]:
        print("     ", w)
    bbl = (tmp / "t.bbl").read_text(errors="replace")
    check(bbl.count("\\bibitem") == len(DOCS), f"all {len(DOCS)} entries resolved ({bbl.count(chr(92)+'bibitem')} found)")

    print("\nindex, folders, annotations")
    ann_by_doc = {}
    for a in ANNOTATIONS:
        ann_by_doc.setdefault(a["document_id"], []).append(a)
    mm.write_index(DOCS, keymap, FILES_BY_DOC, ann_by_doc, out, backend="zotero")
    idx = (out / "index.md").read_text(encoding="utf-8")
    check(idx.count("\n|") == len(DOCS) + 2, "index has a row per reference")
    check("10.1002/aic.16789" in idx, "doi in index")

    mm.write_folders(FOLDERS, FOLDER_DOCS, keymap, out, backend="zotero")
    folders = json.loads((out / "folders.json").read_text())
    check(folders["Substack"] == ["Bird2021Transport", "Muller2020Yield"], "folder maps to sorted keys")
    check("Substack/week 3" in folders, "nested folder path built")

    md = mm.annotation_markdown(DOCS[0], keymap[mm.qualify("d1", backend="zotero")], ANNOTATIONS)
    check(md.index("p. 2") < md.index("p. 3"), "annotations sorted by page")
    check("> conversion plateaus" in md, "highlight text quoted")
    check("*(highlight, p. 2)*" in md, "textless highlight still recorded")
    check("Jörg Müller" in md, "author names in annotation header")

    print("\ntext extraction")
    import pymupdf
    doc = pymupdf.open()
    p1 = doc.new_page()
    p1.insert_text((72, 100), "Packed bed reactors show high cataly-")
    p1.insert_text((72, 115), "sis efficiency under steady flow.")
    p1.insert_textbox(pymupdf.Rect(72, 140, 400, 700),
                      ("Conversion increased with temperature across the range "
                       "studied here, and selectivity fell. " * 6), fontsize=9)
    p2 = doc.new_page()
    p2.insert_textbox(pymupdf.Rect(72, 90, 400, 700),
                      ("The second page discusses transport limitations in "
                       "detail and at some length. " * 8), fontsize=9)
    pdf_bytes = doc.tobytes()
    doc.close()

    body, pages, chars, content, _pf, note, _sym, _col, _dr, _ab, _rot = \
        mm.extract_pdf_text(pdf_bytes)
    check(pages == 2, f"page count read ({pages})")
    check("<!-- p. 1 -->" in body and "<!-- p. 2 -->" in body, "page markers emitted")
    check("catalysis efficiency" in body, "hyphenation across a line break repaired")
    check(chars > 500, f"substantive text extracted ({chars} chars)")

    scan = pymupdf.open()
    scan.new_page()  # a page with no text layer, as a scan would be
    empty_body, empty_pages, empty_chars, empty_content, _pf2, _, _, _, _, _ab, _rot = \
        mm.extract_pdf_text(scan.tobytes())
    scan.close()
    check(empty_chars < mm.MIN_CHARS_PER_PAGE * max(empty_pages, 1),
          f"textless page falls under the scan threshold ({empty_chars} chars)")

    # A scan whose only text is a stamp repeated on every page. Real case: a
    # ProQuest copy of Lin & Rye 2006 carried exactly 103 characters on each of
    # 29 pages, above MIN_CHARS_PER_PAGE, so the raw count called it readable.
    stamp = ("Reproduced with permission of the copyright owner.  "
             "Further reproduction prohibited without permission.")
    stamped = pymupdf.open()
    for _ in range(29):
        page = stamped.new_page()
        page.insert_text((72, 72), stamp, fontsize=9)
    st_body, st_pages, st_chars, st_content, st_frac, _, _, _, _, _ab, _rot = \
        mm.extract_pdf_text(stamped.tobytes())
    stamped.close()
    check(st_chars >= mm.MIN_CHARS_PER_PAGE * st_pages,
          f"stamped scan clears the raw threshold, as the real one did ({st_chars})")
    check(st_content == 0, f"stamp is recognized as boilerplate, not content ({st_content})")

    # The same logic must not strip a real paper down: a running head repeats on
    # every page too, and removing it should leave the body untouched.
    real = pymupdf.open()
    for n in range(6):
        page = real.new_page()
        page.insert_text((72, 50), "J. Chem. Phys. 152, 044105 (2020)", fontsize=8)
        page.insert_textbox(pymupdf.Rect(72, 90, 420, 700),
                            (f"Section {n} discusses the integrator in detail. " * 12),
                            fontsize=9)
    r_body, r_pages, r_chars, r_content, r_frac, _, _, _, _, _ab, _rot = \
        mm.extract_pdf_text(real.tobytes())
    real.close()
    check(r_content > mm.MIN_CHARS_PER_PAGE * r_pages,
          f"paper with a running head stays readable ({r_content} content chars)")
    check(r_content < r_chars, "the running head itself was discounted")

    check(note == "", "a clean paper carries no garble note")

    # A broken font encoding reads as punctuation soup of normal length. Real
    # case: Allington et al. 2001 came out 2-14% alphanumeric on every page with
    # PyMuPDF while pdftotext read 87-97%, and the length checks passed it.
    soup = ",     , , ,   ,       ?@ ,    , ,      ,    :D;  , 4   . " * 30
    check(mm.page_is_garbled(soup), "punctuation soup is judged garbled")
    check(not mm.page_is_garbled("Conversion rose with temperature. " * 20),
          "prose is not judged garbled")
    check(not mm.page_is_garbled(("0.92 244 +/- 2 | 0.80 168 +/- 1 | " * 20)),
          "a numeric table is not judged garbled")
    check(not mm.page_is_garbled("シアネート硬化エポキシ樹脂の熱機械特性に関する実験的評価。" * 10),
          "Japanese text is not judged garbled")
    check(not mm.page_is_garbled(", ; :"), "a short page is not judged at all")

    # Exercise the repair path without depending on a real broken font: swap in
    # an extractor seam. The page the "PDF library" garbles comes back from the
    # fallback; the page nobody can read is dropped, marker and all.
    orig_get = pymupdf.Page.get_text
    def soup_page_two(self, *a, **k):
        # Only the "text" call is garbled. The seam has to answer "dict" for
        # real, because `page_lines` asks for the page's geometry and a stub
        # that returns a string to every question is not a page.
        want = a[0] if a else k.get("option", "text")
        if self.number == 1 and want == "text":
            return soup
        return orig_get(self, *a, **k)
    pymupdf.Page.get_text = soup_page_two
    try:
        good = "The fallback read this page properly and at length. " * 10
        b1, p1, c1, k1, _f1, n1, _s1, _c1, _d1, _a1, _rot = mm.extract_pdf_text(
            pdf_bytes, fallback=lambda d: ["", good])
        check("fallback read this page" in b1 and ",   , ," not in b1,
              "a garbled page is replaced by the fallback's reading")
        check("re-read with pdftotext" in n1, f"repair is noted ({n1!r})")
        b2, p2, c2, k2, _f2, n2, _s2, _c2, _d2, _a2, _rot = mm.extract_pdf_text(
            pdf_bytes, fallback=lambda d: None)
        check("<!-- p. 2 -->" not in b2 and "<!-- p. 1 -->" in b2,
              "an unrepairable garbled page is dropped, marker and all")
        check("dropped" in n2, f"drop is noted ({n2!r})")
        b3, *_, n3, _s3, _c3, _d3, _a3, _r3 = mm.extract_pdf_text(pdf_bytes,
                                                      fallback=lambda d: ["", soup])
        check("<!-- p. 2 -->" not in b3 and "dropped" in n3,
              "a fallback that is garbled too does not rescue the page")
    finally:
        pymupdf.Page.get_text = orig_get

    print("\nTwo columns read line by line, and the page put back in order")
    # library, 2026-12-19: text/WILK1996Glycoprotein.md welds the two typeset
    # columns together line by line -- "...measured in a single" + "mutations
    # have clearly demonstrated..." -- so not one sentence in the file can be
    # quoted, and it reads as plausible prose. The garble gate cannot see it
    # BY CONSTRUCTION: the page is 100% letters and the order is what is wrong.

    def row(x0, y, text, width=200.0):
        return ((x0, y, x0 + width, y + 10.0), text)

    LEFT = ["Packed bed reactors show high conversion when the",
            "feed is preheated, and the selectivity falls away",
            "above six hundred kelvin in every run we recorded,",
            "and a second effect appears once the bed is diluted",
            "with inert spheres, as the next section reports. A",
            "hot spot moves toward the outlet as that happens,",
            "which the one dimensional model does not capture."]
    RIGHT = ["Transport limitations dominate the behavior of the",
             "bed at the highest flow rates examined here, and the",
             "measured profiles agree with the one dimensional",
             "model to within the scatter of the thermocouples",
             "placed along the axis of the tube during each run.",
             "No further correction was applied to the values as",
             "they are reported in the table of the next section."]
    inorder = ([row(60, 100 + 14 * i, t) for i, t in enumerate(LEFT)]
               + [row(320, 100 + 14 * i, t) for i, t in enumerate(RIGHT)])
    mixed = [ln for pair in zip(inorder[:len(LEFT)], inorder[len(LEFT):])
             for ln in pair]

    check(mm.side_by_side_rate(inorder)[0] == 0.0,
          "a two-column page read a column at a time scores zero")
    check(mm.side_by_side_rate(mixed)[0] >= mm.COLUMN_INTERLEAVE_RATE,
          f"and read line by line it scores {mm.side_by_side_rate(mixed)[0]:.2f}")
    check(mm.interleaved(mixed) and not mm.interleaved(inorder),
          "which is the gate, both directions")

    # THE FALSE POSITIVE THE THRESHOLD IS NOT PROTECTING AGAINST. Table cells
    # and axis labels sit side by side and are emitted side by side, correctly.
    # Counting them took the gate's false-positive rate over 1,052 cached pages
    # from 40% to zero; the prose-length filter is what removes them, so a
    # table must be judged on no pairs at all rather than on a low rate.
    table = [ln for i in range(8)
             for ln in (row(60, 100 + 14 * i, f"sample {i}", 40.0),
                        row(320, 100 + 14 * i, f"{i}.84 +/- 0.0{i}", 40.0))]
    rate, judged = mm.side_by_side_rate(table)
    check(judged == 0 and not mm.interleaved(table),
          f"a two-column TABLE is judged on no pairs, not on a rate ({judged})")

    # The repair.
    fixed = mm.recut_columns(mixed, 0.0, 612.0)
    check(fixed is not None, "an interleaved page is re-cut")
    check(sorted(t for _, t in fixed) == sorted(t for _, t in mixed),
          "every line goes out exactly once -- none lost, none duplicated")
    check([t for _, t in fixed] == LEFT + RIGHT,
          "left column whole, then right, each top to bottom")
    check(mm.side_by_side_rate(fixed)[0] == 0.0,
          "and the re-cut page scores zero on the test that condemned it")
    check(mm.recut_columns(inorder, 0.0, 612.0) is None,
          "a page that reads correctly is left ALONE, not re-rendered")

    # A line crossing the gutter is a band boundary, not a column member. The
    # text under a full-width figure caption does not continue the column
    # above it, so pulling it up would weld two unrelated paragraphs -- the
    # defect this whole section is about, reintroduced by the repair.
    banded = ([row(60, 100, LEFT[0]), row(320, 100, RIGHT[0]),
               row(60, 114, LEFT[1]), row(320, 114, RIGHT[1])]
              + [row(60, 140, "Figure 3. Conversion against bed temperature "
                              "for each of the dilution ratios studied.", 480.0)]
              + [row(60, 170, LEFT[2]), row(320, 170, RIGHT[2]),
                 row(60, 184, LEFT[3]), row(320, 184, RIGHT[3])])
    # `column_order` directly: band handling is its job, and the gate in
    # `recut_columns` needs more prose pairs than a fixture this size has.
    banded_out = [t for _, t in mm.column_order(banded, 306.0)]
    check(banded_out[:4] == [LEFT[0], LEFT[1], RIGHT[0], RIGHT[1]],
          "the band above the caption is re-cut within itself")
    check(banded_out[4].startswith("Figure 3."),
          "the full-width line stays where it is")
    check(banded_out[5:] == [LEFT[2], LEFT[3], RIGHT[2], RIGHT[3]],
          "and nothing from below the caption is pulled above it")

    # A repair that does not repair is not applied. Three columns share no one
    # gutter, so whichever is chosen leaves the other two interleaved -- and
    # the function must return None rather than a differently wrong order.
    thirds = [ln for i in range(6)
              for ln in (row(40, 100 + 14 * i, LEFT[i % len(LEFT)], 150.0),
                         row(220, 100 + 14 * i, RIGHT[i % len(RIGHT)], 150.0),
                         row(400, 100 + 14 * i, LEFT[(i + 2) % len(LEFT)], 150.0))]
    check(mm.interleaved(thirds), "a three-column page trips the gate")
    check(mm.recut_columns(thirds, 0.0, 612.0) is None,
          "and is refused rather than shuffled into another wrong order")

    # End to end, on a PDF whose content stream really does alternate.
    col = pymupdf.open()
    cp = col.new_page()
    cp.insert_text((60, 80), "Table 2 Conversion and selectivity by dilution",
                   fontsize=9)
    for i in range(len(LEFT)):
        cp.insert_text((60, 110 + 14 * i), LEFT[i], fontsize=9)
        cp.insert_text((320, 110 + 14 * i), RIGHT[i], fontsize=9)
    col_bytes = col.tobytes(); col.close()
    cbody, _cp, _cc, _ck, _cf, _cn, _cs, ccols, _cd, _ab, _rot = \
        mm.extract_pdf_text(col_bytes)
    check("feed is preheated" in cbody and "Transport limitations" in cbody,
          "the interleaved PDF still carries all its text")
    check(cbody.index("as the next section reports")
          < cbody.index("Transport limitations"),
          "and the left column is now whole before the right one begins")
    check(ccols == (1, 0), f"the run reports one page re-cut ({ccols})")
    plain_cols = mm.extract_pdf_text(pdf_bytes)[7]
    check(plain_cols == (0, 0),
          "an ordinary PDF reports nothing, so the line stays off its extract")

    # A page can be re-cut and then REPLACED, because the symbol-font path
    # swaps in pdftotext's reading of the whole page. The re-cut text is then
    # not what shipped, so the run must not claim it: three Cell Press papers
    # in the cache reported eleven, nine and seven re-cut pages apiece whose
    # bodies had not moved a byte.
    both = pymupdf.open()
    bp = both.new_page()
    bp.insert_text((60, 80), "Table 2 Conversion and selectivity by dilution",
                   fontsize=9)
    for i in range(len(LEFT)):
        bp.insert_text((60, 110 + 14 * i), LEFT[i], fontsize=9)
        bp.insert_text((320, 110 + 14 * i), RIGHT[i], fontsize=9)
    bp.insert_text((60, 240), "the \x01-carboxylate of the mutant", fontsize=9)
    both_bytes = both.tobytes(); both.close()
    bcols = mm.extract_pdf_text(
        both_bytes,
        fallback=lambda d: ["pdftotext read this \u2424-page instead"])[7]
    check(bcols == (0, 0),
          f"a re-cut page the symbol path then overwrote is not reported ({bcols})")
    # And the converse, which 0.61.0 made reachable: a re-read that recovers
    # nothing does not overwrite the page, so the re-cut is what shipped and
    # the run DOES get to report it. The two halves have to be asserted
    # together -- an overwrite rule that always suppresses is the same bug in
    # the other direction.
    kcols = mm.extract_pdf_text(
        both_bytes, fallback=lambda d: ["pdftotext read this page instead"])[7]
    check(kcols == (1, 0),
          f"and one the symbol path declined to overwrite still is ({kcols})")

    # The front matter, and which half of it earns a banner.
    d_recut = mm.text_document(DOCS[0], "K", "body", 1, 4, columns=(3, 0))
    d_split = mm.text_document(DOCS[0], "K", "body", 1, 4, columns=(1, 2))
    d_none = mm.text_document(DOCS[0], "K", "body", 1, 4)
    check("columns: 3 page(s) re-cut into column order" in d_recut,
          "a re-cut extract says so in its front matter")
    check("columns:" not in d_none,
          "and an extract with nothing to report has no line -- absent means "
          "NOT ASSESSED, as for symbols:")
    check("NOT repaired" in d_split and "interleave two typeset columns" in d_split,
          "an UNREPAIRED page earns the banner as well as the line")
    check("interleave two typeset columns" not in d_recut,
          "a successfully re-cut one does not -- a warning that fires when "
          "nothing is wrong is the minted-key alarm again")
    check("2 pages of this file" in d_split,
          "the banner says how many pages it is about")

    print("\nSymbol-font Greek is recovered, not silently deleted")
    # library, 2026-12-17: text/Bellais2006Aslfm.md read "ligated the
    # -carboxylate of D-Asp to the -amino group" -- grammatical, quotable, and
    # missing the two letters that ARE the answer. ocr: false, no marker.
    # PyMuPDF returns \x01/\x02 for a Symbol font it cannot map and
    # strip_control deletes them.

    # The pure function, both directions.
    got, n, left = mm.recover_symbol_text("the ␤-carboxylate and ⑀-amino")
    check(got == "the β-carboxylate and ε-amino" and n == 2 and left == [],
          "the four corroborated codepoints become Greek")
    real = "an α-helix packed against a β-sheet, μ = 0.5"
    check(mm.recover_symbol_text(real) == (real, 0, []),
          "and text that already holds real Greek is returned byte-identical")
    _g, _n, left2 = mm.recover_symbol_text("␤-sheet and ␮-mol")
    check(left2 == ["U+242E"],
          "an unidentified codepoint is REPORTED, never guessed at or deleted")

    # End to end, with the pdftotext reading injected the way the garble tests
    # do. The PDF carries the raw control characters PyMuPDF actually emits.
    sym = pymupdf.open()
    sym.new_page().insert_text((72, 100),
                               "ligated the \x01-carboxylate and the \x02-amino group")
    sym_bytes = sym.tobytes(); sym.close()
    tt_good = ["ligated the ␤-carboxylate and the ⑀-amino group"]
    sb, _sp, _sc, _sk, _sf, snote, ssym, _sco, _sdr, _sab, _rot = mm.extract_pdf_text(
        sym_bytes, fallback=lambda d: tt_good)
    check("β-carboxylate" in sb and "ε-amino" in sb,
          "a Symbol-font page is re-read and its Greek restored end to end")
    check("Symbol-font letter(s) recovered" in snote, f"and noted ({snote!r})")
    check(ssym == "", "with no symbols: line when everything was identified")

    tt_left = ["ligated the ␤-carboxylate and the ␮-amino group"]
    *_r, lsym, _lco, _ldr, _lab, _lro = mm.extract_pdf_text(sym_bytes,
                                                fallback=lambda d: tt_left)
    check(lsym == "1 unidentified (U+242E)",
          f"a leftover codepoint is named in the front-matter value ({lsym!r})")

    *_r2, nsym, _nco, ndr, _nab, _nro = mm.extract_pdf_text(
        sym_bytes, fallback=lambda d: None)
    check("dropped" in nsym and "no second reader available" in nsym,
          f"and with no pdftotext the loss is STATED rather than silent ({nsym!r})")
    check(ndr == 2,
          f"the dropped count travels as a NUMBER beside the prose ({ndr!r})")

    print("\nA re-read page is adopted only when it is better than the one it replaces")
    # library, 2026-12-21: Pinto2019Structural page 9 shipped a pdftotext
    # splice -- "a lipid composition analogous \u20acgger et al., 2006) revealed a
    # 25 to that of the viral envelope (Bru tilted orientation" -- on a page
    # PyMuPDF had read correctly, in exchange for nothing, because pdftotext
    # deletes the same unmappable characters PyMuPDF does. Measured over 864
    # symbol pages in the cache, 771 recover nothing and every one of them
    # came back with its word sequence changed.
    check(mm.unmapped_share("ordinary prose, 18 degrees") == 0.0,
          "a page with no control character has nothing unmapped")
    check(mm.unmapped_share("tilt angles of 18\x03 \u00b1 5\x03") > 0
          and mm.unmapped_share("tilt angles of 18\x03 \u00b1 5\x03")
          < mm.SYMBOL_PAGE_UNREADABLE,
          "a sound page with a few Symbol glyphs is far below the threshold")
    check(mm.unmapped_share("\x01\x01\x01A\x01\x01\x01B\x01\x01")
          >= mm.SYMBOL_PAGE_UNREADABLE,
          "and a page whose encoding is broken is far above it")
    # Whitespace is excluded from both halves, but a control character Python
    # CALLS whitespace arrived in place of a glyph and still counts as unmapped.
    check(mm.unmapped_share("\x0b\x0b\x0bAB") > 0,
          "a VT is unmapped, not a space, however isspace() reads it")

    # THE PINTO SHAPE. PyMuPDF reads the page; pdftotext reads it differently
    # and recovers nothing. The page must not move.
    deg = pymupdf.open()
    deg.new_page().insert_text((72, 100),
                               "average tilt angles of 18\x03 and 5\x03 overall")
    deg_bytes = deg.tobytes(); deg.close()
    spliced = ["angles of 18 and 5 average tilt overall"]     # pdftotext's order
    dbody, *_dr, dsym, _dco, ddr, _dab, _dro = mm.extract_pdf_text(
        deg_bytes, fallback=lambda d: spliced)
    check("average tilt angles of 18 and 5 overall" in dbody,
          "PyMuPDF's reading stands when the re-read recovers nothing")
    check("angles of 18 and 5 average tilt" not in dbody,
          "so a splice present only in pdftotext's reading never enters the body")
    check(ddr == 2 and "unidentified by either reader" in dsym,
          f"and the characters it could not map are COUNTED, not silent ({dsym!r})")

    # The other population, measured in the same census and the reason the
    # gate is not simply "did it recover a letter": where the encoding is
    # broken, pdftotext reads the paper and PyMuPDF reads a fraction of it.
    # Allington2001New page 1 is 207 words against pdftotext's 582.
    broke = pymupdf.open()
    broke.new_page().insert_text((72, 100), "\x01\x01\x01\x01\x01\x01\x01\x01A\x01\x01")
    broke_bytes = broke.tobytes(); broke.close()
    real = ["the real text of this page, which PyMuPDF could not read at all"]
    bbody, *_br, bsym, _bco, bdr, _bab, _bro = mm.extract_pdf_text(
        broke_bytes, fallback=lambda d: real)
    check("the real text of this page" in bbody,
          "an UNREADABLE page is still replaced, though nothing was recovered")
    check(bdr == 0, "and nothing is reported dropped, because nothing shipped lost")

    # The three symbols: clauses are clauses, not a choice. They were an
    # if/elif, which can only be right while a document has one kind of
    # symbol page.
    two = pymupdf.open()
    two.new_page().insert_text((72, 100),
                               "ligated the \x01-carboxylate and the \x02-amino group")
    two.new_page().insert_text((72, 100),
                               "average tilt angles of 18\x03 and 5\x03 overall")
    two_bytes = two.tobytes(); two.close()
    both = mm.extract_pdf_text(
        two_bytes,
        fallback=lambda d: ["ligated the \u2424-carboxylate and the \u242e-amino group",
                            "angles of 18 and 5 average tilt overall"])[6]
    check("unidentified" in both and "unidentified by either reader" in both,
          f"a document with both kinds of page reports both ({both!r})")

    # The control direction: an ordinary page must not reach pdftotext at all.
    asked = []
    plain_body, *_pr, plain_sym, _pco, _pdr, _pab, _pro = mm.extract_pdf_text(
        pdf_bytes, fallback=lambda d: (asked.append(1), ["", ""])[1])
    check(plain_sym == "" and not asked,
          "a page with no control character is never re-read, and gets no line")

    # The front-matter line is written ONLY on bad news. An always-present
    # `symbols: ok` would be a claim about the 2,876 extracts nobody re-read.
    d_sym = mm.text_document(DOCS[0], "K", "body", 1, 4, symbols="2 unidentified (U+242E)")
    d_clean = mm.text_document(DOCS[0], "K", "body", 1, 4)
    check("symbols: 2 unidentified (U+242E)" in d_sym, "the line appears when something was lost")
    check("symbols:" not in d_clean,
          "and is absent otherwise -- absent means NOT ASSESSED, never 'nothing was lost'")

    # ...and from 0.61.0 it carries a BANNER as well, because a deleted
    # character is the quietest of the three hazards, not the mildest.
    # library, 2026-12-21: Pinto2019Structural renders `18 degree-sign +/- 5
    # degree-sign` and extracts `18 +/- 5 ,` -- a value that lost its unit,
    # reads as English and quotes cleanly as a different quantity.
    d_drop = mm.text_document(DOCS[0], "Pinto2019Structural", "body", 1, 4,
                              symbols="7 character(s) dropped", dropped=7)
    check("could not be read and were removed" in d_drop,
          "a dropped character earns a banner, not just a front-matter line")
    check("get_pdf.py Pinto2019Structural" in d_drop,
          "which names the command that renders the page")
    check("1 character in this file" in
          mm.dropped_banner("K", 1, "zotero", "panacea"),
          "and one dropped character is singular")
    check("could not be read" not in d_clean,
          "a clean extract gets no such banner")
    # Not for an OCR extract: --ocr throws the text layer away, so a count of
    # what the text layer lost describes characters no reader of this file
    # could find.
    d_ocr = mm.text_document(DOCS[0], "K", "body", 1, 4, ocr=True,
                             symbols="7 character(s) dropped", dropped=7)
    check("could not be read and were removed" not in d_ocr
          and "symbols:" not in d_ocr,
          "and an OCR extract gets neither, because neither describes its body")
    # The three stack. They are different hazards with different remedies,
    # unlike the OCR pair where one states the other's case in the stronger
    # form and printing both would contradict itself.
    d_all = mm.text_document(DOCS[0], "K", "the DGapp is \u00bc here", 1, 4,
                             symbols="2 character(s) dropped", dropped=2,
                             columns=(0, 1))
    check(("may stand for symbols" in d_all) and ("interleave two typeset" in d_all)
          and ("could not be read and were removed" in d_all),
          "all three symbol/order banners stack when all three apply")

    print("\nSymbol-font TRANSLITERATION is flagged, and nothing is substituted")
    # library, 2026-12-18: Hessa2005Recognition extracted as clean ocr:false
    # prose whose equations read `DGapp ¼ 2RTlnKapp` for ΔGapp = −RT ln Kapp.
    # pdftotext returns the same bytes, so the garbled-layer detector cannot
    # see this class by construction -- there is no second reader to disagree.

    hessa = "the results give DGapp ¼ 2RTlnKapp, for direct comparison"
    found = mm.symbol_font_suspect(hessa)
    check("look-alike" in found and "DGapp" in found,
          f"a transliterated equation is flagged by both routes ({found!r})")
    clean = "the results give \u0394Gapp = \u2212RT ln Kapp, with an \u03b1-helix"
    check(mm.symbol_font_suspect(clean) == "",
          "and a correctly encoded equation is not")

    # THE FIXTURE THAT KILLS THE OBVIOUS DETECTOR. The report proposed gating
    # on "the extract holds zero Greek", and named Moreno2006Membranotropic as
    # a should-NOT-fire case on the strength of its 18 Greek characters. Those
    # are alphas in a lipid abbreviation list, set in a different font; the
    # equations in the same file read `%ðPhospholipid mixingÞ ¼ ...`. A Greek
    # gate would go silent on an affected paper, which is the expensive
    # direction.
    moreno = ("PA, Egg L-\u03b1-phosphatidic acid; PC, Egg L-\u03b1-phosphatidyl"
              "choline. Quantified according to the equation, "
              "%\u00f0Phospholipid mixing\u00de \u00bc Ft F0 100")
    check(mm.symbol_font_suspect(moreno) != "",
          "real Greek elsewhere in the file does not excuse look-alikes")
    # The other direction of the same gate: a paper with no Greek at all is
    # not thereby suspect. Two of the report's should-NOT-fire fixtures --
    # Pietschmann2000Evolutionarily, Denesvre1995Influence -- are exactly this.
    check(mm.symbol_font_suspect("The virus was grown in Huh-7 cells.") == "",
          "and a paper that simply has no Greek in it is not flagged")

    # The hard case: no fraction glyph anywhere. Hessa2007Molecular has no `¼`
    # at all, so a detector that greps for that one character misses it.
    check("D-for-delta" in mm.symbol_font_suspect("where DHvap is the enthalpy"),
          "a mangled delta is caught with no look-alike character present")
    # ...and its false positives, which are stereochemistry prefixes whose
    # hyphen the line-join ate. Excluded on evidence from the file, not by a
    # list of residue names -- so BOTH directions have to be asserted, because
    # a rule that only ever excludes is a rule that could return a constant.
    check(mm.symbol_font_suspect("matched -DGlu-L-Lys and the D-Glu residue") == "",
          "a D-Glu that the file also spells with its hyphen is not a delta")
    check("DGlu" in mm.symbol_font_suspect("matched -DGlu-L-Lys in the peptide"),
          "and the same token IS flagged when the file never spells it out")
    check(mm.symbol_font_suspect("at the R&DCenter in Schenectady") == "",
          "a word joined onto R&D is not a delta either")
    check("ligature run" in mm.symbol_font_suspect("k(f) 1=cosh L \ufb03\ufb03\ufb03\ufb03\ufb03 2pif"),
          "a run of ffi ligatures -- a square-root vinculum -- is flagged")
    # A FLOOR, AND THE LINE SAYS SO. library, 2026-12-21: the whole of
    # Pinto2019Structural's evidence read `1 D-for-delta token(s)` over a file
    # that also writes `a` for 11 alphas, `q` for theta, `4` for Phi and `b`
    # for beta. Every route here keys on a character that is not ordinary
    # ASCII, so a Greek letter transliterated to a Latin one is invisible to
    # all three by construction -- the character-class blindness that the
    # column gate has too, in a different place.
    check(mm.symbol_font_suspect(hessa).endswith("a floor, not a tally"),
          "the evidence line says it is a floor, so a count cannot read as a tally")
    check(mm.symbol_font_suspect("ordinary prose about a helix") == "",
          "and a clean body gets the empty string, not a bare disclaimer")
    pinto = ("n-Octyl-b-DGlucopyranoside, the tilt angle, q, and the bending "
             "angle, 4, of the a helix")
    check("a floor" in mm.symbol_font_suspect(pinto)
          and "q" not in mm.symbol_font_suspect(pinto).split(";")[0],
          "the Pinto line reports its one token and claims nothing about the rest")
    check(mm.symbol_font_suspect("the e\ufb03cient di\ufb00usion coe\ufb03cient") == "",
          "but ordinary ligatures inside words are not")

    print("\noperators: a symbol font on ASCII slots, which stays grammatical")

    # `library`, 2026-12-22, found while reading papers. A second encoding puts
    # math operators on ordinary ASCII: `<`->`,`, `>`->`.`, `=`->`5`, `+-`->`6`,
    # `x`->`3`, and Symbol-font Greek onto Latin (`r` for rho, `l` for lambda).
    # Every one is a valid token where it lands, so `P > 0.5` extracts as
    # `P . 0.5` and reads as a finished sentence -- and every route in
    # symbol_font_suspect keys on a NON-ASCII character, so all three are blind
    # to this family by construction.
    _sheiner = ("The native contacts possessing a high probability of forming, "
                "P . 0.5, in the early stage of folding (defined by 0.7 , r , "
                "0.8) are shown in Fig. 2A. The correlation r 5 0.2 was weak.")
    check(mm.ascii_operator_suspect(_sheiner) != "",
          "the Sheinerman sentence, three substitutions in one line, is flagged")
    check("<>-for-,." in mm.ascii_operator_suspect(_sheiner),
          f"and the P-value route is named ({mm.ascii_operator_suspect(_sheiner)})")

    # **The must-NOT-flag set `library` named: 59 extracts carry a correct,
    # literal `P < 0.05`.** None of them trips the route at any gate, because
    # the substituted form and the real one are different characters -- which
    # is the whole reason this route is the safe one.
    _lit = ("Differences were significant at P < 0.05 by Student's t-test, and "
            "the second comparison reached P < 0.001 in every replicate run.")
    check(mm.ascii_operator_suspect(_lit) == "",
          "a correct literal 'P < 0.05' is not flagged")

    # **The dominant false positive is a figure axis or a table, and the prose
    # gate is what removes it.** Ungated, the +- route fires 2,534 times in 528
    # extracts and about one in twelve is real. Both halves are asserted,
    # because a gate that only ever excludes is a gate that could return a
    # constant.
    _axis = "0 2 4 6 6 10 12 14 16 0 2 4 6 8 q [A -1] 0 1 2 3 S(q) w(q)"
    check(mm.ascii_operator_suspect(_axis) == "",
          "a figure axis tick run is not flagged, however many digits it holds")
    _real = ("The barrier heights with respect to the initial state are "
             "measured to be 23.63 6 0.50 kBT for the first pathway and "
             "19.33 6 1.60 kBT for the second, which agrees with experiment.")
    check("+--for-6" in mm.ascii_operator_suspect(_real),
          f"while the same glyph in a real sentence IS ({mm.ascii_operator_suspect(_real)})")

    # The residue the prose gate cannot reach: a label strip beside a sentence,
    # wordy enough to pass. Both were real survivors at 0.6.
    _ren = ("the saddle point located by the final point of the string. "
            "4 6 8 10 12 4 6 8 10 x y FIG. 3. The five saddle points found")
    check(mm.ascii_operator_suspect(_ren) == "",
          "a monotone integer run beside prose is suppressed as an axis")
    # **A guard that cannot be made to fire is indistinguishable from one that
    # is not wired up.** Neuter the axis suppressor and the same text must trip.
    _saved = mm.axis_run
    try:
        mm.axis_run = lambda *a, **k: False
        check(mm.ascii_operator_suspect(_ren) != "",
              "and with the suppressor neutered it fires, so the guard is wired up")
    finally:
        mm.axis_run = _saved

    # One hit is a coin flip; two or more read as real on every sample drawn.
    check(mm.ascii_operator_suspect(
        "the measured value b0 of 0.45 6 0.07 agrees with the mean-field result") == "",
          "a single gated hit is below the floor and reports nothing")

    # **The banner quotes the characters it is about, which is the trap
    # symbolsweep.py had to learn in 0.59.0 -- and here it is worse, because
    # these patterns are ordinary ASCII and cannot be spelled around.** Three
    # of the four routes DO match the banner's own examples.
    _ban = mm.ascii_operator_banner("Demo2020Thing", "4 =-for-5", "zotero", "")
    _raw_hits = sum(1 for rx in mm.OPERATOR_ROUTES.values() for _ in rx.finditer(_ban))
    check(_raw_hits >= 3,
          f"the banner's own examples match the raw routes ({_raw_hits} of them)")

    # They are rejected only because the example cluster is number-dense enough
    # to fail the prose gate -- 0.39 to 0.50 against a floor of 0.60. **That is
    # luck, not design**, and rewording the banner with more prose between the
    # examples would turn it into evidence about itself. So the guarantee that
    # matters is structural and is asserted here rather than inferred: the flag
    # is computed from the BODY, and split_generated is what removes the
    # banner. A sweep that reaches for the whole file instead will inflate its
    # count on every pass, exactly as reheader.py's second run did.
    check(mm.ascii_operator_suspect(_ban) == "",
          "the gates happen to reject them today, which is not something to rely on")
    _withban = (mm.HEADER_FENCE if hasattr(mm, "HEADER_FENCE") else "---") + "\n"
    _file = ("---\ntitle: \"Demo\"\noperators: 4 =-for-5\n---\n\n" + _ban
             + "\n\nThe protein was crystallized and the data were collected.\n")
    check(mm.ascii_operator_suspect(mm.split_generated(_file)[1]) == "",
          "a file whose only hits are in its own banner is clean once split off")

    check("No mapping is implied" in _ban,
          "the banner offers evidence and refuses a substitution table")
    check("get_pdf.py Demo2020Thing" in _ban,
          "and names the one command that settles it")

    print("\nA diacritic that became a character of its own is its own flag")
    # library, 2026-12-21, asked for this as a SEPARATE flag rather than a
    # fourth symbol_font route, and the reasoning is theirs: what it damages
    # is an author's name, so the remedy a reader needs is different -- not
    # "render the equation" but "this spelling is wrong and searching for the
    # right one will quietly fail". Keeping it separate also leaves the 559
    # already-swept symbol_font extracts internally consistent.
    names = ("simulations (Br\u20acugger et al., 2006) following Kr\u20acausslich "
             "and No\u20acel, with Schr\u20acodinger dynamics")
    got = mm.detached_accents(names)
    check(got.startswith("4 detached diacritic(s)") and "Br\u20acugger" in got,
          f"a detached diacritic is counted and its tokens named ({got!r})")
    # THE FALSE POSITIVE THAT DECIDES THE RULE. A bare euro sign is a real
    # currency amount in this library, and some extracts use it for the
    # set-membership sign. 29 extracts hold one and must stay silent;
    # adjacency to a letter is the whole test.
    check(mm.detached_accents("the reagent cost \u20ac50, and n \u20ac S for all n") == "",
          "a euro sign with space around it is money or set membership, not an accent")
    check(mm.detached_accents("Molecular dynamics of the membrane") == "",
          "and a body with no such glyph says nothing at all")
    # It sits BEFORE its letter in Br€ugger and AFTER it in Ru€egg -- even one
    # publisher is inconsistent about which, which is why nothing is
    # substituted and why both directions have to be caught.
    check(mm.detached_accents("Gros & Ru\u20acegg, 1987") != "",
          "the glyph is caught on the other side of its letter too")

    acc = mm.text_document(DOCS[0], "Pinto2019Structural", names, 5, 400)
    check("accents: 4 detached diacritic(s)" in acc,
          "the front matter carries it under its own key")
    check("symbol_font:" not in acc,
          "and NOT under symbol_font:, which is a different hazard")
    check("Accented letters in this file are split in two" in acc
          and "citemap.py" in acc,
          "the banner names the consequence: a search for the right spelling fails")
    d_ocr_acc = mm.text_document(DOCS[0], "K", names, 5, 400, ocr=True)
    check("accents:" not in d_ocr_acc,
          "an OCR extract is not assessed -- a stray euro there is a misread glyph")

    # In the file. The flag is its own key: `symbols:` is what the extraction
    # RUN could not map, this is what is visibly wrong with the BODY, and a
    # re-extraction can clear the first and never the second.
    sus = mm.text_document(DOCS[0], "Hessa2005Recognition", hessa, 5, 31170)
    check("symbol_font: " in sus and "look-alike" in sus,
          "the front matter carries the evidence, not a bare verdict")
    check("may stand for symbols rather than for themselves" in sus,
          "and the body carries a banner saying what that means for quoting")
    check("get_pdf.py Hessa2005Recognition" in sus,
          "which names the command that renders the page")
    ok_doc = mm.text_document(DOCS[0], "Hessa2005Recognition", clean, 5, 31170)
    check("symbol_font:" not in ok_doc and "may stand for symbols" not in ok_doc,
          "and neither appears on an extract with nothing wrong with it")

    # NOT on an OCR extract, where a look-alike is a misread glyph and not a
    # font encoding -- the banner would be asserting a cause it had not tested.
    ocr_sus = mm.text_document(DOCS[0], "K", hessa, 5, 31170, ocr=True)
    check("symbol_font:" not in ocr_sus and "may stand for symbols" not in ocr_sus,
          "an OCR extract gets no symbol_font flag")
    check("Read by OCR, not extracted" in ocr_sus,
          "and keeps the OCR banner it already had")

    # A `pdf: local` extract gets the instruction it can actually follow.
    loc = mm.text_document(DOCS[0], "K", hessa, 5, 31170, pdf="local")
    check("may stand for symbols" in loc and "held only on" in loc,
          "the symbol banner stacks with the local one")
    check(loc.index("held only on") < loc.index("may stand for symbols"),
          "after it, so the reader learns where the bytes are first")

    # Short documents are exempt: across one or two pages "repeated on most
    # pages" is meaningless, and a note should not be judged on it.
    two = ["Identical text on both pages."] * 2
    check(mm.content_chars(two) == sum(len(t) for t in two),
          "two-page document is not subjected to the repeat test")
    check(mm.content_chars([]) == 0, "no pages means no content")

    # OCR provenance must be legible in the file itself. An unmarked OCR extract
    # is indistinguishable later from the words off the page, and that confusion
    # is the whole thing text/ exists to prevent.
    ocr_md = mm.text_document(DOCS[0], "Muller2020Yield", body, pages, chars, ocr=True)
    check("ocr: true" in ocr_md, "OCR extract declares itself in the front matter")
    check("Read by OCR, not extracted" in ocr_md, "OCR extract carries a visible banner")
    check("get_pdf.py Muller2020Yield" in ocr_md,
          "banner names the command that shows the rendered page")

    md = mm.text_document(DOCS[0], "Muller2020Yield", body, pages, chars)
    check("ocr: false" in md, "an ordinary extract says so rather than staying silent")
    check("Read by OCR" not in md, "no OCR banner on a real text layer")
    check(md.startswith("---\ncitekey: Muller2020Yield"), "front matter leads the file")
    check('doi: "10.1002/aic.16789"' in md, "doi in front matter for citation")
    check("Equations and table structure do not survive" in md,
          "file warns about what extraction loses")
    check("<!-- p. 2 -->" in md, "body carried through with page markers")

    rows = [{"key": "Scan1999Old", "status": "no-text", "title": "An old scan",
             "detail": "3 characters across 12 pages"},
            {"key": "Bad2001File", "status": "failed", "title": "Broken", "detail": "boom"}]
    mm.write_extraction_report(rows, out, extracted=41)
    rep = (out / "extraction-report.md").read_text(encoding="utf-8")
    check("extracted this run: 41" in rep, "report counts extractions")
    check("Scan1999Old" in rep and "Bad2001File" in rep, "report names both failure kinds")
    check("invisible to any text search" in rep, "report says what the gap means")

    print("\nre-using PDFs already downloaded")
    h_out = tmp / "harvest"
    (h_out / "pdf").mkdir(parents=True)
    (h_out / "pdf" / "Muller2020Yield.pdf").write_bytes(pdf_bytes)

    class NoNetwork:
        def get(self, *a, **kw):
            raise AssertionError("downloaded a PDF that was already on disk")

    st = {}
    fetched, skipped, failed, rep_rows = mm.harvest_attachments(
        fetch_via(NoNetwork()), {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]},
        {mm.qualify("d1", backend="zotero"): "Muller2020Yield"}, {"d1": DOCS[0]}, h_out, st, "text", backend="zotero")
    check(fetched == 1 and failed == 0, f"local PDF extracted without a download ({fetched=}, {failed=})")
    check((h_out / "text" / "Muller2020Yield.md").exists(), "text file written")
    # These two asserted the opposite until 2026-09-29, which is how the defect
    # lasted: the test staged a PDF on disk, ran the mode the hourly timer runs,
    # and required the file to be gone afterwards. That is the erosion written
    # down as a specification. What this block is really for -- re-using a local
    # PDF instead of re-downloading it -- is still proved by NoNetwork above.
    check((h_out / "pdf" / "Muller2020Yield.pdf").exists(),
          "a re-used PDF is still there afterwards: it was not this run's to delete")
    check((h_out / "pdf").exists(),
          "and pdf/ is not removed out from under an archive")
    check(st["files"][mm.qualify("x1", backend="zotero")]["status"] == "ok", "state records the extraction")

    # An OCR'd attachment is skipped on every later refresh, because its extract
    # exists. It must still be listed under "Read by OCR" -- on 11 Sep the first
    # hourly refresh after the OCR run emptied that section for all 108 papers,
    # because the skip branch only re-listed no-text and failed entries.
    st["files"][mm.qualify("x1", backend="zotero")].update(status="ocr", detail="read by OCR", pages=2, chars=1234)
    fetched, skipped, failed, rep_rows = mm.harvest_attachments(
        fetch_via(NoNetwork()), {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]},
        {mm.qualify("d1", backend="zotero"): "Muller2020Yield"}, {"d1": DOCS[0]}, h_out, st, "text", backend="zotero")
    check(skipped == 1 and fetched == 0, "an OCR'd attachment is not re-read on a plain refresh")
    ocr_rows = [r for r in rep_rows if r["status"] == "ocr"]
    check(len(ocr_rows) == 1 and ocr_rows[0]["key"] == "Muller2020Yield",
          "a skipped OCR'd attachment stays in the report")
    check(ocr_rows and ocr_rows[0]["detail"] == "1234 characters across 2 pages",
          "its detail matches what the OCR run itself reported")
    mm.write_extraction_report(rep_rows, h_out, extracted=0)
    h_rep = (h_out / "extraction-report.md").read_text(encoding="utf-8")
    check("read by OCR: 1" in h_rep and "## Read by OCR" in h_rep,
          "report still counts and lists OCR'd papers after a refresh that read nothing")

    print("\ngenerated boilerplate is not the paper")
    import citemap as _cm

    doc0 = {"id": "d1", "title": "A Paper", "year": 2020, "source": "J",
            "authors": [{"last_name": "Muller", "first_name": "A"}],
            "identifiers": {"doi": "10/x"}}
    body0 = "<!-- p. 1 -->\n\nthe paper said this\n"
    cur = mm.text_document(doc0, "K", body0, 2, 900)
    gen, got_body = mm.split_generated(cur)
    check(got_body == body0 + "\n", "split_generated returns the extracted body")
    check("citekey: K" in gen and "*Cite as " in gen,
          "and everything this tool generated, closing sentence included")
    check("<!-- p. 1 -->" not in gen, "the page markers are the paper's, not ours")

    # The hash must not move for boilerplate. 2,857 extracts were swept on
    # 2026-12-01 to correct a frozen closing sentence, and under the old
    # definition that would have marked all 2,697 page maps stale.
    wordy = cur.replace("check the PDF itself before quoting either.",
                        "consult the rendered page first.")
    check(_cm.extract_sha(cur) == _cm.extract_sha(wordy),
          "extract_sha ignores a change to the closing sentence, as its docstring "
          "has always promised and did not do before 0.54.0")
    moved = cur.replace("the paper said this", "the paper said THAT")
    check(_cm.extract_sha(cur) != _cm.extract_sha(moved),
          "but still moves when the extracted text does, which is its whole job")

    # The 2025 wording and CRLF endings, both of which the sweep had to handle:
    # Piepenbrink2009Methods-2 was the only file carrying either.
    old_shape = ("---\ncitekey: K\ntitle: \"A Paper\"\n---\n"
                 "\n# A Paper\n\n*Extracted text. Cite as `K`; page markers below "
                 "are the PDF's own pagination.*\n" + body0)
    check(mm.split_generated(old_shape)[1] == body0,
          "the older closing form is recognized too: an inverse has to know every "
          "form its forward direction ever emitted")
    check(mm.split_generated(old_shape.replace("\n", "\r\n"))[1].replace("\r\n", "\n")
          == body0, "and CRLF files split at the same place")

    # No closing line at all: degrade to the pre-0.54.0 rule rather than to
    # hashing the whole file, or the front-matter exemption -- the OTHER promise
    # this function carries -- would quietly stop applying to those files.
    bare_a = "---\ncitekey: X\ncharacters: 9\n---\n\nthe body here"
    bare_b = "---\ncitekey: X\ntitle: corrected\ncharacters: 9\n---\n\nthe body here"
    check(mm.split_generated(bare_a)[1] == "\n\nthe body here",
          "a file with no closing line falls back to the old split, byte for byte")
    check(_cm.extract_sha(bare_a) == _cm.extract_sha(bare_b),
          "so a front-matter-only rewrite still does not move its hash")

    print("\nPDFs this machine keeps and Zotero does not")
    import get_pdf as _gp
    import zotero_source as zs
    store = tmp / "store"
    store.mkdir(parents=True)
    os.environ["OFFPRINT_PDF_STORE"] = str(store)
    check(mm.pdf_store() == store, "OFFPRINT_PDF_STORE names the store")
    check(mm.pending_store() == store / ".pending",
          "and the pending area is inside it, so a promotion is a rename")
    # The whole point of the directory. A cache is the one place these must not
    # be, because a cache is defined by being safe to delete and these files are
    # somebody's only copy of a paywalled paper.
    del os.environ["OFFPRINT_PDF_STORE"]
    default = mm.pdf_store()
    check(".cache" not in default.parts,
          f"the default store is NOT under a cache directory ({default})")
    check("offprint" in default.parts, "and it is named for the tool")
    os.environ["OFFPRINT_PDF_STORE"] = str(store)

    check(mm.store_pending_name("zotero:ABCD1234") == "zotero_ABCD1234.pdf",
          "a pending file keeps its namespace, with a filename-safe separator")

    # --- promotion: the refresh names what the digest could not --------------
    pend = mm.pending_store()
    pend.mkdir(parents=True)
    (pend / "zotero_d1.pdf").write_bytes(pdf_bytes)
    (pend / "zotero_zz9.pdf").write_bytes(pdf_bytes)
    km = {mm.qualify("d1", backend="zotero"): "Muller2020Yield"}
    promoted, probs = mm.promote_pending(store, km)
    check(promoted == ["Muller2020Yield"], "a pending digest takes the key just minted")
    check((store / "Muller2020Yield.pdf").exists(), "and lands at its final name")
    check(not (store / "zotero_d1.pdf").exists(), "and does not stay pending")
    # The empty-listing reasoning, applied to a rename: "the account did not
    # mention this record" is a sentence a broken run says too, and the file is
    # somebody's only copy.
    check((pend / "zotero_zz9.pdf").exists(),
          "a pending file whose record this run did not list is LEFT, not guessed at")
    check(any("zz9" in x for x in probs), "and is reported rather than passed over")

    # A dry run promises nothing is written, and a rename of somebody's only
    # copy of a paper is a write however reversible it looks.
    (pend / "zotero_d1.pdf").write_bytes(pdf_bytes)
    (store / "Muller2020Yield.pdf").unlink()
    dry_promoted, _ = mm.promote_pending(store, km, dry_run=True)
    check(dry_promoted == ["Muller2020Yield"], "a dry run says what it would name")
    check((pend / "zotero_d1.pdf").exists() and not (store / "Muller2020Yield.pdf").exists(),
          "and renames nothing, because a dry refresh writes nothing")
    mm.promote_pending(store, km)
    check((store / "Muller2020Yield.pdf").exists(), "the live run then does it")

    (pend / "zotero_d1.pdf").write_bytes(b"%PDF-different")
    promoted2, probs2 = mm.promote_pending(store, km)
    check(promoted2 == [], "a second file claiming a taken stem is not promoted")
    check((store / "Muller2020Yield.pdf").read_bytes() == pdf_bytes,
          "and the paper already in the store is NOT overwritten")
    check(any("already in the store" in x for x in probs2), "the collision is reported")
    (pend / "zotero_d1.pdf").unlink()

    # --- synthesis: only where Zotero has nothing ----------------------------
    rows, paths = mm.store_attachments(
        [DOCS[0]], {}, km, "zotero", store)
    check(list(rows) == ["d1"], "a record with no Zotero attachment gets a synthetic row")
    check(rows["d1"][0]["id"] == "store-d1",
          "whose id says it is held here, and does not collide with local_id()")
    check(rows["d1"][0]["filehash"] == mm.file_md5(store / "Muller2020Yield.pdf"),
          "and is hashed from the bytes, so a replaced file re-extracts")
    check(paths["store-d1"] == store / "Muller2020Yield.pdf", "the fetch path is recorded")

    rows2, _ = mm.store_attachments(
        [DOCS[0]], {"d1": [{"id": "x1"}]}, km, "zotero", store)
    check(rows2 == {},
          "a record Zotero HAS an attachment for is left to Zotero: the account's "
          "copy is the one every machine can reach")

    # --- the state key stays inside the zotero namespace, so a prune can reach it
    qualified = mm.qualify("store-d1", backend="zotero")
    check(qualified == "zotero:store-d1", "the state key is namespaced like any other")
    check(mm.local_id(qualified, "zotero") == "store-d1",
          "and local_id resolves it, which is what keeps --prune-state able to see it")
    listed_now = zs.stale_state_entries({"d1": rows["d1"]},
                                        {"files": {qualified: {"status": "ok"}}}, "zotero",
                                        store_present=True)
    check(listed_now == [],
          "while the file is in the store its state entry is NOT stale")
    # **An empty files_by_doc has two causes and they must not be tested as
    # one.** It is what a machine holding the store produces when the file has
    # genuinely been deleted, AND what every other machine produces with the
    # store perfectly intact elsewhere. This test asserted only the first for
    # the length of 0.53.0, so it passed in both readings and discriminated
    # neither, while `--prune-state` on a laptop would have deleted every
    # locally held paper's state entry and synced the result back. `library`
    # caught it. The two cases are now separated by the fact that actually
    # distinguishes them: whether THIS machine could have spoken at all.
    gone = {"files": {qualified: {"status": "ok"}}}
    listed_gone = zs.stale_state_entries({}, gone, "zotero", store_present=True)
    check(listed_gone == [qualified],
          "on the machine holding the store, a file that has left it becomes prunable "
          "-- no new sweep needed, which is the open end a local: namespace would have left")
    listed_elsewhere = zs.stale_state_entries({}, gone, "zotero", store_present=False)
    check(listed_elsewhere == [],
          "but a machine with NO store abstains rather than calling them stale: "
          "the file has not left anything, this is just not the machine holding it")
    try:
        zs.stale_state_entries({}, gone, "zotero")
        check(False, "stale_state_entries refuses to assume which machine is asking")
    except TypeError:
        # The useful default would be True, which is the PRUNING direction, so a
        # caller who forgot it would silently rebuild 0.53.0's defect. Same
        # reasoning that removed qualify()'s default in 0.52.0.
        check(True, "stale_state_entries refuses to assume which machine is asking")
    check(zs.unjudged_store_entries(gone, "zotero") == [qualified],
          "and says what it abstained from, so silence is not read as a passed check")
    # The abstention is narrow: a genuine Zotero orphan is still reported from
    # anywhere, because the account answers for those on every machine equally.
    mixed = {"files": {qualified: {"status": "ok"},
                       mm.qualify("x9", backend="zotero"): {"status": "ok"}}}
    check(zs.stale_state_entries({}, mixed, "zotero", store_present=False)
          == [mm.qualify("x9", backend="zotero")],
          "an ordinary attachment Zotero no longer lists is still caught off that machine")

    # --- end to end: the one extraction pipeline, with all its guards --------
    s_out = tmp / "storeharvest"
    s_out.mkdir(parents=True)

    class NeverTheNetwork:
        def get(self, *a, **kw):
            raise AssertionError("went to the network for a locally held PDF")

    st2 = {}
    fetched2, _, failed2, _ = mm.harvest_attachments(
        mm.store_fetch(fetch_via(NeverTheNetwork()), paths),
        {"d1": rows["d1"]}, km, {"d1": DOCS[0]}, s_out, st2, "text", backend="zotero")
    check(fetched2 == 1 and failed2 == 0,
          f"a locally held PDF is extracted without an account ({fetched2=}, {failed2=})")
    body = (s_out / "text" / "Muller2020Yield.md").read_text(encoding="utf-8")
    check("pdf: local" in body, "and its extract records where the bytes are")
    check("not in Zotero" in body, "and says so in words, not only in a field")
    check(mm.host_name() in body, "naming the machine, which is what the reader needs next")
    check((store / "Muller2020Yield.pdf").exists(),
          "the store file survives extraction: a refresh deletes nothing here either")

    # --- the footer is an INSTRUCTION, and must be executable where it lands --
    plain = mm.text_document(DOCS[0], "K", "b\n", 2, 900)
    check("pdf: zotero" in plain, "an ordinary extract says the PDF is in Zotero")
    check("check the PDF itself before quoting either." in plain,
          "and carries the standing sentence unchanged")
    loc = mm.text_document(DOCS[0], "K", "b\n", 2, 900, pdf="local")
    check("check the PDF itself before quoting either, on" in loc,
          "a local extract's standing sentence says WHERE it can be done")
    ocr_zot = mm.text_document(DOCS[0], "K", "b\n", 2, 900, ocr=True)
    check(ocr_zot.count("> **") == 1, "an OCR'd Zotero extract carries one banner")
    ocr_loc = mm.text_document(DOCS[0], "K", "b\n", 2, 900, ocr=True, pdf="local")
    # Two banners would put "verify against the rendered page" directly above
    # "you cannot verify this here", and a reader resolves that by trusting
    # whichever they read first.
    check(ocr_loc.count("> **") == 1,
          "an OCR'd LOCAL extract carries one banner, not two contradicting ones")
    check("Do not quote from this file" in ocr_loc,
          "and it says the thing that is actually true: this cannot be verified here")
    check("Verify any quotation" not in ocr_loc,
          "so it does not also ask for a check that is impossible on this machine")

    # --- get_pdf reads the field, and an absent one means zotero -------------
    gp_out = tmp / "gpfield"
    (gp_out / "text").mkdir(parents=True)
    (gp_out / "text" / "A.md").write_text(loc, encoding="utf-8")
    (gp_out / "text" / "B.md").write_text(plain, encoding="utf-8")
    (gp_out / "text" / "C.md").write_text(
        "---\ncitekey: C\npages: 2\n---\n\nbody\n", encoding="utf-8")
    check(_gp.extract_says_local(gp_out, "A"), "get_pdf reads pdf: local")
    check(not _gp.extract_says_local(gp_out, "B"), "and pdf: zotero")
    check(not _gp.extract_says_local(gp_out, "C"),
          "and an extract with no pdf: field reads as zotero, which is what all "
          "2,857 written before the field existed are")
    (gp_out / "text" / "D.md").write_text(
        "---\ncitekey: D\n---\n\nthe body discusses pdf: local storage\n",
        encoding="utf-8")
    check(not _gp.extract_says_local(gp_out, "D"),
          "a paper whose BODY mentions the field does not get to answer for itself")
    del os.environ["OFFPRINT_PDF_STORE"]

    print("\nscheduled-run bookkeeping")
    import datetime as _dt
    md = tmp / "sched" / ".mirror"
    md.mkdir(parents=True)
    sout = md.parent
    lock = mm.acquire_lock(md)
    check(lock is not None and lock.exists(), "first run takes the lock")
    check(lock.name == f"run.lock.{mm.host_name()}", "the lock is named per host")
    check(mm.acquire_lock(md) is None, "a second concurrent run backs off")
    os.utime(lock, (0, 0))  # pretend it was left behind days ago
    check(mm.acquire_lock(md) is None,
          "a live run keeps its lock however old -- the first full run takes hours")

    # a lock whose process is gone is stale at any age: that is the failure that
    # blocked every run for 9.5 h, a dead pid behind a lock only age could clear.
    dead = subprocess.Popen([sys.executable, "-c", ""])
    dead.wait()
    lock.write_text(json.dumps({"pid": dead.pid, "host": mm.host_name(),
                                "started": "2026-01-01T00:00:00+00:00"}),
                    encoding="utf-8")
    if mm._pid_alive(dead.pid):
        check(True, "(pid reused; skipping the dead-pid takeover case)")
    else:
        check(mm.acquire_lock(md) is not None,
              "a lock from a dead process is taken over immediately")

    # another machine's lock is advisory: a synced folder cannot carry a mutex,
    # and treating it as binding is what let one stale file stop every host.
    lock.unlink(missing_ok=True)  # the takeover above left our own live lock
    foreign = md / "run.lock.othermachine"
    foreign.write_text(json.dumps({"pid": 1, "host": "othermachine",
                                   "started": "2026-01-01T00:00:00+00:00"}),
                       encoding="utf-8")
    check(mm.acquire_lock(md) is not None, "another host's lock does not block us")
    check(foreign.exists(), "and we leave that host's lock alone")

    lock.unlink(missing_ok=True)
    legacy = md / "run.lock"
    legacy.write_text("{}", encoding="utf-8")
    check(mm.acquire_lock(md) is not None and not legacy.exists(),
          "a shared run.lock from an older version is cleared")

    t0 = _dt.datetime.now(_dt.timezone.utc)
    mm.write_status(sout, True, t0)
    st = (sout / "mirror-status.md").read_text(encoding="utf-8")
    check("**ok**" in st, "successful run reports ok")
    ok_stamp = re.search(r"last successful run: (.+)", st).group(1)

    mm.write_status(sout, False, t0, "HTTPError: 500 from /documents")
    st = (sout / "mirror-status.md").read_text(encoding="utf-8")
    check("**FAILED" in st and "HTTPError" in st, "failed run reports the error")
    check(f"last successful run: {ok_stamp}" in st,
          "a failure keeps the earlier success timestamp, not 'never'")
    check("possibly stale" in st, "failure tells the reader the folder may be stale")

    print("\ntelling a dead login apart from a dropped connection (ROADMAP 2)")

    # The distinction that matters: a rejected login never clears by itself and is
    # the signal to migrate; a dropped connection usually does clear.
    check(mm.classify_failure("Zotero refused the key (403).") == "auth",
          "a refused API key is an auth failure")
    check(mm.classify_failure("ConnectionError: Max retries exceeded with url: /documents") == "network",
          "a dropped connection is a network failure")
    check(mm.classify_failure("KeyboardInterrupt: ") == "interrupted",
          "Ctrl-C is neither")

    # The trap this ordering exists for. The message names the TOKEN endpoint, so a
    # naive keyword match calls it authentication and sends a person to log in over
    # a connection that is not there.
    check(mm.classify_failure(
        "Could not reach https://api.zotero.org/keys/current: ConnectionError") == "network",
        "failing to REACH the credentials endpoint is a network failure, not a dead key")

    # Messages the tool actually emits, taken from the tool rather than retyped
    # here -- a classifier tested only against invented strings is a classifier
    # tested against nothing. **Every AUTH_MARKER must have an emitter**: a
    # marker for a message nothing can produce is an arm that can only ever be
    # wrong about something else, while making the list look well tested.
    src_z = Path("zotero.py").read_text(encoding="utf-8")
    real_403 = "Zotero refused the key (403). Check it is valid and has read access."
    check(real_403 in src_z and mm.classify_failure(real_403) == "auth",
          "the real 403 message classifies as auth, not unknown")
    src_src = Path("zotero_source.py").read_text(encoding="utf-8")
    check("No documents returned" in src_src
          and mm.classify_failure("No documents returned. If your library is not "
                                  "empty, the key is no longer seeing the account.") == "auth",
          "an empty library from a non-empty account routes to the auth advice")
    # And the guard that produces it, which is what makes that marker reachable.
    check("if not docs:" in src_src,
          "the refresh refuses an empty listing rather than rewriting the mirror empty")

    # The streak, which is the whole point of item 2: 'failed once' and 'has not
    # worked in nine days' must not read the same.
    hout = Path(tmp) / "health"; hout.mkdir()
    h1 = mm.record_health(hout, False, "network", "2026-09-24T00:00:00+00:00")
    check(h1["consecutive_failures"] == 1, "the first failure counts one")
    h2 = mm.record_health(hout, False, "network", "2026-09-25T00:00:00+00:00")
    h3 = mm.record_health(hout, False, "auth", "2026-09-26T00:00:00+00:00")
    check(h3["consecutive_failures"] == 3, "consecutive failures accumulate")
    check(h3["failing_since"] == "2026-09-24T00:00:00+00:00",
          "the streak dates from its FIRST failure, not its latest")
    check(h3["last_kind"] == "auth", "the kind is the latest one, not the first")
    ok_h = mm.record_health(hout, True, "", "2026-09-27T00:00:00+00:00")
    check(ok_h["consecutive_failures"] == 0, "one success clears the streak")
    check("failing_since" not in ok_h, "and clears the date it started")
    again = mm.record_health(hout, False, "network", "2026-09-28T00:00:00+00:00")
    check(again["failing_since"] == "2026-09-28T00:00:00+00:00",
          "a new streak dates from itself, not the old one")

    # And the status file has to SAY it, or none of the above is visible.
    mm.write_status(sout, False, t0, "Zotero refused the key (403)", "auth", h3)
    st = (sout / "mirror-status.md").read_text(encoding="utf-8")
    check("**FAILED: authentication**" in st, "the status line names the kind of failure")
    check("3 consecutive failures" in st, "and how many in a row")
    check("2026-09-24" in st, "and since when")
    check("not something to wait out" in st and "zotero.json" in st,
          "an auth failure says where to put a working key, not to wait")

    mm.write_status(sout, False, t0, "ConnectionError", "network",
                    {"consecutive_failures": 1, "failing_since": "2026-09-24T00:00:00+00:00"})
    st_n = (sout / "mirror-status.md").read_text(encoding="utf-8")
    check("may well clear by itself" in st_n, "one network failure is not alarming")
    check("**1 consecutive failure**" in st_n and "failures**" not in st_n,
          "and is counted in the singular")
    mm.write_status(sout, False, t0, "ConnectionError", "network",
                    {"consecutive_failures": 9, "failing_since": "2026-09-15T00:00:00+00:00"})
    st_m = (sout / "mirror-status.md").read_text(encoding="utf-8")
    check("stop assuming it will" in st_m, "nine of them is")
    check(st_n != st_m, "one failure and nine do not read the same")

    # 2026-09-24: namespacing made keymap.get(doc_id) miss on every document, so
    # every attachment was skipped by a guard written for the rare unkeyed record.
    # The run reported "0 extracted, 0 unchanged, 0 failed" and still wrote **ok**.
    # The fixtures did not catch it because THEY were keyed the old way too --
    # a fixture that models the format the code just left cannot fail with it.
    # 2026-09-24: 33 extracts carried NUL bytes. GNU grep treats such a file as
    # binary and reports NO MATCH -- silently, exit 1, no "Binary file matches".
    # `grep -rl text/` is what the library's CLAUDE.md prescribes for subject
    # search, so those papers answered a confident zero while sitting in
    # library.bib and index.md marked as having extracted text.
    print("\ncontrol characters that would hide an extract from grep")

    check(mm.strip_control("a\x00b") == "ab", "a NUL is removed")
    check(mm.strip_control("a\x01\x1f\x7fb") == "ab", "so are the other C0 controls and DEL")
    check(mm.strip_control("keep\tthis\nand this") == "keep\tthis\nand this",
          "tab and newline are text and are kept")
    # CR is a line ending, not junk: deleting one joins two lines and collides
    # the words either side. 820k survived the first version of this function.
    check(mm.strip_control("reactor\r\nflow") == "reactor\nflow",
          "CRLF becomes a newline, not a deletion")
    check(mm.strip_control("reactor\rflow") == "reactor\nflow",
          "and so does a lone CR, which older PDFs use as the line ending")
    check("\r" not in mm.clean_page_text("a\r\nb\rc"), "no CR survives extraction")
    check(mm.strip_control("reactor\r\nflow").count("\n") == 1,
          "CRLF does not become two newlines")
    check(mm.clean_page_text("Polyethylene\x00 Terephthalate").find("\x00") == -1,
          "clean_page_text strips them, so no extract is written with one")

    # The property that actually matters is not "the string differs" -- it is that
    # grep can still find the words. Test what the reader will do, with the real
    # binary, or this is a check that cannot fail.
    # -I is "ignore binary files", and it is what makes the paper vanish rather
    # than anything about grep's defaults: plain GNU grep and ripgrep both FIND a
    # NUL-bearing extract. It matters because the grep an agent session invokes
    # here is a shim that passes -I, so a subject sweep run by the library session
    # silently skips these files while a person at a terminal would not.
    import shutil as _sh, subprocess as _sp
    grep = _sh.which("grep")
    if grep:
        gdir = tmp / "grepcheck"; gdir.mkdir()
        dirty = gdir / "dirty.md"
        dirty.write_text("Polyethylene\x00 Terephthalate was milled", encoding="utf-8")
        rc_dirty = _sp.run([grep, "-I", "-l", "Terephthalate", str(dirty)],
                           capture_output=True).returncode
        check(rc_dirty == 1,
              "a NUL hides the paper from a binary-skipping search (the bug)")
        rc_plain = _sp.run([grep, "-l", "Terephthalate", str(dirty)],
                           capture_output=True).returncode
        check(rc_plain == 0,
              "while a search that reads binary files still finds it -- so the "
              "scope is the tool, not every grep")
        clean = gdir / "clean.md"
        clean.write_text(mm.strip_control("Polyethylene\x00 Terephthalate was milled"),
                         encoding="utf-8")
        rc_clean = _sp.run([grep, "-I", "-l", "Terephthalate", str(clean)],
                           capture_output=True).returncode
        check(rc_clean == 0, "and stripping it makes the paper findable by both")

    # The guard at the write site, for text built by some route that bypasses
    # clean_page_text. It must strip AND say so, not strip quietly.
    rows = [{"key": "Dirty2020Paper", "status": "control-chars",
             "title": "A paper with NULs", "detail": "3 control characters stripped"}]
    mm.write_extraction_report(rows, out, extracted=1)
    crep = (out / "extraction-report.md").read_text(encoding="utf-8")
    check("control characters stripped: 1" in crep, "the report counts them")
    check("Dirty2020Paper" in crep and "## Control characters stripped" in crep,
          "and names the paper under its own heading")
    check("silent zero" in crep, "and says what would have gone wrong")

    CIF_BYTES = b"data_K1\n_cell_length_a 5.43\n"
    PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64

    # --attachments keep does NOT archive a library that is already mirrored:
    # the skip fires for every unchanged attachment and continues before any
    # download. Correct for a refresh, wrong for an evacuation -- and the run
    # reports success either way, so the emptiness is silent. --backfill is the
    # difference between "get the PDFs off this service" working and appearing to.
    print("\n--backfill archives what a keep run skips")

    # Serves bytes that MATCH the declared type. The stub used to hand PDF
    # bytes to a .cif attachment, which no longer passes unnoticed now that the
    # bytes decide: a fixture that lies about its own content cannot test a
    # sniff.
    class Serves:
        def __init__(self): self.n = 0
        def get(self, url, **kw):
            self.n += 1
            body = CIF_BYTES if "f2" in url else pdf_bytes
            class R:
                status_code = 200; ok = True; content = body
                def raise_for_status(self): pass
            return R()

    bf = tmp / "backfill"
    two = {"d1": [{"id": "f1", "mime_type": "application/pdf", "filehash": "h1"},
                  {"id": "f2", "mime_type": "chemical/x-cif", "filehash": "h2",
                   "file_name": "structure.cif"}]}
    bkm = {mm.qualify("d1", backend="zotero"): "K1"}
    bdoc = {"d1": DOCS[0]}
    bst = {}
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, bf, bst, "text", backend="zotero")
    check(not (bf / "pdf").exists(), "a text-mode refresh leaves no pdf/ behind")

    plain = Serves()
    mm.harvest_attachments(fetch_via(plain), two, bkm, bdoc, bf, bst, "keep", backend="zotero")
    check(plain.n == 0,
          "keep alone downloads NOTHING once the extracts exist (the trap)")
    check(not list((bf / "pdf").glob("*")) if (bf / "pdf").exists() else True,
          "and archives nothing, while still reporting a successful run")

    filled = Serves()
    mm.harvest_attachments(fetch_via(filled), two, bkm, bdoc, bf, bst, "keep", backfill=True, backend="zotero")
    got = sorted(p.name for p in (bf / "pdf").glob("*"))
    check(filled.n == 2, f"--backfill fetches the skipped attachments ({filled.n})")
    check(got == ["K1-2.cif", "K1.pdf"],
          f"archiving each under its own suffix, not all as .pdf ({got})")

    again = Serves()
    mm.harvest_attachments(fetch_via(again), two, bkm, bdoc, bf, bst, "keep", backfill=True, backend="zotero")
    check(again.n == 0, "a second --backfill run fetches nothing: resumable by construction")

    # It must not disturb the mirror it is archiving.
    before = dict(bst["files"])
    once_more = Serves()
    mm.harvest_attachments(fetch_via(once_more), two, bkm, bdoc, bf, bst, "keep", backfill=True, backend="zotero")
    check(bst["files"] == before, "and changes no extraction state")

    print("\na text refresh must not erode an archive it did not create")

    # The timer runs --attachments text with no arguments, so this is the
    # scheduled path, not a manual one. Before the fix it unlinked any PDF it
    # found after extracting: one changed paper, one archived PDF gone, and
    # nothing reported it, because deleting the PDF is that mode's documented
    # job. `from_disk` is the distinction -- a file already on disk when the run
    # started belongs to whoever put it there.
    kept = sorted(p_.name for p_ in (bf / "pdf").glob("*"))
    check(kept == ["K1-2.cif", "K1.pdf"], f"the archive is in place to be eroded ({kept})")

    # Changing the filehash is what stops the skip branch firing, which is
    # exactly what a paper edited in the library does.
    changed = {"d1": [dict(two["d1"][0], filehash="h1-NEW"),
                      dict(two["d1"][1], filehash="h2-NEW")]}
    erode = Serves()
    mm.harvest_attachments(fetch_via(erode), changed, bkm, bdoc, bf, bst, "text", backend="zotero")
    still = sorted(p_.name for p_ in (bf / "pdf").glob("*"))
    check(still == kept, f"an archived PDF survives a text-mode reprocess ({still})")
    # This asserted `== 1` until 2026-10-01, with "the .cif only" written beside
    # it as though re-fetching were expected. It was the hardcoded `.pdf` in the
    # reuse lookup: the .cif sat archived and unreachable, so every changed
    # attachment that was not a .pdf went back to the network. The third test in
    # this file found asserting its own defect, and the third found by changing
    # the code rather than by reading it.
    check(erode.n == 0,
          f"and BOTH were re-used from disk, whatever suffix they are "
          f"archived under ({erode.n} downloads)")

    # The one thing it should still clear: a zero-byte stub from a download that
    # died. That is not an archive, and leaving it would make the next run skip
    # a real fetch.
    stub = tmp / "stub"
    (stub / "pdf").mkdir(parents=True)
    (stub / "pdf" / "K1.pdf").write_bytes(b"")
    one = {"d1": [two["d1"][0]]}
    mm.harvest_attachments(fetch_via(Serves()), one, bkm, bdoc, stub, {}, "text", backend="zotero")
    check(not (stub / "pdf" / "K1.pdf").exists(),
          "but a zero-byte stub is still cleared, since it is nobody's archive")

    print("\na pass that examines nothing is a failure, not a zero")

    def staged(name: str) -> Path:
        """A harvest dir with the PDF already on disk, so NoNetwork is not hit."""
        d = tmp / name
        (d / "pdf").mkdir(parents=True)
        (d / "pdf" / "Muller2020Yield.pdf").write_bytes(pdf_bytes)
        return d

    st2 = {}
    fetched2, _s2, _f2, _r2 = mm.harvest_attachments(
        fetch_via(NoNetwork()), {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]},
        {mm.qualify("d1", backend="zotero"): "Muller2020Yield"}, {"d1": DOCS[0]}, staged("ns"), st2, "text", backend="zotero")
    check(fetched2 == 1,
          "a namespaced keymap resolves an API id that is bare, and extraction runs")

    # And the shape of the bug itself: nothing resolves, so nothing is examined.
    try:
        mm.harvest_attachments(
            fetch_via(NoNetwork()), {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]},
            {"stale-unqualified-d1": "Muller2020Yield"}, {"d1": DOCS[0]},
            staged("ns2"), {}, "text", backend="zotero")
        check(False, "a keymap that resolves nothing raises rather than reporting zeros")
    except RuntimeError as exc:
        check("not one was examined" in str(exc),
              "a keymap that resolves nothing raises rather than reporting zeros")
        check("bug in the tool" in str(exc),
              "and says it is the tool's fault, not the account's")

    # An genuinely unkeyed document among many must NOT raise -- that is the case
    # the guard was written for, and it still has to work.
    st3 = {}
    f3, _s3, _f3, _r3 = mm.harvest_attachments(
        fetch_via(NoNetwork()),
        {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}],
         "dX": [{"id": "x9", "mime_type": "application/pdf", "filehash": "h9"}]},
        {mm.qualify("d1", backend="zotero"): "Muller2020Yield"}, {"d1": DOCS[0]}, staged("ns3"), st3, "text", backend="zotero")
    check(f3 == 1, "one unkeyed document among several is skipped, not raised over")

    print("\na deliberate deletion is not a gap for --backfill to fill")

    # --backfill tests only whether a file is on disk, so before removed.tsv it
    # could not tell "never evacuated" from "evacuated, then deleted on
    # purpose". The evacuation procedure is documented as resumable and
    # re-running it is how an interrupted one is finished -- so the one command
    # written to be safe to repeat was the one that undid a deletion.
    check(mm.load_removed(tmp / "no-such-mirror") == {},
          "no removed.tsv at all is simply nothing removed")

    rm_out = tmp / "removed"
    rm_state = mm.mirror_state_dir(rm_out)
    (rm_state / "removed.tsv").write_text(
        "# taken out by hand, 2026-10-01\n"
        "\n"
        "K1-2\t2026-10-01\tnot a paper: a structure file\n"
        "BareStem\n",
        encoding="utf-8")
    rmap = mm.load_removed(rm_out)
    check(rmap.get("K1-2") == "2026-10-01 not a paper: a structure file",
          "a stem, its date and its reason are read back")
    check("BareStem" in rmap,
          "a stem on its own is still a stem: a hand-edit cannot fail to "
          "protect a file by leaving the reason off")
    check("#" not in "".join(rmap) and len(rmap) == 2,
          f"comments and blank lines are not stems ({sorted(rmap)})")

    rm_st = {}
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, rm_out, rm_st, "text", backend="zotero")
    held = Serves()
    mm.harvest_attachments(fetch_via(held), two, bkm, bdoc, rm_out, rm_st, "keep",
                           backfill=True, backend="zotero")
    got_rm = sorted(p_.name for p_ in (rm_out / "pdf").glob("*"))
    check(got_rm == ["K1.pdf"],
          f"--backfill archives the one that was never evacuated ({got_rm})")
    check("K1-2.cif" not in got_rm,
          "and does NOT restore the one a person deleted on purpose")
    check(held.n == 1, f"withholding means not fetching it either ({held.n})")

    # The dangerous direction: a tombstone that matches too much silently stops
    # archiving real papers. Exact stems only, never a prefix.
    pre_out = tmp / "prefix"
    (mm.mirror_state_dir(pre_out) / "removed.tsv").write_text(
        "K1\t2026-10-01\tthe first attachment only\n", encoding="utf-8")
    pre_st = {}
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, pre_out, pre_st, "text", backend="zotero")
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, pre_out, pre_st, "keep",
                           backfill=True, backend="zotero")
    got_pre = sorted(p_.name for p_ in (pre_out / "pdf").glob("*"))
    check(got_pre == ["K1-2.cif"],
          f"a tombstone on K1 withholds K1 and NOT K1-2 ({got_pre})")

    # removed.tsv must never become a reason to delete. An archive-eroding path
    # is the defect this repo has now fixed twice; a list of filenames the tool
    # consults is exactly how a third one would arrive.
    keep_out = tmp / "tombstoned-but-present"
    (mm.mirror_state_dir(keep_out) / "removed.tsv").write_text(
        "K1\t2026-10-01\tdeleted, then put back by hand\n", encoding="utf-8")
    (keep_out / "pdf").mkdir(parents=True, exist_ok=True)
    (keep_out / "pdf" / "K1.pdf").write_bytes(pdf_bytes)
    kst = {}
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, keep_out, kst, "text", backend="zotero")
    mm.harvest_attachments(fetch_via(Serves()), two, bkm, bdoc, keep_out, kst, "keep",
                           backfill=True, backend="zotero")
    check((keep_out / "pdf" / "K1.pdf").exists(),
          "a listed stem whose file IS present is left alone: the list "
          "withholds a fetch, it never causes a deletion")

    print("\nthe bytes decide what is a PDF, not the backend's opinion")

    # The backend reported a non-PDF MIME type for Vanommeslaeghe2009Charmm -- a
    # complete 20-page CGenFF paper, text layer intact -- so `"pdf" in
    # mime_type` skipped it, cached the skip, and the report never said so.
    check(mm.looks_like_pdf(pdf_bytes), "real PDF bytes are a PDF")
    check(mm.looks_like_pdf(b"\n\n" + pdf_bytes),
          "and so are PDF bytes behind a short preamble, which writers do emit")
    # What it must REJECT, or a sniff is just an accept-everything with a name:
    check(not mm.looks_like_pdf(PNG_BYTES), "a PNG is not")
    check(not mm.looks_like_pdf(CIF_BYTES), "nor is a structure file")
    check(not mm.looks_like_pdf(b""), "nor is nothing at all")
    check(not mm.looks_like_pdf(b"x" * 4096 + mm.PDF_MAGIC),
          "and a header 4 KB in is not a header: the window is bounded")

    print("\nthe archive is found under the suffix it was written with")

    adir = tmp / "arch"
    adir.mkdir()
    cif_rec = {"file_name": "structure.cif"}
    (adir / "K9-2.cif").write_bytes(CIF_BYTES)
    check(mm.find_archived(adir, "K9-2", cif_rec) == adir / "K9-2.cif",
          "a .cif archive is reachable, where a hardcoded .pdf saw nothing")
    (adir / "K9.pdf").write_bytes(pdf_bytes)
    check(mm.find_archived(adir, "K9", {"file_name": "paper.pdf"}) == adir / "K9.pdf",
          "and a .pdf still is")
    check(mm.find_archived(adir, "K8", cif_rec) is None,
          "a stem with no archive is None, never a neighbour's file")
    (adir / "K7.pdf").write_bytes(b"")
    check(mm.find_archived(adir, "K7", None) is None,
          "and a zero-byte stub is not an archive")

    print("\nan attachment whose MIME type lies is still extracted")

    class ServesPdf:
        def __init__(self): self.n = 0
        def get(self, url, **kw):
            self.n += 1
            class R:
                status_code = 200; ok = True; content = pdf_bytes
                def raise_for_status(self): pass
            return R()

    lying = {"d1": [{"id": "L1", "mime_type": "application/octet-stream",
                     "filehash": "hL", "file_name": "charmm_gen.-_charmm_g"}]}
    lkm = {mm.qualify("d1", backend="zotero"): "Vanommeslaeghe2009Charmm"}
    liar, lst = tmp / "liar", {}
    lf, _ls, _lx, lrep = mm.harvest_attachments(
        fetch_via(ServesPdf()), lying, lkm, {"d1": DOCS[0]}, liar, lst, "text", backend="zotero")
    check(lf == 1, "a PDF behind a wrong MIME type is extracted")
    check((liar / "text" / "Vanommeslaeghe2009Charmm.md").exists(),
          "and its extract exists, where the library has none today")
    check(not any(r["status"] == "not-pdf" for r in lrep),
          "and it is not filed as a non-PDF, because it is not one")

    print("\nan attachment that really is not a PDF is reported, every run")

    class ServesPng:
        def __init__(self): self.n = 0
        def get(self, url, **kw):
            self.n += 1
            class R:
                status_code = 200; ok = True; content = PNG_BYTES
                def raise_for_status(self): pass
            return R()

    notpdf = {"d1": [{"id": "P1", "mime_type": "image/png", "filehash": "hP",
                      "file_name": "equation.png"}]}
    pkm = {mm.qualify("d1", backend="zotero"): "Hoover1979Exact"}
    png, pst = tmp / "png", {}
    pf, _ps, _px, prep = mm.harvest_attachments(
        fetch_via(ServesPng()), notpdf, pkm, {"d1": DOCS[0]}, png, pst, "text", backend="zotero")
    check(pf == 0, "a PNG is not extracted, which was always correct")
    rows_np = [r for r in prep if r["status"] == "not-pdf"]
    check(len(rows_np) == 1 and rows_np[0]["key"] == "Hoover1979Exact",
          "and it IS reported: the silence was the defect, not the skip")
    check("image/png" in rows_np[0]["detail"] and "PNG" in rows_np[0]["detail"],
          f"with what the bytes were, so a figure and a paper can be told "
          f"apart ({rows_np[0]['detail']})")
    check(not (png / "text" / "Hoover1979Exact.md").exists(),
          "and no extract is invented for it")

    # The run that SKIPS it must report it too, or the row lives exactly one
    # refresh. That is how 108 OCR rows emptied out of the report in September.
    again_png = ServesPng()
    _f, sk, _x, prep2 = mm.harvest_attachments(
        fetch_via(again_png), notpdf, pkm, {"d1": DOCS[0]}, png, pst, "text", backend="zotero")
    check(sk == 1 and again_png.n == 0, "a second run skips it on cached state")
    check(any(r["status"] == "not-pdf" and r["key"] == "Hoover1979Exact"
              for r in prep2),
          "and reports it anyway -- a cached skip is still a missing extract")

    nrows = [{"key": "Hoover1979Exact", "status": "not-pdf",
              "title": "Exact hard-disk free volumes",
              "detail": "image/png, 72 bytes beginning b'\\x89PNG'"}]
    mm.write_extraction_report(nrows, out, extracted=0)
    nrep = (out / "extraction-report.md").read_text(encoding="utf-8")
    check("not a PDF, nothing to extract: 1" in nrep, "the report counts them")
    check("## Not a PDF" in nrep and "Hoover1979Exact" in nrep,
          "and names each under its own heading")
    check("ONLY attachment" in nrep,
          "and says which of these rows are papers rather than figures")
    check("still in" not in nrep.split("## Not a PDF")[0],
          "and no longer promises the PDF is safe in an account that has "
          "already been downgraded")

    print("\na refresh reads its own archive instead of the network")

    reuse, rst = tmp / "reuse", {}
    (reuse / "pdf").mkdir(parents=True)
    (reuse / "pdf" / "Vanommeslaeghe2009Charmm.-_charmm_g").write_bytes(pdf_bytes)
    net = ServesPdf()
    rf, _rs, _rx, _rr = mm.harvest_attachments(
        fetch_via(net), lying, lkm, {"d1": DOCS[0]}, reuse, rst, "text", backend="zotero")
    check(rf == 1 and net.n == 0,
          f"an archive under its real suffix is reused, not re-fetched from an "
          f"account being retired (downloads={net.n})")
    check((reuse / "pdf" / "Vanommeslaeghe2009Charmm.-_charmm_g").exists(),
          "and a text-mode run still does not erode it")

    print("\nsecond attachments are reachable (get_pdf.py <key>-2)")
    import get_pdf as getpdf

    check(getpdf.split_attachment("Abrams2012Fly-2") == ("Abrams2012Fly", 2),
          "a -2 suffix names the second attachment")
    check(getpdf.split_attachment("Abrams2012Fly") == ("Abrams2012Fly", 1),
          "a plain key is the first")
    check(getpdf.split_attachment("Brenner1990Empirical-3") == ("Brenner1990Empirical", 3),
          "and -3 the third")
    # Citation keys can legitimately end in a digit-ish tail; only -N with N>=2
    # is an attachment selector, and -1 is not one because nothing writes it.
    check(getpdf.split_attachment("Abrams2013Enhanced-1") == ("Abrams2013Enhanced-1", 1),
          "-1 is not an attachment selector: the mirror never writes that name")
    check(getpdf.split_attachment("Covid19Study") == ("Covid19Study", 1),
          "a key with digits inside is not split")

    pdfs = [{"id": "a", "mime_type": "application/pdf"},
            {"id": "b", "mime_type": "application/pdf"}]
    got, why = getpdf.choose_attachment(pdfs, out, "Whatever", 2)
    check(got and got["id"] == "b" and "2 of 2" in why, "the second is chosen and named")
    got1, _ = getpdf.choose_attachment(pdfs, out, "Whatever", 1)
    check(got1 and got1["id"] == "a", "the first is still the default")
    none, why3 = getpdf.choose_attachment(pdfs, out, "Whatever", 3)
    check(none is None and "only 2" in why3,
          "asking for one that does not exist says so rather than serving another")
    empty, why0 = getpdf.choose_attachment([], out, "Whatever", 1)
    check(empty is None and "no PDF" in why0, "and no attachment at all is its own message")

    # The Brenner shape: the extract for -2 records 14 pages, the served file has
    # 1. That mismatch is what the post-download check exists to catch.
    (out / "text").mkdir(exist_ok=True)
    (out / "text" / "Brenner1990Empirical-2.md").write_text(
        "\n".join(f"<!-- p. {i} -->\n\ntext\n" for i in range(1, 15)), encoding="utf-8")
    check(getpdf.extract_pages(out, "Brenner1990Empirical-2") == 14,
          "page count is read from the -2 extract, not the base one")
    one_pager = out / "one.pdf"
    one_pager.write_bytes(pdf_bytes)      # the fixture PDF has 2 pages, not 14
    check(getpdf.cache_is_the_right_paper(one_pager, out, "Brenner1990Empirical-2") is False,
          "a served file with the wrong page count is refused for a -2 key too")

    # library, 2026-12-17: NO supporting information was reachable at all.
    # `get_pdf.py Lee2024Optimization-2` returned the 9-page article byte for
    # byte, and the same at another publisher. The extract had been naming its
    # own attachment in the front matter since 2026-10-03 and nothing asked it.
    (out / "text" / "Lee2024Optimization.md").write_text(
        "---\ncitekey: Lee2024Optimization\npages: 9\nattachment: AUZ7A4SH\n---\n\n"
        + "".join(f"<!-- p. {i} -->\n\nx\n" for i in range(1, 10)), encoding="utf-8")
    # 137 pages, 136 markers: a page whose text layer yields nothing gets no
    # marker. This is the SI shape and it is why the count must come from the
    # front matter -- 37 extracts in the live library disagree this way.
    (out / "text" / "Lee2024Optimization-2.md").write_text(
        "---\ncitekey: Lee2024Optimization-2\npages: 137\nattachment: W97EPU62\n---\n\n"
        + "".join(f"<!-- p. {i} -->\n\nx\n" for i in range(1, 137)), encoding="utf-8")

    check(getpdf.extract_pages(out, "Lee2024Optimization-2") == 137,
          "page count comes from the front matter, not from counting markers")
    check(len(re.findall(r"<!-- p\. \d+ -->",
                         (out / "text" / "Lee2024Optimization-2.md").read_text(encoding="utf-8"))) == 136,
          "and the marker count really is the different number (136 vs 137)")
    check(getpdf.extract_attachment(out, "Lee2024Optimization-2") == "W97EPU62",
          "the extract names the attachment it was made from")

    lee = [{"id": "AUZ7A4SH", "mime_type": "application/pdf"},
           {"id": "W97EPU62", "mime_type": "application/pdf"}]
    si, why_si = getpdf.choose_attachment(lee, out, "Lee2024Optimization-2", 2)
    check(si and si["id"] == "W97EPU62" and "named by the extract" in why_si,
          "the suffixed key resolves to the SI by recorded id, not by position")
    # MUST NOT CHANGE: the fix must not merely swap which one is "first".
    art, _w = getpdf.choose_attachment(lee, out, "Lee2024Optimization", 1)
    check(art and art["id"] == "AUZ7A4SH",
          "and the unsuffixed key still resolves to the article")
    # Order in the listing is irrelevant once the extract has spoken, which is
    # the entire point: the /files?document_id= order is what was wrong.
    rev, _w2 = getpdf.choose_attachment(list(reversed(lee)), out, "Lee2024Optimization-2", 2)
    check(rev and rev["id"] == "W97EPU62",
          "even when the listing comes back in the opposite order")
    # Single-attachment control: the suffix logic must not perturb an
    # ordinary record.
    solo = [{"id": "E32ZDCXG", "mime_type": "application/pdf"}]
    (out / "text" / "Bellais2006Aslfm.md").write_text(
        "---\ncitekey: Bellais2006Aslfm\npages: 9\nattachment: E32ZDCXG\n---\n\nx\n",
        encoding="utf-8")
    one, _w3 = getpdf.choose_attachment(solo, out, "Bellais2006Aslfm", 1)
    check(one and one["id"] == "E32ZDCXG", "a one-attachment record is unchanged")
    # A recorded id the record no longer lists is a THIRD situation, and the
    # reason must be given rather than quietly falling back.
    gone, why_gone = getpdf.choose_attachment(
        [{"id": "NEWKEY01", "mime_type": "application/pdf"}], out, "Lee2024Optimization", 1)
    check(gone and gone["id"] == "NEWKEY01" and "no longer lists" in why_gone,
          "a recorded attachment the record has lost falls back to position AND says so")

    # The Kim shape, library 2026-12-16: `get_pdf.py Kim2018Insight-2` served
    # the 9-page main article instead of the 6-page supplement, because the
    # /files?document_id= order disagrees with the refresh's numbering. The
    # guard caught it and the tool served it anyway. Now it looks for the right
    # one -- which is what choose_attachment's docstring had been PROMISING
    # while the body did nothing of the kind.
    def _pdf_of(n):
        import pymupdf
        d = pymupdf.open()
        for _ in range(n):
            d.new_page()
        b = d.tobytes()
        d.close()
        return b

    six, nine = _pdf_of(6), _pdf_of(9)
    check(getpdf.pdf_pages(six) == 6 and getpdf.pdf_pages(nine) == 9,
          "pages are counted from bytes, so a wrong document never reaches the cache")
    check(getpdf.pdf_pages(b"not a pdf at all") == 0,
          "unreadable bytes count 0, which every caller must read as UNKNOWN")

    class _Resp:
        def __init__(self, content): self.ok, self.content = True, content

    class _Sess:
        def __init__(self, by_id): self.by_id, self.asked = by_id, []
        def get(self, url, **kw):
            aid = url.rsplit("/", 2)[-2]
            self.asked.append(aid)
            return _Resp(self.by_id[aid])

    class _Z:
        base = "https://api.example/users/0"
        def __init__(self, by_id): self.session = _Sess(by_id)

    kim = [{"id": "main", "mime_type": "application/pdf"},
           {"id": "supp", "mime_type": "application/pdf"}]
    z6 = _Z({"main": nine, "supp": six})
    data, cand = getpdf.pages_match_elsewhere(z6, kim, kim[0], 6)
    check(data == six and cand == "supp",
          "a positional miss is repaired by the attachment whose page count matches")
    check("main" not in z6.session.asked,
          "and the candidate already downloaded is not fetched a second time")

    z_no = _Z({"main": nine, "supp": six})
    none_data, none_id = getpdf.pages_match_elsewhere(z_no, kim, kim[0], 42)
    check(none_data == b"" and none_id == "",
          "when no attachment has the pages the extract wants, it says so")
    check(sorted(z_no.session.asked) == ["supp"],
          "having tried every other candidate exactly once")
    # An unknown want must not match something by accident: 0 means the extract
    # records no page count, and then there is nothing to resolve against.
    z_zero = _Z({"main": nine, "supp": six})
    check(getpdf.pages_match_elsewhere(z_zero, kim, kim[0], 0) == (b"", ""),
          "and a want of 0 (no markers in the extract) resolves nothing")

    print("\nattachment inventory: orphans and duplicates, without downloading")

    inv = tmp / "inv"; (inv / "text").mkdir(parents=True)
    BODY = "".join(f"<!-- p. {n} -->\n\nbody text\n" for n in range(1, 4))
    def _ex(name, body=BODY, front=True):
        head = f"---\nkey: {name}\n---\n*Cite as `{name}`*\n\n" if front else ""
        (inv / "text" / f"{name}.md").write_text(head + body, encoding="utf-8")
    _ex("Real2020Paper"); _ex("Real2020Paper-2", BODY + "genuinely different\n")
    _ex("Orphan2009Methods"); _ex("Orphan2009Methods-2")      # same body: duplicate too
    _ex("Solo2001Single")
    _ex("Odd2020Name-2")            # a citekey that itself ends in -2
    bk = {"Real2020Paper": "d1", "Orphan2009Methods": "d2",
          "Solo2001Single": "d3", "Odd2020Name-2": "d4"}

    found = getpdf.local_extracts(inv, bk)
    check(found["Real2020Paper"] == [1, 2], "both extracts of a record are seen")
    check(found["Solo2001Single"] == [1], "a single extract is seen as one")
    check(found["Odd2020Name-2"] == [1],
          "a citation key that itself ends in -2 is a key, not an attachment number")

    # The front matter names the key, so these files always differ as bytes.
    # Comparing bodies is what distinguishes a second document from a second copy.
    a = inv / "text" / "Orphan2009Methods.md"
    b = inv / "text" / "Orphan2009Methods-2.md"
    check(a.read_bytes() != b.read_bytes(), "the two files differ as bytes")
    check(getpdf.extract_body(a) == getpdf.extract_body(b),
          "but their bodies are identical -- the same PDF attached twice")
    check(getpdf.extract_body(inv / "text" / "Real2020Paper-2.md")
          != getpdf.extract_body(inv / "text" / "Real2020Paper.md"),
          "while a genuine second document differs")

    # The library reports two attachments for d1 and only one for d2. Rows now,
    # not a client: the inventory was built around ONE bulk call, and what it
    # actually needs is the rows that call returns -- which both backends can
    # produce. Decoupling it from the client is what let the retired code go.
    FILE_ROWS = [{"document_id": "d1", "mime_type": "application/pdf"},
                 {"document_id": "d1", "mime_type": "application/pdf"},
                 {"document_id": "d2", "mime_type": "application/pdf"},
                 {"document_id": "d2", "mime_type": "text/plain"},
                 {"document_id": "d3", "mime_type": "application/pdf"}]

    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        rc = getpdf.attachment_inventory(FILE_ROWS, inv, bk, [])
    report = buf.getvalue()
    check(rc == 1, "an orphan makes the sweep exit non-zero")
    check("Orphan2009Methods" in report and "ORPHAN" in report,
          "the record whose -2 has no attachment is named")
    check("DUPLICATE" in report, "and a -2 that merely repeats the base is called out")
    check("Real2020Paper" in report and "ORPHAN: -2" not in report.split("Orphan")[0],
          "a record whose attachments match its extracts is not flagged as orphaned")
    check("Solo2001Single" not in report,
          "a single-extract record is not in a sweep about multiple attachments")

    # The gap literature found: comparing each -N against the BASE examines
    # nothing when there is no base. Shan2011How's first attachment was not a
    # PDF, so only -2 and -3 exist and its two extracts of one paper went
    # unflagged. And exact equality would have missed them anyway -- they are
    # 0.9935 alike, not identical.
    nb = tmp / "nobase"; (nb / "text").mkdir(parents=True)
    long_body = "".join(f"<!-- p. {n} -->\n\n" + ("the same paper text " * 40) + "\n"
                        for n in range(1, 6))
    (nb / "text" / "NoBase2011How-2.md").write_text(long_body, encoding="utf-8")
    (nb / "text" / "NoBase2011How-3.md").write_text(
        long_body.replace("same paper text", "same paper txet", 1), encoding="utf-8")
    bk2 = {"NoBase2011How": "d9"}
    check(getpdf.local_extracts(nb, bk2)["NoBase2011How"] == [2, 3],
          "a record with no base extract is still seen, as -2 and -3")

    ONE_EACH = [{"document_id": "d9", "mime_type": "application/pdf"}] * 3

    buf2 = io.StringIO()
    with contextlib.redirect_stdout(buf2):
        getpdf.attachment_inventory(ONE_EACH, nb, bk2, [])
    r2 = buf2.getvalue()
    check("NO BASE" in r2, "and is reported as having produced no first extract")
    check("NEAR-DUPLICATE" in r2 and "-3 is" in r2,
          "its two extracts are compared against EACH OTHER, not against a base "
          "that does not exist")
    # A near-duplicate pair can be a proof and its published version. That is the
    # one difference that changes what may be CITED: Abrams2012Fly's two extracts
    # are 98.34% alike and differ in xxx -> 547, xxx-xxx -> 114-119.
    check(getpdf.is_proof("in press, xxx\u2013xxx, 2012") == 1,
          "placeholder page range is recognized as a proof")
    check(getpdf.is_proof("J. Am. Chem. Soc. XXXX, XXX, 000\u2013000") == 2,
          "the galley form counts both of its placeholders")
    check(getpdf.is_proof("Chem. Phys. Lett. 547, 114\u2013119") == 0,
          "a real page range is not a proof")
    check(getpdf.is_proof("sample 000-000 of the xxx series") >= 1,
          "and the zero form is caught with a plain hyphen too")

    pf = tmp / "proofpair"; (pf / "text").mkdir(parents=True)
    common = "".join(f"<!-- p. {n} -->\n\n" + ("shared sentence here. " * 60) + "\n"
                     for n in range(1, 4))
    (pf / "text" / "Prf2012Paper.md").write_text(
        common + "Chem. Phys. Lett. xxx, xxx\u2013xxx\n", encoding="utf-8")
    (pf / "text" / "Prf2012Paper-2.md").write_text(
        common + "Chem. Phys. Lett. 547, 114\u2013119\n", encoding="utf-8")
    bk3 = {"Prf2012Paper": "d7"}

    TWO_EACH = [{"document_id": "d7", "mime_type": "application/pdf"}] * 2

    buf3 = io.StringIO()
    with contextlib.redirect_stdout(buf3):
        getpdf.attachment_inventory(TWO_EACH, pf, bk3, [])
    r3 = buf3.getvalue()
    check("PAGINATION" in r3, "a proof/published pair is called out as such")
    check("cite -2" in r3, "and the reader is told WHICH one to cite")
    check("100.00%" not in r3,
          "a ratio short of equality never prints as 100.00% beside DUPLICATE rows")

    # The case that gating PAGINATION on similarity missed. A proof and its
    # published version have different page breaks, so the markers move and the
    # pair drifts apart: Caparco2018Effect's two extracts are 4% alike and its
    # base is the proof. Similarity is the wrong gate -- the closer the pair, the
    # likelier it would be caught, which is backwards.
    far = tmp / "farpair"; (far / "text").mkdir(parents=True)
    (far / "text" / "Far2018Effect.md").write_text(
        "<!-- p. 1 -->\n\n" + ("alpha beta gamma delta. " * 200)
        + "\nAIChE J, 00: 000\u2013000, 2018\n", encoding="utf-8")
    (far / "text" / "Far2018Effect-2.md").write_text(
        "<!-- p. 1 -->\n\n" + ("entirely unrelated wording throughout. " * 200)
        + "\nAIChE J, 64: 2934\u20132946, 2018\n", encoding="utf-8")
    import difflib as _dl
    ratio = _dl.SequenceMatcher(
        None, getpdf.extract_body(far / "text" / "Far2018Effect.md"),
        getpdf.extract_body(far / "text" / "Far2018Effect-2.md")).ratio()
    check(ratio < getpdf.NEAR,
          f"the pair is nowhere near duplicate ({ratio:.2f}), as the real one is not")
    buf4 = io.StringIO()
    with contextlib.redirect_stdout(buf4):
        getpdf.attachment_inventory(
            [{"document_id": "d8", "mime_type": "application/pdf"}] * 2,
            far, {"Far2018Effect": "d8"}, [])
    r4 = buf4.getvalue()
    check("PAGINATION" in r4 and "cite -2" in r4,
          "and it is STILL flagged as proof-versus-published, similarity aside")
    check("NEAR-DUPLICATE" not in r4, "without being called a near-duplicate, which it is not")
    check("placeholder pagination (1)" in r4,
          "and the library-wide tail counts the proof extract on its own")

    # The worst combination: the extract that cannot be re-fetched is the one
    # with real page numbers, and the copy the backend still holds is the proof.
    # Shan2011How is exactly this. Losing it loses no content -- the pair is
    # 99.3% alike -- only the pagination, which is the only thing it is for.
    irr = tmp / "irreplaceable"; (irr / "text").mkdir(parents=True)
    shared = "<!-- p. 1 -->\n\n" + ("identical body sentence. " * 120) + "\n"
    (irr / "text" / "Irr2011How-2.md").write_text(
        shared + "J. Am. Chem. Soc. XXXX, XXX, 000\u2013000\n", encoding="utf-8")
    (irr / "text" / "Irr2011How-3.md").write_text(
        shared + "J. Am. Chem. Soc. 2011, 133, 9181\u20139183\n", encoding="utf-8")

    ONLY_TWO = [{"document_id": "dz", "mime_type": "application/pdf"}] * 2

    buf5 = io.StringIO()
    with contextlib.redirect_stdout(buf5):
        rc5 = getpdf.attachment_inventory(ONLY_TWO, irr, {"Irr2011How": "dz"}, [])
    r5 = buf5.getvalue()
    check("ORPHAN" in r5, "the orphan is still reported")
    check("IRREPLACEABLE" in r5, "and the worse case is called out separately")
    check("-3" in r5 and "Do not delete it" in r5,
          "naming the extract that must not be deleted")
    check("ONLY citable copy" in r5, "and summarized at the end")
    check(rc5 == 1, "an orphan still makes the sweep exit non-zero")

    # The ordinary orphan -- where what is lost is a duplicate -- must NOT be
    # escalated, or the loud case stops being loud.
    ord_ = tmp / "ordinaryorphan"; (ord_ / "text").mkdir(parents=True)
    (ord_ / "text" / "Ord2009Methods.md").write_text(shared, encoding="utf-8")
    (ord_ / "text" / "Ord2009Methods-2.md").write_text(shared, encoding="utf-8")

    JUST_ONE = [{"document_id": "dy", "mime_type": "application/pdf"}]

    buf6 = io.StringIO()
    with contextlib.redirect_stdout(buf6):
        getpdf.attachment_inventory(JUST_ONE, ord_, {"Ord2009Methods": "dy"}, [])
    r6 = buf6.getvalue()
    check("ORPHAN" in r6 and "IRREPLACEABLE" not in r6,
          "an orphan whose loss is only a duplicate is not escalated")

    b2 = getpdf.extract_body(nb / "text" / "NoBase2011How-2.md")
    b3 = getpdf.extract_body(nb / "text" / "NoBase2011How-3.md")
    check(b2 != b3, "the two bodies are not identical, so exact equality finds nothing")
    check("only copy" in report, "the sweep says why an orphan must not be deleted")

    print("\nthe PDF cache keeps the files it already has")
    # The fallback that keeps 536 MB of fetched PDFs reachable after the
    # directory was renamed. What decides it is **where the files are**, not
    # whether the new directory exists: `--dest` takes any path, so one run
    # pointed at the new name would otherwise have created it, flipped the
    # fallback off for good, and made every cached file invisible with nothing
    # reporting it. That is the failure the fallback exists to prevent, so it
    # must not be armed by a stray mkdir.
    import get_pdf as _gp
    _cachetmp = Path(tempfile.mkdtemp())
    _real_xdg = os.environ.get("XDG_CACHE_HOME")
    try:
        os.environ["XDG_CACHE_HOME"] = str(_cachetmp)
        oldpdf = _cachetmp / "mendeley-mirror" / "pdf"
        newpdf = _cachetmp / "offprint" / "pdf"

        check(_gp.cache_dir() == newpdf,
              "with no old cache the new name is used")

        oldpdf.mkdir(parents=True)
        (oldpdf / "Muller2020Yield.pdf").write_bytes(b"%PDF-1.4")
        check(_gp.cache_dir() == oldpdf,
              "a non-empty cache under the old name keeps being used")

        newpdf.mkdir(parents=True, exist_ok=True)
        check(_gp.cache_dir() == oldpdf,
              "and the new directory merely EXISTING does not orphan it")

        (oldpdf / "Muller2020Yield.pdf").unlink()
        check(_gp.cache_dir() == newpdf,
              "emptying the old one is what ends the fallback -- a deletion, "
              "not a permanent accommodation")
    finally:
        if _real_xdg is None:
            os.environ.pop("XDG_CACHE_HOME", None)
        else:
            os.environ["XDG_CACHE_HOME"] = _real_xdg
        shutil.rmtree(_cachetmp, ignore_errors=True)

    print("\non-demand PDF fetch (get_pdf.py)")
    (out / ".mirror").mkdir(exist_ok=True)
    # Both halves, which is the real shape of the file: 2,739 mendeley: and
    # 2,739 zotero: entries pointing at the same keys. get_pdf resolves through
    # the zotero: half now, because that is the live backend.
    both_halves = dict(keymap)
    for ident, ckey in list(keymap.items()):
        both_halves[f"zotero:Z{ident.split(':')[-1]}"] = ckey
    (out / ".mirror" / "citekeys.json").write_text(json.dumps(both_halves),
                                                   encoding="utf-8")
    gp = str(Path(__file__).parent / "get_pdf.py")

    def run_gp(*a):
        return subprocess.run([sys.executable, gp, "--out", str(out), *a],
                              capture_output=True, text=True, timeout=60)

    r = run_gp("--search", "packed bed")
    check("Nguyen2019Study" in r.stdout, f"--search finds a key by title ({r.stdout.strip()[:60]})")
    r = run_gp("Nguyen2019Stud")
    check("did you mean" in r.stdout and "Nguyen2019Study" in r.stdout,
          "a mistyped key suggests the right one")
    check("input" not in r.stderr.lower() and "EOF" not in r.stderr,
          "a bad key does not trigger the credential prompt")
    dest = tmp / "dest"
    dest.mkdir()
    (dest / "Nguyen2019Study.pdf").write_bytes(b"%PDF-1.4 stub")
    r = run_gp("--dest", str(dest), "Nguyen2019Study")
    check(r.stdout.strip().endswith("Nguyen2019Study.pdf") and r.returncode == 0,
          "a cached PDF is returned without authenticating")

    # The archive is tried BEFORE the network and needs no account at all.
    # Cameron's own pdf/ was emptied on 2026-10-02 once every attachment was
    # verified present in Zotero, so this path does not fire on that library --
    # which is exactly why it is tested here rather than observed there.
    (out / "pdf").mkdir(exist_ok=True)
    (out / "pdf" / "Nguyen2019Study.pdf").write_bytes(b"%PDF-1.4 archived")
    empty_dest = tmp / "dest-empty"
    empty_dest.mkdir()
    r = run_gp("--dest", str(empty_dest), "Nguyen2019Study")
    served = r.stdout.strip()
    check(r.returncode == 0 and served.endswith("pdf/Nguyen2019Study.pdf"),
          f"an archived PDF is served from <out>/pdf/ ({served[-40:]})")
    check(not (empty_dest / "Nguyen2019Study.pdf").exists(),
          "IN PLACE: it belongs to the mirror, so it is not copied into the cache")
    check("credential" not in r.stderr.lower() and "zotero" not in r.stderr.lower(),
          f"and no account is needed to reach it ({r.stderr.strip()[:60]})")

    # A key that is in neither cache nor archive must say so without a traceback
    # when there are no credentials at all -- the common case for a typo.
    import re as _re
    idx = getpdf.archive_index(out / "pdf")
    check(idx.get("Nguyen2019Study") == out / "pdf" / "Nguyen2019Study.pdf",
          "the archive index maps a stem to its file")
    (out / "pdf" / "Weird2001Key.-_charmm_g").write_bytes(b"%PDF-1.4 odd")
    idx2 = getpdf.archive_index(out / "pdf")
    check(idx2.get("Weird2001Key") is not None,
          "whatever suffix it was archived under, which is why this lists "
          "rather than probing candidate names")

    print("\ninbox closing report")
    import identify as inbox

    # `cache_target` and `closing_report` went with the retired uploader on
    # 2026-11-13. `identify.py` keeps only the half that answers "which paper
    # is this", which is what the live Zotero filing path imports.

    # A garbled text layer must be repaired here exactly as a refresh repairs it.
    # It was not, and the asymmetry was expensive: a correctly named paper could
    # not be identified from its own first page, while the same file once filed
    # produced a clean extract. The failure reads "the title is not on page 1",
    # which is true of what pymupdf returned and says nothing about the file.
    class _FakePage:
        def __init__(self, t): self._t = t
        def get_text(self): return self._t

    class _FakeDoc:
        def __init__(self, pages): self._p = pages; self.page_count = len(pages)
        def __getitem__(self, i): return _FakePage(self._p[i])
        def __enter__(self): return self
        def __exit__(self, *a): return False

    GARBLED = "\x01\x02\x03\x04\x05\x06 \x07\x08\x09\x0b\x0c " * 40
    CLEAN = "Computer simulation of structure and properties of crosslinked polymers "
    real_open, real_pdftotext = inbox.pymupdf.open, inbox.pdftotext_pages
    _td = tempfile.mkdtemp()
    fake_pdf = Path(_td) / "paper.pdf"
    fake_pdf.write_bytes(b"%PDF-1.4 not really a pdf, never parsed here")
    try:
        inbox.pymupdf.open = lambda _p: _FakeDoc([GARBLED, GARBLED])
        inbox.pdftotext_pages = lambda _b: [CLEAN, CLEAN]
        got = inbox.pdf_text(fake_pdf)
        check("crosslinked polymers" in got,
              "a garbled first page is re-read with pdftotext, as the mirror does")
        check("\x01" not in got, "and the control characters do not survive")

        # If pdftotext is unavailable the old text is still returned: degraded, but
        # nothing is lost and nothing raises.
        inbox.pdftotext_pages = lambda _b: None
        got = inbox.pdf_text(fake_pdf)
        check(got.strip().startswith("\x01"), "without pdftotext it degrades rather than failing")

        # A page that is NOT garbled must be left alone -- the repair must not
        # replace good text with pdftotext's differently-wrapped version.
        inbox.pymupdf.open = lambda _p: _FakeDoc([CLEAN, CLEAN])
        inbox.pdftotext_pages = lambda _b: ["WRONG WRONG WRONG", "WRONG WRONG WRONG"]
        check("WRONG" not in inbox.pdf_text(fake_pdf),
              "clean text is never replaced by the fallback")
    finally:
        inbox.pymupdf.open, inbox.pdftotext_pages = real_open, real_pdftotext
        shutil.rmtree(_td, ignore_errors=True)

    # A DOI is allowed to contain brackets, and old Elsevier and Wiley DOIs are
    # full of them. Excluding those characters from the pattern truncated such a
    # DOI mid-string. NOTE, because the first telling of this got it wrong: this
    # bites the page-text path only. filename_dois carries a second pattern,
    # 10\.\d{4,9}[_-][^\s/]+, which never used the restrictive class, so a file
    # NAMED for its bracketed DOI always resolved. A file that must be identified
    # from its own first page did not.
    def dois(text):
        return [inbox.clean_doi(m) for m in inbox.DOI_RE.findall(text)]

    check(dois("10.1016/s0032-3861(01)00634-6") == ["10.1016/s0032-3861(01)00634-6"],
          "an Elsevier PII DOI survives its parentheses")
    check(dois("10.1016/S0076-6879(09)66015-8") == ["10.1016/s0076-6879(09)66015-8"],
          "and so does the one that sat in rejected/")
    SICI = "10.1002/(SICI)1097-4628(19990906)73:10<1927::AID-APP12>3.0.CO;2-O"
    check(dois(SICI) == [SICI.lower()],
          "a Wiley SICI DOI survives brackets, angle brackets and a semicolon")
    check(dois("10.1021/ma00078a014") == ["10.1021/ma00078a014"],
          "a plain DOI is unchanged")

    # The reason the brackets were excluded in the first place: prose puts a DOI
    # in parentheses, and that closing bracket is the sentence's, not the DOI's.
    # Balance decides which -- a closer with no opener before it is punctuation.
    check(dois("see the paper (10.1234/abc) for detail") == ["10.1234/abc"],
          "a bracket the prose opened is still trimmed")
    check(dois("cite <10.1234/ang> and [10.1234/sq]") == ["10.1234/ang", "10.1234/sq"],
          "so are angle brackets and square brackets")
    check(dois("DOI: 10.1234/xyz.") == ["10.1234/xyz"], "and a sentence-ending period")
    check(dois("10.1234/foo(2020)") == ["10.1234/foo(2020)"],
          "but a DOI that really ends in a balanced bracket keeps it")

    check(inbox.filename_dois("10.1016_s0032-3861(01)00634-6.pdf")
          == ["10.1016/s0032-3861(01)00634-6"],
          "the file-name path handles brackets too")
    print("\ninbox: an empty download is not a scan")
    import pymupdf as _fitz

    # The file-name path deliberately trusts a DOI in the name over missing text,
    # so a scan with no text layer stays filable. A failed interlibrary-loan fetch
    # returns a PDF that is blank, and named for its DOI it would otherwise become
    # a reference with nothing behind it.
    blank = tmp / "blank.pdf"
    d = _fitz.open(); d.new_page(); d.save(blank); d.close()
    check(inbox.has_content(blank) is False, "a blank page is not content")

    drawn = tmp / "drawn.pdf"
    d = _fitz.open(); pg = d.new_page()
    pg.draw_rect(_fitz.Rect(20, 20, 200, 200))          # marks but no text: a scan
    d.save(drawn); d.close()
    check(inbox.has_content(drawn) is True,
          "a page with marks and no text IS content -- a real scan must stay filable")

    texted = tmp / "texted.pdf"
    d = _fitz.open(); pg = d.new_page(); pg.insert_text((72, 72), "hello")
    d.save(texted); d.close()
    check(inbox.has_content(texted) is True, "an ordinary text page is content")

    check(inbox.has_content(tmp / "does-not-exist.pdf") is False,
          "an unreadable file is not content, and does not raise")

    print("\ninbox: finding a reference the library already holds")
    ibx = tmp / "ibx"
    (ibx / ".mirror").mkdir(parents=True)
    (ibx / "library.bib").write_text("""
@article{Doe2025Widget,
  author  = {Doe, Jane},
  title   = {{A Study of Widgets: the Sequel}},
  journal = {arXiv},
  year    = {2025},
  eprint  = {2501.00001},
}

@article{Roe2024Gadget,
  author  = {Roe, Richard},
  title   = {{On Gadgets}},
  journal = {J. Things},
  year    = {2024},
  doi     = {10.1000/gadget},
}
""", encoding="utf-8")
    (ibx / ".mirror" / "citekeys.json").write_text(
        json.dumps({"m1": "Doe2025Widget", "m2": "Roe2024Gadget"}), encoding="utf-8")

    check(inbox.existing_document(ibx, "10.1000/gadget") == "Roe2024Gadget",
          "a DOI that is in the bib still matches by DOI")

    # It returns the CITATION KEY alone. It used to return a backend id beside
    # it, resolvable only for one backend, and both live callers discarded it --
    # a return value that is dead for every caller is a trap for the next one.
    check(isinstance(inbox.existing_document(ibx, "10.1000/gadget"), str),
          "and answers with the citation key alone, not a key and a backend id")

    # The regression this guards: an arXiv reference with no doi field. Its PDF
    # carries a resolvable DOI, so the DOI search runs and finds nothing -- and
    # the title fallback used to be skipped entirely whenever a DOI was present,
    # reporting "new to the library" and duplicating a paper already held.
    key = inbox.existing_document(ibx, "10.48550/arxiv.2501.00001",
                                  "A Study of Widgets: the Sequel")
    check(key == "Doe2025Widget",
          f"a DOI that matches nothing falls back to the title (got {key!r})")

    check(inbox.existing_document(ibx, "10.9999/nope", "A Paper Nobody Has") == "",
          "a genuinely new paper is still reported as new")
    check(inbox.existing_document(ibx, "", "On Gadgets") == "Roe2024Gadget",
          "the no-DOI title path still works")
    check(inbox.existing_document(ibx, "10.9999/nope", "A Study of Widgets") == "",
          "a partial title does not match -- equality is still exact")

    # The inbox CLI exit-status test went with `inbox.py` on 2026-11-13.
    # `identify.py` is a module, not a command: `zotero_inbox.py` owns the
    # closing report and its exit status, and tests them.

    print("\npdbxref.py: ranking the gap by demand, not by deposition size")
    import pdbxref as px

    ENTRIES = [
        {"rcsb_id": "1AAA", "rcsb_primary_citation":
            {"pdbx_database_id_DOI": "10.1000/HELD", "year": 2001, "journal_abbrev": "J. Held"}},
        {"rcsb_id": "2BBB", "rcsb_primary_citation":
            {"pdbx_database_id_DOI": "10.1000/wanted", "year": 2004, "journal_abbrev": "Neuron",
             "title": "A title\nsplit over\tlines"}},
        {"rcsb_id": "3CCC", "rcsb_primary_citation":
            {"pdbx_database_id_DOI": "10.1000/bulk", "year": 2010, "journal_abbrev": "J. Bulk"}},
        {"rcsb_id": "4DDD", "rcsb_primary_citation":
            {"pdbx_database_id_DOI": "10.1000/bulk", "year": 2010, "journal_abbrev": "J. Bulk"}},
        {"rcsb_id": "5EEE", "rcsb_primary_citation":
            {"pdbx_database_id_DOI": "10.1000/bulk", "year": 2010, "journal_abbrev": "J. Bulk"}},
        {"rcsb_id": "6FFF", "rcsb_primary_citation": {"pdbx_database_id_DOI": ""}},
    ]
    HAVE = ({"10.1000/held"}, {"778899"}, {"a held title by name"})
    A2P = {"1AAA": {"p1"}, "2BBB": {"p1", "p2", "p3", "p4"},
           "3CCC": {"p9"}, "4DDD": {"p9"}, "5EEE": {"p9"}}

    ranked, held, no_doi = px.crossref(ENTRIES, HAVE, A2P)
    check(held == 1, "a citation already in the library is not in the gap")
    check(no_doi == 1, "an entry with no primary DOI is counted separately, not dropped silently")

    # RCSB returns mixed-case DOIs; without lowering, every Science entry looks missing.
    ranked2, held2, _ = px.crossref(
        [{"rcsb_id": "7GGG", "rcsb_primary_citation": {"pdbx_database_id_DOI": "10.1000/HELD"}}],
        HAVE, {})
    check(held2 == 1 and not ranked2, "DOI comparison is case-insensitive")

    # 17% of this library's records carry no DOI, only a PMID. A DOI-only test
    # reported Kwong 2000 as missing and it was downloaded a second time.
    _, held3, _ = px.crossref([{"rcsb_id": "8HHH", "rcsb_primary_citation":
        {"pdbx_database_id_DOI": "10.1000/unknown", "pdbx_database_id_PubMed": 778899}}], HAVE, {})
    check(held3 == 1, "a PMID match counts as held when the DOI does not")
    _, held4, _ = px.crossref([{"rcsb_id": "9III", "rcsb_primary_citation":
        {"pdbx_database_id_DOI": "10.1000/unknown", "title": "A Held Title, By Name."}}], HAVE, {})
    check(held4 == 1, "a normalized title match counts as held")
    check(px.norm_title("A {Held} Title, By Name.") == "a held title by name",
          "titles normalize past braces, case and punctuation")

    # The whole point: one paper wanted by four beats a bulk deposition wanted by one.
    check(ranked[0][0] == "10.1000/wanted",
          f"ranked by citing papers, not by structure count (got {ranked[0][0]})")
    check(len(ranked[0][1]["ids"]) == 1 and len(ranked[0][1]["papers"]) == 4,
          "...even though the runner-up deposited three structures")
    check(len(ranked[1][1]["ids"]) == 3 and len(ranked[1][1]["papers"]) == 1,
          "the bulk deposition is grouped as one paper, ranked below")

    check(px.flat("A title\nsplit over\tlines") == "A title split over lines",
          "titles are flattened -- a newline in a title corrupted a TSV once")
    check(ranked[0][1]["title"] == "A title split over lines",
          "and crossref flattens them on the way in")

    print("\npdbrefs.py: an accession counts only when the text says it is one")
    import pdbrefs as pr

    got = pr.accessions_in("structures were taken from PDB ID 1ABC and PDB code: 2DEF.")
    check(set(got) == {"1ABC", "2DEF"}, f"the common cue forms are read ({sorted(got)})")

    # Papers gloss each entry as they list it; without stepping over the
    # parentheses the list ends at the first gloss.
    got = pr.accessions_in("such as PDB:1H2S (sensory rhodopsin II), 2A65 (a transporter), 1SU4 (an ATPase)")
    check(set(got) == {"1H2S", "2A65", "1SU4"},
          f"a glossed list keeps going past the first parenthetical ({sorted(got)})")

    # The trap that put a piece of software in the library's top ten structures.
    check(pr.accessions_in("prepared with PDB2PQR and pdb2gmx") == {},
          "an accession glued inside a word is not an accession")
    check(pr.accessions_in("prepared with PDB 2PQR59,60 as described") == {},
          "...nor when extraction splits that word with a space")

    # Shape alone matches years, and a bibliography is full of them.
    check(pr.accessions_in("Protein Data Bank, 1997, and see PDB 2001") == {},
          "years are not accessions even after a cue")

    # No cue, no accession -- which is what keeps mangled table cells out.
    check(pr.accessions_in("1SU44 rect 452 62,760 2A654 hexa 386") == {},
          "bare four-character tokens in a table are ignored")

    got = pr.accessions_in("deposited in the Protein Data Bank under accession code 6VXX")
    check(set(got) == {"6VXX"}, f"the deposition sentence form is read ({sorted(got)})")
    got = pr.accessions_in("see https://www.rcsb.org/structure/5FUU for details")
    check(set(got) == {"5FUU"}, f"an rcsb.org URL is read ({sorted(got)})")

    check(pr.accessions_in("PDB ID 1abc")["1ABC"] == 1, "accessions are normalized to upper case")

    print("\nfinding.py: a record is refused unless the quote is really there")
    import finding as fnd

    EXTRACT = (
        "---\nfrontmatter\n---\n\n"
        "<!-- p. 1 -->\n\nJournal of Things 12 (2020) 100-108 100\n"
        "The quick brown fox jumps over the lazy dog.\n\n"
        "<!-- p. 2 -->\n\nSome other text con\ufb01guration \u201cquoted\u201d here.\n"
        "Journal of Things 12 (2020) 100-108 101\n\n"
        "<!-- p. 3 -->\n\nThird page.\nJournal of Things 12 (2020) 100-108 102\n\n"
        "<!-- p. 4 -->\n\nFourth page.\nJournal of Things 12 (2020) 100-108 103\n"
    )

    check("quick brown fox" in fnd.page_text(EXTRACT, 1),
          "page_text returns the text under one marker")
    check("quick brown fox" not in (fnd.page_text(EXTRACT, 2) or ""),
          "and does not bleed into the next page")
    check(fnd.page_text(EXTRACT, 9) is None, "a missing marker page is None, not an exception")

    # Normalization: a quote must match across ligatures, curly quotes and wrapping.
    check(fnd.normalize("con\ufb01guration \u201cquoted\u201d")
          == fnd.normalize("configuration \"quoted\""),
          "ligatures and typographic quotes normalize to the same text")
    check(fnd.normalize("a\nb   c") == "a b c", "line wrapping does not defeat a quote")

    # The offset is DERIVED from recurring edge numbers, never taken on trust.
    check(fnd.derive_offset(EXTRACT) == (99, 4, ""),
          f"a running footer yields the offset ({fnd.derive_offset(EXTRACT)})")

    # A number that appears on every page but is not a page number gives a different
    # offset each time, so it never accumulates a majority.
    NOISE = EXTRACT.replace("Journal of Things 12 (2020) 100-108", "Journal of Things 12 (2020)")
    check(fnd.derive_offset(NOISE) is None or fnd.derive_offset(NOISE)[0] != 99
          or fnd.derive_offset(NOISE)[1] >= 3,
          "removing the page number does not invent one")

    # THE BUG THAT PROMPTED EDGE_CHARS AND THE TIE RULE (Kendrick1990Calculated,
    # Hamerton1996Molecular). A real running head at the page edge competes with
    # small integers -- figure numbers, section numbers -- deeper in the text. The
    # window used to be wide enough to reach them, and the tie-break then preferred
    # the SMALLER offset, which is the coincidence every time: a wrong journal page,
    # stated with a derivation behind it.
    FILLER = "lorem ipsum dolor sit amet " * 12          # pushes the decoys past EDGE_CHARS
    TRAP = "".join(
        f"<!-- p. {n} -->\n\nJ. Mater. Sci. 31 (1996) {310 + n}\n"
        f"{FILLER}\nsee Figure {n} and Table {n} for detail\n{FILLER}\n\n"
        for n in (1, 2, 3, 4))
    got = fnd.derive_offset(TRAP)
    check(got is not None and got[0] == 310,
          f"the running head wins over decoys deeper in the page (got {got})")

    # And when the two really are tied, no answer is the answer. Every page carries
    # the head once and the decoy once, so both offsets have identical support.
    TIED = "".join(f"<!-- p. {n} -->\n\n{610 + n}\n\n{n}\n" for n in (1, 2, 3, 4))
    check(fnd.derive_offset(TIED) is None,
          "two equally supported offsets yield None rather than the smaller one")

    # Guard against the fix being 'tighten until nothing derives': the plain case
    # above must still derive, and a head at the very end of the page must too.
    TRAILING = "".join(f"<!-- p. {n} -->\n\nbody text here\n{FILLER}\n{500 + n}\n"
                       for n in (1, 2, 3, 4))
    check(fnd.derive_offset(TRAILING) == (500, 4, ""),
          "a footer at the end of a long page is still found")

    # Two pages can agree by chance; the threshold demands a majority of pages.
    SHORT = "<!-- p. 1 -->\n\nx 5 y\n\n<!-- p. 2 -->\n\nx 6 y\n"
    check(fnd.derive_offset(SHORT) is None,
          "a two-page paper yields no offset rather than a coincidence")

    print("\nfinding.py: a printed page is not always an integer")

    # library, 2026-11-07. Ninarello2017Models is Phys. Rev. X 7, 021039; PRX
    # paginates by article number and the folio on its second page is 021039-2.
    # The derivation found that string -- the article-number pattern is the
    # oldest thing in derive_offset -- and then compared its own integer 2
    # against the operator's 021039-2 as STRINGS, so the only citable locator
    # the paper has was refused. Omitting --journal-page was no better: the
    # tool then wrote "printed 2" by itself.
    PRX = "".join(
        f"<!-- p. {n} -->\n\nSTRUCTURAL RELAXATION IN DEEPLY SUPERCOOLED ...\n"
        f"this is body text on page {n} of the article\n021039-{n}\n"
        for n in range(1, 6))
    got = fnd.derive_offset(PRX)
    check(got == (0, 5, "021039-"),
          f"an article-number folio reaches the locator whole (got {got})")

    # R863 is what J. Phys. Condens. Matter prints for a topical review, and 863
    # is not a page anyone can look up either. Same shape, different decoration.
    RPFX = "".join(f"<!-- p. {n} -->\n\nTopical Review\nR{862 + n}\nbody here\n"
                   for n in range(1, 6))
    check(fnd.derive_offset(RPFX) == (862, 5, "R"),
          f"a lettered folio keeps its letter (got {fnd.derive_offset(RPFX)})")

    # The decoration is a recurrence claim and is held to the same majority as
    # the offset. One page saying "p101" does not make the journal's folio
    # lettered -- and the letters must not change the offset either.
    ONEOFF = EXTRACT.replace("100-108 101", "100-108 p101")
    check(fnd.derive_offset(ONEOFF) == (99, 4, ""),
          f"a decoration on one page of four is not the folio ({fnd.derive_offset(ONEOFF)})")

    # read_folio is the ONE reader of these forms, which is the actual fix: the
    # derivation knew 021039-2 and the two checks could only parse integers.
    check(fnd.read_folio("863") == ("", 863), "a bare page reads as itself")
    check(fnd.read_folio("021039-2") == ("021039-", 2), "an article-number folio splits")
    check(fnd.read_folio(" R863 ") == ("R", 863), "a lettered folio splits")
    check(fnd.read_folio("E1234") == ("E", 1234), "and so does a PNAS E page")
    # Refused by name rather than guessed at. Keeping "whatever digits are
    # there" would read the page RANGE 12-15 as page 15, silently.
    check(fnd.read_folio("12-15") is None, "a page range is not a folio")
    check(fnd.read_folio("021039-2a") is None, "nor is a form nobody has seen")
    check(fnd.read_folio("") is None, "nor is nothing")

    # confirm_offset searches for what is PRINTED, not for the digits. Looking
    # for a bare 3 on a PRX page cannot work -- the guard before the match
    # refuses a digit preceded by a hyphen, which is every page of the paper --
    # so without the prefix the confirmer could only ever refuse, in a message
    # naming a cause it had not tested.
    check(fnd.confirm_offset(PRX, 2, 2, "021039-") is not None,
          "the folio is confirmed at a consistent position")
    check(fnd.confirm_offset(PRX, 2, 2) is None,
          "while its bare suffix is not findable at all -- the asymmetry that was the bug")
    check(fnd.confirm_offset(PRX, 2, 3, "021039-") is None,
          "and an off-by-one claim is still refused")

    print("\nfinding.py: the record stores the extract's characters, not the submitted ones")

    # library, filed 2026-11-04, reported 2026-11-07. `[24-27]` was submitted
    # against an extract reading `[24–27]`; the page check normalized the
    # difference away, PASSED, and wrote the submitted bytes into an
    # append-only record. A wrong page number is caught by the offset check.
    # This was caught by nothing.
    PG = "Earlier work on this system [24–27] showed, as noted, that it melts."
    check(fnd.extract_span(PG, "[24-27]") == "[24–27]",
          "an en dash submitted as a hyphen is stored as the extract has it")
    check(fnd.extract_span(PG, "showed, as noted, that it melts")
          == "showed, as noted, that it melts",
          "a quote the extract already matches is unchanged")
    check(fnd.extract_span(PG, "system [24-27] showed") == "system [24–27] showed",
          "the recovered span may start and end mid-sentence")
    # A quote usually stops just before a comma, so the first and last words are
    # a suffix and a prefix of the extract's own. Matching whole words only
    # would refuse this, and refusing is not better than storing the wrong bytes.
    check(fnd.extract_span(PG, "work on this system") == "work on this system",
          "a span ending inside the extract's own word is found")
    check(fnd.extract_span("The con\ufb01guration of the \u201csystem\u201d is fixed.",
                           'configuration of the "system"')
          == "con\ufb01guration of the \u201csystem\u201d",
          "ligatures and typographic quotes come back as the extract writes them")
    # Where the PDF broke the line is a fact about the PDF, not about the
    # sentence, and it is the one difference deliberately NOT preserved.
    check(fnd.extract_span("a quick brown\nfox jumps over", "quick brown fox jumps")
          == "quick brown fox jumps", "line wrapping is collapsed, not preserved")
    check(fnd.extract_span(PG, "not on this page at all") is None,
          "a quote that is not there has no span")
    check(fnd.extract_span(PG, "   ") is None, "and neither does an empty quote")

    # End to end, because the defect was in the WIRING. read_folio and
    # derive_offset each hold half the answer; main() compared a string to an
    # integer and called a difference of FORM a disagreement about the page.
    _fo = Path(tempfile.mkdtemp())
    (_fo / "text").mkdir()
    (_fo / "text" / "Ninarello2017Models.md").write_text(
        PRX.replace("<!-- p. 2 -->\n",
                    "<!-- p. 2 -->\nEarlier work [24\u201327] showed.\n"),
        encoding="utf-8")

    def _finding(*a):
        return subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                               "--out", str(_fo), "--key", "Ninarello2017Models",
                               "--question", "when does it relax?", "--page", "2",
                               "--quote", "Earlier work [24-27] showed.", "--dry-run", *a],
                              capture_output=True, text=True)

    r = _finding("--journal-page", "021039-2")
    check(r.returncode == 0 and "printed 021039-2 (offset +0" in r.stdout,
          f"the folio PRX prints is accepted and recorded whole ({(r.stdout + r.stderr).strip()[:140]!r})")
    check("> Earlier work [24\u201327] showed." in r.stdout,
          "and the quote goes in as the extract has it, not as submitted")
    check("stores the extract's wording" in r.stdout,
          "and the run says it substituted rather than doing it quietly")

    # The half that needed no operator at all: omitting --journal-page used to
    # write "printed 2", a locator nobody can look up, with nothing to flag it.
    r = _finding()
    check(r.returncode == 0 and "printed 021039-2 (offset +0" in r.stdout,
          f"the decorated form is written without being asked for ({(r.stdout + r.stderr).strip()[:140]!r})")

    r = _finding("--journal-page", "021039-3")
    check(r.returncode != 0 and "not 021039-3" in r.stderr,
          "a real disagreement about the page is still refused")
    check("is printed page 021039-2" in r.stderr,
          "and the refusal names the right folio in the operator's own form")

    r = _finding("--journal-page", "12-15")
    check(r.returncode != 0 and "not a folio this tool reads" in r.stderr,
          "a page range is refused by name rather than read as its last page")

    # A bare 2 is the right NUMBER in the wrong form, and the decoration rests
    # on the same majority the offset does, so the locator is completed and the
    # run says it was. Recording the submitted `2` would put a locator nobody
    # can look up into the record with a derivation standing behind it.
    r = _finding("--journal-page", "2")
    check(r.returncode == 0 and "printed 021039-2 (offset +0" in r.stdout,
          f"a bare number is completed to the folio the page carries ({(r.stdout + r.stderr).strip()[:140]!r})")
    check("rather than the submitted 2." in r.stdout,
          "and the completion is stated, not done quietly")

    r = _finding("--journal-page", "R2")
    check(r.returncode != 0 and "print marker p. 2 as 021039-2" in r.stderr,
          "two forms for one number is a disagreement, not a formatting difference")


    print("\nfinding.py: the reader of a findings file ships with its writer")

    # `library` replayed this corpus with a hand-written regex parser of a format
    # only this repo owns, and named the hazard before anyone hit it: when the
    # format changes, a parser living elsewhere matches FEWER records and reports
    # them as fine. The stale-record shape, with this tool's own output as the
    # stale file. So render_finding and parse_findings are inverses, and this is
    # what keeps them that way.
    _rec = fnd.render_finding(3, "2026-11-07", "does it melt?", "cfa",
                              "marker p. 2 \u00b7 printed 021039-2 (offset +0, derived from 5 pages)",
                              "Earlier work showed.", "Introduction")
    _got, _bad = fnd.parse_findings(_rec)
    check(_bad == [] and len(_got) == 1, f"a rendered record parses back ({_bad})")
    _r = _got[0]
    check((_r.ordinal, _r.kind, _r.date) == (3, "FINDING", "2026-11-07"),
          "the header round-trips")
    check(_r.question == "does it melt?" and _r.asked_by == "cfa"
          and _r.used_for == "Introduction", "and so do the fields")
    check(_r.quote == "Earlier work showed.", "and so does the quote")
    check(_r.locator.endswith("derived from 5 pages)"), "and so does the locator")

    # A record with no optional fields is the common shape and must round-trip too.
    _bare = fnd.render_finding(1, "2026-11-07", "q", "", "marker p. 1", "a quote", "")
    _g2, _b2 = fnd.parse_findings(_bare)
    check(_b2 == [] and _g2[0].asked_by == "" and _g2[0].used_for == "",
          "a record with no asked-by or used-for round-trips")

    # **A block the reader cannot read is a complaint, never a silent skip.**
    # That is the whole difference between this and the script it replaces: a
    # parser that drops what it does not recognize reports a corrupted file as a
    # clean one, and the count of what it parsed is the only thing that shows it.
    _junk = _rec.replace("question:  does it melt?", "asked:  does it melt?")
    _g3, _b3 = fnd.parse_findings(_junk)
    check(_g3 == [] and len(_b3) == 1 and "#3" in _b3[0],
          f"an unrecognized line is reported by name, not dropped ({_b3})")
    _noloc = fnd.render_finding(4, "2026-11-07", "q", "", "marker p. 1", "a quote", "")
    _noloc = _noloc.replace("locator:   marker p. 1\n", "")
    _g4, _b4 = fnd.parse_findings(_noloc)
    check(_g4 == [] and _b4 and "no locator" in _b4[0],
          f"a missing field is reported, not defaulted ({_b4})")
    _g5, _b5 = fnd.parse_findings("## 2 \u00b7 WHATEVER \u00b7 2026-11-07\nbody\n")
    check(_g5 == [] and len(_b5) == 1, f"an unknown record kind is a complaint ({_b5})")

    # CHECKED and RETRACTED carry the ordinal they are about, which is how
    # --replay can mark a disagreement the library already knows about.
    _g6, _b6 = fnd.parse_findings("## 5 \u00b7 RETRACTED \u00b7 2026-11-07 \u00b7 cfa\n"
                                  "re: 2 \u2014 wrong page\n")
    check(_b6 == [] and _g6[0].kind == "RETRACTED" and _g6[0].ref == 2
          and _g6[0].by == "cfa", f"a retraction names its target ({_g6})")

    # NOTE is the third append verb, added 0.66.0 because `library` had two real
    # records with nowhere to go: a PDB accession that turned out to be a typo,
    # and a figure read at 450 dpi. Neither is a check and neither is a
    # retraction, so both sessions appended prose and the parser refused the
    # file -- which turned --replay, the go/no-go this repo prescribes, red for
    # a reason unrelated to any paper.
    _note = fnd.render_note(3, "2026-12-22", 1, "cfa",
                            "Resolution: the code is a typo.\nThe real entry is 6ONH.")
    _g7, _b7 = fnd.parse_findings(_note)
    check(_b7 == [] and len(_g7) == 1 and _g7[0].kind == "NOTE",
          f"a rendered NOTE parses back ({_b7})")
    check((_g7[0].ordinal, _g7[0].ref, _g7[0].by) == (3, 1, "cfa"),
          "a NOTE names its target and its author")
    # The prose body is the whole point of the verb, so multi-line must survive
    # exactly: a resolution that loses its second line is worse than no verb.
    check(_g7[0].note == "Resolution: the code is a typo.\nThe real entry is 6ONH.",
          f"multi-line prose round-trips byte for byte ({_g7[0].note!r})")
    _g8, _b8 = fnd.parse_findings(fnd.render_note(2, "2026-12-22", 1, "", "one line"))
    check(_b8 == [] and _g8[0].by == "", "a NOTE with no author round-trips")

    # An empty note in an append-only file cannot be taken back out, so it is
    # refused at both ends -- here by the reader, and by --note-on at the writer.
    _g9, _b9 = fnd.parse_findings("## 2 \u00b7 NOTE \u00b7 2026-12-22\nre: 1\n")
    check(_g9 == [] and len(_b9) == 1 and "no prose" in _b9[0],
          f"a NOTE with no prose is a complaint, not an empty record ({_b9})")
    _g10, _b10 = fnd.parse_findings("## 2 \u00b7 NOTE \u00b7 2026-12-22\nsome prose\n")
    check(_g10 == [] and len(_b10) == 1 and "re: N" in _b10[0],
          f"a NOTE that names no target is a complaint ({_b10})")

    # **Loosening the NOTE body must not loosen the other two.** A NOTE takes
    # free prose; CHECKED and RETRACTED still take exactly one `re: N` line,
    # because their meaning is narrow and a reader relies on that. This is the
    # regression for the edit someone makes next.
    _g11, _b11 = fnd.parse_findings("## 5 \u00b7 CHECKED \u00b7 2026-12-22\n"
                                    "re: 2\n\nand then some prose\n")
    check(_g11 == [] and len(_b11) == 1 and "single 're: N' line" in _b11[0],
          f"a CHECKED record still refuses a prose body ({_b11})")

    print("\nfinding.py: --replay re-checks durable records and writes nothing")

    _rp = Path(tempfile.mkdtemp())
    (_rp / "text").mkdir()
    (_rp / "findings").mkdir()
    (_rp / "text" / "Ninarello2017Models.md").write_text(
        PRX.replace("<!-- p. 2 -->\n",
                    "<!-- p. 2 -->\nEarlier work [24\u201327] showed.\n"), encoding="utf-8")
    # one record right, one with a page the extract contradicts, one whose quote
    # drifted from the extract, and one already retracted.
    (_rp / "findings" / "Ninarello2017Models.md").write_text(
        fnd.HEADER.format(key="Ninarello2017Models")
        + "\n" + fnd.render_finding(1, "2026-11-07", "q1", "", "marker p. 2 \u00b7 printed "
                                     "021039-2 (offset +0, derived from 5 pages)",
                                     "Earlier work [24\u201327] showed.", "")
        + "\n" + fnd.render_finding(2, "2026-11-07", "q2", "", "marker p. 2 \u00b7 printed "
                                     "021039-9 (offset +7, derived from 5 pages)",
                                     "Earlier work [24\u201327] showed.", "")
        + "\n" + fnd.render_finding(3, "2026-11-07", "q3", "", "marker p. 2",
                                     "Earlier work [24-27] showed.", "")
        + "\n## 4 \u00b7 RETRACTED \u00b7 2026-11-07\nre: 2 \u2014 wrong page\n"
        + "\n" + fnd.render_finding(5, "2026-11-07", "q5", "", "marker p. 3 \u00b7 printed "
                                     "021039-8 (offset +5, derived from 5 pages)",
                                     "body text on page 3 of the article", ""),
        encoding="utf-8")

    _before = (_rp / "findings" / "Ninarello2017Models.md").read_bytes()
    _rr = subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                          "--out", str(_rp), "--replay"], capture_output=True, text=True)
    check((_rp / "findings" / "Ninarello2017Models.md").read_bytes() == _before,
          "--replay writes nothing, byte for byte")
    check(_rr.returncode == 1, f"and exits 1 when something LIVE disagrees ({_rr.returncode})")
    check("DISAGREES" in _rr.stdout and "#2" in _rr.stdout,
          "the record whose page the extract contradicts is named")
    check("[retracted]" in _rr.stdout,
          "and a record the library already retracted is marked, not hidden -- "
          "the tool disagreeing with a human is more interesting, not less")

    # **A retracted record is not a live problem.** These files are append-only,
    # so a repaired record disagrees with the tool forever. 0.51.0 reported
    # "7 disagreeing" and exited 1 over a corpus whose every disagreement had
    # been repaired weeks earlier -- the minted-key shape, in the tool whose
    # whole job is to be read, one day after shipping the fix for it.
    check("2 disagreeing with this tool about the printed page -- 1 live, 1 already "
          "retracted" in _rr.stdout,
          f"the count separates live from retracted ({_rr.stdout[-700:]!r})")
    # A reader who scrolls past repaired records to reach the live one stops
    # reading the report, so live rows come first.
    check(_rr.stdout.index("#5") < _rr.stdout.index("#2  [retracted]"),
          "and the live row prints before the retracted one")
    check("QUOTE DRIFT" in _rr.stdout and "#3" in _rr.stdout,
          "a stored quote that drifted from the extract is named too")
    check("1 of the 4 records carry a RETRACTED record" in _rr.stdout,
          f"the summary says what each number is a number OF ({_rr.stdout[-400:]!r})")
    check("0 block(s) this tool could not read in its own format" in _rr.stdout,
          "including the count that would show the reader going stale")
    check("4 FINDING records in 1 file(s)" in _rr.stdout,
          "and the total, so a shrinking parse cannot pass for a clean corpus")

    # A corpus whose every disagreement is repaired is a HEALTHY corpus and must
    # stop setting the exit status. Quote drift never sets it: every record
    # written before 0.50.0 may carry a folded character, so a standing
    # condition would pin the status at 1 until the last one is re-recorded.
    with (_rp / "findings" / "Ninarello2017Models.md").open("a", encoding="utf-8") as _fh:
        _fh.write("\n## 6 \u00b7 RETRACTED \u00b7 2026-11-07\nre: 5 \u2014 wrong page\n")
    _rr3 = subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                           "--out", str(_rp), "--replay"], capture_output=True, text=True)
    check(_rr3.returncode == 0 and "Nothing live." in _rr3.stdout,
          f"every disagreement retracted exits 0 and says so ({_rr3.returncode})")
    check("DISAGREES" in _rr3.stdout and "QUOTE DRIFT" in _rr3.stdout,
          "while still reporting both, because exit 0 is not the same as silence")

    # A findings file this tool did not write is reported rather than skipped.
    (_rp / "findings" / "Garbled2020Thing.md").write_text(
        "## 1 \u00b7 FINDING \u00b7 2026-11-07\nasked: who knows\n> a quote\n",
        encoding="utf-8")
    _rr2 = subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                           "--out", str(_rp), "--replay"], capture_output=True, text=True)
    check("UNREADABLE" in _rr2.stdout and "1 block(s) this tool could not read" in _rr2.stdout,
          "a file this tool did not write is a complaint with a count behind it")

    # **Two different failures, two different statuses** (0.66.0). Every
    # disagreement above is retracted by now, so the only thing wrong is a block
    # in this tool's own format -- a claim about a FILE, with no paper
    # implicated. `library` ran this as the go/no-go this repo prescribes, got a
    # bare 1 for two correct prose paragraphs, and had to grep the output to
    # learn whether any paper was involved.
    check(_rr2.returncode == 3,
          f"an unreadable block alone exits 3, not 1 ({_rr2.returncode})")
    check("Exit status: 0 nothing live; 1 a LIVE disagreement" in _rr2.stdout,
          "and the report states what each status means, so nobody has to filter")

    # And a live disagreement still wins, so the sharper signal is never masked
    # by the weaker one.
    (_rp / "findings" / "Ninarello2017Models.md").write_text(
        fnd.HEADER.format(key="Ninarello2017Models")
        + "\n" + fnd.render_finding(1, "2026-11-07", "q1", "", "marker p. 2 \u00b7 printed "
                                     "021039-9 (offset +7, derived from 5 pages)",
                                     "Earlier work [24\u201327] showed.", ""),
        encoding="utf-8")
    _rr4 = subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                           "--out", str(_rp), "--replay"], capture_output=True, text=True)
    check(_rr4.returncode == 1,
          f"a live disagreement outranks an unreadable block ({_rr4.returncode})")
    check("UNREADABLE" in _rr4.stdout and "DISAGREES" in _rr4.stdout,
          "and both are still listed, because one status is not one report")

    # **A NOTE settles nothing, which is the property that keeps the other two
    # verbs worth trusting.** It must not mark a finding checked by hand and
    # must not retract it; it is counted and then consulted for nothing. The
    # temptation when adding a third verb is to let it suppress a complaint,
    # and that would quietly spend the narrowness of CHECKED and RETRACTED.
    (_rp / "findings" / "Garbled2020Thing.md").unlink()
    (_rp / "findings" / "Ninarello2017Models.md").write_text(
        fnd.HEADER.format(key="Ninarello2017Models")
        + "\n" + fnd.render_finding(1, "2026-11-07", "q1", "", "marker p. 2 \u00b7 printed "
                                     "021039-9 (offset +7, derived from 5 pages)",
                                     "Earlier work [24\u201327] showed.", "")
        + "\n" + fnd.render_note(2, "2026-12-22", 1, "cfa",
                                 "Looked at this again; the page is as printed."),
        encoding="utf-8")
    _rr5 = subprocess.run([sys.executable, str(Path(__file__).parent / "finding.py"),
                           "--out", str(_rp), "--replay"], capture_output=True, text=True)
    check(_rr5.returncode == 1,
          f"a NOTE does not settle a live disagreement ({_rr5.returncode})")
    check("[checked by hand]" not in _rr5.stdout and "[retracted]" not in _rr5.stdout,
          "and does not mark the record checked or retracted")
    check("1 NOTE record(s), counted and consulted for nothing" in _rr5.stdout,
          f"while still being counted, so it is not invisible ({_rr5.stdout[-500:]!r})")
    check("1 FINDING records in 1 file(s)" in _rr5.stdout,
          "and a NOTE is not counted as a FINDING")

    shutil.rmtree(_rp, ignore_errors=True)
    shutil.rmtree(_fo, ignore_errors=True)

    print("\ncsl_year: the issue year, not the online one")
    from fromdoi import csl_year

    # The real shape of CHARMM36m's Crossref record: online Nov 2016, issue Jan 2017.
    check(csl_year({"published-online": {"date-parts": [[2016, 11, 7]]},
                    "published-print":  {"date-parts": [[2017, 1]]},
                    "issued":           {"date-parts": [[2016, 11, 7]]}}) == 2017,
          "published-print beats issued (the Advance Access case)")

    # Some records carry the issue date only under journal-issue.
    check(csl_year({"journal-issue": {"published-print": {"date-parts": [[2014]]}},
                    "issued": {"date-parts": [[2013, 11, 22]]}}) == 2014,
          "journal-issue.published-print is used when there is no published-print")

    # A preprint has no print date at all, and issued is then correct.
    check(csl_year({"issued": {"date-parts": [[2025, 7, 10]]}}) == 2025,
          "issued is the fallback for anything never printed")
    check(csl_year({"published-print": {"date-parts": [[2018]]},
                    "issued": {"date-parts": [[2018]]}}) == 2018,
          "agreement is not disturbed")
    check(csl_year({}) is None, "no date at all yields None, not a crash")
    check(csl_year({"issued": {"date-parts": [[None]]}}) is None,
          "a null date-part yields None")

    print("\nHTML entities from Crossref and the backend")
    # Real case: Crossref hands back "Molecular Systems Design &amp; Engineering".
    # Escaping without decoding first left "\\&amp;", which renders the entity
    # literally in the bibliography.
    check(mm.tex_escape("Molecular Systems Design &amp; Engineering")
          == r"Molecular Systems Design \& Engineering",
          "&amp; in a journal name decodes to a real ampersand")
    check(mm.tex_escape("ACS Applied Materials &amp; Interfaces")
          == r"ACS Applied Materials \& Interfaces",
          "the other affected journal name too")

    # Decoding must not stop a literal ampersand from being escaped.
    check(mm.tex_escape("Smith & Jones") == r"Smith \& Jones",
          "a literal & is still escaped")
    check(mm.tex_escape("AT&T") == r"AT\&T", "an & inside a word is still escaped")

    # Exactly one level, so a genuinely double-encoded string survives as text.
    check(mm.tex_escape("&amp;amp;") == r"\&amp;", "only one level of decoding is undone")

    check(mm.tex_escape("a &lt;b&gt; c") == "a <b> c", "&lt; and &gt; decode")
    check(mm.tex_escape("caf&eacute;") == "café", "named character entities decode")

    # URLs are emitted raw, so they carry their own decode -- a query string with
    # &amp; between parameters does not resolve when clicked.
    check(mm.html_decode("http://x/?a=1&amp;b=2") == "http://x/?a=1&b=2",
          "&amp; in a URL query string decodes")

    # `mendeley_edit.py` and its identifiers-merge tests were deleted on
    # 2026-11-13. `zotero_edit.py` is the live writer; its own merge is over
    # `creators`, because Zotero PATCHes scalars as a partial merge and that
    # is the one field where the guarantee stops. Tested further down.

    # Lin1999Effect: the footer is followed by a Wiley licence block of constant
    # length, so the printed page number sits ~410 characters from the end of
    # EVERY page -- outside any edge window, but in the same place every time.
    # The edge scan refuses, and refusing blocks a correct record: the operator's
    # only route was to drop --journal-page and lose the locator.
    BANNER = ("Downloaded from https://example.com/doi/10.1/x by Example University, "
              "Wiley Online Library on [21/09/2026]. See the Terms and Conditions "
              "on Wiley Online Library for rules of use; OA articles are governed "
              "by the applicable Creative Commons License")
    # The fixture carries BOTH sub-causes of the real failure: figure numbers that
    # vote for offset zero, and a licence block that pushes the true footer out of
    # the edge window. Either alone is survivable; together they produced a
    # confident "printed 8 (offset +0, derived from 7 pages)" -- silent, wrong, and
    # written into an append-only findings file.
    LIN = "".join(
        f"<!-- p. {n} -->\n\n{'body sentence here. ' * 12}Figure {n} shows the trend, "
        f"and Table {n} lists the values.\n{'more body text. ' * 12}\n"
        f"{1926 + n} LIN, SU, AND HONG\n{BANNER}\n\n"
        for n in range(1, 13))
    check(fnd.derive_offset(LIN) is None,
          f"no offset is invented from figure numbers when the footer is displaced "
          f"(got {fnd.derive_offset(LIN)})")
    check(fnd.confirm_offset(LIN, 8, 1934) is not None,
          "but the operator's own page number is confirmed by its consistent position")

    # The confirmation must be able to FAIL, or it is worse than no check at all.
    check(fnd.confirm_offset(LIN, 8, 1935) is None, "an off-by-one claim is not confirmed")
    check(fnd.confirm_offset(LIN, 8, 1933) is None, "nor is it off by one the other way")
    check(fnd.confirm_offset(LIN, 8, 8) is None, "nor a claim that the marker is the page")

    # A number that matches by coincidence moves around the page; a running head
    # does not. "Figure N" on marker N is the exact decoy that broke the old scan.
    SCATTER = "".join(
        f"<!-- p. {n} -->\n\n{'filler words here. ' * (3 * n)}Figure {n} shows the result.\n"
        f"{'more filler text. ' * (36 - 3 * n)}\n\n"
        for n in range(1, 13))
    check(fnd.confirm_offset(SCATTER, 8, 8) is None,
          "a number at a different place on every page confirms nothing")

    # And the tolerance is a real number, not a wish: a head that wanders further
    # than the bands between pages is not treated as the same place. The wander
    # has to be real in BOTH readings -- the body wraps onto more lines as it
    # grows, the way a text layer actually does, so the number moves in lines as
    # well as in characters. An earlier version of this decoy put the whole body
    # on one long line, which drifted the characters while pinning the number to
    # line 3 of every page -- that is a running head, and was passing only
    # because nothing yet counted lines.
    DRIFT = "".join(
        f"<!-- p. {n} -->\n\n" + "body.\n" * (10 + 25 * n) + f"{1926 + n}\n"
        + "tail padding.\n" * (2 + 20 * n) + "\n"
        for n in range(1, 13))
    check(fnd.confirm_offset(DRIFT, 8, 1934) is None,
          "a page number that drifts far between pages is not a running head")

    # The converse, and why LINE_BAND exists. Knight2015Memgen prints its running
    # head two lines from the end of all three pages, but the title page carries a
    # citation block below it, so the character distance reads 278 there against
    # 140 on the last page. One layout, two numbers, further apart than
    # POSITION_BAND -- and the operator's correct page number was refused.
    HEAD = "".join(
        f"<!-- p. {n} -->\n\n" + "body sentence.\n" * 20
        + f"{2896 + n} Knight and Hub\n"
        + "Downloaded from https://academic.oup.com/example by a user\n"
        + ("Bioinformatics, 31(17), 2015, 2897-2899 doi: 10.1093/example\n" if n == 1 else "")
        + "\n"
        for n in range(1, 4))
    check(fnd.confirm_offset(HEAD, 2, 2898) is not None,
          "a running head at a steady LINE is confirmed though the characters drift")
    check(fnd.confirm_offset(HEAD, 2, 2899) is None,
          "and that reading still refuses an off-by-one claim")

    print("\nzotero_attach: pairing, and the protocol it speaks")
    import zotero_attach as za

    # Two of Zotero's four link modes are storage-backed and this filter kept
    # one. 24 records in the library have an imported_url as their ONLY child --
    # application/pdf, a filename, md5 None, exactly the shape of an
    # imported_file awaiting bytes -- and they were skipped as bookmarks and
    # then reported as having nowhere to put a PDF.
    kids = [{"key": "A1", "data": {"linkMode": "imported_file", "filename": "x.pdf"}},
            {"key": "A2", "data": {"linkMode": "linked_url", "filename": None,
                                   "contentType": ""}},
            {"key": "A3", "data": {"linkMode": "imported_url", "filename": "y.pdf",
                                   "contentType": "application/pdf"}},
            {"key": "A4", "data": {"linkMode": "linked_file", "path": "/home/x/y.pdf",
                                   "filename": "y.pdf"}}]
    got_if = za.storage_attachments(kids)
    check([c["key"] for c in got_if] == ["A1", "A3"],
          f"imported_file AND imported_url can receive bytes ({[c['key'] for c in got_if]})")
    check("A2" not in [c["key"] for c in got_if],
          "a linked_url bookmark cannot: no filename, no content type")
    check("A4" not in [c["key"] for c in got_if],
          "and neither can a linked_file, whose bytes are on someone's disk "
          "and are not Zotero's to hold")

    # The case that used to become a confident WRONG pairing: one archived file,
    # one imported_file and one imported_url. The old filter saw a single
    # attachment and called it unambiguous. Now the arithmetic sees both, and
    # two .pdf candidates is a report rather than a coin flip.
    mixed = za.storage_attachments([
        {"key": "M1", "data": {"linkMode": "imported_file", "filename": "a.pdf"}},
        {"key": "M2", "data": {"linkMode": "imported_url", "filename": "b.pdf"}}])
    _p, prob_mixed = za.pair_attachments([Path("K9.pdf")], mixed)
    check(prob_mixed and "imported_url" in prob_mixed,
          f"a mixed-mode record is reported, and names the modes ({prob_mixed})")

    one_local = [Path("K1.pdf")]
    one_item = [{"key": "A1", "data": {"linkMode": "imported_file", "filename": "orig.pdf"}}]
    pairs, prob = za.pair_attachments(one_local, one_item)
    check(prob is None and pairs == [(one_local[0], one_item[0])],
          "one archived file and one attachment is unambiguous")

    # Distinct extensions on both sides: pairable without trusting any ordering.
    two_local = [Path("K1.pdf"), Path("K1-2.cif")]
    two_items = [{"key": "B2", "data": {"linkMode": "imported_file", "filename": "s.cif"}},
                 {"key": "B1", "data": {"linkMode": "imported_file", "filename": "p.pdf"}}]
    pairs2, prob2 = za.pair_attachments(two_local, two_items)
    check(prob2 is None, f"distinct extensions pair ({prob2})")
    check(dict((p_.name, it["key"]) for p_, it in pairs2) == {"K1.pdf": "B1", "K1-2.cif": "B2"},
          "and pair by extension, not by the order Zotero happened to return")

    # What it must REFUSE. A wrong pairing files one paper's PDF under another's
    # citation key -- silent, and very hard to find later.
    same = [Path("K1.pdf"), Path("K1-2.pdf")]
    same_items = [{"key": "C1", "data": {"linkMode": "imported_file", "filename": "a.pdf"}},
                  {"key": "C2", "data": {"linkMode": "imported_file", "filename": "b.pdf"}}]
    _p, prob3 = za.pair_attachments(same, same_items)
    check(prob3 and "unambiguous" in prob3,
          f"two PDFs on one record are reported, never guessed ({prob3})")
    _p, prob4 = za.pair_attachments(same, one_item)
    check(prob4 and "no unambiguous pairing" in prob4,
          f"two same-suffix files against one attachment is reported ({prob4})")

    # Counts are ALLOWED to differ. Cameron deleted five non-paper attachments
    # on 2026-10-01 and Zotero still holds a stub for each, so Bailey1967Crystal
    # is one archived .pdf against a .pdf and a .cif. One candidate is a match.
    stubbed = [{"key": "S1", "data": {"linkMode": "imported_file", "filename": "paper.pdf"}},
               {"key": "S2", "data": {"linkMode": "imported_file", "filename": "struct.cif"}}]
    pairs5, prob5b = za.pair_attachments([Path("Bailey1967Crystal.pdf")], stubbed)
    check(prob5b is None and [it["key"] for _p_, it in pairs5] == ["S1"],
          f"a deleted attachment's stub does not block the one that remains ({prob5b})")

    # But two PDFs against three attachments still cannot be told apart.
    two_pdfs = [Path("Shan2011How-2.pdf"), Path("Shan2011How-3.pdf")]
    three = stubbed + [{"key": "S3", "data": {"linkMode": "imported_file",
                                              "filename": "si.pdf"}}]
    _p, prob5c = za.pair_attachments(two_pdfs, three)
    check(prob5c and "no unambiguous pairing" in prob5c,
          f"two PDFs among three attachments is still reported ({prob5c})")

    # --pair-by-order is the deliberate guess, and only for equal counts.
    by_order, prob_bo = za.pair_attachments(same, same_items, by_order=True)
    check(prob_bo is None and [it["key"] for _p_, it in by_order] == ["C1", "C2"],
          "--pair-by-order pairs equal counts in archive order")
    _p, prob_bo2 = za.pair_attachments(two_pdfs, three, by_order=True)
    check(prob_bo2 is not None,
          "and refuses unequal counts even then: ordering cannot invent a file")
    _p, prob5 = za.pair_attachments(one_local, [])  # noqa: F841 -- read below
    check(prob5 and "no storage attachment left" in prob5,
          f"an archived file with nowhere to go is reported, not invented ({prob5})")
    check(za.pair_attachments([], one_item) == ([], None),
          "and a record with nothing archived is simply nothing to do")

    check(za.needs_upload({"data": {"filename": "x.pdf"}}), "no md5 means no bytes yet")
    check(not za.needs_upload({"data": {"filename": "x.pdf", "md5": "abc"}}),
          "an md5 means Zotero already holds it -- resumable by construction")

    check(za.upload_body("PRE", b"\x00bytes", "POST") == b"PRE\x00bytesPOST",
          "the upload body is exactly prefix + file + suffix")

    adir2 = tmp / "attach-order"
    adir2.mkdir()
    for name in ("Abrams2013Enhanced.pdf", "Abrams2013Enhanced-2.pdf",
                 "Abrams2013Enhanced-10.pdf", "Abrams2013Other.pdf",
                 "Vanommeslaeghe2009Charmm.-_charmm_g"):
        (adir2 / name).write_bytes(b"x")
    order = [p_.name for p_ in za.archived_for(adir2, "Abrams2013Enhanced")]
    check(order == ["Abrams2013Enhanced.pdf", "Abrams2013Enhanced-2.pdf",
                    "Abrams2013Enhanced-10.pdf"],
          f"attachments come back in archive order, 10 after 2 ({order})")
    check(all("Other" not in n for n in order),
          "and a different key that shares a prefix is not swept in")
    odd = za.archived_for(adir2, "Vanommeslaeghe2009Charmm")
    check([p_.name for p_ in odd] == ["Vanommeslaeghe2009Charmm.-_charmm_g"],
          f"a mangled extension is still that key's attachment 1 ({odd})")

    print("\nzotero_attach takes a pairing a person decided by hand")

    # 62 records cannot be paired by any rule and must not be guessed at.
    # --pair-by-order is a bulk guess that is wrong for some of them. What was
    # missing was any way to RECORD a decision, so they can be worked through a
    # few at a time with the reason kept beside the choice.
    pdir = tmp / "pairings"
    pstate = mm.mirror_state_dir(pdir)
    (pstate / "pairings.tsv").write_text(
        "# decided by hand after reading the filenames, 2026-10-02\n"
        "\n"
        "Won2001Influence\tZK1\t2026-10-02\tfilename names Won, not Shan\n"
        "Won2001Influence-2\tZK2\t2026-10-02\tthe supplement\n",
        encoding="utf-8")
    pm = za.load_pairings(pdir)
    check(pm == {"Won2001Influence": "ZK1", "Won2001Influence-2": "ZK2"},
          f"a stem and an attachment key are read back ({pm})")
    check(za.load_pairings(tmp / "no-such") == {}, "and no file is no pairings")

    wk = [{"key": "ZK1", "data": {"linkMode": "imported_file", "filename": "shan-ish.pdf"}},
          {"key": "ZK2", "data": {"linkMode": "imported_file", "filename": "won-ish.pdf"}}]
    wl = [Path("Won2001Influence.pdf"), Path("Won2001Influence-2.pdf")]
    check(za.pair_attachments(wl, wk)[1] is not None,
          "without a decision the record is still refused")
    wp, wprob = za.pair_attachments(wl, wk, explicit=pm)
    check(wprob is None and [it["key"] for _x, it in wp] == ["ZK1", "ZK2"],
          f"with one, it is paired exactly as written -- against what the "
          f"extensions and the ordering would both have said ({wprob})")

    # A typo here must STOP the record. This file is the one place a human
    # assertion overrides the tool's refusal to guess, so it is checked harder
    # than anything the tool decides for itself.
    _x, bad1 = za.pair_attachments(wl, wk, explicit={"Won2001Influence": "NOPE"})
    check(bad1 and "not a storage attachment on this record" in bad1,
          f"an attachment key that is not on the record is named, not ignored ({bad1})")

    (pstate / "pairings.tsv").write_text("A\tZK1\nB\tZK1\n", encoding="utf-8")
    import subprocess as _sp2
    rc = _sp2.run([sys.executable, "-c",
                   f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r});"
                   "import zotero_attach as z;"
                   f"z.load_pairings(__import__('pathlib').Path({str(pdir)!r}))"],
                  capture_output=True, text=True)
    check(rc.returncode != 0 and "one slot cannot take two files" in rc.stderr,
          f"two stems claiming one attachment stops the run ({rc.stderr.strip()[:80]})")

    (pstate / "pairings.tsv").write_text("JustAStem\n", encoding="utf-8")
    rc2 = _sp2.run([sys.executable, "-c",
                    f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r});"
                    "import zotero_attach as z;"
                    f"z.load_pairings(__import__('pathlib').Path({str(pdir)!r}))"],
                   capture_output=True, text=True)
    check(rc2.returncode != 0 and "need a stem and a Zotero attachment key" in rc2.stderr,
          "and a line missing its key stops it too -- unlike removed.tsv, where "
          "a bare stem is complete and tolerating it protects a file")

    # Partial coverage: decide one, let the rules settle the rest.
    half = [{"key": "H1", "data": {"linkMode": "imported_file", "filename": "a.pdf"}},
            {"key": "H2", "data": {"linkMode": "imported_file", "filename": "b.cif"}},
            {"key": "H3", "data": {"linkMode": "imported_file", "filename": "c.pdf"}}]
    hl = [Path("K5.pdf"), Path("K5-2.cif"), Path("K5-3.pdf")]
    hp, hprob = za.pair_attachments(hl, half, explicit={"K5-3": "H3"})
    check(hprob is None and [it["key"] for _x, it in hp] == ["H3", "H1", "H2"],
          f"one decision unblocks the two the extensions can then settle ({hprob})")

    cand = za.describe_candidates([adir2 / "Abrams2013Enhanced.pdf"], wk)
    text = "\n".join(cand)
    check("ZK1" in text and "shan-ish.pdf" in text and "imported_file" in text,
          f"the refusal prints the keys and filenames a decision needs\n{text}")

    print("\nzotero_attach counts records, not lines, and makes the total close")

    # The run on 8970622: 69 records with no archived file, 62 that could not be
    # paired, 61 of which also carried a --pair-by-order hint line. The old code
    # held all of that in ONE list and printed its len() as a record count: 123,
    # where the truth is 131. Under by 8, close enough to read as right, and in
    # the direction that hides records rather than inventing them.
    no_arch = [f"Rec{i} (Z{i})" for i in range(69)]
    unpaired = [(f"Bad{i} (Z{i}): 2 archived against 2", ["--pair-by-order would use: ..."])
                for i in range(61)]
    unpaired.append(("Shan2011How (ZS): 2 archived against 3", []))
    lines = za.summary_lines(uploaded=2608, existing=0, stranded_files=125,
                             withheld=0, total_archived=2733,
                             no_archive=no_arch, unpaired=unpaired)
    joined = "\n".join(lines)
    check("records that uploaded nothing: 131 = 69" in joined,
          f"the record count is 131, not the 123 that counting lines gave\n{joined}")
    check(len(unpaired) == 62 and "+ 62 that could not be paired" in joined,
          "and a hint line attached to a record does not become a record")

    # The file arithmetic must close, and the tool says whether it does rather
    # than leaving a reader to add it up.
    check("reconciles against 2733" in joined, f"a closing total says so\n{joined}")
    off = za.summary_lines(uploaded=10, existing=0, stranded_files=0, withheld=0,
                           total_archived=12, no_archive=[], unpaired=[])
    check(any("does NOT reconcile" in l_ and "2 unaccounted" in l_ for l_ in off),
          f"and a total that does not close is named, not rounded past ({off})")

    print("\nzotero_attach speaks the v3 upload protocol exactly")

    class FakeResp:
        def __init__(self, code=200, payload=None, headers=None):
            self.status_code, self._payload = code, payload or {}
            self.headers = headers or {}
        def json(self): return self._payload
        def raise_for_status(self):
            if self.status_code >= 400:
                raise AssertionError(f"HTTP {self.status_code}")

    class FakeSession:
        def __init__(self, replies): self.replies, self.calls = replies, []
        def post(self, url, data=None, headers=None, timeout=None):
            self.calls.append({"url": url, "data": data, "headers": headers or {}})
            return self.replies.pop(0)

    class FakeZ:
        def __init__(self, session): self.base, self.session = "https://api/users/9", session

    auth_payload = {"url": "https://s3/upload", "contentType": "multipart/form-data; boundary=x",
                    "prefix": "PRE", "suffix": "SUF", "uploadKey": "UK1"}
    sess = FakeSession([FakeResp(200, auth_payload)])
    w = za.ZoteroWriter(FakeZ(sess))
    got_auth = w.authorize("IT1", "paper.pdf", b"hello", 1700000000000)
    call = sess.calls[0]
    check(call["url"] == "https://api/users/9/items/IT1/file",
          f"authorization goes to the item's file endpoint ({call['url']})")
    check(call["headers"].get("If-None-Match") == "*",
          "with If-None-Match: * -- this attachment has no file yet")
    check(call["data"]["md5"] == _hashlib.md5(b"hello").hexdigest(),
          "the md5 is of the bytes being sent")
    check(call["data"]["filesize"] == 5 and call["data"]["mtime"] == 1700000000000,
          "filesize in bytes and mtime in MILLISECONDS, which the API insists on")
    check(got_auth["uploadKey"] == "UK1", "and the authorization is returned to the caller")

    check(za.upload_body(auth_payload["prefix"], b"hello", auth_payload["suffix"])
          == b"PREhelloSUF", "the body sent to S3 is the concatenation, not a re-encode")

    sess2 = FakeSession([FakeResp(204)])
    za.ZoteroWriter(FakeZ(sess2)).register("IT1", "UK1")
    check(sess2.calls[0]["data"] == {"upload": "UK1"},
          "registration carries only the upload key")
    check(sess2.calls[0]["headers"].get("If-None-Match") == "*",
          "and the same precondition, so a race cannot overwrite a file that arrived meanwhile")

    # 429 with Retry-After: 0 so the test does not sit there sleeping.
    sess3 = FakeSession([FakeResp(429, {}, {"Retry-After": "0"}),
                         FakeResp(200, auth_payload)])
    w3 = za.ZoteroWriter(FakeZ(sess3))
    again = w3.authorize("IT1", "paper.pdf", b"hello", 1)
    check(again["uploadKey"] == "UK1" and len(sess3.calls) == 2,
          f"a 429 is retried after Retry-After rather than failing the run ({len(sess3.calls)})")

    print("\nzotero_attach makes Zotero describe the file it is given")

    # Vanommeslaeghe2009Charmm: application/octet-stream for a complete PDF,
    # under the mangled filename it was imported with. Both crossed intact.
    bad = {"key": "V1", "version": 42,
           "data": {"linkMode": "imported_file",
                    "filename": "2010-CHARMM_general_force_field_biolo.-_charmm_g",
                    "contentType": "application/octet-stream"}}
    want = za.plan_metadata(bad, Path("Vanommeslaeghe2009Charmm.pdf"), True)
    check(want == {"filename": "Vanommeslaeghe2009Charmm.pdf",
                   "contentType": "application/pdf"},
          f"a mangled name and a wrong type are both corrected ({want})")

    good = {"key": "G1", "version": 7,
            "data": {"linkMode": "imported_file", "filename": "Abrams2013Enhanced.pdf",
                     "contentType": "application/pdf"}}
    check(za.plan_metadata(good, Path("Abrams2013Enhanced.pdf"), True) == {},
          "an attachment already describing itself correctly is left alone, "
          "so a re-run after a partial failure sends nothing")

    # Must REFUSE to invent a type. This function knows what a PDF looks like
    # and nothing else; guessing 'application/pdf' for bytes that are not one
    # is how a library acquires metadata nobody can trust.
    notpdf_item = {"key": "N1", "version": 3,
                   "data": {"linkMode": "imported_file", "filename": "old.avi",
                            "contentType": "video/x-msvideo"}}
    want_np = za.plan_metadata(notpdf_item, Path("Shan2011How.avi"), False)
    check(want_np == {"filename": "Shan2011How.avi"},
          f"a non-PDF is renamed but keeps its declared type ({want_np})")

    check(za.item_version({"version": 42, "data": {}}) == 42, "the item version is read")
    check(za.item_version({"data": {"version": 11}}) == 11, "from data when it is only there")
    check(za.item_version({"data": {}}) is None,
          "and is None when absent -- a PATCH without one is refused, not guessed")

    class FakePatchSession(FakeSession):
        def patch(self, url, json=None, headers=None, timeout=None):
            self.calls.append({"url": url, "json": json, "headers": headers or {}})
            return self.replies.pop(0)

    ps = FakePatchSession([FakeResp(204)])
    ok_patch = za.ZoteroWriter(FakeZ(ps)).patch_item("V1", 42, {"contentType": "application/pdf"})
    check(ok_patch is True, "a 204 is a successful patch")
    check(ps.calls[0]["url"] == "https://api/users/9/items/V1",
          f"PATCH addresses the item ({ps.calls[0]['url']})")
    check(ps.calls[0]["headers"].get("If-Unmodified-Since-Version") == "42",
          "carrying the version it read, so a concurrent edit wins instead of us")
    check(ps.calls[0]["json"] == {"contentType": "application/pdf"},
          "and sends ONLY the changed field -- Zotero leaves the rest untouched")

    ps2 = FakePatchSession([FakeResp(412)])
    check(za.ZoteroWriter(FakeZ(ps2)).patch_item("V1", 1, {"filename": "x.pdf"}) is False,
          "a 412 is reported as a conflict, never retried: a retry would "
          "overwrite whatever edit caused it")

    print("\na frozen mirror has to be able to say so")

    # mirror-status.md is written ONLY by a refresh. When refreshes stop it
    # freezes too -- still reading **ok** and "Everything in this folder is
    # current", forever, while the library's own CLAUDE.md tells every session
    # to check it before concluding a paper is absent. The line is not missing;
    # it is confidently wrong, and nothing rewrites it on its own.
    frz = tmp / "frozen"
    frz.mkdir()
    (frz / "mirror-status.md").write_text(
        "# Mirror status\n\n- last attempt: 2026-09-30 16:21 UTC — **ok** (0.3 min)\n"
        "- last successful run: 2026-09-30 16:21 UTC\n\n"
        "Everything in this folder is current as of the run above.\n",
        encoding="utf-8")
    info = {"retired_at": "2026-10-02T14:00:00+00:00",
            "reason": "the old backend retired; Zotero is the remote",
            "last_ok": "2026-09-30 16:21 UTC", "successor": "Zotero"}
    mm.write_retired_status(frz, info)
    frozen = (frz / "mirror-status.md").read_text(encoding="utf-8")
    check("FROZEN" in frozen and "2026-10-02 14:00" in frozen,
          "the banner names the date the mirror stopped")
    check("**ok**" not in frozen and "current as of the run above" not in frozen,
          "and the sentence that is now false is GONE, not left below the banner "
          "where a skimming reader would still meet it first")
    check("absence here is no longer evidence of absence" in frozen,
          "it states the consequence the library's CLAUDE.md depends on")
    check("still true" in frozen and "library.bib" in frozen,
          "and says what REMAINS valid, so a frozen mirror is not mistaken for "
          "a broken one -- the extracts are as quotable as they ever were")
    check("Zotero" in frozen, "the successor is named when one is given")

    check(mm.load_retired(frz) == {}, "a mirror with no marker is not retired")
    mm.save_json(mm.retired_marker(frz), info)
    check(mm.load_retired(frz)["reason"].startswith("the old backend retired"),
          "and the marker is what a later run reads to refuse")

    print("\nzotero_edit: creators is the list that gets replaced wholesale")
    import zotero_edit as ze

    item = {"itemType": "journalArticle", "title": "T", "volume": "80",
            "DOI": "10.1002/app.1171", "pages": "917-927",
            "creators": [{"creatorType": "author", "firstName": "K.", "lastName": "Won"},
                         {"creatorType": "editor", "firstName": "E.", "lastName": "Ed"}]}

    # The whole point. Zotero's PATCH is a top-level partial merge, so DOI and
    # ISSN are safe without any help -- but creators is a LIST, and sending one
    # replaces the list, editor included. The one field where Zotero's
    # `identifiers` against, one level down.
    patch, lines = ze.plan_patch(item, {"creators": [{"lastName": "Shan", "firstName": "J."}]})
    check([c["lastName"] for c in patch["creators"]] == ["Shan", "Ed"],
          f"an author edit replaces the author and KEEPS the editor "
          f"({[c['lastName'] for c in patch['creators']]})")
    check(patch["creators"][0]["creatorType"] == "author",
          "and an entry with no creatorType is an author")

    # Order IS the correction in 15 of this library's records.
    reordered = ze.merge_creators(
        [{"creatorType": "author", "lastName": "B"}, {"creatorType": "author", "lastName": "A"}],
        [{"lastName": "A"}, {"lastName": "B"}])
    check([c["lastName"] for c in reordered] == ["A", "B"],
          "the given order is used exactly, because order is the payload")

    # A corporate author must not be rewritten into first/last.
    corp = ze.norm_creator({"name": "IUPAC"})
    check(corp == {"creatorType": "author", "name": "IUPAC"},
          f"a single-field name stays single-field ({corp})")

    check(ze.plan_patch(item, {"volume": "80"})[0] == {},
          "a value already equal to Zotero's is skipped, so a re-run after a "
          "partial failure sends nothing")
    cleared, _l = ze.plan_patch(item, {"volume": None})
    check(cleared == {"volume": ""},
          f"an explicit null clears a scalar, since a merge that protects good "
          f"data must not make bad data undeletable ({cleared})")
    wiped, _l = ze.plan_patch(item, {"creators": None})
    check(wiped == {"creators": []}, f"and null on creators empties it ({wiped})")

    # Must REFUSE: Zotero returns every field valid for the item type, including
    # empty ones, so a name that is not already a key is a typo -- and a typo
    # sent to Zotero is ignored silently, which is a no-op dressed as an edit.
    import subprocess as _sp3

    def _ze(expr: str):
        return _sp3.run([sys.executable, "-c",
                         f"import sys; sys.path.insert(0, {str(Path(__file__).parent)!r});"
                         f"import zotero_edit as z; {expr}"],
                        capture_output=True, text=True)

    rc_f = _ze("z.plan_patch({'title': 'T'}, {'ttile': 'X'})")
    check(rc_f.returncode != 0 and "is not a field of this item type" in rc_f.stderr,
          f"an unknown field name stops the run ({rc_f.stderr.strip()[:70]})")

    # "the format ports unchanged" was claimed in this repo on 2026-10-02 and
    # was wrong. A file written in the MIRROR's field vocabulary -- the names
    # anyone reads off library.bib -- was rejected on its first record, which is
    # correct; but a refusal that does not say what to write instead is a dead
    # end, and the claim was the kind someone acts on with --yes.
    rc_m = _ze("z.plan_patch({'title': 'T'}, {'authors': []})")
    check(rc_m.returncode != 0 and "Zotero wants creators" in rc_m.stderr,
          f"the mirror's field name is named as one, with its translation "
          f"({rc_m.stderr.strip()[:70]})")
    rc_y = _ze("z.plan_patch({'title': 'T'}, {'year': 2001})")
    check(rc_y.returncode != 0 and "Zotero wants date" in rc_y.stderr,
          "and so is year -> date")

    # The worst of the shape mistakes: the mirror's person dict -- what
    # fromdoi.py produces and bib_entry consumes -- would be accepted as a
    # creator with empty names, and Zotero would store blank authors: an edit
    # that looks successful and destroys the field it meant to repair.
    rc_c = _ze("z.plan_patch({'creators': []}, "
               "{'creators': [{'first_name': 'J.', 'last_name': 'Shan'}]})")
    check(rc_c.returncode != 0 and "firstName/lastName" in rc_c.stderr,
          f"the mirror's person shape is refused, not stored as empty names "
          f"({rc_c.stderr.strip()[:70]})")
    ok_shape, _l = ze.plan_patch({"creators": []},
                                 {"creators": [{"firstName": "J.", "lastName": "Shan"}]})
    check(ok_shape["creators"][0]["lastName"] == "Shan",
          "while Zotero's own shape goes through")

    print("\nthe backend is threaded, not taken from the module constant")

    # CLAUDE.md names this as the rule a second backend will be tempted to
    # break. A Zotero run that used BACKEND would namespace every Zotero id as
    # the legacy one, miss all 2,739 existing entries, and assign brand-new
    # keys over the top of keys already cited in manuscripts.
    zdocs = [{"id": "ZKEY1", "type": "journal", "title": "A paper", "year": 2001,
              "source": "A Journal",
              "authors": [{"last_name": "Shan", "first_name": "J."}]}]
    kpath = tmp / "backend-keys.json"
    mm.save_json(kpath, {"zotero:ZKEY1": "Shan2001Existing"})
    km = mm.assign_citekeys(zdocs, kpath, backend="zotero")
    check(km["zotero:ZKEY1"] == "Shan2001Existing",
          f"an existing zotero: key is found and KEPT ({km.get('zotero:ZKEY1')})")
    check(len(km) == 1,
          f"and no second key is minted for the same paper ({sorted(km)})")

    # The failure it prevents, shown rather than asserted in prose: the SAME
    # records, read under a different backend's name, match nothing and mint a
    # whole second set of keys. Until 2026-11-13 a caller reached this by
    # omitting the argument; now the only way is to name the wrong backend, and
    # naming it is a thing a reviewer can see.
    mm.save_json(kpath, {"zotero:ZKEY1": "Shan2001Existing"})
    wrong = mm.assign_citekeys(zdocs, kpath, backend="mendeley")
    check(wrong.get("mendeley:ZKEY1") and len(wrong) == 2,
          f"naming the wrong backend gives the same record a SECOND key "
          f"({sorted(wrong)})")

    # qualify_map is deliberately NOT given the backend: a bare id means
    # the legacy backend's by definition, whatever run reads the file.
    bare = tmp / "bare-keys.json"
    mm.save_json(bare, {"abc123": "Old2001Key"})
    migrated = mm.assign_citekeys([], bare, backend="zotero")
    check("mendeley:abc123" in migrated,
          f"a bare id migrates to mendeley: even on a zotero run ({sorted(migrated)})")

    zkm = {"zotero:ZKEY1": "Shan2001Existing"}
    zout = tmp / "zbib"
    zout.mkdir()
    mm.write_bibtex(zdocs, zkm, zout, include_abstract=False, backend="zotero")
    check("@article{Shan2001Existing," in (zout / "library.bib").read_text(encoding="utf-8"),
          "write_bibtex resolves a zotero id through the right namespace")
    mm.write_index(zdocs, zkm, {}, {}, zout, backend="zotero")
    check("Shan2001Existing" in (zout / "index.md").read_text(encoding="utf-8"),
          "and so does write_index")

    print("\nzotero_push: the item type decides where the metadata can go")
    import zotero_push as zp

    # Zotero IGNORES an unknown field silently rather than refusing it, so a
    # value sent to a field the type does not have simply vanishes. The
    # template is the authoritative list, and anything with nowhere to go is
    # REPORTED -- which is how you find out a report has no volume rather than
    # wondering where the volume went.
    article_tpl = {"itemType": "journalArticle", "title": "", "creators": [],
                   "publicationTitle": "", "volume": "", "issue": "", "pages": "",
                   "date": "", "DOI": "", "ISSN": "", "abstractNote": "", "extra": ""}
    doc = {"type": "journal", "title": "A paper", "year": 2017,
           "source": "J. Chem. Theory Comput.", "volume": "13", "pages": "1-10",
           "authors": [{"first_name": "J.", "last_name": "Huang"}],
           "identifiers": {"doi": "10.1021/acs.jctc.1a", "issn": "1549-9618"}}
    item, dropped = zp.doc_to_zotero(doc, article_tpl)
    check(item["itemType"] == "journalArticle" and item["title"] == "A paper",
          "a journal article maps across")
    check(item["publicationTitle"] == "J. Chem. Theory Comput.",
          f"the venue goes to the field this TYPE uses ({item.get('publicationTitle')})")
    check(item["date"] == "2017", "the year is the issue year, as a date string")
    check(item["creators"][0] == {"creatorType": "author", "firstName": "J.",
                                  "lastName": "Huang"},
          f"creators are Zotero-shaped, not mirror-shaped ({item['creators'][0]})")
    check(item["DOI"] == "10.1021/acs.jctc.1a" and item["ISSN"] == "1549-9618",
          "identifiers are separate top-level fields here")
    check(dropped == [], f"and nothing was dropped ({dropped})")

    # A report has no volume and no publicationTitle. The values must be NAMED,
    # not quietly discarded -- the same defect that let a typed ISBN reach 103
    # journal articles.
    report_tpl = {"itemType": "report", "title": "", "creators": [], "date": "",
                  "institution": "", "reportNumber": "", "DOI": "", "extra": ""}
    rdoc = dict(doc, type="report")
    ritem, rdropped = zp.doc_to_zotero(rdoc, report_tpl)
    check("volume" not in ritem and "publicationTitle" not in ritem,
          "a report is not given fields it does not have")
    check(any("volume" in d for d in rdropped),
          f"and a volume is reported as having nowhere to go ({rdropped})")
    # 0.75.0. `library` filed a thesis whose university could not be stored:
    # VENUE_FIELD had no `thesis` and no `report` -- the two types the
    # grey-literature procedure EXISTS for -- so `source` fell through to the
    # default `publicationTitle`, which neither type has.
    check(ritem.get("institution") == "J. Chem. Theory Comput.",
          f"a report's venue is its institution ({ritem.get('institution')})")
    thesis_tpl = {"itemType": "thesis", "title": "", "creators": [], "date": "",
                  "university": "", "place": "", "extra": ""}
    titem, _td = zp.doc_to_zotero(
        {"type": "thesis", "title": "A thesis", "authors": [],
         "source": "Iowa State University"}, thesis_tpl)
    check(titem.get("university") == "Iowa State University",
          f"and a thesis's venue is its university ({titem.get('university')})")

    # **The read path already knew and the write path did not.**
    # `zotero_source` fills `institution` from `university or institution or
    # assignee`, and `write_bibtex` turns it into `school` for a thesis -- so
    # a university came DOWN from Zotero and nothing could put one UP.
    iitem, _id = zp.doc_to_zotero(
        {"type": "thesis", "title": "A thesis", "authors": [],
         "institution": "Drexel University"}, thesis_tpl)
    check(iitem.get("university") == "Drexel University",
          f"the mirror's own `institution` field now round-trips "
          f"({iitem.get('university')})")

    # Both land on ONE Zotero field, so order would decide the answer. The
    # first placed stands and the second is REPORTED -- never overwritten,
    # because which one won would depend on the order of calls inside
    # doc_to_zotero, which is not something a reader of the output could know.
    citem, cdropped = zp.doc_to_zotero(
        {"type": "thesis", "title": "A thesis", "authors": [],
         "institution": "Drexel University", "source": "MS thesis, Iowa"},
        thesis_tpl)
    check(citem.get("university") == "Drexel University",
          f"where both are given, `institution` is the more specific claim "
          f"and wins ({citem.get('university')})")
    check(any("already holds" in d and "MS thesis" in d for d in cdropped),
          f"and the one that lost is reported, not silently overwritten "
          f"({cdropped})")

    # A type with no venue in the map must not INVENT one, and the message
    # must name the map rather than the item type. The old default said
    # "thesis has no publicationTitle" -- true about the type, misleading
    # about the cause, because the venue had a home in `university` and
    # nothing had looked. `library` lost a round to that sentence.
    pat_tpl = {"itemType": "patent", "title": "", "creators": [], "date": "",
               "assignee": "", "extra": ""}
    xitem, xdropped = zp.doc_to_zotero(
        {"type": "patent", "title": "A patent", "authors": [],
         "source": "Some venue"}, pat_tpl)
    check("publicationTitle" not in xitem,
          "an unmapped type is not given a guessed publicationTitle")
    check(any("no field was tried" in d for d in xdropped),
          f"and the message says the MAP is what is missing ({xdropped})")

    # arXiv has no field of its own; Zotero's own translators use extra, which
    # is where zotero_source reads it back from.
    pre_tpl = {"itemType": "preprint", "title": "", "creators": [], "date": "",
               "repository": "", "DOI": "", "extra": ""}
    pdoc = {"type": "working_paper", "title": "A preprint", "year": 2025,
            "source": "arXiv", "authors": [],
            "identifiers": {"arxiv": "2507.07887"}}
    pitem, _pd = zp.doc_to_zotero(pdoc, pre_tpl)
    check(pitem.get("repository") == "arXiv",
          f"a preprint's venue is its repository ({pitem.get('repository')})")
    check("arXiv: 2507.07887" in pitem.get("extra", ""),
          f"and the arXiv id goes to extra, round-tripping with zotero_source "
          f"({pitem.get('extra')!r})")
    import zotero_source as _zs
    check(_zs.norm_arxiv(pitem["extra"]) == "2507.07887",
          f"and the rescue path reads that id straight back out "
          f"({_zs.norm_arxiv(pitem['extra'])})")

    check(zp.TO_ZOTERO_TYPE["journal"] == "journalArticle"
          and zp.TO_ZOTERO_TYPE["working_paper"] == "preprint",
          "the type map is the inverse of the one the reader uses")
    # Out and back: every type this writes must be one the reader recognizes,
    # or a record pushed today reads as `generic` on the next refresh.
    unknown = [m for m, z_ in zp.TO_ZOTERO_TYPE.items()
               if z_ not in _zs.ITEM_TYPES and z_ != "document"]
    check(not unknown,
          f"every type it writes is one zotero_source reads back ({unknown})")
    check(_zs.ITEM_TYPES[zp.TO_ZOTERO_TYPE["conference_proceedings"]]
          == "conference_proceedings",
          "and a type survives the round trip unchanged")

    print("\nzotero_delete: the dangerous deletion is the sibling you did not list")
    import zotero_delete as zd

    # The library session's first ask, and the right one. Deleting
    # Frankel1998Hiva/b/c is only correct if Frankel1998Hiv is still there --
    # a fact about the records you are NOT naming.
    entries = {
        "Frankel1998Hiv":  {"title": "{HIV-1 Tat: from gene to therapy}"},
        "Frankel1998Hiva": {"title": "{HIV-1 Tat: from gene to therapy}"},
        "Frankel1998Hivb": {"title": "HIV-1 Tat: from gene to therapy"},
        "Other2001Paper":  {"title": "Something else entirely"},
    }
    sibs = zd.siblings(entries, "Frankel1998Hiva")
    check(sibs == ["Frankel1998Hiv", "Frankel1998Hivb"],
          f"siblings are found by TITLE, not by the shape of the key ({sibs})")
    check("Other2001Paper" not in sibs, "and a different paper is not a sibling")
    check(zd.siblings(entries, "Other2001Paper") == [],
          "a record with no twin has no siblings")
    check(zd.siblings({"K": {"title": ""}}, "K") == [],
          "and an empty title matches nothing, rather than matching everything")

    # Braces and punctuation must not make two copies of one title look
    # different -- the bib brace-protects some titles and not others.
    check(zd.norm_title("{HIV-1 Tat: from gene to therapy}")
          == zd.norm_title("HIV-1 Tat: from gene to therapy"),
          "brace protection and punctuation do not split a duplicate set")

    # The correction to the spec: a byte-less attachment is NOT one with
    # md5: None. That field says the item records no file; on 2026-10-02 1,060
    # attachments said that and Zotero served bytes for every one.
    class FakeFileSession:
        def __init__(self, codes): self.codes, self.asked = codes, []
        def get(self, url, timeout=None, allow_redirects=None):
            self.asked.append(url)
            code = self.codes.get(url.rsplit("/", 2)[-2], 200)
            class R:
                status_code = code
                def raise_for_status(self):
                    if self.status_code >= 400:
                        raise AssertionError(f"HTTP {self.status_code}")
            return R()

    class FakeZD:
        def __init__(self, codes):
            self.base, self.session = "https://api/users/9", FakeFileSession(codes)

    zf = FakeZD({"GONE": 404, "HERE": 200})
    check(not zd.has_bytes(zf, "GONE"), "a 404 from the file endpoint is a stub")
    check(zd.has_bytes(zf, "HERE"), "and a 200 is not, whatever md5 says")
    check(any("/file" in u for u in zf.session.asked),
          f"the FILE endpoint is what gets asked ({zf.session.asked[:1]})")

    import io, contextlib

    # --- 0.76.0: a delete that leaves derived files behind, unnamed.
    # `library`, 2026-12-23: deleting a misfiled attachment left
    # text/Hartmann2014American.md holding 27 KB of a different paper, and
    # index.md went on reporting `yes` because that column is file existence.
    # The closing line said "Nothing in pdf/, text/ or citekeys.json was
    # touched", which was true and was the defect.
    with tempfile.TemporaryDirectory() as td:
        dout = Path(td)
        for sub in ("text", "citations", "pdf", "findings"):
            (dout / sub).mkdir()
        (dout / "text" / "Hartmann2014American.md").write_text("body", encoding="utf-8")
        (dout / "citations" / "Hartmann2014American.md").write_text("refs", encoding="utf-8")
        (dout / "text" / "Hartmann2014American-2.md").write_text("si", encoding="utf-8")
        (dout / "findings" / "Hartmann2014American.md").write_text("q", encoding="utf-8")
        dstate = {"files": {
            "zotero:VHNE24MZ": {"stem": "Hartmann2014American", "status": "ok"},
            "zotero:SECOND77": {"stem": "Hartmann2014American-2", "status": "ok"},
            "zotero:NOSTEM00": {"status": "failed"},
        }}

        got = zd.derived_from(dout, dstate, "VHNE24MZ")
        names = sorted(f"{q.parent.name}/{q.name}" for q in got["paths"])
        check(names == ["citations/Hartmann2014American.md",
                        "text/Hartmann2014American.md"],
              f"the extract AND the citations file derived from it are named ({names})")
        check(got["state_key"] == "zotero:VHNE24MZ",
              "and the state.json key, which is the only record of provenance")
        check(got["finding"] is not None,
              "a findings/ file over that extract is surfaced")
        check(got["finding"] not in got["paths"],
              "but it is NEVER a removal target -- hand-written and append-only")

        # The unit error 0.71.1 was about, in the other direction: a suffixed
        # stem is a different file from the record's first attachment, and
        # citations/ is citation-key-keyed so there is none for it.
        si = zd.derived_from(dout, dstate, "SECOND77")
        sinames = [f"{q.parent.name}/{q.name}" for q in si["paths"]]
        check(sinames == ["text/Hartmann2014American-2.md"],
              f"a suffixed stem finds its own extract and no other ({sinames})")
        check(si["finding"] is None,
              "and no findings file, rather than the first attachment's")

        # No stem recorded: say so. Guessing <citekey>.md is right for a
        # record's first attachment and wrong for every other one.
        bare = zd.derived_from(dout, dstate, "NOSTEM00")
        check(bare["stem"] == "" and bare["paths"] == [],
              "an entry with no recorded stem names no file rather than guessing")
        check(bare["state_key"] == "zotero:NOSTEM00",
              "though its state key is still named")
        unknown = zd.derived_from(dout, dstate, "NEVERSEEN")
        check(unknown["state_key"] == "" and unknown["paths"] == [],
              "and an attachment the mirror never recorded yields nothing at all")

        # The archive is found under whatever extension it was written with.
        (dout / "pdf" / "Hartmann2014American.cif").write_text("x", encoding="utf-8")
        cif = zd.derived_from(dout, dstate, "VHNE24MZ", "orig.cif")
        check(any(q.name == "Hartmann2014American.cif" for q in cif["paths"]),
              "a non-PDF archive is named too -- a .pdf-only lookup under-reports")

        # Naming is NOT conditional on the flag: that is the whole repair.
        buf = io.StringIO()
        # WITH the filename, the way main() builds it: the attachment's own
        # `filename` is what tells find_archived which extension to try, and
        # leaving it out quietly drops the .cif from the list.
        orphans = [("VHNE24MZ",
                    zd.derived_from(dout, dstate, "VHNE24MZ", "orig.cif"))]
        check(len(orphans[0][1]["paths"]) == 3,
              "the extract, its citations file and the archive, all three")
        with contextlib.redirect_stdout(buf):
            n = zd.prune_derived(dout, dout / ".mirror" / "deleted-X.json",
                                 orphans, False)
        said = buf.getvalue()
        check(n == 0 and (dout / "text" / "Hartmann2014American.md").exists(),
              "without --prune-derived nothing is removed")
        check("text/Hartmann2014American.md" in said,
              "but the file is NAMED anyway -- the defect was the silence")
        check("--prune-state-only" in said,
              "and the state key comes with the command that clears just it")

        # The order is copy ALL, manifest, THEN unlink. 0.70.1 shipped the
        # other one: extracts rewritten before the manifest existed.
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            n = zd.prune_derived(dout, dout / ".mirror" / "deleted-X.json",
                                 orphans, True)
        bdir = dout / ".mirror" / "deleted-X-derived"
        check(n == 3, f"all three derived files are removed ({n})")
        check(not (dout / "text" / "Hartmann2014American.md").exists(),
              "the extract is gone")
        check((bdir / "text" / "Hartmann2014American.md").read_text() == "body",
              "and its bytes are in the backup, which is why removing it is safe")
        check((bdir / "manifest.tsv").exists(),
              "the manifest is durable before the act, not written after it")
        check((dout / "findings" / "Hartmann2014American.md").exists(),
              "findings/ survives a --prune-derived -- it is never a target")
        check((dout / "text" / "Hartmann2014American-2.md").exists(),
              "and so does the sibling attachment's extract, which is live")

    # A manifest that must exist even when an unlink dies, the 0.70.1 shape.
    with tempfile.TemporaryDirectory() as td:
        dout = Path(td)
        (dout / "text").mkdir()
        (dout / "text" / "A.md").write_text("a", encoding="utf-8")
        dstate = {"files": {"zotero:K1": {"stem": "A"}}}
        orphans = [("K1", zd.derived_from(dout, dstate, "K1"))]
        real_unlink = Path.unlink
        def boom(self, *a, **k):
            raise OSError("disk went away")
        Path.unlink = boom
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                zd.prune_derived(dout, dout / ".mirror" / "deleted-Y.json",
                                 orphans, True)
            check(False, "an unlink failure propagates")
        except OSError:
            check(True, "an unlink failure propagates")
        finally:
            Path.unlink = real_unlink
        bdir = dout / ".mirror" / "deleted-Y-derived"
        check((bdir / "manifest.tsv").exists(),
              "and the manifest is already on disk when it does")
        check((bdir / "text" / "A.md").read_text() == "a",
              "with the copy beside it -- nothing is unlinked before both exist")

    # --- 0.76.0: --prune-state-only narrows the stale set, never widens it.
    import zotero_source as _zsn
    _stale = ["zotero:AAA", "zotero:BBB", "zotero:CCC"]
    hit, miss = _zsn.narrow_stale(_stale, ["BBB"], "zotero")
    check(hit == ["zotero:BBB"] and miss == [],
          f"a named id prunes only itself ({hit})")
    hit, miss = _zsn.narrow_stale(_stale, ["zotero:CCC"], "zotero")
    check(hit == ["zotero:CCC"],
          "the namespaced spelling is accepted too, not treated as a typo")
    hit, miss = _zsn.narrow_stale(_stale, ["LIVE1"], "zotero")
    check(hit == [] and miss == ["LIVE1"],
          "an id this run still LISTS is not in the stale set, so it is refused")
    check(all(k in _stale for k in
              _zsn.narrow_stale(_stale, ["AAA", "LIVE1"], "zotero")[0]),
          "the flag can only ever subset what stale_state_entries judged dead")

    print("\nfinding.py: the bib vetoes a derivation, it never makes one")
    import finding as _fd

    # Garau2003Dual, library 2026-10-06. A publisher download stamp on every
    # page put small integers at the trailing edge, where a running footer
    # sits. +4 took one vote on each of three pages from three UNRELATED
    # numbers (05, 06, 7) and beat the true +2226.
    garau = (
        "<!-- p. 1 -->\nDual Binding Mode of s-Triazine\n05 Org. Lett. 2003 2227\n"
        "article-pdf/5/13/2227/ol034650u.pdf by DREXEL UNIV user on 06 October 2026\n"
        "<!-- p. 2 -->\ntrobenzene and s-tetrazine 06\n"
        "article-pdf/5/13/2227/ol034650u.pdf by DREXEL UNIV user on 06 October 2026\n"
        "<!-- p. 3 -->\ndecreases on going from complex 1 to 3\n7 Org. Lett. 2003 2229\n"
        "article-pdf/5/13/2227/ol034650u.pdf by DREXEL UNIV user on 06 October 2026\n")
    bad = _fd.derive_offset(garau)
    check(bad is not None and bad[0] == 4,
          f"the edge scan still prefers three coincidences ({bad})")
    # ... and the bib refuses the answer rather than replacing it. Two attempts
    # at replacing it -- 0.31.0 by first page, 0.31.1 by range -- each traded
    # one wrong locator for another, 10 fixed against 15 broken on library's
    # replay of 148 real findings. A veto cannot do that.
    check(_fd.outside_pages(2 + bad[0], (2227, 2229)),
          "marker 2 under that offset is page 6, which the article does not contain")
    check(not _fd.outside_pages(2228, (2227, 2229)),
          "while the operator's own 2228 is inside it")

    # The case no derivation can answer: a 17-page arXiv preprint attached to a
    # record whose pages are the published 15-page range. The extract is not
    # the document the pages describe, so every offset is wrong and refusing is
    # the only correct output. 0.31.1 emitted "printed 110".
    check(_fd.outside_pages(6, (102, 116)),
          "a preprint's own page 6 is refused against a published 102-116")

    # **A lone page number is not a one-page article.** It is an article number
    # -- 126606, 012005, MDPI's 1219 -- or a truncated range. Reading it as the
    # range N-N cost library nine good offsets and four refused records.
    bibdir = tmp / "findbib"
    bibdir.mkdir(parents=True, exist_ok=True)
    (bibdir / "library.bib").write_text(
        "@article{Garau2003Dual,\n  pages   = {2227--2229},\n}\n\n"
        "@article{Bai2024Development,\n  pages   = {126606},\n}\n\n"
        "@article{NoPages2001Thing,\n  title = {{No pages}},\n}\n", encoding="utf-8")
    check(_fd.bib_page_range(bibdir, "Garau2003Dual") == (2227, 2229),
          "a real range is read as one")
    check(_fd.bib_page_range(bibdir, "Bai2024Development") is None,
          "an article number constrains NOTHING -- it is not the range 126606-126606")
    check(_fd.bib_page_range(bibdir, "NoPages2001Thing") is None,
          "and a record with no pages field yields None, not a guess")
    check(_fd.bib_page_range(bibdir, "Absent1999Key") is None,
          "as does a key the bib does not hold")
    check(not _fd.outside_pages(1, None),
          "with no range there is nothing to veto, so an offset stands")

    print("\nstem_conflict: the file name against the DOI the text gives")
    import identify as _ib

    # A browser names a downloaded file after the WHOLE DOI, prefix included.
    # The guard compared such a stem against only the DOI's suffix -- the part
    # after the slash -- so "10.1002sici..." could never be found in it and
    # every browser-named file read as its own name disagreeing with its own
    # text. Reported 2026-10-05 by library as a title-matching failure; the
    # title matched at 1.00 overlap with the phrase found, and this refused it.
    long_doi = "10.1002/(sici)1097-4628(19970404)64:1<167::aid-app15>3.0.co;2-1"
    check(not _ib.stem_conflict("10.1002_(SICI)1097-4628(19970404)64", long_doi),
          "a file named for the whole DOI does not conflict with it")
    check(not _ib.stem_conflict("10.1038_387527a0", "10.1038/387527a0"),
          "nor does the simple case of the same thing")
    # Cameron's browser truncated that name at the ':'. A stem that is a PREFIX
    # of the real DOI is a shortened name, not a different paper -- and the
    # page-1 title check is what actually vouches for it.
    check(not _ib.stem_conflict("10.1002_(SICI)1097-4628(19970404)", long_doi),
          "a truncated name is a prefix, not a disagreement")

    # The guard still has to fire, or it is not a guard. A downloaded issue scan
    # beginning on the previous article's last page is why it exists.
    check(_ib.stem_conflict("science.1116480", "10.1038/387527a0"),
          "a stem naming a genuinely different DOI still conflicts")
    check(_ib.stem_conflict("10.1126_science.1116480", "10.1038/387527a0"),
          "and so does a full DOI naming a different paper")
    check(not _ib.stem_conflict("doyle1996", "10.1038/387527a0"),
          "an ordinary human file name has no opinion at all (four digits is a "
          "YEAR, and requiring four refused most of a forty-four file batch)")
    check(not _ib.stem_conflict("casino", "10.1038/387527a0"),
          "and neither does a name with no digit run")

    # A PUBLISHER'S OWN DOWNLOAD NAME MAKES NO CLAIM ABOUT WHICH PAPER THIS IS.
    # Elsevier's default is built from the PII -- a different identifier for
    # the same article, sharing no characters with the DOI, so it can never
    # match by containment and every Elsevier download was refused as its own
    # name disagreeing with its own text. library, 2026-10-05, hours after the
    # browser-full-DOI case: two failures of one assumption, that a five-digit
    # run means the stem is a DOI suffix.
    check(not _ib.stem_conflict("1-s2.0-S2211124720314170-main",
                                "10.1016/j.celrep.2020.108428"),
          "an Elsevier PII download name is not a conflict with the DOI")
    check(not _ib.stem_conflict("1-s2.0-S0032386199006163-main",
                                "10.1016/s0032-3861(99)00616-3"),
          "including when the PII and the DOI DO share digits")

    # And the exclusion must not become a hole: the default for an
    # unrecognized stem stays "conflict", because the case this guard exists
    # for -- a correctly named file whose page 1 is the previous article's
    # tail -- leaves nothing in the stem to recognize either.
    check(_ib.stem_conflict("1-s2-0-notatemplate-12345", "10.1038/387527a0"),
          "a name that merely resembles the template is still judged")

    # eLife, reported by library 2026-12-16: a correct DOI extracted and then
    # discarded by the NAME check. It fails for the opposite reason to
    # Elsevier's -- the name agrees with the DOI (`elife-83241` against suffix
    # `eLife.83241`, same word, same article number) and the comparison still
    # misses, because the normalizer strips hyphens and keeps dots.
    check(not _ib.stem_conflict("elife-83241-v2", "10.7554/eLife.83241"),
          "an eLife download name is not a conflict with its own DOI")
    check(not _ib.stem_conflict("elife-83241-v2-supp1", "10.7554/eLife.83241"),
          "nor is an eLife supplement name")
    check(not _ib.stem_conflict("elife-09560", "10.7554/eLife.09560"),
          "nor the bare five-digit form")

    # BOTH DIRECTIONS, which is what library asked for by name. An exclusion
    # that only ever accepts is not a test of the exclusion -- it is a test
    # that the function can return False. The template must keep refusing a
    # stem that names a DIFFERENT paper.
    check(_ib.stem_conflict("elife-83241-v2", "10.7554/eLife.55555"),
          "but an eLife name against ANOTHER eLife DOI is still a conflict")
    check(_ib.stem_conflict("elifesciences-83241", "10.1038/387527a0"),
          "and a near-miss of the eLife template is still judged")

    # A refusal must name the test that refused. "None matched the text on
    # page 1" was this function's summary for the whole loop, so a file whose
    # TITLE matched perfectly got a message pointing at the title check.
    _rd, _pt = _ib.resolve_doi, _ib.pdf_text
    try:
        _ib.resolve_doi = lambda d: {"doi": d, "title": "Some other paper"}
        _ib.pdf_text = lambda _p, n=2: "10.1038/387527a0 Some other paper"
        cdir = tmp / "stemconflict"
        cdir.mkdir(parents=True, exist_ok=True)
        # The name is DOI-suffix-shaped but is not itself extractable as a DOI,
        # so the DOI comes from the TEXT -- which is the only route the name
        # check guards. A DOI written into the file name is trusted outright.
        conflicting = cdir / "science.1116480.pdf"
        conflicting.write_bytes(pdf_bytes)
        _m, _d, why_c = _ib.identify(conflicting)
        check(_m is None and "file name and the text name different papers" in why_c,
              f"a name/text disagreement says so, instead of blaming page 1 ({why_c})")
        check("page 1 was never the problem" in why_c,
              "and says outright which test did NOT fail, because that is the one "
              "a reader will otherwise go and investigate")
    finally:
        _ib.resolve_doi, _ib.pdf_text = _rd, _pt

    print("\nzotero_inbox: the only thing here that creates a Zotero item")
    import zotero_inbox as zi

    # Re-running, or filing the same download twice, must attach nothing. Two
    # attachments on one record is ordinary, so nothing downstream would flag a
    # duplicate -- it has to be refused here or not at all.
    body_bytes = b"%PDF-1.4 the paper"
    import hashlib as _h
    kids = [{"key": "AT1", "data": {"linkMode": "imported_file",
                                    "md5": _h.md5(body_bytes).hexdigest()}},
            {"key": "AT2", "data": {"linkMode": "imported_file", "md5": "0" * 32}}]
    check(zi.already_attached(kids, body_bytes) == "AT1",
          "a file whose bytes are already attached is recognized")
    check(zi.already_attached(kids, b"%PDF-1.4 something else") == "",
          "and a different file is not")
    check(zi.already_attached([], body_bytes) == "",
          "a record with no attachments has nothing to duplicate")

    zdir = tmp / "zinbox"
    zstate = mm.mirror_state_dir(zdir)
    mm.save_json(zstate / "citekeys.json", {"zotero:ZK9": "Shan2001Influence",
                                            "mendeley:m9": "Shan2001Influence"})
    check(zi.zotero_key_for(zdir, "Shan2001Influence") == "ZK9",
          "a citation key resolves through citekeys.json to the ZOTERO half")
    check(zi.zotero_key_for(zdir, "Nothing2001Here") == "",
          "and an unknown key resolves to nothing, rather than to a foreign id")

    # What it must refuse. Each of these is a library that is WRONG rather than
    # a library that is missing something.
    notpdf = zdir / "notapdf.pdf"
    notpdf.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 64)
    key_, why_ = zi.plan_one(zdir, notpdf, "", "", {}, True)
    check(key_ == {} and "not a PDF" in why_,
          f"a file that is not a PDF by its bytes is refused ({why_})")

    blank = zdir / "blank.pdf"
    blankdoc = _fitz.open()
    blankdoc.new_page()
    blank.write_bytes(blankdoc.tobytes())
    key_b, why_b = zi.plan_one(zdir, blank, "", "", {}, True)
    check(key_b == {} and "no readable text" in why_b,
          f"a scan with no text layer is refused, because one filed silently "
          f"looks complete and cannot be quoted ({why_b})")

    # --key skips identification, which is the whole point of having it: the
    # operator has decided, and the tool does not second-guess a decision it
    # could not have made itself.
    real = zdir / "real.pdf"
    real.write_bytes(pdf_bytes)
    key_f, why_f = zi.plan_one(zdir, real, "Shan2001Influence", "", {}, True)
    check(key_f == {"citekey": "Shan2001Influence"} and "--key" in why_f,
          f"--key names the record and skips identification ({key_f}, {why_f})")
    key_i, why_i = zi.plan_one(zdir, real, "", "FABXX33S", {}, True)
    check(key_i == {"item": "FABXX33S"} and "--item" in why_i,
          f"--item names a record with no citation key yet ({key_i}, {why_i})")

    # A dry run of the create branch has to show what it would create. Its
    # first live dry run said only "NEW record for 10.1023/a:1013735103120" --
    # the one fact the operator could already check. What they could not see
    # was the title, authors, venue and year about to be written, which is what
    # a person actually reviews before approving a create.
    _fd, _it = zi.from_doi, zi.item_template
    try:
        zi.from_doi = lambda d: {
            "type": "journal", "title": "The toughening of cyanate-ester polymers",
            "authors": [{"first_name": "A. J.", "last_name": "Kinloch"},
                        {"first_name": "A. C.", "last_name": "Taylor"}],
            "year": 2002, "source": "Journal of Materials Science",
            "volume": "37", "issue": "3", "pages": "433-460",
            "identifiers": {"doi": d, "issn": "0022-2461"}}
        zi.item_template = lambda t: {"itemType": t, "title": "", "creators": [],
                                      "date": "", "publicationTitle": "",
                                      "volume": "", "issue": "", "pages": "",
                                      "DOI": "", "extra": "", "abstractNote": ""}
        item_p, dropped_p = zi.record_for("10.1023/a:1013735103120")
        check(item_p.get("title") == "The toughening of cyanate-ester polymers"
              and item_p.get("date") == "2002"
              and item_p.get("publicationTitle") == "Journal of Materials Science",
              f"record_for builds the item a create would send ({item_p})")
        check(len(item_p.get("creators") or []) == 2
              and item_p["creators"][0]["lastName"] == "Kinloch",
              "with the creators a reviewer needs to see")
        check(any("issn" in d.lower() for d in dropped_p),
              f"and names what the item type has nowhere to put ({dropped_p})")

        import io, contextlib
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            zi.describe_item(item_p, dropped_p)
        shown = buf.getvalue()
        for want in ("journalArticle", "Kinloch", "Journal of Materials Science",
                     "2002", "10.1023/a:1013735103120"):
            check(want in shown, f"the dry run prints {want!r}")
    finally:
        zi.from_doi, zi.item_template = _fd, _it

    # ---- filing a paper the library does not have, in one pass ----------
    # Requested by library on 2026-10-05 (Cameron): a new paper took two full
    # refreshes, one to mint the citation key and one to extract the text.
    #
    # `identify` is stubbed because it calls Crossref and this suite is
    # offline. What is NOT stubbed is the decision underneath -- which of the
    # three outcomes a file gets -- and that is the part that can file one
    # paper's PDF under another paper's record.
    _real_identify, _real_existing = zi.identify, zi.existing_document
    try:
        msg_ = {"title": ["A brand new paper"]}

        zi.identify = lambda _p: (msg_, "10.1234/new", "first pages")
        zi.existing_document = lambda *_a, **_k: ""
        plan_n, why_n = zi.plan_one(zdir, real, "", "", {}, True)
        check(plan_n == {"create": "10.1234/new"} and "NEW record" in why_n,
              f"a DOI no record holds becomes a record to create ({plan_n})")

        # The case the old script got wrong. A record pushed since the last
        # refresh has NO citation key, so library.bib cannot answer for it --
        # and "not in library.bib" used to mean "not in the library".
        plan_p, why_p = zi.plan_one(zdir, real, "", "",
                                    {"10.1234/new": "PUSHED01"}, True)
        check(plan_p == {"item": "PUSHED01"} and "not yet in library.bib" in why_p,
              f"a record pushed since the last refresh is ATTACHED to, not "
              f"duplicated ({plan_p}, {why_p})")

        # And the same DOI once the mirror has caught up resolves the ordinary
        # way, so the Zotero lookup never overrides library.bib.
        zi.existing_document = lambda *_a, **_k: "New2024Paper"
        plan_c, _ = zi.plan_one(zdir, real, "", "",
                                {"10.1234/new": "PUSHED01"}, True)
        check(plan_c == {"citekey": "New2024Paper"},
              f"once the mirror knows it, the citation key wins ({plan_c})")

        # The negative library asked for: identification refused, so nothing is
        # created. The refusal has to short-circuit the create branch, not be
        # weighed against it.
        zi.existing_document = lambda *_a, **_k: ""
        zi.identify = lambda _p: (None, "", "the first page does not match the "
                                            "title that DOI resolves to")
        plan_r, why_r = zi.plan_one(zdir, real, "", "", {}, True)
        check(plan_r == {} and "does not match" in why_r,
              f"a page-1 mismatch creates nothing and files nothing ({why_r})")

        # A title-only identification cannot create a record: there is no DOI
        # to build one from, and guessing the metadata is how a library gets a
        # second record for a paper it already has.
        zi.identify = lambda _p: (msg_, "", "first pages")
        plan_t, why_t = zi.plan_one(zdir, real, "", "", {}, True)
        check(plan_t == {} and "without a DOI" in why_t,
              f"no DOI means no creation, however confident the title is ({why_t})")

        # --no-create restores the refusal the script shipped with.
        zi.identify = lambda _p: (msg_, "10.1234/new", "first pages")
        plan_x, why_x = zi.plan_one(zdir, real, "", "", {}, False)
        check(plan_x == {} and "--no-create" in why_x,
              f"--no-create brings back the old refusal ({why_x})")

        # ---- the grey-literature sidecar, both directions ---------------
        # `library`, 2026-12-23, filing a 2009 MS thesis: a PDF with a valid
        # sidecar, no DOI and no existing record was REFUSED, so the
        # procedure <out>/CLAUDE.md documents for DTIC/NTIS reports, theses
        # and SAMPE proceedings could never create anything -- none of those
        # classes has a DOI, which is the entire reason the sidecar exists.
        #
        # `read_sidecar` is deliberately NOT stubbed anywhere below: the
        # sidecar is a real file beside a real PDF, because "is there a
        # sidecar" is a question about the filesystem and stubbing it would
        # test the stub.
        side_f = real.with_suffix(".json")
        sidecar = {"type": "thesis",
                   "title": "Evaluation of bisphenol E cyanate ester",
                   "year": 2009, "doi": "", "authors":
                       [{"first_name": "A.", "last_name": "Lio"}],
                   "source": "MS thesis, Drexel University",
                   "volume": "", "issue": "", "pages": ""}
        side_f.write_text(json.dumps(sidecar), encoding="utf-8")
        try:
            zi.identify = lambda _p: (sidecar, "", f"sidecar {real.stem}.json")
            plan_s, why_s = zi.plan_one(zdir, real, "", "", {}, True)
            check(plan_s.get("create_doc") == sidecar,
                  f"a sidecar with no DOI CREATES the record ({plan_s})")
            check("sidecar" in why_s and "NEW record" in why_s,
                  f"and says the sidecar is where it came from ({why_s})")

            # The whole sidecar goes into the approval, not a flag saying one
            # was used. An approval is for what the person READ, and with a
            # sidecar the hand-written metadata IS what they read -- so an
            # edit to it between the dry run and --yes has to read as a
            # changed plan even though the PDF's bytes are untouched.
            rec = zi.plan_record(real, plan_s)
            moved = dict(sidecar, title="Something else entirely")
            check(zi.plan_departure(real, {"create_doc": moved},
                                    {real.name: rec}) != "",
                  "editing the sidecar after the dry run is a departure")
            check(zi.plan_departure(real, {"create_doc": json.loads(
                      json.dumps(sidecar))}, {real.name: rec}) == "",
                  "and the unedited one survives the JSON round trip")

            # --no-create still refuses it, and in its OWN words: the old
            # "cannot be created without a DOI" would be the wrong reason.
            plan_sn, why_sn = zi.plan_one(zdir, real, "", "", {}, False)
            check(plan_sn == {} and "--no-create" in why_sn
                  and "without a DOI" not in why_sn,
                  f"--no-create refuses a sidecar for the right reason ({why_sn})")
        finally:
            side_f.unlink()

        # The case the gate was built for is UNCHANGED: no sidecar, no DOI,
        # a title match only. And the refusal now reports its provenance --
        # it used to assert "by title alone" over hand-written metadata that
        # had been read correctly and rejected downstream, which is the
        # stronger warrant described as the weaker one.
        zi.identify = lambda _p: (msg_, "", "crossref title match")
        plan_t2, why_t2 = zi.plan_one(zdir, real, "", "", {}, True)
        check(plan_t2 == {} and "crossref title match" in why_t2,
              f"a title-only match still creates nothing, and says how it was "
              f"identified ({why_t2})")
        check("by title alone" not in why_t2,
              "the refusal does not assert a provenance it did not check")

        # A sidecar that is not valid JSON refuses ONE file by name. Uncaught,
        # the RuntimeError took the whole sweep down -- under --yes, mid-loop,
        # after earlier files had already been uploaded.
        bad_f = real.with_suffix(".json")
        bad_f.write_text("{not json", encoding="utf-8")
        try:
            zi.identify = _real_identify
            plan_bad, why_bad = zi.plan_one(zdir, real, "", "", {}, True)
            check(plan_bad == {} and "not valid JSON" in why_bad,
                  f"a malformed sidecar refuses its own file, not the run "
                  f"({why_bad})")
        finally:
            bad_f.unlink()

        # The sidecar's fields reach Zotero through the SAME builder a
        # looked-up record uses, so the dry run prints it the same way and
        # the field-drop report is the same report. `item_template` is the
        # one network call in that path and is stubbed; nothing else is.
        _real_tmpl = zi.item_template
        try:
            zi.item_template = lambda t: {"itemType": t, "title": "",
                                          "date": "", "publisher": "",
                                          "creators": []}
            item_s, dropped_s = zi.record_from_doc(sidecar)
            check(item_s.get("itemType") == "thesis"
                  and item_s.get("title") == sidecar["title"]
                  and item_s.get("date") == "2009"
                  and item_s["creators"][0]["lastName"] == "Lio",
                  f"the sidecar's own fields become the record ({item_s})")
            check(any("MS thesis" in d for d in dropped_s),
                  f"and a field the type cannot hold is REPORTED, the way "
                  f"Zotero would discard it silently ({dropped_s})")

            # THE SIDECAR WINS EVEN WHEN IT CARRIES A DOI -- Cameron,
            # 2026-12-23. `library`'s argument: this library has a documented
            # class of records whose publisher metadata holds only the FIRST
            # author, stale Elsevier, and that is exactly who hand-writes a
            # sidecar for a paper that DOES have a DOI. Overriding their
            # fields with the lookup they were working around inverts the
            # point of writing one.
            with_doi = dict(sidecar, doi="10.1234/thesis", isbn="978-0-000",
                            type="report")
            got = zi.sidecar_doc(with_doi)
            check(got["identifiers"] == {"doi": "10.1234/thesis",
                                         "isbn": "978-0-000"},
                  f"a sidecar's top-level identifiers move to where "
                  f"doc_to_zotero reads them ({got.get('identifiers')})")
            # Silent, and invisible to the `dropped` report: a value that
            # never reaches doc_to_zotero is not one it declined to place, so
            # nothing appears either way. isbn and issn are the same line of
            # code and the same drop, closed at the same time.
            zi.item_template = lambda ty: {"itemType": ty, "title": "",
                                           "DOI": "", "ISBN": "", "date": "",
                                           "creators": []}
            item_d, _ = zi.record_from_doc(got)
            check(item_d.get("DOI") == "10.1234/thesis"
                  and item_d.get("ISBN") == "978-0-000",
                  f"and they reach the item ({item_d})")
            # An `identifiers` block written out longhand wins over the
            # shorthand key: it is the more specific thing to have written.
            spelled = zi.sidecar_doc(dict(with_doi,
                                          identifiers={"doi": "10.5555/long"}))
            check(spelled["identifiers"]["doi"] == "10.5555/long",
                  "a longhand identifiers block is not overwritten")

            # A sidecar key nothing reads is NAMED. `library` wrote "doi" and
            # it was dropped on the way to `identifiers`; they wrote
            # "institution" and nothing read it. Both were reasonable keys,
            # both vanished without a word, and both were found by a person
            # noticing an absence in the finished record. A sidecar is
            # hand-written, so a plausible-but-unread key is the NORMAL
            # failure here, and the dry run is the only place to catch it.
            unread = zi.unread_sidecar_keys(
                dict(sidecar, institution="Iowa State", note="a reminder",
                     titel="a typo"))
            check(unread == ["note", "titel"],
                  f"an unread sidecar key is named, and `institution` is no "
                  f"longer one of them ({unread})")
            check(zi.unread_sidecar_keys(sidecar) == [],
                  "and a sidecar of only known keys reports nothing")

            # The dry run must SHOW a venue it placed. `library`'s report
            # read `venue : (none)` over a thesis -- correct then, and the
            # report disagreeing with the item it describes now.
            import io, contextlib
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                zi.describe_item({"itemType": "thesis", "title": "A thesis",
                                  "university": "Iowa State University"}, [])
            check("Iowa State University" in buf.getvalue(),
                  f"a dry run shows a thesis's university as its venue "
                  f"({buf.getvalue()!r})")
        finally:
            zi.item_template = _real_tmpl

        # And the plan: a sidecar WITH a DOI is still built from the sidecar,
        # never looked up.
        side_f.write_text(json.dumps(dict(sidecar, doi="10.1234/thesis")),
                          encoding="utf-8")
        try:
            zi.identify = lambda _p: (sidecar, "10.1234/thesis",
                                      f"sidecar {real.stem}.json")
            zi.existing_document = lambda *_a, **_k: ""
            plan_sd, _ = zi.plan_one(zdir, real, "", "", {}, True)
            check("create_doc" in plan_sd and "create" not in plan_sd
                  and plan_sd["create_doc"]["identifiers"]["doi"]
                  == "10.1234/thesis",
                  f"a sidecar with a DOI is built from the sidecar, not "
                  f"looked up ({plan_sd})")

            # **The duplicate checks still run FIRST**, which is what keeps
            # "the sidecar wins" from meaning "the sidecar gets its own
            # copy". Both directions, because a second record for a paper
            # the library already holds is the expensive failure here.
            plan_sz, _ = zi.plan_one(zdir, real, "", "",
                                     {"10.1234/thesis": "INZOT01"}, True)
            check(plan_sz == {"item": "INZOT01"},
                  f"a sidecar whose DOI Zotero already holds ATTACHES "
                  f"({plan_sz})")
            zi.existing_document = lambda *_a, **_k: "Report2009Thesis"
            plan_sk, _ = zi.plan_one(zdir, real, "", "", {}, True)
            check(plan_sk == {"citekey": "Report2009Thesis"},
                  f"and one the mirror already knows resolves to its key "
                  f"({plan_sk})")
        finally:
            side_f.unlink()
            zi.existing_document = lambda *_a, **_k: ""
    finally:
        zi.identify, zi.existing_document = _real_identify, _real_existing

    # ---- a sidecar is not a candidate for filing -----------------------
    # The inbox glob is `glob("*")`, so until 0.73.0 every sidecar was planned,
    # refused as "not a PDF by its bytes", and counted in `skipped` -- the
    # documented procedure required putting a file in the inbox that the inbox
    # then complained about, on every run, forever.
    with tempfile.TemporaryDirectory() as td:
        sdir = Path(td) / "inbox"
        sdir.mkdir()
        for n in ("Thesis.pdf", "Thesis.json", "Stray.json", "Report.pdf"):
            (sdir / n).write_text("x", encoding="utf-8")
        here = sorted(sdir.glob("*"))
        paired = zi.paired_sidecars(here)
        check(paired == {"Thesis.json"},
              f"a .json beside its PDF is that PDF's sidecar ({paired})")
        check("Stray.json" not in paired,
              "a .json with no PDF beside it is NOT paired -- nobody has "
              "accounted for it, so it still needs a person")
        # Paired by NAME, never by content: whether the JSON parses is the
        # PDF's problem and is reported against the PDF. A pairing that
        # depended on parsing would make a BROKEN sidecar vanish from the
        # listing instead of being reported.
        (sdir / "Thesis.json").write_text("{not json", encoding="utf-8")
        check(zi.paired_sidecars(sorted(sdir.glob("*"))) == {"Thesis.json"},
              "a sidecar that does not parse is still its PDF's sidecar")
        left = zi.still_needing_a_person(sdir.parent, {"Thesis.pdf"})
        check("Thesis.json" not in left and "Stray.json" in left
              and "Report.pdf" in left,
              f"a filed PDF's sidecar is not reported as unhandled, and a "
              f"stray one is ({left})")

    # ---- --yes files what the dry run listed, and nothing else ----------
    # 2026-10-14: a non-paper PDF landed in <out>/inbox/ between library's dry
    # run and its --yes. Both runs reported correctly; they were reading
    # different sets of files. The approval is for a LIST, not a directory.
    approved_pdf = zdir / "approved.pdf"
    approved_pdf.write_bytes(pdf_bytes)
    manifest = {approved_pdf.name: zi.plan_record(approved_pdf,
                                                  {"citekey": "Shan2001Influence"})}
    check(zi.plan_departure(approved_pdf, {"citekey": "Shan2001Influence"},
                            manifest) == "",
          "a file whose bytes and decision are both what the dry run showed is "
          "filed")

    intruder = zdir / "intruder.pdf"
    intruder.write_bytes(pdf_bytes)
    drift_new = zi.plan_departure(intruder, {"citekey": "Shan2001Influence"},
                                  manifest)
    check("appeared afterwards" in drift_new,
          f"a file that appeared after the dry run is refused ({drift_new})")

    swapped = zdir / "approved.pdf"
    swapped.write_bytes(pdf_bytes + b"\n% a different download\n")
    drift_bytes = zi.plan_departure(swapped, {"citekey": "Shan2001Influence"},
                                    manifest)
    check("bytes have changed" in drift_bytes,
          f"and so is one whose bytes were replaced under the same name "
          f"({drift_bytes})")
    swapped.write_bytes(pdf_bytes)

    drift_plan = zi.plan_departure(approved_pdf, {"create": "10.1234/new"},
                                   manifest)
    check("now it would do" in drift_plan and "create" in drift_plan,
          f"and so is one the same bytes would now do something ELSE with -- "
          f"the approval was for the decision, not just the file ({drift_plan})")
    check(zi.plan_departure(approved_pdf, {}, manifest) != "",
          "including a file that would now be skipped, which is reported rather "
          "than passed over in silence")

    # A refusal recorded by the dry run stays a refusal, and does not read as
    # drift: nothing is filed either way, and a spurious warning teaches the
    # operator to ignore these.
    refused_m = {"x.pdf": {"md5": _h.md5(b"x").hexdigest(), "plan": {}}}
    xpdf = zdir / "x.pdf"
    xpdf.write_bytes(b"x")
    check(zi.plan_departure(xpdf, {}, refused_m) == "",
          "a file the dry run refused, still refused, is not reported as drift")

    # The record itself: written where the mirror's other bookkeeping lives, so
    # it travels with the library rather than with the machine.
    pf = zi.write_inbox_plan(zdir, manifest, False)
    # The flags that change what an approval MEANS are recorded with it. --local
    # decides whether the bytes reach Zotero at all, so a plan approved under one
    # setting must not be executed under the other.
    saved_plan = json.loads(pf.read_text(encoding="utf-8"))
    check(saved_plan.get("local") is False,
          "a dry run records whether it was a --local run")
    pf_local = zi.write_inbox_plan(zdir, manifest, False, True)
    check(json.loads(pf_local.read_text(encoding="utf-8")).get("local") is True,
          "and records it the other way round too")
    zi.write_inbox_plan(zdir, manifest, False)
    check(pf == mm.mirror_state_dir(zdir) / "inbox-plan.json" and pf.exists(),
          f"the dry run's record lands in .mirror/ ({pf})")
    saved_plan = mm.load_json(pf, {})
    check(saved_plan.get("files") == manifest
          and saved_plan.get("no_create") is False
          and saved_plan.get("version") == mm.__version__,
          "carrying the files, the --no-create setting it was read under, and "
          "the version that wrote it")

    # ---- a file that disappears mid-run does not take the run with it ----
    # library, 2026-12-18: a dry run over <out>/inbox/ died with an unhandled
    # FileNotFoundError after planning 8 of 11 files. Cameron had deleted three
    # .txt files on another machine and Syncthing propagated the deletion into
    # the window between the directory listing and the read. Nothing was
    # corrupted; 8 correct identifications and the plan they belonged in were
    # thrown away, and a dry run that dies partway is indistinguishable by its
    # exit status from one that found nothing to do.
    import io, contextlib
    check(not issubclass(zi.Vanished, OSError),
          "Vanished is NOT an OSError, so the loop's catch cannot swallow a "
          "network failure -- requests' own exceptions inherit from OSError")
    import requests as _rq
    check(issubclass(_rq.exceptions.RequestException, OSError),
          "which is not hypothetical: they really do")

    missing = zdir / "no-such-file.pdf"
    for label, call in [
        ("plan_one", lambda: zi.plan_one(zdir, missing, "", "", {}, True)),
        ("plan_record", lambda: zi.plan_record(missing, {})),
        ("plan_departure", lambda: zi.plan_departure(
            missing, {}, {missing.name: {"md5": "x", "plan": {}}})),
    ]:
        try:
            call()
            check(False, f"{label} raises Vanished for a file that is gone")
        except zi.Vanished as exc:
            check("disappeared" in str(exc) or "could not be read" in str(exc),
                  f"{label} raises Vanished, saying so ({exc})")

    # The window is open for the whole of plan_one, not just its first read:
    # has_content and identify open the file again themselves.
    _hc, _id = zi.has_content, zi.identify
    try:
        def _gone(*_a, **_k):
            raise FileNotFoundError(2, "No such file or directory")
        zi.has_content = _gone
        try:
            zi.plan_one(zdir, real, "", "", {}, True)
            check(False, "a disappearance inside has_content reads as Vanished")
        except zi.Vanished as exc:
            check("text was being read" in str(exc),
                  f"a disappearance inside has_content reads as Vanished ({exc})")
        zi.has_content = _hc
        zi.identify = _gone
        try:
            zi.plan_one(zdir, real, "", "", {}, True)
            check(False, "and one inside identify does too")
        except zi.Vanished as exc:
            check("being identified" in str(exc), f"and one inside identify "
                  f"does too ({exc})")
    finally:
        zi.has_content, zi.identify = _hc, _id

    # END TO END, with the deletion landing in the real window: `main` lists
    # the directory, then spends ~20 s listing Zotero's items, and the file
    # goes during that. The plans either side of it have to survive.
    vdir = tmp / "vanish"
    (vdir / "inbox").mkdir(parents=True)
    (vdir / ".mirror").mkdir(parents=True)
    (vdir / ".mirror" / "citekeys.json").write_text(
        json.dumps({"zotero:ZK9": "Shan2001Influence"}), encoding="utf-8")
    for name in ("a-first.pdf", "m-gone.pdf", "z-last.pdf"):
        (vdir / "inbox" / name).write_bytes(pdf_bytes)

    class _NoChildren:
        def paged(self, *_a, **_k):
            return []

    _argv, _creds, _Zc, _W, _idx = (sys.argv, zi.load_zotero_credentials,
                                    zi.Zotero, zi.ZoteroWriter,
                                    zi.zotero_doi_index)
    _identify2, _existing2 = zi.identify, zi.existing_document
    try:
        sys.argv = ["zotero_inbox.py", "--out", str(vdir)]
        zi.load_zotero_credentials = lambda: ("k", "u")
        zi.Zotero = lambda *_a, **_k: _NoChildren()
        zi.ZoteroWriter = lambda _z: None
        # The listing is over; this is the gap the deletion lands in.
        zi.zotero_doi_index = lambda _z: ((vdir / "inbox" / "m-gone.pdf").unlink()
                                          or {})
        zi.identify = lambda _p: ({"title": "Influence of vinyl ester"},
                                  "10.1234/x", "first pages")
        zi.existing_document = lambda *_a, **_k: "Shan2001Influence"
        vbuf = io.StringIO()
        with contextlib.redirect_stdout(vbuf):
            rc = zi.main()
        vout = vbuf.getvalue()
    finally:
        (sys.argv, zi.load_zotero_credentials, zi.Zotero, zi.ZoteroWriter,
         zi.zotero_doi_index) = _argv, _creds, _Zc, _W, _idx
        zi.identify, zi.existing_document = _identify2, _existing2

    check(rc == 0, f"the run finishes rather than dying ({rc})")
    check("m-gone.pdf" in vout and "disappeared" in vout,
          "and names the file that went away, in the ! channel")
    check("a-first.pdf" in vout and "z-last.pdf" in vout,
          "while the files either side of it are still planned")
    check("would file: 2" in vout and "skipped: 1" in vout,
          f"and the counts say 2 and 1, not a traceback ({vout.splitlines()[-4:]})")
    vplan = mm.load_json(mm.mirror_state_dir(vdir) / "inbox-plan.json", {})
    check(sorted((vplan.get("files") or {})) == ["a-first.pdf", "z-last.pdf"],
          "the plan is WRITTEN, holding the two that are still there and not "
          "the one that is not")

    print("\nthe banner quotes the characters it warns about")
    # What survives `symbolsweep.py`, which swept the 559 extracts that
    # predate 0.58.0 on 2026-12-18 and was deleted the same day
    # (`git show v0.59.1:symbolsweep.py`). This is the trap any future sweep
    # walks into: the banner names `¼ þ ð Þ` and a capital `D` because it is
    # explaining them, so a detector pointed at the RENDERED FILE reads its
    # own warning as evidence and inflates the count on every pass. The
    # verdict comes from the body, and these two must stay different.
    sus_body = ("<!-- p. 1 -->\n\nthe results give DGapp \u00bc 2RTlnKapp, "
                "for direct comparison with biophysical data.\n")
    rendered = mm.text_document(DOCS[0], "Hessa2005Recognition", sus_body, 5, 31170)
    from_body = mm.symbol_font_suspect(sus_body)
    from_file = mm.symbol_font_suspect(rendered)
    check(f"symbol_font: {from_body}" in rendered,
          "the written flag is the verdict on the body")
    check(from_file != from_body,
          f"and reading the finished file back gives a bigger one "
          f"({from_file!r} against {from_body!r})")
    check(mm.split_generated(rendered)[1].strip() == sus_body.strip(),
          "which is why `split_generated` is how a reader gets the body back")

    print("\nzotero_source: a Zotero item in the shape the generators take")
    import zotero_source as zs

    art = {"key": "ABCD1234", "data": {
        "itemType": "journalArticle", "title": "Influence of vinyl ester",
        "creators": [{"creatorType": "author", "firstName": "J.", "lastName": "Shan"},
                     {"creatorType": "editor", "firstName": "E.", "lastName": "Ed"},
                     {"creatorType": "author", "name": "IUPAC"}],
        "publicationTitle": "Journal of Applied Polymer Science",
        "volume": "80", "issue": "7", "pages": "917-927", "date": "2001-02-14",
        "DOI": "10.1002/app.1171", "ISSN": "0021-8995",
        "abstractNote": "An abstract.", "tags": [{"tag": "thermoset"}],
        "url": "https://example.org/x", "extra": "PMID: 12345678"}}
    doc = zs.item_to_doc(art)
    check(doc["id"] == "ABCD1234" and doc["type"] == "journal",
          "the item key is the document id and the type is mapped")
    check([a.get("last_name") or a.get("name") for a in doc["authors"]] == ["Shan", "IUPAC"],
          f"authors are authors only ({doc['authors']})")
    check(doc["editors"][0]["last_name"] == "Ed", "and the editor goes to editors")

    # Zotero's PRIMARY creator type depends on the item type. Reading only
    # "author" dropped every inventor on a patent: 11 across this library's
    # three, including Cameron's own, which generated with NO author under a
    # citation key that says Abrams.
    pat2 = zs.item_to_doc({"key": "P1", "data": {
        "itemType": "patent", "title": "Compositions",
        "creators": [{"creatorType": "inventor", "firstName": "C.", "lastName": "Abrams"},
                     {"creatorType": "attorneyAgent", "lastName": "Lawyer"}]}})
    check([a["last_name"] for a in pat2["authors"]] == ["Abrams"],
          f"an inventor is an author ({pat2.get('authors')})")
    check("editors" not in pat2 and all(a["last_name"] != "Lawyer" for a in pat2["authors"]),
          "and an attorney is not")
    check(zs.creator_role({"creatorType": "translator"}) == "secondary"
          and zs.creator_role({"creatorType": "editor"}) == "editor",
          "editors and translators keep their own roles")

    # A type in neither set must FAIL VISIBLY. An extra author shows up in the
    # bibliography; a missing one does not, which is how the inventors vanished.
    check(zs.creator_role({"creatorType": "sampleTaker"}) == "unknown",
          "an unrecognized creator type is unknown, not silently secondary")
    odd_c = zs.item_to_doc({"key": "P2", "data": {
        "itemType": "document", "title": "T",
        "creators": [{"creatorType": "sampleTaker", "lastName": "Someone"}]}})
    check([a["last_name"] for a in odd_c["authors"]] == ["Someone"],
          "and is carried as an author rather than dropped")

    # `and others` IS BibTeX's et-al marker; brace-wrapping makes it a literal
    # author surnamed "others". Saibil1993Atp, Demeyts1973Insulin and
    # Ullrich1985Human all acquired one.
    check(mm.format_authors([{"last_name": "Shan", "first_name": "J."},
                             {"name": "others"}]) == "Shan, J. and others",
          f"'others' is never braced ({mm.format_authors([{'name': 'others'}])})")
    check(mm.format_authors([{"name": "WHO"}]) == "{WHO}",
          "while a corporate name still is, which is what the braces are for")

    check(zs.looks_like_a_person("J. B. Ames") and zs.looks_like_a_person("Jorg Limbach"),
          "a single-field name that reads as a person is flagged")
    check(not zs.looks_like_a_person("US Environmental Protection Agency")
          and not zs.looks_like_a_person("WHO"),
          "and an organization is not -- this reports candidates, it changes nothing")
    check(doc["authors"][1] == {"name": "IUPAC"},
          "a corporate author stays one field -- splitting it is how a "
          "bibliography acquires an author called Norway")
    check(doc["year"] == 2001, f"the year comes off a free-form date ({doc['year']})")
    check(doc["source"] == "Journal of Applied Polymer Science",
          "the venue is found for this type -- four types were dropping it in September")
    check(doc["identifiers"] == {"doi": "10.1002/app.1171", "issn": "0021-8995",
                                 "pmid": "12345678"},
          f"DOI and ISSN are separate fields here, and PMID lives in extra ({doc['identifiers']})")
    check(doc["keywords"] == ["thermoset"] and doc["websites"] == ["https://example.org/x"],
          "tags become keywords and url becomes websites")

    # Venue by type. bookSection and conferencePaper keep theirs somewhere else,
    # and that is the bug item 7 was about.
    chap = zs.item_to_doc({"key": "K2", "data": {
        "itemType": "bookSection", "title": "A chapter", "bookTitle": "The Book"}})
    check(chap["source"] == "The Book" and chap["type"] == "book_section",
          f"a book section's venue is its bookTitle ({chap.get('source')})")
    conf = zs.item_to_doc({"key": "K3", "data": {
        "itemType": "conferencePaper", "title": "A talk",
        "proceedingsTitle": "Proc. Something"}})
    check(conf["source"] == "Proc. Something", "a conference paper's is proceedingsTitle")

    # 26 records had no venue at all because the migration parked it in `extra`
    # for every non-journalArticle type, as a "Publication Title:" line.
    rep = zs.item_to_doc({"key": "K7", "data": {
        "itemType": "report", "title": "The PDB",
        "extra": "Publication Title: Nucleic Acids Research\nPMID: 10592235"}})
    check(rep["source"] == "Nucleic Acids Research",
          f"a venue parked in extra is read ({rep.get('source')})")
    check(rep["identifiers"] == {"pmid": "10592235"},
          "and the other lines of extra still parse")

    # The typed field wins where it exists: for the 28 journalArticles it is the
    # right answer and extra holds nothing to confuse it.
    both = zs.item_to_doc({"key": "K8", "data": {
        "itemType": "journalArticle", "title": "T",
        "publicationTitle": "Real Journal",
        "extra": "Publication Title: Something Stale"}})
    check(both["source"] == "Real Journal",
          f"the typed field beats extra, never the other way ({both.get('source')})")

    none_ = zs.item_to_doc({"key": "K9", "data": {"itemType": "document", "title": "T",
                                                  "publisher": "A Press"}})
    check("source" not in none_ and none_["publisher"] == "A Press",
          "and a record whose venue is really a publisher keeps it as publisher "
          "-- conflating the two would duplicate it across the library to "
          "rescue one record")

    # All three of this library's patents have a null date and their year in
    # issueDate. The migration checker missed exactly these and scored 2,735
    # of 2,735 -- a denominator that shrank to fit.
    pat = zs.item_to_doc({"key": "K4", "data": {
        "itemType": "patent", "title": "A patent", "issueDate": "2016-05-03",
        "assignee": "Drexel"}})
    check(pat["year"] == 2016 and pat["type"] == "patent",
          f"a patent's year comes from issueDate ({pat.get('year')})")
    check(pat["institution"] == "Drexel", "and its assignee is the institution")

    # An unmapped type degrades to generic, which TYPE_MAP renders @misc --
    # where an unrecognized incoming type already went. It must not raise.
    odd = zs.item_to_doc({"key": "K5", "data": {"itemType": "podcast", "title": "P"}})
    check(odd["type"] == "generic", f"an unmapped item type degrades ({odd['type']})")

    # Empty fields must not reach the generators as empty strings: bib_entry
    # tests truthiness, and a record is cleaner without the key at all.
    bare = zs.item_to_doc({"key": "K6", "data": {"itemType": "book", "title": "B",
                                                 "volume": "", "publisher": ""}})
    check("volume" not in bare and "publisher" not in bare and bare["id"] == "K6",
          f"empty fields are dropped, and the id survives the dropping ({sorted(bare)})")

    # The whole entry has to render, not just translate.
    rendered = mm.bib_entry(doc, "Shan2001Influence")
    check("{Journal of Applied Polymer Science}" in rendered
          and rendered.startswith("@article{Shan2001Influence,")
          and "Shan, J." in rendered and "{2001}" in rendered,
          f"and the translated document renders as BibTeX\n{rendered[:200]}")

    print("\nzotero_source: rescuing identifiers the migration did not carry")

    # --compare found 1,174 PMIDs and 31 arXiv ids in the frozen library.bib and
    # none in Zotero. Until they are restored, the frozen mirror is the ONLY
    # place they exist, which makes overwriting library.bib destructive.
    check(zs.extra_with("", "PMID", "12345") == "PMID: 12345",
          "a PMID goes into an empty extra")
    check(zs.extra_with("Citation Key: X", "PMID", "12345")
          == "Citation Key: X\nPMID: 12345",
          "and keeps what extra already held, because a PATCH replaces the field")
    check(zs.extra_with("PMID: 999", "PMID", "12345") == "PMID: 999",
          "an existing label is left alone, so a re-run does not double the line")

    # 45 of the frozen bib's 201 isbn values are ISSNs the old import mislabeled.
    # Restoring those as ISBN would make a known defect permanent because it
    # appears in a file we trust.
    check(zs.looks_like_issn("1520-6106") and not zs.looks_like_isbn("1520-6106"),
          "an ISSN is recognized as one even when the frozen bib calls it an isbn")
    check(zs.looks_like_isbn("978-0-521-42476-2") and not zs.looks_like_issn("978-0-521-42476-2"),
          "a real ISBN is recognized as one")
    check(not zs.looks_like_isbn("whatever") and not zs.looks_like_issn("whatever"),
          "and a value of neither shape is neither -- reported, not guessed at")

    # The generator emitted a typed ISBN for 103 journalArticles, which have no
    # ISBN field, and zotero_edit refused the file on the first one -- blocking
    # 1,174 PMIDs queued behind it. A producer that can emit what its own
    # consumer refuses has a missing check, not a typo.
    article = {"itemType": "journalArticle", "ISSN": "", "DOI": "", "url": "",
               "extra": "", "volume": ""}
    book = {"itemType": "book", "ISBN": "", "extra": ""}
    check(not zs.can_hold(article, "ISBN") and zs.can_hold(book, "ISBN"),
          "the item TYPE decides where a value can go, not the value's shape")
    check(zs.can_hold(article, "ISSN") and not zs.can_hold(book, "volume"),
          "and a report or book has nowhere to put a volume at all")

    # "already present" and "nowhere to put it" call for OPPOSITE actions and
    # were one message: 91 records whose type holds an ISSN fine, and already
    # had one, were reported as a type that "holds neither". A reader would
    # have concluded Zotero cannot store an ISSN on a journal article.
    check(zs.can_hold({"itemType": "journalArticle", "ISSN": "00219606"}, "ISSN"),
          "a journalArticle holds an ISSN whether or not one is set")

    # One identical ACTION, two different facts, and merging them was the same
    # conflation one level down. Only the second says the frozen bib is
    # carrying ~101 junk digit strings in `isbn`.
    check(zs.same_identifier("0021-9606", "00219606"),
          "an identifier differing only in punctuation is the same one")
    check(not zs.same_identifier("1060510618", "0002-7863"),
          "a junk digit string is NOT the record's ISSN in some other format")
    check(not zs.same_identifier("", "0002-7863"),
          "and nothing is not the same as something")

    # The six the library session read off the live library. The frozen bib's
    # `isbn` often holds a PAIR with PubMed's labels, and Zotero kept one of the
    # two -- Yun and Yao carry the IDENTICAL bib value and Zotero kept the
    # opposite member in each. A whole-string comparison called both of those
    # "not this record's identifier in any format", which is false, and it was
    # about to be reported as a finding someone would act on.
    cases = [
        ("Zhao2008Identification", "1520-4995 (Electronic)\r0006-2960 (Linking)",
         "1520-4995", "same"),
        ("Yun2008Mutation", "1091-6490 (Electronic)\r0027-8424 (Linking)",
         "0027-8424", "same"),
        ("Yao2015Viral", "1091-6490 (Electronic)\r0027-8424 (Linking)",
         "1091-6490", "same"),
        ("Zhou2001Free", "0027-8424 (Print)\r0027-8424 (Linking)", "0027-8424", "same"),
        ("Sundquist2012Hiv", "2157-1422 (Electronic)", "21571422", "same"),
        ("Bajaj1987Tertiary", "0006-3002 (Print)", "01674838", "differs"),
    ]
    # NOT `bib` as the loop name, per the NB above: this script is flat, and
    # `bib` holds the generated BibTeX. Shadowing it here left the suite's own
    # epilogue reading an ISSN string, which is e8141d5's actual legacy.
    for key, bibval, zot, want in cases:
        got = zs.classify_isbn_value(bibval, zot)
        check(got == want, f"{key}: {bibval[:38]!r} vs {zot!r} is {want} (got {got})")

    # The genuine junk: digit strings with no ISSN structure. The word
    # boundaries are what stop an eight-digit window inside a thirteen-digit
    # run from reading as one.
    for junk in ("1060510618", "5143983797", "1493605872292", "3014024724"):
        check(zs.classify_isbn_value(junk, "0002-7863") == "junk",
              f"{junk} has no ISSN structure and is junk")
    check(zs.issn_tokens("1493605872292") == set(),
          f"a 13-digit run yields no ISSN token ({zs.issn_tokens('1493605872292')})")
    check(zs.issn_tokens("2157-1422 (Electronic)") == {"21571422"},
          "while a labeled ISSN yields exactly itself")

    # Alberty1958Application's url was three URLs joined by a literal \n: a
    # publisher link, a papers2:// scheme, and a local Mac path under a
    # stranger's home directory. Offering it put that into a live library.
    bad = ("http://pubs.acs.org/doi/abs/10.1021/j150560a005"
           "\\npapers2://publication/uuid/92C01101"
           "\\nfile:///Users/fingolfn/Dropbox/Papers2/Articles/1958/x.pdf")
    check(zs.clean_url(bad) == "",
          f"a concatenation of several urls is refused whole ({zs.clean_url(bad)!r})")
    check(zs.clean_url("papers2://publication/uuid/92C0") == "",
          "and so is a non-http scheme on its own")
    check(zs.clean_url("file:///Users/someone/x.pdf") == "",
          "and a local filesystem path, which is someone else's machine")
    check(zs.clean_url("https://doi.org/10.1021/j150560a005")
          == "https://doi.org/10.1021/j150560a005",
          "while a single http(s) url passes unchanged")
    check(zs.clean_url("http://example.org/a b") == "",
          "a url with whitespace in it is not one url")

    # arXiv ids arrive bare, prefixed and versioned. A containment test on the
    # word "arXiv" skipped 14 of 31 as already present, which is a different
    # question from whether the ID is there.
    check(zs.norm_arxiv("arXiv:1401.0387v1") == "1401.0387"
          and zs.norm_arxiv("1106.1296") == "1106.1296"
          and zs.norm_arxiv("cond-mat/0510639") == "cond-mat/0510639",
          f"the three forms normalize to the same shape "
          f"({zs.norm_arxiv('arXiv:1401.0387v1')})")
    check(zs.norm_arxiv("arXiv:1401.0387v1") in zs.norm_arxiv_all("arXiv: 1401.0387"),
          "a versioned id is recognized in an unversioned one already present")
    check(zs.norm_arxiv("2507.07887") not in zs.norm_arxiv_all("arXiv: 1106.1296"),
          "and a DIFFERENT id is not -- the old test said 'arXiv' appears, "
          "which was true and irrelevant")

    print("\na run that reads nothing does not delete what an earlier run read")

    # 2026-10-02: a re-extract WITHOUT --ocr read 0 characters from 108
    # image-only scans and unlinked all 108 OCR'd extracts. Deliberate work,
    # gone, nothing warning. Same family as the 0.11.0 archive erosion -- a run
    # destroying an artifact it did not create, on the assumption that its own
    # result is authoritative.
    check(mm.content_of_extract("") == 0, "no file is no content")
    only_head = "---\ntitle: X\nocr: true\n---\n\n<!-- p. 1 -->\n\n"
    check(mm.content_of_extract(only_head) == 0,
          f"front matter and page markers are not content, so a header-only "
          f"file does not outrank a fresh read of zero "
          f"({mm.content_of_extract(only_head)})")
    real = only_head + "The CHARMM general force field was parameterised against"
    check(mm.content_of_extract(real) > 40, "while a real body counts")

    # The scan: a PDF with no text layer, and an OCR'd extract already on disk.
    import pymupdf as _fitz
    blank = _fitz.open()
    blank.new_page()
    scan_bytes = blank.tobytes()

    sdir = tmp / "ocr-kept"
    (sdir / "text").mkdir(parents=True)
    (sdir / "pdf").mkdir(parents=True)
    (sdir / "pdf" / "Weeks1971Role.pdf").write_bytes(scan_bytes)
    ocr_extract = ("---\ntitle: Role of repulsive forces\nocr: true\n---\n\n"
                   "<!-- p. 1 -->\n\nthe structure of simple liquids is "
                   "determined by repulsive forces\n")
    (sdir / "text" / "Weeks1971Role.md").write_text(ocr_extract, encoding="utf-8")
    sfiles = {"d1": [{"id": "s1", "mime_type": "application/pdf", "filehash": "hs"}]}
    sst = {}
    skept = io.StringIO()
    with contextlib.redirect_stdout(skept):
        _sf, _ss, _sx, srep = mm.harvest_attachments(
            fetch_via(NoNetwork()), sfiles, {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
            {"d1": DOCS[0]}, sdir, sst, "text", backend="zotero")
    check((sdir / "text" / "Weeks1971Role.md").exists(),
          "an OCR'd extract SURVIVES a plain re-extract that reads nothing")
    check("repulsive forces" in (sdir / "text" / "Weeks1971Role.md").read_text(encoding="utf-8"),
          "with its text intact, not truncated or rewritten")
    check(sst["files"][mm.qualify("s1", backend="zotero")]["status"] == "ocr",
          f"and the state records it as ocr, so index.md does not say the paper "
          f"has no extract ({sst['files'][mm.qualify('s1', backend="zotero")]['status']})")
    check("extracts were KEPT" in skept.getvalue(),
          f"and the RUN says so on an ordinary refresh -- that notice was nested "
          f"under the backfill branch and had never printed outside one "
          f"({skept.getvalue().strip()[-70:]})")
    kept_rows = [r for r in srep if r["status"] == "ocr"]
    check(kept_rows and "not given --ocr" in kept_rows[0]["detail"],
          f"the report SAYS it was kept and why, since nothing else could "
          f"({kept_rows[0]['detail'] if kept_rows else None})")

    # The guard must not keep a file that is empty, or a genuine no-text scan
    # would never be reported again.
    edir = tmp / "ocr-empty"
    (edir / "text").mkdir(parents=True)
    (edir / "pdf").mkdir(parents=True)
    (edir / "pdf" / "Weeks1971Role.pdf").write_bytes(scan_bytes)
    (edir / "text" / "Weeks1971Role.md").write_text(only_head, encoding="utf-8")
    est = {}
    mm.harvest_attachments(fetch_via(NoNetwork()), sfiles, {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
                           {"d1": DOCS[0]}, edir, est, "text", backend="zotero")
    check(not (edir / "text" / "Weeks1971Role.md").exists(),
          "a header-only extract is still removed, so a genuine no-text scan "
          "is reported rather than hidden behind an empty file")

    # 2026-12-21, data loss in the wild. A library-wide --reassess under
    # 0.62.0 took ELEVEN image-only scans whose text layer holds a sliver --
    # a title line, a JSTOR stamp -- and overwrote their OCR'd bodies with
    # it, losing 88-94%. It reported 0 failed and exited 0. The guard above
    # could not see it: that one fires only when a run reads NOTHING, and a
    # sliver clears the threshold. Barre-Sinoussi 1983 and Popovic 1984 were
    # two of the ten.
    print("\nan OCR'd extract is not overwritten by a plain re-read")
    sliver = pymupdf.open()
    _sp = sliver.new_page()
    _sp.insert_text((72, 72), "Isolation of a T-Lymphotropic Retrovirus from a "
                              "Patient at Risk for AIDS", fontsize=11)
    _sp.insert_text((72, 96), "Reproduced by JSTOR with the permission of the "
                              "copyright holder. Further reproduction is "
                              "prohibited.", fontsize=8)
    sliver_bytes = sliver.tobytes()
    sliver.close()
    _sl_body, _sl_pages, _sl_chars, sl_content, _a, _b, _c, _d, _e, _ab, _rot = \
        mm.extract_pdf_text(sliver_bytes)
    check(sl_content > mm.MIN_CHARS_PER_PAGE * max(_sl_pages, 1),
          f"the sliver CLEARS the no-text threshold, as the real ones did "
          f"({sl_content} content chars) -- so the existing guard cannot reach it")

    ocr_head = ("---\ntitle: \"Isolation of a T-Lymphotropic Retrovirus\"\n"
                "ocr: true\npages: 4\n---\n\n")
    big_ocr = ocr_head + ("A retrovirus belonging to the family of recently "
                          "discovered human T-cell leukemia viruses. " * 40)
    bfiles = {"d1": [{"id": "b1", "mime_type": "application/pdf", "filehash": "hb"}]}
    bkey = {mm.qualify("d1", backend="zotero"): "Barresinoussi1983Isolation"}

    bdir = tmp / "ocr-sliver"
    (bdir / "text").mkdir(parents=True)
    (bdir / "pdf").mkdir(parents=True)
    (bdir / "pdf" / "Barresinoussi1983Isolation.pdf").write_bytes(sliver_bytes)
    (bdir / "text" / "Barresinoussi1983Isolation.md").write_text(big_ocr, encoding="utf-8")
    bst = {}
    bcap = io.StringIO()
    with contextlib.redirect_stdout(bcap):
        bf, _bs, _bx, brep = mm.harvest_attachments(
            fetch_via(NoNetwork()), bfiles, bkey, {"d1": DOCS[0]}, bdir, bst,
            "text", backend="zotero", reassess=True)
    kept_text = (bdir / "text" / "Barresinoussi1983Isolation.md").read_text(encoding="utf-8")
    check(kept_text == big_ocr,
          "an OCR'd extract survives a plain re-read that returns a SLIVER, "
          "byte for byte")
    check(bf == 0, f"and it is not counted as an extraction ({bf})")
    check(bst["files"][mm.qualify("b1", backend="zotero")]["status"] == "ocr",
          "the state still records it as ocr")
    brows = [r for r in brep if r["status"] == "ocr"]
    check(brows and "kept the existing OCR" in brows[0]["detail"],
          f"the report says it was kept and why "
          f"({brows[0]['detail'][:60] if brows else None})")
    check("delete text/Barresinoussi1983Isolation.md" in (brows[0]["detail"] if brows else ""),
          "and names the escape hatch, since one file in the real set was "
          "genuinely better after the plain read")
    check("OCR'd extracts were KEPT and NOT replaced" in bcap.getvalue(),
          f"the RUN says so, rather than reporting a clean success as 0.62.0 did "
          f"({bcap.getvalue().strip()[-60:]})")

    # The case that defeats the obvious fix. Morel2001Proliferation GREW 85%
    # while being destroyed, because what replaced its body was symbol-font
    # gibberish, and garbage is verbose. A guard keyed on shrinkage catches
    # nine of the ten and waves the worst one through.
    mdir = tmp / "ocr-grew"
    (mdir / "text").mkdir(parents=True)
    (mdir / "pdf").mkdir(parents=True)
    (mdir / "pdf" / "Morel2001Proliferation.pdf").write_bytes(pdf_bytes)
    small_ocr = ocr_head + ("Proliferation of lymphocytes was measured. " * 3)
    (mdir / "text" / "Morel2001Proliferation.md").write_text(small_ocr, encoding="utf-8")
    mfiles = {"d1": [{"id": "m1", "mime_type": "application/pdf", "filehash": "hm"}]}
    mst = {}
    with contextlib.redirect_stdout(io.StringIO()):
        mm.harvest_attachments(
            fetch_via(NoNetwork()), mfiles,
            {mm.qualify("d1", backend="zotero"): "Morel2001Proliferation"},
            {"d1": DOCS[0]}, mdir, mst, "text", backend="zotero", reassess=True)
    grew = (mdir / "text" / "Morel2001Proliferation.md").read_text(encoding="utf-8")
    check(grew == small_ocr,
          "an OCR'd extract survives even when the plain re-read is LARGER: "
          "the guard is keyed on the flag, never on the size")

    # No regression: an ordinary extract is still replaced on a reassess.
    ndir = tmp / "ocr-plain-existing"
    (ndir / "text").mkdir(parents=True)
    (ndir / "pdf").mkdir(parents=True)
    (ndir / "pdf" / "Muller2020Yield.pdf").write_bytes(pdf_bytes)
    (ndir / "text" / "Muller2020Yield.md").write_text(
        "---\ntitle: \"x\"\nocr: false\n---\n\nold body\n", encoding="utf-8")
    nst = {}
    with contextlib.redirect_stdout(io.StringIO()):
        mm.harvest_attachments(
            fetch_via(NoNetwork()),
            {"d1": [{"id": "n1", "mime_type": "application/pdf", "filehash": "hn"}]},
            {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
            {"d1": DOCS[0]}, ndir, nst, "text", backend="zotero", reassess=True)
    check("old body" not in (ndir / "text" / "Muller2020Yield.md").read_text(encoding="utf-8"),
          "an extract that is NOT ocr: true is still replaced, so the guard "
          "is not a blanket refusal to re-extract")

    # And --ocr still gets through: the guard blocks the weaker reader only.
    gdir = tmp / "ocr-allowed"
    (gdir / "text").mkdir(parents=True)
    (gdir / "pdf").mkdir(parents=True)
    (gdir / "pdf" / "Weeks1971Role.pdf").write_bytes(scan_bytes)
    (gdir / "text" / "Weeks1971Role.md").write_text(big_ocr, encoding="utf-8")
    gst = {}
    _ocr_keep = mm.ocr_pdf_text
    mm.ocr_pdf_text = lambda data: ("a freshly OCR'd reading of the page " * 30, 1050)
    try:
        with contextlib.redirect_stdout(io.StringIO()):
            mm.harvest_attachments(
                fetch_via(NoNetwork()),
                {"d1": [{"id": "g1", "mime_type": "application/pdf", "filehash": "hg"}]},
                {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
                {"d1": DOCS[0]}, gdir, gst, "text", backend="zotero",
                ocr=True, reassess=True)
    finally:
        mm.ocr_pdf_text = _ocr_keep
    check("freshly OCR'd" in (gdir / "text" / "Weeks1971Role.md").read_text(encoding="utf-8"),
          "a run that OCRs successfully still replaces the old OCR'd extract: "
          "the guard stops the weaker reader, not the equal one")

    print("\n--ocr must reach the scans it exists to recover")

    # The destructive run left 110 entries as status=no-text. That is in
    # DONE_STATUSES, and has_artifact is satisfied by the status alone without
    # a file, so an --ocr recovery run reported "0 extracted, 2730 unchanged"
    # and never reached a single one of them. The flag was a no-op.
    odir = tmp / "ocr-retry"
    (odir / "pdf").mkdir(parents=True)
    (odir / "pdf" / "Weeks1971Role.pdf").write_bytes(scan_bytes)
    ofiles = {"d1": [{"id": "o1", "mime_type": "application/pdf", "filehash": "ho"}]}

    # Without --ocr the verdict stands: nothing to gain from re-reading.
    plain_state = {"files": {mm.qualify("o1", backend="zotero"): {"filehash": "ho", "status": "no-text",
                                                "stem": "Weeks1971Role"}}}
    _pf, ps, _px, _pr = mm.harvest_attachments(
        fetch_via(NoNetwork()), ofiles, {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
        {"d1": DOCS[0]}, odir, plain_state, "text", backend="zotero")
    check(ps == 1, f"a plain run still skips a known no-text scan ({ps})")

    # With --ocr it does not: this run carries a reader the last one lacked.
    _ocr_orig = mm.ocr_pdf_text
    mm.ocr_pdf_text = lambda data: ("the structure of simple liquids " * 20, 640)
    ocr_state = {"files": {mm.qualify("o1", backend="zotero"): {"filehash": "ho", "status": "no-text",
                                              "stem": "Weeks1971Role"}}}
    try:
        of, os_, _ox, orep = mm.harvest_attachments(
            fetch_via(NoNetwork()), ofiles, {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
            {"d1": DOCS[0]}, odir, ocr_state, "text", ocr=True, backend="zotero")
    finally:
        mm.ocr_pdf_text = _ocr_orig
    check(of == 1 and os_ == 0,
          f"--ocr RE-EXAMINES a no-text scan: a status is the verdict of the "
          f"reader that produced it ({of} extracted, {os_} skipped)")
    check(ocr_state["files"][mm.qualify("o1", backend="zotero")]["status"] == "ocr",
          "and the state records that a stronger reader succeeded")
    check((odir / "text" / "Weeks1971Role.md").exists()
          and "ocr: true" in (odir / "text" / "Weeks1971Role.md").read_text(encoding="utf-8"),
          "with the extract marked, so a later plain run will not delete it")

    # not-pdf is deliberately NOT retried: OCR does not help a video file, and
    # re-reading those every run would be motion.
    np_state = {"files": {mm.qualify("o1", backend="zotero"): {"filehash": "ho", "status": "not-pdf",
                                             "stem": "Weeks1971Role"}}}
    _nf, ns, _nx, _nr = mm.harvest_attachments(
        fetch_via(NoNetwork()), ofiles, {mm.qualify("d1", backend="zotero"): "Weeks1971Role"},
        {"d1": DOCS[0]}, odir, np_state, "text", ocr=True, backend="zotero")
    check(ns == 1, f"--ocr does not retry a not-pdf attachment ({ns})")

    print("\na failed extraction is unfinished work, not a result")

    # 2026-10-02, the real one: 2,732 attachments were recorded `failed` because
    # pymupdf was missing. text/<key>.md still existed from the old backend and
    # the filehash matched, so the next run read every one as "unchanged" and
    # skipped it. The re-extraction silently did nothing, and it surfaced only
    # because two OTHER attachments failed outright and tripped the status.
    fdir = tmp / "failed-retry"
    (fdir / "text").mkdir(parents=True)
    (fdir / "pdf").mkdir(parents=True)
    (fdir / "pdf" / "Muller2020Yield.pdf").write_bytes(pdf_bytes)
    # The stale extract from a previous backend's run: present, and not evidence.
    (fdir / "text" / "Muller2020Yield.md").write_text("old extract\n", encoding="utf-8")
    one_file = {"d1": [{"id": "x1", "mime_type": "application/pdf", "filehash": "h1"}]}
    fst = {"files": {mm.qualify("x1", backend="zotero"): {"filehash": "h1", "status": "failed",
                                        "detail": "No module named 'pymupdf'"}}}
    got_f, got_s, _gx, _gr = mm.harvest_attachments(
        fetch_via(NoNetwork()), one_file, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
        {"d1": DOCS[0]}, fdir, fst, "text", backend="zotero")
    check(got_f == 1 and got_s == 0,
          f"a `failed` entry is RE-EXTRACTED, not counted unchanged "
          f"({got_f} extracted, {got_s} skipped)")
    check("old extract" not in (fdir / "text" / "Muller2020Yield.md").read_text(encoding="utf-8"),
          "and the stale extract is replaced rather than taken as proof of work")
    check(fst["files"][mm.qualify("x1", backend="zotero")]["status"] == "ok",
          "with the state corrected, so the next run can skip it honestly")

    # An unrecognized status is not a result either. A failure status added
    # later must default to being retried, not to being skipped.
    ust = {"files": {mm.qualify("x1", backend="zotero"): {"filehash": "h1", "status": "quarantined"}}}
    (fdir / "text" / "Muller2020Yield.md").write_text("old\n", encoding="utf-8")
    got_u, got_us, _ux, _ur = mm.harvest_attachments(
        fetch_via(NoNetwork()), one_file, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
        {"d1": DOCS[0]}, fdir, ust, "text", backend="zotero")
    check(got_u == 1 and got_us == 0,
          f"an unknown status is re-examined, because DONE_STATUSES lists what "
          f"IS done rather than what is not ({got_u}, {got_us})")

    # And the ordinary case still skips, or every refresh would re-extract 2,700
    # papers for nothing.
    okst = {"files": {mm.qualify("x1", backend="zotero"): {"filehash": "h1", "status": "ok",
                                         "stem": "Muller2020Yield"}}}
    _ok_f, ok_s, _ox, _or_ = mm.harvest_attachments(
        fetch_via(NoNetwork()), one_file, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
        {"d1": DOCS[0]}, fdir, okst, "text", backend="zotero")
    check(ok_s == 1, f"an `ok` entry with its extract present still skips ({ok_s})")

    print("\nZotero annotations hang off the attachment, not the record")

    a_hl = zs.annotation_to_mirror({"data": {
        "itemType": "annotation", "annotationType": "highlight",
        "annotationText": "a passage", "annotationPageLabel": "12",
        "annotationSortIndex": "00011|000450|00200"}})
    check(a_hl["type"] == "highlight" and a_hl["text"] == "a passage",
          "a highlight carries its text")
    check(a_hl["positions"][0]["page"] == 12,
          f"the printed page LABEL wins over the index ({a_hl['positions'][0]['page']})")
    check(a_hl["positions"][0]["top_left"]["y"] == 450,
          "and the sort offset becomes the y the renderer sorts on")

    # No label: pageIndex is zero-based and counts the cover, so it needs +1.
    a_nolabel = zs.annotation_to_mirror({"data": {
        "itemType": "annotation", "annotationType": "highlight",
        "annotationText": "x", "annotationSortIndex": "00011|000450|00200"}})
    check(a_nolabel["positions"][0]["page"] == 12,
          f"with no label the zero-based index is incremented "
          f"({a_nolabel['positions'][0]['page']})")

    a_note = zs.annotation_to_mirror({"data": {
        "itemType": "annotation", "annotationType": "note",
        "annotationComment": "my own thought", "annotationPageLabel": "3",
        "annotationSortIndex": "00002|000010|00010"}})
    check(a_note["type"] == "note" and a_note["text"] == "my own thought",
          "a note carries the comment, which is the reader's own words")

    a_both = zs.annotation_to_mirror({"data": {
        "itemType": "annotation", "annotationType": "highlight",
        "annotationText": "quoted", "annotationComment": "disagree",
        "annotationSortIndex": "00000|000001|00001"}})
    check("quoted" in a_both["text"] and "disagree" in a_both["text"],
          f"a highlight WITH a comment keeps both ({a_both['text']!r})")

    a_empty = zs.annotation_to_mirror({"data": {"itemType": "annotation",
                                                  "annotationType": "image"}})
    check(a_empty["type"] == "note" and a_empty["positions"][0]["page"] == 0,
          "and an image annotation with nothing in it degrades rather than raising")

    print("\nan ok reached under older extraction rules is not authoritative")

    # Kirkpatrick1983Optimization is why this exists. It was extracted under
    # rules 1, stored `ok`, and the run that SHIPPED rules 2 skipped it as
    # already done -- so the JSTOR fix never reached the one paper it was
    # written for. Every improvement to extraction has this shape: the papers
    # that would benefit are exactly the ones already marked finished.
    rdir = tmp / "rules"
    (rdir / "text").mkdir(parents=True)
    (rdir / "pdf").mkdir(parents=True)
    (rdir / "pdf" / "Muller2020Yield.pdf").write_bytes(pdf_bytes)
    (rdir / "text" / "Muller2020Yield.md").write_text("old rules\n", encoding="utf-8")
    rfiles = {"d1": [{"id": "r1", "mime_type": "application/pdf", "filehash": "hr"}]}

    def old_entry():
        return {"files": {mm.qualify("r1", backend="zotero"): {"filehash": "hr", "status": "ok",
                                             "stem": "Muller2020Yield",
                                             "rules": 1}}}

    # By default it is NOT re-read -- the cost of re-extracting a library on
    # every rules change is real -- but it is COUNTED and said out loud.
    buf = io.StringIO()
    st_default = old_entry()
    with contextlib.redirect_stdout(buf):
        _df, ds, _dx, _dr = mm.harvest_attachments(
            fetch_via(NoNetwork()), rfiles, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
            {"d1": DOCS[0]}, rdir, st_default, "text", backend="zotero")
    check(ds == 1, f"an older-rules entry still skips by default ({ds})")
    check("older extraction rules" in buf.getvalue() and "--reassess" in buf.getvalue(),
          "but the run SAYS how many and what to pass -- the staleness is "
          "impossible not to know about, which is the whole fix")

    # A BRAND NEW attachment has no prior entry at all, so prior.get("rules", 1)
    # returns the default for something that was never produced under any
    # rules. Counted at the decision point, that made 22 freshly filed papers
    # read as "produced under older extraction rules" in the very run that
    # extracted them under the current ones.
    fresh = io.StringIO()
    with contextlib.redirect_stdout(fresh):
        nf, ns, _nx, _nr = mm.harvest_attachments(
            fetch_via(NoNetwork()), rfiles, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
            {"d1": DOCS[0]}, rdir, {}, "text", backend="zotero")
    check(nf == 1 and ns == 0, f"a new attachment is extracted ({nf}, {ns})")
    check("older extraction rules" not in fresh.getvalue(),
          f"and is NOT reported as produced under older rules -- it was not "
          f"produced at all ({fresh.getvalue().strip()[-60:]})")

    # Nor is one that IS stale but gets re-read for another reason: the number
    # means extracts left on disk, not entries that happened to be old when the
    # question was asked.
    moved = io.StringIO()
    st_moved = {"files": {mm.qualify("r1", backend="zotero"): {"filehash": "hr", "status": "ok",
                                             "stem": "SomeOther2020Key",
                                             "rules": 1}}}
    with contextlib.redirect_stdout(moved):
        mm.harvest_attachments(
            fetch_via(NoNetwork()), rfiles, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
            {"d1": DOCS[0]}, rdir, st_moved, "text", backend="zotero")
    check("older extraction rules" not in moved.getvalue(),
          "nor one re-extracted because its stem moved -- it is not left on disk")

    # --reassess is what acts on it.
    st_re = old_entry()
    rf, rs, _rx, _rr = mm.harvest_attachments(
        fetch_via(NoNetwork()), rfiles, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
        {"d1": DOCS[0]}, rdir, st_re, "text", reassess=True, backend="zotero")
    check(rf == 1 and rs == 0,
          f"--reassess re-reads an entry produced under older rules ({rf}, {rs})")
    check(st_re["files"][mm.qualify("r1", backend="zotero")]["rules"] == mm.EXTRACT_RULES,
          "and the entry records the rules it was reached under, so the next "
          "bump can tell it apart again")

    # A current-rules entry is not disturbed even by --reassess.
    st_cur = {"files": {mm.qualify("r1", backend="zotero"): {"filehash": "hr", "status": "ok",
                                           "stem": "Muller2020Yield",
                                           "rules": mm.EXTRACT_RULES}}}
    _cf, cs, _cx, _cr = mm.harvest_attachments(
        fetch_via(NoNetwork()), rfiles, {mm.qualify("d1", backend="zotero"): "Muller2020Yield"},
        {"d1": DOCS[0]}, rdir, st_cur, "text", reassess=True, backend="zotero")
    check(cs == 1, f"a current-rules entry is left alone even by --reassess ({cs})")

    print("\na scan whose cover page carries all the text")

    # Kirkpatrick1983's JSTOR PDF: 11 pages, page 1 is JSTOR's cover with a text
    # layer, pages 2-11 are images. 2,986 characters over 11 pages clears
    # 80 * 11 = 880 comfortably, so OCR never ran and the article body was
    # invisible to search. The test is how many PAGES carry text.
    cover_pages = ["JSTOR cover matter " * 60] + [""] * 10
    check(mm.page_text_fraction(cover_pages) < mm.MIN_PAGE_TEXT_FRACTION,
          f"a cover page plus ten blank images is thin by page "
          f"({mm.page_text_fraction(cover_pages):.2f})")

    # Kirkpatrick1983Optimization, the one the first version missed: every image
    # page carries the SAME 152-character JSTOR footer, so every page "has
    # text". Measured on content, after page-repeated lines are dropped, it is
    # one page in eleven. Exactly the ProQuest stamp, which content_chars was
    # written for -- and the per-page test was built on raw text while the
    # total beside it was already built on content.
    stamp = ("This content downloaded from 10.0.0.1 on Fri, 03 Oct 2026\n"
             "All use subject to https://about.jstor.org/terms")
    jstor = ["JSTOR cover matter " * 60 + "\n" + stamp] + [stamp] * 10
    check(mm.page_text_fraction(jstor) < mm.MIN_PAGE_TEXT_FRACTION,
          f"a stamp on every page does not make every page a text page "
          f"({mm.page_text_fraction(jstor):.2f})")

    # The negative case library asked to keep: a born-digital paper whose
    # running header repeats but whose pages carry body text must NOT be OCR'd.
    # The body must DIFFER per page, as a real paper's does. An earlier version
    # of this fixture repeated one paragraph on every page and scored 0.00 --
    # correctly, since a document whose every page is identical is boilerplate
    # all the way down. The test was wrong and the detector was right.
    head = "J. Am. Chem. Soc. 2018, 140, 1234-1245"
    born = [f"{head}\nparagraph {n} of the discussion, " + f"sentence {n} " * 20
            for n in range(11)]
    check(mm.page_text_fraction(born) > mm.MIN_PAGE_TEXT_FRACTION,
          f"a repeating running head does not make a paper a scan "
          f"({mm.page_text_fraction(born):.2f})")
    check(mm.page_text_fraction([]) == 1.0,
          "and a zero-page document is not divided by zero")
    check(mm.content_per_page(jstor)[1:] == [0] * 10,
          f"the stamped pages have no content of their own "
          f"({mm.content_per_page(jstor)[:3]})")

    # It must change WHEN OCR RUNS and not what counts as no-text: a document
    # whose few pages of text are real text is not a scan, and calling it one
    # would delete a usable extract.
    jst = tmp / "jstor"
    (jst / "pdf").mkdir(parents=True)
    cover = _fitz.open()
    pg = cover.new_page()
    pg.insert_text((72, 72), "JSTOR cover page " * 30)
    for _ in range(10):
        # Each image page carries the identical footer, as the real one does.
        ip = cover.new_page()
        ip.insert_text((72, 760), "This content downloaded from 10.0.0.1 "
                                   "All use subject to about.jstor.org/terms")
    (jst / "pdf" / "Kirkpatrick1983Optimization.pdf").write_bytes(cover.tobytes())
    jfiles = {"d1": [{"id": "j1", "mime_type": "application/pdf", "filehash": "hj"}]}
    _ocr_was = mm.ocr_pdf_text
    mm.ocr_pdf_text = lambda data: ("the article body recovered " * 100, 2700)
    try:
        jf, _js, _jx, _jr = mm.harvest_attachments(
            fetch_via(NoNetwork()), jfiles, {mm.qualify("d1", backend="zotero"): "Kirkpatrick1983Optimization"},
            {"d1": DOCS[0]}, jst, {}, "text", ocr=True, backend="zotero")
    finally:
        mm.ocr_pdf_text = _ocr_was
    got = (jst / "text" / "Kirkpatrick1983Optimization.md").read_text(encoding="utf-8")
    check(jf == 1 and "ocr: true" in got,
          "a cover-page scan now REACHES OCR, where the volume test passed it by")
    check("article body recovered" in got,
          "and the recovered body is what the extract holds")

    print("\nthe refresh honours pairings.tsv, which it used to ignore")

    # Two things assign a stem and only one was reading the decision.
    # zotero_attach consulted pairings.tsv; the refresh numbered attachments by
    # the order Zotero returned them and never looked at the file. On
    # 2026-10-03 they disagreed on two records and the refresh won, so
    # text/Hirota2000Effect.md came to hold the SIBLING paper under the key
    # anyone cites.
    hir = [{"id": "R83UG3SX"}, {"id": "F8LVG59K"}]      # as Zotero returned them
    pairs = {"Hirota2000Effect": "F8LVG59K", "Hirota2000Effect-2": "R83UG3SX"}
    ordered, probs = zs.order_by_pairings("Hirota2000Effect", hir, pairs)
    check([f["id"] for f in ordered] == ["F8LVG59K", "R83UG3SX"],
          f"the named attachment takes the plain key, whatever order Zotero gave "
          f"({[f['id'] for f in ordered]})")
    check(probs == [], f"and that is not a problem, it is the point ({probs})")

    # The negative case a fix must not break: an ordinary article + SI pair that
    # pairings.tsv says nothing about.
    kh = [{"id": "A1"}, {"id": "A2"}]
    same, probs2 = zs.order_by_pairings("Khare2018Quantitative", kh, pairs)
    check([f["id"] for f in same] == ["A1", "A2"] and probs2 == [],
          "a record the file does not mention is untouched")
    check(zs.order_by_pairings("K", [{"id": "x"}], {})[0] == [{"id": "x"}],
          "and no pairings at all changes nothing")

    # Partial coverage: name one, let the rest fall into the gaps in order.
    three = [{"id": "P1"}, {"id": "P2"}, {"id": "P3"}]
    part, _pp = zs.order_by_pairings("K5", three, {"K5-3": "P1"})
    check([f["id"] for f in part] == ["P2", "P3", "P1"],
          f"a single pairing places that one and the others keep their order "
          f"({[f['id'] for f in part]})")

    # A stale pairing is a PROBLEM, not a silent skip. The file is meant to be
    # the authority, so it naming something the record does not have means the
    # file and the library have diverged and somebody should know.
    _o, stale = zs.order_by_pairings("K6", [{"id": "Q1"}], {"K6": "GONE"})
    check(stale and "not an attachment on this record" in stale[0],
          f"a pairing naming a missing attachment is reported ({stale})")
    _o, far = zs.order_by_pairings("K7", [{"id": "Q1"}], {"K7-4": "Q1"})
    check(far and "the record has 1 attachment" in far[0],
          f"and so is a position the record cannot hold ({far})")

    print("\na stem change is unfinished work, like a failed status")

    # Reordering alone would have repaired nothing: the filehash still matches
    # and a file still exists at the new target -- holding the other paper.
    sdir = tmp / "stem-change"
    (sdir / "text").mkdir(parents=True)
    (sdir / "pdf").mkdir(parents=True)
    (sdir / "pdf" / "Hirota2000Effect.pdf").write_bytes(pdf_bytes)
    (sdir / "text" / "Hirota2000Effect.md").write_text(
        "the OTHER paper's text\n", encoding="utf-8")
    sfiles = {"d1": [{"id": "s1", "mime_type": "application/pdf", "filehash": "hh"}]}
    # The state says this attachment was last written under a DIFFERENT stem.
    sst = {"files": {mm.qualify("s1", backend="zotero"): {"filehash": "hh", "status": "ok",
                                        "stem": "Hirota2000Effect-2"}}}
    gf, gs, _gx, _gr = mm.harvest_attachments(
        fetch_via(NoNetwork()), sfiles, {mm.qualify("d1", backend="zotero"): "Hirota2000Effect"},
        {"d1": DOCS[0]}, sdir, sst, "text", backend="zotero")
    check(gf == 1 and gs == 0,
          f"an attachment whose STEM moved is re-extracted, not skipped "
          f"({gf} extracted, {gs} skipped)")
    check("OTHER paper" not in (sdir / "text" / "Hirota2000Effect.md").read_text(encoding="utf-8"),
          "so the wrong extract is replaced rather than left under the right name")
    check(sst["files"][mm.qualify("s1", backend="zotero")]["stem"] == "Hirota2000Effect",
          "and the state records the stem it actually wrote")

    # Unchanged stem still skips, or every refresh re-extracts the library.
    sst2 = {"files": {mm.qualify("s1", backend="zotero"): {"filehash": "hh", "status": "ok",
                                         "stem": "Hirota2000Effect"}}}
    _f2, s2, _x2, _r2 = mm.harvest_attachments(
        fetch_via(NoNetwork()), sfiles, {mm.qualify("d1", backend="zotero"): "Hirota2000Effect"},
        {"d1": DOCS[0]}, sdir, sst2, "text", backend="zotero")
    check(s2 == 1, f"an unchanged stem still skips ({s2})")

    # An entry with NO recorded stem must be re-examined, not skipped. 0.25.0
    # asserted the opposite -- "nothing should re-extract for want of a field
    # that did not exist" -- and that branch is precisely what stopped the
    # repair 0.25.0 shipped for: the Hirota entries were written by 0.24.0,
    # which recorded no stem, so the fix could not see that the wrong
    # attachment had written the file. Fourth test in this suite found
    # asserting its own defect.
    (sdir / "text" / "Hirota2000Effect.md").write_text("the OTHER paper\n",
                                                        encoding="utf-8")
    sst3 = {"files": {mm.qualify("s1", backend="zotero"): {"filehash": "hh", "status": "ok"}}}
    f3, s3, _x3, _r3 = mm.harvest_attachments(
        fetch_via(NoNetwork()), sfiles, {mm.qualify("d1", backend="zotero"): "Hirota2000Effect"},
        {"d1": DOCS[0]}, sdir, sst3, "text", backend="zotero")
    check(f3 == 1 and s3 == 0,
          f"an entry with no recorded stem cannot be vouched for, so it is "
          f"re-extracted ({f3} extracted, {s3} skipped)")
    check(sst3["files"][mm.qualify("s1", backend="zotero")]["stem"] == "Hirota2000Effect",
          "and it gains a stem, so it is vouched for from then on")

    print("\na Zotero refresh, end to end, offline")

    ZITEM = {"key": "ZK1", "data": {
        "itemType": "journalArticle", "title": "Influence of vinyl ester",
        "creators": [{"creatorType": "author", "firstName": "J.", "lastName": "Shan"}],
        "publicationTitle": "Journal of Applied Polymer Science",
        "volume": "80", "pages": "917-927", "date": "2001", "DOI": "10.1002/app.1171",
        "collections": ["COL1"]}}
    ZCHILD = {"key": "ZA1", "data": {"linkMode": "imported_file",
                                     "parentItem": "ZK1",
                                     "filename": "paper.pdf",
                                     "contentType": "application/pdf",
                                     "md5": "deadbeef"}}

    # Zotero hangs an annotation off the ATTACHMENT, not off the record, so the
    # stub has to route children by parent or the test proves nothing.
    ZANN = {"key": "ZN2", "data": {"itemType": "annotation", "parentItem": "ZA1",
                                   "annotationType": "highlight",
                                   "annotationText": "the second passage",
                                   "annotationPageLabel": "5",
                                   "annotationSortIndex": "00004|000900|00100"}}
    ZANN1 = {"key": "ZN1", "data": {"itemType": "annotation", "parentItem": "ZA1",
                                    "annotationType": "highlight",
                                    "annotationText": "the first passage",
                                    "annotationComment": "worth quoting",
                                    "annotationPageLabel": "5",
                                    "annotationSortIndex": "00004|000100|00080"}}

    class StubZ:
        """One query for all annotations AND one for all attachments.

        Both are bulk now. `asked` records what was actually requested, so a
        test can assert the per-record walk did NOT happen -- the absence of
        2,739 requests is the entire point of the change and is invisible in
        the output otherwise.
        """
        annotations_raise = False
        attachments_raise = False
        def __init__(self, *a, **kw):
            self.base, self.session = "https://api/users/1", None
            self.asked = []
        def items_top(self): return [ZITEM]
        def paged(self, path, quiet=False, **kw):
            self.asked.append((path, kw.get("itemType")))
            if path == "items" and kw.get("itemType") == "annotation":
                if type(self).annotations_raise:
                    raise RuntimeError("400 Client Error on items/HNH4IS55/children")
                return [ZANN, ZANN1]
            if path == "items" and kw.get("itemType") == "attachment":
                if type(self).attachments_raise:
                    raise RuntimeError("502 Bad Gateway")
                return [ZCHILD]
            if path == "items/ZK1/children":
                return [ZCHILD]
            return []

    rout = tmp / "zrefresh"
    rstate = mm.mirror_state_dir(rout)
    # The key already exists, written by zotero in September precisely
    # so that no key moves on the first Zotero refresh.
    mm.save_json(rstate / "citekeys.json", {"zotero:ZK1": "Shan2001Influence"})
    mm.save_json(rstate / "retired.json", {"retired_at": "2026-10-02T00:00:00+00:00",
                                           "reason": "the old backend retired"})
    (rout / "pdf").mkdir(parents=True, exist_ok=True)
    (rout / "pdf" / "Shan2001Influence.pdf").write_bytes(pdf_bytes)

    _Z, _cred = zs.Zotero, zs.load_zotero_credentials
    zs.Zotero = StubZ
    zs.load_zotero_credentials = lambda: ("key", "1")
    try:
        rc_ref = zs.refresh(rout)
    finally:
        zs.Zotero, zs.load_zotero_credentials = _Z, _cred

    check(rc_ref == 0, "the refresh completes")
    final_keys = mm.load_json(rstate / "citekeys.json", {})
    check(final_keys == {"zotero:ZK1": "Shan2001Influence"},
          f"NO key is minted and none moves -- the whole point of namespacing "
          f"the ids in September ({final_keys})")
    bibtext = (rout / "library.bib").read_text(encoding="utf-8")
    check("@article{Shan2001Influence," in bibtext and "app.1171" in bibtext,
          "library.bib is rebuilt from Zotero")
    check((rout / "text" / "Shan2001Influence.md").exists(),
          "the extract is written")
    check("<!-- p. 1 -->" in (rout / "text" / "Shan2001Influence.md").read_text(encoding="utf-8"),
          "with page markers, which are a contract other sessions read")
    check((rout / "pdf" / "Shan2001Influence.pdf").exists(),
          "and the archived PDF survives a text-mode refresh, as it has since 0.11.0")
    check("Shan2001Influence" in (rout / "index.md").read_text(encoding="utf-8"),
          "index.md is rebuilt")
    check(not (rstate / "retired.json").exists(),
          "the frozen marker is cleared: a Zotero refresh is precisely the thing "
          "that stops 'frozen against a dead backend' being true")
    status = (rout / "mirror-status.md").read_text(encoding="utf-8")
    check("FROZEN" not in status and "**ok**" in status,
          f"and the standing staleness notice is replaced by a real run\n{status[:120]}")

    # Annotations and folders are NOT written, and the files that exist are left
    # alone. Said in the docstring; asserted here so it cannot drift into a
    # silent omission.
    annpath = rout / "annotations" / "Shan2001Influence.md"
    check(annpath.exists(), "annotations found through the ATTACHMENT are written")
    anntext = annpath.read_text(encoding="utf-8")
    check(anntext.index("the first passage") < anntext.index("the second passage"),
          "and come out in READING order, from annotationSortIndex -- PDF "
          "rectangle coordinates increase upward, so a raw y would print every "
          "page backwards")
    check("worth quoting" in anntext,
          "a highlight's comment is kept: it is the reader's own words and the "
          "one part not recoverable from the PDF")
    check("p. 5" in anntext,
          "and the printed page LABEL is used, not the zero-based index")

    # ---- one bulk query, not one per record -------------------------------
    # The refresh above went through the new path; this is what it cost. A
    # per-record walk is invisible in the output -- it just takes eleven
    # minutes -- so the absence of those requests has to be asserted.
    probe = StubZ()
    got = zs.ZoteroSource(probe).files_by_doc(["ZK1"])
    check(got == {"ZK1": [{"id": "ZA1", "file_name": "paper.pdf",
                           "mime_type": "application/pdf",
                           "filehash": "deadbeef"}]},
          f"the bulk query groups attachments by parentItem ({got})")
    check(("items", "attachment") in probe.asked,
          "it asks items?itemType=attachment ONCE")
    check(not any(pth.endswith("/children") for pth, _ in probe.asked),
          f"and asks no record for its children at all ({probe.asked})")

    # An attachment whose parent is not a mirrored record is not ours. The
    # per-record form could not produce one; the bulk form asks for every
    # attachment in the library, including children of records that were
    # deleted or are not top-level.
    orphan = zs.ZoteroSource(StubZ()).files_by_doc(["SOMETHINGELSE"])
    check(orphan == {}, f"an attachment whose parent is not asked for is dropped ({orphan})")

    # The fallback costs eleven minutes, so it must be loud and it must work.
    StubZ.attachments_raise = True
    try:
        fb_probe = StubZ()
        fb = zs.ZoteroSource(fb_probe).files_by_doc(["ZK1"])
    finally:
        StubZ.attachments_raise = False
    check(fb == {"ZK1": [{"id": "ZA1", "file_name": "paper.pdf",
                          "mime_type": "application/pdf",
                          "filehash": "deadbeef"}]},
          f"a failed bulk query falls back to the per-record walk ({fb})")
    check(("items/ZK1/children", None) in fb_probe.asked,
          "and the fallback really does ask per record")

    # ---- attachment ORDER is a contract, and bulk does not preserve it ----
    # Position decides the stem: text/<key>.md and text/<key>-2.md. Two
    # attachments coming back in the other order would swap which paper each
    # extract is OF, silently, under names other sessions already quote.
    A, B = {"id": "aaa"}, {"id": "bbb"}
    km = {"zotero:D1": "Key2001One"}
    st = {"files": {"zotero:bbb": {"stem": "Key2001One"},
                    "zotero:aaa": {"stem": "Key2001One-2"}}}
    ordered, anom = zs.order_by_recorded_stems({"D1": [A, B]}, km, st, "zotero")
    check([f["id"] for f in ordered["D1"]] == ["bbb", "aaa"] and not anom,
          f"the recorded stems put the attachments back in their old order ({ordered})")

    # A new attachment has no recorded stem and goes LAST -- first position is
    # already spoken for by the file sitting in text/<key>.md.
    C = {"id": "ccc"}
    ordered2, _ = zs.order_by_recorded_stems({"D1": [C, A, B]}, km, st, "zotero")
    check([f["id"] for f in ordered2["D1"]] == ["bbb", "aaa", "ccc"],
          f"a new attachment is appended, not inserted ({ordered2})")

    # Two attachments claiming one seat cannot both be honoured. Reported, not
    # silently resolved: which is first is a human decision, and pairings.tsv
    # is where it gets recorded.
    st_clash = {"files": {"zotero:aaa": {"stem": "Key2001One"},
                          "zotero:bbb": {"stem": "Key2001One"}}}
    _o3, anom3 = zs.order_by_recorded_stems({"D1": [A, B]}, km, st_clash, "zotero")
    check(len(anom3) == 1 and "twice" in anom3[0],
          f"two attachments claiming one position is reported ({anom3})")

    # A fresh mirror has no stems to be faithful to, and must not crash.
    o4, a4 = zs.order_by_recorded_stems({"D1": [A, B]}, km, {}, "zotero")
    check([f["id"] for f in o4["D1"]] == ["aaa", "bbb"] and not a4,
          f"with no recorded stems the fetch order stands ({o4})")

    # ---- --only resolves both kinds of name, and refuses a typo -----------
    only_km = {"zotero:ZK1": "Shan2001Influence", "mendeley:m1": "Shan2001Influence"}
    only_docs = {"ZK1": {"id": "ZK1"}, "ZK2": {"id": "ZK2"}}
    check(zs.resolve_only(["Shan2001Influence"], only_km, only_docs, "zotero") == {"ZK1"},
          "--only takes a citation key")
    check(zs.resolve_only(["ZK2"], only_km, only_docs, "zotero") == {"ZK2"},
          "--only takes a Zotero item key, which is all a just-pushed record has")
    rc_typo = 0
    try:
        zs.resolve_only(["Shan2001Infleunce"], only_km, only_docs, "zotero")
    except SystemExit as exc:
        rc_typo = str(exc)
    check("Shan2001Infleunce" in str(rc_typo),
          f"and a typo is an ERROR, not a run that extracts nothing and reports "
          f"success ({rc_typo!r})")

    rc_stem = 0
    try:
        zs.resolve_only(["Shan2001Influence-2"], only_km, only_docs, "zotero")
    except SystemExit as exc:
        rc_stem = str(exc)
    check("attachment STEMS" in str(rc_stem)
          and "Shan2001Influence-2  ->  Shan2001Influence" in str(rc_stem),
          "an attachment stem is refused AND mapped to its record: text/<k>-2.md "
          "is a second attachment, not a second record, and a list of extract "
          "FILENAMES is the thing an operator actually has in hand")
    rc_nf = 0
    try:
        zs.resolve_only(["Nosuch-2"], only_km, only_docs, "zotero")
    except SystemExit as exc:
        rc_nf = str(exc)
    check("attachment STEMS" not in str(rc_nf),
          "...and the hint is withheld when the base is not a record either, "
          "so it never invents a record to point at")
    check(zs.resolve_only(["Shan2001Influence"], only_km, only_docs,
                          "zotero") == {"ZK1"},
          "the stem is NOT silently accepted as its record: naming the record "
          "re-extracts every sibling, which is more than --only was asked for")

    # ---- collections come off the records, not from a walk per collection --
    # Measured 2026-10-05 on the live library: 79.7 of 203 seconds. The phase
    # label called it "5, one request each" and it was five PAGED walks over
    # collections holding most of the library. Every item already carries the
    # collections it is in.
    class StubZC(StubZ):
        def paged(self, path, quiet=False, **kw):
            self.asked.append((path, kw.get("itemType")))
            if path == "collections":
                return [{"key": "COL1", "data": {"name": "Cyanate esters"}}]
            return StubZ.paged(self, path, quiet=quiet, **kw)

    csrc = zs.ZoteroSource(StubZC())
    csrc.documents()                      # this is what fills item_collections
    cfolders, cdocs = csrc.collections()
    check(cfolders == [{"id": "COL1", "name": "Cyanate esters"}],
          f"the collection list is still read ({cfolders})")
    check(cdocs == {"COL1": ["ZK1"]},
          f"and membership comes off the records already fetched ({cdocs})")
    check(not any("/items/top" in pth for pth, _ in csrc.z.asked),
          f"with NO per-collection walk ({csrc.z.asked})")

    # Used on its own, with no record list fetched, it must still answer.
    fsrc = zs.ZoteroSource(StubZC())
    ffolders, _fdocs = fsrc.collections()
    check(ffolders == [{"id": "COL1", "name": "Cyanate esters"}]
          and any("collections/COL1/items/top" == pth for pth, _ in fsrc.z.asked),
          f"and falls back to the per-collection walk when it has no records "
          f"({fsrc.z.asked})")

    # ---- HTML entities stored literally in the records --------------------
    # library, 2026-10-05: Inamdar2018Thermoplastic went into Zotero with
    # publicationTitle "Industrial &amp; Engineering Chemistry Research",
    # because Crossref serves it that way and 0.29.x's create branch passed it
    # through. The decode has existed in this repo since the BibTeX writer --
    # on the way OUT. What was missing is the way in.
    ent_items = [
        {"key": "ENT1", "data": {
            "itemType": "journalArticle",
            "title": "Thermoplastic toughening",
            "publicationTitle": "Industrial &amp; Engineering Chemistry Research",
            "DOI": "10.1021/acs.iecr.7b05202",
            "creators": [{"creatorType": "author", "firstName": "S.",
                          "lastName": "O&#39;Brien"}],
            # bookkeeping that must never be rewritten even if it looked odd
            "dateModified": "2026-10-05T00:00:00Z", "version": "12"}},
        {"key": "ENT2", "data": {"itemType": "journalArticle",
                                 "title": "A perfectly ordinary paper",
                                 "publicationTitle": "Journal of Things"}},
    ]
    found = zs.entity_findings(ent_items)
    fields = {(k, f) for k, f, _, _ in found}
    check(("ENT1", "publicationTitle") in fields,
          f"an entity in a record field is found ({sorted(fields)})")
    check(("ENT1", "creators[0].lastName") in fields,
          "including one in an author's name, which the repair file must not "
          "touch but a human needs to know about")
    check(not any(k == "ENT2" for k, _, _, _ in found),
          "and a clean record yields nothing")
    dec = {f: d for k, f, _, d in found if k == "ENT1"}
    check(dec["publicationTitle"] == "Industrial & Engineering Chemistry Research",
          f"the decoded value is what the repair would send ({dec})")

    # The detection is "does decoding change this", not a pattern match, so a
    # bare ampersand and a chemical name do not fire.
    clean = zs.entity_findings([{"key": "ENT3", "data": {
        "itemType": "journalArticle",
        "title": "Acids & bases, and the AT&T problem",
        "publicationTitle": "Jones & Jones"}}])
    check(clean == [], f"a bare ampersand is not an entity ({clean})")

    # And the reason the probe reads records rather than library.bib: the bib
    # writer decodes on output, so the bib cannot show the defect.
    ent_doc = dict(DOCS[0], title="Industrial &amp; Engineering",
                   id="entdoc", source="Industrial &amp; Engineering")
    rendered = mm.bib_entry(ent_doc, "Ent2018Industrial", False)
    check("&amp;" not in rendered and r"\&" in rendered,
          f"library.bib shows \\& where the record holds &amp; -- which is why "
          f"a grep of the bib is a probe that cannot fail ({rendered[:120]!r})")

    # ---- stale state entries, and why a blind prune is not the fix --------
    # library found four on the live library, 2026-10-05: status failed, 404
    # from the file endpoint, all four confirmed permanently deleted from
    # Zotero against a positive control. The defect is not the residue, it is
    # that residue and a live failure are indistinguishable in the file.
    live_files = {"D1": [{"id": "keep1"}, {"id": "keep2"}]}
    st_stale = {"files": {"zotero:keep1": {"status": "ok"},
                          "zotero:keep2": {"status": "ok"},
                          "zotero:gone1": {"status": "failed"},
                          "zotero:gone2": {"status": "ok"},
                          "mendeley:old1": {"status": "ok"}}}
    st_list = zs.stale_state_entries(live_files, st_stale, "zotero", store_present=True)
    check(sorted(st_list) == ["zotero:gone1", "zotero:gone2"],
          f"an entry whose attachment is not listed is stale ({st_list})")
    check("mendeley:old1" not in st_list,
          "and the OTHER backend's entries are never stale by this test -- they "
          "are the frozen legacy half of the map and nothing lists them")
    check(zs.stale_state_entries(live_files, {}, "zotero", store_present=True) == [],
          "an empty state has nothing stale in it")

    # The dangerous coupling: this is computed against THIS RUN's listing. A
    # listing that came back empty would mark every entry stale, and pruning on
    # that would cost a full re-extraction of a library that is perfectly fine.
    everything = zs.stale_state_entries({}, st_stale, "zotero", store_present=True)
    check(len(everything) == 4,
          f"an empty listing marks EVERY zotero entry stale ({len(everything)}) "
          "-- which is why --prune-state refuses to act on one")

    # A stale entry recording a SUCCESSFUL extraction is not the same thing as
    # a stale FAILED one, and the difference decides whether pruning loses
    # anything. On the live library 4 of 7 were failed and 3 were `ok` with
    # page and character counts and no stem -- extracted before 0.26.0, from
    # attachments now gone, with their text/*.md still in the mirror because a
    # refresh deletes nothing. Pruning those severs the extract from any record
    # of its provenance.
    kinds = {(st_stale["files"][k] or {}).get("status") for k in st_list}
    check(kinds == {"failed", "ok"},
          f"the stale set mixes failures and successful extractions ({kinds}) "
          "-- reporting only the failures hides the ones with something to lose")

    # ---- a targeted refresh touches only what it names --------------------
    # library's fixture, 2026-10-05: "--only on one key -> body-hash snapshot
    # of every OTHER text/*.md unchanged". The hazard is not the extraction, it
    # is everything ELSE a refresh rewrites wholesale -- index.md is built from
    # the attachment map, so narrowing that map would rewrite the index with
    # every other record's attachments missing.
    ZITEM2 = {"key": "ZK2", "data": {"itemType": "journalArticle",
                                     "title": "The other paper",
                                     "creators": [{"creatorType": "author",
                                                   "firstName": "B.",
                                                   "lastName": "Other"}],
                                     "date": "2002", "publicationTitle": "J. Two"}}
    ZCHILD2 = {"key": "ZA2", "data": {"linkMode": "imported_file",
                                      "parentItem": "ZK2",
                                      "filename": "other.pdf",
                                      "contentType": "application/pdf",
                                      "md5": "cafe"}}

    class StubZ2(StubZ):
        def items_top(self): return [ZITEM, ZITEM2]
        def paged(self, path, quiet=False, **kw):
            self.asked.append((path, kw.get("itemType")))
            if path == "items" and kw.get("itemType") == "attachment":
                return [ZCHILD, ZCHILD2]
            if path == "items" and kw.get("itemType") == "annotation":
                return []
            return []

    tout = tmp / "ztargeted"
    tstate = mm.mirror_state_dir(tout)
    mm.save_json(tstate / "citekeys.json", {"zotero:ZK1": "Shan2001Influence",
                                            "zotero:ZK2": "Other2002The"})
    (tout / "pdf").mkdir(parents=True, exist_ok=True)
    (tout / "pdf" / "Shan2001Influence.pdf").write_bytes(pdf_bytes)
    (tout / "pdf" / "Other2002The.pdf").write_bytes(pdf_bytes)
    (tout / "text").mkdir(parents=True, exist_ok=True)
    # The sentinel stands in for library's body-hash snapshot: if the targeted
    # run re-extracts this record, the line is gone.
    sentinel = "SENTINEL: this extract must survive a run that did not name it"
    (tout / "text" / "Other2002The.md").write_text(sentinel, encoding="utf-8")
    mm.save_json(tout / "mirror-status.md", {}) if False else None
    (tout / "mirror-status.md").write_text("# Mirror status\n\n- last attempt: "
                                           "2026-01-01 00:00 UTC — **ok** (9.9 min)\n"
                                           "- last successful run: 2026-01-01 00:00 UTC\n",
                                           encoding="utf-8")

    _Z3, _c3 = zs.Zotero, zs.load_zotero_credentials
    zs.Zotero = StubZ2
    zs.load_zotero_credentials = lambda: ("key", "1")
    try:
        rc_only = zs.refresh(tout, only=["Shan2001Influence"])
    finally:
        zs.Zotero, zs.load_zotero_credentials = _Z3, _c3

    check(rc_only == 0, f"a targeted refresh completes ({rc_only})")
    check((tout / "text" / "Shan2001Influence.md").exists(),
          "the named record IS extracted")
    check((tout / "text" / "Other2002The.md").read_text(encoding="utf-8") == sentinel,
          "and every other extract is byte-for-byte untouched")

    tbib = (tout / "library.bib").read_text(encoding="utf-8")
    check("Shan2001Influence" in tbib and "Other2002The" in tbib,
          "library.bib is still rebuilt IN FULL -- a targeted refresh narrows "
          "the extraction and nothing else")
    tindex = (tout / "index.md").read_text(encoding="utf-8")
    check("Shan2001Influence" in tindex and "Other2002The" in tindex,
          "and so is index.md, which is built from the attachment map and would "
          "lose every unnamed record if that map were the narrowed one")

    tstatus = (tout / "mirror-status.md").read_text(encoding="utf-8")
    check("2026-01-01" in tstatus,
          "mirror-status.md is LEFT ALONE: a run that examined one record of "
          "two cannot reset the clock that says the mirror is current")

    # One attachment the API will not describe must not take down 2,732
    # extractions. The .avi on Shan2011How answers 400 on its children endpoint,
    # and annotations ran BEFORE extraction, so the whole run did nothing and
    # wrote no status at all.
    dout = tmp / "zdegrade"
    dstate = mm.mirror_state_dir(dout)
    mm.save_json(dstate / "citekeys.json", {"zotero:ZK1": "Shan2001Influence"})
    (dout / "pdf").mkdir(parents=True, exist_ok=True)
    (dout / "pdf" / "Shan2001Influence.pdf").write_bytes(pdf_bytes)
    _Z2, _c2 = zs.Zotero, zs.load_zotero_credentials
    zs.Zotero = StubZ
    zs.load_zotero_credentials = lambda: ("key", "1")
    StubZ.annotations_raise = True
    try:
        rc_deg = zs.refresh(dout)
    finally:
        StubZ.annotations_raise = False
        zs.Zotero, zs.load_zotero_credentials = _Z2, _c2
    check(rc_deg == 0, f"the run still succeeds when annotations fail ({rc_deg})")
    check((dout / "text" / "Shan2001Influence.md").exists(),
          "and the EXTRACTION still happened -- the expensive irreplaceable "
          "work no longer sits behind the cheap optional work")
    check(not (dout / "annotations").exists(),
          "while no annotations are invented out of a failed query")

    # A run in which every extraction fails must NOT report ok. write_status was
    # called with a hardcoded True until 2026-10-02, so the first real Zotero
    # refresh failed 2,734 of 2,734 and wrote "Everything in this folder is
    # current as of the run above". The fifth instance of this family in this
    # repo, and the first I introduced in brand-new code while documenting the
    # other four.
    fout = tmp / "zfail"
    fstate = mm.mirror_state_dir(fout)
    mm.save_json(fstate / "citekeys.json", {"zotero:ZK1": "Shan2001Influence"})
    mm.save_json(fstate / "retired.json", {"retired_at": "2026-10-02T00:00:00+00:00",
                                           "reason": "the old backend retired"})
    (fout / "pdf").mkdir(parents=True, exist_ok=True)
    (fout / "pdf" / "Shan2001Influence.pdf").write_bytes(pdf_bytes)

    def boom(_data):
        raise ModuleNotFoundError("No module named 'pymupdf'")

    _Z, _cred, _extract = zs.Zotero, zs.load_zotero_credentials, mm.extract_pdf_text
    zs.Zotero = StubZ
    zs.load_zotero_credentials = lambda: ("key", "1")
    mm.extract_pdf_text = boom
    try:
        rc_fail = zs.refresh(fout)
    finally:
        zs.Zotero, zs.load_zotero_credentials = _Z, _cred
        mm.extract_pdf_text = _extract

    check(rc_fail == 1, f"a refresh whose extractions all fail exits non-zero ({rc_fail})")
    fstatus = (fout / "mirror-status.md").read_text(encoding="utf-8")
    check("FAILED" in fstatus and "**ok**" not in fstatus,
          f"and mirror-status.md says FAILED, not ok\n{fstatus[:100]}")
    check("current as of the run above" not in fstatus,
          "and does not tell the reader the folder is current")
    check((fstate / "retired.json").exists(),
          "and a failed run does NOT get to clear the frozen marker and declare "
          "the mirror live again")

    print("\ncitemap: a mapping is verified per paper, or there is no file")
    import citemap as cmap
    from refs import Ref as _Ref

    # Crossref deposits "Brader M. L."; the printed list reads "Brader, M. L.".
    # Comparing the whole field scores a page holding the right name as a miss,
    # which is what made a 400-paper measurement understate this on 2026-10-15.
    check(cmap.surname("Brader M. L.") == "Brader",
          "a deposited author with initials reduces to the family name")
    check(cmap.surname("Goldman J.") == "Goldman", "one initial too")
    check(cmap.surname("Blundell") == "Blundell",
          "and a bare family name is left alone, since deposits carry both shapes")
    check(cmap.surname("CD Rizzuto") == "Rizzuto",
          "Nature puts the initials IN FRONT, and that shape must work too -- "
          "stripping by position is what kept being wrong")
    check(cmap.surname("SC Harrison") == "Harrison", "whatever the spacing")
    check(cmap.surname("van der Waals") == "Waals",
          "a multi-word name yields its longest name word, which is enough for "
          "a whole-word search and is not a bibliography entry")
    check(cmap.surname("Li") == "",
          "and a name too short to be evidence yields nothing, so it is never "
          "matched against a window")
    check(cmap.names_match("Brader", "Brader, M. L. (1997) Zinc coordination"),
          "the surname is then found in the extract's own entry")
    check(not cmap.names_match("Li", "Ligand binding in the insulin hexamer"),
          "and a short surname does not match inside a longer word")

    check(cmap.expand("1-4") == [1, 2, 3, 4], "a small range cites every work in it")
    check(cmap.expand("5,7") == [5, 7], "a list cites exactly what it names")
    check(cmap.expand("1-150") == [1, 150],
          "a 150-wide 'range' is a page span or a residue span, never 150 "
          "citations, so it is not expanded")

    # The regression that cost a measurement: selecting the style with the loose
    # superscript pattern let it win on papers that plainly use brackets.
    bracket_prose = " ".join(f"claim [{i}] and more text here." for i in range(1, 30))
    check(cmap.detect_style(bracket_prose) == "bracket",
          "a bracket-style paper is detected as bracket, not superscript")
    _got = sorted(cmap.markers_in(
        "water12 and 50 nm3 and Figure 3 and shown.14", "super"))
    check(_got == [12, 14],
          f"a unit and a figure number are not citation markers ({_got})")

    NAMES = ["Alpha", "Bravo", "Charlie", "Delta", "Echo", "Foxtrot", "Golf",
             "Hotel", "India", "Juliet", "Kilo", "Lima", "Mike", "November"]
    reflist = "\n".join(f"{i}. {n}, X. Y. A title. J. Testing 1990, 1, 1."
                        for i, n in enumerate(NAMES, 1))
    extract = ("<!-- p. 1 -->\n\nA claim [1] and another [2,3].\n\n"
               "<!-- p. 2 -->\n\nMore [4] here.\n\nReferences\n\n" + reflist)
    refs_true = [_Ref(label=str(i), author=f"{n} X. Y.") for i, n in enumerate(NAMES, 1)]

    v = cmap.verify_ordinal(extract, refs_true)
    check(v["verdict"] == "confirmed",
          f"marker N meaning reference N is confirmed when it does ({v['verdict']}, "
          f"true={v['rates']['true']:.2f})")

    # An extra leading entry in the deposit: marker N then means reference N+1.
    # Letcher1972Thermodynamicsa is the real one -- true 0.20 against 1.00.
    refs_off = [_Ref(label="0", author="Zulu X. Y.")] + refs_true
    v_off = cmap.verify_ordinal(extract, refs_off)
    check(v_off["verdict"] == "offset",
          f"a deposit carrying one extra entry is called an OFFSET, not a "
          f"failure, because a human may want to look ({v_off['verdict']})")
    check("N+1" in v_off["why"], f"and the report says which way ({v_off['why'][:60]})")

    # Names that are nowhere near the numbers: every arm silent.
    refs_wrong = [_Ref(label=str(i), author=f"Nonesuch{i}berg Q.")
                  for i in range(1, 15)]
    v_no = cmap.verify_ordinal(extract, refs_wrong)
    check(v_no["verdict"] in ("no-signal", "failed"),
          f"a mapping with nothing behind it is not confirmed ({v_no['verdict']})")

    # No evidence is not evidence: an extract with no numbered entries at all
    # must not be written, however plausible the deposit looks.
    bare = "<!-- p. 1 -->\n\nA claim [1] and another [2].\n\nNo reference list here."
    v_bare = cmap.verify_ordinal(bare, refs_true)
    check(v_bare["verdict"] != "confirmed",
          f"an extract whose entries cannot be located is never confirmed "
          f"({v_bare['verdict']})")

    check(cmap.verify_ordinal(extract, refs_true[:3])["verdict"] == "unverifiable",
          "too few deposited surnames to compare is its own verdict")

    # Three Cell Press papers of one citation style drew three different
    # verdicts, none of which was true of any of them. "failed" asserts the
    # mapping does not hold; for these there is no mapping to hold.
    named = " ".join(f"as shown previously (Rizzuto et al., {1990+i}) and "
                     f"again (Smith and Jones, {1995+i})." for i in range(8))
    check(cmap.cites_by_name(named),
          "a paper citing by author and year is recognized before any scoring")
    check(not cmap.cites_by_name(bracket_prose),
          "and a numbered paper is not")
    na = {"verdict": "not-applicable", "rates": {},
          "why": "cites by author and year"}
    out_na = cmap.render("Name2001Year", "10.1/y", refs_true, [], na, [], 999)
    check("Markers by page" not in out_na,
          "an author-year paper's file carries no page map")
    check("not a failure" in out_na and "nothing inferred" in out_na,
          "and says the absence is a property of the paper, not a refusal")
    check('<a id="ref-1">' in out_na,
          "while still resolving the reference list, which is a fact about the "
          "DOI rather than an inference")

    # A refresh never deletes citations/, but it DOES rewrite text/ on a
    # re-extraction, which can move the page markers the file points at.
    sdir = tmp / "stalemirror"
    (sdir / "text").mkdir(parents=True, exist_ok=True)
    (sdir / "citations").mkdir(parents=True, exist_ok=True)
    def _pair(key, recorded, actual, verdict="confirmed"):
        (sdir / "citations" / f"{key}.md").write_text(
            f"---\ncitekey: {key}\nverified: {verdict} -- x\n"
            f"extract-characters: {recorded}\n---\n", encoding="utf-8")
        (sdir / "text" / f"{key}.md").write_text(
            f"---\ncitekey: {key}\ncharacters: {actual}\n---\n\nbody",
            encoding="utf-8")
    _pair("Same2001Paper", 500, 500)
    _pair("Moved2002Paper", 500, 777)
    _pair("Named2003Paper", 500, 777, verdict="not-applicable")
    (sdir / "citations" / "Gone2004Paper.md").write_text(
        "---\ncitekey: Gone2004Paper\nverified: confirmed -- x\n"
        "extract-characters: 500\n---\n", encoding="utf-8")
    # A character count collides. An OCR correction that swaps characters
    # without changing the length moves the page markers and leaves the count
    # identical -- a faithful index over changed source, which is the exact
    # failure the check exists to catch.
    _a = "---\ncitekey: X\ncharacters: 9\n---\n\nthe body here"
    _b = "---\ncitekey: X\ncharacters: 9\n---\n\nteh body here"
    check(len(_a) == len(_b) and cmap.extract_sha(_a) != cmap.extract_sha(_b),
          "a same-length edit changes the hash, where a count could not see it")
    _c = "---\ncitekey: X\ntitle: corrected\ncharacters: 9\n---\n\nthe body here"
    check(cmap.extract_sha(_a) == cmap.extract_sha(_c),
          "but a frontmatter-only rewrite does not, since no page marker moved "
          "and marking 1,048 files stale for that teaches the reader to ignore "
          "the report")

    st, orph, cos, okn = cmap.stale_report(sdir)[:4]
    check(okn == 1 and st == ["Moved2002Paper"],
          f"a page map built on a different extract is reported stale "
          f"({okn} ok, {st})")
    check(cos == ["Named2003Paper"],
          f"an author-year file is reported APART: it carries no page map, so "
          f"a changed extract leaves nothing in it wrong ({cos})")
    check(orph == ["Gone2004Paper"],
          f"and a file whose extract is gone is named, not deleted ({orph})")

    # A citations file for a DELETED record is worse than a stale extract: it
    # carries resolved citation keys and reads as current. A refresh deletes
    # nothing, so the extract survives too and the orphan test cannot see it.
    (sdir / "library.bib").write_text(
        "".join(f"@article{{{k},\n doi={{10.1/{k}}}\n}}\n" for k in
                ("Same2001Paper", "Moved2002Paper", "Named2003Paper",
                 "Gone2004Paper")), encoding="utf-8")
    _pair("Deleted2005Paper", 500, 500)
    st2, orph2, _c2, _o2, gone_ = cmap.stale_report(sdir)
    check(gone_ == ["Deleted2005Paper"],
          f"a citations file whose record has left library.bib is named ({gone_})")
    check("Deleted2005Paper" not in st2 and "Deleted2005Paper" not in orph2,
          "and is not confused with a moved extract or a missing one")
    # The split is by PROVENANCE, not by whether a page map is present. When
    # list-only meant author-year the list came from Crossref and a changed
    # extract really did leave only the stamp out of date. A PARSED list is
    # downstream of the text, and `library` found one carrying two references
    # run together while --stale said nothing in it was wrong.
    def _listonly(key, src, recorded, actual):
        (sdir / "citations" / f"{key}.md").write_text(
            f"---\ncitekey: {key}\nsource: {src}\nverified: parsed -- x\n"
            f"extract-characters: {recorded}\n---\n", encoding="utf-8")
        (sdir / "text" / f"{key}.md").write_text(
            f"---\ncitekey: {key}\ncharacters: {actual}\n---\n\nbody",
            encoding="utf-8")
    _listonly("Parsed2006Paper", "extract", 500, 777)
    _listonly("Deposit2007Paper", "crossref", 500, 777)
    (sdir / "library.bib").write_text(
        (sdir / "library.bib").read_text(encoding="utf-8")
        + "".join(f"@article{{{k},\n doi={{10.1/{k}}}\n}}\n"
                  for k in ("Parsed2006Paper", "Deposit2007Paper")),
        encoding="utf-8")
    st4, _o4, cos4, _ok4, _g4 = cmap.stale_report(sdir)
    check("Parsed2006Paper" in st4 and "Parsed2006Paper" not in cos4,
          f"a list-only file PARSED from the extract is stale when the extract "
          f"changes -- its entries are downstream of the text ({st4})")
    check("Deposit2007Paper" in cos4 and "Deposit2007Paper" not in st4,
          f"while a deposit's list does not change when the extract does "
          f"({cos4})")

    check(orph2 == ["Gone2004Paper"],
          f"while a record still in library.bib with no extract stays an "
          f"orphan ({orph2})")
    (sdir / "library.bib").unlink()

    # Files written before the hash existed stay checkable by their count --
    # weakly, but a weak check that names the file beats no check at all.
    hdir = tmp / "hashmirror"
    (hdir / "text").mkdir(parents=True, exist_ok=True)
    (hdir / "citations").mkdir(parents=True, exist_ok=True)
    _body = "\n\nbody text that will move"
    _ext = f"---\ncitekey: Hash2005Paper\ncharacters: 9\n---{_body}"
    (hdir / "text" / "Hash2005Paper.md").write_text(_ext, encoding="utf-8")
    (hdir / "citations" / "Hash2005Paper.md").write_text(
        f"---\ncitekey: Hash2005Paper\nverified: confirmed -- x\n"
        f"extract-sha: {cmap.extract_sha(_ext)}\nextract-characters: 9\n---\n",
        encoding="utf-8")
    st2, _, _, ok2, _g = cmap.stale_report(hdir)
    check(ok2 == 1 and not st2,
          f"a hash that still matches reads as in step ({ok2}, {st2})")
    (hdir / "text" / "Hash2005Paper.md").write_text(
        _ext.replace("body text", "bodr text"), encoding="utf-8")
    st3, _, _, ok3, _g3 = cmap.stale_report(hdir)
    check(st3 == ["Hash2005Paper"] and ok3 == 0,
          f"and the hash catches a change the count agrees with ({st3})")

    # A refusal about VERIFICATION is not a refusal about the data. The
    # deposited list needs no checking; only the marker mapping does.
    check("unverifiable" in cmap.LIST_ONLY and "no-signal" in cmap.LIST_ONLY,
          "a paper whose mapping could not be CHECKED still gets its "
          "reference list")
    # Excluded until 2026-10-23. Two records gained a DOI, their deposits then
    # failed verification, and the papers LOST reference lists they had been
    # carrying from a parse -- worse off for acquiring an identifier. What
    # `failed` impeaches is the MAPPING, and a list-only file publishes none.
    check("failed" in cmap.LIST_ONLY and "offset" in cmap.LIST_ONLY,
          "a mapping that was checked and DISAGREED still yields the list: the "
          "verdict impeaches the mapping, and the file publishes no mapping")
    for _v, _want in (("failed", "did NOT match"),
                      ("offset", "an entry the printed one does not")):
        _o = cmap.render("F2001Paper", "10.1/z", refs_true, [],
                         {"verdict": _v, "rates": {}, "why": "w"}, [], 1)
        check(_want in _o and "deposit order" in _o,
              f"and says which it was ({_v}), beside the standing warning that "
              f"the order was never checked")
    for _v in cmap.LIST_ONLY:
        _o = cmap.render("L2001Paper", "10.1/z", refs_true, [],
                         {"verdict": _v, "rates": {}, "why": "w"}, [], 1)
        check("## No page map" in _o and "Markers by page" not in _o,
              f"every list-only file says so in the body, so a reader can tell "
              f"without reading the front matter ({_v})")
    _num = cmap.render("N2001Paper", "10.1/z", refs_true, [],
                       {"verdict": "unverifiable", "rates": {}, "why": "w"}, [], 1)
    check("deposit order" in _num and "not as a lookup table" in _num,
          "a NUMERIC paper's list warns that the order was never checked "
          "against the paper's own numbering -- its text holds markers a "
          "reader would otherwise resolve against it by hand")
    _ay = cmap.render("A2001Paper", "10.1/z", refs_true, [],
                      {"verdict": "not-applicable", "rates": {}, "why": "w"}, [], 1)
    check("deposit order" not in _ay,
          "and an author-year paper's does not, having no marker to resolve")

    # A list read out of the extract is the weakest thing citations/ holds,
    # and the file has to say so rather than inherit the deposit's wording.
    _pz = cmap.render("P2001Paper", "", refs_true, [],
                      {"verdict": "parsed", "rates": {}, "why": "w"}, [], 1, "",
                      'numbered "N." style; 20 entries did not survive extraction')
    check("PARSED from the printed list" in _pz and "derived, not publisher" in _pz,
          "a parsed file names its provenance in the front matter")
    check("publisher's deposited reference list" not in _pz,
          "and does NOT inherit the deposit's wording, which would contradict "
          "the warning directly beneath it")
    check("may be incomplete" in _pz and "leaves no trace here" in _pz,
          "it warns that a dropped entry is invisible -- a short parse and a "
          "short bibliography look identical once written")
    check("20 entries did not survive extraction" in _pz,
          "and carries the parse's own account of what it lost")
    check("## No page map" in _pz and "Markers by page" not in _pz,
          "a parsed list never earns a page map: the numbers and the text come "
          "from the same place, so checking one against the other is circular")
    _dep = cmap.render("D2001Paper", "10.1/z", refs_true, [],
                       {"verdict": "unverifiable", "rates": {}, "why": "w"}, [], 1)
    check("publisher's deposited reference list" in _dep
          and "derived, not publisher" not in _dep,
          "while a deposited list still says it is one")

    # A numbered run in the body is not a reference list. This is the one
    # failure in citemap that is INVISIBLE from inside the file -- it looks
    # like a reference list and reports how many entries it lost, so the
    # "did not survive extraction" line makes a fabrication read as the more
    # rigorous of the two. Rejected, not labeled.
    import refs as _R
    import identify as _ib2
    check({"dataset", "component", "peer-review"} <= _ib2.NOT_A_PAPER,
          "a Crossref title search skips datasets: one returned the PDB entry "
          "10.2210/pdb1grl/pdb for a paper at 0.94 title similarity")
    check("proceedings-article" not in _ib2.NOT_A_PAPER
          and "book-chapter" not in _ib2.NOT_A_PAPER
          and "posted-content" not in _ib2.NOT_A_PAPER,
          "but keeps proceedings, chapters and preprints, which are papers "
          "someone files")
    def _mk(bodies):
        return [_R.Ref(label=str(i), raw=b) for i, b in enumerate(bodies, 1)]
    real = _mk(["Alper, H. E., and T. R. Stouch. 1995. Orientation and "
                "diffusion of a drug analogue in biomembranes. J Phys Chem "
                "99:5724-5731." for _ in range(12)])
    ok_, why_ = _R.list_quality(real)
    check(ok_, f"a list of reference-shaped entries passes ({why_})")

    para = _mk(["It is understood that the amount of compound dosed per day "
                "may be administered in any suitable manner. " * 12
                for _ in range(11)])
    ok_p, why_p = _R.list_quality(para)
    check(not ok_p, f"numbered PARAGRAPHS are refused -- a patent is not a "
                    f"bibliography ({why_p[:50]})")

    # Rubin1965Random: six entries, one a discursive footnote that Physical
    # Review of 1965 really did number among its references. The median says
    # paragraph; the bottom quarter says list. Over-rejecting this one was the
    # specific risk `library` named.
    mixed = _mk(["Whittaker, E. T. and Watson, G. N., Modern Analysis, "
                 "Cambridge University Press (1927), p. 133.",
                 "Feller, W., Probability Theory, Wiley (1950), p. 254.",
                 "E. T. Jaynes, Phys. Rev. 106, 620 (1957).",
                 "Jaynes, E. T., a discursive footnote of the kind this "
                 "journal numbers in Phys. Rev. " * 30,
                 "Rubin, M., a second long discursive footnote, equally "
                 "numbered in Phys. Rev. " * 30,
                 "M. Rubin, J. Math. Phys. 6, 1055 (1965)."])
    ok_m, why_m = _R.list_quality(mixed)
    check(ok_m, f"a real list is kept even when half its entries are long, "
                f"because a real list has short ones in it ({why_m})")

    pages_run = _mk([f"HOWARD A. LEVINE AND BRIAN D. SLEEMAN where p is again "
                     f"the mean value of the quantity under study. " * 10
                     for _ in range(27)])
    for i, r in enumerate(pages_run):
        r.label = str(699 + i)
    ok_l, why_l = _R.list_quality(pages_run)
    check(not ok_l, f"and page numbers with prose attached are refused ({why_l[:46]})")
    short_but_numbered = _mk(["A. Author, Journal of Testing 1, 1-9 (1990)."
                              for _ in range(6)])
    for i, r in enumerate(short_but_numbered):
        r.label = str(100 + i * 150)
    ok_n, why_n = _R.list_quality(short_but_numbered)
    check(not ok_n and "numbering is not a reference list" in why_n,
          f"an implausible highest entry number is refused on its own, even "
          f"when the entries are short and name a journal ({why_n[:48]})")

    # Same assumption about author initials, third outing: it cost the Sougrat
    # reading in ROADMAP 34 and then six wrong rejections.
    for _style in ("Graham CH, Lala PK:", "Arakawa T, Yphantis DA,",
                   "CRESTFIELD, A. M.,", "Andersen, A. S.,"):
        check(_R.AUTHOR_YEAR.match(_style),
              f"an entry opening {_style!r} is recognized")

    # A reference list routinely arrives as ONE line: clean_page_text turns a
    # newline inside a paragraph into a space, and a bibliography is exactly
    # that shape. Splitting on line starts then finds nothing -- which is why
    # four of six wrongly rejected records had their heading found and zero
    # entries parsed.
    reflowed = ("References " + " ".join(
        f"({i}) M. S. Author{i}, \u201cA title here\u201d, J. Testing {i}, {i}00 (19{70+i})."
        for i in range(1, 13)))
    ent, how = _R.split_inline(reflowed)
    check(len(ent) == 12 and "inline" in how,
          f"a reflowed numbered list is split on its inline markers ({len(ent)}, {how})")
    check(ent[0][0] == "1" and "Author1" in ent[0][1],
          f"starting at the first entry ({ent[0]})")

    # The write-side failures the length guard cannot see: table rows are
    # SHORT, which is the evidence that guard trusts.
    rows = _mk([f"Xenopus myocyte Fetal 1.0 - - 10000 25 {i} 30000" for i in range(9)])
    ok_r, why_r = _R.list_quality(rows)
    check(not ok_r,
          f"table rows are refused though they are short -- a reference names a "
          f"journal, publisher or page range, a table row names nothing ({why_r[:44]})")
    eqs = _mk([f"P = 2 D e; = 2eAE t D 1 2 ; where e is energy {i}" for i in range(8)])
    check(not _R.list_quality(eqs)[0], "and so are numbered equations")
    check(_R.points_outward("Braig, K. (1995) Nat. Struct. Biol. 2, 1083-1094"),
          "a real entry points outward by its journal")
    check(_R.points_outward("Andersen, A. S. (1990) 29, 7363-7366"),
          "or by a volume and page range alone")
    check(not _R.points_outward("The indices i run over cartesian coordinates"),
          "and a note points nowhere")

    # "Points outward" alone passed two fabrications whose prose names
    # journals and places: a section outline and a journal masthead.
    outline = _mk([f"Section {n} gives a brief introduction to the "
                   f"two-dimensional nine-velocity LBE model of Phys. Rev. E"
                   for n in ("II", "III", "IV", "V", "VI", "VII", "VIII", "IX",
                             "X", "XI")])
    ok_o, why_o = _R.list_quality(outline)
    check(not ok_o and "name an author" in why_o,
          f"a section outline is refused though it names a journal ({why_o[:44]})")
    masthead = _mk(["Yoon IBM Almaden Research Center, San Jose, California "
                    "95120-6099 (Received 4 April 1988) Phys. Rev. A"] * 10)
    check(not _R.list_quality(masthead)[0],
          "and so is a masthead, for the same reason")
    check(_R.AUTHORISH.search("Graham CH, Lala PK:")
          and not _R.AUTHORISH.search("Yoon IBM Almaden Research"),
          "the comma is what separates joined initials from a company acronym")

    # An entry numbered 0 is a table row or a figure label; a reference list
    # starts at 1. A locator that produced one started too high.
    with_zero = _mk(["Adams, P. R. (1981). Receptor kinetics. J Membrane Biol 58, 161."
                     for _ in range(12)])
    with_zero[0].label = "0"
    with_zero[0].raw = "0 1.0 - - 10000 25 25 30000"
    ok_z, why_z = _R.list_quality(with_zero)
    check(ok_z and "trimmed" in why_z,
          f"a junk head entry is trimmed rather than condemning the list ({why_z[:52]})")

    check(any(n == "@N#" for n, _ in _R.NUMBER_STYLES),
          "Physical Review's [21] OCR'd as @21# is a known numbering style")
    # AIP/APS footnote numbering: the number runs into the initials and there
    # is no heading anywhere in the paper.
    _nin = dict(_R.NUMBER_STYLES)["NInit"]
    check(_nin.match("9D. S. McKenzie, J. Phys. A 6, 338 (1973)."),
          "a reference numbered straight into its initials is recognized")
    check(not _nin.match("1996 Transporting therapeutics across the barrier"),
          "while a bare year followed by prose is not")

    # A page whose letters are uniformly rotated passes every test built on
    # character classes: all letters, properly spaced, the right length.
    _plain = ("the structure of the protein was determined and the data were "
              "refined with the same method that was used for the other "
              "proteins in this family which are known to bind ") * 6
    _rot = mm._rotate(_plain, -3)
    check(not mm.shift_encoded(_plain), "ordinary prose is not shift-encoded")
    check(mm.shift_encoded(_rot),
          "the same prose rotated by three is -- which no alnum-share test can "
          "see, since it is still all letters")
    # The first version counted " the " WITH its spaces, which works on a
    # cleaned page and not on the raw pdftotext output the repair step has to
    # judge. `library` found the page being repaired rather than dropped, so
    # --ocr never saw an empty attachment.
    _nospace = _plain.replace(" ", "")
    check(not mm.shift_encoded(_nospace)
          and mm.shift_encoded(_rot.replace(" ", "")),
          "and the verdict does not depend on spacing, which the raw text "
          "being judged may not have")
    check(not mm.shift_encoded("".join(chr(33 + (i % 60)) for i in range(2000))),
          "punctuation noise is left to the alnum-share test, not claimed "
          "as a rotation")
    check(not mm.shift_encoded("Der Aufbau des Proteins wurde bestimmt und "
                               "die Daten wurden mit derselben Methode "
                               "verfeinert welche " * 8),
          "a German page scores low on English fragments too, and is saved by "
          "the requirement that some ROTATION do better")
    # Sequence data is not prose and must never be rotated into "prose". A
    # four-letter alphabet produces English fragments under some shift by
    # chance -- measured at 239 against the page's own 42.
    _dna = "GCCAACCCCTACGAGCGCGGCCCCAACCCGACCGACGCCCTGCTCGAAGCCAGCAGCGGC" * 20
    check(not mm.shift_encoded(_dna),
          "a page of DNA is never called shift-encoded, however well it "
          "rotates")
    check(not mm.shift_encoded(_dna + _plain),
          "nor is one where sequence carries most of the letters and prose "
          "the rest, which is the real shape -- a plasmid map with a caption")
    check(mm.shift_encoded(_rot + "ACGT" * 5),
          "while a rotated page with a little sequence in it is still caught")

    # An entry's TEXT can be wrong, not only absent. Two-column extraction
    # interleaves the columns, so one parsed entry carries the end of one
    # reference and the start of another. No parser recovers that -- but the
    # file can say which entries look that way.
    check(_R.looks_glued("Anderson, J. Chem. Phys. 58 (1973) 4684. "
                         "[ 3lC.H. Bennett, in: Algorithms for chemical computation"),
          "an entry carrying another entry's label is flagged as glued")
    check(not _R.looks_glued("Adams, P. R. (1981). Acetylcholine receptor "
                             "kinetics. Journal of Membrane Biology 58, 161-174."),
          "and an ordinary reference is not")
    check(not _R.looks_glued("Kyle, B. G."),
          "nor is a short fragment, which is a different defect")
    _g = cmap.render("G2001Paper", "", refs_true, [],
                     {"verdict": "parsed", "rates": {}, "why": "w"}, [], 1, "",
                     "note", 3)
    check("Two references run together is the extraction" in _g and "3 of these" in _g,
          "a parsed file says how many of its entries look run together")
    _g0 = cmap.render("G2001Paper", "", refs_true, [],
                      {"verdict": "parsed", "rates": {}, "why": "w"}, [], 1, "",
                      "note", 0)
    check("a check, not a guarantee" in _g0,
          "and when none do, says that is a check rather than a promise")

    # An inbox stops being a work queue the moment finished items stay in it.
    # `library` could not tell a fresh drop from an already-filed one without
    # a 2,758-item dry run, and inbox/ syncs to every laptop.
    ibx = tmp / "inboxretire"
    (ibx / "inbox").mkdir(parents=True, exist_ok=True)
    src = ibx / "inbox" / "paper.pdf"
    src.write_bytes(b"%PDF-1.4 filed")
    _real_filed_dir = zi.filed_dir
    try:
        zi.filed_dir = lambda: ibx / "cache-filed"
        check(zi.retire_filed(src, keep=True) == "" and src.exists(),
              "--keep-inbox leaves the file where the operator put it")
        check(zi.retire_filed(src, keep=False) == "" and not src.exists()
              and (ibx / "cache-filed" / "paper.pdf").exists(),
              "otherwise it moves OUT of the mirror, which is the point: "
              "inbox/ syncs and the cache does not")
        # Two different PDFs can arrive under one publisher's download name.
        src.write_bytes(b"%PDF-1.4 a different paper")
        check(zi.retire_filed(src, keep=False) == ""
              and (ibx / "cache-filed" / "paper-2.pdf").read_bytes()
              == b"%PDF-1.4 a different paper",
              "and a name collision is suffixed, never overwritten -- the "
              "second file is not evidence about the first")

        # THE SIDECAR'S WORK IS DONE WHEN THE PDF'S IS. Left behind, it is an
        # orphan in the Syncthing tree that `still_needing_a_person` reports
        # on every subsequent run -- this same midden, rebuilt one file at a
        # time by the procedure that is supposed to use it.
        src.write_bytes(b"%PDF-1.4 a thesis")
        side = ibx / "inbox" / "paper.json"
        side.write_text('{"title": "A thesis"}', encoding="utf-8")
        check(zi.retire_filed(src, keep=True) == "" and side.exists(),
              "--keep-inbox keeps the sidecar too -- it is one unit")
        check(zi.retire_filed(src, keep=False) == "" and not side.exists()
              and (ibx / "cache-filed" / "paper-3.json").exists(),
              "otherwise the sidecar leaves with its PDF, and follows the "
              "PDF's collision suffix so the pair keeps one stem")
        # And the PDF filing alone is still a complete success: a PDF with no
        # sidecar must not acquire a complaint about one.
        src.write_bytes(b"%PDF-1.4 no sidecar here")
        check(zi.retire_filed(src, keep=False) == "",
              "a PDF with no sidecar retires silently, as it always did")
    finally:
        zi.filed_dir = _real_filed_dir

    # A CROSS-FILESYSTEM move, library 2026-12-16. `Path.replace` is os.replace
    # and cannot cross a filesystem boundary, so a paper named on the command
    # line from a scratch directory on tmpfs -- the normal path for one an agent
    # fetched rather than one Cameron saved into inbox/ -- failed to archive
    # with [Errno 18]. It happened six times, and every occurrence was a
    # frightening message attached to a run whose UPLOAD had succeeded.
    #
    # os.rename AND os.replace are made to fail the way a filesystem boundary
    # makes them fail, because the alternative is a test that needs two
    # filesystems and therefore does not run anywhere it matters.
    #
    # BOTH, and that is the whole regression. `Path.replace` calls os.replace;
    # `shutil.move` calls os.rename and falls back to copy+unlink. Patching
    # only os.rename would leave the defective version passing -- os.replace
    # would quietly succeed, both files being on one filesystem here -- so the
    # test would guard nothing and look exactly like one that did. Patching
    # both means the old line fails this and the new one survives it.
    _real_filed_dir, _real_rename, _real_replace = zi.filed_dir, os.rename, os.replace
    try:
        zi.filed_dir = lambda: ibx / "cache-xdev"
        src = ibx / "inbox" / "fromtmpfs.pdf"
        src.parent.mkdir(parents=True, exist_ok=True)
        src.write_bytes(b"%PDF-1.4 fetched into a scratch dir")

        def _exdev(*a, **kw):
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        os.rename = os.replace = _exdev
        msg = zi.retire_filed(src, keep=False)
        check(msg == "",
              f"a cross-device move archives the file rather than reporting "
              f"a failure on a run that worked ({msg!r})")
        check((ibx / "cache-xdev" / "fromtmpfs.pdf").read_bytes()
              == b"%PDF-1.4 fetched into a scratch dir",
              "the bytes arrive intact at the destination")
        check(not src.exists(),
              "and the source leaves inbox/, so the queue actually drains")
    finally:
        os.rename, os.replace = _real_rename, _real_replace
        zi.filed_dir = _real_filed_dir

    # The closing line exists so a leftover reads as DELIBERATE. Reading the
    # directory made it say the opposite under --keep-inbox, where every
    # successfully filed PDF stays put by request.
    (ibx / "inbox").mkdir(parents=True, exist_ok=True)
    for n in ("filed.pdf", "alreadythere.pdf", "notapaper.pdf", ".hidden.pdf"):
        (ibx / "inbox" / n).write_bytes(b"%PDF-1.4 x")
    check(zi.still_needing_a_person(ibx, {"filed.pdf", "alreadythere.pdf"})
          == ["notapaper.pdf"],
          "only what the run did not deal with is listed, so a file kept on "
          "purpose is not reported as needing a person")
    check(zi.still_needing_a_person(ibx, set())
          == ["alreadythere.pdf", "filed.pdf", "notapaper.pdf"],
          "and with nothing handled, everything present is still named")
    check(".hidden.pdf" not in zi.still_needing_a_person(ibx, set()),
          "dotfiles are not work")

    # A message must not assert a cause its test did not check. This one said
    # "a scan with no text layer" on a length test, and `library` found a
    # probe with a text layer pdftotext reads fine that is merely short.
    _rd2, _pt2, _cs2 = _ib.resolve_doi, _ib.pdf_text, _ib.crossref_search
    try:
        _ib.pdf_text = lambda *_a, **_k: "Short native first page."
        _ib.resolve_doi = lambda _d: None
        _ib.crossref_search = lambda _t: None
        _m, _k2, _why2 = _ib.identify(zdir / "real.pdf")
        check(_m is None and "characters of text" in _why2,
              f"the refusal reports the LENGTH it measured ({_why2[:48]})")
        check("usually a scan" in _why2 and "sometimes a short first page" in _why2,
              "and offers the cause as the likely one rather than the "
              "established one, since the test cannot tell them apart")
        check("rename it to its DOI" in _why2,
              "while the remedy, which is the same either way, is unchanged")
    finally:
        _ib.resolve_doi, _ib.pdf_text, _ib.crossref_search = _rd2, _pt2, _cs2

    pages = cmap.split_pages(extract)
    check([p for p, _t, _o in pages] == [1, 2],
          f"the extract's own page markers delimit the pages "
          f"({[p for p, _t, _o in pages]})")
    check(all(extract[o:o + 8] == tx[:8] for _p, tx, o in pages if tx[:8]),
          "and each page carries its offset in the body, which is what lets a "
          "bibliography be cut out of a page it shares with prose")

    # The bibliography's own numbering is not a set of citations. A reference
    # page carries no claims, so mapping it says a paper's last pages are its
    # most densely cited, which is backwards.
    bib_extract = (
        "<!-- p. 1 -->\n\nA claim [1] and another [2].\n\n"
        "<!-- p. 2 -->\n\nMore prose citing [3].\n\nReferences\n\n"
        + "\n".join(f"{i}. {n}, X. Y. A title. J. Testing 1990, 1, 1."
                     for i, n in enumerate(NAMES, 1)))
    vb = cmap.verify_ordinal(bib_extract, refs_true)
    check(vb["verdict"] == "confirmed" and vb["entry_at"],
          f"verification records WHERE each entry it confirmed sits ({vb['verdict']}, "
          f"{len(vb.get('entry_at') or [])} offsets)")
    first_entry = min(vb["entry_at"])
    page2_start = bib_extract.index("More prose")
    check(first_entry > page2_start,
          "and those offsets land in the reference list, not the prose")
    marks_p2 = [n for pos, n in cmap.markers_with_pos(
        bib_extract[page2_start:], "bracket")
        if pos < first_entry - page2_start]
    check(marks_p2 == [3],
          f"so a page holding prose AND the start of the bibliography keeps "
          f"only the prose markers ({marks_p2})")

    out = cmap.render("Test2001Paper", "10.1/x", refs_true,
                      [(1, [1, 2]), (2, [4])], v, [99], 12345)
    check('<a id="ref-1">' in out and "](#ref-1)" in out,
          "the written file anchors each reference and links markers to it")
    check("Derived, not extracted" in out,
          "and says on its face that it is not a source to quote")
    check("99" in out and "resolve to nothing" in out,
          "a marker above the deposited list is reported, never mapped to the "
          "nearest entry")
    check(f"verified: {v['verdict']}" in out and "controls:" in out,
          "and the verdict and its controls travel with the file")

    print("\ndoixref: three-way, because the citation key is frozen")
    import doixref as dx

    check(dx.bib_first_author("Shan, J. and Robertson, C. and Verghese, K.") == "Shan",
          "the first surname comes off a bib author field")
    check(dx.bib_first_author("De Meyts, P. and others") == "De Meyts",
          "a two-word surname survives")
    check(dx.bib_first_author("") == "", "and an empty field yields nothing to compare")

    check(dx.key_surname("Won2001Influence") == "Won", "the key's surname is the run before the year")
    check(dx.key_surname("Abrams2013Enhanced") == "Abrams", "even with digits after it")
    check(dx.key_surname("AnonndUntitled") == "", "a key with no year yields nothing, not a guess")

    # Folding an accent must drop the ACCENT, not the letter. The checker that
    # verified the Zotero migration got this wrong and scored 2,731 of 2,736.
    check(dx.norm_surname("M\u00fcller") == "muller",
          f"diacritics fold to the base letter ({dx.norm_surname('M\u00fcller')})")
    check(dx.norm_surname("O'Brien") == "obrien", "punctuation goes")

    check(dx.compare("Shan", "Shan") == "agree", "the same surname agrees")
    check(dx.compare("Shan", "Won") == "mismatch",
          "a different one is a mismatch -- the class the three records are in")
    check(dx.compare("van der Waals", "Waals") == "particle",
          "a particle difference is its OWN bucket, never agreement: a false "
          "agreement hides a defect, a false mismatch costs a reader a second")
    check(dx.compare("", "Shan") == "skip" and dx.compare("Shan", "") == "skip",
          "and a side with nothing in it is skipped, so it cannot be scored as agreeing")

    check(dx.norm_title("Influence of vinyl ester/styrene network structure")
          == dx.norm_title("Influence of vinyl ester\\slash styrene network structure"),
          "titles compare after LaTeX and punctuation are stripped")
    check(dx.norm_title("Effect of Charge on Protein Diffusion")
          != dx.norm_title("Effect of Aspect Ratio on Protein Diffusion"),
          "but two companion papers' titles do NOT collapse into each other")

    # The whole reason for the three-way comparison: a record whose authors were
    # legitimately corrected after its key was assigned looks exactly like the
    # defect, if you only compare Crossref against the key.
    check(dx.compare(dx.bib_first_author("Shan, J. and Robertson, C."), "Shan") == "agree"
          and dx.key_surname("Won2001Influence") == "Won",
          "a frozen key can name Won while the record and Crossref both say "
          "Shan -- which is the key doing its job, and is counted apart")

    print("\nthe minted-key alarm tests the cause it names")
    import zotero_source as _zs

    MINT_DOCS = {"9868BT9D": {"id": "9868BT9D", "title": "Cyclodextrin something"},
            "AAA": {"id": "AAA", "title": "An older paper"}}
    BEFORE = {"zotero:AAA": "Smith2020Older"}

    # `library` filed a PDF whose DOI was not in the library, zotero_inbox.py
    # created the record, and the next refresh warned that a key had been
    # MINTED and that nothing below should be trusted. The mint was correct:
    # zotero_inbox.py's own closing line says a record it creates has no
    # citation key until a refresh assigns one. Two tools, two commands apart,
    # disagreeing in print about whether the ordinary path is ordinary.
    km = {**BEFORE, "zotero:9868BT9D": "Godinezleon2026Cyclodextrin"}
    alarm, lines = _zs.minted_verdict(["zotero:9868BT9D"], BEFORE, km, MINT_DOCS, True)
    check(not alarm,
          "a record new to the mirror mints a key without raising an alarm -- "
          "that is what filing a paper does")
    check(any("Godinezleon2026Cyclodextrin" in ln for ln in lines),
          "and the key is NAMED, because the reader's first question is which "
          "one and a bare count sends them to a dry run to find out")

    # The failure the alarm was written for. A Zotero run that qualified its
    # ids under another backend's name would mint `<other>:<zotero key>` beside the
    # `zotero:<zotero key>` already in the map -- nothing else produces that
    # collision, and detecting it needs no threshold.
    b2 = {"zotero:9868BT9D": "Godinezleon2026Cyclodextrin"}
    alarm, lines = _zs.minted_verdict(["mendeley:9868BT9D"], b2,
                                      {**b2, "mendeley:9868BT9D": "Godinezleon2026Cyclodextrina"},
                                      MINT_DOCS, True)
    check(alarm, "the same bare id appearing under a second backend's prefix "
                 "IS the namespacing failure, and still alarms")
    check(any("zotero:9868BT9D" in ln for ln in lines),
          "naming the entry it collides with, so the diagnosis is checkable")

    # load_json returns {} for a file it cannot parse, so an unreadable map
    # reads exactly like a first run -- and assign_citekeys has already written
    # a fresh one over it. Every key cited in a manuscript re-minted, silently.
    alarm, lines = _zs.minted_verdict(["zotero:AAA", "zotero:9868BT9D"], {},
                                      km, MINT_DOCS, True)
    check(alarm,
          "a citekeys.json that is ON DISK and yields nothing alarms, because "
          "a fresh map has just been written over the one being replaced")
    alarm, lines = _zs.minted_verdict(["zotero:AAA", "zotero:9868BT9D"], {},
                                      km, MINT_DOCS, False)
    check(not alarm,
          "while an ABSENT file is a genuine first run and says so -- the two "
          "are indistinguishable in `before` and distinguishable on disk")

    many = [f"zotero:K{i:02d}" for i in range(12)]
    alarm, lines = _zs.minted_verdict(
        many, BEFORE, {**BEFORE, **{k: f"P{i}" for i, k in enumerate(many)}},
        {}, True)
    check(not alarm and any("and 2 more" in ln for ln in lines),
          "a dozen filed at once is still not an alarm, and the listing says "
          "how many it is not showing")

    print("\nwhatbreaks: a count says what it is a count OF")
    import whatbreaks as wb

    # The both-direction fixture. `--orphans` was one group -- claims with an
    # empty `sources` list -- and reported 2 where 4 claims rested on nothing,
    # because a claim carrying only a `context` cite rests on nothing in
    # exactly the same way. The two cases are what the mode has to separate, so
    # they are what the fixture holds, along with a properly carried claim that
    # must appear in neither group.
    LEDGER = {
        "built": "2026-10-26",
        "scope": "a fixture",
        "roles": {"sole": "the only source", "primary": "carries it",
                  "corroborating": "agrees", "contradicting": "disagrees",
                  "method": "supplies a technique", "context": "background"},
        "statuses": {"established": "settled", "open": "asked"},
        "weights": {"sole": 1.0, "primary": 0.6, "contradicting": 0.4,
                    "corroborating": 0.2, "method": 0.3, "context": 0.0},
        "claims": [
            {"id": "carried", "statement": "s", "status": "established",
             "note": "", "sources": [{"k": "Alpha2001One", "role": "sole",
                                      "why": "w"}]},
            {"id": "bare", "statement": "s", "status": "open", "note": "",
             "sources": []},
            {"id": "context-only", "statement": "s", "status": "established",
             "note": "", "sources": [{"k": "Beta2002Two", "role": "context",
                                      "why": "w"}]},
            {"id": "corroborated-only", "statement": "s",
             "status": "established", "note": "",
             "sources": [{"k": "Beta2002Two", "role": "corroborating",
                          "why": "w"},
                         {"k": "Gamma2003Three", "role": "method",
                          "why": "w"}]},
        ],
    }
    bare, ctx = wb.orphan_groups(LEDGER["claims"])
    check([c["id"] for c in bare] == ["bare"],
          "a claim with no link at all is an orphan")
    check([c["id"] for c in ctx] == ["context-only", "corroborated-only"],
          "and so is one whose only links are context or corroboration -- "
          "reporting the first group alone said 2 when the answer was 4, with "
          "nothing in the output to say it was a subset")
    check("carried" not in [c["id"] for c in bare + ctx],
          "while a claim with a carrying source is in neither group, so the "
          "widened test did not simply widen to everything")

    # A fixed-width listing that prints its first N rows and nothing else is
    # the same shape one level down: the number is true of what it shows and
    # smaller than the truth.
    import io, contextlib as _ctx
    buf = io.StringIO()
    with _ctx.redirect_stdout(buf):
        wb.load_rank(LEDGER, 2)
    out = buf.getvalue()
    check("top 2 of 3" in out,
          "a truncated ranking says how many papers it is leaving out")
    buf = io.StringIO()
    with _ctx.redirect_stdout(buf):
        wb.load_rank(LEDGER, None)
    check("all 3 papers" in buf.getvalue(),
          "and an untruncated one says it is complete, so the two read apart")

    # Same again for the remainder line. "NOTHING" is right about evidential
    # support and wrong about the ledger, and a reader who opens the file finds
    # links the report did not mention.
    ctx_claim = LEDGER["claims"][3]
    check(wb.remainder(ctx_claim, "Beta2002Two")
          == "NOTHING evidential (1 method link(s) remain)",
          "withdrawing the last evidential source counts the links that stay")
    check(wb.remainder(LEDGER["claims"][1], "Alpha2001One") == "NOTHING",
          "and a claim with no links at all still reads plainly NOTHING")
    check(wb.remainder(ctx_claim, "Gamma2003Three") == "Beta2002Two",
          "while a surviving evidential source is named rather than counted")

    check(len(wb.thin_rows(LEDGER["claims"])) == 4,
          "every claim here stands on one carrying source or none")

    # Drift is the normal failure, because adding a claim by hand is a
    # supported way to use the ledger. Every mode validates, not just --check,
    # and every problem is reported rather than the first one.
    check(wb.validate(LEDGER, "fixture") == [],
          "a well-formed ledger validates clean")
    broken = copy.deepcopy(LEDGER)
    broken["claims"][0]["status"] = "bogus"
    broken["claims"][1]["sources"] = [{"k": "X", "role": "nonrole", "why": "w"}]
    del broken["claims"][2]["statement"]
    broken["claims"][3]["id"] = "bare"
    problems = wb.validate(broken, "fixture")
    check(len(problems) == 4,
          f"and four separate drifts are reported as four, not as the first "
          f"one ({problems})")
    check(any("bogus" in p for p in problems)
          and any("nonrole" in p for p in problems)
          and any("statement" in p for p in problems)
          and any("duplicate id" in p for p in problems),
          "each naming what is wrong and which claim it is in")
    check(wb.validate({"claims": []}, "fixture"),
          "a ledger with no roles or statuses cannot be scored, and says so "
          "rather than falling back to a table it invented")

    check(wb.validate({**LEDGER, "roles": {**LEDGER["roles"], "hunch": "x"}},
                      "fixture"),
          "a documented role with no weight is drift too -- it would have "
          "scored as a KeyError deep in a sort")

    # A write that changes one field must produce a one-field diff. The ledger
    # is hand-edited, so a renderer that reflows the whole file turns every
    # edit into an unreadable diff exactly once, which is enough.
    with tempfile.TemporaryDirectory() as td:
        d_ = Path(td)
        raw = json.dumps(LEDGER, indent=1, ensure_ascii=False) + "\n"
        (d_ / "claims.json").write_text(raw, encoding="utf-8")
        wb.save(d_, json.loads(raw))
        check((d_ / "claims.json").read_text(encoding="utf-8") == raw,
              "writing back an unchanged ledger changes no bytes")
        os.chmod(d_ / "claims.json", 0o644)
        wb.save(d_, json.loads(raw))
        check((d_ / "claims.json").stat().st_mode & 0o777 == 0o644,
              "and the file keeps the mode it had -- it lives in a synced "
              "tree beside library.bib, not in .mirror/")

    # The paragraph about the citation graph carries measured numbers. They
    # belong to whoever can re-measure them, which is the ledger, not here.
    check("edges that nobody counted" in
          wb.render_text({**LEDGER,
                          "why_not_citations": "edges that nobody counted"}),
          "--render prints the ledger's own why-not-citations prose")
    check("In-degree measures popularity" in wb.render_text(LEDGER),
          "and falls back to a claim with no numbers in it when the ledger "
          "has none, rather than to stale measurements hardcoded here")

    print("\nPEP 723 headers: eleven copies of the dependency list, kept honest")

    # There is no pyproject.toml here on purpose -- every script carries its own
    # inline header so `uv run --script` needs nothing installed, which is what
    # makes this work on a bare Windows laptop. The cost is eleven copies of the
    # same facts, and nothing but this check would notice them drifting apart:
    # a script whose header forgets a dependency fails at import time on a
    # machine that has not run its sibling first, which is exactly the machine
    # nobody is watching.
    HERE = Path(__file__).parent
    PINS = {"requests": "requests>=2.31", "pymupdf": "pymupdf>=1.24"}
    scripts = sorted(HERE.glob("*.py"))
    check(len(scripts) >= 9, f"found the scripts to check ({len(scripts)})")

    # Two spellings of one import, and the rule knew only one of them.
    # `"from mirror import" in body` was a literal string test, so
    # `import mirror as mm` -- which costs exactly the same requests at
    # exactly the same moment -- was invisible to it. `recompose.py` shipped
    # `dependencies = []` from 0.64.0 and this check called it correct. It
    # ran anyway on this machine, because uv served a cached environment a
    # sibling script had filled; `uv run --no-cache` dies at mirror's import
    # guard, which is the bare laptop the header exists for.
    #
    # SEARCHING FOR ONE ACCESS PATTERN IS NOT SEARCHING FOR THE ACCESSES --
    # the `keymap[...]` / `keymap.get(...)` lesson, arriving inside the test
    # written to stop a dependency going missing.
    #
    # So it reads the import GRAPH, the way the pymupdf rule below already
    # does. It reads it with `ast` rather than a regex, because mirror's
    # `import requests` sits INDENTED inside a module-level `try` -- a
    # column-0 pattern misses it, and `^\s*import requests` would instead
    # catch a lazy import inside a function, which belongs to its caller and
    # not to the module. Only `ast` can tell those two apart.
    def runs_on_import(tree, want: str) -> bool:
        """Is `want` imported by the mere act of importing this module?"""
        def walk(nodes) -> bool:
            for n in nodes:
                if isinstance(n, ast.Import):
                    if any(a.name.split(".")[0] == want for a in n.names):
                        return True
                elif isinstance(n, ast.ImportFrom):
                    if (n.module or "").split(".")[0] == want:
                        return True
                elif isinstance(n, (ast.Try, ast.If)):
                    blocks = [n.body, n.orelse, getattr(n, "finalbody", [])]
                    blocks += [h.body for h in getattr(n, "handlers", [])]
                    if any(walk(b) for b in blocks):
                        return True
            return False
        return walk(tree.body)

    def top_level_modules(tree) -> list[str]:
        out = []
        for n in tree.body:
            if isinstance(n, ast.Import):
                out += [a.name.split(".")[0] for a in n.names]
            elif isinstance(n, ast.ImportFrom) and n.module:
                out.append(n.module.split(".")[0])
            elif isinstance(n, (ast.Try, ast.If)):
                for b in [n.body, n.orelse, getattr(n, "finalbody", [])] + \
                         [h.body for h in getattr(n, "handlers", [])]:
                    for m in b:
                        if isinstance(m, ast.Import):
                            out += [a.name.split(".")[0] for a in m.names]
                        elif isinstance(m, ast.ImportFrom) and m.module:
                            out.append(m.module.split(".")[0])
        return out

    def reaches_requests(mod: str, seen=None) -> bool:
        seen = seen if seen is not None else set()
        if mod in seen:
            return False
        seen.add(mod)
        src_path = HERE / f"{mod}.py"
        if not src_path.exists():
            return False
        tree = ast.parse(src_path.read_text(encoding="utf-8"))
        if runs_on_import(tree, "requests"):
            return True
        return any(reaches_requests(m, seen) for m in top_level_modules(tree))

    for script in scripts:
        src = script.read_text(encoding="utf-8")
        head = re.search(r"^# /// script$(.*?)^# ///$", src, re.S | re.M)
        if not head:
            check(False, f"{script.name} has a PEP 723 header")
            continue
        dep = re.search(r"dependencies\s*=\s*\[([^\]]*)\]", head.group(1))
        declared = set(re.findall(r'"([^"]+)"', dep.group(1) if dep else ""))

        # What it actually needs: a direct import, or mirror's own
        # requests.
        #
        # pymupdf used to be judged by a direct import alone, on the grounds
        # that mirror imports it lazily so it is not transitive. That
        # was true while only scripts importing it directly ever reached the
        # PDF stack, and it became FALSE the moment zotero_source.py called
        # harvest_attachments. The header passed this check, uv installed only
        # requests, and the lazy import raised ModuleNotFoundError inside a
        # per-attachment `except Exception` -- 2,734 silent failures reported as
        # a successful run. A lazy import is still a dependency of whoever
        # reaches it.
        body = src[head.end():]
        wants = set()

        if (re.search(r"^\s*import requests", body, re.M)
                or any(reaches_requests(m)
                       for m in top_level_modules(ast.parse(src)))):
            wants.add(PINS["requests"])
        # Two ways a script ends up needing the PDF stack, and this got it
        # wrong three times before getting it right.
        #
        #   1. It imports a local module whose import ALONE runs
        #      `import pymupdf` -- inbox.py does, at column 0. Importing one
        #      function from it costs the whole dependency, whatever that
        #      function touches. Derived from the import graph below rather
        #      than from a list of module names, because a list goes stale and
        #      a graph does not.
        #   2. It calls something that imports pymupdf LAZILY, inside a
        #      function. mirror does that, so the call site owns the
        #      dependency and nothing in the import graph can show it.
        #
        # The errors so far: judging by a direct import alone missed
        # zotero_source calling harvest_attachments, and 2,734 extractions
        # failed. Then "anything importing from inbox" was replaced by a
        # function-name list on the belief that inbox imported lazily -- it
        # does not, and zotero_push shipped a header that could not run. The
        # broad rule had been right and was narrowed on an assumption nobody
        # checked.
        LAZY_REACHING = ("harvest_attachments", "extract_pdf_text", "ocr_pdf_text")

        def imports_pymupdf_on_import(mod: str, seen=None) -> bool:
            seen = seen if seen is not None else set()
            if mod in seen:
                return False
            seen.add(mod)
            src_path = HERE / f"{mod}.py"
            if not src_path.exists():
                return False
            text = src_path.read_text(encoding="utf-8")
            h = re.search(r"^# /// script$(.*?)^# ///$", text, re.S | re.M)
            tail = text[h.end():] if h else text
            if re.search(r"^import pymupdf", tail, re.M):   # column 0 = on import
                return True
            return any(imports_pymupdf_on_import(m.group(1), seen)
                       for m in re.finditer(r"^from (\w+) import", tail, re.M))

        # Its OWN import counts at any indentation -- get_pdf.py imports
        # pymupdf inside a function to page-count a cached PDF, and that is
        # still its dependency. Column 0 matters only in the transitive check
        # above, where the question is whether importing a module RUNS the
        # import.
        if (re.search(r"^\s*import pymupdf", body, re.M)
                or any(imports_pymupdf_on_import(m.group(1))
                       for m in re.finditer(r"^from (\w+) import", body, re.M))
                or any(re.search(rf"\b{n}\b", body) for n in LAZY_REACHING)):
            wants.add(PINS["pymupdf"])

        check(declared == wants,
              f"{script.name} declares exactly what it imports "
              f"(declared {sorted(declared)}, needs {sorted(wants)})")

    print("\nrecompose.py: two repairs, one sweep, neither guessing")
    import recompose as rc

    lig_in = "the re\ufb01ned and \ufb02exible co\ufb00ee di\ufb03culty"
    lig_out, lig_ch = rc.expand_ligatures(lig_in)
    check(lig_out == "the refined and flexible coffee difficulty",
          f"U+FB00-FB04 expand by table ({lig_out!r})")
    check(len(lig_ch) == 4, f"and every edit is recorded ({len(lig_ch)})")
    check(all(lig_in[o] == b for o, b, _ in lig_ch),
          "each recorded offset points at the character it replaced")

    vinc = "1=cosh L \ufb03\ufb03\ufb03\ufb03\ufb03 2pif and a re\ufb01ned word"
    vout, _ = rc.expand_ligatures(vinc)
    check("\ufb03\ufb03\ufb03\ufb03\ufb03" in vout,
          "a run of four or more U+FB03 is LEFT ALONE: it is a square-root "
          "vinculum that symbol_font_suspect reports on purpose")
    check("refined" in vout,
          "while an ordinary ligature in the same body is still expanded")

    keep = "DGapp \u00bc 2RTlnKapp and %\u00f0mixing\u00de"
    check(rc.expand_ligatures(keep)[0] == keep,
          "the look-alike characters are strictly untouched -- NFKC would "
          "turn U+00BC into 1/4 and kill that detection route")

    def compose_once(text):
        d, r = rc.plan_accents(text)
        return (rc.apply_accents(text, d)[0], r)

    for src, want, why in [
            ("Mu\u00a8ller-Plathe", "M\u00fcller-Plathe", "mark after its letter"),
            ("Nose\u00b4-Hoover", "Nos\u00e9-Hoover", "mark at the end of a word"),
            ("a 12-A\u02da cutoff", "a 12-\u00c5 cutoff", "the ring, 90% left-attached"),
            ("Bo\u00a8hning", "B\u00f6hning", "both compose, prefer the vowel over h"),
            ("Szil\u00b4ard", "Szil\u00e1rd", "both compose, prefer the vowel over l")]:
        got, refs = compose_once(src)
        check(got == want and not refs, f"{src!r} -> {got!r} ({why})")

    degc, degr = compose_once("incubated at 37\u02daC overnight")
    check(degc == "incubated at 37\u02daC overnight" and not degr,
          f"a degree sign composes on neither side and is left alone, with no "
          f"refusal -- it is not an accent ({degc!r})")

    for src, why in [("Doman\u00b4ski", "Polish has both n-acute and s-acute"),
                     ("Kra\u00a8usslich", "vowel on both sides"),
                     ("protein\u00b4s placeholder", "an APOSTROPHE: repair would "
                      "write protein+s-acute")]:
        _, refs = compose_once(src)
        check(len(refs) == 1, f"{src!r} is refused -- {why}")

    # The file-level rule: one undecidable mark refuses the whole accent
    # operation, because some names fixed and some not, with nothing saying
    # which, is worse for a reader than either extreme.
    mixed = ("---\ntitle: \"t\"\n---\n\nMu\u00a8ller and Kra\u00a8usslich "
             "both wrote about re\ufb01ned models.\n")
    rm = rc.repair(mixed)
    check(rm["refusals"] and not rm["acc"],
          "one undecidable mark refuses EVERY accent in the file, not just itself")
    check("Mu\u00a8ller" in rm["new_body"],
          "so the decidable name keeps its broken spelling too")
    check("refined" in rm["new_body"] and rm["lig"],
          "but ligatures are a separate operation and still run: 'never "
          "half-repair' is about leaving some NAMES fixed and some not")

    ocr_src = ("---\ntitle: \"t\"\nocr: true\n---\n\nSCI\u00a8NCE and a "
               "re\ufb01ned word\n")
    ro = rc.repair(ocr_src)
    check(not ro["acc"] and "SCI\u00a8NCE" in ro["new_body"],
          "accents are NOT composed in an OCR extract: a stray mark there is "
          "a misread glyph, not a font emitting its accents loose")
    check(ro["lig"] and "refined" in ro["new_body"],
          "ligatures still expand there -- an OCR engine emitting U+FB01 "
          "meant fi")

    # Idempotence, because the second run is the dangerous one.
    once = rc.repair("---\nt: 1\n---\n\nMu\u00a8ller wrote a re\ufb01ned paper.\n")
    twice = rc.repair("---\nt: 1\n---\n\n" + once["new_body"])
    check("M\u00fcller" in once["new_body"] and "refined" in once["new_body"],
          "a first pass repairs both kinds")
    check(not twice["lig"] and not twice["acc"],
          "and a second pass over its own output changes NOTHING, which is "
          "what lets 'already clean' be a counted category rather than alarming")

    # The guard must be able to FIRE, or it is a check that cannot fail --
    # which is this repo's oldest trap. Neutering the vinculum skip is exactly
    # the "simplification" it exists to catch.
    _vinc_was = rc.VINCULUM
    rc.VINCULUM = re.compile("(?!x)x")        # matches nothing
    try:
        trap = rc.repair("---\nt: 1\n---\n\nL \ufb03\ufb03\ufb03\ufb03\ufb03 2pif\n")
    finally:
        rc.VINCULUM = _vinc_was
    check(trap["flag_moved"] and "symbol_font" in trap["flag_moved"],
          f"the before/after flag check FIRES when a repair would erase the "
          f"warning about itself ({trap['flag_moved'][:48]})")
    check(trap["new_body"] == trap["body"] and not trap["lig"],
          "and the body is left exactly as it was when it fires")

    # The second run is the dangerous one, and this one nearly was. A˚´ is
    # Angstrom followed by a stray acute: pass one composes the ring and
    # leaves Å´, and Unicode HAS U+01FA (A with ring AND acute), so pass two
    # would collapse it into a character the paper never contained -- and
    # grep Å would then fail on it. Found by dry-running the script again
    # after the live run, which is the only thing that would have shown it.
    check(not rc.composes("\u00c5", "\u0301"),
          "a base that ALREADY carries a diacritic does not compose again: "
          "that refusal is what makes the pass idempotent")
    check(rc.composes("A", "\u030a"),
          "while a bare base still composes, so the repair still happens")
    ang1 = rc.repair("---\nt: 1\n---\n\nonly 1.2 A\u02da\u00b4 , but less\n")
    check("1.2 \u00c5\u00b4 ," in ang1["new_body"],
          f"the ring composes and the stray acute is LEFT, not absorbed "
          f"({ang1['new_body'].strip()[-24:]!r})")
    ang2 = rc.repair("---\nt: 1\n---\n\n" + ang1["new_body"])
    check(not ang2["acc"] and "\u01fa" not in ang2["new_body"],
          "and a second pass does NOT collapse it into U+01FA, which is a "
          "real character and the wrong word")
    check(ang2["stranded"] and len(ang1["stranded"]) == 1,
          f"the leftover is REPORTED rather than left in the 'not an accent' "
          f"bucket, which means 'nothing to do' ({len(ang1['stranded'])})")
    deg = rc.repair("---\nt: 1\n---\n\nincubated at 37\u02daC overnight\n")
    check(not deg["stranded"] and not deg["acc"],
          "a degree sign next to a BARE letter is not stranded: the test is "
          "that the neighbour already carries a diacritic, not that it is a "
          "letter -- 37˚C would otherwise be 272 false reports")

    # A LEADING acute on an already-composed base. 0.64.0 wrote U+01FA into
    # two real files on its FIRST run from exactly this, and the residue
    # audit that followed could not see it: what a pass CREATES is not
    # visible in what it LEAVES BEHIND. `library` found it by counting the
    # character.
    lead = rc.repair("---\nt: 1\n---\n\nWavelength, \u00b4\u00c5 units\n")
    check("\u01fa" not in lead["new_body"] and not lead["acc"],
          f"a leading mark on an already-composed base mints nothing "
          f"({lead['new_body'].strip()[-18:]!r})")
    check(lead["stranded"], "and is reported as stranded rather than silently left")

    _c_was = rc.composes
    rc.composes = lambda l, m: len(rc.ud.normalize("NFC", l + m)) == 1
    try:
        regress = rc.repair("---\nt: 1\n---\n\nWavelength, \u00b4\u00c5 units\n")
    finally:
        rc.composes = _c_was
    check(regress["flag_moved"] and "U+01FA" in regress["flag_moved"],
          f"loosening `composes` back to the 0.64.0 rule is REFUSED by the "
          f"two-diacritic guard ({regress['flag_moved']})")
    check(regress["new_body"] == regress["body"],
          "and nothing is written when it fires")

    mint = rc.repair("---\nt: 1\n---\n\nMu\u00a8ller wrote a re\ufb01ned paper.\n")
    check(set(mint["minted"]) == {"f", "i", "\u00fc"},
          f"the pass states every character it MINTED, which is the audit a "
          f"residue check cannot do ({sorted(set(mint['minted']))})")

    # Greek arriving as Hangul: an astral-plane truncation, not a font guess.
    # Something dropped the 0x10000 bit off Mathematical Alphanumeric Symbols.
    # The decode is arithmetic, so no refusal logic -- but the decode is NOT
    # the repair: U+1D707 is as invisible to a search for mu as U+D707 is.
    mu = rc.repair("---\nt: 1\n---\n\nof order 10 \ud707m in size\n")
    check("10 \u03bcm" in mu["new_body"],
          f"Hangul decodes AND folds to plain Greek, so 10 um stops printing "
          f"as 10 m ({mu['new_body'].strip()[-18:]!r})")
    check("\U0001d707" not in mu["new_body"],
          "it does not stop at U+1D707, which would read as fixed and still "
          "answer a search for mu with nothing")
    check(len(mu["greek"]) == 1 and mu["hangul_left"] == 0,
          f"counted as its own operation ({len(mu['greek'])}, "
          f"{mu['hangul_left']} left)")

    border = rc.repair("---\nt: 1\n---\n\nrule \uc413\uc5a7 border\n")
    check(not border["greek"] and border["hangul_left"] == 2,
          f"a Hangul character that decodes to an UNASSIGNED codepoint is "
          f"left alone and counted quietly: it is the ruled border of a "
          f"CJK-typeset journal ({border['hangul_left']})")
    check("\uc413" in border["new_body"], "and really is left in the body")

    jamo = rc.repair("---\nt: 1\n---\n\ne-mail: \u1152 marker\n")
    check(not jamo["greek"] and "\u1152" in jamo["new_body"],
          "Hangul JAMO is outside the syllable range and is not touched -- "
          "Zeberg2020Major's correspondence marker, which library checked "
          "against this range independently")

    twice_g = rc.repair("---\nt: 1\n---\n\n" + mu["new_body"])
    check(not twice_g["greek"],
          "and a second pass decodes nothing, so the operation is idempotent "
          "like the other two")

    stamped = mm.stamp_repaired("---\ntitle: \"x\"\npages: 4\n---\n",
                                ["3 ligature(s)"])
    check("repaired: 3 ligature(s)" in stamped and stamped.count("---") == 2,
          f"the front matter RECORDS that the body was repaired after "
          f"extraction, since the extract's whole standing is that it is "
          f"verbatim ({stamped!r})")
    check("pages: 4" in stamped, "and the rest of the front matter survives")

    # A SECOND sweep must not write a second key. 94 of the 209 extracts
    # respace.py changes already carry 0.64.x's line, so a private copy of
    # this function in each sweep -- which is what shipped until 0.68.0 --
    # would leave the front matter saying two different things under one
    # name, with nothing to say which was the later claim.
    # split_generated is NOT a partition: it splits on lines and joins with
    # newlines, so the byte between the closing line and the body belongs to
    # neither half. `generated + body` is therefore one byte short on every
    # extract in the library, and `recompose.py` wrote exactly that from
    # 0.64.0 -- welding the page-1 marker onto the closing sentence in 1,743
    # live extracts, every file it touched and no file it did not.
    CLOSE = ("*Cite as `K`; page markers below are the PDF's own pagination. "
             "Equations and table structure do not survive extraction \u2014 "
             "check the PDF itself before quoting either.*")
    for label, short, raw_x in (
            ("a blank line after the closing line", 1,
             f"---\ntitle: \"x\"\n---\n\n# K\n\n{CLOSE}\n\n<!-- p. 1 -->\n\nbody\n"),
            ("no blank line after it", 1,
             f"---\ntitle: \"x\"\n---\n\n# K\n\n{CLOSE}\n<!-- p. 1 -->\n\nbody\n"),
            ("no closing line at all, the pre-0.54.0 fallback", 0,
             "---\ntitle: \"x\"\n---\n\n<!-- p. 1 -->\n\nbody\n")):
        g_x, b_x = mm.split_generated(raw_x)
        check(len(raw_x) - len(g_x + b_x) == short,
              f"split_generated drops {short} byte(s) -- {label} "
              f"(measured {len(raw_x) - len(g_x + b_x)}). The fallback branch "
              f"drops NONE, which is why rewrite_extract recovers the "
              f"separator from `raw` instead of assuming a newline")
        check(mm.rewrite_extract(raw_x, g_x, b_x) == raw_x,
              f"...and rewrite_extract puts it back exactly -- {label}")
        rebuilt = mm.rewrite_extract(raw_x, g_x, b_x.replace("body", "BODY"))
        check("<!-- p. 1 -->" not in mm.split_generated(rebuilt)[0],
              f"...so a rewritten extract does not weld the page-1 marker "
              f"onto the closing sentence -- {label}")

    twice = mm.stamp_repaired(stamped, ["5 gap space(s)"])
    check(twice.count("repaired:") == 1,
          f"a second sweep MERGES into the existing repaired: line rather "
          f"than adding a duplicate key ({twice!r})")
    check("3 ligature(s)" in twice and "5 gap space(s)" in twice,
          "and both sweeps' clauses survive the merge")
    three = mm.stamp_repaired("---\nt: 1\nrepaired: a (offprint 0.64.0)\n"
                              "repaired: b (offprint 0.65.0)\n---\n", ["c"])
    check(three.count("repaired:") == 1 and all(x in three for x in ("a", "b", "c")),
          f"two lines that ALREADY exist -- Fan2021Molecular and "
          f"Lequieu2019Cpn carry one each from 0.64.0 and 0.65.0 -- are "
          f"COLLAPSED into one, not grown to three ({three!r})")
    check(twice.count(f"(offprint {mm.__version__})") == 2,
          "each clause carries its own version, because two sweeps are two "
          "sets of rules and the line exists to say which produced the file")
    check(three.count("(offprint 0.64.0)") == 1
          and three.count("(offprint 0.65.0)") == 1,
          "and a collapse keeps the OLD versions verbatim rather than "
          "restamping them under this release")

    print("\nrespace.py: two of three classes, and the third left alone")
    import respace as rs

    NB, TH, NN = "\u00a0", "\u2009", "\u202f"
    EN, EM, HA = "\u2002", "\u2003", "\u200a"
    ZWSP, ZWJ, BOM, SHY = "\u200b", "\u200d", "\ufeff", "\u00ad"

    gaps = f"a{NB}b{TH}c{NN}d{EN}e{EM}f{HA}g"
    out, ed = rs.respace_body(gaps)
    check(out == "a b c d e f g" and len(ed) == 6,
          f"all six gap-renderers collapse to one ASCII space each ({out!r})")
    out, ed = rs.respace_body(f"creat{ZWSP}iveco{ZWJ}mmons{BOM}.org")
    check(out == "creativecommons.org" and len(ed) == 3,
          f"all three zero-width characters are deleted ({out!r})")

    # The whole point of the decision, and the one thing that must not move.
    shy = f"X{SHY}ray and un{SHY}certain and so{SHY}called"
    out, ed = rs.respace_body(shy)
    check(out == shy and not ed,
          "SOFT HYPHEN is untouched: it renders as a hyphen at a line break "
          "and as nothing elsewhere, so deleting it writes `Xray` into the "
          "artifact that outlives the PDF")
    r = rs.repair("---\nt: 1\n---\n\n" + shy)
    check(not r["edits"] and r["left"][SHY] == 3,
          f"a file whose only space-like character is SHY is ALREADY CLEAN, "
          f"and its soft hyphens are reported as left behind ({dict(r['left'])})")

    # The finding that started it: `grep -F 'et al'` missing 24 papers whole.
    out, _ = rs.respace_body(f"Xiao et{TH}al. 2020")
    check("et al" in out, f"`et<THIN>al` becomes findable ({out!r})")

    # One for one, NOT a whitespace-run collapse. That is a larger change and
    # was not approved; the phrase search across these still fails, which the
    # run counts rather than quietly fixing.
    out, _ = rs.respace_body(f"Polycarbonate:{NB} Liquid")
    check(out == "Polycarbonate:  Liquid",
          f"a gap-renderer beside a space makes a DOUBLE space, because this "
          f"is one-for-one and not a run collapse ({out!r})")
    check(rs.double_space_sites(f"Polycarbonate:{NB} Liquid") == 1
          and rs.double_space_sites(f"a{NB}b") == 0,
          "and those sites are counted, so the residue is named rather than "
          "left for someone to rediscover")

    raw = f"---\ntitle: \"Poly:{NB} Liquid\"\n---\n\nthe{NB}body\n"
    r = rs.repair(raw)
    check("the body" in r["new_body"] and NB not in r["new_body"]
          and NB in r["generated"],
          f"the BODY only: the preamble's NBSP comes from Zotero metadata and "
          f"would be rewritten by the next re-extraction ({r['new_body']!r})")

    twice = rs.repair("---\nt: 1\n---\n\n" + r["new_body"])
    check(not twice["edits"],
          "a second pass finds nothing, so the operation is idempotent -- "
          "which 0.64.0 was not, in four places only a second dry run showed")

    # GUARDS THAT CAN FIRE. A guard that has never fired and cannot be made to
    # is indistinguishable from one that is not wired up.
    r = rs.repair("---\nt: 1\n---\n\nthe value is 5 \u20ac" + ZWSP + "ugger here")
    check(r["refused"].startswith("accents:") and not r["edits"],
          f"the FLAG guard fires for real: deleting a zero-width character "
          f"closes a gap, and `detached_accents` keys on exactly that "
          f"adjacency -- so the repair would have hidden a flag it created "
          f"({r['refused']!r})")

    saved = dict(rs.ZERO_WIDTH)
    try:
        rs.ZERO_WIDTH["x"] = "NOT A SPACE AT ALL"
        r = rs.repair("---\nt: 1\n---\n\nan extract fixing a broken thing\n")
        check(r["refused"].startswith("finding.normalize()"),
              f"the QUOTE guard fires when the table reaches a character the "
              f"normalizer does not fold, which is the edit that would "
              f"silently break a stored quote ({r['refused']!r})")
    finally:
        rs.ZERO_WIDTH.clear()
        rs.ZERO_WIDTH.update(saved)

    saved_fn = rs.respace_body
    try:
        rs.respace_body = lambda b: (b.replace(NB, "\u2010"), [(0, NB, "-")]) \
            if NB in b else (b, [])
        r = rs.repair(f"---\nt: 1\n---\n\na{NB}b\n")
        check(r["refused"].startswith("would mint U+2010"),
              f"the MINTED guard fires: nothing but U+0020 may be put into "
              f"the mirror, and what a pass CREATES is invisible in what it "
              f"leaves behind ({r['refused']!r})")
        rs.respace_body = lambda b: (b, [(0, NB, " ")])
        r = rs.repair(f"---\nt: 1\n---\n\na{NB}b\n")
        check(r["refused"].startswith("a second pass"),
              f"and the IDEMPOTENCE guard fires when the result still has "
              f"work in it ({r['refused']!r})")
    finally:
        rs.respace_body = saved_fn

    check(not (set(rs.GAP) & set(rs.ZERO_WIDTH))
          and not (set(rs.GAP) | set(rs.ZERO_WIDTH)) & set(rs.UNTOUCHED),
          "the three classes are disjoint, so no character is both repaired "
          "and reported as left alone")
    check(SHY in rs.UNTOUCHED and "\u2029" in rs.UNTOUCHED,
          "SOFT HYPHEN and PARAGRAPH SEPARATOR are named in UNTOUCHED -- the "
          "second was outside the Zs sweep the category was measured with, "
          "which is why that count was a floor")

    print("\nrotation is a document verdict, and one page is not a document")
    import pymupdf as _pm
    _prose = ("The structure of the membrane protein was determined to a "
              "resolution of two angstroms, and the model was refined against "
              "the data with restraints on the geometry of the backbone. "
              "There is good agreement between the observed density and the "
              "position of each side chain in the core of the protein. ") * 4

    def _doc(nrot, nplain):
        d = _pm.open()
        for i in range(nrot + nplain):
            pg = d.new_page()
            t = mm._rotate(_prose, 7) if i < nrot else _prose
            pg.insert_textbox(_pm.Rect(40, 40, 560, 760), t, fontsize=9)
        b = d.tobytes(); d.close(); return b

    _one = mm.extract_pdf_text(_doc(1, 4))
    check(_one[10] is not None and _one[10]["kept"] == [1],
          f"one rotated page in five is KEPT and recorded, not deleted -- "
          f"36 real pages went this way before 0.72.0 ({_one[10]})")
    check("<!-- p. 1 -->" in _one[0],
          "...and the page is actually in the body, not merely recorded")
    _all = mm.extract_pdf_text(_doc(4, 1))
    check(_all[10] is None and "<!-- p. 1 -->" not in _all[0],
          f"four of five rotated IS a document verdict, so they are dropped "
          f"and nothing is recorded as kept ({_all[10]})")
    check(_all[9]["dropped"] == [1, 2, 3, 4],
          f"and they are reported as dropped pages by number ({_all[9]})")
    check(mm.ROTATION_DOC_SHARE == 0.5,
          "the threshold sits in a measured band: false positives reach 20.0% "
          "of the pages eligible to fire, hand-rotated documents 75-100%")

    # The two lists are lists of DIFFERENT things, and a file carrying three
    # numbers in one and one in the other is correct, not inconsistent.
    _fm = mm.text_document({"title": "T", "id": "x"}, "Key", "body", 20, 99,
                           rotation={"kept": [3, 7, 12], "likely": [7]})
    check("rotation: kept 3, 7, 12; likely 7" in _fm,
          "the flag records EVERY firing and marks the subset worth a look")
    check(_fm.count("Pages 3, 7, 12: the letters are shifted") == 0
          and "Page 7: the letters are shifted" in _fm,
          "the banner names ONLY the likely subset -- below the ratio the "
          "base rate is ~100% false and a banner there is the minted-key alarm")
    check("search of this file" in _fm and "quote" not in _fm.split(
              "the letters are shifted")[1][:400],
          "and it is addressed to a SEARCHER: a rotated page reads as "
          "gibberish nobody would quote, so the cost is a grep returning a "
          "confident zero, not a misquotation")
    _fmq = mm.text_document({"title": "T", "id": "x"}, "Key", "body", 20, 99,
                            rotation={"kept": [3], "likely": []})
    check("rotation: kept 3" in _fmq and "letters are shifted" not in _fmq,
          "a firing below the ratio is recorded and NOT bannered")
    _fmo = mm.text_document({"title": "T", "id": "x"}, "Key", "body", 20, 99,
                            ocr=True, rotation={"kept": [3], "likely": [3]})
    check("rotation:" not in _fmo and "letters are shifted" not in _fmo,
          "not assessed for an OCR extract: --ocr throws the text layer away, "
          "so a verdict about that layer describes a body that did not ship")

    check(mm.rotation_score("ACGT" * 400)[1] == 0,
          "sequence data is not a rotation candidate at all, whatever its "
          "letters do under a shift")
    check(mm.rotation_score("short")[1] == 0,
          "and neither is a page too short to judge")
    _b, _best = mm.rotation_score(mm._rotate(_prose, 7))
    check(_best >= mm.SHIFT_FLOOR and _best / max(_b, 1)
          >= mm.ROTATION_BANNER_RATIO,
          f"a real rotation clears the banner ratio with room: base {_b}, "
          f"best {_best}, ratio {_best / max(_b, 1):.0f} against "
          f"{mm.ROTATION_BANNER_RATIO:.0f}")

    print("\na dot leader is the thing that most resembles garbled text")
    _toc = ("Table of Contents\n" + "\n".join(
        f"Figure S{i}. Some caption here " + "." * 60 + f" S{i+3}"
        for i in range(1, 12)))
    _soup3 = ",   , , ?@ , :D; " * 30
    check(not mm.page_is_garbled(_toc),
          f"a table of contents is judged on its words, not its dots "
          f"({mm.alnum_share(_toc):.2f} raw -> "
          f"{mm.alnum_share(mm.collapse_leaders(_toc)):.2f} collapsed)")
    check(mm.page_is_garbled(_soup3),
          "and a broken font encoding still fires: its punctuation is VARIED, "
          "so collapsing runs of one character barely touches it")
    check(mm.page_is_garbled((",   , , ?@ , :D; " * 20) + "." * 200),
          "a garbled page PADDED with a dot run still fires -- the length "
          "test reads the real page, so collapsing cannot drop it under "
          "GARBLE_MIN_CHARS and out of being judged at all")
    check(not mm.page_is_garbled("_" * 400),
          "a page that is one long rule is NOT called garbled: collapsing "
          "leaves one character and a share over a handful means nothing, so "
          "it is kept and reported as blank instead")
    check(mm.collapse_leaders("a....b___c---d") == "a.b_c-d"
          and mm.collapse_leaders("a..b") == "a..b",
          "runs of 3+ collapse and a run of 2 does not; the predicate is the "
          "complement of what alnum_share counts, so `_` collapses even "
          "though a `[^\\w\\s]` class would have missed it")
    check(not mm.page_is_garbled(
              "This is an ordinary paragraph of running prose. " * 20),
          "ordinary prose is untouched by any of it")

    print("\nthree causes for an absent page, and they need different words")
    import pymupdf as _pmu
    _d = _pmu.open()
    _p1 = _d.new_page(); _p1.insert_text((72, 100), "Real text page one. " * 40)
    _p2 = _d.new_page()
    _px = _pmu.Pixmap(_pmu.csRGB, _pmu.IRect(0, 0, 80, 80))
    _px.set_rect(_px.irect, (200, 30, 30))
    _p2.insert_image(_pmu.Rect(80, 80, 300, 300), pixmap=_px)
    _d.new_page()
    _p4 = _d.new_page(); _p4.insert_text((72, 100), "More real text. " * 40)
    _three = _d.tobytes(); _d.close()
    _out = mm.extract_pdf_text(_three)
    check(_out[9] == {"dropped": [], "image-only": [2], "blank": [3]},
          f"a page with images and no text is image-only, an empty one is "
          f"blank, and they are told apart ({_out[9]})")

    _fm = mm.text_document({"title": "T", "id": "x"}, "Key", _out[0], _out[1],
                           _out[2], symbols=_out[6], columns=_out[7],
                           dropped=_out[8], absent=_out[9])
    check("pages_absent: image-only 2; blank 3" in _fm,
          "the front matter names the page NUMBERS and the cause, not a count")
    check("image-only, no text layer" in _fm and "Render" in _fm,
          "an image-only page earns a banner that sends the reader to render "
          "it -- `library`'s point: Fu2018Structure names R696 only in a "
          "figure, so a correct search of every character we hold said no")
    check("DISCARDED" not in _fm,
          "...and a blank page earns no banner at all: nothing is there and "
          "a warning that fires when nothing is wrong is the minted-key alarm")

    # A dropped page is the third cause and the one that is a LOSS.
    _soup = ",   , , ?@ , :D; " * 30
    _saved_gt = _pmu.Page.get_text

    def _soup_p2(self, *aa, **kw):
        if self.number == 1 and (not aa or aa[0] in ("text", "words")):
            return _soup if (not aa or aa[0] == "text") else []
        return _saved_gt(self, *aa, **kw)
    _pmu.Page.get_text = _soup_p2
    try:
        _o2 = mm.extract_pdf_text(_three, fallback=lambda d: None)
        _fm2 = mm.text_document({"title": "T", "id": "x"}, "Key", _o2[0],
                                _o2[1], _o2[2], symbols=_o2[6],
                                columns=_o2[7], dropped=_o2[8], absent=_o2[9])
        check(_o2[9]["dropped"] == [2] and 2 not in _o2[9]["image-only"],
              f"a page discarded as garbled is reported as DROPPED even "
              f"though it also carries an image -- what matters is that "
              f"readable text was thrown away ({_o2[9]})")
        check("text was DISCARDED" in _fm2 and "not in this file" in _fm2,
              "and its banner says text existed and is gone, which the "
              "image-only wording must not say")
    finally:
        _pmu.Page.get_text = _saved_gt

    _fmo = mm.text_document({"title": "T", "id": "x"}, "Key", _out[0], _out[1],
                            _out[2], ocr=True, symbols=_out[6],
                            columns=_out[7], dropped=_out[8], absent=_out[9])
    check("pages_absent" not in _fmo,
          "not written for an OCR extract: --ocr rasterises every page, so "
          "the classification describes a body that did not ship")

    print("\nreletter.py: the glyph does not decide the letter, the file does")
    import reletter as rt

    # A dictionary standing in for the library's own vocabulary.
    V = Counter({"identification": 99, "specific": 99, "first": 99,
                 "flow": 99, "reflects": 99, "offer": 99, "over": 99,
                 "different": 99, "investigated": 99, "velocimetry": 99,
                 "Rev": 99, "fix": 99, "immunodeficiency": 99,
                 "scaffold": 99, "files": 99, "influence": 99,
                 "respectively": 99, "received": 99})

    fi_file = "identi\u00afcation is speci\u00afc and \u00afrst of all"
    fl_file = "re\u00afects the in\u00afuence and the \u00afow of it"
    check(rt.decide(V, fi_file)["\u00af"][0] == "fi"
          and rt.decide(V, fl_file)["\u00af"][0] == "fl",
          "the same glyph resolves to fi in one file and fl in another -- "
          "Andrianov2018Potential against every other \u00af file, which is "
          "why no per-library table can be right")

    v_file = ("in\u00aeestigated respecti\u00aeely, recei\u00aeed the "
              "\u00aeelocimetry and Phys. Re\u00ae. o\u00aeer")
    check(rt.decide(V, v_file)["\u00ae"][0] == "v",
          "\u00ae resolves to the LETTER v in Manz1999Flow's shape, not to a "
          "ligature")

    # `o®er` is `offer` and `over`, so it must not vote for either. Without
    # that, Manz1999Flow scored v=11 ff=3 and lost its margin to a token
    # that agreed with everyone.
    check(rt.vote(V, "o", "\u00ae", "er") == {"ff", "v"}
          and "ambiguous, not counted" in rt.decide(V, v_file)["\u00ae"][1],
          "an occurrence that reads as a word under two senses votes for "
          "NEITHER, and the run says how many it set aside")

    # Run length FIRST, then word-ness. `fix` is a word and x-bar is meant.
    bar = "the value of \u00afx in the limit"
    _, edits, left = rt.substitute(V, bar, {"\u00af": ("fi", "t"),
                                            "\u00ae": (None, "t")})
    check(not edits and any("one-letter run" in k for k in left),
          "a one-letter run is refused even though `fix` is a corpus word -- "
          "the trap `\u00afg`/`fig` sits in, with 683 occurrences behind it")

    # The registered sign, and the hyphen that is not one.
    tm = "with Lipozyme\u00ae and signi\u00ae-"
    out, edits, left = rt.substitute(V, tm, {"\u00ae": ("fi", "t"),
                                             "\u00af": (None, "t")})
    check("Lipozyme\u00ae" in out and any("trademark" in k for k in left),
          "a word-final \u00ae whose expansion is not a word is left alone -- "
          "Lipozyme\u00ae never becomes Lipozymefi")
    check(out.endswith("signifi-"),
          "...but one followed by a hyphen IS repaired: a registered sign "
          "does not end a word that continues on the next line")

    check(rt.substitute(V, "\u00af\u03b2 and \u00aemj", 
                        {"\u00af": ("fl", "t"), "\u00ae": ("fi", "t")})[1] == [],
          "a glyph with no ASCII letter beside it is left: Abrams2010Large's "
          "\u00af\u03b2 and the Latin \u00afmj the Greek rule would have eaten")

    # Minted characters are a COUNT DELTA, never a set difference: every
    # letter this pass writes is already somewhere in the body.
    r = rt.repair(V, "x\n---\n*Cite as `K`.*\nidenti\u00afcation speci\u00afc")
    check(r["minted"] and set(r["minted"]) <= set("fil"),
          f"minting is counted as a delta, so an all-substitution pass still "
          f"reports what it wrote ({dict(r['minted'])})")

    # **A guard that cannot be made to fire is indistinguishable from one
    # that is not wired up.** Nothing in the real table can move the
    # symbol_font flag, so the table is neutered to prove the guard fires.
    saved, saved_mint = rt.SENSES, rt.MINTABLE
    try:
        rt.SENSES = {"\u00ae": ("\u00bc",), "\u00af": ("fl",)}
        rt.MINTABLE = set("\u00bc")          # let it past the minting guard
        VV = Counter({"a\u00bcb": 99})
        r = rt.repair(VV, "x\n---\n*Cite as `K`.*\na\u00aeb a\u00aeb")
        check(r["refused"] and "symbol_font" in r["refused"],
              f"the flag guard FIRES when a substitution would mint a "
              f"look-alike ({r['refused']!r})")
        rt.MINTABLE = saved_mint
        r = rt.repair(VV, "x\n---\n*Cite as `K`.*\na\u00aeb a\u00aeb")
        check(r["refused"] and "outside the table" in r["refused"],
              f"and the MINTING guard fires first when the character is not "
              f"one of the four this pass may write ({r['refused']!r})")
    finally:
        rt.SENSES, rt.MINTABLE = saved, saved_mint

    # **An end-to-end run, because every unit above passed while the CLI
    # crashed.** 0.70.1 bound the argparse namespace to `a` and then reused
    # `a` as a loop variable in the reporting section, so `a.write` raised
    # AttributeError nine lines after a summary that read as a clean finish.
    # Every probe this session ran grepped the output for the lines it
    # expected and never read the tail. A test that calls main() does.
    tmp = Path(tempfile.mkdtemp())
    try:
        (tmp / "text").mkdir()
        head = "---\ntitle: t\n---\n*Cite as `K`.*\n"
        (tmp / "text" / "Damaged.md").write_text(
            head + "identi\u00aecation and speci\u00aec results\n",
            encoding="utf-8")
        (tmp / "text" / "Clean.md").write_text(
            head + ("identification specific " * 6) + "\n", encoding="utf-8")
        saved_op, saved_argv = mm.ascii_operator_suspect, sys.argv
        # Force the operators flag to differ before/after, which is the
        # branch that populated `opmoved` and tripped the shadowing.
        mm.ascii_operator_suspect = lambda b: "x" if "\u00ae" in b else "y"
        try:
            sys.argv = ["reletter.py", "--out", str(tmp), "--write"]
            rc = rt.main()
        finally:
            mm.ascii_operator_suspect, sys.argv = saved_op, saved_argv
        man = list((tmp / ".mirror").glob("reletter-manifest-*.tsv"))
        body = (tmp / "text" / "Damaged.md").read_text(encoding="utf-8")
        check(rc == 0 and man and "identification" in body
              and "repaired:" in body,
              f"main() runs end to end with the operators flag moving, "
              f"writes the manifest and the extract (rc={rc}, "
              f"manifest={bool(man)})")

        # The manifest must be durable BEFORE any extract is touched: a
        # --write that dies partway must not leave the library changed with
        # no record of what changed, which is what 0.70.1 would have done.
        for f in (tmp / ".mirror").glob("*.tsv"):
            f.unlink()
        (tmp / "text" / "Damaged.md").write_text(
            head + "identi\u00aecation and speci\u00aec results\n",
            encoding="utf-8")
        real_write = Path.write_text

        def boom(self, *aa, **kw):
            if self.parent.name == "text":
                raise RuntimeError("disk full")
            return real_write(self, *aa, **kw)
        Path.write_text = boom
        try:
            sys.argv = ["reletter.py", "--out", str(tmp), "--write"]
            try:
                rt.main()
            except RuntimeError:
                pass
        finally:
            Path.write_text, sys.argv = real_write, saved_argv
        check(list((tmp / ".mirror").glob("reletter-manifest-*.tsv")),
              "the manifest survives a run that dies on the first extract "
              "write -- the record of a destructive act is durable before "
              "the act")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    check(rt.MINTABLE == set("filv"),
          "the mintable set is the four letters the senses are built from, "
          "and a space is not among them")

    print("\nthe version is written down once, and the mirror records it")
    check(re.fullmatch(r"\d+\.\d+\.\d+", mm.__version__) is not None,
          f"__version__ is a three-part version ({mm.__version__})")
    check(sum(1 for s_ in scripts if re.search(r'^__version__\s*=', s_.read_text(encoding="utf-8"), re.M)) == 1,
          "exactly one file defines __version__")

    print("\n" + ("ALL CHECKS PASSED" if not fails else f"{len(fails)} FAILURES: {fails}"))
    if sample_entry:
        print("sample entry:\n")
        print(sample_entry)
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
