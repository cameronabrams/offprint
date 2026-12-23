#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24", "requests>=2.31"]
# ///
"""
zotero_inbox.py -- file a PDF you downloaded into the Zotero record it belongs to.

The identification half of this job is backend-agnostic and lives in
`identify.py`, which this script reuses unchanged: reading a
DOI out of the filename, the PDF metadata and the first page, resolving it
through Crossref, checking the result actually matches the page in front of you,
and finding the record already in `library.bib`. What this adds is the Zotero
half -- **creating an attachment** and putting bytes in it.

    uv run --script zotero_inbox.py                       # dry run over <out>/inbox/
    uv run --script zotero_inbox.py --yes
    uv run --script zotero_inbox.py --key Abrams2013Enhanced paper.pdf --yes
    uv run --script zotero_inbox.py --item FABXX33S paper.pdf --yes

Then ONE short refresh rather than two full ones; the script prints the exact
command, naming the records it filed:

    uv run --script zotero_source.py --refresh --only Abrams2013Enhanced

**Since 0.29.0 it creates the record too, when no record holds the paper.**
That reverses a line this repo drew deliberately, so the reason is worth
stating. The line said "acquiring a reference and acquiring its PDF are two
operations with different risks"; the risk it was guarding was a SECOND record
for a paper the library already had. But the check that guards it read
`library.bib`, which only knows what the last refresh saw -- so the line cost
Cameron two full refreshes per paper (one to mint the citation key, one to
extract the text, ~13 minutes each) and did not actually close the hole: a
record pushed an hour ago was equally invisible.

`zotero_doi_index` closes it properly by asking **Zotero** before creating,
the way the backend itself has always had to be asked. With that in place the separation was
buying nothing, and `--no-create` keeps the old refusal for anyone who wants it.

Four refusals, each because the alternative is a library that is wrong rather
than a library that is missing something:

- **It never creates a record it cannot identify by DOI.** A title-only match
  is enough to ATTACH to a record a human already made; it is not enough to
  mint one, because the metadata would be guesswork and a wrong record is
  worse than a missing one. Metadata comes back through `from_doi`, so
  `csl_year()` still decides the year.
- **It refuses a file whose bytes are already attached.** The md5s of the
  record's existing attachments are checked first, so re-running after a partial
  failure, or filing the same download twice, attaches nothing.
- **It refuses a PDF with no readable text**, through `inbox.py`'s own
  `has_content`. A scan filed silently becomes a paper that cannot be quoted and
  looks complete.
- **It refuses to guess which record.** Identification has to produce a DOI or
  title that matches something in `library.bib`; otherwise `--key` names the
  record explicitly. A wrong guess files one paper's PDF under another's
  citation key, which is silent and very hard to find later.

**`--yes` over the inbox files what the dry run listed, and nothing else.**
The two runs are separate processes reading the same directory, so "do what I
just read" has a gap in it: on 2026-10-14 a non-paper PDF landed in
`<out>/inbox/` between a dry run and its `--yes`, was filed, and had to be
deleted out of Zotero by hand. A dry run over the inbox now records each file's
bytes and its decision in `.mirror/inbox-plan.json`, and a later `--yes`
reports and skips anything new, changed, or now destined somewhere else. Files
named on the command line are exempt: naming one IS approving it.

A note on the archive: this uploads to Zotero and does **not** write to
`<out>/pdf/`, because the stem an attachment will be archived under depends on
its position in the record's attachment list and is not known until the next
refresh reads it back. The refresh fetches the bytes from Zotero on its first
pass. `<out>/pdf/` therefore lags by one refresh for a newly filed paper, which
is stated here because the archive being complete is the whole reason it exists.
"""

from __future__ import annotations

import argparse
import hashlib
import secrets
import shutil
import sys
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mirror import (DEFAULT_OUT, __version__, load_json,  # noqa: E402
                             looks_like_pdf, mirror_state_dir, pdf_store,
                             pending_store, qualify, store_pending_name,
                             save_json)
from identify import (existing_document, has_content, identify,  # noqa: E402
                      read_sidecar, title_of)
from fromdoi import from_doi  # noqa: E402
from zotero_attach import ZoteroWriter, storage_attachments  # noqa: E402
from zotero import Zotero, load_zotero_credentials, norm_doi  # noqa: E402
from zotero_push import (TO_ZOTERO_TYPE, create_item, doc_to_zotero,  # noqa: E402
                         item_template)


def die(msg: str):
    sys.exit(f"error: {msg}")


class Vanished(Exception):
    """A file that was in the listing and is not there when it is read.

    `<out>/inbox/` is inside the Syncthing tree and the documented workflow is
    that Cameron drops papers into it while an agent works, from whichever
    machine he is on. So the directory is mutable for the whole length of a
    run -- which includes a ~20 s listing of 2,800 Zotero items -- and a file
    deleted on a laptop lands in the window between the listing and the read.

    On 2026-12-18 three `.txt` files went that way and the unhandled
    `FileNotFoundError` took the whole run down with them, discarding **8
    correctly identified PDFs** and the plan they would have been written
    into. A dry run that dies partway is also indistinguishable, from the exit
    status alone, from one that found nothing to do.

    This is its own exception rather than an `except OSError` around the loop
    on purpose. `requests`' exceptions inherit from `OSError`, and the loop
    talks to Zotero -- so a blanket catch would report a network failure as a
    file that disappeared, which is this repo's recurring "a message must not
    assert a cause its test did not check".
    """


def read_file(path: Path) -> bytes:
    """The bytes of an inbox file, or `Vanished` if it is no longer readable.

    Every read of a file in the inbox goes through this. Guarding only the
    first one -- the one that happened to produce the traceback -- would leave
    four more, including two after a Zotero record has already been created.
    """
    try:
        return path.read_bytes()
    except FileNotFoundError as exc:
        raise Vanished("disappeared before it could be read -- inbox/ is "
                       "replicated, so a deletion elsewhere can land "
                       "mid-run") from exc
    except OSError as exc:      # a half-synced file, a bad mount
        raise Vanished(f"could not be read: {exc}") from exc


def zotero_key_for(out: Path, citekey: str) -> str:
    """The Zotero item key a citation key resolves to, or ''.

    Through `citekeys.json`, like every other write in this repo, so a key the
    mirror has never seen is an error rather than a silent no-op.
    """
    keymap = load_json(mirror_state_dir(out) / "citekeys.json", {})
    for ident, key in keymap.items():
        if key == citekey and ident.startswith("zotero:"):
            return ident.split(":", 1)[1]
    return ""


def already_attached(children: list, data: bytes) -> str:
    """The key of an existing attachment holding exactly these bytes, or ''.

    Checked before anything is created. Filing the same download twice, or
    re-running after a partial failure, otherwise leaves a record carrying the
    same paper under two attachments -- which nothing downstream would flag,
    because two attachments on one record is ordinary.
    """
    md5 = hashlib.md5(data).hexdigest()
    for c in storage_attachments(children):
        if ((c.get("data") or {}).get("md5") or "").lower() == md5:
            return c.get("key") or ""
    return ""


def zotero_doi_index(z: Zotero) -> dict:
    """Every DOI in Zotero right now, normalized, mapped to its item key.

    `library.bib` only knows what the last refresh saw, and the whole point of
    this change is to file a paper without waiting for a refresh -- so the
    record this script creates today is invisible to the check that would stop
    it creating a second one tomorrow. Asking the backend rather than the mirror
    is the only thing that closes it, and it always was.

    It is also what makes a record pushed by `zotero_push.py` since the last
    refresh findable at all: it has no citation key yet, so `library.bib`
    cannot answer for it.
    """
    index = {}
    for item in z.items_top():
        data = item.get("data") or {}
        doi = norm_doi(data.get("DOI") or "")
        if doi:
            index.setdefault(doi, item.get("key") or "")
    return index


def record_for(doi: str) -> tuple[dict, list]:
    """The Zotero item that would be created for `doi`, and what has nowhere to go.

    **The metadata comes back through `from_doi`, not off the Crossref message
    this script already holds.** That is deliberate and not a wasted request:
    `from_doi` is where `csl_year()` lives, and `csl_year` is the difference
    between an Advance Access paper's issue year and its online year. CHARMM36m
    went into the library as 2016 and was cited that way in a manuscript
    because one path read a date-part itself. A second creator of records that
    did its own conversion would be a second chance at the same bug.

    Split out from the create so **a dry run builds the identical item and
    prints it**. `library` asked for this after the first dry run of the create
    branch, 2026-10-05: it said only "NEW record for 10.1023/a:1013735103120",
    which is the one thing they could already check for themselves. What they
    could not see was the title, authors, venue and year about to be written --
    the part a person actually reviews before approving a create, and the part
    `csl_year` exists to get right. A dry run whose output cannot be checked is
    not a safeguard; it is a delay.
    """
    return record_from_doc(from_doi(doi))


def record_from_doc(doc: dict) -> tuple[dict, list]:
    """The Zotero item for a mirror-shaped document, and what has nowhere to go.

    Split out of `record_for` so that a sidecar reaches the SAME builder a
    Crossref record does. A sidecar is already a mirror-shaped `doc` -- that
    is what `read_sidecar` returns -- so the dry run prints it through
    `describe_item` exactly as it prints a looked-up one, and the field-drop
    report is the same report. A second builder here would be a second chance
    at every mistake `doc_to_zotero` already handles: the HTML entity on the
    way in, the venue field that depends on the item type, and the value sent
    to a field the type does not have, which Zotero discards in silence.
    """
    item_type = TO_ZOTERO_TYPE.get(doc.get("type", "generic"), "document")
    return doc_to_zotero(doc, item_template(item_type))


def describe_item(item: dict, dropped: list, indent: str = "      ") -> None:
    """Print the record that would be created, the way zotero_push.py does."""
    creators = ", ".join(
        f"{c.get('lastName', '')}, {c.get('firstName', '')}".strip(", ")
        for c in item.get("creators") or [])
    print(f"{indent}itemType : {item.get('itemType', '')}")
    print(f"{indent}title    : {item.get('title', '')[:76]}")
    print(f"{indent}creators : {creators[:76] or '(none)'}")
    # `university` and `institution` are in this list because 0.75.0 made
    # them reachable. A dry run that printed `venue : (none)` over a value
    # the item actually carries is the report disagreeing with the thing it
    # reports on, and a dry run is read precisely to decide whether to send.
    venue = next((item[f] for f in ("publicationTitle", "bookTitle",
                                    "proceedingsTitle", "repository",
                                    "university", "institution")
                  if item.get(f)), "")
    print(f"{indent}venue    : {venue[:76] or '(none)'}")
    print(f"{indent}date     : {item.get('date', '(none)')}   "
          f"volume {item.get('volume') or '-'}  "
          f"issue {item.get('issue') or '-'}  "
          f"pages {item.get('pages') or '-'}")
    print(f"{indent}DOI      : {item.get('DOI', '(none)')}")
    if item.get("extra"):
        print(f"{indent}extra    : {item['extra'][:76]}")
    for line in dropped:
        print(f"{indent}! nowhere to put {line}")


def create_attachment(z: Zotero, parent_key: str, filename: str,
                      content_type: str) -> str:
    """POST a child attachment and return its key.

    The only item-creating call in the repo. `Zotero-Write-Token` makes it
    idempotent against a retry that the network lost rather than the server
    refused -- without it, a dropped response means a duplicate attachment on
    the next attempt and no way to tell.
    """
    body = [{"itemType": "attachment", "parentItem": parent_key,
             "linkMode": "imported_file", "title": "Full Text PDF",
             "filename": filename, "contentType": content_type}]
    resp = z.session.post(
        f"{z.base}/items", json=body,
        headers={"Zotero-Write-Token": secrets.token_hex(16),
                 "Content-Type": "application/json"},
        timeout=60)
    if resp.status_code == 403:
        die("Zotero refused the key (403). Creating an attachment needs WRITE "
            "access; check it at https://www.zotero.org/settings/keys")
    resp.raise_for_status()
    payload = resp.json()
    failed = payload.get("failed") or {}
    if failed:
        die(f"Zotero refused the attachment: {failed}")
    saved = (payload.get("successful") or {}).get("0") or {}
    key = saved.get("key") or (saved.get("data") or {}).get("key")
    if not key:
        die(f"Zotero accepted the attachment but returned no key: {payload}")
    return key


# What a sidecar may carry as a top-level key, and where `doc_to_zotero`
# looks for the same value. The sidecar format is written by a person and
# spells these the way a person would; the mirror's document shape keeps them
# under `identifiers`. Translated at the one place the two meet, rather than
# teaching either side the other's spelling.
SIDECAR_IDS = ("doi", "isbn", "issn", "arxiv")


def sidecar_doc(side: dict) -> dict:
    """A sidecar as a mirror-shaped document, identifiers where they are read.

    `doc_to_zotero` takes every identifier out of `doc["identifiers"]`, and a
    sidecar spells them as top-level keys. Without this they are dropped --
    **silently**, which is exactly the hazard `doc_to_zotero`'s own `dropped`
    list exists to prevent and is powerless against here: a value that never
    reaches the function is not a value it declined to place, so nothing
    appears in the report either way.

    `doi` is the one that matters and `library` named it. `isbn`, `issn` and
    `arxiv` are the same line of code and the same silent drop, so they are
    closed at the same time rather than waiting for someone to hit each one.

    An `identifiers` block written out longhand in the sidecar wins over the
    shorthand key, because it is the more specific thing to have written.
    """
    doc = dict(side)
    ids = dict(doc.get("identifiers") or {})
    for k in SIDECAR_IDS:
        if doc.get(k) and not ids.get(k):
            ids[k] = doc[k]
    if ids:
        doc["identifiers"] = ids
    return doc


# Every top-level key anything downstream of a sidecar reads: `doc_to_zotero`
# plus the shorthand identifiers `sidecar_doc` lifts into `identifiers`.
SIDECAR_KEYS = frozenset(SIDECAR_IDS) | {
    "type", "title", "authors", "year", "source", "institution", "publisher",
    "city", "volume", "issue", "pages", "abstract", "identifiers"}


def unread_sidecar_keys(side: dict) -> list:
    """Top-level sidecar keys nothing downstream will ever look at.

    **Reported rather than ignored, because this has now cost two rounds in
    one day.** `library` wrote `"doi"` and it was dropped on the way to
    `identifiers`; they wrote `"institution"` and nothing read it. Both were
    reasonable keys to write, both vanished without a word, and both were
    found by a person noticing an absence in the finished record rather than
    by anything the run said.

    A sidecar is hand-written, so a plausible-but-unread key is the normal
    failure, not an exotic one -- and the dry run is the only place anyone
    could catch it. This is `doc_to_zotero`'s `dropped` list one step
    earlier: that one names a value with no field, and this names a value
    nothing even carries that far.

    It does not refuse. A key nobody reads harms nothing by being there, and
    a sidecar is also somewhere a person may reasonably keep a note.
    """
    return sorted(k for k in side if k not in SIDECAR_KEYS)


def plan_one(out: Path, path: Path, forced_key: str, forced_item: str,
             doi_index: dict | None, may_create: bool) -> tuple[dict, str]:
    """What to do with one file. An empty plan means do not file it.

    The plan is one of `{"citekey": ...}` (a record the mirror knows),
    `{"item": ...}` (a Zotero record the mirror has not seen yet) or
    `{"create": doi}`. Three outcomes rather than two because the middle one is
    the case this script used to get wrong: a record pushed since the last
    refresh has no citation key, is absent from `library.bib`, and would have
    been reported as "not in the library" -- inviting a second record for a
    paper Zotero already held.
    """
    data = read_file(path)
    if not looks_like_pdf(data):
        return {}, "not a PDF by its bytes"
    # `has_content` and `identify` open the file again themselves, so the
    # window is still open here; a disappearance in either is still a
    # disappearance and not a defect in the paper.
    try:
        empty = not has_content(path)
    except FileNotFoundError as exc:
        raise Vanished("disappeared while its text was being read") from exc
    if empty:
        return {}, ("no readable text -- a scan filed silently becomes a paper "
                    "that cannot be quoted and looks complete")
    if forced_item:
        return {"item": forced_item}, "named with --item"
    if forced_key:
        return {"citekey": forced_key}, "named with --key"
    try:
        # `read_sidecar` is called HERE rather than inferred from `how`, and
        # reused below. `how.startswith("sidecar ")` would be testing one
        # spelling of a thing instead of the thing, which is the mistake this
        # repo has already made with `keymap[...]` and with `from mirror
        # import`. The sidecar file is the authority on whether there is one.
        side = read_sidecar(path)
        msg, doi, how = identify(path)
    except FileNotFoundError as exc:
        raise Vanished("disappeared while it was being identified") from exc
    except RuntimeError as exc:
        # A sidecar that is not valid JSON, or has no title. Uncaught, this
        # took the whole sweep down with a traceback -- under `--yes`, mid
        # loop, after earlier files had already been uploaded. One unreadable
        # sidecar is a fact about ONE file, so it refuses that file by name
        # and the rest of the run proceeds, the way `Vanished` already does.
        return {}, str(exc)
    if not msg:
        return {}, f"could not identify it ({how})"
    # The first-page title check inside `identify` has already run; nothing
    # below relaxes it, and nothing below runs if it refused.
    label = f"{how}: {doi or title_of(msg)[:60]}"
    citekey = existing_document(out, doi, title_of(msg))
    if citekey:
        return {"citekey": citekey}, label
    hit = (doi_index or {}).get(norm_doi(doi)) if doi else ""
    if hit:
        return {"item": hit}, label + " -- in Zotero but not yet in library.bib"
    if not doi and side is None:
        # Reports `how`, and that sentence is now TRUE. It used to assert "by
        # title alone" over a file whose metadata was hand-written in a
        # sidecar and read correctly -- calling the stronger warrant the
        # weaker one, and sending `library` to look for a sidecar that was not
        # being read when it was being read and rejected downstream.
        return {}, (f"{how}: {title_of(msg)[:60]!r} -- no record holds it, and "
                    "a record cannot be created without a DOI or a sidecar")
    if not may_create:
        return {}, (f"identified as {doi or title_of(msg)[:60]!r} but no record "
                    "holds it, and --no-create was given")
    if side is not None:
        # **THE SIDECAR WINS, including when it carries a DOI**, and
        # `from_doi` is not called. Cameron's answer, 2026-12-23.
        #
        # The rule that sends record metadata through `from_doi` exists so
        # nothing re-reads a Crossref date-part and files an Advance Access
        # paper under its online year. There is no Crossref message here and
        # no date-part to misread: a hand-written year is a stated year. The
        # cost is that a sidecar carrying a DOI but no `year` creates a record
        # with no date -- loud in the dry run as `date : (none)`, which is the
        # right kind of cost for this to have.
        #
        # **`library`'s argument for it is better than the one from the docs,
        # and it is the one to keep.** This library has a documented class of
        # records whose publisher metadata holds only the FIRST author, stale
        # Elsevier. That is exactly who hand-writes a sidecar for a paper that
        # DOES have a DOI -- and overriding their fields with the lookup they
        # were working around inverts the point of writing one.
        #
        # The duplicate checks above are unaffected and still run FIRST, so a
        # sidecar whose DOI the mirror or Zotero already holds attaches to
        # that record rather than minting a second one. Nothing here relaxes
        # that, and it is what keeps "the sidecar wins" from meaning "the
        # sidecar gets its own copy".
        return ({"create_doc": sidecar_doc(side)},
                label + " -- NEW record from the sidecar")
    return {"create": doi}, label + " -- NEW record"


def filed_dir() -> Path:
    """Where a PDF goes once Zotero holds it.

    **Outside the mirror, which is the whole point.** `<out>/inbox/` is inside
    the Syncthing tree, so a filed PDF that stays there is copied to every
    laptop forever -- `library` measured over 100 MB of finished work in one
    week. `<out>/pdf/` is no better: it syncs too, and it is the refresh's
    archive namespace, so dropping files there the refresh did not put there
    invites a later run to reason about them.

    The cache column in CLAUDE.md's table exists for exactly this reason:
    fetched PDFs live
    outside the library so that having one does not sync it everywhere.
    """
    return Path.home() / ".cache" / "offprint" / "filed"


def paired_sidecars(files) -> set:
    """Names of the `.json` files in `files` that belong to a PDF in `files`.

    A sidecar is metadata FOR the PDF beside it, never a candidate for filing
    in its own right. The inbox glob is `glob("*")`, so until 0.73.0 every
    sidecar was planned, refused as `not a PDF by its bytes`, and counted in
    `skipped` -- the documented grey-literature procedure required putting a
    file in the inbox that the inbox then complained about, on every run.

    **Paired by NAME, not by content.** Whether the JSON parses is the PDF's
    problem and is reported against the PDF, where a person can act on it; a
    pairing that depended on parsing would make a broken sidecar vanish from
    the listing instead. A stray `.json` with no PDF beside it is NOT paired
    and is still reported, because that one really is something nobody has
    accounted for.
    """
    stems = {p.stem for p in files if p.suffix.lower() == ".pdf"}
    return {p.name for p in files
            if p.suffix.lower() == ".json" and p.stem in stems}


def retire_filed(path: Path, keep: bool) -> str:
    """Move a PDF out of the inbox once its work is done. Never deletes.

    An inbox stops being a work queue the moment finished items stay in it.
    `library` could not tell a fresh drop from an already-filed one without a
    full 2,758-item dry run, and waited out a settle loop on a count that was
    already wrong.

    A name collision is suffixed rather than overwritten: two different PDFs
    can arrive under one publisher's download name, and the second is not
    evidence about the first.
    """
    if keep:
        return ""
    dest = filed_dir() / path.name
    if dest.exists():
        stem, suf, n = dest.stem, dest.suffix, 2
        while dest.exists():
            dest = filed_dir() / f"{stem}-{n}{suf}"
            n += 1
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
        # shutil.move, NOT Path.replace. `os.replace` cannot cross a filesystem
        # boundary, and the normal path for an agent-fetched paper is exactly
        # that: named on the command line from a scratch directory on tmpfs,
        # archived to `~/.cache`. `library` hit `[Errno 18] Invalid cross-device
        # link` six times before reporting it, every one of them on a run whose
        # UPLOAD had succeeded -- so the only thing this defect produced was a
        # frightening message attached to work that was done. shutil.move falls
        # back to copy+unlink when the rename fails.
        #
        # The copy direction is the safe one if it is interrupted: the source
        # stays in inbox/ and a partial file is left in filed/, so the paper is
        # never the thing that goes missing. Still a move, so the docstring's
        # "never deletes" holds -- nothing is removed that was not first placed.
        shutil.move(str(path), str(dest))
    except OSError as exc:          # a read-only mount, a full disk
        return f"could not move {path.name} out of inbox/: {exc}"
    # THE SIDECAR'S WORK IS DONE WHEN THE PDF'S IS, so it leaves too. Left
    # behind it is an orphan in the Syncthing tree that `still_needing_a_person`
    # reports on every subsequent run -- the midden this function exists to
    # stop making, rebuilt one file at a time.
    #
    # After the PDF and never before: if the PDF could not move, the pair has
    # not been filed and the sidecar must stay with it. It follows the PDF's
    # collision suffix rather than taking its own, so the two keep the same
    # stem in `filed/` and are still recognizable as a pair.
    side = path.with_suffix(".json")
    if side.exists():
        try:
            shutil.move(str(side), str(dest.with_suffix(".json")))
        except OSError as exc:
            return (f"{path.name} was filed, but its sidecar {side.name} could "
                    f"not be moved out of inbox/: {exc}")
    return ""


def still_needing_a_person(out: Path, handled: set) -> list[str]:
    """What this run did NOT deal with -- not simply what is still on disk.

    Reading the directory made the closing line say the opposite of what it
    was for: under `--keep-inbox` every successfully filed PDF stays put by
    request, and each was then reported as needing a person. `library` saw it
    on an already-attached file it had asked to keep.

    Subtracting what was handled is right whether or not anything moved.
    Testing the flag instead would drop the line entirely under
    `--keep-inbox`, which is the one case where the genuinely unhandled files
    are hardest to pick out of a full directory by eye.
    """
    here = [p for p in (out / "inbox").glob("*")
            if p.is_file() and not p.name.startswith(".")]
    paired = paired_sidecars(here)
    return sorted(p.name for p in here
                  if p.name not in paired
                  and p.name not in handled)


def inbox_plan_path(out: Path) -> Path:
    """Where a dry run records what it showed a human.

    In `.mirror/` with the rest of the bookkeeping, because it describes the
    inbox of this mirror and travels with it.
    """
    return mirror_state_dir(out) / "inbox-plan.json"


def plan_record(path: Path, plan: dict) -> dict:
    """One file's entry in that record: its bytes and its decision.

    The md5 rather than a size or an mtime, because the question is whether
    this is the same file, and a replaced download can be either of those and
    not the same file.
    """
    return {"md5": hashlib.md5(read_file(path)).hexdigest(),
            "plan": dict(plan)}


def write_inbox_plan(out: Path, files: dict, no_create: bool,
                     local: bool = False) -> Path:
    """Record the approved list, and the flags that change what approving means.

    `local` is here for the same reason `no_create` is, and it matters more:
    `--no-create` changes whether a record is made, `--local` changes **where
    the bytes go**. A dry run read as "upload these to Zotero", executed with
    `--local`, would put them somewhere else entirely -- and the general rule
    this file already states is that if the live run can derive a different
    outcome from the same command, it owes the human the difference rather than
    the action.
    """
    path = inbox_plan_path(out)
    save_json(path, {"version": __version__, "no_create": no_create,
                     "local": local, "files": files})
    return path


def plan_departure(path: Path, plan: dict, approved: dict) -> str:
    """Why this file is not what the dry run showed, or '' if it is.

    `--yes` means "do what I just read", and over a directory that sentence has
    a gap in it: the directory can change between the reading and the doing. On
    2026-10-14 it did -- a non-paper PDF landed in `<out>/inbox/` between a dry
    run and its `--yes`, was filed, and had to be deleted out of Zotero by hand,
    leaving an orphaned extract behind. Nothing in the output of either run was
    wrong; the two runs simply described different sets of files.

    So the approval is for a LIST, never for a directory, and this is the
    comparison that makes that true. A file that is new, whose bytes have
    changed, or whose decision has changed since the human read it is reported
    and left alone -- never filed on the strength of an approval given to
    something else.
    """
    was = approved.get(path.name)
    if was is None:
        return "not in the dry run -- it appeared afterwards"
    now = hashlib.md5(read_file(path)).hexdigest()
    if was.get("md5") != now:
        return "its bytes have changed since the dry run"
    before, after = was.get("plan") or {}, dict(plan)
    if before != after:
        return (f"the dry run would have done {before or 'nothing'}, "
                f"and now it would do {after or 'nothing'}")
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="File a downloaded PDF into the Zotero record it belongs to.")
    ap.add_argument("files", nargs="*", type=Path,
                    help="PDFs to file; default is everything in <out>/inbox/")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="mirror directory")
    ap.add_argument("--key", help="file ONE named PDF under this citation key, "
                                  "skipping identification")
    ap.add_argument("--item", help="file ONE named PDF onto this Zotero item key, "
                                   "skipping identification -- for a record with "
                                   "no citation key yet")
    ap.add_argument("--no-create", action="store_true",
                    help="refuse a paper no record holds, instead of creating "
                         "the record for it")
    ap.add_argument("--local", action="store_true",
                    help="create the Zotero RECORD but keep the PDF on this "
                         "machine instead of uploading it. The next refresh "
                         "names and extracts it; promote it to Zotero later "
                         "with --key.")
    ap.add_argument("--keep-inbox", action="store_true",
                    help="leave filed PDFs in <out>/inbox/ instead of moving "
                         "them to ~/.cache/offprint/filed/")
    ap.add_argument("--yes", action="store_true",
                    help="actually create and upload; without it this is a dry "
                         "run. Over <out>/inbox/ it files only what the last "
                         "dry run listed")
    ap.add_argument("--version", action="version", version=f"offprint {__version__}")
    args = ap.parse_args()

    if args.key and args.item:
        ap.error("--key and --item both name the record; give one")
    if (args.key or args.item) and len(args.files) != 1:
        ap.error("--key/--item names one record, so give exactly one file with it")
    files = args.files or sorted(p for p in (args.out / "inbox").glob("*")
                                 if p.is_file() and not p.name.startswith("."))
    # A sidecar is not a candidate; it is metadata for the PDF beside it.
    # Only the SWEEP drops them: naming a file on the command line is its own
    # approval, and a `.json` named there gets the ordinary "not a PDF by its
    # bytes", which is the honest answer to having asked for it by name.
    if not args.files:
        paired = paired_sidecars(files)
        files = [f for f in files if f.name not in paired]
    if not files:
        print(f"Nothing in {args.out / 'inbox'}.")
        return 0

    # Named files are their own approval; a directory is not. Only the sweep of
    # <out>/inbox/ is checked against what a dry run showed, and only it records
    # one -- see `plan_departure`.
    sweep = not args.files
    approved = {}
    if args.yes and sweep:
        saved = load_json(inbox_plan_path(args.out), {})
        approved = saved.get("files") or {}
        if not approved:
            die(f"nothing approved: {inbox_plan_path(args.out)} holds no dry "
                "run. Run without --yes, read what it would do, then re-run "
                "with --yes.")
        if bool(saved.get("no_create")) != bool(args.no_create):
            die("--no-create differs from the dry run that was approved, so "
                "the approval does not describe this run. Re-run the dry run "
                "with the flags you mean.")
        if bool(saved.get("local")) != bool(args.local):
            die("--local differs from the dry run that was approved, and it "
                "decides whether these PDFs go to Zotero or stay on this "
                "machine. The approval does not describe this run. Re-run the "
                "dry run with the flags you mean.")

    api_key, user_id = load_zotero_credentials()
    z = Zotero(api_key, user_id)
    writer = ZoteroWriter(z)

    # SAY WHICH OF THE TWO THIS RUN IS, in the header, every time. `--local`
    # changes what the word "filing" means -- the record still goes to Zotero
    # and the PDF deliberately does not -- and a reader who skims the header
    # and sees "filing" has no way to tell afterwards which kind of run wrote
    # the output they are reading.
    what = "filing" if args.yes else "DRY RUN -- nothing is created or uploaded"
    print(f"offprint {__version__} zotero_inbox: {what}")
    if args.local:
        print(f"  --local: the Zotero RECORD only. PDFs stay on this machine "
              f"in {pdf_store()} and are NOT uploaded.")
    print(f"  {len(files)} file(s)\n")

    # Asked once, before the loop, and only when identification might need it.
    doi_index = {}
    if not (args.key or args.item):
        doi_index = zotero_doi_index(z)

    filed = skipped = created = retired = 0
    # Names this run dealt with: uploaded, or found byte-identical to an
    # attachment the record already holds. Both are done, whether or not the
    # file was then moved.
    handled: set[str] = set()
    recorded = {}
    for path in files:
        # ONE guard for the whole iteration, because the inbox file is
        # read five times across it -- twice after a Zotero record may
        # already have been created. `Vanished` is raised only by this
        # script's own reads, so nothing a network failure does can be
        # reported here as a file that went away.
        try:
            plan, why = plan_one(args.out, path, args.key or "", args.item or "",
                                 doi_index, not args.no_create)
            if sweep and not args.yes:
                recorded[path.name] = plan_record(path, plan)
            if args.yes and sweep:
                drift = plan_departure(path, plan, approved)
                if drift:
                    print(f"  ! {path.name}: {drift}; not filed")
                    skipped += 1
                    continue
            if not plan:
                print(f"  ! {path.name}: {why}")
                skipped += 1
                continue

            citekey = plan.get("citekey", "")
            item_key = plan.get("item", "")
            if citekey:
                item_key = zotero_key_for(args.out, citekey)
                if not item_key:
                    print(f"  ! {path.name}: {citekey} has no zotero: entry in "
                          "citekeys.json")
                    skipped += 1
                    continue

            if plan.get("create") or plan.get("create_doc"):
                # Nothing exists to check the bytes against, so the duplicate test
                # below is skipped for this branch alone -- a record created in this
                # same loop iteration cannot already hold the file.
                print(f"  {'+' if args.yes else 'would create'} a record for "
                      f"{path.name}  [{why}]")
                # Built in both modes, from the same function, so what a dry run
                # shows is what a live run sends -- not a description of it.
                item, dropped = (record_from_doc(plan["create_doc"])
                                 if plan.get("create_doc")
                                 else record_for(plan["create"]))
                unread = (unread_sidecar_keys(plan["create_doc"])
                          if plan.get("create_doc") else [])
                describe_item(item, dropped + [
                    f"{k}={plan['create_doc'][k]!r} (nothing in the sidecar "
                    f"format reads a {k!r}, so it was never carried)"
                    for k in unread])
                if not args.yes:
                    filed += 1
                    created += 1
                    continue
                item_key = create_item(z, item)
                created += 1
                print(f"      created record {item_key}")
            else:
                data = read_file(path)
                children = z.paged(f"items/{item_key}/children", quiet=True)
                dup = already_attached(children, data)
                if dup:
                    label = citekey or item_key
                    # Byte-identical to something the record already holds, so
                    # this file's work is done even though this run did not do
                    # it. Leaving it is what turns an inbox into a midden.
                    note = retire_filed(path, args.keep_inbox) if args.yes else ""
                    moved = args.yes and not args.keep_inbox and not note
                    print(f"  = {path.name}: already attached to {label} as {dup}"
                          + ("; moved out of inbox/" if moved else ""))
                    if note:
                        print(f"      ! {note}")
                    retired += bool(moved)
                    handled.add(path.name)
                    skipped += 1
                    continue
                n_existing = len(storage_attachments(children))
                print(f"  {'+' if args.yes else 'would add'} {path.name} -> "
                      f"{citekey or item_key} ({item_key}), attachment "
                      f"{n_existing + 1}  [{why}]")
                if not args.yes:
                    filed += 1
                    continue

            data = read_file(path)

            if args.local:
                # DIGEST WITHOUT UPLOADING. The record is in Zotero -- that is what
                # says "I found this paper at least once" -- and the bytes stay on
                # this machine, because Zotero's storage will not hold ten thousand
                # of them.
                #
                # It parks under the RECORD ID, not the citation key, even when a
                # key is already known. A key is minted once by `assign_citekeys`
                # and the refresh is the only thing that mints it; naming the file
                # here for a record created forty seconds ago would mean this
                # script deciding a key, which is the second authority
                # `zotero_push.py` refuses to become. `promote_pending` renames it
                # the moment the refresh has named the paper.
                #
                # COPIED, THEN RETIRED, never moved directly: `retire_filed` is
                # what takes the original out of inbox/, and it must not run until
                # the store copy is readable. The order here is the same rule as
                # "only after the upload is confirmed" below -- the file does not
                # leave the one place it is until it is somewhere else.
                # A paper whose key is ALREADY minted skips the pending step
                # entirely and lands at its final name. The pending area exists for
                # the one case that needs it -- a record so new that no refresh has
                # named it -- and routing a known key through it would mean a
                # rename nobody needed and a window where the file is under a name
                # no reader would look for.
                if citekey:
                    store = pdf_store()
                    store.mkdir(parents=True, exist_ok=True)
                    target = store / f"{citekey}.pdf"
                else:
                    pending = pending_store()
                    pending.mkdir(parents=True, exist_ok=True)
                    target = pending / store_pending_name(qualify(item_key, "zotero"))
                if target.exists() and target.read_bytes() == data:
                    print(f"      already in the local store as {target.name}")
                elif target.exists():
                    print(f"      ! {target.name} is already pending with different "
                          "bytes -- not overwritten, resolve by hand")
                    skipped += 1
                    continue
                else:
                    target.write_bytes(data)
                    print(f"      kept {len(data):,} bytes locally as {target}")
                    if citekey:
                        print(f"      NOT uploaded to Zotero. The next refresh "
                              f"extracts it; promote it later with "
                              f"`zotero_inbox.py --key {citekey} {target}`")
                    else:
                        print(f"      NOT uploaded to Zotero. Run a refresh to name "
                              f"and extract it; promote it later with "
                              f"`zotero_inbox.py --key <citekey> "
                              f"{pdf_store()}/<citekey>.pdf`")
                filed += 1
                handled.add(path.name)
                note = retire_filed(path, args.keep_inbox)
                if note:
                    print(f"      ! {note}")
                else:
                    retired += not args.keep_inbox
                continue

            # A record with no citation key yet has nothing to name the file after,
            # so it keeps the name the human downloaded it under. The next refresh
            # archives it under the stem, and zotero_attach.py can rename it later;
            # inventing a key here would be a second authority for the one thing
            # that must have exactly one.
            fname = f"{citekey}.pdf" if citekey else path.name
            att = create_attachment(z, item_key, fname, "application/pdf")
            auth = writer.authorize(att, fname, data, int(path.stat().st_mtime * 1000))
            if not auth.get("exists"):
                writer.put_bytes(auth, data)
                writer.register(att, auth["uploadKey"])
            filed += 1
            print(f"      uploaded {len(data):,} bytes as {att}")
            # Only after the upload is confirmed. A move before this point would
            # take the file out of reach of a retry.
            handled.add(path.name)
            note = retire_filed(path, args.keep_inbox)
            if note:
                print(f"      ! {note}")
            else:
                retired += not args.keep_inbox
        except Vanished as exc:
            print(f"  ! {path.name}: {exc}")
            skipped += 1

    print(f"\n{'filed' if args.yes else 'would file'}: {filed}, "
          f"records {'created' if args.yes else 'to create'}: {created}, "
          f"skipped: {skipped}")
    if retired:
        print(f"{retired} file(s) moved out of inbox/ to {filed_dir()} -- "
              f"Zotero holds them, and inbox/ syncs to every machine.")
    # Say what is LEFT and why. "skipped: 2" on a clean run reads as two
    # things that failed; a leftover is only obviously deliberate if the run
    # says it is.
    #
    # The list is what this run did NOT deal with -- not simply what is still
    # on disk. Reading the directory made the line say the opposite of what it
    # was for under `--keep-inbox`, where every successfully filed PDF stays
    # put by request and was then reported as needing a person. Subtracting
    # what was handled is right whether or not anything moved, which testing
    # the flag would not be: that would drop the line entirely in the one case
    # where the genuinely unhandled files are hardest to pick out by eye.
    if args.yes and sweep:
        left = still_needing_a_person(args.out, handled)
        if left:
            print(f"\n{len(left)} file(s) still in inbox/, needing a person:")
            for name in left[:10]:
                print(f"  {name}")
            if len(left) > 10:
                print(f"  ... and {len(left) - 10} more")
    if not args.yes:
        print("\nDry run. Nothing was created and nothing was uploaded.")
        if sweep:
            plan_file = write_inbox_plan(args.out, recorded, args.no_create,
                                         args.local)
            print(f"The {len(recorded)} file(s) above are recorded in "
                  f"{plan_file}. "
                  "A later --yes files those and refuses anything that has "
                  "appeared or changed since.")
        if created:
            print("Check the records above before re-running with --yes: once "
                  "created, removing one is zotero_delete.py and it has no undo.")
    elif filed:
        print("\n<out>/pdf/ does not have these yet: the archive catches up on "
              "the next refresh, which fetches them back from Zotero.")
        if created:
            print("A record created here has NO citation key until a refresh "
                  "assigns one.")
        # NOT --only. Measured 2026-10-05: --only one record 199.4s against a
        # full refresh 203.1s, because skipping an unchanged attachment costs
        # nothing. Suggesting it here would be advice that buys 2% and reads
        # like it buys an hour -- and for a record just created it cannot even
        # be written, since the citation key does not exist yet.
        print("\nNow refresh, which assigns the citation key and extracts the "
              "text:\n  uv run --script zotero_source.py --refresh")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except requests.HTTPError as exc:
        die(str(exc))
