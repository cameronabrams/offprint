#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31", "pymupdf>=1.24"]   # pymupdf only to page-count a cached PDF
# ///
"""
get_pdf.py -- get one paper's actual PDF, on demand.

The mirror keeps extracted text, not PDFs. That is the right default: text is
searchable and quotable. But extraction drops figures, structures and table
layout, so sometimes the real document is the thing you need -- to look at a
deposited structure, read a figure, or check a table.

**Four sources, in this order, and only the last needs an account.**

0. **This machine's own PDF store**, `~/.local/share/offprint/pdf`
   (`OFFPRINT_PDF_STORE` overrides it). First, and not for speed: since 0.53.0
   a paper can be digested without its PDF ever going to Zotero, and for those
   papers this directory holds the only copy that exists anywhere. An order
   that reached the network first would turn "the file is right here" into an
   authentication error and then a 404 with nothing behind it. Served **in
   place**, like the archive and for the same reason -- these bytes are
   somebody's only copy and are not this script's to move.

   On another machine they are simply unreachable, and that is reported by
   name. A record with no attachment used to mean one thing -- deleted from the
   account, extract possibly the last copy -- and now usually means the
   opposite, so the two are never printed as one sentence.
1. The local cache, from an earlier fetch.
2. **`<out>/pdf/`, the archive**, when there is one. No network, no
   credentials, no account, and the file is served **in place** -- it belongs to
   the mirror and this script does not copy, move or quarantine it.
   **On this library it is empty**: the archive was deleted on 2026-10-02 once
   every attachment was verified present in Zotero, having been a transit buffer
   for the migration rather than a durable store. The branch stays because it is
   free and is right wherever an archive does exist.
3. Zotero, for anything the archive does not have yet. A paper filed today is
   the case: `zotero_inbox.py` uploads to Zotero and the archive catches up on
   the next refresh, so between the two it exists only in Zotero.

The retired backend's path is gone. It went with the account on 2026-10-02,
and a fallback that always fails is worse than none -- it turns "this paper is
not in the archive" into an authentication error.

    uv run --script get_pdf.py Muller2020Yield
    uv run --script get_pdf.py --search "packed bed"      # find the key first
    uv run --script get_pdf.py Bird2021Transport --open   # and open it

The PDF lands in a local cache OUTSIDE the mirror folder, so fetching one does
not push it out to every machine the mirror syncs to. The path is printed on
stdout; hand it to whatever wants to read it.
"""

from __future__ import annotations

import argparse
import os
import difflib
import math
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    from mirror import DEFAULT_OUT, load_json, mirror_state_dir, pdf_store
    from zotero import Zotero, load_zotero_credentials
except ImportError:
    sys.exit("get_pdf.py must sit in the same folder as mirror.py")

import requests


def cache_dir() -> Path:
    if os.name == "nt":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    else:
        base = Path(os.environ.get("XDG_CACHE_HOME", Path.home() / ".cache"))
    # Prefer the tool's own name; keep using the directory the cache was built
    # under for as long as anything is in it. **This is not cosmetic.** 536 MB
    # across 251 files sits under the old name, many of them behind paywalls
    # that cannot be fetched again, and a hard switch would not error -- it
    # would find an empty cache and re-download in silence.
    #
    # **The question is where the files ARE, not whether the new directory
    # exists.** A first version asked `not new.is_dir()`, and `--dest` takes an
    # arbitrary path: one run pointed at `<cache>/offprint/pdf` would have
    # created it, flipped the fallback off permanently, and made every one of
    # those files invisible -- the exact failure the fallback is here to
    # prevent, armed by a directory nobody meant as a decision. `library`
    # caught it. Reading the old directory instead means the flip happens when
    # and only when it is emptied, which is the end this is for: a deletion,
    # not a permanent accommodation.
    new, old = base / "offprint" / "pdf", base / "mendeley-mirror" / "pdf"
    if old.is_dir() and any(old.iterdir()):
        return old
    new.mkdir(parents=True, exist_ok=True)
    return new


def extract_says_local(out: Path, key: str) -> bool:
    """Whether this paper's extract says its PDF was kept off Zotero.

    Reads the extract rather than the account, because the account is exactly
    what is unavailable when this question matters -- on a laptop, offline, or
    for a record whose attachment listing is empty for either of two reasons.

    **An absent `pdf:` field reads as `zotero`**, which is what it means: every
    extract written before 2026-12-01 was made from an attachment that was in
    the account at the time, and those files are not rewritten to add a field.
    So this answers False for them, and the caller's message stays the one that
    was right for the whole library until this flag existed.
    """
    path = out / "text" / f"{key}.md"
    try:
        head = path.read_text(encoding="utf-8", errors="replace")[:1200]
    except OSError:
        return False
    # Front matter only: the body of a paper about local storage must not be
    # able to answer a question about where its own bytes are.
    if not head.startswith("---"):
        return False
    front = head.split("\n---", 1)[0]
    return any(line.strip() == "pdf: local" for line in front.splitlines())


def archive_index(pdf_dir: Path) -> dict:
    """`stem -> path` from ONE listing of `<out>/pdf/`.

    A stem is `<citekey>` or `<citekey>-N`, and whatever suffix the attachment
    was archived under -- `.pdf` for 2,739 of them and `.cif`, `.pdb`, `.avi`
    or one mangled `.-_charmm_g` for the rest. Built by listing rather than by
    probing candidate names, because here the question is "what is there", and a
    single pass answers it for every key at once.
    """
    idx: dict = {}
    if not pdf_dir.is_dir():
        return idx
    for path in pdf_dir.iterdir():
        if not path.is_file() or not path.stat().st_size:
            continue
        stem = path.name[:len(path.name) - len(path.suffix)] if path.suffix else path.name
        idx.setdefault(stem, path)
    return idx


def zotero_files(z: Zotero) -> list:
    """Every attachment in the library, shaped like the `/files` rows the
    refresh already consumes.

    One bulk call, which is what `attachment_inventory` was built around: asking
    per document is the difference between a sweep somebody repeats and a sweep
    nobody runs twice. `itemType=attachment` is the direct analogue of `/files`,
    and `parentItem` of `document_id`.
    """
    rows = []
    for a in z.paged("items", quiet=True, itemType="attachment"):
        d = a.get("data") or {}
        if d.get("linkMode") not in ("imported_file", "imported_url"):
            continue
        rows.append({"id": a.get("key"), "document_id": d.get("parentItem"),
                     "mime_type": d.get("contentType") or "",
                     "file_name": d.get("filename") or ""})
    return rows


def zotero_pdfs_for(z: Zotero, item_key: str) -> list:
    """The storage attachments on one record, as `/files`-shaped rows."""
    rows = []
    for c in z.paged(f"items/{item_key}/children", quiet=True):
        d = c.get("data") or {}
        if d.get("linkMode") in ("imported_file", "imported_url"):
            rows.append({"id": c.get("key"), "mime_type": d.get("contentType") or "",
                         "file_name": d.get("filename") or ""})
    return rows


def search_index(out: Path, needle: str) -> list[tuple[str, str]]:
    """Grep the mirror's index for a title, author, or DOI fragment."""
    index = out / "index.md"
    if not index.exists():
        sys.exit(f"No index at {index} -- run mirror.py first.")
    hits = []
    for line in index.read_text(encoding="utf-8").splitlines():
        if not line.startswith("| `"):
            continue
        if needle.lower() in line.lower():
            cells = [c.strip() for c in line.strip("|").split("|")]
            hits.append((cells[0].strip("`"), " · ".join(cells[1:4])))
    return hits


def split_attachment(key: str) -> tuple[str, int]:
    """'Abrams2012Fly-2' -> ('Abrams2012Fly', 2); a plain key -> (key, 1).

    The mirror writes the first attachment as text/<key>.md and every later one
    as text/<key>-N.md, so those names are already in front of anyone reading the
    library -- but this script only ever resolved the bare key, and rejected
    `<key>-2` as unknown. That mattered more than a missing convenience:
    Brenner1990Empirical's FIRST attachment is a one-page errata sheet carrying
    someone else's erratum, and the 14-page paper is the second. Following the
    extract's own instruction to check a quotation against the rendered page
    served a different paper's document, and a plausible-looking one.
    """
    m = re.fullmatch(r"(.+)-(\d+)", key)
    if m and int(m.group(2)) >= 2:
        return m.group(1), int(m.group(2))
    return key, 1


def choose_attachment(pdfs: list, out: Path, key: str, nth: int) -> tuple[dict | None, str]:
    """Which of a document's PDFs is the one `key` names.

    **The extract names its own attachment, so ask it first.** Position is a
    guess; `attachment:` in the front matter is the refresh's own record of
    which file it read, and matching on it is exact. Only when the extract does
    not say -- or names something this listing does not contain -- does this
    fall back to order.

    `library`, 2026-12-17: `get_pdf.py Lee2024Optimization-2` returned the
    9-page article rather than the 137-page supporting information, byte for
    byte identical to the unsuffixed key, and the same on `Kern2014Lipid-2` at
    another publisher. **No supporting information was reachable at all**,
    while the folder's own rule is to read structures and tables off the
    rendered page -- which is precisely what an SI holds. The ordering guess
    was the whole cause, and the answer was sitting in the extract the caller
    had already been given.

    Position is still a guess when it is reached. The refresh numbers
    attachments from a bulk /files listing while this script asks
    /files?document_id=, and nothing promises the two agree.

    **This docstring used to claim it preferred the attachment whose page count
    matched the extract, and the body never did that** -- it has always been the
    one `return pdfs[nth - 1]` below. `library` hit the consequence on
    2026-12-16: `get_pdf.py Kim2018Insight-2` served the 9-page main article
    instead of the 6-page supplement. A function promising the very check that
    would have caught the bug it was written for is this repo's standing
    failure shape, in the worst place for it -- the page a reader opens to find
    out whether the choice can be trusted.

    The promise is now kept where it is actually possible to keep it. A page
    count needs the BYTES, and the listing carries none, so the resolution
    happens after a download: see `pages_match_elsewhere`. What is left here is
    the guess, and it says so.
    """
    if not pdfs:
        return None, "no PDF attached"
    recorded = extract_attachment(out, key)
    if recorded:
        for f in pdfs:
            if str(f.get("id")) == recorded:
                return f, f"attachment {recorded}, named by the extract"
        # Recorded and NOT in the listing. Worth saying rather than silently
        # guessing: the attachment was replaced or removed since the extract
        # was written, which is a different situation from never knowing.
        if nth <= len(pdfs):
            return (pdfs[nth - 1],
                    f"attachment {nth} of {len(pdfs)} by position -- the extract "
                    f"names {recorded}, which this record no longer lists")
    if nth > len(pdfs):
        return None, f"has only {len(pdfs)} PDF attachment(s), so there is no -{nth}"
    # The listing carries no page count, so position is all there is to go on
    # here. It is CHECKED after the download, against the extract's own markers,
    # and REPAIRED there too -- which is the only point at which the two can
    # actually be compared.
    return pdfs[nth - 1], f"attachment {nth} of {len(pdfs)}"


NEAR = 0.98      # two extracts this alike are one paper, not two

# Placeholder pagination, as a proof or galley carries it before the page numbers
# are assigned: "xxx-xxx", "XXXX, XXX, 000-000". Built from the forms actually
# present in this library rather than guessed -- 14 extracts carry one.
PROOF_PAGES = re.compile(r"(?:[xX]{3,}\s*[-\u2013\u2014]\s*[xX]{3,})"
                         r"|(?:\b0{3}\s*[-\u2013\u2014]\s*0{3}\b)"
                         r"|(?:XXXX,\s*XXX)")


def is_proof(body: str) -> int:
    """How many placeholder page ranges an extract carries; 0 for a published one.

    The difference that decides what may be CITED. Abrams2012Fly's two extracts
    are 98.34% alike and differ, essentially, in three places: xxx -> 547,
    xxx-xxx -> 114-119, xxxx -> 10 August 2012. One is the accepted proof and the
    other the version of record. Telling a reader they are near-duplicates and
    stopping there invites them to cite the copy that has no page numbers.
    """
    return len(PROOF_PAGES.findall(body))


def extract_body(path: Path) -> str:
    """An extract's text from the first page marker on, without its front matter.

    The front matter names the key, so <key>-2.md and <key>.md always differ as
    bytes even when they came from the same PDF. Comparing bodies is what tells a
    genuine second document from the same file attached twice.
    """
    t = path.read_text(encoding="utf-8", errors="replace")
    i = t.find("<!-- p. 1 -->")
    return t[i:] if i >= 0 else t


def local_extracts(out: Path, by_key: dict) -> dict:
    """{citekey: [1, 2, ...]} -- which attachment numbers the mirror has written."""
    found: dict[str, list] = {}
    for path in sorted((out / "text").glob("*.md")):
        stem = path.stem
        if stem in by_key:                 # a key that merely ends in -N is a key
            found.setdefault(stem, []).append(1)
            continue
        base, n = split_attachment(stem)
        if base in by_key:
            found.setdefault(base, []).append(n)
    return {k: sorted(set(v)) for k, v in found.items()}


def attachment_inventory(files: list, out: Path, by_key: dict, keys: list) -> int:
    """Report attachments held per key against extracts written, downloading none.

    One bulk /files call answers this for the whole library. The alternative --
    asking per document, or fetching to find out -- is 72 requests to learn
    something the account will tell you in one, which is the difference between a
    sweep somebody repeats and a sweep nobody runs twice.

    Two things it finds, and they are different problems:

    * ORPHAN: the mirror wrote text/<key>-N.md but the library no longer reports
      that many attachments. The extract may be the ONLY remaining copy of that
      document, so it must not be treated as regenerable.
    * DUPLICATE: two extracts of one record with the same body. The same file
      attached twice; nothing is lost by ignoring it, and a search hits the paper
      twice. NEAR-DUPLICATE is the same thing where the two differ slightly, as
      two scans of one article do; it is a prompt to look, not a verdict.
    * NO BASE: the first attachment produced no extract at all, so text/<key>.md
      does not exist and only <key>-2 onward do. Such a record appears in
      index.md and library.bib but in no extraction report.
    """
    extracts = local_extracts(out, by_key)
    if keys:
        extracts = {k: v for k, v in extracts.items() if k in keys}
    doc_to_key = {v: k for k, v in by_key.items()}

    counts: dict[str, int] = {}
    for f in files:
        key = doc_to_key.get(f.get("document_id"))
        if key and "pdf" in (f.get("mime_type") or "").lower():
            counts[key] = counts.get(key, 0) + 1

    interesting = sorted(k for k, v in extracts.items() if len(v) > 1 or keys)
    orphans = dupes = near = proofs = irreplaceable = 0
    print(f"{'key':<34}{'extracts':>9}{'attachments':>13}  note")
    for key in interesting:
        have, want = counts.get(key, 0), max(extracts[key])
        notes = []
        orphaned = [n for n in extracts[key] if n > have]
        if orphaned:
            notes.append(f"ORPHAN: -{want} has no attachment in the library")
            orphans += 1
        # Compare every PAIR of extracts this record actually has, not each one
        # against the base. Shan2011How has no base -- its first attachment was
        # not a PDF -- so a base-anchored comparison examined nothing and its two
        # extracts of the same paper went unflagged.
        present = [(n, out / "text" / (f"{key}.md" if n == 1 else f"{key}-{n}.md"))
                   for n in extracts[key]]
        present = [(n, f) for n, f in present if f.exists()]
        if 1 not in [n for n, _ in present]:
            notes.append("NO BASE: the first attachment produced no extract")
        bodies = {n: extract_body(f) for n, f in present}
        # Pagination is checked for EVERY pair, not only near-duplicate ones.
        # Keying it off similarity was backwards: a proof and its published
        # version have different page breaks, so the markers move and the pair
        # drifts apart -- Caparco2018Effect's two extracts are 4% alike, and its
        # base is the proof. The closer the pair, the likelier a similarity test
        # catches it, which is exactly the wrong way round.
        for i, a in enumerate(sorted(bodies)):
            for b in sorted(bodies)[i + 1:]:
                pa, pb = is_proof(bodies[a]), is_proof(bodies[b])
                if (pa > 0) != (pb > 0):
                    which = "the base" if a == 1 else f"-{a}"
                    proof = which if pa else f"-{b}"
                    real = f"-{b}" if pa else which
                    notes.append(f"PAGINATION: {proof} is an unpaginated proof, "
                                 f"{real} is not -- cite {real}")
                    proofs += 1
        for i, a in enumerate(sorted(bodies)):
            for b in sorted(bodies)[i + 1:]:
                if bodies[a] == bodies[b]:
                    notes.append(f"DUPLICATE: -{b} body equals -{a}"
                                 if a != 1 else f"DUPLICATE: -{b} body equals the base")
                    dupes += 1
                else:
                    # Exact equality is not enough. Shan2011How's two extracts are
                    # the same paper at 0.9935 -- two scans of one article differ
                    # in a handful of characters, and a strict test calls them
                    # distinct. This is a prompt to look, not a verdict.
                    r = difflib.SequenceMatcher(None, bodies[a], bodies[b])
                    if r.real_quick_ratio() >= NEAR and r.quick_ratio() >= NEAR \
                            and r.ratio() >= NEAR:
                        # Floor rather than round: 0.999919 printed as "100.00%"
                        # beside an exact DUPLICATE row reads as a contradiction,
                        # and two decimals of a ratio that close is false
                        # precision anyway.
                        pct = math.floor(r.ratio() * 10000) / 100
                        which = "the base" if a == 1 else f"-{a}"
                        notes.append(f"NEAR-DUPLICATE: -{b} is {pct:.2f}% the same "
                                     f"as {which} -- check before citing both")
                        near += 1
        # The worst combination, and the reason it gets its own line. Shan2011How's
        # -3 is BOTH the orphan and the only copy with real page numbers: the
        # extract that cannot be re-fetched is the published version, and the one
        # the library still holds is the proof. Deleting the orphan would lose no
        # CONTENT -- the pair is 99.3% alike -- only the pagination, which is the
        # single thing that differs and the only reason anyone wants it.
        #
        # Which extract is orphaned is inferred from the numbering, since the
        # listing does not say. It is the best available reading and it is stated
        # as one.
        if orphaned and bodies:
            gone_citable = [n for n in orphaned if n in bodies and not is_proof(bodies[n])]
            kept_proofs = [n for n in bodies if n not in orphaned and is_proof(bodies[n])]
            if gone_citable and kept_proofs:
                notes.append(
                    f"IRREPLACEABLE: -{gone_citable[0]} appears to be both the "
                    f"orphan and the only copy with real page numbers; what "
                    f"the library still holds is the proof. Do not delete it")
                irreplaceable += 1
        print(f"{key:<34}{len(extracts[key]):>9}{have:>13}  {'; '.join(notes)}")
    print(f"\n{len(interesting)} keys examined, {orphans} orphaned, {dupes} duplicated, "
          f"{near} near-duplicate, {proofs} proof/published pairs.")
    if irreplaceable:
        print(f"{irreplaceable} of those orphans appear to be the ONLY citable copy "
              "of their paper.")

    # Pairing only decides the cases that HAVE a pair. A proof filed on its own
    # reads as an ordinary paper, and its front matter invites a reader to cite
    # page markers that are not the journal's pages. This needs no network, so
    # it costs nothing to say here.
    alone = []
    for path in sorted((out / "text").glob("*.md")):
        n = is_proof(extract_body(path))
        if n:
            alone.append((path.stem, n))
    if alone:
        print(f"\nExtracts carrying placeholder pagination ({len(alone)}). Their page"
              "\nmarkers are the proof's, not the journal's, and are not citable:")
        for stem, n in alone:
            print(f"  {stem:<34}{n:>4} placeholder(s)")
    if orphans:
        print("An ORPHANED extract cannot be re-fetched and may be the only copy "
              "left of that document. Do not delete it to force a re-extraction.")
    return 1 if orphans else 0


def extract_pages(out: Path, key: str) -> int:
    """How many pages the mirror's own extract says this paper has, or 0.

    Read from the front matter's `pages:`, which is the PDF's page count as the
    refresh measured it. It needs no network and no credentials, which matters:
    serving a cached PDF without authenticating is a deliberate property of
    this script.

    **Counting `<!-- p. N -->` markers is NOT the same number, and this used to
    do that.** A page whose text layer yields nothing gets no marker, so the
    marker count is a floor on the page count, not the page count. On this
    library they disagree on 37 extracts -- `Lee2024Optimization-2` has 137
    pages and 136 markers, `Kern2014Lipid-2` 19 and 17 -- and every one of
    those is a supporting-information PDF, which is exactly the kind with a
    full-page figure on it.

    `library` reported the discrepancy as a cosmetic wrinkle in a warning's
    wording. It was not cosmetic: `pages_match_elsewhere` compares this number
    to a candidate's real page count with `==`, so on those 37 the right
    attachment could never match, and a WRONG one that happened to equal the
    marker count would have been preferred to it. A repair that cannot select
    the correct file and can select an incorrect one is worse than no repair.

    Markers remain the fallback for an extract with no `pages:` line. There are
    none in this library -- all 2,876 carry it -- but the fallback costs one
    branch and an extract from some older version is exactly the input that
    would otherwise read as 0.
    """
    extract = out / "text" / f"{key}.md"
    if not extract.exists():
        return 0
    raw = extract.read_text(encoding="utf-8", errors="replace")
    front = raw.split("---", 2)[1] if raw.startswith("---") else ""
    m = re.search(r"^pages: (\d+)\s*$", front, re.M)
    if m:
        return int(m.group(1))
    return len(re.findall(r"<!-- p\. \d+ -->", raw))


def extract_attachment(out: Path, key: str) -> str:
    """WHICH attachment this extract was made from, or "" if it does not say.

    This is the end of guessing by position. The refresh records the attachment
    id in the extract's front matter -- it was added on 2026-10-03 because an
    extract could not otherwise say whether it belonged under the stem it sat
    at -- and that is a direct, local answer to the question `choose_attachment`
    had been estimating from list order.

    2,872 of this library's 2,876 extracts carry a non-empty one.
    """
    extract = out / "text" / f"{key}.md"
    if not extract.exists():
        return ""
    raw = extract.read_text(encoding="utf-8", errors="replace")
    front = raw.split("---", 2)[1] if raw.startswith("---") else ""
    m = re.search(r"^attachment: (\S+)\s*$", front, re.M)
    return m.group(1) if m else ""


def cache_is_the_right_paper(target: Path, out: Path, key: str) -> bool:
    """Is the cached file plausibly the paper asked for, or something else?

    A cache hit used to be served on the strength of existing and being non-empty.
    When inbox.py cached a second attachment over the first, `get_pdf.py <key>`
    returned the Supporting Information under the article's name: right key, right
    file name, wrong document, no warning. Nobody re-checks a cache hit, so it
    would have stood until a human noticed the page count -- which is exactly the
    check being made here.

    Unknowable cases pass. No extract, no markers, no pymupdf: this cannot tell,
    and refusing to serve a file because it could not be verified would break the
    offline path for every scan in the library.
    """
    want = extract_pages(out, key)
    if not want:
        return True
    try:
        import pymupdf
        with pymupdf.open(target) as doc:
            have = doc.page_count
    except Exception:
        return True
    return have == want


def pdf_pages(data: bytes) -> int:
    """How many pages these bytes have, or 0 if that cannot be determined.

    Reads from memory rather than a temp file, so a candidate that turns out to
    be the wrong document never touches the cache under any name.

    0 means UNKNOWN, not zero pages -- no pymupdf, or bytes that are not a PDF.
    Every caller has to treat it as "cannot tell" and fall back, the same way
    `cache_is_the_right_paper` passes what it cannot verify.
    """
    try:
        import pymupdf
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            return doc.page_count
    except Exception:
        return 0


def pages_match_elsewhere(z, pdfs: list, chosen: dict, want: int) -> tuple[bytes, str]:
    """The attachment whose page count matches the extract, when position missed.

    Returns (bytes, attachment id), or (b"", "") when nothing matches.

    This is the repair for the hazard `choose_attachment` names and cannot act
    on. When the positional guess comes back with the wrong page count, the tool
    already knows two things it was not using: how many pages the extract wants,
    and that the record has other attachments. Downloading those and serving the
    one that fits is strictly better than serving a document known to be wrong.

    **"Served anyway" was the old behavior and it was the wrong trade.** The
    warning was correct and well worded, and `library` did heed it -- but a
    warning in a long run is easy to lose, and it left a file in the cache under
    the name of the document it is not. A tool that can tell the reader it has
    the wrong paper can usually just fetch the right one.

    Cost is bounded and only paid on a mismatch: at most one extra download per
    other attachment on that one record, and it stops at the first match. A
    record with one attachment can never reach here, because position cannot be
    wrong when there is nothing else to be.

    No match is not a failure of this function. It means the extract and every
    attachment disagree -- the attachment was replaced, or the extract is stale
    -- and the caller falls back to the positional guess with the warning it
    would have printed anyway. Serving the guess is still the honest default:
    being unable to identify the right file is not a reason to withhold the
    only one asked for.
    """
    for cand in pdfs:
        if cand["id"] == chosen["id"]:
            continue
        try:
            r = z.session.get(f"{z.base}/items/{cand['id']}/file", timeout=180)
        except Exception:
            continue                      # a candidate that will not download
        if not r.ok:                      # tells us nothing about the others
            continue
        if want and pdf_pages(r.content) == want:
            return r.content, cand["id"]
    return b"", ""


def doi_filed(out: Path, dest: Path, key: str) -> Path | None:
    """A PDF that inbox.py filed before this reference had a citation key.

    inbox.py names what it caches after the citation key, but a paper that was
    new to the library has no key until the next refresh, so it gets cached
    under its DOI instead. Pick that file up and rename it rather than
    downloading a second copy of something already on disk.
    """
    index = out / "index.md"
    if not index.exists():
        return None
    for line in index.read_text(encoding="utf-8").splitlines():
        if not line.startswith(f"| `{key}`"):
            continue
        cells = [c.strip() for c in line.strip("|").split("|")]
        doi = cells[5] if len(cells) > 5 else ""
        if not doi:
            return None
        cand = dest / (re.sub(r"[^A-Za-z0-9]", "_", doi.lower()) + ".pdf")
        return cand if cand.exists() and cand.stat().st_size > 0 else None
    return None


def open_locally(path: Path) -> None:
    try:
        if os.name == "nt":
            os.startfile(path)  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.run(["open", str(path)], check=False)
        else:
            subprocess.run(["xdg-open", str(path)], check=False)
    except Exception as exc:
        print(f"(could not open a viewer: {exc})")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Fetch one paper's PDF: this machine's store first, "
                    "then the cache and archive, then Zotero.")
    ap.add_argument("keys", nargs="*",
                    help="citation keys, e.g. Muller2020Yield. A record with more "
                         "than one attachment: Muller2020Yield-2 is the second, "
                         "matching text/<key>-2.md in the mirror")
    ap.add_argument("--search", metavar="TEXT", help="find citation keys by title/author/DOI")
    ap.add_argument("--attachments", action="store_true",
                    help="report attachments held per key against extracts written, "
                         "downloading nothing. With no keys, sweeps every record "
                         "that has more than one extract")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="mirror directory")
    ap.add_argument("--dest", type=Path, default=None,
                    help=f"where to put the PDFs (default: {cache_dir()})")
    ap.add_argument("--open", action="store_true", dest="open_after",
                    help="open each PDF in the system viewer")
    args = ap.parse_args()

    out = args.out.expanduser()
    if args.search:
        hits = search_index(out, args.search)
        if not hits:
            print(f"nothing matching {args.search!r}")
            return 1
        for key, rest in hits[:40]:
            print(f"{key}\t{rest}")
        if len(hits) > 40:
            print(f"... and {len(hits) - 40} more")
        return 0

    if not args.keys and not args.attachments:
        ap.error("give at least one citation key, or --search TEXT, or --attachments")

    keymap = load_json(mirror_state_dir(out) / "citekeys.json", {})
    if not keymap:
        sys.exit("No citation-key map found -- run mirror.py first.")
    # Stored ids are namespaced, and only the live backend's may be sent to the
    # live backend: another service's id would 404 at best, and at worst match a
    # different paper.
    by_key = {key: ident.split(":", 1)[1] for ident, key in keymap.items()
              if ident.startswith("zotero:")}
    if not by_key:
        sys.exit("citekeys.json holds no zotero: entries -- run zotero.py.")

    if args.attachments:
        z = Zotero(*load_zotero_credentials())
        return attachment_inventory(zotero_files(z), out, by_key, args.keys)

    dest = (args.dest or cache_dir()).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    archived = archive_index(out / "pdf")
    # This machine's own store, laid out by the same `<citekey>[-N].<suffix>`
    # stems the archive uses, so one index function reads both.
    stored = archive_index(pdf_store())

    # Resolve keys and serve anything already local BEFORE touching the network,
    # so a typo, a cache hit or an archived paper never needs an account at all.
    status, wanted = 0, []
    for key in args.keys:
        base, nth = split_attachment(key)
        doc_id = by_key.get(base)
        if not doc_id:
            near = [k for k in by_key if k.lower().startswith(base.lower()[:8])][:5]
            print(f"! unknown citation key {key!r}" + (f" -- did you mean {near}?" if near else ""))
            status = 1
            continue
        # THE LOCAL STORE FIRST, and it is first for a reason that is not
        # speed. For a paper digested but never promoted, this is the only copy
        # that exists anywhere -- Zotero has the record and no attachment -- so
        # a lookup order that reached the network before reading this directory
        # would turn "the file is right here" into an authentication error, and
        # then into a 404 with no PDF behind it.
        #
        # Served IN PLACE, like the archive and for the same reason: these bytes
        # are somebody's only copy and are not this script's to copy, rename or
        # quarantine. The cache-hygiene branch below is about files this script
        # put where it can replace them.
        in_store = stored.get(key)
        if in_store:
            print(in_store)
            if args.open_after:
                open_locally(in_store)
            continue

        target = dest / f"{key}.pdf"
        if not target.exists():
            stray = doi_filed(out, dest, key)
            if stray:
                stray.rename(target)
                print(f"(adopted {stray.name}, filed before {key} had a key)", file=sys.stderr)
        if target.exists() and target.stat().st_size > 0:
            if cache_is_the_right_paper(target, out, key):
                print(target)
                if args.open_after:
                    open_locally(target)
                continue
            quarantine = target.with_name(f"{target.stem}-unexpected{target.suffix}")
            target.rename(quarantine)
            print(f"! {key}: the cached PDF has the wrong number of pages for this "
                  f"paper -- moved to {quarantine.name} and re-fetching", file=sys.stderr)

        # The archive, before the network. **It is empty as of 2026-10-02**:
        # Cameron deleted all 2,740 files once every attachment was verified
        # present in Zotero per record, on the grounds that it was a transit
        # buffer for the backend migration and never a durable
        # store. So this branch no longer fires on this library, and is kept
        # because it costs one dict lookup and is exactly right for a machine
        # that does hold an archive, or for one rebuilt later.
        #
        # Served IN PLACE when it does fire: the file belongs to the mirror, so
        # this never copies, renames or quarantines it -- the cache-hygiene
        # branch above is about files this script put there.
        in_archive = archived.get(key)
        if in_archive:
            print(in_archive)
            if args.open_after:
                open_locally(in_archive)
            continue
        wanted.append((key, doc_id, target, nth))

    if not wanted:
        return status

    z = Zotero(*load_zotero_credentials())

    for key, doc_id, target, nth in wanted:
        pdfs = [f for f in zotero_pdfs_for(z, doc_id)
                if "pdf" in (f.get("mime_type") or "").lower()]
        if not pdfs:
            # SAY WHICH OF THE TWO THIS IS. A record with no attachment used to
            # mean one thing -- the file was deleted from the account and the
            # extract may be the only copy left. Since 2026-12-01 it usually
            # means the opposite: the paper was digested deliberately and its
            # PDF is on the machine that filed it, which is a fact about where
            # you are standing rather than a loss. Reporting both as one
            # sentence would send a reader hunting for a paper that is sitting
            # on another disk, and would bury the real losses among them.
            if extract_says_local(out, key):
                print(f"! {key}: digested with its PDF kept locally, and this "
                      f"machine's store ({pdf_store()}) does not have it. The "
                      "bytes are on the machine that filed it; Zotero holds the "
                      "record only. Promote it there with "
                      f"`zotero_inbox.py --key {key} <file>` if it should "
                      "travel.")
            else:
                print(f"! {key}: not in the local store, not in <out>/pdf/, and "
                      "Zotero has no PDF attachment on this record")
            status = 1
            continue
        chosen, why = choose_attachment(pdfs, out, key, nth)
        if chosen is None:
            print(f"! {key}: {why}")
            status = 1
            continue
        if len(pdfs) > 1 and nth == 1:
            # Say it, rather than let a reader assume one attachment exists. The
            # first is not always the paper.
            others = (f"{key}-2" if len(pdfs) == 2
                      else f"{key}-2 .. {key}-{len(pdfs)}")
            print(f"({key}: {len(pdfs)} PDF attachments; serving the first. "
                  f"The others are {others})", file=sys.stderr)

        resp = z.session.get(f"{z.base}/items/{chosen['id']}/file", timeout=180)
        if resp.status_code == 404:
            print(f"! {key}: Zotero has the attachment record but no file behind "
                  "it -- a byte-less stub. zotero_delete.py --stubs lists these.")
            status = 1
            continue
        if not resp.ok:
            print(f"! {key}: download failed ({resp.status_code})")
            status = 1
            continue
        # The same check a cache hit gets, BEFORE anything is written. A fresh
        # download deserves it more: if the attachment order here differs from
        # the order the refresh numbered them in, this is the only thing
        # standing between a reader and the wrong document under the right name.
        #
        # Checked on the bytes rather than on `target`, so a wrong document is
        # never written to the cache under this key's name even briefly.
        data = resp.content
        want = extract_pages(out, key)
        have = pdf_pages(data)
        if want and have and have != want:
            better, cand_id = pages_match_elsewhere(z, pdfs, chosen, want)
            if better:
                data = better
                print(f"({key}: attachment {nth} has {have} pages, not the {want} "
                      f"the extract records; served attachment {cand_id} instead, "
                      f"which matches. The /files?document_id= order disagrees "
                      f"with the refresh's numbering on this record.)",
                      file=sys.stderr)
            else:
                # Unchanged from before, and still right: no attachment on this
                # record has the pages the extract wants, so there is nothing
                # better to serve and the reader is told exactly that.
                print(f"! {key}: the downloaded PDF does not have the {want} pages "
                      f"{key} is recorded as having, and no other attachment on "
                      f"this record does either. Served anyway, but do not quote "
                      f"from it until you have checked which document it is.",
                      file=sys.stderr)
                status = 1
        target.write_bytes(data)
        print(target)
        if args.open_after:
            open_locally(target)

    return status


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
