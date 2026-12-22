#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]   # transitive: mirror imports it for DEFAULT_OUT
# ///
"""unweld.py -- put the page-1 marker back on its own line.

    uv run --script unweld.py --out ~/Sync/library            # DRY RUN
    uv run --script unweld.py --out ~/Sync/library --write

**This is a migration. Delete it once it has run** -- the cause is fixed in
`mirror.rewrite_extract`, so no extract written from 0.68.0 onward can be
welded, and a migration that outlives its migration becomes an accommodation
nobody can safely remove. It does not and cannot delete itself: the operator
runs it against a library and this source lives in a clone that is somebody
else's to change.

## What went wrong

`split_generated` splits on lines and joins with newlines, so the byte
between the closing line and the body belongs to neither half:
`generated + body` is one byte short on every extract. `recompose.py` wrote
`stamp(generated) + new_body` from 0.64.0, so every file it touched lost that
newline and came out as

    *Cite as `K`; ... before quoting either.*<!-- p. 1 -->

**1,743 live extracts carry it: exactly the set with a `repaired:` line and
no file without one.** Two things break, both measured by `library`:

  * An anchored lookup misses them. `^<!-- p. 1 -->` matches 1,203 of the
    2,946 extracts that hold the marker.
  * The closing sentence leaks into a marker-anchored body grep. `pagination`
    becomes a false body hit in all 1,743, `table` in 1,558, and lowercase
    `structure` -- the one real subject casualty -- in 238.

**The leak is that ONE line and nothing above it.** Measured over all 1,743,
a marker-anchored gate admits `look-alike` 0 times, `Symbol font` 0,
`rendered page` 0 and `repaired:` 0, so the front matter and every banner
stay out. That is worth knowing before anyone decides how urgent this is: the
largest generated vocabulary in the mirror was never exposed.

## The repair is the insertion of ONE newline, and nothing else

Not a re-extraction, not a re-stamp, not a reflow. The closing line is split
at the marker and the marker moves to the line below it, which is byte for
byte the shape every unwelded extract already has.

Three counts, because they are three different things and reporting one for
another is how the 12-21 run overstated its own effect by 2x:

  * **files touched** -- bytes written
  * **files whose BODY changes** -- `split_generated`'s body gains the marker
    it should always have had, so `citemap.extract_sha` moves for all of them
  * **files whose PAPER TEXT changes** -- everything after the marker. This
    is **0**, by construction and verified per file, and it is the guarantee
    that makes the sweep safe.

## No `repaired:` clause

`repaired:` means the body no longer matches what the extractor produced.
This sweep makes it match again, so adding a clause would say the opposite of
what happened. The clauses `recompose.py` wrote stay, because those repairs
were real. The manifest is where this pass is recorded.

## Verify by body diff, not by --replay

`library`'s ask and the right one. Two independent reasons the replay cannot
stand in for it here: a stored quote is checked against the raw file rather
than against `split_generated`'s body, and `finding.normalize` collapses
whitespace, so moving a marker across a newline is invisible to it twice
over. A clean replay afterwards is not evidence. Snapshot `text/` first and
diff the bodies.
"""

import argparse
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mirror as mm                                          # noqa: E402

MARKER = "<!-- p. 1 -->"


def find_weld(raw: str) -> int:
    """Offset of a page-1 marker welded onto the end of the closing line.

    Returns -1 when there is nothing to do. The test is deliberately narrow:
    the marker must sit on a line that STARTS with a closing-line prefix, so a
    paper whose own text happens to contain the string is never touched and a
    marker already on its own line is left alone.
    """
    for m in re.finditer(r"^.*$", raw, re.M):
        line = m.group(0)
        if not line.startswith(mm.CITE_LINE_PREFIXES):
            continue
        at = line.find(MARKER)
        if at <= 0:
            return -1
        return m.start() + at
    return -1


def unweld(raw: str) -> dict:
    """Decide one extract. Writes nothing."""
    res = {"at": find_weld(raw), "new": raw, "refused": "", "flag_moved": ""}
    if res["at"] < 0:
        return res
    at = res["at"]
    new = raw[:at] + "\n" + raw[at:]

    # Exactly one newline, in exactly one place. Nothing else may move.
    #
    # These two cannot fire as the line above is written -- inserting one
    # character is one character -- and they are kept for the same reason
    # `recompose.py` refuses to mint a double-accented letter: they are
    # aimed at whoever next edits the insertion, which is the edit that
    # would break this. The guards below CAN fire and a test proves it.
    if len(new) != len(raw) + 1:
        res["refused"] = "the edit is not a single inserted character"
        return res
    if new[:at] + new[at + 1:] != raw or new[at] != "\n":
        res["refused"] = "the edit changes something other than the insertion"
        return res

    # THE GUARANTEE: the paper's own text is untouched.
    #
    # Checked with a SECOND INSTRUMENT -- split on the marker -- rather than
    # with the offset arithmetic above, which would only be asking the edit
    # whether it did what it just did. Reconciling against the same
    # instrument proves only that it is consistent; that is the rule the
    # Hangul `partial differential` taught, and this is the place in this
    # script where it applies.
    if raw.split(MARKER, 1)[1] != new.split(MARKER, 1)[1]:
        res["refused"] = "the paper text after the marker is not identical"
        return res

    # And the body must come out shaped like an unwelded extract's: starting
    # with the marker, and otherwise the body it already had.
    old_gen, old_body = mm.split_generated(raw)
    new_gen, new_body = mm.split_generated(new)
    if MARKER in new_gen:
        res["refused"] = "the marker is still on the generated side afterwards"
        return res
    if not new_body.lstrip("\n").startswith(MARKER):
        res["refused"] = f"the body does not begin with the marker ({new_body[:40]!r})"
        return res
    if old_body.strip() and old_body.strip() not in new_body:
        res["refused"] = "the previous body is not contained in the new one"
        return res

    # The three body flags are pure functions of the body, and the body gains
    # a marker here. Measured over the live mirror this moves nothing, which
    # is what makes refusing the right response rather than reporting: a move
    # would mean a page marker had become evidence, and no reviewer should
    # discover that from a diff.
    for name, fn in (("symbol_font", mm.symbol_font_suspect),
                     ("accents", mm.detached_accents),
                     ("operators", mm.ascii_operator_suspect)):
        was, now = fn(old_body), fn(new_body)
        if was != now:
            res["flag_moved"] = f"{name}: {was!r} -> {now!r}"
            return res

    res["new"] = new
    return res


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.split("\n")[1],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=mm.DEFAULT_OUT)
    ap.add_argument("--write", action="store_true",
                    help="actually rewrite; without it this is a dry run")
    ap.add_argument("--only", nargs="*", metavar="KEY",
                    help="limit to these citekeys")
    ap.add_argument("--version", action="version", version=mm.__version__)
    args = ap.parse_args()

    text_dir = args.out / "text"
    if not text_dir.is_dir():
        print(f"no text/ under {args.out}", file=sys.stderr)
        return 2

    print(f"unweld.py (offprint {mm.__version__}) over {text_dir}")
    print("DRY RUN -- nothing is written. Pass --write to act.\n"
          if not args.write else "WRITING.\n")

    files = sorted(text_dir.glob("*.md"))
    if args.only:
        want = set(args.only)
        files = [p for p in files if p.stem in want]
        for k in sorted(want - {p.stem for p in files}):
            print(f"  ! {k}: no such extract")

    touched, already, refused, moved = [], 0, [], []
    body_changed = paper_changed = 0
    no_marker = 0
    manifest = []
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        if MARKER not in raw:
            no_marker += 1
            continue
        r = unweld(raw)
        if r["refused"]:
            refused.append((p.stem, r["refused"]))
            continue
        if r["flag_moved"]:
            moved.append((p.stem, r["flag_moved"]))
            continue
        if r["at"] < 0:
            already += 1
            continue
        touched.append(p.stem)
        if mm.split_generated(r["new"])[1] != mm.split_generated(raw)[1]:
            body_changed += 1
        if r["new"].split(MARKER, 1)[1] != raw.split(MARKER, 1)[1]:
            paper_changed += 1
        manifest.append((p.stem, r["at"]))
        if args.write:
            p.write_text(r["new"], encoding="utf-8")

    print(f"  files touched                 : {len(touched)}")
    print(f"  already on their own line     : {already}  -- on a second pass "
          "this is all of them, and that is what a second pass looks like")
    print(f"  no page-1 marker at all       : {no_marker}")
    print(f"  refused, SKIPPED              : {len(refused)}")
    print(f"  flag moved, SKIPPED           : {len(moved)}")
    print()
    # Three counts, said apart. The 12-21 run reported md5 changes as body
    # changes and overstated its own effect by 2x.
    print(f"  files whose BODY changes      : {body_changed}  -- "
          "citemap.extract_sha moves for these")
    print(f"  files whose PAPER TEXT changes: {paper_changed}  -- "
          "this is the guarantee, and it is checked per file, not asserted")

    for k, why in refused:
        print(f"  ! {k}: nothing written -- {why}")
    for k, why in moved:
        print(f"  ! {k}: a flag moved, so nothing was written -- {why}")

    if manifest:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        md = args.out / ".mirror" / f"unweld-manifest-{stamp}.tsv"
        if args.write:
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text("citekey\toffset\tinserted\n"
                          + "\n".join(f"{k}\t{off}\t\\n" for k, off in manifest)
                          + "\n", encoding="utf-8")
            print(f"\n  manifest: {md}  ({len(manifest)} insertions)")
        else:
            print(f"\n  {len(manifest)} insertions would be recorded in a "
                  "manifest under .mirror/")

    if touched and not args.write:
        print("\n  Verify afterwards by DIFFING BODIES against a snapshot "
              "taken first. `finding.py --replay`\n"
              "  cannot stand in for it: it reads the raw file and its "
              "normalizer collapses whitespace,\n"
              "  so a marker moving across a newline is invisible to it twice "
              "over.")
    if touched and args.write:
        print("\n  This script is a migration. DELETE IT now that it has run: "
              "the cause is fixed in\n  mirror.rewrite_extract, so nothing "
              "can weld a marker again.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
