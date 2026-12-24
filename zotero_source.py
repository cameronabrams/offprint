#!/usr/bin/env python3
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24", "requests>=2.31"]
# ///
"""Read a Zotero library in the shape the mirror's generators already consume.

The first piece of the Zotero-backed refresh (ROADMAP item 1). It translates
Zotero items into the document dicts that `bib_entry`, `assign_citekeys`,
`write_index` and `annotation_markdown` already take, so the generators do not
change at all and the thing that changes is where documents come from.

**It can be verified before it is integrated, which is why it was built first.**
`~/Sync/library/library.bib` is a frozen, known-good rendering of the same
2,739 records produced by the previous backend's path, and `citekeys.json`
holds a verified bijection between the two backends' ids. So this module can regenerate
every entry from Zotero and diff it against that file:

    uv run --script zotero_source.py --compare

A difference is a translation defect or a real improvement, and the diff makes
you say which. That is a better check than any fixture, because the oracle was
produced by an independent path over the same library.

**Citation keys must not move.** `citekeys.json` already holds a
`zotero:<itemKey>` entry for all 2,739 keys, so `assign_citekeys` finds each key
already assigned and keeps it — which is the whole reason the ids were
namespaced on 2026-09-24 before any key was assigned from a second source. The
backend must therefore be named by the caller; `mirror.qualify` takes no
default for it, precisely so this cannot be got wrong by omission. The repo's
CLAUDE.md names this as the rule a second backend will be tempted to break.
"""

from __future__ import annotations

import argparse
import json
import re
import unicodedata
import html
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mirror import (DEFAULT_OUT, KNOWN_BACKENDS, __version__,  # noqa: E402
                             assign_citekeys,
                             bib_entry, harvest_attachments, load_json,
                             annotation_markdown, local_id, mirror_state_dir,
                             qualify, split_id,
                             require_ocr_stack,
                             pdf_store, promote_pending, store_attachments,
                             store_fetch,
                             save_json, write_bibtex, write_extraction_report,
                             write_folders, write_index, write_status)
from zotero_attach import load_pairings  # noqa: E402
from zotero import Zotero, load_zotero_credentials, parse_bib, year_of  # noqa: E402

BACKEND = "zotero"

# Zotero's itemType to the vocabulary TYPE_MAP already speaks. Anything absent
# falls through to "generic", which TYPE_MAP renders as @misc -- the same place
# an unrecognized incoming type went, so an unmapped type degrades rather than
# raising.
ITEM_TYPES = {
    "journalArticle": "journal",
    "magazineArticle": "magazine_article",
    "newspaperArticle": "newspaper_article",
    "book": "book",
    "bookSection": "book_section",
    "encyclopediaArticle": "encyclopedia_article",
    "dictionaryEntry": "encyclopedia_article",
    "conferencePaper": "conference_proceedings",
    "thesis": "thesis",
    "report": "report",
    "preprint": "working_paper",
    "manuscript": "working_paper",
    "webpage": "web_page",
    "blogPost": "web_page",
    "computerProgram": "computer_program",
    "patent": "patent",
}

# Where the venue lives depends on the type, and getting this wrong is not
# cosmetic: four entry types were silently dropping the venue until 2026-09-30,
# which left 28 references carrying volume, pages and a DOI and no journal.
VENUE_FIELDS = ("publicationTitle", "bookTitle", "proceedingsTitle",
                "encyclopediaTitle", "dictionaryTitle", "blogTitle",
                "websiteTitle", "repository")

PMID_RE = re.compile(r"\bPMID:\s*(\d+)", re.I)

# The migration parked the venue of every NON-journalArticle in `extra`, as a
# "Publication Title:" line, and reading only the typed fields missed 26 records
# entirely. The typed field still wins where it exists -- for the 28
# journalArticles it is the right answer and `extra` holds nothing.
EXTRA_VENUE_RE = re.compile(r"^[ \t]*Publication Title[ \t]*:[ \t]*(.+)$", re.M | re.I)


# Zotero's PRIMARY creator type depends on the item type, and reading only
# "author" dropped every inventor on a patent -- 11 of them across this
# library's three, including Cameron's own, which generated with no author at
# all under a citation key that says Abrams. A creator type in neither set is
# treated as an author and NAMED: an extra author is visible in the
# bibliography, a missing one is not, so the fail-visible direction is the one
# to default to.
PRIMARY_CREATORS = {"author", "inventor", "programmer", "presenter", "director",
                    "podcaster", "interviewee", "artist", "cartographer",
                    "performer", "sponsor"}
SECONDARY_CREATORS = {"editor", "seriesEditor", "translator", "contributor",
                      "bookAuthor", "reviewedAuthor", "commenter", "wordsBy",
                      "scriptwriter", "producer", "guest", "counsel",
                      "attorneyAgent", "recipient", "castMember"}


def creator_role(c: dict) -> str:
    """`primary`, `editor`, `secondary`, or `unknown` -- never silently dropped."""
    t = c.get("creatorType") or "author"
    if t in PRIMARY_CREATORS:
        return "primary"
    if t == "editor":
        return "editor"
    if t in SECONDARY_CREATORS:
        return "secondary"
    return "unknown"


def looks_like_a_person(name: str) -> str:
    """Why a single-field creator looks like a person rather than an organization.

    Reporting only. Zotero storing a name in one field is Zotero asserting the
    name is unstructured, and `{Braces}` are the faithful rendering of that --
    which is correct for `{WHO}` and wrong for `{J. B. Ames}`, where BibTeX then
    reads the whole string as a surname. Telling the two apart is a judgement
    about someone's library, so this names candidates and changes nothing.
    """
    n = (name or "").strip()
    if re.match(r"^(?:[A-Z]\.\s*)+[A-Z][a-z]", n):
        return "initials then a capitalised word"
    if n.count(" ") in (1, 2) and n.replace(" ", "").isalpha() and n.istitle():
        return "two or three capitalised words, no organization marker"
    return ""


def person(c: dict) -> dict:
    """One Zotero creator as the generators expect a person.

    Zotero stores either `firstName`/`lastName` or a single `name` for a
    corporate or single-field author. `first_author_surname` reads `last_name`
    first and falls back to `name`, so a single-field creator is carried as
    `name` rather than being split on a guess -- splitting "Research Council of
    Norway" into a first and last name is how a bibliography acquires an author
    called Norway.
    """
    if c.get("name"):
        return {"name": c["name"]}
    return {"first_name": c.get("firstName", ""), "last_name": c.get("lastName", "")}


def identifiers_of(data: dict) -> dict:
    """DOI, ISSN, ISBN and PMID, in the nested shape `bib_entry` reads.

    Zotero keeps these as separate top-level fields, which is why
    `zotero_edit.py` needs no `identifiers` merge. PMID has no field of its own
    and conventionally lives in `extra` as `PMID: 12345`, which is where
    Zotero's own translators put it.
    """
    out = {}
    for src, dst in (("DOI", "doi"), ("ISSN", "issn"), ("ISBN", "isbn")):
        if (data.get(src) or "").strip():
            out[dst] = data[src].strip()
    m = PMID_RE.search(data.get("extra") or "")
    if m:
        out["pmid"] = m.group(1)
    return out


def item_to_doc(item: dict) -> dict:
    """A Zotero item as the document dict every generator in the mirror takes.

    The `id` is the Zotero item key, bare. Stored ids are namespaced and live
    ones are not -- the mirror's second structural rule -- and this is a live
    one, so `qualify()` is applied where it is stored and not here.
    """
    data = item.get("data") or item
    creators = data.get("creators") or []
    authors = [person(c) for c in creators
               if creator_role(c) in ("primary", "unknown")]
    editors = [person(c) for c in creators if creator_role(c) == "editor"]

    venue = ""
    for field in VENUE_FIELDS:
        if (data.get(field) or "").strip():
            venue = data[field].strip()
            break
    if not venue:
        # Checked for EVERY type, not only the ones a hypothesis predicted.
        # The library session's first reading of the 54 missing venues looked
        # only here and concluded 15 were unrecoverable; its second looked only
        # at publicationTitle and concluded they were all a fix landing. Both
        # were wrong in the same way -- the answer needed every venue-bearing
        # field, and no record's venue turned out to be lost at all.
        m = EXTRA_VENUE_RE.search(data.get("extra") or "")
        if m:
            venue = m.group(1).strip()

    # A patent carries no `date`; its year is in `issueDate`. All three of this
    # library's patents read as year-less without this, which is exactly how the
    # migration checker lost them and scored 2,735 of 2,735.
    year = year_of(data.get("date") or data.get("issueDate") or "")

    doc = {
        "id": item.get("key") or data.get("key"),
        "type": ITEM_TYPES.get(data.get("itemType"), "generic"),
        "title": (data.get("title") or "").strip(),
        "authors": authors,
        "editors": editors,
        "year": int(year) if year.isdigit() else None,
        "source": venue,
        "publisher": (data.get("publisher") or "").strip(),
        "city": (data.get("place") or "").strip(),
        "volume": (data.get("volume") or "").strip(),
        "issue": (data.get("issue") or "").strip(),
        "pages": (data.get("pages") or data.get("numPages") or "").strip(),
        "abstract": (data.get("abstractNote") or "").strip(),
        "identifiers": identifiers_of(data),
        "keywords": [t.get("tag") for t in (data.get("tags") or []) if t.get("tag")],
        "institution": (data.get("university") or data.get("institution")
                        or data.get("assignee") or "").strip(),
    }
    if (data.get("url") or "").strip():
        doc["websites"] = [data["url"].strip()]
    return {k: v for k, v in doc.items() if v not in ("", [], None, {})} | {"id": doc["id"]}


def annotation_to_mirror(a: dict) -> dict:
    """One Zotero annotation in the shape `annotation_markdown` already renders.

    Zotero keeps annotations as child items of the ATTACHMENT, not of the
    record, which is why a run that only walks an item's own children sees none
    of them. The fields are `annotationType`, `annotationText` (the highlighted
    passage), `annotationComment` (what the reader wrote about it),
    `annotationPageLabel` and `annotationSortIndex`.

    **Ordering comes from `annotationSortIndex`, not from the rectangles.**
    It is `pageIndex|offset|y`, zero-padded, and already in reading order --
    whereas PDF rectangle coordinates increase *upward*, so sorting by a raw
    `y` would print every page backwards. `annotation_markdown` sorts on
    `(page, top_left.y)`, so the offset field goes in as that `y` and the
    existing sort comes out right.

    The printed page label is preferred over the index when it is a number,
    because a page label is what a reader cites; `pageIndex` is zero-based and
    counts the cover.
    """
    data = a.get("data") or a
    sort = (data.get("annotationSortIndex") or "").split("|")
    page_label = (data.get("annotationPageLabel") or "").strip()
    if page_label.isdigit():
        page = int(page_label)
    elif sort and sort[0].strip().isdigit():
        page = int(sort[0]) + 1
    else:
        page = 0
    y = int(sort[1]) if len(sort) > 1 and sort[1].strip().isdigit() else 0

    kind = data.get("annotationType") or "annotation"
    text = (data.get("annotationText") or "").strip()
    comment = (data.get("annotationComment") or "").strip()
    if kind in ("highlight", "underline"):
        kind = "highlight"
        # A highlight carrying a comment is two things, and the comment is the
        # reader's own words -- the part that cannot be recovered from the PDF.
        if comment:
            text = f"{text}\n  \n  — {comment}" if text else comment
    else:
        kind, text = "note", comment or text
    return {"type": kind, "text": text,
            "positions": [{"page": page, "top_left": {"y": y}}]}


class ZoteroSource:
    """List documents, files and annotations from a Zotero library.

    Deliberately the same four questions any backend client is asked, so the
    refresh can take another one. `fetch_file` is NOT among them: Zotero served no
    attachment bytes for a large minority of this library before 2026-10-02 and
    the local archive is the reliable source, so locating bytes belongs to
    `find_archived` and not to the backend.
    """

    def __init__(self, z: Zotero):
        self.z = z
        # Filled by `documents()`: which collections each record is in, read
        # off the records themselves. See `collections()` for why.
        self.item_collections: dict = {}

    def documents(self) -> list:
        items = [i for i in self.z.items_top()
                 if (i.get("data") or {}).get("itemType") not in ("attachment", "note")]
        self.item_collections = {
            i.get("key"): ((i.get("data") or {}).get("collections") or [])
            for i in items}
        return [item_to_doc(i) for i in items]

    def files_by_doc(self, doc_ids: list, bulk: bool = True) -> dict:
        """Every record's storage-backed attachments, grouped by record.

        **In ONE query, not one per record.** The per-record form asked
        `items/<key>/children` 2,739 times; at a round trip plus the paging
        courtesy sleep that is roughly eleven minutes, and it was the whole
        reason a refresh for two changed attachments took 13.3 minutes on
        2026-10-05. `annotations_by_doc` right below this had already learned
        the lesson -- and said so in its docstring -- a week before anything
        applied it here.

        Order is NOT taken from this query. Position decides the archive stem
        (`<key>.pdf`, then `<key>-2.pdf`) and therefore which extract is
        `text/<key>.md`, so it is a contract with files already on disk, not a
        detail. `order_by_recorded_stems` reimposes the order the mirror
        already recorded; this returns the group.

        `bulk=False` restores the per-record walk, which exists so a mismatch
        can be diagnosed against the endpoint the stems were built from rather
        than argued about.
        """
        wanted = set(doc_ids)
        out: dict = {}
        if bulk:
            try:
                rows = self.z.paged("items", quiet=True, itemType="attachment")
            except Exception as exc:
                # Loud, because the fallback costs eleven minutes. A refresh
                # that silently takes 25x longer looks like a hang.
                print(f"  ! the bulk attachment query failed ({type(exc).__name__}: "
                      f"{exc}); falling back to one request per record, which "
                      "takes minutes rather than seconds")
                return self.files_by_doc(doc_ids, bulk=False)
            for c in rows:
                d = c.get("data") or {}
                parent = d.get("parentItem")
                if parent not in wanted:
                    # A child of something that is not a mirrored record, or an
                    # attachment whose parent was deleted. Not ours.
                    continue
                if d.get("linkMode") not in ("imported_file", "imported_url"):
                    continue
                out.setdefault(parent, []).append(
                    {"id": c.get("key"), "file_name": d.get("filename") or "",
                     "mime_type": d.get("contentType") or "",
                     "filehash": d.get("md5") or ""})
            return out

        for key in doc_ids:
            kids = self.z.paged(f"items/{key}/children", quiet=True)
            files = []
            for c in kids:
                d = c.get("data") or {}
                if d.get("linkMode") not in ("imported_file", "imported_url"):
                    continue
                files.append({"id": c.get("key"), "file_name": d.get("filename") or "",
                              "mime_type": d.get("contentType") or "",
                              "filehash": d.get("md5") or ""})
            if files:
                out[key] = files
        return out

    def annotations_by_doc(self, files_by_doc: dict) -> dict:
        """Annotations for each record, in ONE query, grouped by parent.

        Zotero hangs an annotation off the attachment rather than off the
        record, so these have to be matched back through the attachment map.

        **It asks for every annotation at once rather than walking each
        attachment's children.** The first version made one request per
        attachment -- 2,745 of them -- and `items/HNH4IS55/children` answered
        **400**, taking down a run with 2,732 extractions still to do. Asking
        `itemType=annotation` once is faster by three orders of magnitude and
        has no per-attachment failure to be killed by.

        This used to say HNH4IS55 was "the `.avi` on `Shan2011How`". **That was
        an inference from the 400, and `library` showed on 2026-10-05 that the
        400 carries no such information: an attachment cannot have children, so
        every attachment key answers 400.** The repair is not a detail -- it
        makes the fix stronger. A per-attachment walk was not unlucky in
        meeting one bad file; it was asking an endpoint that cannot answer for
        anything it was given.

        One thing is then unexplained and is left that way rather than
        smoothed over: if every attachment key 400s, the walk should have died
        on the first, and the run reached HNH4IS55. Most likely HNH4IS55 simply
        was first and got recorded as the cause -- but nobody has shown that,
        HNH4IS55 is deleted, and a plausible story is what put the `.avi` in
        here in the first place.

        A failure here degrades to "no annotations" and says so. Annotations are
        the smallest thing this refresh produces -- this library has roughly two
        -- and they have no business being able to stop the extraction.
        """
        owner = {f["id"]: doc_id
                 for doc_id, files in files_by_doc.items() for f in files}
        out: dict = {}
        try:
            anns = self.z.paged("items", quiet=True, itemType="annotation")
        except Exception as exc:
            print(f"  ! annotations could not be read ({type(exc).__name__}: "
                  f"{exc}); continuing without them")
            return {}
        for a in anns:
            parent = (a.get("data") or {}).get("parentItem")
            doc_id = owner.get(parent)
            if doc_id:
                out.setdefault(doc_id, []).append(annotation_to_mirror(a))
        return out

    def collections(self) -> tuple:
        """Zotero collections as `(folders, folder_docs)`, the shape write_folders takes.

        The migration put the four imported folders inside a wrapper, so
        their names gain one level of prefix -- recorded in ROADMAP item 1 when
        the import was done, and visible here as the parent in each name.
        """
        folders, folder_docs = [], {}
        try:
            raw = self.z.paged("collections", quiet=True)
        except Exception as exc:
            print(f"  ! collections could not be read ({type(exc).__name__}: "
                  f"{exc}); continuing without them")
            return [], {}
        for c in raw:
            data = c.get("data") or {}
            key = c.get("key") or data.get("key")
            folders.append({"id": key, "name": data.get("name") or "(unnamed)"})
            folder_docs[key] = []

        if self.item_collections:
            # **Read off the records, which are already in hand.** Asking
            # `collections/<key>/items/top` per collection cost 79.7 of a
            # 203-second refresh on 2026-10-05 -- not five requests, as the
            # phase label wrongly said, but five PAGED walks over collections
            # holding most of the library. Every item already carries the
            # collections it belongs to, so this is the same answer for no
            # requests at all.
            for item_key, colls in self.item_collections.items():
                for ck in colls:
                    if ck in folder_docs:
                        folder_docs[ck].append(item_key)
            return folders, folder_docs

        # No record list was fetched (a caller using this class on its own), so
        # ask per collection as before.
        for c in raw:
            key = c.get("key") or (c.get("data") or {}).get("key")
            folder_docs[key] = [i.get("key") for i in
                                self.z.paged(f"collections/{key}/items/top", quiet=True)]
        return folders, folder_docs


ISSN_RE = re.compile(r"^\d{4}-\d{3}[\dXx]$")


def looks_like_issn(v: str) -> bool:
    return bool(ISSN_RE.match((v or "").strip()))


def looks_like_isbn(v: str) -> bool:
    bare = re.sub(r"[^0-9Xx]", "", v or "")
    return len(bare) in (10, 13)


ARXIV_RE = re.compile(r"(?:arxiv\s*:\s*)?([a-z-]+(?:\.[A-Z]{2})?/\d{7}|\d{4}\.\d{4,5})(?:v\d+)?",
                      re.I)


def norm_arxiv_all(extra: str) -> set:
    """Every arXiv id already present in `extra`, normalized."""
    return {m.group(1).lower() for m in ARXIV_RE.finditer(extra or "")}


def norm_arxiv(value: str) -> str:
    """An arXiv id without its prefix or version, for comparing forms.

    The frozen bib holds all three shapes -- `arXiv:1401.0387v1`, `1106.1296`,
    `cond-mat/0510639` -- and a containment test on the literal string matched
    none of them against what Zotero already had. 14 of 31 were skipped as
    "already present" on the strength of the word "arXiv" appearing somewhere in
    `extra`, which is not the same question.
    """
    m = ARXIV_RE.search(value or "")
    return m.group(1).lower() if m else (value or "").strip().lower()


def same_identifier(a: str, b: str) -> bool:
    """Two identifiers that differ only in punctuation or case are the same one."""
    norm = lambda v: re.sub(r"[^0-9A-Za-z]", "", v or "").upper()
    return bool(norm(a)) and norm(a) == norm(b)


ISSN_TOKEN = re.compile(r"\b\d{4}-?\d{3}[\dXx]\b")


def issn_tokens(value: str) -> set:
    """Every ISSN-shaped token in a string, normalized.

    The word boundaries matter: they are what stops an eight-digit window
    inside `1493605872292` from reading as an ISSN. A thirteen-digit run has no
    boundary in the middle of it, so a genuine junk string yields nothing and a
    real ISSN yields itself.
    """
    return {re.sub(r"[^0-9Xx]", "", t).upper() for t in ISSN_TOKEN.findall(value or "")}


def classify_isbn_value(value: str, zotero_issn: str) -> str:
    """`same`, `differs` or `junk` -- three facts behind one action.

    The frozen bib's `isbn` field often holds a PAIR with labels, as PubMed
    renders them: `1091-6490 (Electronic)\r0027-8424 (Linking)`. That is the
    journal's electronic and print ISSN, and Zotero stores one of the two --
    `Yun2008Mutation` and `Yao2015Viral` carry the identical bib value and
    Zotero kept the opposite member in each. A whole-string comparison calls
    both of those "not this record's identifier in any format", which is false,
    and it was about to be presented as a finding someone would act on.

    So the test is whether the value CONTAINS an ISSN-shaped token matching the
    record's, not whether the whole string equals it. What is left over splits
    again: a value with ISSN structure that matches nothing is a real
    disagreement about which ISSN this journal has, and a value with no ISSN
    structure at all -- `1060510618`, `3014024724` -- is the junk worth
    reporting. Same action, three different things to say.
    """
    toks = issn_tokens(value)
    if not toks:
        return "junk"
    if toks & issn_tokens(zotero_issn):
        return "same"
    return "differs"


def clean_url(value: str) -> str:
    """A single http(s) URL, or "" if the value is not one.

    `Alberty1958Application`'s `url` in the frozen bib is three URLs joined by a
    literal `\n`: a publisher link, a `papers2://` scheme, and a local Mac path
    under someone else's home directory. Offering that as a `url` put a stranger's
    filesystem into a live library.

    It does NOT take the first of several and offer that. A concatenation is a
    defect in the source and which part is canonical is a judgement about
    someone's library -- the same reason the single-field author names are
    reported rather than split. The value is refused and named, with its parts
    shown, so the decision is cheap for whoever makes it.
    """
    v = (value or "").strip()
    if not v or "\\n" in v or "\n" in v or any(c.isspace() for c in v):
        return ""
    if not re.match(r"^https?://[^\s]+$", v, re.I):
        return ""
    return v


def can_hold(data: dict, field: str) -> bool:
    """Does this item's TYPE have that field at all?

    Zotero returns every field valid for an item type, including the empty
    ones, so absence from `data` means the type has no such field -- and
    `zotero_edit.py` refuses an edit naming one, correctly. A generator that
    emits what its own consumer refuses has a missing check, not a typo: this
    one assigned a typed `ISBN` to 103 journalArticles, which have none, and the
    refusal then blocked 1,174 PMIDs queued behind it in the same file.
    """
    return field in data


def extra_with(extra: str, label: str, value: str) -> str:
    """Zotero's `extra`, with `label: value` added and whatever was there kept.

    `extra` is free text and a PATCH replaces it, so an edit that restores a
    PMID has to carry everything else the field already held. Appending blind
    would also duplicate a line on a re-run, which is why an existing label is
    matched before anything is added.
    """
    lines = [ln for ln in (extra or "").splitlines() if ln.strip()]
    if any(ln.strip().lower().startswith(f"{label.lower()}:") for ln in lines):
        return extra or ""
    return "\n".join(lines + [f"{label}: {value}"])


def rescue_identifiers(out: Path) -> int:
    """Emit a zotero_edit.py edits file restoring identifiers Zotero does not have.

    `--compare` found 1,174 PMIDs and 31 arXiv ids present in the frozen
    `library.bib` and absent from Zotero. The migration did not carry them, and
    **the frozen mirror is currently the only place they exist** -- which makes
    overwriting `library.bib` with a Zotero-backed refresh a destructive act
    until this has run.

    Two things it deliberately does not do.

    It does not restore an `isbn` that is not shaped like one. 45 of the frozen
    bib's 201 `isbn` values are ISSNs that the old import mislabeled, and copying a
    known defect into the live library because it is in a file we trust is how a
    defect becomes permanent. Those are routed to `ISSN` and reported.

    And it does not append blindly to `extra`: the field is free text, a PATCH
    replaces it, and a re-run must not double a line.

    **Population note**, because the counts here differ from a count taken off
    the bib directly: this walks every entry in the frozen bib, but the `isbn`
    branch skips any record whose Zotero item **already holds an ISBN** --
    there is nothing to restore for those. A tally of "every isbn-bearing record
    with a zotero key" is therefore larger by exactly the books Zotero already
    has right, and the difference is not a gap in what `--compare` called lost.
    """
    bib = out / "library.bib"
    keymap = load_json(mirror_state_dir(out) / "citekeys.json", {})
    by_citekey = {v: k.split(":", 1)[1] for k, v in keymap.items()
                  if k.startswith("zotero:")}
    frozen = {k: f for k, _t, f in parse_bib(bib.read_text(encoding="utf-8"))}

    api_key, user_id = load_zotero_credentials()
    z = Zotero(api_key, user_id)
    items = {i.get("key"): (i.get("data") or {}) for i in z.items_top()}

    edits: dict = {}
    counts = {"pmid": 0, "eprint": 0, "issn": 0, "isbn": 0, "doi": 0, "url": 0,
              "reclassified": 0, "already_same": 0, "issn_differs": 0,
              "discarded_junk": 0}
    skipped: list = []
    no_field: list = []
    junk: list = []
    differs: list = []
    bad_url: list = []
    for citekey, fields in sorted(frozen.items()):
        item_key = by_citekey.get(citekey)
        data = items.get(item_key or "")
        if data is None:
            skipped.append(f"{citekey}: no Zotero item")
            continue
        edit, extra = {}, data.get("extra") or ""
        want_pmid = (fields.get("pmid") or "").strip()
        if want_pmid and "pmid" not in extra.lower():
            extra = extra_with(extra, "PMID", want_pmid)
            counts["pmid"] += 1
        want_arxiv = (fields.get("eprint") or "").strip()
        if want_arxiv and norm_arxiv(want_arxiv) not in norm_arxiv_all(extra):
            extra = extra_with(extra, "arXiv", want_arxiv)
            counts["eprint"] += 1
        if extra != (data.get("extra") or ""):
            edit["extra"] = extra

        # Every typed field is checked against the item TYPE before it is
        # offered. Shape alone cannot decide where a value belongs: an
        # ISBN-shaped value on a journalArticle is a mislabel in the source,
        # exactly like the 45 ISSN-shaped `isbn` values, and the type is what
        # says so.
        for field, zfield in (("doi", "DOI"), ("issn", "ISSN"), ("url", "url")):
            want = (fields.get(field) or "").strip()
            if not want or (data.get(zfield) or "").strip():
                continue
            if not can_hold(data, zfield):
                no_field.append(f"{citekey}: {zfield} on a {data.get('itemType')}")
                continue
            if zfield == "url" and not clean_url(want):
                bad_url.append(f"{citekey}: {want[:120]!r}")
                continue
            edit[zfield] = want
            counts[field] += 1
        want_isbn = (fields.get("isbn") or "").strip()
        if want_isbn and not (data.get("ISBN") or "").strip():
            # Three outcomes that call for OPPOSITE actions, and they were one
            # message until 2026-10-02: "on a journalArticle, which holds
            # neither" was printed for 91 records whose type holds an ISSN
            # perfectly well and already has one. A reader would have concluded
            # Zotero cannot store an ISSN on a journal article.
            if looks_like_isbn(want_isbn) and can_hold(data, "ISBN"):
                edit["ISBN"] = want_isbn
                counts["isbn"] += 1
            elif (data.get("ISSN") or "").strip():
                # Two different FACTS behind one identical action, and merging
                # them was the same conflation as "holds neither" a level down.
                # Only the second says the frozen bib is carrying junk.
                verdict = classify_isbn_value(want_isbn, data["ISSN"])
                if verdict == "same":
                    counts["already_same"] += 1
                elif verdict == "differs":
                    counts["issn_differs"] += 1
                    differs.append(f"{citekey}: bib {want_isbn!r} vs Zotero ISSN "
                                   f"{data['ISSN']!r} -- both ISSN-shaped, neither matches")
                else:
                    counts["discarded_junk"] += 1
                    junk.append(f"{citekey}: bib isbn {want_isbn!r} has no ISSN "
                                f"structure at all (Zotero has {data['ISSN']!r})")
            elif can_hold(data, "ISSN") and (looks_like_issn(want_isbn)
                                             or not can_hold(data, "ISBN")):
                edit["ISSN"] = want_isbn
                counts["reclassified"] += 1
            elif not can_hold(data, "ISSN") and not can_hold(data, "ISBN"):
                no_field.append(f"{citekey}: a {data.get('itemType')} has neither "
                                f"an ISSN nor an ISBN field for {want_isbn!r}")
            else:
                skipped.append(f"{citekey}: isbn {want_isbn!r} is neither shape "
                               "and the record has no ISSN to compare it against")
        if edit:
            edits[citekey] = edit

    path = out / ".mirror" / "rescue-identifiers.json"
    path.write_text(json.dumps(edits, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"# rescue-identifiers — offprint {__version__}\n")
    if not edits:
        # Said FIRST and in these words. This list was split four times, and
        # every split was a real distinction -- but a breakdown that needs a
        # fifth axis before it stops implying a problem is a breakdown that
        # should lead with the verdict. Roughly half of what follows is not a
        # defect in anything, and the rest sits in a field that no longer feeds
        # any output, on records that already carry a correct identifier.
        print("**Nothing to send. No action is required of anyone.**")
        print("Everything the frozen library.bib held uniquely is in Zotero.")
        print("The breakdown below is for the curious, not a work list.\n")
    print(f"- records needing an edit: {len(edits)}")
    for k, v in counts.items():
        print(f"- {k}: {v}")
    print(f"- already in Zotero, same value differently formatted: "
          f"{counts['already_same']}")
    print(f"- bib and Zotero hold DIFFERENT ISSNs for the record: {len(differs)}")
    print(f"- bib value has no ISSN structure at all: {len(junk)}")
    print(f"- url refused as malformed: {len(bad_url)}")
    print(f"- not restorable because the item type has no such field: {len(no_field)}")
    print(f"- not restorable, named below: {len(skipped)}")
    print(f"\nwritten to {path}")
    print("Review it, then: uv run --script zotero_edit.py --edits "
          f"{path} --dry-run")
    for line in skipped:
        print(f"  ! {line}")
    if differs:
        print(f"\nThese {len(differs)} hold a DIFFERENT ISSN on each side, and "
              "most are not a defect: a journal has a print and an electronic "
              "ISSN, both correct, and the two sources kept different members "
              "of the pair. `Brooks2009Charmm` has 1096-987X against 0192-8651 "
              "and Crossref calls both of them the Journal of Computational "
              "Chemistry. Resolving an ISSN through Crossref's /journals is how "
              "to tell those from a real mismatch -- `Bajaj1987Tertiary` is one, "
              "BBA general against BBA Protein Structure. Nothing is sent.")
        for line in differs[:40]:
            print(f"  - {line}")
        if len(differs) > 40:
            print(f"  ... and {len(differs) - 40} more NOT SHOWN")
    if junk:
        print(f"\nThese {len(junk)} hold a digit string with no ISSN structure "
              "at all in the frozen bib's `isbn` field. They harm nothing: each "
              "record already carries a correct ISSN, and that bib field no "
              "longer feeds any output. Recorded because it says something "
              "about how the bib was built, not because anyone should act.")
        for line in junk[:40]:
            print(f"  - {line}")
        if len(junk) > 40:
            print(f"  ... and {len(junk) - 40} more NOT SHOWN")
    if bad_url:
        print(f"\nThese {len(bad_url)} urls are refused: a url must be one "
              "http(s) URL with no embedded newline. The frozen bib has records "
              "holding several joined by a literal backslash-n, including local "
              "filesystem paths from someone else's machine. Which part is "
              "canonical is a judgement, so they are named rather than split.")
        for line in bad_url:
            print(f"  - {line}")
    if no_field:
        print("\nThe item type has nowhere to put these. That is TYPE_MAP damage "
              "frozen into Zotero's item types, not a rescue gap: a journal "
              "article typed as a report cannot hold its own volume. Fixing it "
              "needs the item type changed, which zotero_edit.py refuses by "
              "design because the PATCH drops every field the new type lacks.")
        for line in no_field:
            print(f"  - {line}")
    return 0


def order_by_recorded_stems(files_by_doc: dict, keymap: dict, state: dict,
                            backend: str) -> tuple[dict, list]:
    """Reimpose the attachment order the mirror already recorded.

    Position decides the archive stem -- `<key>.pdf`, then `<key>-2.pdf` -- and
    therefore which file `text/<key>.md` is the extract OF. Those names are a
    contract: other sessions quote page numbers out of them, and
    `docs/reference.md` tells readers `-2` is a second file and not a second
    paper. So the order cannot be whatever an API happened to return this time.

    The per-record `children` walk preserved it by accident, because the same
    endpoint answered the same way twice. One bulk query does not, and rather
    than guess at Zotero's sort order and be right until the day it changes,
    this takes the order from the only authority that cannot drift: the
    `stem` each attachment was last extracted under, recorded in `state.json`
    since 0.26.0.

    An attachment with no recorded stem is new and goes last, which is exactly
    where a new attachment belongs -- first position is already spoken for by
    the file sitting in `text/<key>.md`.

    Returns `(ordered, anomalies)`. An anomaly is two attachments on one record
    claiming the same position, which cannot both be honoured; it is reported
    rather than silently broken, because the resolution is a human decision and
    `pairings.tsv` is where it gets recorded.
    """
    known = state.get("files") or {}
    ordered, anomalies = {}, []
    for doc_id, files in files_by_doc.items():
        key = keymap.get(qualify(doc_id, backend))
        if not key or len(files) < 2:
            # One attachment cannot be out of order with itself, and a record
            # with no citation key has no stems to be faithful to.
            ordered[doc_id] = files
            continue

        def recorded_index(f):
            stem = (known.get(qualify(f.get("id", ""), backend)) or {}).get("stem", "")
            if stem == key:
                return 0
            if stem.startswith(f"{key}-"):
                tail = stem[len(key) + 1:]
                if tail.isdigit() and int(tail) >= 2:
                    return int(tail) - 1
            return None

        placed = [(recorded_index(f), f) for f in files]
        seats = [n for n, _ in placed if n is not None]
        if len(seats) != len(set(seats)):
            dup = sorted({n for n in seats if seats.count(n) > 1})
            anomalies.append(f"{key}: {len(files)} attachments claim position(s) "
                             f"{[n + 1 for n in dup]} twice; order left as fetched")
            ordered[doc_id] = files
            continue
        # Known positions first, in their recorded order; new attachments after,
        # in a stable order of their own so two runs agree.
        head = [f for n, f in sorted((p for p in placed if p[0] is not None),
                                     key=lambda p: p[0])]
        tail = sorted((f for n, f in placed if n is None),
                      key=lambda f: f.get("id", ""))
        ordered[doc_id] = head + tail
    return ordered, anomalies


def order_by_pairings(citekey: str, files: list, pairings: dict) -> tuple:
    """Order one record's attachments to match a hand-decided `pairings.tsv`.

    Returns `(ordered, problems)`.

    **Two things assign a stem and only one of them was reading the decision.**
    `zotero_attach.py` consulted `.mirror/pairings.tsv` when it chose which
    attachment to fill; the refresh numbered attachments by the order Zotero's
    children endpoint happened to return, and never looked at the file at all.
    On 2026-10-03 they disagreed on two records, and because the refresh writes
    the extracts, it won: `text/Hirota2000Effect.md` came to hold the sibling
    paper under the key anyone cites. Silently, and only visible by reading
    page 1.

    A stem the file names is placed at its own index — `<key>` at 0, `<key>-N`
    at N-1 — and everything else keeps its existing relative order in the gaps.
    So a record the file does not mention is untouched, which is the case that
    must not break: every ordinary article-plus-supplement pair.

    A pairing naming an attachment this record does not have is a **problem**,
    not a silent skip. It means the file is stale against the library, and the
    whole point of it is to be the authority.
    """
    relevant = {stem: att for stem, att in pairings.items()
                if stem == citekey or (stem.startswith(citekey + "-")
                                       and stem[len(citekey) + 1:].isdigit())}
    if not relevant:
        return files, []

    by_id = {f.get("id"): f for f in files}
    slots, problems, claimed = {}, [], set()
    for stem, att in sorted(relevant.items()):
        idx = 0 if stem == citekey else int(stem[len(citekey) + 1:]) - 1
        if att not in by_id:
            problems.append(f"{stem} -> {att}: not an attachment on this record")
            continue
        if idx in slots:
            problems.append(f"{stem}: two pairings claim position {idx + 1}")
            continue
        if idx >= len(files):
            problems.append(f"{stem}: position {idx + 1} but the record has "
                            f"{len(files)} attachment(s)")
            continue
        slots[idx] = by_id[att]
        claimed.add(att)

    rest = [f for f in files if f.get("id") not in claimed]
    ordered, it = [], iter(rest)
    for i in range(len(files)):
        ordered.append(slots[i] if i in slots else next(it))
    return ordered, problems


def zotero_fetch(z: Zotero):
    """Bytes for one attachment, from Zotero, as a fallback.

    `harvest_attachments` tries `find_archived` first, so on this library every
    attachment comes off local disk and this is never called. It exists because
    a miss should be a fetch rather than a failure -- and because Zotero turned
    out to hold bytes for a large minority of attachments even before the
    upload, which is the claim this repo got wrong by reading `md5: None` as
    "no file".
    """
    def fetch(item_key: str) -> bytes:
        resp = z.session.get(f"{z.base}/items/{item_key}/file", timeout=180)
        resp.raise_for_status()
        return resp.content
    return fetch


class Phases:
    """Wall-clock per phase of a refresh, printed at the end.

    Added 2026-10-05 after predicting a full refresh would drop to "about a
    minute" and being told it was 203 seconds. The prediction was not careless
    arithmetic -- removing 2,739 requests at ~0.22s each accounts for the 595
    seconds that did disappear, almost exactly. The error was structural: **I
    estimated the part I was removing and treated everything else as zero.**

    So this measures everything else. A refresh is now fast enough that the
    next optimisation is no longer obvious from reading the code, and the thing
    that found the last one was a number from a real run.
    """

    def __init__(self):
        self.marks: list = []
        self.t0 = self.last = time.monotonic()

    def mark(self, label: str) -> None:
        now = time.monotonic()
        self.marks.append((label, now - self.last))
        self.last = now

    def report(self) -> str:
        total = time.monotonic() - self.t0
        rows = [f"    {secs:7.1f}s  {label}" for label, secs in self.marks
                if secs >= 0.05]
        return ("\n  where the time went:\n" + "\n".join(rows)
                + f"\n    {total:7.1f}s  total")


def stale_state_entries(files_by_doc: dict, state: dict, backend: str,
                        store_present: bool) -> list:
    """State entries for attachments the library no longer lists.

    **`store_present` is about WHICH MACHINE is asking, and leaving it out was
    a bug for the length of 0.53.0.** It is REQUIRED, with no default, for the
    same reason `qualify` and `assign_citekeys` lost theirs in 0.52.0: the
    useful default here is `True`, which is the pruning direction, so a caller
    who forgot it would silently rebuild the defect this parameter exists to
    stop, and one call site would be all that stood between the library and a
    laptop deleting state for every locally held paper. A parameter that must
    be named cannot be defaulted wrongly, and that is stronger than any amount
    of threading it carefully. `library` asked for this. A `store-` entry names an attachment this
    fleet holds on one machine's disk, and `store_attachments` synthesizes a row
    for it only where that disk is. So on every machine except the one holding
    the store, no row is synthesized, the entry is absent from `listed`, and
    every locally held paper in the library gets reported as one Zotero no
    longer lists -- with `--prune-state` there deleting them, and `.mirror/`
    syncing the result back to the machine that was right.

    The design comment this implemented said "the day its file leaves the store
    the row stops being synthesized, the entry becomes stale". True on the
    machine with the store; false everywhere else, where the file has not left
    anything -- this is simply not the machine holding it. Both readings fit the
    evidence, which is the defect the rest of this docstring is about, arriving
    by a second door one version after it was written. `library` caught it.

    So a machine with no store **abstains**: it has no opinion about `store-`
    entries rather than a wrong one. A machine whose store is present but empty
    does prune them, because that is the real "the files left" case.

    The gap that leaves is a store on a volume that fails to mount, where the
    mountpoint exists and is empty. Nothing here can tell that from an emptied
    store, and the default store is on the home filesystem rather than a mount.
    If that ever stops being true, this is the function that needs to know.

    `library` found four on 2026-10-05 — all `status: failed` with a 404 from
    the file endpoint, all four confirmed permanently deleted from Zotero
    (absent from `items/<key>`, present in the deleted log, against a positive
    control that answered 200). They are residue, almost certainly the children
    of the 11 duplicate records pruned on 10-02.

    **The defect they exposed is not the residue, it is that residue and a live
    failure look identical.** `failed` is deliberately outside `DONE_STATUSES`
    so a failed attachment is retried on the next run — but a key absent from
    the listing is never visited at all, so the retry rule cannot fire for it
    and the run reports 0 failed while `state.json` holds 4. Both readings fit
    the file, which is the problem; naming them is the fix.
    """
    listed = {qualify(f.get("id", ""), backend)
              for flist in files_by_doc.values() for f in flist}
    stale = []
    for k in (state.get("files") or {}):
        raw = local_id(k, backend)
        if not raw or k in listed:
            continue
        if str(raw).startswith("store-") and not store_present:
            continue        # not this machine's to judge
        stale.append(k)
    return stale


def narrow_stale(stale: list, wanted: list, backend: str) -> tuple:
    """The stale entries an operator named, and the names that matched nothing.

    **A filter over the stale set, never a second way into `state.json`.**
    `stale_state_entries` is still the only thing that decides an entry is
    dead, computed from THIS run's whole-library listing with the
    empty-listing guard in front of it; this can only ever remove entries from
    that set. An id this run still lists is therefore not in `stale` at all,
    so it comes back in the second list and is refused by name -- which is the
    behavior to keep, because the useful-looking alternative is a flag that
    deletes a live attachment's extraction record on the operator's say-so.

    `library` asked for it on 2026-12-23 after deleting one attachment and
    finding that clearing its entry meant pruning 85. Bare keys are what the
    stale block prints, so bare keys are what this accepts; the namespaced
    form is accepted too rather than being a typo the operator has to debug.
    """
    want = {w.split(":", 1)[1] if ":" in w else w for w in wanted if w}
    hit = [k for k in stale if (local_id(k, backend) or k) in want]
    got = {(local_id(k, backend) or k) for k in hit}
    return hit, sorted(want - got)


def unjudged_store_entries(state: dict, backend: str) -> list:
    """`store-` entries this run deliberately said nothing about.

    Printed rather than passed over in silence. A run that abstains from a check
    has to say so, or the absence of a warning reads as the check having been
    made and passed -- which is the shape of nearly every silent success this
    repo has written down.
    """
    return [k for k in (state.get("files") or {})
            if str(local_id(k, backend) or "").startswith("store-")]


# Fields that are Zotero's bookkeeping rather than the record's content, or
# that are structured rather than prose. Nothing here should ever be rewritten
# by an entity audit.
_NOT_CONTENT = {"key", "version", "itemType", "parentItem", "linkMode", "md5",
                "mtime", "filename", "contentType", "charset", "dateAdded",
                "dateModified", "relations", "tags", "collections", "creators",
                "deleted", "note"}


def minted_verdict(new_ids: list, before: dict, keymap: dict,
                   docs_by_id: dict, keymap_file_existed: bool) -> tuple:
    """Why these citation keys are new, and whether that is alarming.

    Returns `(alarm, lines)`.

    The warning this replaces fired on **any** mint, under the sentence "on
    this library that should be 0 -- every Zotero id already had one". That was
    true on 2026-10-02, when the only way to mint was the backend-namespacing
    failure it was written for. It stopped being true the moment
    `zotero_inbox.py` could create a record: a record created minutes earlier
    has no citation key by construction, and that script's own closing line
    says so. So the two tools disagreed in print about whether the ordinary
    filing path is ordinary, two commands apart -- and the warning told the
    reader not to trust anything below it, every time, on a path where that
    advice is always wrong.

    **The cry-wolf shape is the cost, not the noise.** A check whose alarm is
    routine stops being read, and the failure it exists for then arrives
    wearing the same clothes. So the alarm tests the cause it names, and there
    are exactly two things the evidence here can prove:

    - **The same bare id is already present under another backend's prefix.**
      That *is* the namespacing failure: a Zotero run qualifying its ids as
      another's would mint `<other>:<zotero key>` beside the
      `zotero:<zotero key>` already in the map. Nothing else produces that
      collision, and it needs no threshold to detect.
    - **`citekeys.json` was on disk and yielded nothing.** `load_json` returns
      `{}` for a file it cannot parse, so an unreadable map reads exactly like
      a first run -- and `assign_citekeys` has already written a fresh one over
      it. Every key cited in a manuscript would be re-minted, silently. An
      *absent* file is a real first run and gets said so instead.

    Anything else is a new paper arriving, which is what filing one does. It is
    **named rather than counted**, because the reader's first question is which
    one, and a count alone sends them to a dry run to find out.
    """
    crossed = []
    for qid in new_ids:
        _src, raw = split_id(qid)
        for other in KNOWN_BACKENDS:
            if f"{other}:{raw}" in before:
                crossed.append((qid, f"{other}:{raw}"))
                break

    def name(qid):
        _src, raw = split_id(qid)
        title = (docs_by_id.get(raw) or {}).get("title") or "(no title)"
        return f"{keymap.get(qid, '?')}  {title[:70]}"

    if crossed:
        lines = [f"! {len(crossed)} of {len(new_ids)} new ids are the SAME id "
                 "already held under another backend's prefix. That is the "
                 "namespacing failure, not a new paper:"]
        lines += [f"    {qid}  collides with  {other}" for qid, other in crossed[:10]]
        if len(crossed) > 10:
            lines.append(f"    ... and {len(crossed) - 10} more")
        lines.append("  Stop here and check the backend argument to "
                     "assign_citekeys before trusting anything below.")
        return True, lines

    if keymap_file_existed and not before:
        return True, [
            f"! citekeys.json is on disk and yielded NOTHING, so all "
            f"{len(new_ids)} ids read as new and a fresh map has just been "
            "written over it.",
            "  That is not a first run -- a first run has no file at all. "
            "Restore the old map from a synced copy before the next refresh.",
        ]

    if not keymap_file_existed:
        return False, [f"  no citekeys.json before this run, so all "
                       f"{len(new_ids)} are first assignments"]

    lines = [f"  {len(new_ids)} new to this mirror -- records with no citation "
             "key yet, which is what zotero_inbox.py leaves behind:"]
    lines += [f"    {name(q)}" for q in new_ids[:10]]
    if len(new_ids) > 10:
        lines.append(f"    ... and {len(new_ids) - 10} more")
    return False, lines


def entity_findings(items: list) -> list:
    """Records holding HTML entities literally. `[(key, field, raw, decoded)]`.

    **Read from the RECORDS, never from `library.bib`.** The bib writer calls
    `html_decode` on the way out, so `Industrial &amp; Engineering` is written
    to the bib as `Industrial \\& Engineering` and a grep of the bib for
    `&amp;` returns zero. That is a probe that cannot fail — the same shape as
    every silent success in this repo's history, and `library` named it as such
    when reporting this.

    Detection is `html.unescape(v) != v` rather than a pattern match, so the
    test is "does decoding change this", which is the actual question. A
    pattern would also fire on a bare `&` or a chemical name.

    `creators` is examined but reported only, never written into the edits
    file: `zotero_edit` replaces a creator list wholesale per type, and a
    generated edit to a name list is how an editor gets dropped.
    """
    out = []
    for it in items:
        data = it.get("data") or {}
        key = it.get("key") or data.get("key") or ""
        for field, value in sorted(data.items()):
            if field in _NOT_CONTENT or not isinstance(value, str) or not value:
                continue
            decoded = html.unescape(value)
            if decoded != value:
                out.append((key, field, value, decoded))
        for i, c in enumerate(data.get("creators") or []):
            for part in ("firstName", "lastName", "name"):
                v = c.get(part) or ""
                if v and html.unescape(v) != v:
                    out.append((key, f"creators[{i}].{part}", v,
                                html.unescape(v)))
    return out


def audit_entities(out: Path) -> int:
    """Report every record holding an HTML entity, and write the repair file.

    Read-only against Zotero. Writes `.mirror/entity-fixes.json` in
    `zotero_edit.py`'s format, `{citekey: {field: value}}`, so the repair is a
    dry run away rather than a hand-transcription of a list.
    """
    api_key, user_id = load_zotero_credentials()
    z = Zotero(api_key, user_id)
    items = [i for i in z.items_top()
             if (i.get("data") or {}).get("itemType") not in ("attachment", "note")]
    print(f"offprint {__version__} entity audit: {len(items)} records\n")

    keymap = load_json(mirror_state_dir(out) / "citekeys.json", {})
    by_key = {local_id(ident, BACKEND): ck for ident, ck in keymap.items()
              if local_id(ident, BACKEND)}

    findings = entity_findings(items)
    if not findings:
        print("No record holds an HTML entity.")
        return 0

    edits: dict = {}
    skipped_creators = 0
    for key, field, raw, decoded in findings:
        ck = by_key.get(key, "")
        print(f"  {ck or key:28s} {field}")
        print(f"      now: {raw[:72]}")
        print(f"      ->   {decoded[:72]}")
        if field.startswith("creators["):
            skipped_creators += 1
            continue
        if not ck:
            print("      ! no citation key yet; repair it after the next refresh")
            continue
        edits.setdefault(ck, {})[field] = decoded

    print(f"\n{len(findings)} field(s) across "
          f"{len({k for k, _, _, _ in findings})} record(s)")
    if skipped_creators:
        print(f"  {skipped_creators} are in creator names and are NOT in the "
              "repair file: zotero_edit replaces a creator list wholesale per "
              "type, and a generated edit to a name list is how an editor gets "
              "dropped. Fix those by hand.")
    if edits:
        path = mirror_state_dir(out) / "entity-fixes.json"
        save_json(path, edits)
        print(f"\nWrote {path}\n  uv run --script zotero_edit.py --edits "
              f"{path} --dry-run")
    return 0


def resolve_only(names: list, keymap: dict, docs_by_id: dict,
                 backend: str) -> set:
    """`--only` values (citation keys or Zotero item keys) as a set of doc ids.

    An unrecognized name is an ERROR, never a silent no-op. The whole point of
    a targeted refresh is that the operator names the record they just filed;
    a typo that quietly selects nothing would extract nothing, report a clean
    run, and look exactly like success. `zotero_edit.py` refuses an unknown
    citation key for the same reason.

    **An attachment STEM is named as such, because it is the near miss this
    refusal actually sees.** `text/<key>-2.md` is a second attachment on one
    record, not a second record, so `--only <key>-2` can never resolve -- and
    whoever typed it was working from a list of extract filenames, which is
    how `library` and this repo scoped a re-extraction on 2026-12-23 and came
    up eight files short. The stem is NOT accepted: naming the record pulls in
    its siblings, and silently extracting more than was asked is the opposite
    of what `--only` is for. Saying which record it belongs to costs nothing
    and is the whole difference between a refusal and a dead end.
    """
    # `local_id` returns None for an id belonging to another backend --
    # deliberately, so one service's id cannot be sent to another's API. The
    # backend is required, because without it every zotero: entry would read as
    # a foreign id and every citation key would look unknown.
    by_citekey = {}
    for ident, ck in keymap.items():
        local = local_id(ident, backend)
        if local:
            by_citekey.setdefault(ck, local)
    want, unknown = set(), []
    for name in names:
        if name in docs_by_id:
            want.add(name)
        elif name in by_citekey and by_citekey[name] in docs_by_id:
            want.add(by_citekey[name])
        else:
            unknown.append(name)
    if unknown:
        stems = []
        for name in unknown:
            m = re.match(r"^(.*)-\d+$", name)
            if m and m.group(1) in by_citekey and \
                    by_citekey[m.group(1)] in docs_by_id:
                stems.append((name, m.group(1)))
        msg = ("error: --only names nothing in this library: "
               + ", ".join(unknown)
               + "\n  Give a citation key (Abrams2013Enhanced) or a Zotero "
                 "item key (FABXX33S). A record pushed since the last "
                 "refresh has no citation key yet -- use its item key.")
        if stems:
            msg += ("\n\n  These look like attachment STEMS, not records. "
                    "text/<key>-N.md is\n  the Nth attachment on <key>, so "
                    "name the record -- which re-extracts\n  EVERY attachment "
                    "on it, siblings included:\n"
                    + "\n".join(f"    {bad}  ->  {rec}" for bad, rec in stems))
        sys.exit(msg)
    return want


def refresh(out: Path, ocr: bool = False, dry_run: bool = False,
            reassess: bool = False, only: list | None = None,
            prune_state: bool = False, prune_only: list | None = None) -> int:
    """Rebuild the mirror from Zotero.

    The generators are `mirror`'s and are untouched; what changed is
    where documents come from and where bytes come from. Three things this does
    NOT do, each said out loud rather than left to be discovered:

    - **It does not delete anything.** Records removed from Zotero leave their
      `text/` and `pdf/` files behind as orphans; `get_pdf.py --attachments`
      finds those.
    - **It writes `annotations/` only for records that have some**, so a record
      whose annotations were removed keeps a stale file. Deleting is a separate
      decision from refreshing and this does not make it.

    It supersedes `.mirror/retired.json` rather than being blocked by it: that
    marker says the mirror is frozen against whatever backend froze it, and a
    live refresh is precisely the thing that stops being true.
    """
    # Checked here, once, because the alternative is what happened on
    # 2026-10-02: extract_pdf_text imports pymupdf lazily, this script's header
    # did not declare it, and the ModuleNotFoundError was caught by the
    # per-attachment `except Exception` and counted as a failure. 2,734 times,
    # with the reason discarded each time. A missing dependency is a property of
    # the run, not of an attachment, and it should be said once and stop.
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        sys.exit("This needs pymupdf and it is not installed. Run it through "
                 "uv, which reads the header: uv run --script zotero_source.py")
    if ocr:
        require_ocr_stack()

    api_key, user_id = load_zotero_credentials()
    z = Zotero(api_key, user_id)
    src = ZoteroSource(z)
    mirror = mirror_state_dir(out)
    started = datetime.now(timezone.utc)
    phases = Phases()

    print(f"offprint {__version__} zotero refresh"
          f"{' -- DRY RUN, nothing is written' if dry_run else ''}")
    docs = src.documents()
    phases.mark("fetch records (items/top)")
    print(f"  documents: {len(docs)}")
    if not docs:
        # An empty listing is a broken run, never an empty library. Every
        # generator below is rebuilt whole from `docs`, so continuing would
        # rewrite library.bib and index.md with nothing in them and report ok.
        # The retired refresh refused this and the Zotero one never did; the
        # guard moved here on 2026-11-13 rather than going with that code.
        # `classify_failure` reads this wording, so keep them in step.
        raise RuntimeError(
            "No documents returned. If your library is not empty, the key is "
            "no longer seeing the account.")

    keymap_path = mirror / "citekeys.json"
    keymap_file_existed = keymap_path.exists()
    before = load_json(keymap_path, {})
    keymap = assign_citekeys(docs, keymap_path, backend=BACKEND)
    docs_by_id = {d["id"]: d for d in docs}
    new_ids = sorted(set(keymap) - set(before))
    print(f"  citation keys: {len(keymap)} known, {len(new_ids)} newly assigned")
    if new_ids:
        alarm, lines = minted_verdict(new_ids, before, keymap, docs_by_id,
                                      keymap_file_existed)
        for line in lines:
            print(f"  {line}" if alarm else line)

    only_ids = resolve_only(only, keymap, docs_by_id, BACKEND) \
        if only else set()

    files = src.files_by_doc([d["id"] for d in docs])
    phases.mark("fetch attachments (one bulk query)")
    print(f"  attachments: {sum(len(v) for v in files.values())}")

    # PAPERS THIS MACHINE HOLDS AND ZOTERO DOES NOT.
    #
    # Merged into `files` here, before everything downstream, and that position
    # is the design. Three things then get them for free rather than needing a
    # second implementation each:
    #
    # - `order_by_recorded_stems` and the pairings pass, so a locally held
    #   attachment takes a stem by the same rule every other one does;
    # - `stale_state_entries`, which computes its stale set from THIS run's
    #   listing. A synthesized row is listed, so `--prune-state` leaves it
    #   alone -- and on the machine holding the store, the day its file leaves
    #   the row stops being synthesized, the entry goes stale, and the existing
    #   prune reaches it with no new sweep. **The qualifier is the whole
    #   sentence**: off that machine no row is ever synthesized, so the same
    #   mechanism would have called every locally held paper stale. 0.53.0
    #   shipped without it and `stale_state_entries` now takes `store_present`;
    # - `write_index`, whose `text` column reads "there is a file but no text
    #   came out of it" rather than "there is no file", which for a paper
    #   sitting on this disk is the true one.
    #
    # Extraction gets them for free too, which was the point: the no-text
    # guard, the OCR preservation, the garble repair and the stale-rules check
    # are each in `harvest_attachments` because each was once got wrong, and a
    # separate local pass would have been a second place to get them wrong
    # again.
    store = pdf_store()
    promoted, pending_problems = promote_pending(store, keymap, dry_run=dry_run)
    if promoted:
        print(f"  local store: {'would name' if dry_run else 'named'} "
              f"{len(promoted)} newly digested paper(s): "
              + ", ".join(sorted(promoted)[:10])
              + (" ..." if len(promoted) > 10 else ""))
    for line in pending_problems:
        print(f"  ! local store: {line}")
    local_rows, local_paths = store_attachments(docs, files, keymap, BACKEND, store)
    if local_rows:
        n = sum(len(v) for v in local_rows.values())
        print(f"  local store: {n} attachment(s) on {len(local_rows)} record(s) "
              f"held here and not in Zotero ({store})")
        for doc_id, rows in local_rows.items():
            files.setdefault(doc_id, []).extend(rows)

    # Loaded HERE rather than beside the extraction, because the attachment
    # order comes out of it and the order decides the archive stems.
    state = load_json(mirror / "state.json", {})
    files, stem_anomalies = order_by_recorded_stems(files, keymap, state, BACKEND)
    for line in stem_anomalies:
        print(f"  ! {line}")

    # The hand-decided order wins over whatever Zotero returned.
    pairings = load_pairings(out)
    reordered, pair_problems = 0, []
    if pairings:
        for doc_id, flist in files.items():
            ck = keymap.get(qualify(doc_id, BACKEND))
            if not ck:
                continue
            new_order, probs = order_by_pairings(ck, flist, pairings)
            pair_problems += [f"{ck}: {p}" for p in probs]
            if [f.get("id") for f in new_order] != [f.get("id") for f in flist]:
                files[doc_id] = new_order
                reordered += 1
        print(f"  pairings.tsv: {len(pairings)} entries, {reordered} record(s) reordered")
        for line in pair_problems:
            print(f"  ! {line}")
    if dry_run:
        print("\nDry run. Nothing written: no keys saved, no bib, no extracts.")
        return 0

    save_json(keymap_path, keymap)
    write_bibtex(docs, keymap, out, include_abstract=True, backend=BACKEND)
    phases.mark("write library.bib")
    docs_by_id = {d["id"]: d for d in docs}

    # A targeted refresh narrows the EXTRACTION and nothing else. `files` stays
    # whole because `write_index` builds index.md from it -- narrowing it there
    # would rewrite the index with 2,774 records' attachments missing, which is
    # a far worse outcome than a slow refresh. The subset is a separate name so
    # that it cannot be passed anywhere by accident.
    harvest = files
    if only_ids:
        harvest = {k: v for k, v in files.items() if k in only_ids}
        named = sorted(keymap.get(qualify(k, BACKEND), k) for k in only_ids)
        print(f"  --only: extracting {sum(len(v) for v in harvest.values())} "
              f"attachment(s) on {len(only_ids)} record(s): {', '.join(named)}")
        empty = [k for k in only_ids if k not in files]
        for k in empty:
            print(f"  ! {keymap.get(qualify(k, BACKEND), k)} has no storage-backed "
                  "attachment in Zotero -- nothing to extract for it")

    # EXTRACTION FIRST. Annotations and collections used to run before it, so
    # when one attachment's children endpoint answered 400 the exception left
    # 2,732 extractions undone and no status written at all. Order the expensive
    # irreplaceable work ahead of the cheap optional work, so that a failure in
    # the second costs only the second.
    try:
        fetched, skipped, failed, report = harvest_attachments(
            store_fetch(zotero_fetch(z), local_paths),
            harvest, keymap, docs_by_id, out, state, "text",
            BACKEND, state_path=mirror / "state.json", ocr=ocr,
            reassess=reassess)
        save_json(mirror / "state.json", state)
        write_extraction_report(report, out, fetched)
        phases.mark(f"extract text ({fetched} read, {skipped} skipped)")
        print(f"  text: {fetched} extracted, {skipped} unchanged, {failed} failed")
    except Exception as exc:
        # A crash must not leave the previous run's status standing. Without
        # this, mirror-status.md keeps whatever it last said -- which on
        # 2026-10-02 would have been the word of a run that never finished.
        write_status(out, False, started, f"{type(exc).__name__}: {exc}", "unknown")
        print(f"\n! the refresh raised: {type(exc).__name__}: {exc}")
        print("  mirror-status.md records the failure.")
        raise

    # `store.is_dir()`, not "did we synthesize any rows". The question is
    # whether this machine COULD speak for locally held attachments, and a
    # machine whose store is present but empty is exactly the case that should
    # still prune.
    store_present = store.is_dir()
    stale = stale_state_entries(files, state, BACKEND, store_present=store_present)
    if not store_present:
        unjudged = unjudged_store_entries(state, BACKEND)
        if unjudged:
            print(f"  state.json: {len(unjudged)} entr(ies) for attachments held "
                  f"in a local PDF store, NOT judged on this machine -- there is "
                  f"no store at {store}. They are not stale here and "
                  f"--prune-state leaves them alone; the machine holding the "
                  f"store is the one that can say.")
    if stale:
        dead_failed = [k for k in stale
                       if (state["files"][k] or {}).get("status") == "failed"]
        print(f"  state.json: {len(stale)} entr(ies) for attachments Zotero no "
              f"longer lists")
        # EVERY one of them, with what is known about it. Named in full because
        # --prune-state deletes exactly this set, and an operator cannot check
        # a set they cannot see. 0.29.7 printed only the `failed` ones -- the
        # subset I happened to be investigating -- so three of seven would have
        # been removed unexamined. Same fault as the create dry run printing
        # only the DOI, reported by `library` the same day.
        rows = sorted(
            (local_id(k, BACKEND) or k,
             (state["files"][k] or {}).get("status", "(none)"),
             (state["files"][k] or {}).get("stem", ""))
            for k in stale)
        if len(rows) <= 40:
            for key_, status_, stem_ in rows:
                print(f"    {key_:12s} {status_:9s} {stem_ or '(no recorded stem)'}")
        else:
            path = mirror / "stale-state.tsv"
            path.write_text("".join(f"{k}\t{st}\t{sm}\n" for k, st, sm in rows),
                            encoding="utf-8")
            print(f"    too many to list; all {len(rows)} written to {path}")
        if dead_failed:
            print(f"    {len(dead_failed)} of them recorded FAILED and will "
                  "never be retried, because a key absent from the listing is "
                  "never visited. These are residue, not a live failure -- "
                  "that is why the run above says 0 failed.")
        extracted = [k for k in stale
                     if (state["files"][k] or {}).get("status") in
                     ("ok", "ocr", "garbled")]
        if extracted:
            # These are the ones to think about before pruning. A FAILED stale
            # entry records a non-event. An `ok` one records that text WAS
            # extracted from an attachment that no longer exists -- and a
            # refresh deletes nothing, so `text/<stem>.md` is still sitting in
            # the mirror as an orphan. The state entry is the only thing that
            # knows the orphan's provenance, and for an entry written before
            # 0.26.0 there is no stem, so pruning it severs the extract from
            # any record of where it came from.
            print(f"    {len(extracted)} recorded a SUCCESSFUL extraction. "
                  "Their text/*.md was not deleted -- a refresh deletes "
                  "nothing -- so pruning these discards the only record of "
                  "where those extracts came from. Check them before "
                  "--prune-state; get_pdf.py --attachments finds orphans.")
        # The narrowing is applied BEFORE the empty-listing guard rather than
        # instead of it: naming one id does not make a broken listing safe to
        # prune against, because the evidence that the id is dead is still
        # that this run did not list it.
        doomed, unmatched = (narrow_stale(stale, prune_only, BACKEND)
                             if prune_only else (stale, []))
        for name in unmatched:
            print(f"    ! --prune-state-only {name}: not in the stale set. "
                  "This run either lists that attachment -- in which case it "
                  "is live and its entry is correct -- or state.json has no "
                  "such key. Nothing was removed for it.")
        if prune_state and not only_ids:
            # Guarded, because the coupling is dangerous: this prunes against
            # THIS RUN's attachment listing, and a listing that came back empty
            # or short would delete state for a library that is perfectly
            # intact -- costing a full re-extraction of every attachment. The
            # repo has already shipped one bug where a lookup missed on every
            # document and nothing raised. An empty listing is a broken run,
            # never an empty library.
            if not any(files.values()):
                print("    ! NOT pruning: this run listed no attachments at "
                      "all, which is a broken listing rather than an empty "
                      "library.")
            elif not doomed:
                print("    nothing to prune: every id named matched no stale "
                      "entry.")
            else:
                for k in doomed:
                    del state["files"][k]
                save_json(mirror / "state.json", state)
                scope = (f" named by --prune-state-only, of {len(stale)} stale"
                         if prune_only else "")
                print(f"    pruned {len(doomed)} stale entr(ies){scope} from "
                      "state.json. No file in text/ or pdf/ was touched: "
                      "sweeping an orphaned extract is a different decision "
                      "about different evidence, and this refresh deletes "
                      "nothing. zotero_delete.py --prune-derived is the one "
                      "that removes a deleted attachment's derived files.")
        elif prune_state and only_ids:
            print("    ! NOT pruning: --only does not speak for the mirror, "
                  "and pruning is a whole-library claim. That is true of "
                  "--prune-state-only too: it narrows which stale entries go, "
                  "it does not narrow the listing the stale set is judged "
                  "against.")
        elif not prune_state:
            print("    Pass --prune-state to remove them, or "
                  "--prune-state-only <id> for named ones.")

    ann_by_doc = src.annotations_by_doc(files)
    phases.mark("fetch annotations")
    n_ann = sum(len(v) for v in ann_by_doc.values())
    print(f"  annotations: {n_ann} across {len(ann_by_doc)} record(s)")
    if ann_by_doc:
        ann_dir = out / "annotations"
        ann_dir.mkdir(parents=True, exist_ok=True)
        for doc_id, anns in ann_by_doc.items():
            key = keymap[qualify(doc_id, BACKEND)]
            (ann_dir / f"{key}.md").write_text(
                annotation_markdown(docs_by_id[doc_id], key, anns), encoding="utf-8")

    folders, folder_docs = src.collections()
    phases.mark(f"build collections ({len(folders)})")
    print(f"  collections: {len(folders)}")
    if folders:
        write_folders(folders, folder_docs, keymap, out, backend=BACKEND)
    write_index(docs, keymap, files, ann_by_doc, out, backend=BACKEND)
    phases.mark("write index.md and folders.json")

    # `write_status(out, True, ...)` was hardcoded here until 2026-10-02, so a
    # run in which all 2,734 extractions failed wrote **ok** and "Everything in
    # this folder is current". That is the defect this repo has recorded four
    # times and I built a fresh one in the newest code. The status reflects the
    # run.
    ok = failed == 0
    if only_ids:
        # **A targeted run does not touch mirror-status.md.** That file is the
        # record of the scheduled FULL refresh -- "last successful run" is what
        # tells a reader the mirror is current. A run that examined three
        # records out of 2,777 resetting that clock would make a mirror whose
        # extraction had been failing for a week look freshly verified. The
        # same argument covers retired.json: declaring the mirror live again is
        # a whole-library claim.
        print(phases.report())
        print(f"\n  mirror-status.md NOT updated: --only examined "
              f"{len(only_ids)} record(s), so it cannot speak for the mirror. "
              "Run a full refresh for that.")
        print(f"\nDone. {len(docs)} references in {out / 'library.bib'}")
        return 0 if ok else 1

    retired = mirror / "retired.json"
    if ok and retired.exists():
        retired.unlink()
        print("  cleared .mirror/retired.json -- this mirror is live again, "
              "backed by Zotero")
    elif retired.exists():
        print("  .mirror/retired.json LEFT IN PLACE: a run that failed does not "
              "get to declare the mirror live again")
    if ok:
        write_status(out, True, started)
    else:
        write_status(out, False, started,
                     f"{failed} of {fetched + failed} attachments failed to "
                     f"extract; see extraction-report.md and the log above",
                     "unknown")
        print(f"\n! {failed} attachments FAILED. mirror-status.md says so.")
    print(phases.report())
    print(f"\nDone. {len(docs)} references in {out / 'library.bib'}")
    return 0 if ok else 1


def compare(out: Path) -> int:
    """Regenerate every entry from Zotero and diff it against the frozen bib.

    The frozen `library.bib` was produced by an independent path over the same
    library, and `citekeys.json` pairs the two backends' ids, so this is real
    corroboration rather than a file agreeing with itself.
    """
    bib = out / "library.bib"
    if not bib.is_file():
        sys.exit(f"no library.bib at {bib} to compare against")
    keymap = load_json(mirror_state_dir(out) / "citekeys.json", {})
    by_item = {k.split(":", 1)[1]: v for k, v in keymap.items() if k.startswith("zotero:")}
    if not by_item:
        sys.exit("citekeys.json holds no zotero: entries")

    old = {key: body for key, _t, body in
           [(k, t, f) for k, t, f in parse_bib(bib.read_text(encoding="utf-8"))]}
    api_key, user_id = load_zotero_credentials()
    src = ZoteroSource(Zotero(api_key, user_id))
    docs = src.documents()

    same = differs = unmapped = 0
    diffs: list = []
    for doc in docs:
        citekey = by_item.get(doc["id"])
        if not citekey:
            unmapped += 1
            continue
        if citekey not in old:
            diffs.append(f"{citekey}: in Zotero, not in the frozen library.bib")
            differs += 1
            continue
        fresh = {}
        for line in bib_entry(doc, citekey).splitlines():
            m = re.match(r"\s{2}(\w+)\s*=\s*\{(.*)\},?$", line)
            if m:
                fresh[m.group(1)] = m.group(2)
        # Counted from THIS record's own differences, not by scanning a window
        # of the accumulated list. A record is same or differs; nothing about
        # that is a search problem, and making it one is how a count starts
        # reporting something adjacent to what its label says.
        # NFC BOTH sides first. The frozen bib is decomposed and Zotero is
        # precomposed, so 17 of 31 author differences were one combining
        # diaeresis against one precomposed u-umlaut -- noise that hid the
        # three patents with no authors at all, which is the one real loss in
        # the set. A diff that reports a difference nobody can act on trains a
        # reader to skim it.
        def nfc(v):
            return unicodedata.normalize("NFC", v) if isinstance(v, str) else v
        mine = [f"{citekey}  {field}\n    frozen {old[citekey].get(field)!r}"
                f"\n    zotero {fresh.get(field)!r}"
                for field in sorted(set(old[citekey]) | set(fresh))
                if nfc(old[citekey].get(field)) != nfc(fresh.get(field))]
        diffs.extend(mine)
        differs += bool(mine)
        same += not mine

    print(f"# zotero_source --compare — offprint {__version__}\n")
    print(f"- documents read from Zotero: {len(docs)}")
    print(f"- entries identical to the frozen library.bib: {same}")
    print(f"- entries that differ: {differs}")
    print(f"- Zotero items with no citation key in citekeys.json: {unmapped}")
    print(f"- citation keys in the frozen bib not seen from Zotero: "
          f"{len(set(old) - {by_item.get(d['id']) for d in docs})}\n")
    for d in diffs:
        print(f"- {d}")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description="Read a Zotero library as mirror documents.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="mirror directory")
    ap.add_argument("--refresh", action="store_true",
                    help="rebuild library.bib, index.md and text/ from Zotero")
    ap.add_argument("--ocr", action="store_true",
                    help="with --refresh: OCR attachments with no text layer")
    ap.add_argument("--dry-run", action="store_true",
                    help="with --refresh: read and report, write nothing")
    ap.add_argument("--only", nargs="+", metavar="KEY",
                    help="with --refresh: extract text for only these records. "
                         "This does NOT make an ordinary refresh faster -- "
                         "measured 199.4s against 203.1s -- because skipping an "
                         "unchanged attachment already costs nothing. Use it to "
                         "bound an EXPENSIVE re-read: --ocr or --reassess over "
                         "named records instead of 2,780")
    ap.add_argument("--prune-state-only", action="append", default=[],
                    metavar="ID",
                    help="prune only these attachment ids, if this run finds "
                         "them stale (repeatable). Implies --prune-state and "
                         "narrows it; an id this run still lists is refused "
                         "by name rather than removed.")
    ap.add_argument("--prune-state", action="store_true",
                    help="with --refresh: drop state.json entries for "
                         "attachments Zotero no longer lists. Without it they "
                         "are only reported. It touches state.json ONLY -- "
                         "never text/, never pdf/")
    ap.add_argument("--reassess", action="store_true",
                    help="with --refresh: re-read attachments whose extract was "
                         "produced under older extraction rules")
    ap.add_argument("--rescue-identifiers", action="store_true",
                    help="write a zotero_edit.py edits file restoring identifiers "
                         "the frozen library.bib has and Zotero does not")
    ap.add_argument("--entities", action="store_true",
                    help="report records holding HTML entities literally "
                         "(&amp;, &#39;) and write a zotero_edit repair file. "
                         "Reads the RECORDS: library.bib decodes on output, so "
                         "grepping it for &amp; finds nothing")
    ap.add_argument("--compare", action="store_true",
                    help="regenerate every BibTeX entry from Zotero and diff it "
                         "against the frozen library.bib")
    ap.add_argument("--version", action="version", version=f"offprint {__version__}")
    args = ap.parse_args()
    if args.refresh:
        return refresh(args.out, ocr=args.ocr, dry_run=args.dry_run,
                       reassess=args.reassess, only=args.only,
                       prune_state=args.prune_state or bool(args.prune_state_only),
                       prune_only=args.prune_state_only)
    if args.rescue_identifiers:
        return rescue_identifiers(args.out)
    if args.entities:
        return audit_entities(args.out)
    if args.compare:
        return compare(args.out)
    ap.error("pick a mode: --refresh, --compare, --entities or "
             "--rescue-identifiers.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
