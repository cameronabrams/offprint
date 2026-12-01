#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""
reheader.py -- bring the GENERATED part of old extracts up to current wording.

A one-shot migration with a defined end, not a standing tool. It exists because
of a property of the refresh that is otherwise entirely good: an attachment
whose filehash has not changed is skipped before anything is written, which is
what makes a refresh over 2,780 records take seconds instead of hours. The cost
is that the boilerplate in `text/<key>.md` -- front matter, heading, banner and
the closing sentence -- freezes at whatever version wrote it, for every paper
nobody re-reads, which is nearly all of them.

0.52.0 renamed a retired backend out of that closing sentence. On 2026-12-01
`library` grepped the live mirror and found all 2,857 extracts still reading
*"check the PDF in Mendeley"*, and said so. The claim that they would catch up
on the next refresh was wrong, and no ordinary refresh would ever have moved
them.

**It is not `--reassess`, and that distinction is the whole point.**
`--reassess` re-reads every attachment under current extraction rules, which
have changed a great deal since most of these were written -- garbled-page
repair, page-repeated stamp detection, shift-encoding. That would rewrite
BODIES: hours of network, changed text that `findings/` quotes verify against,
and page maps invalidated for real. Nothing here touches a body, goes near the
network, or needs an account.

## What it changes, and what it proves before changing it

Two substitutions, both confined to the generated preamble:

- the closing sentence's retired-backend wording;
- `mendeley_id:`, a front-matter field from a backend retired on 2026-10-02,
  carried by the four oldest extracts.

**Every file is verified individually and a file that does not verify is
skipped**, which is this repo's rule for a derivation and applies with more
force to an edit. The body must come back byte-identical and the preamble must
differ in exactly the expected places; anything else is reported and left
alone. That verification is also what makes the restamp below sound, rather
than a stamp written on faith.

## The restamp, and the trap in it

`citemap.extract_sha` hashed the closing sentence until 0.54.0, so correcting
it moves the hash of every extract and all 2,697 `citations/` files would read
as stale -- in the report whose entire job is to catch real drift, for a line
no page map depends on. 0.54.0 draws the boundary where `text_document` draws
it, and this script restamps each `citations/` file with the value under the
new definition.

**A stamp is only rewritten where the file was NOT already stale**, measured
under the old definition against the original text, before anything was
touched. A `citations/` file whose stored hash had already drifted is drifting
for a real reason -- a re-extraction, an OCR pass -- and restamping it would
erase exactly the signal the stamp exists to carry. Those are reported and left
stale. Hiding a real staleness while fixing a cosmetic one would be a worse
outcome than doing nothing at all.

## Running it

    uv run --script reheader.py                 # dry run: counts and samples
    uv run --script reheader.py --yes           # write

Dry run by default, like every other writer here. It touches `text/` and
`citations/` in the mirror and nothing else -- no Zotero, no `state.json`, no
citation keys. The session that owns the library runs it.

**When every extract has been rewritten once, this script has no work left and
should be deleted**, the way the `~/Sync/mendeley` fallback was. A migration
that outlives its migration becomes a permanent accommodation nobody can
safely remove.
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

# `requests` is declared in the header above although nothing here calls it:
# `mirror` imports it at column 0, so importing one function from that module
# costs the whole dependency. That is this repo's rule -- a dependency belongs
# to whoever reaches it -- and `test_mirror.py` reads the import graph to
# enforce it.
from mirror import DEFAULT_OUT, __version__, split_generated  # noqa: E402


# The closing sentence, before and after. Matched as a whole phrase rather than
# on the backend's name alone: `Freed1998Hiv` cites a person called Mendeleyev
# and `Huang2022Effect`'s data-availability statement names Mendeley Data with
# a live DOI, both in body text that must never be touched. A substitution
# narrow enough to be safe is also narrow enough to be checkable.
OLD_CLOSE = "check the PDF in Mendeley before quoting either."
NEW_CLOSE = "check the PDF itself before quoting either."

DEAD_FIELD = re.compile(r"^mendeley_id:.*$")


def legacy_extract_sha(raw: str) -> str:
    """`extract_sha` exactly as it stood before 0.54.0. Frozen on purpose.

    Inlined here rather than kept in `citemap.py` because it is historical, has
    one consumer, and goes when this script goes. Its only job is to answer
    "was this `citations/` file already stale before I touched anything", and
    that question can only be asked in the definition the stored value was
    written under.
    """
    body = raw.split("---", 2)[-1] if raw.startswith("---") else raw
    return hashlib.sha256(body.encode("utf-8", "replace")).hexdigest()[:16]


def new_extract_sha(raw: str) -> str:
    """`extract_sha` as of 0.54.0, kept in step with `citemap.py` by the suite."""
    return hashlib.sha256(
        split_generated(raw)[1].encode("utf-8", "replace")).hexdigest()[:16]


def newline_of(raw: str) -> str:
    """The line ending this file actually uses, so a rewrite preserves it.

    `Piepenbrink2009Methods-2` is CRLF throughout -- the oldest surviving
    extract, and the only one. Writing LF into it would change every line in the
    file, which would fail the body check below and, had the check not been
    there, would have rewritten 61,305 characters of somebody's paper to correct
    one sentence.
    """
    return "\r\n" if "\r\n" in raw else "\n"


def migrate(raw: str) -> tuple[str, list]:
    """The rewritten extract and the names of what changed, or (raw, []).

    Operates on the generated preamble only. `split_generated` decides where
    that ends, and everything after it is concatenated back unexamined -- so a
    body that happens to contain the old sentence, or a line that looks like a
    dead field, is structurally out of reach rather than relying on a careful
    pattern.
    """
    eol = newline_of(raw)
    flat = raw.replace("\r\n", "\n")
    head, body = split_generated(flat)
    if not head:
        return raw, []

    changed = []
    if OLD_CLOSE in head:
        head = head.replace(OLD_CLOSE, NEW_CLOSE)
        changed.append("closing sentence")
    kept = [ln for ln in head.split("\n") if not DEAD_FIELD.match(ln)]
    if len(kept) != len(head.split("\n")):
        head = "\n".join(kept)
        changed.append("mendeley_id field")
    if not changed:
        return raw, []
    out = head + "\n" + body if body or flat.endswith("\n") else head
    return out.replace("\n", eol) if eol == "\r\n" else out, changed


def verify(before: str, after: str, changed: list) -> str:
    """Why this rewrite must not be written, or '' if it is exactly what it claims.

    The body is compared BYTE for byte. That is the check that matters: every
    other property of this script is a convenience, and this one is the reason
    an automated edit over 2,857 irreplaceable files is defensible at all.
    """
    if split_generated(before.replace("\r\n", "\n"))[1] != \
            split_generated(after.replace("\r\n", "\n"))[1]:
        return "the extracted body would change, which this must never do"
    if newline_of(before) != newline_of(after):
        return "the line endings would change, which rewrites every line"
    if OLD_CLOSE in after:
        return "the old wording survives the rewrite"
    if DEAD_FIELD.search(after):
        return "a retired field survives the rewrite"
    expected = len(OLD_CLOSE) - len(NEW_CLOSE) if "closing sentence" in changed else 0
    if expected and len(before) - len(after) < expected:
        return "the rewrite is smaller than the substitution it claims"
    return ""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Rewrite generated boilerplate in old extracts. Bodies are "
                    "never touched and nothing goes near the network.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="mirror directory")
    ap.add_argument("--yes", action="store_true",
                    help="actually write; without it this is a dry run")
    ap.add_argument("--version", action="version", version=f"offprint {__version__}")
    args = ap.parse_args()

    text_dir, cite_dir = args.out / "text", args.out / "citations"
    if not text_dir.is_dir():
        sys.exit(f"no extracts at {text_dir}")

    print(f"offprint {__version__} reheader: "
          f"{'WRITING' if args.yes else 'DRY RUN -- nothing is written'}")

    # Pass 1: decide everything before writing anything, so that the citations
    # check below can still see each extract as it was.
    plans: dict = {}
    refused, untouched = [], 0
    for path in sorted(text_dir.glob("*.md")):
        # read_bytes, NOT read_text: text mode translates \r\n to \n on the
        # way in, so the one CRLF extract would arrive looking like every other
        # file, be rewritten with LF endings, and have all 1,040 of its lines
        # changed to correct one sentence. The body check would have caught it;
        # not needing to be caught is better.
        before = path.read_bytes().decode("utf-8")
        after, changed = migrate(before)
        if not changed:
            untouched += 1
            continue
        why = verify(before, after, changed)
        if why:
            refused.append((path.name, why))
            continue
        plans[path.stem] = {"path": path, "before": before, "after": after,
                            "changed": changed}

    print(f"  extracts: {len(plans)} to rewrite, {untouched} already current, "
          f"{len(refused)} refused")
    for name, why in refused[:20]:
        print(f"  ! {name}: {why}")

    # Pass 2: which stamps may be restamped. A file already stale under the old
    # definition is stale for a reason this script did not cause and must not
    # erase.
    stamps, already_stale, no_extract = {}, [], 0
    stamp_re = re.compile(r"^extract-sha:\s*([0-9a-f]+)\s*$", re.M)
    for cpath in sorted(cite_dir.glob("*.md")) if cite_dir.is_dir() else []:
        ctext = cpath.read_bytes().decode("utf-8")
        m = stamp_re.search(ctext)
        if not m:
            continue
        plan = plans.get(cpath.stem)
        source = plan["before"] if plan else None
        if source is None:
            epath = text_dir / f"{cpath.stem}.md"
            if not epath.exists():
                no_extract += 1
                continue
            source = epath.read_bytes().decode("utf-8")
        if m.group(1) != legacy_extract_sha(source):
            already_stale.append(cpath.name)
            continue
        fresh = new_extract_sha(plan["after"] if plan else source)
        if fresh != m.group(1):
            stamps[cpath] = stamp_re.sub(f"extract-sha: {fresh}", ctext, count=1)

    print(f"  citations: {len(stamps)} stamps to update, "
          f"{len(already_stale)} left stale on purpose, "
          f"{no_extract} with no extract")
    if already_stale:
        print("  these were ALREADY stale before this run and are not restamped, "
              "because their hash moved for a reason this script did not cause:")
        for name in already_stale[:20]:
            print(f"    {name}")
        if len(already_stale) > 20:
            print(f"    ... and {len(already_stale) - 20} more")

    if not args.yes:
        sample = next(iter(plans.values()), None)
        if sample:
            line = [ln for ln in sample["after"].replace("\r\n", "\n").split("\n")
                    if ln.startswith(("*Cite as ", "*Extracted text. Cite as "))]
            print(f"\n  sample ({sample['path'].name}):\n    {line[0] if line else ''}")
        print("\nDry run. Re-run with --yes to write.")
        return 0

    for plan in plans.values():
        plan["path"].write_bytes(plan["after"].encode("utf-8"))
    for cpath, ctext in stamps.items():
        cpath.write_bytes(ctext.encode("utf-8"))
    print(f"\nrewrote {len(plans)} extract(s) and {len(stamps)} citation stamp(s).")
    if refused:
        print(f"{len(refused)} extract(s) refused and left exactly as they were.")
    return 1 if refused else 0


if __name__ == "__main__":
    raise SystemExit(main())
