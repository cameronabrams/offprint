#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31", "pymupdf>=1.24"]
# ///
"""
mirror.py -- the mirror itself: what a library turns into on disk.

Not a CLI. This is the module every other script here imports, and it holds
everything that is true of the mirror whatever backend fills it: citation-key
assignment, the id namespacing, BibTeX and index generation, text extraction
with its page markers, annotation rendering, and the status files.

`zotero_source.py --refresh` is the entry point that drives it.

It produces, in the output directory:

    library.bib          BibTeX for the whole library, with stable citation keys
    index.md             one-line-per-reference index (fast to grep / skim)
    folders.json         collections -> citation keys
    text/<citekey>.md    full text extracted from the PDF, with page markers
    annotations/<citekey>.md   highlights and sticky notes, by page
    extraction-report.md what came out empty, and why that is probably so

By default each attachment is downloaded, its text extracted, and the PDF then
discarded: **the extract is the durable artifact and all that survives**, which
is why extraction is deterministic.

It holds no credentials and opens no connection of its own. `harvest_attachments`
takes a `fetch(file_id) -> bytes` and that is the entire backend interface --
the one place in this file that knows which service is being read.
"""

from __future__ import annotations

__version__ = "0.74.0"
"""The tool's version, and the only place it is written down.

It exists so a mirror can say what produced it. Extraction behavior has changed
under people's feet twice -- OCR for scanned attachments, then a pdftotext
fallback for garbled text layers -- and both times the only record of when was a
git log that the library itself does not carry. `mirror-status.md` and
`.mirror/state.json` now both record it, so "this extract predates the garbled-
text fix" is a question the library can answer about itself.

Bump it in the same commit as the behavior it describes; nothing generates it.
"""


import hashlib
import json
from collections import Counter
import os
import re
import socket
import sys
import time
import html
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

try:
    import requests
except ImportError:  # pragma: no cover
    sys.exit(
        "This script needs 'requests'. Either run it through uv, which installs\n"
        "it for you --   uv run --script zotero_source.py   -- or install it\n"
        "into the interpreter you are using:   pip install requests"
    )


def _default_out() -> Path:
    """Where the library lives.

    The directory was renamed to `~/Sync/library` on 2026-10-02, and the old
    name was accepted alongside it for as long as any machine might still have
    it. It lives inside the synced folder, so every machine agreed within one
    sync; the fallback was removed on 2026-11-13 once none was left. That is
    the end the dual-name period was for -- a deletion, not a permanent
    accommodation.
    """
    new = Path.home() / "Sync" / "library"
    if new.is_dir():
        return new
    return new          # a fresh install gets the new name


DEFAULT_OUT = _default_out()

# Set by --quiet, for scheduled runs: no progress spam, no prompts that would
# block forever with nobody at the keyboard.
QUIET = False
LOG: list = []


def note(msg: str = "") -> None:
    """A milestone worth keeping in the log."""
    LOG.append(msg)
    if not QUIET:
        print(msg)


def progress(msg: str) -> None:
    """Transient in-place progress; never logged."""
    if not QUIET:
        print(msg, end="\r", flush=True)




# --------------------------------------------------------------------------
# credential storage
# --------------------------------------------------------------------------



def pdf_store() -> Path:
    """Where this machine keeps the PDFs it is not sending to Zotero.

    **This is an archive, not a cache, and the distinction is the whole point.**
    Zotero's storage will not hold ten thousand papers, so from 2026-12-01 a
    digested paper gets a Zotero *record* -- which is what says "I found this at
    least once" -- while its bytes stay here until somebody decides that paper
    is worth promoting. For those papers this directory holds the only copy.

    So it is deliberately **not** under `~/.cache`. A cache is defined by being
    safe to delete: anything from a disk-space sweep to `rm -rf ~/.cache` is
    entitled to empty one, and every tool that writes there has promised it can
    regenerate what it wrote. Nothing can regenerate a paywalled PDF. This repo
    already runs the small version of that mistake -- `~/.cache/mendeley-mirror/pdf`
    holds 536 MB across 251 files that cannot be fetched again -- and
    `get_pdf.py`'s fallback exists to end it, not to be scaled up by a factor of
    forty. `XDG_DATA_HOME` is the durable category and this is what it is for.

    `OFFPRINT_PDF_STORE` overrides it, for a machine that wants the store on
    another volume. The override is read rather than remembered: a path recorded
    in a config file here would be a second authority for where somebody's only
    copies live, and the environment is already where this machine's other
    per-machine facts are.

    Not in the synced folder, by design -- that is what keeps the laptops from
    carrying ten thousand PDFs, and it is also why an extract written from a
    file here says so in its front matter. The bytes are on one machine and the
    extract travels to all of them.
    """
    override = os.environ.get("OFFPRINT_PDF_STORE")
    if override:
        return Path(override).expanduser()
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "offprint" / "pdf"


def pending_store() -> Path:
    """Where a digested PDF waits for its citation key.

    A record created a minute ago has no key: `assign_citekeys` mints it during
    the next refresh and is the only thing allowed to. So a freshly digested
    file cannot be named `<citekey>.pdf` yet, and it parks here under its
    namespaced record id until the refresh that names it.

    Hidden, and inside the store rather than beside it, so that a rename out of
    it never crosses a filesystem boundary -- a copy-and-delete of somebody's
    only copy of a paper is not a step worth having in this path.
    """
    return pdf_store() / ".pending"


def store_pending_name(record_id: str) -> str:
    """A pending file's name, from a namespaced record id.

    The colon in `zotero:ABCD1234` is not a filename character on Windows and
    is awkward everywhere, so it is written as an underscore. The prefix is kept
    rather than dropped: the id namespacing exists because a second backend
    arrived once already, and a bare id in a filename is the same guess
    `qualify()` refuses to make.
    """
    return record_id.replace(":", "_") + ".pdf"


def mirror_state_dir(out: Path) -> Path:
    """Bookkeeping that belongs to the mirror, not to the machine.

    Citation keys and per-file extraction state live beside the mirrored files
    so that a synced folder carries them between machines: the Linux box then
    agrees with the Windows box about what `Muller2020Yield` means, and does not
    re-download 2500 PDFs to rebuild text it already has.

    Until 2026-11-13 this also copied both files out of the old per-machine
    credential directory, where they lived before 2026-09-24. That migration is
    done on every machine that syncs, because `.mirror/` travels inside the
    synced folder itself -- so a machine that has the library at all has them.
    """
    d = out / ".mirror"
    d.mkdir(parents=True, exist_ok=True)
    return d


def load_json(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def save_json(path: Path, obj):
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)
    if os.name != "nt":
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass















# --------------------------------------------------------------------------
# citation keys
# --------------------------------------------------------------------------

STOPWORDS = {
    "a", "an", "the", "on", "of", "in", "for", "and", "to", "with", "at", "by",
    "from", "into", "via", "is", "are", "as", "using", "toward", "towards",
}


def ascii_fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s or "")
    return "".join(c for c in s if not unicodedata.combining(c))


def first_author_surname(doc: dict) -> str:
    for field in ("authors", "editors"):
        people = doc.get(field) or []
        if people:
            p = people[0]
            name = p.get("last_name") or p.get("name") or p.get("first_name") or ""
            name = ascii_fold(name)
            name = re.sub(r"[^A-Za-z]", "", name)
            if name:
                # keep acronym casing for corporate authors (NIST, NASA, IUPAC)
                return name if name.isupper() else name.capitalize()
    return "Anon"


def title_word(doc: dict) -> str:
    words = re.findall(r"[A-Za-z]+", ascii_fold(doc.get("title") or ""))
    for w in words:
        if w.lower() not in STOPWORDS and len(w) > 2:
            return w.capitalize()
    return words[0].capitalize() if words else "Untitled"


def make_citekey(doc: dict, taken: set) -> str:
    year = doc.get("year") or "n.d."
    base = f"{first_author_surname(doc)}{year}{title_word(doc)}"
    base = re.sub(r"[^A-Za-z0-9]", "", base)
    key = base
    suffix = ord("a")
    while key in taken:
        key = f"{base}{chr(suffix)}"
        suffix += 1
    taken.add(key)
    return key


# --------------------------------------------------------------------------
# identifier namespaces
#
# Every id this tool stores is qualified with the backend it came from, so that
# `zotero:abc` and a second service's `abc` cannot collide and nothing has to
# guess which
# service a stored id belongs to. It costs nothing while there is one backend
# and is impossible to retrofit safely once there are two: a citation key is
# assigned once per id and never changes, so an unqualified map that starts
# taking ids from a second source silently reassigns keys that are already
# cited in manuscripts and are file names under findings/.
# --------------------------------------------------------------------------

# The namespaces that appear in stored maps. "mendeley" is here because 2,739
# citation keys and 2,745 state entries on disk carry it, not because anything
# can still talk to that service: it is a fact about files, and removing it
# would make every one of those entries unreadable.
KNOWN_BACKENDS = ("mendeley", "zotero")

# What a BARE id means. Ids were unqualified until 2026-09-24, and every one
# written before that date came from the one backend that existed then. This is
# the only place that assumption lives.
LEGACY_BACKEND = "mendeley"


def is_qualified(ident: str) -> bool:
    """True for 'zotero:abc'. False for a bare id, and for 'http://x' -- a
    colon alone does not make a namespace, only a known backend before one does."""
    head, sep, _rest = ident.partition(":")
    return bool(sep) and head in KNOWN_BACKENDS


def qualify(raw_id: str, backend: str) -> str:
    """'abc' -> 'zotero:abc'. Idempotent, so it is safe to apply twice.

    **`backend` is required and has no default.** It used to default to the
    module constant, and the whole hazard of this file was a run that let it:
    namespacing one service's ids under another's name misses every existing
    entry and mints a fresh citation key over the top of one already cited in a
    manuscript, silently. A parameter that must be named cannot be defaulted
    wrongly.
    """
    return raw_id if is_qualified(raw_id) else f"{backend}:{raw_id}"


def split_id(ident: str) -> tuple[str, str]:
    """('zotero', 'abc'). A bare id is read as `LEGACY_BACKEND`'s, which is what
    makes every map written before namespacing still readable."""
    head, sep, rest = ident.partition(":")
    return (head, rest) if sep and head in KNOWN_BACKENDS else (LEGACY_BACKEND, ident)


def local_id(ident: str, backend: str) -> str | None:
    """The raw id if it belongs to `backend`, else None.

    The None is the point. A script that talks to one service must refuse a key
    belonging to another rather than send someone else's id to an API that will
    cheerfully report it as not found -- or, worse, match it.
    """
    source, raw = split_id(ident)
    return raw if source == backend else None


def qualify_map(d: dict) -> tuple[dict, int]:
    """Namespace the keys of a stored map, returning (map, how many changed).

    **It takes no backend, and that is deliberate**: it migrates *bare* ids, and
    a bare id means `LEGACY_BACKEND`'s by definition, whatever run is reading
    the file. Passing a backend here would let a later one claim ids it never
    wrote. A test covers this, because it looks exactly like an omission.

    Order is preserved so a migrated file diffs against its predecessor line for
    line, and the migration is idempotent: running it on an already-qualified
    map changes nothing and reports zero.
    """
    out, moved = {}, 0
    for k, v in d.items():
        q = qualify(k, LEGACY_BACKEND)
        if q != k:
            moved += 1
        out[q] = v
    return out, moved


def assign_citekeys(docs: list, keymap_path: Path, backend: str) -> dict:
    """Keys, once assigned to a document id, never change between runs.

    `backend` is named by the caller and cannot be defaulted. A run that
    namespaced its ids under the wrong name would miss every existing entry and
    assign thousands of brand-new keys over the top of keys already cited in
    manuscripts and used as file names under `findings/` -- silently, and
    indistinguishably from a first run.

    `qualify_map` below is NOT given the backend. See its docstring.
    """
    keymap, migrated = qualify_map(load_json(keymap_path, {}))
    if migrated:
        # Key text is untouched -- only the id it hangs on changes -- so every
        # citation already in a manuscript still resolves to the same paper.
        note(f"  namespaced {migrated} citation-key ids as {LEGACY_BACKEND}:<id>")
    taken = set(keymap.values())
    # Deterministic order for first assignment, so a fresh run is reproducible.
    for doc in sorted(docs, key=lambda d: (str(d.get("created", "")), d["id"])):
        if qualify(doc["id"], backend) not in keymap:
            keymap[qualify(doc["id"], backend)] = make_citekey(doc, taken)
    save_json(keymap_path, keymap)
    return keymap


# --------------------------------------------------------------------------
# BibTeX
# --------------------------------------------------------------------------

TYPE_MAP = {
    "journal": "article",
    "magazine_article": "article",
    "newspaper_article": "article",
    "book": "book",
    "book_section": "incollection",
    "encyclopedia_article": "incollection",
    "conference_proceedings": "inproceedings",
    "thesis": "phdthesis",
    "report": "techreport",
    "working_paper": "techreport",
    "web_page": "misc",
    "computer_program": "misc",
    "patent": "misc",
    "generic": "misc",
}

TEX_ESCAPES = {
    "\\": r"\textbackslash{}",
    "{": r"\{",
    "}": r"\}",
    "$": r"\$",
    "&": r"\&",
    "%": r"\%",
    "#": r"\#",
    "_": r"\_",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


# Unicode that publisher metadata carries but a non-UTF-8 LaTeX build cannot read.
# The dashes, quotes and spaces are the dangerous ones: they masquerade as ASCII, so
# a broken .bib looks correct in an editor. Crossref hands out U+2010 for hyphenated
# names ("Jean-Pierre") and U+2013 for page ranges. Accented letters are deliberately
# NOT in here -- they are legitimate UTF-8 and every modern engine handles them.
UNICODE_TEX = {
    # dashes and hyphens
    "\u2010": "-", "\u2011": "-", "\u2012": "--", "\u2013": "--",
    "\u2014": "---", "\u2015": "---", "\u2212": "$-$",
    # quotation marks and primes
    "\u2018": "`", "\u2019": "'", "\u201a": ",", "\u201b": "`",
    "\u201c": "``", "\u201d": "''", "\u201e": ",,",
    "\u2032": "$'$", "\u2033": "$''$",
    "\u00ab": "``", "\u00bb": "''", "\u00a1": r"!`", "\u00bf": r"?`",
    "\u02da": r"\textdegree{}",  # RING ABOVE, routinely misused for a degree sign
    # spaces of every width collapse to an ordinary one
    "\u00a0": " ", "\u2002": " ", "\u2003": " ", "\u2007": " ", "\u2008": " ",
    "\u2009": " ", "\u200a": " ", "\u202f": " ", "\u3000": " ",
    # symbols with standard LaTeX spellings
    "\u00b0": r"\textdegree{}", "\u2103": r"\textdegree{}C",
    "\u00b1": "$\\pm$", "\u00d7": "$\\times$", "\u00f7": "$\\div$",
    "\u2248": "$\\approx$", "\u223c": "$\\sim$", "\u2260": "$\\neq$",
    "\u2264": "$\\leq$", "\u2265": "$\\geq$", "\u221e": "$\\infty$",
    "\u2190": "$\\leftarrow$", "\u2192": "$\\rightarrow$",
    "\u2194": "$\\leftrightarrow$", "\u21d4": "$\\Leftrightarrow$",
    "\u2211": "$\\sum$", "\u220f": "$\\prod$", "\u2208": "$\\in$",
    "\u2206": "$\\Delta$", "\u2202": "$\\partial$",
    "\u00b7": "$\\cdot$", "\u2217": "$*$", "\u2215": "/",
    "\u2026": r"\ldots{}", "\u2022": r"\textbullet{}",
    "\u00a9": r"\textcopyright{}", "\u00ae": r"\textregistered{}",
    "\u2122": r"\texttrademark{}", "\u00a7": r"\S{}",
    "\u2020": r"\dag{}", "\u2021": r"\ddag{}",
    # mojibake from a bad extraction -- drop rather than emit a tofu box
    "\ufffd": "",
}

# any run of dash-like characters in a page range is one BibTeX en-dash
PAGE_DASHES = re.compile(r"[-\u2010-\u2015\u2212]+")


def format_pages(s: str) -> str:
    """1234-1245, 1234\u20131245 and an already-correct 1234--1245 all give 1234--1245."""
    return PAGE_DASHES.sub("--", tex_escape_plain(s))


def html_decode(s: str) -> str:
    """Undo HTML entities before anything else looks at the string.

    Crossref and the backend hand back journal names, titles and URLs with HTML
    entities in them -- "Molecular Systems Design &amp; Engineering" is a real
    example. Escaping that for LaTeX without decoding it first turns the "&"
    into "\\&" and leaves the "amp;" sitting there, so the bibliography renders
    "Design &amp; Engineering". Decode first, then escape, and the reader sees
    an ampersand.

    Only one level is undone, which is what we want: a genuinely double-encoded
    "&amp;amp;" should come back as the literal "&amp;" it encodes.
    """
    return html.unescape(str(s))


def tex_escape_plain(s: str) -> str:
    """Normalize unicode without applying the LaTeX dash rules -- for page ranges."""
    out = []
    for ch in html_decode(s):
        if unicodedata.category(ch) in ("Cf", "Co"):
            continue  # zero-width joiners, BOMs, private-use junk
        out.append(ch)
    return "".join(out).replace("\n", " ").strip()


def tex_escape(s: str) -> str:
    out = []
    for ch in html_decode(s):
        if ch in UNICODE_TEX:
            out.append(UNICODE_TEX[ch])  # already LaTeX; must not be re-escaped
        elif unicodedata.category(ch) in ("Cf", "Co"):
            continue  # zero-width joiners, BOMs, private-use junk
        else:
            out.append(TEX_ESCAPES.get(ch, ch))
    return "".join(out).replace("\n", " ").strip()


def format_authors(people: list) -> str:
    parts = []
    for p in people or []:
        last = (p.get("last_name") or "").strip()
        first = (p.get("first_name") or "").strip()
        if last and first:
            parts.append(f"{tex_escape(last)}, {tex_escape(first)}")
        elif last or first:
            parts.append(tex_escape(last or first))
        elif p.get("name"):
            name = p["name"].strip()
            if name.lower() == "others":
                # `and others` IS BibTeX's et-al. marker. Brace-wrapping it
                # makes it a literal author surnamed "others", which is how
                # Saibil1993Atp, Demeyts1973Insulin and Ullrich1985Human
                # acquired one. The braces are right for a corporate name and
                # wrong for this one word.
                parts.append("others")
            else:
                parts.append("{" + tex_escape(name) + "}")
    return " and ".join(parts)


def bib_entry(doc: dict, key: str, include_abstract: bool = True) -> str:
    entry_type = TYPE_MAP.get(doc.get("type", "generic"), "misc")
    ids = doc.get("identifiers") or {}
    fields: list[tuple[str, str]] = []

    def add(name, value):
        if value:
            fields.append((name, str(value)))

    if doc.get("authors"):
        add("author", format_authors(doc["authors"]))
    if doc.get("editors"):
        add("editor", format_authors(doc["editors"]))
    if doc.get("title"):
        # inner braces protect the capitalization of chemical formulas, acronyms,
        # and proper nouns against styles that lowercase titles
        fields.append(("title", "{" + tex_escape(doc["title"]) + "}"))
    if not (doc.get("authors") or doc.get("editors")):
        # BibTeX needs author or key to sort an entry
        add("key", key)

    # `source` is the venue, and for four of the seven entry types there was no
    # field to put it in and no else-branch, so it was dropped: 66 records here,
    # 28 of which carry volume/pages/DOI and no venue of any kind. That is not an
    # entry that looks incomplete -- Berman2000Protein printed "28(1)" with
    # nothing to put it in. Worse, <out>/CLAUDE.md tells the filer to put a
    # report's accession number in `source` precisely because there is no
    # identifier field for it, and reports become @techreport. The documented
    # procedure wrote into the field the documented output discarded.
    # Anything not claimed by a real field now goes to `note`, which is valid in
    # every standard entry type (`howpublished` is not, and @article is 97% of
    # the library).
    source = doc.get("source")
    source_placed = False
    if entry_type == "article":
        add("journal", tex_escape(source) if source else None)
        source_placed = bool(source)
    elif entry_type in ("inproceedings", "incollection"):
        add("booktitle", tex_escape(source) if source else None)
        source_placed = bool(source)

    add("year", doc.get("year"))
    add("volume", doc.get("volume"))
    add("number", doc.get("issue"))
    add("pages", format_pages(doc.get("pages") or "") or None)
    add("publisher", tex_escape(doc.get("publisher")) if doc.get("publisher") else None)
    if entry_type == "phdthesis":
        # There is ONE thesis type and it does not say which degree. TYPE_MAP
        # renders it @phdthesis, and a style then prints "PhD thesis" -- a claim
        # the source never made. Deserno1999Efficient is chapter 3 of someone
        # else's dissertation and carried it. `type` overrides that label in the
        # standard styles, which is the cheap honest fix: say "Thesis" and let
        # `note` carry whatever the record actually said.
        add("type", "Thesis")
    if doc.get("institution"):
        # a thesis wants school; a report wants institution
        add("school" if entry_type == "phdthesis" else "institution",
            tex_escape(doc["institution"]))
    add("address", tex_escape(doc.get("city")) if doc.get("city") else None)
    add("doi", ids.get("doi"))
    add("issn", ids.get("issn"))
    add("isbn", ids.get("isbn"))
    if ids.get("pmid"):
        add("pmid", ids["pmid"])
    if ids.get("arxiv"):
        add("eprint", ids["arxiv"])
    websites = doc.get("websites") or []
    if websites:
        # URLs are emitted raw -- no TeX escaping -- so they need the decode of
        # their own, or a query string arrives as "...&amp;lr=..." and does not
        # resolve when clicked.
        add("url", html_decode(websites[0]))
    if doc.get("keywords"):
        add("keywords", tex_escape(", ".join(doc["keywords"])))
    if include_abstract and doc.get("abstract"):
        add("abstract", tex_escape(doc["abstract"]))

    notes = []
    if source and not source_placed:
        notes.append(tex_escape(source))
    if not doc.get("title"):
        notes.append(f"Untitled record (document id {doc.get('id', '?')})")
    if notes:
        add("note", ". ".join(notes))

    lines = [f"@{entry_type}{{{key},"]
    width = max((len(n) for n, _ in fields), default=0)
    for name, value in fields:
        lines.append(f"  {name.ljust(width)} = {{{value}}},")
    lines.append("}")
    return "\n".join(lines)


def write_bibtex(docs: list, keymap: dict, out: Path, include_abstract: bool,
                 backend: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    chunks = [
        f"% Library mirror -- generated {stamp}",
        f"% {len(docs)} references. Do not edit by hand; edit in the library and re-run.",
        "",
    ]
    for doc in sorted(docs, key=lambda d: keymap[qualify(d["id"], backend)].lower()):
        chunks.append(bib_entry(doc, keymap[qualify(doc["id"], backend)],
                                include_abstract))
        chunks.append("")
    (out / "library.bib").write_text("\n".join(chunks), encoding="utf-8")


# --------------------------------------------------------------------------
# index, folders, annotations
# --------------------------------------------------------------------------

def write_index(docs: list, keymap: dict, files_by_doc: dict, ann_by_doc: dict,
                out: Path, backend: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    lines = [
        "# Library index",
        "",
        f"{len(docs)} references, mirrored {stamp}.",
        "",
        "| key | year | first author | title | journal | doi | text | notes |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for doc in sorted(docs, key=lambda d: keymap[qualify(d["id"], backend)].lower()):
        key = keymap[qualify(doc["id"], backend)]
        ids = doc.get("identifiers") or {}
        title = (doc.get("title") or "").replace("|", r"\|")
        source = (doc.get("source") or "").replace("|", r"\|")
        if (out / "text" / f"{key}.md").exists():
            has_text = "yes"
        elif files_by_doc.get(doc["id"]):
            has_text = "no"  # there is a file, but no text came out of it
        else:
            has_text = ""
        lines.append(
            f"| `{key}` | {doc.get('year','')} | {first_author_surname(doc)} | {title} | "
            f"{source} | {ids.get('doi','')} | {has_text} | "
            f"{len(ann_by_doc.get(doc['id'], []))} |"
        )
    (out / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


def write_folders(folders: list, folder_docs: dict, keymap: dict, out: Path,
                  backend: str) -> None:
    by_id = {f["id"]: f for f in folders}

    def full_name(f):
        parts, cur, guard = [], f, 0
        while cur and guard < 20:
            parts.append(cur.get("name", "?"))
            cur = by_id.get(cur.get("parent_id"))
            guard += 1
        return "/".join(reversed(parts))

    payload = {
        full_name(f): sorted(
            keymap[qualify(d, backend)] for d in folder_docs.get(f["id"], [])
            if qualify(d, backend) in keymap
        )
        for f in folders
    }
    save_json(out / "folders.json", payload)


def annotation_markdown(doc: dict, key: str, annotations: list) -> str:
    ids = doc.get("identifiers") or {}
    author_names = []
    for p in doc.get("authors") or []:
        first = (p.get("first_name") or "").strip()
        last = (p.get("last_name") or p.get("name") or "").strip()
        joined = f"{first} {last}".strip()
        if joined:
            author_names.append(joined)
    head = [
        f"# {doc.get('title') or '(untitled)'}",
        "",
        f"- **key**: `{key}`",
        f"- **authors**: {', '.join(author_names)}",
        f"- **year**: {doc.get('year', '')}",
        f"- **source**: {doc.get('source', '')}",
    ]
    if ids.get("doi"):
        head.append(f"- **doi**: {ids['doi']}")
    head += ["", "---", ""]

    def page_of(a):
        pos = a.get("positions") or []
        return pos[0].get("page", 0) if pos else 0

    def top_of(a):
        pos = a.get("positions") or []
        if pos and isinstance(pos[0].get("top_left"), dict):
            return pos[0]["top_left"].get("y", 0)
        return 0

    body = []
    for a in sorted(annotations, key=lambda a: (page_of(a), top_of(a))):
        page = page_of(a)
        text = (a.get("text") or "").strip()
        kind = a.get("type", "annotation")
        if kind == "highlight" and not text:
            # The backend returns coordinates for highlights but not always the
            # highlighted text; the location is still worth recording.
            body.append(f"- *(highlight, p. {page})*")
        elif kind == "highlight":
            body.append(f"- > {text}\n  \n  *(p. {page})*")
        elif text:
            body.append(f"- **note (p. {page})**: {text}")
    if not body:
        body = ["*(no annotations)*"]
    return "\n".join(head + body) + "\n"


# --------------------------------------------------------------------------
# PDF text extraction
# --------------------------------------------------------------------------

# A page of a text-bearing paper yields hundreds of characters. A scanned page
# yields a handful of stray marks, if that.
def load_removed(out: Path) -> dict:
    """Attachment stems a person deliberately deleted from `<out>/pdf/`.

    `--backfill` tests only whether a file is on disk, so it cannot tell
    "never evacuated" from "evacuated, then deleted on purpose". Re-running the
    evacuation -- which is documented as the way to finish an interrupted one,
    and is resumable by construction -- therefore undid the deletion silently.
    Five files removed on 2026-10-01 are the case this was written for.

    Keyed by STEM (`<citekey>` or `<citekey>-N`), not by attachment id: the
    citation key is the one handle that survives a change of backend, and no
    two backends share an id.

    Format is `stem<TAB>date<TAB>reason`, `#` comments and blank lines ignored.
    Only the first field is required, and any non-blank line yields a stem, so
    a hand-edit cannot quietly fail to protect a file by being malformed.

    **This file never causes a deletion.** It withholds a fetch, nothing else.
    An entry whose file is present on disk is left exactly where it is -- the
    tool does not read it as an instruction to remove anything, because an
    archive-eroding path is the defect this repo has now fixed twice.
    """
    path = mirror_state_dir(out) / "removed.tsv"
    if not path.exists():
        return {}
    out_map = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split("\t")
        stem = parts[0].strip()
        if stem:
            out_map[stem] = " ".join(p_.strip() for p_ in parts[1:] if p_.strip())
    return out_map


# The statuses that mean an attachment was examined and a verdict reached.
# Anything else -- `failed`, an unrecognized value, or nothing at all -- is
# unfinished work and gets re-examined. Deliberately a list of what IS done
# rather than of what is not: a new failure status added later should default to
# being retried, not to being skipped.
DONE_STATUSES = ("ok", "ocr", "garbled", "no-text", "not-pdf")

# Bumped when the DECISION extraction makes changes -- not when the code moves,
# and not with `__version__`. A stored verdict was reached under one set of
# rules, and a later run with different rules is asking a different question of
# the same bytes.
#
#   1  the original volume test
#   2  2026-10-03: a page-fraction test as well, so a scan whose cover page
#      carries a text layer reaches OCR
#   3  2026-10-04: that fraction measured on CONTENT rather than raw text, so a
#      stamp repeated on every image page stops counting as text
#   4  2026-12-19: a page read in the wrong ORDER is re-cut from its own
#      geometry, so an interleaved two-column page stops shipping as prose
#   5  2026-12-21: a symbol-font page is re-read with pdftotext only when that
#      reading is better, so a page PyMuPDF read correctly stops being
#      replaced by one it did not
#
# `Kirkpatrick1983Optimization` is why this exists. It was extracted under
# rules 1, stored `ok`, and the run that shipped rules 2 skipped it as already
# done -- so the fix never reached the one paper it was written for. Every
# improvement to extraction has this shape: the papers that would benefit are
# exactly the ones already marked finished.
EXTRACT_RULES = 7


def content_of_extract(text: str) -> int:
    """How much actual body an existing `text/<key>.md` carries.

    The front matter and the page markers are not content, so a file holding
    nothing but a header does not count as better than a fresh read of zero.
    """
    if not text:
        return 0
    body = text.split("---", 2)[-1] if text.startswith("---") else text
    body = re.sub(r"<!-- p\. \d+ -->", "", body)
    return len(body.strip())

PDF_MAGIC = b"%PDF-"


def looks_like_pdf(data: bytes) -> bool:
    """Is this a PDF by its bytes? The backend's MIME type does not decide.

    `mime_type` is the backend's opinion and it is sometimes wrong. One backend
    reported a non-PDF type for `Vanommeslaeghe2009Charmm` -- a complete
    20-page CGenFF paper with an intact text layer -- and the attachment was
    skipped, cached as skipped, and never mentioned in extraction-report.md.
    Zotero's attachment metadata is a second set of opinions nobody has
    audited, and the first Zotero refresh re-examines every attachment at once.

    The header is allowed a short preamble because some writers emit bytes
    before it and every PDF reader tolerates that.
    """
    return PDF_MAGIC in data[:1024]


def archive_suffix(f: dict, is_pdf: bool) -> str:
    """The extension `keep` and `--backfill` archive this attachment under."""
    return ".pdf" if is_pdf else (Path(f.get("file_name") or "").suffix or ".bin")


def find_archived(pdf_dir: Path, stem: str, f: dict | None = None) -> Path | None:
    """The archived copy under whichever suffix it was actually written with.

    The inverse of `archive_suffix`, and it has to exist: `keep` and
    `--backfill` write the attachment's real extension, so this library holds
    `.cif`, `.pdb`, `.png`, `.avi` and one mangled `.-_charmm_g` beside 2,739
    `.pdf`. A lookup hardcoded to `.pdf` cannot see any of them, so a refresh
    went to the network for bytes already sitting on disk -- against an account
    that is being retired and has already been downgraded.

    Candidates rather than a glob: a citation key is alphanumeric today, but a
    glob would still be the kind of thing that quietly matches a neighbour.
    """
    candidates = [f"{stem}.pdf"]
    if f is not None:
        suffix = Path(f.get("file_name") or "").suffix
        if suffix and suffix != ".pdf":
            candidates.append(f"{stem}{suffix}")
        candidates.append(f"{stem}.bin")
    for name in candidates:
        path = pdf_dir / name
        if path.exists() and path.stat().st_size > 0:
            return path
    return None


MIN_CHARS_PER_PAGE = 80

# A scan can clear the whole-document threshold on one page. Kirkpatrick1983's
# JSTOR PDF is 11 pages: page 1 is JSTOR's cover, with a text layer, and pages
# 2-11 are images. 2,986 characters over 11 pages passes `80 * 11 = 880`
# comfortably, so OCR never ran and the article body is invisible to search.
#
# The test is therefore how many PAGES carry text, not how many characters the
# document has. Half is the line, and the negative case sets it: a born-digital
# paper with one or two figure-only pages must NOT be OCR'd wholesale, and that
# is 9 pages in 11 with text. A cover-plus-images scan is 1 in 11.
MIN_PAGE_TEXT_FRACTION = 0.5


def page_text_fraction(page_texts: list[str]) -> float:
    """What share of the pages carry text of their own.

    **Of their own** is the whole of it. The first version of this counted
    `<!-- p. N -->` markers, which is a count of pages that produced *any*
    output — and a JSTOR scan stamps its 152-character footer onto every image
    page, so all eleven produced output and none was OCR'd. Measured on content,
    after page-repeated lines are dropped, the same document is 1 page in 11.

    A page below `MIN_CHARS_PER_PAGE` of its own text is not carrying any, which
    is the same floor the whole-document test uses.
    """
    if not page_texts:
        return 1.0
    per = content_per_page(page_texts)
    return sum(1 for n in per if n >= MIN_CHARS_PER_PAGE) / len(per)

# How much of a document's pages a line must appear on to be boilerplate rather
# than content. A running head or a library stamp is on all of them; a sentence
# is on one.
BOILERPLATE_SHARE = 0.6


def content_chars(page_texts: list[str]) -> int:
    """Characters left once lines repeated across most pages are discarded.

    Counting raw characters cannot tell a paper from a scan of a paper. A
    ProQuest copy of Lin & Rye 2006 carried *exactly* 103 characters on every
    one of its 29 pages -- the same "Reproduced with permission of the copyright
    owner" stamp, one image, and nothing else. That is 1.3x MIN_CHARS_PER_PAGE,
    so a per-page character count calls it a text layer and the paper stops
    being reported as unreadable. A silent gap is worse than a known one,
    because a search over text/ then returns a confident zero for it.

    So measure what is left after removing the lines that repeat: for the stamped
    scan that is nothing, while a real paper loses only its running head.

    Takes the *raw* page text, before clean_page_text. That ordering is
    load-bearing: cleaning joins a line to the next one when the break is not
    after sentence punctuation, so a running head ending in ")" is spliced onto
    the first sentence of the body and stops being a repeated line at all.
    Boilerplate has to be found while the lines are still lines.

    Short documents are exempt -- across one or two pages "repeated on most
    pages" means nothing, and a two-page paper whose header matches its footer
    should not be judged on it.
    """
    return sum(content_per_page(page_texts))


def content_per_page(page_texts: list[str]) -> list[int]:
    """Characters left on EACH page once page-repeated lines are discarded.

    The per-page form of the same judgement, factored out because the share of
    pages carrying real text answers a question the total cannot:
    `Kirkpatrick1983Optimization` is a JSTOR scan whose every image page carries
    the identical 152-character footer, so every page "has text", the
    page-fraction test introduced in 0.26.0 saw 11 of 11, and OCR never ran.
    Judged on content instead, it is 1 of 11.

    Exactly the ProQuest stamp again, which this function was written for — and
    the per-page test was built on raw text while the total beside it was
    already built on content.
    """
    pages = [t.strip() for t in page_texts]
    if len(pages) < 3:
        return [len(t) for t in pages]

    seen: dict[str, int] = {}
    for text in pages:
        for line in {" ".join(x.split()).casefold()
                     for x in text.splitlines() if x.strip()}:
            seen[line] = seen.get(line, 0) + 1
    # max(3, ...) so a 3-page document needs unanimity, not a 2-of-3 accident
    threshold = max(3, int(len(pages) * BOILERPLATE_SHARE))
    boilerplate = {line for line, n in seen.items() if n >= threshold}
    if not boilerplate:
        return [len(t) for t in pages]

    out = []
    for text in pages:
        kept = [x for x in text.splitlines()
                if " ".join(x.split()).casefold() not in boilerplate]
        out.append(len("\n".join(kept).strip()))
    return out


# A page is judged garbled when too little of it is letters or digits. PyMuPDF
# reads some fonts with broken encodings as a stream of punctuation and control
# characters; Allington et al. 2001 came out at 2-14% alphanumeric on every page,
# where poppler's pdftotext reads the same pages at 87-97%. Across the library's
# 32,000 text pages the split is clean: garbled pages sit below 0.15, real text
# above 0.7, and the handful between are tables and reference lists.
GARBLED_ALNUM_SHARE = 0.25
# Pages with less than this many non-space characters are too short to judge.
GARBLE_MIN_CHARS = 200


def alnum_share(text: str) -> float:
    """Fraction of non-whitespace characters that are letters or digits."""
    ns = [c for c in text if not c.isspace()]
    return sum(c.isalnum() for c in ns) / len(ns) if ns else 1.0


# A page whose letters are uniformly rotated reads as nonsense and passes
# every test built on character classes: it is all letters, properly spaced,
# the right length. `text/Morel2001Proliferation.md` carries
# "HOLXP-RXUQDORI7KHRUHWLFDO%LRORJ\" for "...Journal of Theoretical Biology"
# -- a broken embedded font encoding, extracted faithfully as gibberish, with
# `ocr: false` so nothing flagged it. The PDF RENDERS correctly, so no fresh
# download fixes it and only rasterising and reading the pixels does.
#
# The rotation requirement is what makes this safe for a corpus that is not
# all English: a German or French page scores low on these words too, but does
# not turn into English under any shift.
# Space-delimited words were the wrong test. The first version counted " the "
# with its spaces, which works on a CLEANED page and not on the raw pdftotext
# output this has to judge -- and the 2,809-extract sweep that "confirmed" it
# read `text/*.md`, which is the already-repaired text. A page-level detector
# validated against post-repair output cannot fail, which is the shape of
# nearly every silent success in this repo.
#
# Substrings instead, and the verdict is a RATIO against the unrotated text
# rather than an absolute rate, so it does not care about spacing at all.
COMMON_BITS = ("the", "and", "tion", "ing", "of", "that", "with", "for",
               "are", "was", "this", "ment", "ally")
SHIFT_MIN_CHARS = 600
SHIFT_RATIO = 4.0       # best rotation must beat the text as it stands
SHIFT_FLOOR = 12        # ... and clear this many hits outright
# **A page is dropped for rotation only when its DOCUMENT corroborates.**
# Measured 2026-12-23 over the 21 affected PDFs: pages that fire but whose
# document does not corroborate top out at 20.0% of the pages eligible to
# fire, while 55 documents rotated by hand fire on 75-100% of theirs and
# `Morel2001Proliferation`, the only real case ever found, was 16 of 16. The
# threshold sits in a band from 20% to 75%.
#
# The argument that does NOT depend on that band, and is the stronger one:
# dropping a garbled page is how an attachment reaches `--ocr`, and that
# works only when the whole document is affected. Drop one page of 37 and
# the attachment still has 36 pages of text, so `--ocr` never looks at it.
# **The page-level drop had no remedy to deliver in exactly the case where
# it fires wrongly.** 36 real pages were deleted before this was noticed.
ROTATION_DOC_SHARE = 0.5
# A kept page is BANNERED only this far above its own English. Measured on
# the same day: the 37 known false positives reach a ratio of 57.0 and 149
# hand-rotated pages run p05 35, p10 87, median 194, so 60 warns on 93% of
# real rotations and on none of the known false ones.
#
# **This band is three points wide on 37 samples and the other is sixty.**
# It is a threshold set just above an observed maximum, which is the shape
# that breaks on the next sample. Re-measure it; do not inherit it.
ROTATION_BANNER_RATIO = 60.0
# Measured on the live library: a DNA page runs 0.696, and every prose page
# tried runs 0.37 -- including Morel's rotated one, since a rotation moves
# which letters are common without changing how concentrated they are.
SEQUENCE_TOP4 = 0.55


def _bits(s: str) -> int:
    low = s.lower()
    return sum(low.count(w) for w in COMMON_BITS)


def _rotate(s: str, k: int) -> str:
    return "".join(
        chr((ord(c) - 97 - k) % 26 + 97) if "a" <= c <= "z" else
        chr((ord(c) - 65 - k) % 26 + 65) if "A" <= c <= "Z" else c for c in s)


def shift_encoded(text: str) -> bool:
    """True when the page is ordinary prose with every letter rotated.

    `text/Morel2001Proliferation.md` carries "HOLXP-RXUQDORI7KHRUHWLFDO" for
    "...Journal of Theoretical" -- a broken embedded font encoding. The page is
    all letters, correctly spaced and the right length, so every test built on
    character classes passes it.

    The rotation requirement is what keeps a non-English corpus safe: a German
    or French page scores low on these fragments too, and does not improve
    under any shift.
    """
    base, best = rotation_score(text)
    return best >= SHIFT_FLOOR and best >= SHIFT_RATIO * max(base, 1)


def rotation_score(text: str) -> tuple:
    """`(base, best)`: English fragments as the page stands, and under the
    best of the 25 rotations. `(0, 0)` when the page is not a candidate.

    Split out of `shift_encoded` in 0.72.0 because the RATIO between the two
    is what separates a genuinely rotated page from a sparse one, and the
    boolean threw it away. A real rotation has `base` near zero by
    construction -- its own text is not English -- and `best` at full prose
    density, so the ratio is enormous. A bibliography has both small.
    """
    if len(text) < SHIFT_MIN_CHARS:
        return (0, 0)
    sample = text[:8000]
    # Sequence data is not prose and must never be rotated into "prose".
    # `Tournier2020Engineered-3` is a page of DNA -- GCCAACCCCTACGAGCGCGGC --
    # and a four-letter alphabet rotates into English fragments by chance.
    # English's six commonest letters carry about half its text; a nucleotide
    # or peptide run is carried almost entirely by a handful.
    letters = [c.lower() for c in sample if c.isalpha()]
    if letters:
        counts = sorted(Counter(letters).values(), reverse=True)
        # Top FOUR, not six: `Tournier2020Engineered-3` is a plasmid page whose
        # DNA carries 85% of its letters while prose carries the rest, so a
        # six-letter test at 90% let it through and a rotation of ACGT scored
        # 239 English fragments against the text's own 42. The test is
        # rotation-invariant by construction -- English's four commonest
        # letters carry about a third of it, shifted or not.
        if sum(counts[:4]) >= SEQUENCE_TOP4 * len(letters):
            return (0, 0)
    base = _bits(sample)
    best = max(_bits(_rotate(sample, k)) for k in range(1, 26))
    return (base, best)


# A run of the SAME non-alphanumeric character is typography, not content: a
# dot leader in a table of contents, a rule of underscores, a row of dashes.
# It is also the single thing that most resembles a broken font encoding to a
# test that only counts character classes.
LEADER_RUN_MIN = 3
# A share computed over a handful of characters means nothing, and collapsing
# can leave a handful: a page that is ONE long rule of underscores comes out
# as a single character, whose alnum share is 0.0 and which would therefore be
# called garbled on no evidence at all. Below this many surviving characters
# the page is almost entirely typography -- there is no text on it to be
# garbled -- so it is kept, produces no marker, and is reported as blank or
# image-only by the classifier instead, which is the honest description.
LEADER_JUDGE_MIN = 40
def collapse_leaders(text: str) -> str:
    """Collapse each run of 3+ identical non-alphanumerics to one.

    **Variety is what separates the two populations, not volume.** A broken
    font encoding returns a stream of MANY different punctuation and control
    characters -- `",   , , ?@ , :D;"` -- which this leaves almost untouched,
    because such a stream has few long runs of one character. A dot leader is
    ONE character repeated, so it collapses away and stops inflating the
    denominator of `alnum_share`.

    `library` found the case on 2026-12-22: `Fritschi2023Indoline-2` page 2 is
    the supporting information's table of contents, 85.3% periods and 14.7%
    alphanumeric, so the garble gate fired and the page was discarded --
    silently, since a dropped page and a blank one left the same trace. The
    page is not image-only; pdftotext reads 2,304 characters from it.

    Note which way the two errors fail, because the gate has no margin on it.
    A garbled page wrongly KEPT reads as nonsense and announces itself. A real
    page wrongly DROPPED is invisible. This moves pages in the second
    direction only -- it can never cause a drop that would not already happen.
    """
    # **The predicate is the exact complement of what `alnum_share` counts**,
    # rather than a regex class. `\w` includes the underscore, so `[^\w\s]`
    # leaves a rule of underscores uncollapsed while `alnum_share` still
    # scores every one of them against the page -- the one combination that
    # cannot be right.
    def leaderish(c: str) -> bool:
        return not c.isalnum() and not c.isspace()

    out, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        j = i
        while j < n and text[j] == c:
            j += 1
        run = j - i
        if leaderish(c) and run >= LEADER_RUN_MIN:
            out.append(c)            # the whole run becomes one character
        else:
            out.append(c * run)
        i = j
    return "".join(out)


def page_is_garbled(text: str) -> bool:
    """True for a substantial page whose characters are mostly not text.

    Counting characters cannot tell a text layer from a broken font encoding:
    ",   , , ?@ , :D;" is as long as a sentence. So a page long enough to judge
    is called garbled when its letters and digits fall under
    GARBLED_ALNUM_SHARE. isalnum() counts CJK and accented letters, so a
    Japanese or French paper is not mistaken for noise.

    The share is taken on the LEADER-COLLAPSED text, so a table of contents
    is judged on its words rather than on its dots; the LENGTH is taken on
    the real page, because whether there is enough here to judge is a
    question about the page and not about its punctuation. The
    rotation test below still sees the original: `shift_encoded` is about
    letters, and collapsing punctuation neither helps nor hinders it.
    """
    # **Length from the REAL page, share from the collapsed one.** They are
    # different questions: "is there enough here to judge" is about the page
    # in front of you, and collapsing the answer away let a genuinely garbled
    # page escape by being padded with a dot run -- it fell under
    # GARBLE_MIN_CHARS and went unjudged. Found while testing this change,
    # which is the only reason it is not in the shipped version.
    return charclass_garbled(text) or shift_encoded(text)


def charclass_garbled(text: str) -> bool:
    """The character-class half of `page_is_garbled`, on its own.

    **The two halves are separated because only one of them is a document
    property.** A page can fail this one alone -- `Koplow2010Fundamentally`
    p.4 is a table of contents in a subset font with no ToUnicode map,
    extracting as `!"#$%&'()&'%*` at 0.055 alnum, where `pdftotext` returns
    the identical garbage. It is correctly dropped, and it is also proof
    that a broken font CAN be confined to one page of 48 while page 5 reads
    `1. Motivation` perfectly. The rotation clause gets the document rule;
    this one does not.
    """
    # **Length from the REAL page, share from the collapsed one.** They are
    # different questions: "is there enough here to judge" is about the page
    # in front of you, and collapsing the answer away let a genuinely garbled
    # page escape by being padded with a dot run -- it fell under
    # GARBLE_MIN_CHARS and went unjudged. Found while testing this change,
    # which is the only reason it is not in the shipped version.
    ns = sum(1 for c in text if not c.isspace())
    judged = collapse_leaders(text)
    left = sum(1 for c in judged if not c.isspace())
    return (ns >= GARBLE_MIN_CHARS and left >= LEADER_JUDGE_MIN
            and alnum_share(judged) < GARBLED_ALNUM_SHARE)


# ---------------------------------------------------------------------------
# READING ORDER
#
# Everything above is about characters that are WRONG -- deleted, rotated, or
# standing for a symbol they are not. This is about characters that are right
# and in the wrong ORDER, and no test built on character classes can see it:
# an interleaved page is 100% letters, correctly spelled, properly spaced and
# exactly the right length.
#
# PyMuPDF emits lines in content-stream order. On some two-column papers that
# order alternates between the columns line by line, so
# `text/WILK1996Glycoprotein.md` reads "...measured in a single" welded
# straight onto "mutations have clearly demonstrated...". The weld is
# mid-word, because `clean_page_text`'s hyphen-join closes it up. Only a
# single typeset line is ever contiguous, so NO sentence in such a file can be
# quoted -- and the file still reads as plausible prose on a skim and answers
# a phrase search with a confident wrong result. `library` found it on
# 2026-12-19 when `finding.py` refused every quote taken off the rendered page.
#
# `page.get_text("text", sort=True)` does not help and was the first thing
# tried: it sorts BLOCKS, and on exactly these pages PyMuPDF has already put
# both columns into one block spanning the full page width.
#
# **The repair is geometric and uses no second reader, which is the design
# decision to keep.** The obvious move is to hand a suspect page to pdftotext,
# which is already wired in for garbled pages and which reads
# `WILK1996Glycoprotein` correctly. Measured over the 261 cached PDFs, that
# would trade one paper's defect for another's: on `Jones1983Proton` page 4 it
# is *pdftotext* that interleaves the columns and PyMuPDF that reads them in
# order. Neither reader is the authority. The page itself is: every line
# carries its own box, so a page whose emission order puts two side-by-side
# lines next to each other can be re-cut at its own gutter.
#
# Measured on the cache, 2026-12-19: 14 of 261 PDFs have at least one page
# over the threshold -- the five of `library`'s six that are this defect, plus
# nine Cell Press, Structure, Neuron and EMBO J papers their census could not
# see, which fire on nearly every page. `Georjon1997Molecular` is the sixth
# and is NOT this defect: its abstract page misplaces whole lines without ever
# putting two columns side by side, so this gate stays silent on it and says
# nothing about it.

# A line this long is body text. The filter is what makes the gate usable:
# table cells, axis labels and two-up figure captions sit side by side and are
# read in the right order, and counting them took the false-positive rate over
# 1,052 cached pages from 40% to zero.
PROSE_LINE_CHARS = 40
# Below this many judgeable pairs a page says nothing either way.
COLUMN_MIN_PAIRS = 10
# Measured: pages that agree with pdftotext top out at 0.14, and the affected
# ones start at 0.25. The threshold sits in the gap rather than on either edge.
COLUMN_INTERLEAVE_RATE = 0.20
# What a re-cut page must come down to before its text is used.
COLUMN_REPAIRED_RATE = 0.05
# The gutter is looked for in the middle of the page, and only taken if this
# few lines straddle it.
GUTTER_SEARCH = (0.30, 0.70)
GUTTER_MAX_CROSSING = 0.25

Line = tuple[tuple[float, float, float, float], str]


def side_by_side_rate(lines: list[Line]) -> tuple[float, int]:
    """How often two lines PRINTED side by side are emitted one after the other.

    Returns (rate, pairs judged). Only pairs of prose-length lines are judged,
    and the rate is over those pairs alone -- a page of tables has no opinion
    rather than a high one.

    A correctly read two-column page scores 0: its left column is emitted
    whole, then its right, so the one place the column changes is also the one
    place the vertical position goes back up. A line-by-line interleave scores
    0.3 to 0.5, since every second pair crosses the gutter at the same height.
    """
    hits = judged = 0
    for (abox, atext), (bbox, btext) in zip(lines, lines[1:]):
        if len(atext.strip()) < PROSE_LINE_CHARS or len(btext.strip()) < PROSE_LINE_CHARS:
            continue
        judged += 1
        ax0, ay0, ax1, ay1 = abox
        bx0, by0, bx1, by1 = bbox
        if min(ax1, bx1) > max(ax0, bx0):
            continue                      # they overlap horizontally: one column
        overlap = min(ay1, by1) - max(ay0, by0)
        shorter = min(ay1 - ay0, by1 - by0)
        if shorter > 0 and overlap / shorter >= 0.5:
            hits += 1
    return (hits / judged if judged else 0.0), judged


def interleaved(lines: list[Line]) -> bool:
    """True when this page's lines are emitted in neither column's order."""
    rate, judged = side_by_side_rate(lines)
    return judged >= COLUMN_MIN_PAIRS and rate >= COLUMN_INTERLEAVE_RATE


def find_gutter(lines: list[Line], x0: float, x1: float) -> tuple[float, float]:
    """The vertical split fewest lines cross, and the fraction that cross it."""
    best = (x0 + (x1 - x0) / 2, 1.0)
    lo, hi = GUTTER_SEARCH
    for step in range(int(lo * 100), int(hi * 100) + 1):
        g = x0 + (x1 - x0) * step / 100
        crossing = sum(1 for (bx0, _, bx1, _), _ in lines if bx0 < g - 1 and bx1 > g + 1)
        share = crossing / len(lines) if lines else 1.0
        if share < best[1]:
            best = (g, share)
    return best


def column_order(lines: list[Line], gutter: float) -> list[Line]:
    """`lines` re-cut at `gutter`: left column then right, band by band.

    A line that straddles the gutter -- a running head, a figure caption, a
    full-width table -- is a BAND BOUNDARY rather than a member of either
    column, because the text below it does not continue the column above it.
    Everything between two such lines is emitted left column first, then
    right, each top to bottom. Every line goes out exactly once.
    """
    spanning = [ln for ln in lines if ln[0][0] < gutter < ln[0][2]]
    columned = [ln for ln in lines if not (ln[0][0] < gutter < ln[0][2])]
    spanning.sort(key=lambda ln: ln[0][1])
    edges = [ln[0][1] for ln in spanning]

    def band(y: float) -> int:
        return sum(1 for e in edges if y >= e)

    bands: dict[int, list[Line]] = {}
    for ln in columned:
        bands.setdefault(band(ln[0][1]), []).append(ln)

    out: list[Line] = []
    for n in range(len(spanning) + 1):
        if n:
            out.append(spanning[n - 1])
        here = bands.get(n, [])
        key = lambda ln: (ln[0][1], ln[0][0])      # noqa: E731
        out += sorted([ln for ln in here if ln[0][2] <= gutter], key=key)
        out += sorted([ln for ln in here if ln[0][0] >= gutter], key=key)
    return out


def recut_columns(lines: list[Line], x0: float, x1: float) -> list[Line] | None:
    """`lines` in reading order, or None when this page cannot be re-cut.

    None is returned for a page that needed no repair AND for one that could
    not be repaired; the caller tells them apart with `interleaved`, because
    they are different things to report and only one of them is bad news.

    The last check is the one that matters: a re-cut that does not bring the
    page's own side-by-side rate down is not used. A three-column page, or one
    whose columns do not share a gutter, fails it rather than being shuffled
    into a different wrong order -- the repair verifies itself on the page in
    front of it rather than resting on the measurement that chose the
    threshold.
    """
    if not interleaved(lines):
        return None
    gutter, crossing = find_gutter(lines, x0, x1)
    if crossing > GUTTER_MAX_CROSSING:
        return None
    fixed = column_order(lines, gutter)
    if len(fixed) != len(lines):            # cannot happen; say so if it does
        return None
    if side_by_side_rate(fixed)[0] > COLUMN_REPAIRED_RATE:
        return None
    return fixed

def pdftotext_pages(data: bytes) -> list[str] | None:
    """Per-page text from poppler's pdftotext, or None when it is unavailable.

    Optional by design: the mirror runs on machines without poppler (Windows),
    and there a garbled page is simply dropped rather than repaired.
    """
    import shutil
    import subprocess
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    try:
        out = subprocess.run([exe, "-enc", "UTF-8", "-", "-"], input=data,
                             capture_output=True, timeout=120, check=True).stdout
    except (subprocess.SubprocessError, OSError):
        return None
    pages = out.decode("utf-8", "replace").split("\f")
    if pages and not pages[-1].strip():
        pages = pages[:-1]  # pdftotext ends with a form feed
    return pages


def page_lines(page) -> list[Line]:
    """Every non-empty line of a PyMuPDF page, boxed, in the order it is emitted.

    The one place the geometry crosses into this module. Everything that
    judges or repairs that order -- `side_by_side_rate`, `interleaved`,
    `column_order`, `recut_columns` -- takes this list and nothing else, so it
    can be tested on a layout written out by hand, with no PDF and no pymupdf.
    """
    out: list[Line] = []
    for block in page.get_text("dict")["blocks"]:
        if block.get("type") != 0:          # 0 is text; 1 is an image
            continue
        for line in block["lines"]:
            text = "".join(span["text"] for span in line["spans"])
            if text.strip():
                out.append((tuple(line["bbox"]), text))
    return out


def page_text(page) -> tuple[str, bool, bool]:
    """(text, was re-cut, is still out of order) for one page.

    A page that needs no repair returns PyMuPDF's own `get_text("text")`
    unchanged, byte for byte, rather than this module's reassembly of it. The
    two agree on 616 of 621 cached pages and the five they do not agree on are
    nobody's bug -- but an extract that already exists must not move because a
    gate that did not fire re-rendered it anyway.
    """
    lines = page_lines(page)
    fixed = recut_columns(lines, page.rect.x0, page.rect.x1)
    if fixed is None:
        return (page.get_text("text") or ""), False, interleaved(lines)
    return "".join(text + "\n" for _, text in fixed), True, False


def extract_pdf_text(data: bytes, fallback=pdftotext_pages) -> tuple[
        str, int, int, int, float, str, str, tuple[int, int], int, dict]:
    """Return (body, pages, characters, content characters, page fraction,
    note, symbols, (pages re-cut, pages still out of order), characters
    dropped, pages absent by cause).

    The body keeps every character of every readable page; only the *decision*
    about whether this is a text layer uses the boilerplate-stripped count.

    A page PyMuPDF garbles is re-read with ``fallback`` (pdftotext); if that
    cannot read it either, the page is left out of the body and out of the
    content count, exactly as an image-only page would be. A garbled page must
    never be written as text: it passes every length check and then answers
    every search with a confident zero. ``note`` says what happened, or is "".

    A page PyMuPDF reads in the wrong ORDER is re-cut from its own geometry
    instead, by `recut_columns`, and ``columns`` says so either way -- a page
    that is out of order and could not be re-cut is the bad news, and it is
    reported rather than quietly left to read as prose.

    A character neither reader can map is DELETED, as it always has been, and
    the last element is how many. It is an exact count taken before the
    deletion, not an estimate recovered from the body afterwards -- nothing
    in the body can be: the hole closes up and reads as prose.
    """
    import pymupdf  # imported lazily so --attachments none needs no PDF stack

    # Page NUMBERS, not counts, because both repairs below can replace a
    # page's text wholesale with pdftotext's reading of it -- and a page whose
    # text did not survive into the body is not a page this run re-cut. On the
    # cache, three Cell Press papers reported eleven, nine and seven re-cut
    # pages apiece whose bodies had not moved a byte: the symbol-font path had
    # overwritten every one of them. Reporting those would be narrating an
    # action the run did not perform.
    recut_pages: set[int] = set()
    unordered_pages: set[int] = set()
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        pages = doc.page_count
        raw_pages = []
        has_image = []
        for i, page in enumerate(doc):
            text, was_recut, still_bad = page_text(page)
            raw_pages.append(text)
            # **Asked here because the document is open here**, and because
            # it is the one thing that tells a page we discarded from a page
            # that never had text. `library` made the case on 2026-12-22 with
            # `Fu2018Structure`: 8 of its 29 pages carry no text layer, the
            # string `696` is on none of the 29, and page 11 assigns R696 as
            # an HSQC cross-peak when rendered at 900 dpi. A correct,
            # exhaustive search of every character the mirror holds returned
            # a wrong negative. "Page 11 is image-only" sends a reader to
            # look; "page 11 is missing" does not.
            has_image.append(bool(page.get_images(full=False)))
            if was_recut:
                recut_pages.add(i)
            if still_bad:
                unordered_pages.add(i)

    # pdftotext is asked for at most once, by either repair below.
    alt_cache: list = []

    def alt_pages():
        if not alt_cache:
            alt_cache.append(fallback(data) if fallback else None)
        return alt_cache[0]

    # **ROTATION IS A DOCUMENT-LEVEL VERDICT; CHARACTER-CLASS IS NOT.**
    # The denominator is the pages ELIGIBLE to fire, not every page: a
    # rotated paper with ten figure pages among ten text pages would sit at
    # exactly 50% on an all-pages denominator and turn on a coin. Measured
    # both ways over the 21 affected PDFs the answer is the same -- max
    # 20.0% either way, 0 files at 50% -- but only one of them is the right
    # question to have asked.
    eligible = [i for i, raw in enumerate(raw_pages)
                if len(raw) >= SHIFT_MIN_CHARS]
    scores = {i: rotation_score(raw_pages[i]) for i in eligible}
    fired = {i for i in eligible
             if scores[i][1] >= SHIFT_FLOOR
             and scores[i][1] >= SHIFT_RATIO * max(scores[i][0], 1)}
    corroborated = (bool(eligible)
                    and len(fired) / len(eligible) >= ROTATION_DOC_SHARE)
    # Two lists, and they are lists of different things. `kept` is the audit
    # record -- every page that fired and was kept anyway, the population
    # that was invisible for as long as these pages were being deleted.
    # `likely` is the subset worth sending a reader to, and it IS a subset:
    # a file with three numbers in the first and one in the second is right.
    rot_kept = [] if corroborated else sorted(i + 1 for i in fired)
    rot_likely = [] if corroborated else sorted(
        i + 1 for i in fired
        if scores[i][1] / max(scores[i][0], 1) >= ROTATION_BANNER_RATIO)
    rotation = {"kept": rot_kept, "likely": rot_likely} if rot_kept else None
    garbled = [i for i, raw in enumerate(raw_pages)
               if charclass_garbled(raw) or (corroborated and i in fired)]
    repaired = dropped = 0
    dropped_pages: set[int] = set()
    if garbled:
        alt = alt_pages()
        for i in garbled:
            if alt is not None and i < len(alt) and alt[i].strip() \
                    and not page_is_garbled(alt[i]):
                raw_pages[i] = alt[i]
                repaired += 1
            else:
                raw_pages[i] = ""
                dropped += 1
                dropped_pages.add(i)
            recut_pages.discard(i)
            unordered_pages.discard(i)

    # SYMBOL-FONT PAGES. A control character in a text layer is never real
    # text, so its presence is the signal that PyMuPDF could not map the font.
    # Such a page is re-read with pdftotext and remapped; see SYMBOL_GREEK.
    #
    # **The re-read page is adopted only when it is worth adopting**, which
    # until 0.61.0 it was not asked. Taking pdftotext's page means taking its
    # reading order and its line breaks for the whole page in exchange for a
    # few characters, and measured over the cache that exchange is usually
    # one-sided: of 864 symbol pages, 771 recover NOTHING and not one of them
    # comes back with PyMuPDF's word sequence intact. On
    # `Pinto2019Structural` page 9 the swap imported a line splice -- "a lipid
    # composition analogous €gger et al., 2006) revealed a 25 to that of the
    # viral envelope (Bru tilted orientation" -- onto a page PyMuPDF had read
    # correctly, and recovered not one character for it. That is the
    # `recut_columns` self-check one function over: a repair has to be better
    # on the page in front of it, not on average.
    #
    # Two things make it worth adopting, and nothing else does.
    symbol_pages = [i for i, raw in enumerate(raw_pages) if CONTROL_CHARS.search(raw)]
    recovered, unmapped, lost_nomap, lost_noreader = 0, set(), 0, 0
    for i in symbol_pages:
        alt = alt_pages()
        if alt is None or i >= len(alt) or not alt[i].strip():
            # No pdftotext, or it read nothing: the characters are about to be
            # deleted by strip_control exactly as before. Say how many, rather
            # than let the silent version stand.
            lost_noreader += len(CONTROL_CHARS.findall(raw_pages[i]))
            continue
        fixed, n, left = recover_symbol_text(alt[i])
        if n or unmapped_share(raw_pages[i]) >= SYMBOL_PAGE_UNREADABLE:
            raw_pages[i] = fixed
            # pdftotext's reading of this page is what ships now, and its
            # order was never judged -- there is no geometry for it. So the
            # page drops out of BOTH counts rather than keeping a verdict
            # reached about text that is no longer in the body.
            recut_pages.discard(i)
            unordered_pages.discard(i)
            recovered += n
            unmapped.update(left)
        else:
            # PyMuPDF's page stands. Its control characters are deleted by
            # strip_control in a moment, so COUNT them: the run holds the
            # number, and a count taken before the deletion is worth more than
            # any probe of the body afterwards could be. Note what is NOT
            # carried over -- `left`, the codepoints pdftotext could not
            # identify. Those describe pdftotext's page, and pdftotext's page
            # is not what ships.
            lost_nomap += len(CONTROL_CHARS.findall(raw_pages[i]))

    chunks, chars = [], 0
    for n, raw in enumerate(raw_pages, 1):
        text = clean_page_text(raw)
        chars += len(text.strip())
        if text.strip():
            chunks.append(f"<!-- p. {n} -->\n\n{text.strip()}")

    # **Three causes, not two.** A page absent from the body was discarded as
    # unreadable, or carries images and no text, or is genuinely empty -- and
    # until 0.71.0 all three left the identical trace, a gap in the page
    # markers with nothing anywhere saying which. Measured over the live
    # mirror, 59 extracts (2.0%) are missing at least one page, 160 pages in
    # all, and not one of them says so. The remedies differ: a discarded page
    # is a LOSS and the text existed; an image-only page lost nothing and is
    # the one a reader must render; an empty page needs nothing.
    #
    # `dropped` takes precedence over `image-only` where a page is both: what
    # matters there is that readable text was thrown away, not that a figure
    # sits beside it.
    present = {n for n, raw in enumerate(raw_pages, 1) if clean_page_text(raw).strip()}
    absent: dict[str, list[int]] = {"dropped": [], "image-only": [], "blank": []}
    for n in range(1, pages + 1):
        if n in present:
            continue
        if n - 1 in dropped_pages:
            absent["dropped"].append(n)
        elif n - 1 < len(has_image) and has_image[n - 1]:
            absent["image-only"].append(n)
        else:
            absent["blank"].append(n)

    notes = []
    if repaired:
        notes.append(f"{repaired} garbled page(s) re-read with pdftotext")
    if dropped:
        notes.append(f"{dropped} garbled page(s) dropped")
    if recovered:
        notes.append(f"{recovered} Symbol-font letter(s) recovered")

    # The front-matter line, and it is written ONLY when something could not be
    # identified. A `symbols: ok` on every extract would be a claim about the
    # 2,876 files nobody has re-read, which is the standing-sentence trap this
    # repo keeps falling into; an absent line therefore means NOT ASSESSED, and
    # the docs say so rather than letting it read as "nothing was lost".
    #
    # THREE CLAUSES, NOT A CHOICE BETWEEN THEM. They were an if/elif, which
    # could only ever have been right while a document had one kind of symbol
    # page; it can have all three. And the dropped-character clause used to
    # read "pdftotext unavailable", which from 0.61.0 is one of two causes and
    # was always a cause the test had not checked -- the other is that
    # pdftotext read the page and identified nothing in it either. Each clause
    # now asserts only what its own branch established.
    said = []
    if unmapped:
        said.append(f"{len(unmapped)} unidentified "
                    f"({', '.join(sorted(unmapped))})")
    if lost_nomap:
        said.append(f"{lost_nomap} character(s) dropped, unidentified by "
                    "either reader")
    if lost_noreader:
        said.append(f"{lost_noreader} character(s) dropped, no second reader "
                    "available")
    symbols = "; ".join(said)

    # TWO COUNTS, not the sentence they turn into. The second of them decides
    # whether the extract gets a banner, and a decision taken by matching a
    # phrase in a message is one this repo has already paid for: a wording
    # change would silently turn the warning off.
    columns = (len(recut_pages), len(unordered_pages))
    # And the same reasoning for the dropped count, which travels as a NUMBER
    # beside `symbols` rather than being read back out of it. `symbols` is
    # prose for a person; a banner that appeared only when a particular phrase
    # survived a rewording is a banner that turns itself off.
    dropped = lost_nomap + lost_noreader

    # The page fraction travels with the rest because it needs the RAW pages,
    # which only exist in here: boilerplate has to be found while the lines are
    # still lines, and the caller only ever sees the joined body.
    return ("\n\n".join(chunks), pages, chars, content_chars(raw_pages),
            page_text_fraction(raw_pages), "; ".join(notes), symbols, columns,
            dropped, absent, rotation)


def require_ocr_stack() -> None:
    """Fail once, at the start, if `--ocr` cannot possibly work.

    rapidocr is deliberately NOT in any script's PEP 723 header: it is a large
    optional stack and `--ocr` is an occasional pass, so it is passed in with
    `uv run --with rapidocr-onnxruntime`. The cost of that choice is that
    forgetting it is easy, and on 2026-10-03 the result was **116 separate
    per-attachment failures** inside the handler.

    A missing dependency is a property of the RUN and not of an attachment,
    which is the lesson already written beside the pymupdf check in
    `zotero_source.refresh` -- and not applied here, in the same file, two days
    later.
    """
    try:
        import rapidocr_onnxruntime  # noqa: F401
    except ImportError:
        sys.exit("--ocr needs rapidocr, which is not installed. It is kept out "
                 "of the dependency header on purpose, so pass it in:\n"
                 "  uv run --with rapidocr-onnxruntime --script "
                 "zotero_source.py --refresh --ocr")


def ocr_pdf_text(data: bytes, dpi: int = 300) -> tuple[str, int]:
    """Read a scanned PDF by rasterising each page and running OCR on it.

    For the ~100 attachments in this library that are page images, this is the
    difference between a paper that can be found and one that cannot. It is not
    a substitute for the publisher's text: OCR guesses characters, and it guesses
    worst at exactly what gets asked of this library -- numerals, subscripts,
    superscripts, Greek. Measured once against a known passage (Lin & Rye 2006,
    abstract, checked word for word against Europe PMC) it was perfect on prose,
    which says nothing about a table of rate constants.

    So everything written from this path is marked, in the front matter and in
    the body, and the marking is the point. An unmarked OCR extract is
    indistinguishable later from the words off the page, and the whole value of
    text/ is that it is not a paraphrase.
    """
    import pymupdf
    try:
        from rapidocr_onnxruntime import RapidOCR
    except ImportError as exc:  # a clear message beats a traceback in a refresh
        raise RuntimeError(
            "OCR needs rapidocr-onnxruntime; run with "
            "'uv run --with rapidocr-onnxruntime --script mirror.py --ocr'"
        ) from exc

    reader = RapidOCR()
    chunks, chars = [], 0
    with pymupdf.open(stream=data, filetype="pdf") as doc:
        for n, page in enumerate(doc, 1):
            png = page.get_pixmap(dpi=dpi).tobytes("png")
            result, _ = reader(png)
            text = clean_page_text("\n".join(line[1] for line in (result or [])))
            chars += len(text.strip())
            if text.strip():
                chunks.append(f"<!-- p. {n} -->\n\n{text.strip()}")
    return "\n\n".join(chunks), chars


# Control characters that survive extraction from some PDFs and carry no
# information in a text extract. A single NUL is enough to make GNU grep treat
# the whole file as binary: it then reports NO MATCH, silently, with exit 1 --
# not "Binary file matches", and no warning. `grep -rl text/` is the command the
# library's own CLAUDE.md prescribes for subject search, so 33 papers were
# answering a confident zero while sitting in library.bib and index.md, marked as
# having extracted text. Tab and newline are kept; everything else in C0 goes.
CONTROL_CHARS = re.compile(r"[\x00-\x08\x0b-\x0c\x0e-\x1f\x7f]")


def strip_control(text: str) -> str:
    """Normalize line endings, then remove control characters.

    Carriage returns are NORMALIZED rather than deleted, because they are line
    endings and deleting one joins two lines into a word-collision. The first
    version of this stripped C0 "keeping tab and newline" and quietly kept CR
    too, which is neither: 820k of them survived, embedded in the text rather
    than at the ends of lines, in files whose other lines end in a bare \n. An
    anchored search then fails on them -- `grep 'reactor$'` does not match a line
    ending "reactor\r" -- which is the same silent-zero family as the NUL, just
    narrower.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return CONTROL_CHARS.sub("", text)


# Greek letters that Cadmus / Dartmouth Journal Services typesetting encodes in
# a Symbol font whose ToUnicode CMap lands outside Greek. PyMuPDF returns the
# raw code (\x01, \x02 ...), `strip_control` deletes it as noise, and the
# sentence closes up around the hole: `text/Bellais2006Aslfm.md` read "ligated
# the -carboxylate of D-Asp to the -amino group", which is grammatical,
# quotable, and has deleted the answer. `ocr: false`, no marker anywhere.
# `library` found it on 2026-12-17 while answering a chemistry question.
#
# **The remap is keyed on what PDFTOTEXT gives, not on the raw code, and that
# is not a detail.** Measured across this library's cached PDFs, the PyMuPDF
# code is font-specific: \x01 stands for a space, a degree sign, U+2423,
# U+2424, LATIN SMALL LETTER SHARP S and more, in different files. There is no
# deterministic table from the raw code, so a page carrying one is re-read with
# pdftotext, whose ToUnicode-based output IS consistent.
#
# Each of the four below is corroborated by evidence the codepoint itself does
# not supply -- the word that follows it, across every affected PDF:
#   U+2423 -> alpha    helix x21, atoms x6, carboxyl x5, subunits x3
#   U+2424 -> beta     hairpin x7, lactam x4, aspartyl x3, sheet x2
#   U+2425 -> gamma    phosphate x14, carbon x2, imino x1
#   U+2440 -> epsilon  amino x5
# U+242C, U+242E, U+243A and U+243E also occur and are NOT mapped: their
# following words ("and", "mol", "from") identify nothing, and a guess here
# writes a wrong letter into the one artifact that outlives the PDF.
SYMBOL_GREEK = {"␣": "α", "␤": "β",
                "␥": "γ", "⑀": "ε"}
# Control Pictures + OCR blocks: where this family of broken CMaps lands.
SYMBOL_SUSPECT = re.compile(r"[␀-⑟]")
# How much of a page PyMuPDF has to have failed on before its reading of that
# page is worth throwing away for pdftotext's -- the second of the only two
# reasons to adopt the re-read, the first being that it recovered a letter.
#
# **The threshold sits in an empty band, which is the only kind worth
# having.** Measured 2026-12-21 over 864 symbol pages in 383 cached PDFs, the
# 771 that recover nothing fall into two populations with nothing between
# them. Where the encoding is sound and a few glyphs are Symbol-font, the
# share tops out at 0.047 and the two readers return comparable pages
# (`10.1007_s41101-017-0018-2` p11: 699 words against 716). Where the encoding
# is BROKEN the share starts at 0.692 and PyMuPDF returns a fraction of the
# page (`Allington2001New` p1: 207 words against 582, because the page's
# spaces are control characters too). Nothing at all between 0.047 and 0.692.
#
# The tempting second signal is the ratio of the two word counts, and it does
# NOT separate them: `Allington2001New` p7 is 344/295 = 1.17 and an ordinary
# prose page reaches 1.08. One measured test in a wide gap beats two that
# overlap.
SYMBOL_PAGE_UNREADABLE = 0.25


def unmapped_share(text: str) -> float:
    """The share of a page's visible characters that PyMuPDF could not map.

    Control characters counted against everything visible, control characters
    included, so the value is bounded by 1 and reads as a fraction of the
    page. Whitespace is excluded from both halves because a page's share of
    spaces says nothing about its encoding -- but a control character that
    Python calls whitespace (VT, FF) is still counted as unmapped, since it
    arrived in place of a glyph.
    """
    ctrl = len(CONTROL_CHARS.findall(text))
    readable = sum(1 for c in text
                   if not c.isspace() and not CONTROL_CHARS.match(c))
    return ctrl / (ctrl + readable) if ctrl + readable else 0.0


def recover_symbol_text(text: str) -> tuple[str, int, list[str]]:
    """Map a Symbol-font page's codepoints back to Greek.

    Returns (text, letters recovered, codepoints left unidentified).

    Only the four corroborated letters are substituted. What is left over is
    REPORTED rather than deleted or guessed, because the whole defect being
    fixed here is a loss that left no trace.
    """
    recovered = 0
    for bad, good in SYMBOL_GREEK.items():
        n = text.count(bad)
        if n:
            text = text.replace(bad, good)
            recovered += n
    left = sorted({f"U+{ord(c):04X}" for c in SYMBOL_SUSPECT.findall(text)})
    return text, recovered, left


# SYMBOL-FONT TRANSLITERATION, which is the OPPOSITE failure to the one above
# and needs the opposite remedy. There, a glyph the extractor could not map
# was deleted and left a hole a reader might notice. Here nothing is missing:
# the publisher stored the Symbol font's slots as the Latin characters that
# share them, so every extraction route -- PyMuPDF and pdftotext alike, byte
# for byte -- reads `DGapp` for ΔGapp and `¼` for `=`. The result is an
# English sentence with a wrong equation in it, `ocr: false`, no gap, and
# nothing anywhere saying so. `library` found it on 2026-12-18 in two Nature
# papers; measured over this library it is 559 extracts, 19% of them.
#
# **Nothing is repaired, and that is deliberate.** The table is font-specific
# exactly as the raw codes above are: measured here, `Þ` is a close bracket in
# `Hessa2005Recognition` and `≠` in `Aharoni1997Detection`, and `¼` is a real
# one-quarter in `Bailey1967Crystal`'s anisotropic temperature factor. Nor is
# there a second reader to arbitrate -- pdftotext returns the same bytes, which
# is why the garbled-layer detector cannot see this class at all. A
# substitution would write a guess into the artifact that outlives the PDF. The
# flag sends the reader to the page; it does not claim to know what the page
# says.
SYMBOL_LOOKALIKE = re.compile("[\u00bc\u00fe\u00f0\u00de]")   # ¼ þ ð Þ
# A capital delta that arrived as a Latin D: ΔGapp -> DGapp. Its false
# positives are the stereochemistry prefixes -- `D-Glu` loses its hyphen to the
# line-join in `clean_page_text` and becomes `DGlu` -- and they are excluded on
# evidence from the file rather than by a list of residue names: if the extract
# writes `D-<suffix>` anywhere, the joined spelling is that word. Measured, that
# one test removes every one of them (`DGlu`, `DSer`, `DGlucopyranoside`,
# `DCarboxypeptidase`) and keeps every `DGapp`.
SYMBOL_DELTA_TOKEN = re.compile(r"(?<!&)\bD([GHSCV][a-z]{2,})\b")
# Four or more ffi ligatures in a row: a square-root vinculum, never a word.
SYMBOL_LIGATURE = re.compile("\ufb03{4,}")

# A DIACRITIC THAT BECAME A CHARACTER OF ITS OWN, which is a third hazard and
# deliberately NOT a fourth route of the flag below. `library` asked for it as
# its own flag on 2026-12-21 and the reasoning is theirs: what this damages is
# an author's NAME, so the remedy a reader needs is not "render the equation"
# but "do not trust this spelling, and do not expect a search for the right
# one to find it". `Pinto2019Structural` reads `Br€ugger`, `Kr€ausslich`,
# `No€el` and `Sch€atzle` for Brügger, Kräusslich, Noël and Schätzle.
#
# The cost is not cosmetic. `citemap.py` resolves a deposited reference to one
# of our citation keys by matching SURNAMES, so `Kr€oger` never matches
# Kröger, and a grep of `text/` for the correctly spelled name returns a
# confident zero -- which is this repo's oldest failure shape, in the one
# place a reader is least likely to suspect it.
#
# **The gate is the glyph next to a letter, and it is measured.** Across the
# 2,929 extracts in the live library `€` adjacent to a letter appears in 94 of
# them, and the followers are overwhelmingly the vowel of a European surname:
# `€o` 120, `€u` 83, `€a` 70. A bare `€` with a space around it -- a real
# currency amount, or the set-membership sign some extracts use it for -- is
# 46 further files and is NOT matched. Adjacency is the whole test.
#
# **Nothing is substituted here either**, for the usual reason: the glyph
# sits BEFORE its letter in `Br€ugger` and AFTER it in `Ru€egg`, so even this
# one publisher does not place it consistently, and a repair would have to
# guess which letter each mark belongs to.
DETACHED_ACCENT = re.compile(r"(?:\w*\u20ac\w+|\w+\u20ac\w*)")
ACCENT_GLYPH = re.compile(r"\u20ac(?=[^\W\d_])|(?<=[^\W\d_])\u20ac")


def detached_accents(body: str) -> str:
    """Evidence that this extract writes accents as separate characters.

    Returns what was found, or "" for nothing found. A pure function of the
    BODY, the same property `symbol_font_suspect` has and for the same
    reason: an extract already on disk can be judged without bytes this
    library mostly no longer holds.
    """
    hits = ACCENT_GLYPH.findall(body)
    if not hits:
        return ""
    tokens = sorted({m.group(0) for m in DETACHED_ACCENT.finditer(body)})
    shown = ", ".join(tokens[:3])
    return (f"{len(hits)} detached diacritic(s)"
            + (f" ({shown})" if shown else ""))


def detached_accent_banner(key: str, accents: str, pdf: str,
                           where: str) -> str:
    """The warning above an extract whose accents came adrift.

    Its own banner rather than a clause of `symbol_font_banner`, because the
    instruction a reader needs is different. There the advice is to render
    the page before quoting an equation; here the characters are a name, the
    page will render it correctly, and the thing to know is that the SPELLING
    in this file is wrong and that searching the file for the right spelling
    will quietly fail.
    """
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    return (
        "> **Accented letters in this file are split in two.** This paper's "
        "typesetting emits a diacritic as a character of its own beside the "
        "letter it belongs to, so Brügger arrives as `Br€ugger` and Noël as "
        "`No€el`. **Nothing is missing and nothing reads as broken** — the "
        "name is all there, in the wrong order, one character too long. Two "
        "consequences: a name copied out of this file is MISSPELLED, and a "
        "search of this file for the correctly spelled name returns nothing "
        "rather than a match, so a reference list, an author search and "
        "`citemap.py`'s surname matching can all come back confidently "
        f"empty. Read the name off the page with {page} before citing it. "
        f"Found: {accents}."
    )


# **The fourth body-flag family, and the only one whose damage is invisible by
# construction.** `library` found it on 2026-12-22 while reading papers. A
# second symbol-font encoding puts math operators on ordinary ASCII slots:
#
#     <  ->  ,      >  ->  .      =  ->  5
#     +-  ->  6     x  ->  3      +  ->  1
#
# so `P > 0.5` extracts as `P . 0.5` and `rho = 0.8` as `r 5 0.8`. Every
# substituted character is a COMMON, VALID token in the position it lands in,
# which is what separates this from the `1/4` family: `DGapp 1/4 2RTlnKapp`
# looks broken on sight and sends a reader to the page, while `P . 0.5` reads
# as a finished sentence. No probe for unusual glyphs can ever fire on it --
# every route in `symbol_font_suspect` keys on a character that is not
# ordinary ASCII, so all three are blind to this family BY CONSTRUCTION.
#
# The Greek falls the same way and is equally invisible: Symbol font maps
# `r` to rho and `l` to lambda, so `0.7 < rho < 0.8` arrives as `0.7 , r , 0.8`
# with nothing deleted and nothing to notice.
OP_WORD = re.compile(r"[A-Za-z]{3,}")
OP_NUM = re.compile(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])")
OP_INT = re.compile(r"(?<![\w.\-])(\d{1,4})(?![\w.])")
OPERATOR_ROUTES = {
    # x as 3 in scientific notation: "1.19 3 104" is 1.19 x 10^4.
    "x-for-times": re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s+3\s+10\d+(?![\w.])"),
    # = as 5 after a single-letter variable: "T 5 298", "k 5 0".
    "=-for-5": re.compile(r"(?<![\w.])[A-Za-z]\s+5\s+[-\d(]"),
    # +- as 6 between two numbers: "32.7 6 1.4 mM".
    "+--for-6": re.compile(r"(?<![\w.])\d+(?:\.\d+)?\s+6\s+\d+(?:\.\d+)?(?![\w.])"),
    # the P-value form, which `library` calls nearly unambiguous and is:
    # "P , 0.05" for P < 0.05, "P . 0.5" for P > 0.5.
    "<>-for-,.": re.compile(r"\bP\s+[,.]\s+0?\.?\d"),
}
OPERATOR_PROSE = 0.6
OPERATOR_MIN_HITS = 2


def prose_share(body: str, i: int, j: int, half: int = 70) -> float:
    """How much of the window around a match is words rather than bare numbers.

    **This gate is the whole feature, and without it three of the four routes
    are unusable.** Measured over the live library, `+--for-6` ungated fires
    2,534 times in 528 files and roughly one in twelve is real: the rest are
    extracted figure axes (`0 2 4 6 6 10 12`), table rows, and a journal's own
    PII string letterspaced into digits. Gated at 0.6 it reads as real on every
    sample drawn from it. Same insight as `recut_columns`'s PROSE_LINE_CHARS --
    judge prose only, because a table is a different kind of text and counting
    it put that gate's false-positive rate at 40%.
    """
    w = body[max(0, i - half):min(len(body), j + half)]
    nw, nn = len(OP_WORD.findall(w)), len(OP_NUM.findall(w))
    return nw / (nw + nn) if (nw + nn) else 0.0


def axis_run(body: str, i: int, j: int, half: int = 40) -> bool:
    """True if the match sits inside a monotone run of four or more integers.

    The residue the prose gate cannot reach: an axis strip or a label row that
    happens to sit beside a sentence, so the window is wordy enough to pass.
    `4 6 8 10 12 4 6 8 10 x y FIG. 3` in `Ren2013Climbing` and
    `P8 7 6 5 4 3 2 P1` in `Yarus2011Meaning` were the two that survived 0.6,
    and both are arithmetic sequences, which no quantity in a sentence is.
    """
    v = [int(x) for x in OP_INT.findall(body[max(0, i - half):min(len(body), j + half)])]
    for d in range(len(v)):
        for step in (1, -1):
            run = 1
            for k in range(d + 1, len(v)):
                if (v[k] > v[k - 1]) == (step > 0) and v[k] != v[k - 1]:
                    run += 1
                else:
                    break
            if run >= 4:
                return True
    return False


def ascii_operator_suspect(body: str) -> str:
    """Evidence that this extract writes math operators as ordinary ASCII.

    Returns what was found, or "" for nothing found. A pure function of the
    BODY -- the property `symbol_font_suspect` and `detached_accents` both
    have, and for the same reason: an extract already on disk can be judged
    without bytes this library mostly no longer holds, so whatever is found
    here can be swept into the extracts a refresh will never revisit.

    **Two or more gated hits, because one is a coin flip.** Measured on the
    live library at the 0.6 gate: files with a single surviving hit are about
    half real, files with two or more read as real on every sample drawn.
    145 extracts clear the bar, 94 of which carry no `symbol_font:` line at
    all and so currently declare themselves clean.

    **The threshold is NOT in a measured gap, and this docstring will not
    pretend otherwise.** `COLUMN_INTERLEAVE_RATE` and `SYMBOL_PAGE_UNREADABLE`
    both sit in empty bands, which is what makes them defensible. Prose-ness
    is a continuum -- text runs smoothly from pure table to pure sentence --
    so there is no band to sit in, and 0.6 rests on a hand-checked sample
    instead. That is weaker evidence and the number should be re-measured, not
    trusted, by anyone who changes a route.
    """
    found: list[str] = []
    total = 0
    for name, rx in OPERATOR_ROUTES.items():
        n = sum(1 for m in rx.finditer(body)
                if prose_share(body, m.start(), m.end()) >= OPERATOR_PROSE
                and not axis_run(body, m.start(), m.end()))
        if n:
            found.append(f"{n} {name}")
            total += n
    if total < OPERATOR_MIN_HITS:
        return ""
    # The same sentence `symbol_font:` carries, for the same reason: every
    # route here keys on a SHAPE in prose, so an operator inside a table or a
    # figure caption is invisible to all four and the number is a floor.
    return "; ".join(found) + "; a floor, not a tally"


def ascii_operator_banner(key: str, suspect: str, pdf: str, where: str) -> str:
    """The warning above an extract whose operators arrived as ASCII.

    Its own banner rather than a clause of `symbol_font_banner`, and
    `library` asked for it that way before it was built -- the same argument
    that gave `accents:` its own key. There the remedy is "render the
    equation"; here the sentence is already grammatical and the thing a
    reader needs to know is that a comparison may be REVERSED and a
    magnitude may be WRONG, with nothing in the text to show it.

    **No mapping is offered, only evidence.** This repo has refused a
    substitution table four times now and for the same measured reason every
    time: the same glyph means different things in different files, and in
    `Gangupomu2010All` four different things inside one expression. A reader
    who learns `3` is a multiplication sign here and applies it to the next
    paper turns a real 3 into an operator.
    """
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    return (
        "> **Math operators in this file arrived as ordinary ASCII, and the "
        "result still reads as English.** This paper's typesetting puts "
        "operators on the character slots of punctuation and digits, so "
        "`P > 0.5` becomes `P . 0.5`, `rho = 0.8` becomes `r 5 0.8`, "
        "`100 +- 25 nm` becomes `100 6 25 nm` and `50 A x 72 A` becomes "
        "`50 A 3 72 A`. **Nothing looks broken**, which is what makes this "
        "worse than a garbled glyph: a comparison can be silently reversed, "
        "an uncertainty can vanish, and a factor of ten can read as a digit. "
        "Greek set in the same font arrives as a Latin letter, so `rho` is "
        "`r` and `lambda` is `l`. **Do not quote a number, an inequality or "
        "a unit from this file without reading it off the page** with "
        f"{page}. No mapping is implied: the same character means different "
        "things in different papers, so what is listed is evidence, not a "
        f"substitution table. Found: {suspect}."
    )


def symbol_font_suspect(body: str) -> str:
    """Evidence that this extract's characters stand for other characters.

    Returns what was found, or "" for nothing found.

    **A pure function of the body**, which is the property that matters most:
    it needs no PDF, so an extract already on disk can be judged without bytes
    that in this library are usually gone. `symbols:` is the other kind -- it
    reports what the extraction RUN could not map, which only the run knows.

    The three routes are reported SEPARATELY rather than collapsed into one
    verdict. A flag resting on a single `DHvap` is weaker evidence than one
    resting on 33 look-alikes, and a reader who cannot see which fired cannot
    tell those apart.
    """
    look = SYMBOL_LOOKALIKE.findall(body)
    deltas = []
    for suffix in sorted(set(SYMBOL_DELTA_TOKEN.findall(body))):
        if re.search(r"\bD-" + re.escape(suffix) + r"\b", body, re.I):
            continue
        deltas.append("D" + suffix)
    runs = len(SYMBOL_LIGATURE.findall(body))
    found = []
    if look:
        found.append(f"{len(look)} look-alike(s) ({' '.join(sorted(set(look)))})")
    if deltas:
        found.append(f"{len(deltas)} D-for-delta token(s) "
                     f"({', '.join(deltas[:4])})")
    if runs:
        found.append(f"{runs} ligature run(s)")
    # **A FLOOR, AND THE LINE HAS TO SAY SO.** `library` filed this on
    # 2026-12-21 against `Pinto2019Structural`, whose whole evidence line read
    # `1 D-for-delta token(s) (DGlucopyranoside)` over a file that also writes
    # `a` for every α (11 of them), `q` for θ, `4` for Φ and `b` for β -- and
    # whose one reported token is a stereochemistry D at that, the exclusion
    # above having missed it because the file spells the sugar `D-glucosid`
    # elsewhere and never `D-Glucopyranoside`. Every route here keys on a
    # character that is not ordinary ASCII, so a Greek letter transliterated
    # to a Latin one is invisible to all three BY CONSTRUCTION, exactly as the
    # character-class gates are blind to interleaved columns. The count is
    # what three probes saw; it is never the extent of the damage, and a bare
    # number invites the opposite reading.
    return "; ".join(found) + ("; a floor, not a tally" if found else "")


def symbol_font_banner(key: str, suspect: str, pdf: str, where: str) -> str:
    """The warning that goes above the body of a suspect extract.

    Its own function because `text_document` is not the only thing that writes
    it: `symbolsweep.py` puts it into extracts that already exist, which no
    refresh will ever revisit. Two copies of one sentence is how a swept file
    and a freshly written one come to disagree about what the warning says.
    """
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    return (
        "> **Characters in this file may stand for symbols rather than for "
        "themselves.** This paper's typesetting keeps Greek letters and "
        "operators in a Symbol font, and every extraction route reads the "
        "Latin characters sharing those slots — so an operator, a bracket "
        "or a Δ can arrive as `¼`, `þ`, `ð`, `Þ` or a capital `D`. "
        "**Nothing is missing and nothing reads as broken**: a mangled "
        "equation looks like a valid one. What each character stands for "
        "varies by font, so nothing here is substituted and no mapping is "
        "implied. **Do not quote an equation, an inequality, a sign or a "
        f"Greek letter out of this file** — render the page with {page} "
        f"and read it there. Found: {suspect}. **That is what three probes "
        "could see, not the extent of it**: each keys on a character that is "
        "not ordinary ASCII, so an α arriving as `a`, a θ as `q` or a Φ as "
        "`4` is invisible to every one of them."
    )


def dropped_banner(key: str, dropped: int, pdf: str, where: str) -> str:
    """The warning above an extract that lost characters it could not read.

    The third hazard of this family and the quietest. The look-alike case
    puts a wrong character on the page, the interleave case puts the right
    characters in the wrong order; here the character is simply gone and the
    sentence closes up over it. `library` found the shape that costs most on
    2026-12-21: `Pinto2019Structural` renders `average tilt angles of 18° ±
    5°` and extracts `average tilt angles of 18 ± 5 ,` -- a value that has
    lost its unit, reads as English, and quotes cleanly as a different
    quantity.

    The count is EXACT and needs no probe, which is what makes this flag
    unlike `symbol_font:` above. The run held the characters before it
    deleted them. Nothing in the body can be recovered afterwards, which is
    also why an extract written before 0.61.0 can never grow this line
    without the PDF.
    """
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    chars = "character" if dropped == 1 else "characters"
    return (
        f"> **{dropped} {chars} in this file could not be read and were "
        "removed.** This paper's text layer carries glyphs in a font no "
        "reader here could map, and an unmappable character is deleted "
        "rather than guessed at. **Nothing marks where they were**, and the "
        "sentence closes up over the hole: the expensive case is a value "
        "that loses its unit — a degree sign, an exponent, a Greek "
        "subscript — and goes on reading as a plain number. **Check every "
        "number, unit, sign and Greek letter you take from this file "
        f"against the rendered page** with {page}."
    )


def rotation_banner(key: str, likely: list, pdf: str, where: str) -> str:
    """The warning above an extract holding a page that reads as rotated.

    **It is addressed to a SEARCHER, not to someone about to quote.** A
    rotated page reads `HOLXP-RXUQDORI7KHRUHWLFDO` -- nobody mistakes that
    for a sentence, so this is not the `symbol_font:` hazard of a
    finished-looking line carrying a different number. The cost is that the
    page is INVISIBLE: a search of this file for a word printed on it
    returns a confident zero, the same failure as `immunode®ciency` and
    `reﬁned`. A banner telling the reader not to quote it would be
    solving a problem nobody has.

    It names the pages because a searcher needs to know where to render --
    `library`'s ask, 2026-12-23, and the same reason `pages_absent:` carries
    numbers rather than a count.
    """
    if not likely:
        return ""
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    one = len(likely) == 1
    return (
        f"> **{'Page' if one else 'Pages'} "
        f"{', '.join(str(n) for n in likely)}: the letters are shifted.** "
        f"Every letter on {'it' if one else 'them'} appears rotated by a "
        f"constant, so the words are present as characters and absent as "
        f"words. **A search of this file for something printed "
        f"{'there' if one else 'on those pages'} returns nothing, and that "
        f"nothing is not evidence.** The rest of this extract is "
        f"unaffected. Render {'it' if one else 'them'} with {page}.\n")


def absent_pages_banner(key: str, absent: dict, pdf: str, where: str) -> str:
    """The warning above an extract that is missing whole pages.

    Two causes earn it and they need different sentences. A **discarded**
    page had a text layer this run could not read, so text that exists in the
    PDF is not in this file -- a loss. An **image-only** page never had text
    to extract, so nothing was lost in extraction, but what the page SHOWS is
    unreachable by any search of this file.

    The second is the one that cost something real. `library` searched every
    character of all 29 pages of `Fu2018Structure` for `696` and correctly
    found none; page 11 assigns R696 as an HSQC cross-peak, and only
    rendering it shows that. **A correct exhaustive search returned a wrong
    negative**, which is this repo's oldest failure shape -- a probe that
    cannot fail -- arriving where the missing data is not text at all.

    A genuinely blank page gets no banner. Nothing is there and nothing is
    to be done, and a warning that fires when nothing is wrong is the
    minted-key alarm again.
    """
    def runs(ns):
        return ", ".join(str(n) for n in ns)
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    said = []
    if absent.get("dropped"):
        d = absent["dropped"]
        said.append(
            f"> **{'Page' if len(d) == 1 else 'Pages'} {runs(d)}: text was "
            f"DISCARDED.** The text layer there was unreadable — mostly "
            f"non-alphanumeric characters — and the second reader could not "
            f"recover it either, so the page is absent from the body below. "
            f"**Text that exists in the PDF is not in this file.** Render it "
            f"with {page}.")
    if absent.get("image-only"):
        o = absent["image-only"]
        said.append(
            f"> **{'Page' if len(o) == 1 else 'Pages'} {runs(o)}: image-only, "
            f"no text layer.** Nothing was lost in extraction — there is no "
            f"text on {'it' if len(o) == 1 else 'them'} to extract — but "
            f"**whatever {'it shows' if len(o) == 1 else 'they show'} cannot "
            f"be found by searching this file**, and a search that comes back "
            f"empty has not ruled it out. A figure can carry a residue "
            f"number, a value or a label that appears nowhere else in the "
            f"paper. Render {'it' if len(o) == 1 else 'them'} with {page}.")
    return "\n>\n".join(said)


def splice_banner(key: str, spliced: int, pdf: str, where: str) -> str:
    """The warning above an extract with a page still read out of column order.

    Separate from `symbol_font_banner` because it is a different hazard with a
    different remedy: there the characters are wrong and the page must be
    rendered; here the characters are right, every individual word is
    quotable, and what cannot be trusted is any sequence of them that crosses
    a line break.
    """
    page = (f"`get_pdf.py {key}`" if pdf != "local"
            else f"`get_pdf.py {key}`, on {where}")
    pages = "page" if spliced == 1 else "pages"
    return (
        f"> **{spliced} {pages} of this file interleave two typeset columns.** "
        "PyMuPDF emitted their lines in neither column's order and this run "
        "could not re-cut them, so a sentence can break off mid-word and "
        "resume in the other column. **Nothing is missing and nothing reads "
        "as broken**: the result is grammatical English that no page actually "
        "says. Single words are sound and the page markers are sound; **do "
        "not quote a phrase, a sentence or a reference list entry from this "
        f"file** without reading the page with {page} first."
    )


def clean_page_text(text: str) -> str:
    text = strip_control(text)
    # join words broken across a line by hyphenation: "cataly-\nsis" -> "catalysis"
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    # a single newline inside a paragraph is a column-wrap artifact, not a break
    text = re.sub(r"(?<![.:;!?])\n(?![\n•\-\d])", " ", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text


def text_document(doc: dict, key: str, body: str, pages: int, chars: int,
                  ocr: bool = False, attachment: str = "", pdf: str = "zotero",
                  symbols: str = "", columns: tuple[int, int] = (0, 0),
                  dropped: int = 0, absent: dict | None = None,
                  rotation: dict | None = None) -> str:
    ids = doc.get("identifiers") or {}
    authors = "; ".join(
        f"{(p.get('last_name') or '').strip()}, {(p.get('first_name') or '').strip()}".strip(", ")
        for p in (doc.get("authors") or [])
    )

    def esc(v):
        return json.dumps(str(v), ensure_ascii=False) if v not in (None, "") else '""'

    front = [
        "---",
        f"citekey: {key}",
        f"title: {esc(doc.get('title'))}",
        f"authors: {esc(authors)}",
        f"year: {doc.get('year', '')}",
        f"source: {esc(doc.get('source'))}",
        f"doi: {esc(ids.get('doi'))}",
        f"pages: {pages}",
        f"characters: {chars}",
        f"ocr: {'true' if ocr else 'false'}",
        # Which ATTACHMENT produced this, not just which record. Without it an
        # extract cannot say whether it belongs under the stem it sits at, and
        # on 2026-10-03 two of them sat under the wrong one with nothing in the
        # file to show it.
        f"attachment: {attachment or ''}",
        # WHERE THE BYTES ARE, which from 2026-12-01 is a real question rather
        # than always the same answer. `zotero` means any machine can fetch the
        # PDF; `local` means it is on the one machine that digested it and
        # nowhere else, because Zotero's storage will not hold ten thousand
        # papers. An extract written before this field existed has no line here
        # and reads as `zotero`, which is what it was.
        f"pdf: {pdf}",
        f"record_id: {doc.get('id', '')}",
    ]
    # ONLY when something could not be identified. Absent means NOT ASSESSED --
    # never "nothing was lost" -- because every extract written before
    # 2026-12-17 lacks the line and some of them ARE lossy. A flag that is
    # present only on bad news cannot make a false claim about the silent
    # majority, which an always-written `symbols: ok` would.
    #
    # Both halves are dropped for an OCR extract, because neither describes
    # the body that shipped: `--ocr` throws the text layer away and rasterises
    # the page, so a count of what the text layer lost is a statement about
    # characters no reader of this file can find. Same reasoning as the
    # `symbol_font:` exclusion below, applied to the flag it was not applied
    # to in 0.58.0.
    if ocr:
        symbols, dropped = "", 0
    if symbols:
        front.append(f"symbols: {symbols}")
    # THE OTHER symbol flag, and a separate key on purpose. `symbols:` above is
    # what the extraction RUN could not map; this is what is visibly wrong with
    # the BODY, and the two have different futures as well as different
    # evidence -- a re-extraction under a newer version can clear `symbols:`,
    # and nothing will ever clear this one, because the publisher's bytes are
    # what they are. One key would make those indistinguishable.
    #
    # Not computed for an OCR extract. A look-alike character means something
    # else there -- a misread glyph, not a font encoding -- and the banner
    # below would then assert a cause its test did not check, which is the
    # failure this repo keeps finding in its own messages. Measured, no OCR
    # extract in the library trips it anyway; the exclusion is about what the
    # flag would MEAN, not about volume.
    suspect = "" if ocr else symbol_font_suspect(body)
    if suspect:
        front.append(f"symbol_font: {suspect}")
    # THE THIRD BODY FLAG, and a separate key for the same reason the second
    # one was: `symbol_font:` is a character standing for another character,
    # this is a character standing BESIDE the one it belongs to, and what
    # they damage is different -- an equation there, a name here. Excluded
    # for an OCR extract on the same grounds as `symbol_font:`: a stray `€`
    # in a scan is a misread glyph, not a font emitting its accents loose,
    # and the banner would then name a cause its test had not checked.
    # Measured, the OCR extracts that carry one read `SCI€NCE` and `RXR€SSICN`.
    accents = "" if ocr else detached_accents(body)
    if accents:
        front.append(f"accents: {accents}")
    # THE FOURTH, and the one the other three are blind to. `symbol_font:` is
    # a character standing for another character and can be SEEN; this is a
    # character standing for another character that is valid ASCII in the slot
    # it lands in, so the sentence stays grammatical and no odd-glyph route
    # fires. A separate key rather than a fifth `symbol_font:` route for the
    # reason `accents:` got one: that flag is a pure function of the body and
    # 559 extracts were swept under its current definition on 2026-12-18, so
    # widening it would leave those 559 under-reporting against everything
    # written afterwards. A new key starts clean and has nothing to be
    # inconsistent with.
    #
    # **And the two families COEXIST, which `library` established before this
    # shipped.** `Yoo2008Does` already carries `symbol_font: 10 look-alike(s)
    # (1/4)` while the `>`, `x`, `+` and lambda substitutions in the very same
    # sentences go uncounted. So "has this extract been swept?" is NOT a safe
    # skip condition for whatever sweep runs next: 53 of the 145 extracts this
    # flag fires on already carry a `symbol_font:` line.
    #
    # Excluded for an OCR extract on the same grounds as the two above: in a
    # scan a stray `5` is a misread glyph, not a font on an ASCII slot, and
    # the banner would then assert a cause its test had not checked.
    operators = "" if ocr else ascii_operator_suspect(body)
    if operators:
        front.append(f"operators: {operators}")
    # READING ORDER, and both halves are written. The repaired count is here
    # because a re-cut page's text differs from what every earlier version of
    # this tool wrote for the same bytes, and the extract is the only place
    # that can say which it is. The unrepaired count is here because an
    # interleaved page reads as prose and cannot be quoted. Absent means NOT
    # ASSESSED, exactly as for `symbols:` -- every extract written before
    # 0.60.0 lacks the line and some of them ARE interleaved.
    recut, spliced = columns
    if recut or spliced:
        said = []
        if recut:
            said.append(f"{recut} page(s) re-cut into column order")
        if spliced:
            said.append(f"{spliced} page(s) read out of column order and NOT "
                        "repaired")
        front.append(f"columns: {'; '.join(said)}")
    # THE PAGES THAT ARE NOT HERE, by cause and BY NUMBER. A gap in the page
    # markers is the only other trace, and it cannot say which of three very
    # different things happened. Numbers rather than a count, because a bare
    # count sends the reader to the PDF to work out which page -- the rule
    # this repo already wrote for `zotero_source`'s minted keys and then
    # broke again for `reletter`'s refusals.
    #
    # Not written for an OCR extract: `--ocr` rasterises every page, so a
    # page that had no text layer has text here and the classification
    # describes a body that did not ship. Absent means NOT ASSESSED, never
    # "no page is missing" -- the 2,960 extracts written before 0.71.0 have
    # no line and 59 of them ARE missing pages.
    # THE ROTATION AUDIT RECORD. Written only on bad news, so absent means
    # NOT ASSESSED and never "no page is rotated". Suppressed for an OCR
    # extract for the same reason the others are: `--ocr` throws the text
    # layer away, so a verdict about that layer describes a body that did
    # not ship.
    rot = {} if ocr else (rotation or {})
    if rot.get("kept"):
        said = [f"kept {', '.join(str(n) for n in rot['kept'])}"]
        if rot.get("likely"):
            said.append(f"likely {', '.join(str(n) for n in rot['likely'])}")
        front.append("rotation: " + "; ".join(said))
    absent = {} if ocr else (absent or {})
    if any(absent.get(k) for k in ("dropped", "image-only", "blank")):
        front.append("pages_absent: " + "; ".join(
            f"{kind} {', '.join(str(n) for n in absent[kind])}"
            for kind in ("dropped", "image-only", "blank") if absent.get(kind)))
    front += [
        "---",
        "",
        f"# {doc.get('title') or key}",
        "",
    ]
    # The local variant below SUPERSEDES this one rather than stacking with it.
    # Both banners are about the same hazard and the local one states it in the
    # stronger form; printing both would put "verify against the rendered page"
    # directly above "you cannot verify this here", which is the kind of
    # self-contradiction a reader resolves by trusting whichever they read first.
    if ocr and pdf != "local":
        front += [
            "> **Read by OCR, not extracted.** This attachment is page images, so "
            "every character here was guessed by a machine. Prose comes out well; "
            "numerals, subscripts, superscripts and Greek do not, and those are "
            f"usually what is being asked for. **Verify any quotation, and every "
            f"number, against the rendered page — `get_pdf.py {key}` — before it "
            "goes anywhere.**",
            "",
        ]
    # **The closing line is conditional because it is an instruction, and the
    # instruction is not executable everywhere.** It tells the reader to check
    # the rendered page before quoting an equation or a table. For a paper kept
    # locally that is true on one machine and false on the others, and a
    # sentence printed into a file that travels has to be true wherever the file
    # lands. This is the sixth entry in this repo's standing-sentence family and
    # the first caught before it shipped rather than after.
    # Resolved at WRITE time, which is the only time it is knowable: the
    # extract travels to machines that cannot answer this question, and the
    # machine that synthesized the row is by construction the one holding the
    # bytes.
    host = host_name()
    where = f"`{host}`" if host != "unknown" else "the machine that filed it"
    if pdf == "local":
        if ocr:
            # `library` asked for this case by name. Its own rules say an OCR'd
            # scan is a finding aid and never a source, that tables and figures
            # are read off the page, and that a scan's printed page range is
            # checked before anything else. On a machine without the bytes all
            # three are unexecutable -- so saying "verify before quoting" here
            # would be asking for something that cannot be done. "You cannot
            # verify this here" is a different instruction and the necessary one.
            front += [
                f"> **Read by OCR, and this paper's PDF is held only on {where}.** "
                "Every character here was guessed by a machine, and on any other "
                "machine there is no rendered page to check it against. **Do not "
                "quote from this file, and do not read a number, a table or a "
                f"figure out of it, from anywhere but {where}.** Zotero holds the "
                "record for this paper, not the file.",
                "",
            ]
        else:
            front += [
                f"> **This paper's PDF is held only on {where}**, not in Zotero — "
                "the record is there, the file is not. Equations and table "
                "structure do not survive extraction, so checking them against "
                f"the page is still the rule, and it can only be done on {where}: "
                f"`get_pdf.py {key}` works there and reports where to ask "
                "elsewhere.",
                "",
            ]
    # Stacks with the `pdf: local` banner above and cannot stack with either
    # OCR banner, because `suspect` is empty whenever `ocr` is set. It defers
    # to the same `where`, for the same reason the local banner exists: an
    # instruction printed into a file that travels has to be executable
    # wherever the file lands.
    if suspect:
        front += [symbol_font_banner(key, suspect, pdf, where), ""]
    # Stacks with `symbol_font:` rather than replacing it, because the two
    # families genuinely coexist in one file and they damage different things:
    # there an equation that LOOKS broken, here a sentence that does not. A
    # reader who meets only one of them has been told half the truth about the
    # numbers in front of them.
    if operators:
        front += [ascii_operator_banner(key, operators, pdf, where), ""]
    # Only the UNREPAIRED count earns a banner. A re-cut page reads correctly
    # and warning about it would train the reader to ignore the line on the
    # pages where it means something -- which is the minted-key alarm's
    # mistake, and the reason this is a count and not a flag.
    if spliced:
        front += [splice_banner(key, spliced, pdf, where), ""]
    # And the third of the family. It stacks with both of the above because
    # the three are different hazards with different remedies and a reader
    # who meets only one of them has been told two thirds of the truth --
    # unlike the OCR pair, where one banner states the other's case in the
    # stronger form. `symbols:` carried no banner at all until 0.61.0, which
    # left the quietest of the three hazards as a front-matter line a reader
    # scrolls past; a deleted degree sign is not milder than a wrong
    # character, it is only harder to see.
    if dropped:
        front += [dropped_banner(key, dropped, pdf, where), ""]
    # Stacks with the rest, and only the two causes that need a person. A
    # blank page is recorded above and warned about nowhere.
    if absent.get("dropped") or absent.get("image-only"):
        front += [absent_pages_banner(key, absent, pdf, where), ""]
    # Only the `likely` subset earns a banner. Every firing is in the
    # `rotation:` line above; below the ratio the base rate is ~100% false
    # and a banner there would be the minted-key alarm.
    if rot.get("likely"):
        front += [rotation_banner(key, rot["likely"], pdf, where), ""]
    if accents:
        front += [detached_accent_banner(key, accents, pdf, where), ""]
    check = ("check the PDF itself before quoting either" if pdf != "local"
             else f"check the PDF itself before quoting either, on {where}")
    front += [
        f"*Cite as `{key}`; page markers below are the PDF's own "
        f"pagination. Equations and table structure do not survive extraction — "
        f"{check}.*",
        "",
    ]
    return "\n".join(front) + body + "\n"


# The two forms the generated closing line has taken. `split_generated` is the
# inverse of `text_document`, and an inverse has to know every form its forward
# direction ever emitted -- the oldest surviving extract in Cameron's library,
# `Piepenbrink2009Methods-2`, still carries the 2025 wording and CRLF endings.
CITE_LINE_PREFIXES = ("*Cite as ", "*Extracted text. Cite as ")


def rewrite_extract(raw: str, generated: str, body: str) -> str:
    """Put an extract back together after a sweep has changed either half.

    **`split_generated` is not a partition, and `generated + body` is one byte
    short on every extract in the library.** It splits on lines and joins with
    newlines, so the separator between the closing line and the body belongs
    to neither half and is dropped. Measured over the live mirror, that
    shortfall is exactly one byte on all 2,948.

    `recompose.py` wrote `stamp(generated) + new_body` from 0.64.0 and the
    missing newline welded the page-1 marker onto the end of the closing
    sentence -- `...before quoting either.*<!-- p. 1 -->` -- in **1,743 live
    extracts**, which is every file it touched and no file it did not. The
    marker then falls on the generated side of the next split, so the body it
    produces is missing the marker the extractor put there.

    It survived a careful verification because that verification counted the
    characters the sweep was ABOUT: 1,730 bodies changed, none shrank,
    ligatures 166,049 to 4,427. None of those numbers can see a boundary move.
    Same shape as 0.64.0's residue audit, which accounted for 100% of the
    remaining ligatures while the damage sat in what the pass had ADDED --
    **an audit that is exhaustive in one dimension reads as conclusive in all
    of them.**

    The separator is recovered from `raw` rather than assumed to be a newline,
    because `split_generated` has a fallback branch that loses nothing, and a
    reassembler that guesses would corrupt exactly the files that branch is
    for. Nothing here is allowed to re-derive what the original already says.
    """
    old_generated, old_body = split_generated(raw)
    cut = len(raw) - len(old_body) if old_body else len(raw)
    return generated + raw[len(old_generated):cut] + body


def stamp_repaired(generated: str, did: list[str]) -> str:
    """Record in the front matter that the body was repaired after extraction.

    A body that no longer matches what the extractor produced has to say so:
    the extract's entire standing is that it is verbatim, and nothing else in
    the file would tell a reader otherwise.

    **It MERGES into an existing `repaired:` line rather than adding a second
    one**, and that is why this lives here instead of in the sweep that needs
    it. `recompose.py` owned a private copy, which was right while it was the
    only script that rewrote a body. `respace.py` is the second, and 94 of the
    209 extracts it changes already carry 0.64.x's line -- so the private copy
    would have written a duplicate key into every one of them, leaving the
    front matter saying two different things under one name and a reader no
    way to tell which was the later claim.

    Each sweep's clause carries its own version, because the point of the line
    is that a reader can tell which rules produced the file in front of them,
    and two sweeps are two sets of rules.
    """
    clause = f"{', '.join(did)} (offprint {__version__})"
    lines = generated.splitlines(keepends=True)
    at = [n for n, ln in enumerate(lines) if ln.startswith("repaired:")]
    if at:
        # Collapsed rather than appended to, because two already exist:
        # `Fan2021Molecular` and `Lequieu2019Cpn` carry a 0.64.0 line and a
        # 0.65.0 line, from the two sweeps that each owned a private copy of
        # this function. One key, one line, however many sweeps.
        clauses = [lines[n][len("repaired:"):].strip() for n in at] + [clause]
        out = [ln for n, ln in enumerate(lines) if n not in set(at[1:])]
        out[at[0]] = "repaired: " + "; ".join(clauses) + "\n"
        return "".join(out)
    out, done = [], False
    for n, ln in enumerate(lines):
        if not done and n and ln.strip() == "---":
            out.append(f"repaired: {clause}\n")
            done = True
        out.append(ln)
    return "".join(out) if done else generated


def split_generated(raw: str) -> tuple[str, str]:
    """An extract split into what this tool GENERATED and what it EXTRACTED.

    The boundary matters because the two have completely different standing.
    The body is the durable artifact -- verbatim text from a PDF that is now
    deleted, which `findings/` quotes verify against and `citations/` maps page
    markers out of. The preamble is front matter, a heading, an optional banner
    and one closing sentence, all of them regenerated from the record and the
    tool's current wording.

    **A change to the preamble is not a change to the paper**, and conflating
    the two is what froze 2,857 extracts naming a retired backend: the wording
    moved in 0.52.0, and nothing rewrites an extract whose attachment has not
    changed. It is also why `citemap.extract_sha` hashes what this returns as
    the body and not simply "everything after the front matter" -- that older
    reading put the closing sentence inside the hash, so correcting boilerplate
    would have marked all 2,697 page maps stale for a line no page map depends
    on.

    **The fallback is the pre-0.54.0 definition, byte for byte**, for a file
    with no closing line at all. Returning `("", raw)` was the first instinct
    and was wrong: it would have thrown away the front-matter exemption this
    function is also responsible for, so a title corrected in Zotero would
    start moving the hash of exactly those files. Degrading to the older rule
    cannot hide anything that rule did not already hide, and keeps the two
    promises independent. No extract in the live library takes this path --
    all 2,857 carry one of the two closing forms -- which is precisely why it
    needed to be chosen on reasoning rather than on evidence.
    """
    lines = raw.split("\n")
    start = 0
    if lines and lines[0].strip() == "---":
        for j in range(1, min(len(lines), 80)):
            if lines[j].strip() == "---":
                start = j + 1
                break
    for k in range(start, min(len(lines), start + 40)):
        if lines[k].startswith(CITE_LINE_PREFIXES):
            end = k + 1
            if end < len(lines) and lines[end].strip() == "":
                end += 1
            return "\n".join(lines[:end]), "\n".join(lines[end:])
    if raw.startswith("---"):
        parts = raw.split("---", 2)
        if len(parts) == 3:
            return "---" + parts[1] + "---", parts[2]
    return "", raw


def write_extraction_report(rows: list, out: Path, extracted: int) -> None:
    empty = [r for r in rows if r["status"] == "no-text"]
    failed = [r for r in rows if r["status"] == "failed"]
    ocred = [r for r in rows if r["status"] == "ocr"]
    garbled = [r for r in rows if r["status"] == "garbled"]
    ctrl = [r for r in rows if r["status"] == "control-chars"]
    notpdf = [r for r in rows if r["status"] == "not-pdf"]
    lines = [
        "# Extraction report",
        "",
        f"- extracted this run: {extracted}",
        f"- no text layer (probably scans): {len(empty)}",
        f"- read by OCR: {len(ocred)}",
        f"- garbled text layer, pages repaired or dropped: {len(garbled)}",
        f"- control characters stripped: {len(ctrl)}",
        f"- not a PDF, nothing to extract: {len(notpdf)}",
        f"- failed outright: {len(failed)}",
        "",
        "Anything under 'No extractable text' is invisible to any text search of",
        "this folder. The attachment exists; its text does not.",
        "",
        "Anything under 'Not a PDF' was examined and discarded: the bytes carry no",
        "PDF header, so there was nothing to extract. Some of these are correct --",
        "a figure, a structure file, a video attached to a paper. Any of them that",
        "is the record's ONLY attachment is a paper with no extract, and the line",
        "says what the bytes actually looked like so the two can be told apart.",
        "",
        "Anything under 'Read by OCR' is searchable but was never typeset as text:",
        "a machine guessed every character. Those extracts carry ocr: true and a",
        "banner. Verify quotations and all numbers against the rendered page.",
        "",
        "Anything under 'Control characters stripped' held bytes a PDF had no",
        "business putting in text. They were removed; the entry is here because",
        "the PDF produced them and another one probably will.",
        "",
        "That heading used to say these files would answer every search with a",
        "silent zero. **Measured 2026-10-02, that is not true of this library.**",
        "GNU grep treats a file as binary on a NUL or an encoding error, and of",
        "2,740 extracts 1,087 carry C0 control characters and NOT ONE carries a",
        "NUL -- `grep -rl` finds them. The mechanism is real and the test for it",
        "uses a NUL; the claim that it applied to these files was never checked",
        "against them. Stripping them is a text-quality fix, not a findability",
        "one.",
        "",
        "Anything under 'Garbled text layer' had pages the PDF library read as",
        "punctuation soup. Those pages were re-read with pdftotext, or left out of",
        "the extract where that failed too; a missing page marker means the latter.",
        "",
    ]
    for label, rows_ in (("No extractable text", empty), ("Read by OCR", ocred),
                         ("Garbled text layer", garbled),
                         ("Control characters stripped", ctrl),
                         ("Not a PDF", notpdf), ("Failed", failed)):
        if not rows_:
            continue
        lines += [f"## {label}", ""]
        for r in sorted(rows_, key=lambda r: r["key"]):
            detail = f" — {r['detail']}" if r.get("detail") else ""
            lines.append(f"- `{r['key']}` · {r.get('title', '')[:80]}{detail}")
        lines.append("")
    (out / "extraction-report.md").write_text("\n".join(lines), encoding="utf-8")




def store_stems(store: Path) -> dict:
    """`stem -> path` from one listing of the local store.

    Same stem convention as `<out>/pdf/` -- `<citekey>` and `<citekey>-N` --
    because the store IS an archive, just one that sits outside the synced
    folder and is never emptied by a refresh. One listing rather than a probe
    per record: the question here is "what is on this disk", and at ten
    thousand papers that is the difference between a sweep and a stall.
    """
    idx: dict = {}
    if not store.is_dir():
        return idx
    for path in sorted(store.iterdir()):
        if not path.is_file() or not path.stat().st_size:
            continue
        stem = path.name[:len(path.name) - len(path.suffix)] if path.suffix else path.name
        idx.setdefault(stem, path)
    return idx


def promote_pending(store: Path, keymap: dict, dry_run: bool = False) -> tuple:
    """Rename each pending digest to the citation key the refresh just minted.

    A paper digested since the last refresh is parked under its namespaced
    record id, because at drop time it had no key and `assign_citekeys` is the
    only thing allowed to give it one. This runs after the keys are assigned and
    before the store is read, which is the one moment both facts are in hand.

    A pending file whose record is not in this run's document listing is LEFT
    where it is and reported. That is the empty-listing reasoning applied to a
    rename: the file is somebody's only copy of a paper, and "the account did
    not mention this record" is a sentence a broken run says too.

    `dry_run` reports what it would name and renames nothing. The refresh's dry
    run promises that nothing is written -- "no keys saved, no bib, no extracts"
    -- and a rename of somebody's only copy of a paper is emphatically a write,
    even though it is one this function would be happy to repeat later.
    """
    pending = store / ".pending"
    promoted, problems = [], []
    if not pending.is_dir():
        return promoted, problems
    for path in sorted(pending.iterdir()):
        if not path.is_file():
            continue
        stem = path.name[:len(path.name) - len(path.suffix)] if path.suffix else path.name
        record = stem.replace("_", ":", 1)
        key = keymap.get(record)
        if not key:
            problems.append(f"{path.name}: no citation key for record {record} "
                            "in this run -- left pending")
            continue
        target = store / f"{key}{path.suffix}"
        if target.exists():
            # Never write over a paper already in the store. Two files claiming
            # one stem is the pairings problem in another costume, and the
            # resolution is a person's, not a rename's.
            problems.append(f"{path.name}: {target.name} is already in the "
                            "store -- left pending, resolve by hand")
            continue
        if not dry_run:
            path.rename(target)
        promoted.append(key)
    if not dry_run and not any(pending.iterdir()):
        pending.rmdir()
    return promoted, problems


def store_attachments(docs: list, files_by_doc: dict, keymap: dict,
                      backend: str, store: Path) -> tuple:
    """Attachment rows for papers whose PDF this machine holds and Zotero does not.

    These are **synthesized**, and that is the design rather than a shortcut.
    The alternative was a second extraction pass beside `harvest_attachments`,
    which would have meant a second copy of the no-text guard, the OCR
    preservation, the garble repair and the stale-rules check -- the four
    things in this file that exist because each of them was once got wrong. A
    row shaped like the ones the account returns runs through the one pipeline
    that already has them, and a paper kept locally is then extracted under
    exactly the rules a paper in Zotero is.

    Only records with NO attachment in the account get a row. A record that has
    both is Zotero's to answer for: the account's copy is the one every machine
    can reach, so it stays the extract's source and the store copy is a local
    convenience `get_pdf.py` may serve.

    The id is `store-<record id>`, which qualifies to `zotero:store-<key>`.
    Two deliberate choices there, both of which were nearly got wrong.

    **It stays inside the `zotero:` namespace** rather than minting a `local:`
    one, because a locally held PDF is not a second backend -- it is the same
    Zotero record with its bytes somewhere else. A second namespace would also
    have put these entries permanently out of reach of `--prune-state`, whose
    stale set is `local_id(k, backend)`-filtered: an entry no sweep can see is
    an entry that accumulates forever once a store file is deleted. Inside the
    namespace, a row that stops being synthesized stops being listed, and the
    existing prune reaches it the same day. `library` named that open end.

    **`store-`, not `local-`,** because `local_id()` already means "the id
    local to this backend" and a `local-` attachment id would have read as a
    tautology one letter away from a different sense of the same word. Also
    `library`'s catch.
    """
    rows: dict = {}
    paths: dict = {}
    idx = store_stems(store)
    if not idx:
        return rows, paths
    for doc in docs:
        doc_id = doc.get("id")
        if files_by_doc.get(doc_id):
            continue
        key = keymap.get(qualify(doc_id, backend))
        if not key:
            continue
        found = []
        for n in range(1, 50):
            stem = key if n == 1 else f"{key}-{n}"
            path = idx.get(stem)
            if not path:
                break
            found.append(path)
        if not found:
            continue
        rows[doc_id] = []
        for n, path in enumerate(found):
            fid = f"store-{doc_id}" if n == 0 else f"store-{doc_id}-{n + 1}"
            paths[fid] = path
            rows[doc_id].append({
                "id": fid,
                "filehash": file_md5(path),
                "file_name": path.name,
                "mime_type": "application/pdf" if path.suffix.lower() == ".pdf"
                             else "application/octet-stream",
            })
    return rows, paths


def file_md5(path: Path) -> str:
    """The store file's hash, which is what makes a local extract idempotent.

    `harvest_attachments` skips an attachment whose `filehash` matches the one
    in state, and that is the whole reason a refresh over 2,700 papers costs
    seconds rather than hours. A local row has no server-side hash to quote, so
    it quotes the bytes themselves -- and a replaced file in the store is then
    re-extracted for the same reason a replaced attachment is.
    """
    h = hashlib.md5()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def store_fetch(inner, paths: dict):
    """`fetch` for a run whose attachments may be local or remote.

    `paths` maps each synthesized attachment id to the file behind it, built
    by `store_attachments` in the same pass that made the rows.

    Composed rather than branched at the call site: `harvest_attachments` takes
    exactly one `fetch`, deliberately, so that it cannot reach a backend its
    caller did not name. A dispatcher keeps that property -- the local arm reads
    a file this machine owns and the remote arm is whatever was passed in -- and
    leaves the harvest loop with no idea that either exists.
    """
    def fetch(file_id: str) -> bytes:
        path = paths.get(file_id)
        if path is not None:
            return Path(path).read_bytes()
        if str(file_id).startswith("store-"):
            # A synthesized id with no path behind it means the row and the
            # index disagree, which must not become a network call against an
            # id the account has never heard of.
            raise RuntimeError(
                f"{file_id}: a locally held attachment has no file behind it. "
                "The store listing and the attachment rows were built from the "
                "same pass, so this means the file was removed mid-run.")
        return inner(file_id)
    return fetch


def harvest_attachments(fetch, files_by_doc: dict, keymap: dict,
                        docs_by_id: dict, out: Path, state: dict, mode: str,
                        backend: str, state_path: Path | None = None,
                        ocr: bool = False, backfill: bool = False,
                        reassess: bool = False) -> tuple:
    """Download each attachment, extract its text, and (by default) discard it.

    `fetch(file_id) -> bytes` is the whole backend interface: it is the only
    part of this function that knows which service it is talking to, and it is
    required rather than defaulted, so a caller cannot reach a backend it did
    not name.

    `backfill` is for getting the PDFs themselves onto disk, which a plain
    `--attachments keep` does NOT do on a library that is already mirrored. The
    skip below fires for every attachment whose extract exists and whose
    filehash is unchanged, and it `continue`s before any download -- so a keep
    run over a finished mirror downloads nothing and archives nothing. Verified
    against the stub: 0 downloads, 0 files written.

    That is correct for a refresh and wrong for an evacuation. With `backfill`,
    a skipped attachment still has its file fetched if it is not already on
    disk, and nothing else about it changes: no extraction, no state write, no
    report row. Resumable by construction, since a file already present is not
    fetched again.
    """
    text_dir = out / "text"
    text_dir.mkdir(parents=True, exist_ok=True)
    pdf_dir = out / "pdf"
    if mode == "keep":
        pdf_dir.mkdir(parents=True, exist_ok=True)
    known, migrated = qualify_map(state.get("files", {}))
    state["files"] = known
    if migrated:
        # Not cosmetic: an unqualified file id from a second backend would collide
        # here and skip an extraction as "already done".
        note(f"  namespaced {migrated} attachment ids as {LEGACY_BACKEND}:<id>")
    kept = stale_rules = kept_ocr = 0
    qual = lambda raw: qualify(raw, backend)
    fetched = skipped = failed = reused = unresolved = archived = 0
    withheld = 0
    removed = load_removed(out)
    unarchived: list = []
    report: list = []
    state_path = state_path or mirror_state_dir(out) / "state.json"

    total = sum(len(v) for v in files_by_doc.values())
    seen = 0
    try:
        for doc_id, files in files_by_doc.items():
            # keymap is keyed by NAMESPACED id and persists between runs; the maps
            # built from this run's API response are keyed by bare id and do not.
            # This is the one place the two meet, and getting it wrong here skips
            # every attachment without raising anything.
            key = keymap.get(qual(doc_id))
            doc = docs_by_id.get(doc_id)
            if not key or not doc:
                unresolved += 1
                continue
            for i, f in enumerate(files):
                seen += 1
                stem = key if i == 0 else f"{key}-{i+1}"
                is_pdf = "pdf" in (f.get("mime_type") or "").lower()
                text_target = text_dir / f"{stem}.md"
                prior = known.get(qual(f["id"]), {})
                # What counts as DONE is the stored status, not the presence of
                # a text file. Those came apart on 2026-10-02: 2,732 attachments
                # were recorded `failed` (pymupdf missing), and because
                # `text/<key>.md` still existed from the previous backend and the
                # filehash matched, the next run read every one as "unchanged"
                # and skipped it. A failed extraction became indistinguishable
                # from a finished one, and the re-extraction silently did
                # nothing -- reported, by luck, only because two other
                # attachments failed outright and tripped the status.
                #
                # A `failed` entry is unfinished work, not a result. An unknown
                # or missing status is not a result either, so both fall through
                # and are re-examined; the cost of re-extracting is one local
                # file read, and the cost of skipping wrongly is a paper with no
                # extract that nothing will ever look at again.
                prior_status = prior.get("status")
                done_before = prior_status in DONE_STATUSES
                if ocr and prior_status == "no-text":
                    # **A status is the verdict of the reader that produced
                    # it.** `no-text` means the plain reader found nothing, and
                    # `--ocr` is a different and stronger reader whose entire
                    # purpose is to re-read exactly those attachments. Treating
                    # the weaker reader's verdict as final made the flag a
                    # no-op: on 2026-10-02 an --ocr recovery run reported
                    # "0 extracted, 2730 unchanged" and never reached one of
                    # the 110 scans it existed to recover.
                    #
                    # `not-pdf` is deliberately NOT here. OCR does not help a
                    # video file, and retrying those every run would be motion.
                    done_before = False
                has_artifact = text_target.exists() or prior_status in ("no-text", "not-pdf")
                # **The verdict also belongs to the STEM it was written under.**
                # An attachment can keep its bytes and change its name: on
                # 2026-10-03 the refresh ordered two records' attachments
                # opposite to `.mirror/pairings.tsv`, so `Hirota2000Effect` and
                # `Hirota2000Effect-2` swapped papers. Re-running with the
                # ordering fixed would have repaired nothing, because the
                # filehash still matched and a file still existed at the new
                # target -- holding the other paper's text. Recording the stem
                # is what lets a rename read as unfinished work.
                # **No recorded stem means the stem cannot be vouched for**, and
                # that is unfinished work, not a pass. 0.25.0 let a missing
                # `stem` skip, on the reasoning that nothing should re-extract
                # for want of a field that did not exist -- and that branch is
                # exactly what stopped the repair it shipped for. The entries
                # for `Hirota2000Effect` were written by 0.24.0, which recorded
                # no stem, so the fix could not see that the wrong attachment
                # had written the file.
                #
                # The cheap alternatives do not work. A record's *current*
                # attachment count says nothing about which attachment wrote an
                # existing file: after the parked duplicate was deleted,
                # `Hirota2000Effect` had exactly one attachment and the extract
                # on disk was still the other one's.
                #
                # So this costs one full re-extraction, once, and every entry
                # written afterwards carries its stem.
                if prior.get("stem", "") != stem:
                    done_before = False
                if reassess and prior and prior.get("rules", 1) < EXTRACT_RULES:
                    done_before = False
                if (done_before and has_artifact
                        and prior.get("filehash") == f.get("filehash")):
                    skipped += 1
                    # Counted HERE, where the attachment is actually left alone,
                    # and not at the decision above. There it counted two things
                    # it did not mean: an attachment with no prior entry at all,
                    # because `prior.get("rules", 1)` returns the default for a
                    # record that was never produced under any rules; and one
                    # about to be re-extracted for some other reason. On
                    # 2026-10-04 that printed "22 extracts were produced under
                    # older extraction rules" the morning after a full
                    # `--reassess`, and the 22 were exactly the 22 attachments
                    # filed that day -- extracted fresh, under current rules, in
                    # the same run that called them old.
                    #
                    # The number now means what its sentence says: extracts left
                    # on disk from older rules that this run did not re-read.
                    if prior.get("rules", 1) < EXTRACT_RULES:
                        stale_rules += 1
                    if prior.get("status") in ("no-text", "failed", "garbled",
                                                "not-pdf"):
                        # `not-pdf` joined this list on 2026-10-01. Without it a
                        # skipped attachment is reported on the run that skipped
                        # it and never again -- which is exactly how 108 OCR rows
                        # emptied out of the report on the next refresh.
                        report.append({"key": stem, "status": prior["status"],
                                       "title": doc.get("title", ""),
                                       "detail": prior.get("detail", "")})
                    elif prior.get("status") == "ocr":
                        # Skipped because its extract exists, but it is still
                        # machine-read text, and the report is where that is
                        # said. Leaving it out emptied "Read by OCR" for all 108
                        # papers on the first refresh after the OCR run.
                        report.append({"key": stem, "status": "ocr",
                                       "title": doc.get("title", ""),
                                       "detail": f"{prior.get('chars', 0)} characters "
                                                 f"across {prior.get('pages', 0)} pages"})
                    if backfill and mode == "keep":
                        if stem in removed:
                            # Absent from pdf/ because somebody took it out, not
                            # because the evacuation has not reached it yet.
                            withheld += 1
                        elif find_archived(pdf_dir, stem, f) is None:
                            try:
                                content = fetch(f["id"])
                                archive = pdf_dir / (
                                    stem + archive_suffix(
                                        f, looks_like_pdf(content)))
                                archive.write_bytes(content)
                                archived += 1
                                progress(f"  {seen}/{total}  archiving {stem[:36]}")
                                time.sleep(0.2)
                            except Exception as exc:
                                # An attachment that cannot be archived is worth
                                # naming: this run is the evacuation, and a file
                                # missed here is a file left behind.
                                note(f"  ! could not archive {stem}: "
                                     f"{type(exc).__name__}: {exc}")
                                unarchived.append(stem)
                    continue
                progress(f"  {seen}/{total}  {stem[:44]}")
                try:
                    # An earlier run may already have pulled this PDF down. Re-use
                    # it rather than paying for the download twice.
                    local = find_archived(pdf_dir, stem, f)
                    from_disk = local is not None
                    if from_disk:
                        data = local.read_bytes()
                        reused += 1
                    else:
                        data = fetch(f["id"])

                    sniffed = looks_like_pdf(data)
                    if mode == "keep" and not from_disk:
                        if stem in removed:
                            withheld += 1
                        else:
                            (pdf_dir / (stem + archive_suffix(f, sniffed))).write_bytes(data)

                    if not sniffed:
                        # The MIME type is a hint; the bytes are the verdict.
                        # And a skip that says nothing is the defect, not the
                        # skip: six attachments were judged here and the
                        # judgement was written nowhere, so the one file whose
                        # job is to explain a missing extract did not mention
                        # them. A pass that does no work does not get to report
                        # success, and discarding an attachment is work.
                        detail = (f"{f.get('mime_type') or 'unknown type'}, "
                                  f"{len(data)} bytes beginning {data[:8]!r}; "
                                  "no PDF header, so there is nothing to extract")
                        report.append({"key": stem, "status": "not-pdf",
                                       "title": doc.get("title", ""),
                                       "detail": detail})
                        known[qual(f["id"])] = {"filehash": f.get("filehash"),
                                                   "status": "not-pdf",
                                                   "stem": stem, "rules": EXTRACT_RULES,
                                                   "detail": detail}
                        continue

                    body, pages, chars, content, page_frac, garble, symbols, \
                        columns, dropped, absent, rotation = \
                            extract_pdf_text(data)
                    from_ocr = False
                    # Thin by volume, OR text on too few of its own pages. The
                    # second catches a scan whose cover page carries the whole
                    # document's text, and -- since the fraction is measured on
                    # content -- one whose every image page carries the same
                    # stamp.
                    thin = (content < MIN_CHARS_PER_PAGE * max(pages, 1)
                            or page_frac <= MIN_PAGE_TEXT_FRACTION)
                    if thin and ocr:
                        progress(f"  {seen}/{total}  {stem[:36]} (ocr)")
                        ocr_body, ocr_chars = ocr_pdf_text(data)
                        if ocr_chars >= MIN_CHARS_PER_PAGE * max(pages, 1):
                            body, chars, content, from_ocr = (
                                ocr_body, ocr_chars, ocr_chars, True)
                    # Only VOLUME decides no-text. A document whose few pages of
                    # text are real text is not a scan, and calling it one would
                    # delete a usable extract.
                    if content < MIN_CHARS_PER_PAGE * max(pages, 1):
                        status = "no-text"
                        detail = f"{chars} characters across {pages} pages"
                        if content < chars:
                            detail += f", {content} once page-repeated lines are dropped"
                        if ocr:
                            detail += "; OCR could not read it either"
                        # NEVER delete an extract that has content because THIS
                        # run produced none. On 2026-10-02 a re-extract without
                        # --ocr read 0 characters from 108 image-only scans and
                        # unlinked all 108 OCR'd extracts -- work from a
                        # deliberate pass, gone, with nothing warning. Same
                        # family as the 0.11.0 archive erosion: a run destroying
                        # an artifact it did not create, on the assumption that
                        # its own result is the authoritative one.
                        #
                        # The state cannot help here, which is the part worth
                        # knowing: under a new backend the prior entry is keyed
                        # by a different id and knows nothing of the OCR pass.
                        # The extract itself is the only durable evidence, which
                        # is exactly why it carries `ocr: true`.
                        existing = ""
                        if text_target.exists():
                            existing = text_target.read_text(encoding="utf-8",
                                                             errors="replace")
                        if content_of_extract(existing) > content:
                            kept += 1
                            was_ocr = "ocr: true" in existing[:400]
                            status = "ocr" if was_ocr else "ok"
                            detail = (f"kept the existing extract, which has "
                                      f"{len(existing)} characters; this run read "
                                      f"{chars}" + ("" if ocr else " and was not given --ocr"))
                            if was_ocr:
                                report.append({"key": stem, "status": "ocr",
                                               "title": doc.get("title", ""),
                                               "detail": detail})
                        else:
                            report.append({"key": stem, "status": status,
                                           "title": doc.get("title", ""), "detail": detail})
                            text_target.unlink(missing_ok=True)
                    else:
                        # An OCR'd extract exists BECAUSE an earlier pass judged
                        # this text layer unusable. A later run reading that same
                        # layer is not new information -- and the no-text guard
                        # above cannot see the case, because it fires only when a
                        # run reads NOTHING. On 2026-12-21 a library-wide
                        # --reassess found a sliver in eleven image-only scans --
                        # a title line, a JSTOR stamp -- cleared the threshold by
                        # a hair, took this branch, and overwrote ten OCR'd
                        # bodies with 88-94% less text. It reported 0 failed and
                        # exited 0. Barre-Sinoussi 1983 and Popovic 1984 were two
                        # of them.
                        #
                        # Key the guard on the FLAG, never on the size. The
                        # obvious fix is a shrinkage check and it would have
                        # waved through the worst case in the set:
                        # Morel2001Proliferation GREW 85%, because what replaced
                        # its body was symbol-font gibberish. Garbage is verbose.
                        #
                        # Keep-and-report rather than refuse: in the same run
                        # Brugger2006Hiv-2 lost `ocr: true` and was genuinely
                        # better, OCR having run its words together. So a person
                        # has to look, and the escape hatch is in the message.
                        existing = ""
                        if text_target.exists():
                            existing = text_target.read_text(encoding="utf-8",
                                                             errors="replace")
                        if "ocr: true" in existing[:400] and not from_ocr:
                            kept_ocr += 1
                            status, detail = "ocr", (
                                f"kept the existing OCR'd extract "
                                f"({content_of_extract(existing)} characters of body); "
                                f"this run's plain read found {content}. An OCR'd "
                                "extract means the text layer was already judged "
                                "unusable, so reading it again is not news. If the "
                                f"new read is genuinely better, delete text/{stem}.md "
                                "and re-run.")
                            report.append({"key": stem, "status": "ocr",
                                           "title": doc.get("title", ""),
                                           "detail": detail})
                            known[qual(f["id"])] = {
                                "filehash": f.get("filehash"), "status": status,
                                "stem": stem, "rules": EXTRACT_RULES,
                                "detail": detail, "pages": pages, "chars": chars}
                            if seen % 25 == 0:
                                save_json(state_path, state)
                            if not from_disk:
                                time.sleep(0.2)
                            continue
                        status, detail = ("ocr", "read by OCR") if from_ocr else ("ok", "")
                        if garble and not from_ocr:
                            status, detail = "garbled", garble
                            report.append({"key": stem, "status": "garbled",
                                           "title": doc.get("title", ""), "detail": garble})
                        if from_ocr:
                            report.append({"key": stem, "status": "ocr",
                                           "title": doc.get("title", ""),
                                           "detail": f"{chars} characters across {pages} pages"})
                        document = text_document(doc, stem, body, pages, chars,
                                                 ocr=from_ocr,
                                                 attachment=local_id(qual(f["id"]),
                                                                     backend)
                                                 or f.get("id", ""),
                                                 # Read off the id the row was
                                                 # synthesized with, not off a
                                                 # flag threaded down from the
                                                 # caller: the one attachment
                                                 # being written is the only
                                                 # thing that knows where its
                                                 # own bytes came from, and a
                                                 # record can in principle hold
                                                 # one of each.
                                                 pdf=("local" if str(f.get("id", "")).startswith("store-")
                                                      else "zotero"),
                                                 symbols=symbols,
                                                 columns=columns,
                                                 dropped=dropped, absent=absent,
                                                 rotation=rotation)
                        # Belt and braces. clean_page_text has already stripped
                        # these per page; if any reach here, something built text
                        # by another route and the extract would be invisible to
                        # grep. Strip them and SAY so, rather than writing a file
                        # that answers every search with a confident zero.
                        safe = strip_control(document)
                        if safe != document:
                            removed = len(document) - len(safe)
                            note(f"  ! {stem}: removed {removed} control "
                                 "characters that would have hidden it from grep")
                            report.append({"key": stem, "status": "control-chars",
                                           "title": doc.get("title", ""),
                                           "detail": f"{removed} control characters "
                                                     "stripped after extraction"})
                        text_target.write_text(safe, encoding="utf-8")
                        fetched += 1
                    known[qual(f["id"])] = {"filehash": f.get("filehash"), "status": status,
                                      "stem": stem, "rules": EXTRACT_RULES,
                                      "detail": detail,
                                      "pages": pages, "chars": chars}
                    stub = pdf_dir / f"{stem}.pdf"
                    if mode == "text" and not from_disk and stub.exists():
                        # `not from_disk` is the whole fix. `text` mode writes
                        # nothing to pdf_dir -- extraction runs on bytes in
                        # memory -- so anything of substance found here was put
                        # there by a `keep` or `--backfill` run and is somebody's
                        # archive, not this run's scratch copy. What remains
                        # reachable is a zero-byte stub from a failed earlier
                        # download, which is worth clearing.
                        #
                        # The comment that used to sit here read "the text is the
                        # artifact; the backend keeps the PDF". True when written.
                        # The account it says that about expires, and `<out>/pdf/`
                        # is the answer to that -- so the line quietly ate one
                        # archived PDF for every attachment that changed.
                        stub.unlink()
                    if seen % 25 == 0:
                        save_json(state_path, state)  # so Ctrl-C keeps the progress
                    if not from_disk:
                        time.sleep(0.2)
                except Exception as exc:  # one bad file shouldn't stop the run
                    failed += 1
                    # SAY WHY. This handler discarded `exc` until 2026-10-02,
                    # and when a missing dependency made every extraction raise,
                    # the run reported "2734 failed" with no reason for any of
                    # them. A swallowed exception turns a one-line diagnosis
                    # into an investigation, and the first few are enough to
                    # recognize a systematic cause.
                    if failed <= 5:
                        note(f"  ! {stem}: {type(exc).__name__}: {exc}")
                    elif failed == 6:
                        note("  ! further failures not individually logged; "
                             "the first five above are the pattern")
                    known[qual(f["id"])] = {"filehash": f.get("filehash"), "status": "failed",
                                            "stem": stem,
                                      "detail": str(exc)[:200]}
                    report.append({"key": stem, "status": "failed",
                                   "title": doc.get("title", ""), "detail": str(exc)[:120]})
    finally:
        save_json(state_path, state)
    if mode == "text" and pdf_dir.exists() and not any(pdf_dir.iterdir()):
        pdf_dir.rmdir()
    if reused:
        note(f"  re-used {reused} PDFs already on disk (no re-download)")
    # These two are about EXTRACTION and belong to every run. They were nested
    # under the archive branch below, so `kept` -- the notice added in 0.19.0 to
    # say that an OCR'd extract had been preserved -- could only ever print
    # during a `--backfill`. It has never appeared on an ordinary refresh, which
    # is the same silence it was written to end.
    if stale_rules:
        note(f"  {stale_rules} extracts were produced under older extraction "
             f"rules (now {EXTRACT_RULES}). They are NOT re-examined by "
             "default; pass --reassess to re-read them under the current rules.")
    if kept_ocr:
        note(f"  ! {kept_ocr} OCR'd extracts were KEPT and NOT replaced: this "
             "run's plain read of those attachments produced text, but an "
             "earlier pass had already judged their text layer unusable and "
             "OCR'd them. Listed above individually. A plain read is the "
             "weaker reader; it does not get to overturn the stronger one.")
    if kept:
        note(f"  {kept} existing extracts were KEPT: this run read nothing "
             "from those attachments and an earlier pass had read something. "
             "Re-run with --ocr to refresh them.")
    if archived or unarchived:
        note(f"  archived {archived} attachment files that were already extracted")
        if withheld:
            word = "attachment" if withheld == 1 else "attachments"
            note(f"  {withheld} {word} not archived: .mirror/removed.tsv lists "
                 "them as deliberately deleted")
        if unarchived:
            note(f"  ! {len(unarchived)} could NOT be archived: "
                 + ", ".join(unarchived[:10])
                 + (" ..." if len(unarchived) > 10 else ""))
    if unresolved:
        note(f"  ! {unresolved} documents had attachments but no citation key, "
             "and were skipped")
    # The invariant, and the reason it is here. On 2026-09-24 a namespacing change
    # made every lookup on the line above miss, so every document was skipped by a
    # guard written for the rare case of one unkeyed record. The run reported
    # "0 extracted, 0 unchanged, 0 failed" against "up to 2733 attachments" and
    # still wrote **ok** to the status file. Counting to zero is not an outcome
    # this pass is allowed to report quietly: a new attachment would have gone
    # unextracted with nothing to say so.
    if total and not seen:
        raise RuntimeError(
            f"{total} attachments were listed but not one was examined: every "
            f"document id failed to resolve to a citation key ({unresolved} "
            f"unresolved). The mirror is not extracting anything -- this is a "
            f"bug in the tool, not a problem with the account."
        )
    return fetched, skipped, failed, report


# --------------------------------------------------------------------------
# run bookkeeping: one run at a time, a log, and a visible staleness signal
# --------------------------------------------------------------------------

LOCK_STALE_HOURS = 12


def host_name() -> str:
    """Stable per-machine name, safe to put in a filename."""
    raw = (os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME")
           or socket.gethostname() or "unknown")
    return re.sub(r"[^A-Za-z0-9._-]", "_", raw.split(".")[0]) or "unknown"


def _pid_alive(pid: object) -> bool:
    """True if we can tell the process is running, and when we cannot tell.

    POSIX only. On Windows os.kill() with any signal other than CTRL_C_EVENT /
    CTRL_BREAK_EVENT calls TerminateProcess -- signal 0 would kill the very run
    we are asking about -- so there we say "cannot tell" and fall back to age.
    """
    if os.name != "posix" or not isinstance(pid, int):
        return True
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # exists, just not ours to signal
    except OSError:
        return True
    return True


def acquire_lock(mirror_dir: Path) -> Path | None:
    """Refuse to start if another run on THIS machine is live.

    The lock is per-host -- ``run.lock.<host>`` -- because the mirror directory
    is a synced folder and a single shared ``run.lock`` is not a mutex there.
    Two ways it failed: one writer's delete loses to another peer's surviving
    copy, so a dead run's lock gets resurrected indefinitely; and two machines
    starting inside the propagation window never see each other's lock anyway.
    One writer per filename makes the delete stick.

    Our own host's lock is authoritative and checkable: if the process is gone
    the lock is stale whatever its age, and if it is alive we back off however
    old it is -- the first full run legitimately takes hours. Another host's
    lock is advisory: we say so and continue, since we can neither verify its
    process nor trust the sync to have converged.
    """
    lock = mirror_dir / f"run.lock.{host_name()}"
    if lock.exists():
        held = load_json(lock, {})
        age_h = (time.time() - lock.stat().st_mtime) / 3600
        if _pid_alive(held.get("pid")):
            if os.name == "posix" or age_h < LOCK_STALE_HOURS:
                note(f"Another run started {age_h:.1f} h ago on this machine "
                     f"(pid {held.get('pid', '?')}); stopping.")
                return None
            note(f"Ignoring a stale lock left {age_h:.0f} h ago.")
        else:
            note(f"Clearing a lock from pid {held.get('pid', '?')}, "
                 f"left {age_h:.1f} h ago; that process is gone.")

    for other in sorted(mirror_dir.glob("run.lock.*")):
        if other == lock:
            continue
        held = load_json(other, {})
        age_h = (time.time() - other.stat().st_mtime) / 3600
        note(f"Note: {held.get('host', other.suffix.lstrip('.'))} has a lock "
             f"{age_h:.1f} h old (pid {held.get('pid', '?')}). Advisory only -- "
             f"continuing. If that run is live, expect sync conflicts.")

    legacy = mirror_dir / "run.lock"
    if legacy.exists():
        age_h = (time.time() - legacy.stat().st_mtime) / 3600
        note(f"Removing a shared run.lock from an older version "
             f"({age_h:.0f} h old); locks are per-host now.")
        legacy.unlink(missing_ok=True)

    save_json(lock, {"pid": os.getpid(), "host": host_name(),
                     "started": datetime.now(timezone.utc).isoformat()})
    return lock


def write_log(mirror_dir: Path) -> None:
    log = mirror_dir / "mirror.log"
    try:
        if log.exists() and log.stat().st_size > 1_000_000:
            log.replace(mirror_dir / "mirror.log.1")
        stamp = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        with log.open("a", encoding="utf-8") as fh:
            fh.write(f"\n===== {stamp} =====\n")
            fh.write("\n".join(LOG) + "\n")
    except OSError:
        pass


# A rejected login and a dropped connection both end the run, and until now both
# printed the same thing. They mean opposite things: one clears by itself, the
# other never does and is the signal to migrate.
# Phrases that mean the credentials, not the connection. Several of these were
# an OAuth vocabulary until 2026-11-13 -- "refresh token rejected", "state
# mismatch", "timed out waiting for the browser redirect" -- and they went with
# the flow that produced them. A marker for a message nothing can emit is not
# harmless: it is a classifier arm that can only ever be wrong about something
# else, and it makes the list look better tested than it is.
AUTH_MARKERS = (
    "refused the key",
    "no zotero credentials",
    "needs both api_key and user_id",
    "invalid key",
    "403",
    "401",
    # An empty library from an account that is not empty means the credentials
    # are no longer seeing the account. The key still works; what it reaches is
    # gone. That is the shape a lapsed or downgraded account takes, so it routes
    # to the same advice as a rejected key rather than to "unknown".
    "no documents returned",
)
NETWORK_MARKERS = (
    "could not reach",
    "connectionerror",
    "connecttimeout",
    "readtimeout",
    "max retries",
    "name or service not known",
    "temporary failure in name resolution",
    "connection reset",
    "connection refused",
)


def classify_failure(detail: str) -> str:
    """'auth', 'network', 'interrupted' or 'other', from the message a run records.

    Order matters. "Could not reach https://api.zotero.org/keys/..." is a
    NETWORK failure that happens to name the token endpoint, and reading it as an
    authentication problem would send a person to re-authorize over a connection
    that is not there. So the network markers are tested first, and they are
    phrases about reaching a host rather than words like "token".
    """
    low = detail.lower()
    if "keyboardinterrupt" in low:
        return "interrupted"
    if any(m in low for m in NETWORK_MARKERS):
        return "network"
    if any(m in low for m in AUTH_MARKERS):
        return "auth"
    return "other"


KIND_NAMES = {
    "auth": "authentication",
    "network": "network",
    "interrupted": "interrupted",
    "other": "unknown",
}


def record_health(mirror_dir: Path, ok: bool, kind: str = "", now: str = "") -> dict:
    """Update and return the run-health record in .mirror/health.json.

    Kept out of state.json deliberately: that file's shape is a contract other
    people's tooling reads, and a counter that changes on every failed run has no
    business in it. This one is additive and nothing else depends on it.
    """
    now = now or datetime.now(timezone.utc).isoformat()
    path = mirror_dir / "health.json"
    h = load_json(path, {})
    if ok:
        h = {"consecutive_failures": 0, "last_success": now, "last_attempt": now}
    else:
        n = int(h.get("consecutive_failures", 0)) + 1
        h = {
            "consecutive_failures": n,
            # the first failure of THIS streak, so a long outage reads as one
            "failing_since": h.get("failing_since") or now,
            "last_kind": kind,
            "last_attempt": now,
            "last_success": h.get("last_success", ""),
        }
    save_json(path, h)
    return h


def retired_marker(out: Path) -> Path:
    return mirror_state_dir(out) / "retired.json"


def load_retired(out: Path) -> dict:
    """Has this mirror been declared frozen? `{}` means no."""
    return load_json(retired_marker(out), {}) or {}


def write_retired_status(out: Path, info: dict) -> None:
    """Replace mirror-status.md with a banner a frozen mirror keeps saying.

    This exists because the obvious fix does not fire. `write_status` runs only
    during a refresh, so when refreshes stop, the status file freezes too --
    still reading `**ok**` and "Everything in this folder is current as of the
    run above", for as long as anyone cares to read it. Both sentences were true
    on 2026-09-30 and neither is true now, and the library's own CLAUDE.md
    tells every session to check this file before concluding a paper is absent.

    That is the same failure as the silent `not-pdf` skip and the counter that
    said 123: a status line that cannot report the one state that matters. The
    difference is that here the line is not missing, it is confidently wrong,
    and nothing will ever rewrite it unless something writes it once on purpose.

    What stays true is said as plainly as what does not: the extracts, the
    bibliography and the annotations are a valid snapshot of the library AS OF
    the freeze. It is only currency that is gone.
    """
    when = info.get("retired_at", "")[:16].replace("T", " ")
    reason = info.get("reason") or "the backend was retired"
    lines = [
        "# Mirror status — FROZEN",
        "",
        f"- **this mirror stopped being updated on {when} UTC**",
        f"- reason: {reason}",
        f"- last successful refresh: {info.get('last_ok', 'unknown')}",
        f"- written by offprint {__version__}",
        "",
        "**Do not read this folder as current.** Nothing refreshes it. A paper",
        "added to the library after the date above does **not** appear here, and",
        "no amount of re-reading this file will say otherwise -- it no longer",
        "changes.",
        "",
        "What is still true: `library.bib`, `index.md`, `text/`, `annotations/`",
        "and `pdf/` are a valid snapshot of the library as it stood at that",
        "moment. Quoting an extract, citing a key, and reading a page marker are",
        "all as sound as they were. It is only *currency* that is gone.",
        "",
        "So: **absence here is no longer evidence of absence.** Before concluding",
        "the library does not have a paper, check the live library rather than",
        "this folder.",
        "",
    ]
    if info.get("successor"):
        lines += [f"The live library is now {info['successor']}.", ""]
    (out / "mirror-status.md").write_text("\n".join(lines), encoding="utf-8")


def failure_advice(kind: str, streak: int) -> list[str]:
    """What the reader should do about it, which is different for each kind."""
    if kind == "auth":
        return [
            "**This is an authentication failure, not a network problem.** The stored",
            "API key was not accepted. Nothing here will update until a person puts a",
            "working key in `~/.config/offprint/zotero.json` and runs",
            "`zotero_source.py --refresh` by hand.",
            "",
            "If a freshly issued key also fails, API access itself is gone. That is the",
            "signal to move the library, not something to wait out.",
        ]
    if kind == "network":
        out = ["This looks like a network failure rather than a rejected login, so it",
               "may well clear by itself."]
        if streak >= 3:
            out += ["", f"It has not cleared in {streak} consecutive attempts, though, which is",
                    "long enough to stop assuming it will."]
        return out
    if kind == "interrupted":
        return ["The run was interrupted rather than failing on its own. Nothing is",
                "wrong with the account or the connection; the refresh simply did not",
                "finish."]
    return ["The cause is not one this tool recognizes. The message above is the",
            "whole of what it knows; `.mirror/mirror.log` has the run around it."]


def write_status(out: Path, ok: bool, started: datetime, error: str = "",
                 kind: str = "", health: dict | None = None) -> None:
    """Rewritten on every attempt, success or failure.

    A failed run leaves index.md untouched, which would otherwise make a mirror
    that stopped updating three weeks ago look perfectly current.
    """
    path = out / "mirror-status.md"
    prev = {}
    if path.exists():
        m = re.search(r"last successful run: (\S+ \S+ \S+)", path.read_text(encoding="utf-8"))
        if m:
            prev["last_ok"] = m.group(1)
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    last_ok = now if ok else prev.get("last_ok", "never")
    took = (datetime.now(timezone.utc) - started).total_seconds()
    label = "ok" if ok else f"FAILED: {KIND_NAMES.get(kind, 'unknown')}"
    lines = [
        "# Mirror status",
        "",
        f"- last attempt: {now} — **{label}** ({took/60:.1f} min)",
        f"- last successful run: {last_ok}",
    ]
    streak = int((health or {}).get("consecutive_failures", 0))
    if not ok and streak:
        since = (health or {}).get("failing_since", "")
        # "failed once" and "has not worked in nine days" must not read alike
        plural = "" if streak == 1 else "s"
        line = f"- **{streak} consecutive failure{plural}**"
        if since:
            line += f", the first at {since[:16].replace('T', ' ')} UTC"
        lines.append(line)
    lines += [f"- written by offprint {__version__}", ""]
    if not ok:
        lines += [
            "The last refresh did not finish, so everything else in this folder is",
            "as of the last successful run above — treat it as possibly stale, and",
            "say so if it matters to the answer.",
            "",
        ] + failure_advice(kind, streak) + [
            "",
            "```",
            error.strip()[:800],
            "```",
            "",
            "Full history in `.mirror/mirror.log`.",
        ]
    else:
        lines += ["Everything in this folder is current as of the run above.",
                  "", "Recent run:", "", "```"] + LOG[-14:] + ["```"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------





