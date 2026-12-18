#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["pymupdf>=1.24", "requests>=2.31"]
# ///
"""
symbolsweep.py -- put the 0.58.0 `symbol_font:` flag onto extracts that already
exist, which no refresh will ever revisit.

    uv run --script symbolsweep.py --out ~/Sync/library            # DRY RUN
    uv run --script symbolsweep.py --out ~/Sync/library --write

## Why this exists at all

`harvest_attachments` skips an attachment whose filehash has not changed, and
it `continue`s before anything in the preamble is written. So a flag added to
`text_document` reaches new extracts and **never** reaches old ones. Measured
2026-12-18, 559 of 2,920 extracts in Cameron's library are symbol-font
suspects and not one of them says so. That is the same freeze that left 2,857
extracts naming a retired backend until `reheader.py` swept them.

## Why it is safe to run, and what that rests on

The flag is a pure function of the extract BODY -- `mirror.symbol_font_suspect`
-- so this needs no PDF, no network and no Zotero credentials. It reads
`text/` and writes `text/`, nothing else.

**It rewrites the generated preamble and proves the body byte-identical, per
file, before writing.** `split_generated` draws the boundary where
`text_document` draws it, and a file whose body would move is refused rather
than written. That is `reheader.py`'s discipline and it is not optional here:
`findings/` verifies quotes against the body by substring, and
`citemap.extract_sha` hashes the body, so a body that moves breaks records
that are already on disk.

A consequence worth stating, because it was the cost everyone weighed before
approving this: **no `citations/` file goes stale.** `extract_sha` hashes
`split_generated(raw)[1]`, and this touches only `split_generated(raw)[0]`.
The 23 `source: extract` page maps that were expected to need re-harvesting do
not. `--verify-sha` is on by default and checks that per file rather than
asserting it here.

## The second run is the dangerous one

`reheader.py` ran correctly, and then its second run reported all 2,697
`citations/` files as already stale -- because its guard compared a stamp
written under the new definition against the old definition of the swept text.
The guards were still armed and their premises were no longer true. So:

- An extract that already carries `symbol_font:` is **left alone and counted
  separately** from one that needed nothing. Those are different facts and a
  report that merges them cannot be read twice.
- The verdict is recomputed from `split_generated(raw)[1]`, **never from the
  whole file**. The banner this script writes contains the characters `¼ þ ð
  Þ` and a capital `D`, by design -- it is explaining them -- so a detector
  pointed at the raw file would read its own warning as evidence and inflate
  the count on every pass. A test asserts the two differ.

## End condition

This is a migration and it is deleted once it has run, the same day, the way
`reheader.py` was: a migration that outlives its migration becomes an
accommodation nobody can safely remove. `git show` will have it if another
sweep is ever needed. Nothing else in the tree imports it.
"""
import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import mirror as mm  # noqa: E402
from mirror import (DEFAULT_OUT, __version__, host_name,  # noqa: E402
                    mirror_state_dir, save_json, split_generated,
                    symbol_font_banner, symbol_font_suspect)


def read_front(preamble: str) -> dict:
    """The front-matter keys of an extract, as plain strings."""
    lines = preamble.split("\n")
    if not lines or lines[0].strip() != "---":
        return {}
    out = {}
    for line in lines[1:]:
        if line.strip() == "---":
            break
        if ": " in line:
            k, v = line.split(": ", 1)
            out[k.strip()] = v.strip()
        elif line.endswith(":"):
            out[line[:-1].strip()] = ""
    return out


def sweep_one(raw: str, key: str) -> tuple[str, str, str]:
    """`(new text, verdict, refusal)` for one extract.

    Exactly one of `verdict` and `refusal` is ever acted on: a refusal means
    nothing is written for this file and the reason is printed. An empty
    verdict with no refusal is the ordinary "nothing wrong with this one".
    """
    preamble, body = split_generated(raw)
    # `split_generated` has a documented fallback for a file with no closing
    # line: it returns the front matter as the preamble. That is the right
    # answer for hashing and the wrong one here, because this script needs to
    # put a banner where the closing line is. Checked UP FRONT so the refusal
    # names the real cause -- the first version discovered it later and
    # reported "the closing line moved between two reads of this file", a
    # race that had not happened.
    if not any(ln.startswith(mm.CITE_LINE_PREFIXES)
               for ln in preamble.split("\n")):
        return "", "", ("no closing `*Cite as` line -- `split_generated` falls "
                        "back to the front-matter rule, so the preamble "
                        "boundary is not known for this file")
    front = read_front(preamble)
    if "symbol_font" in front:
        return "", "", "already flagged"
    if front.get("ocr") == "true":
        return "", "", ("`ocr: true` -- a look-alike in OCR output is a misread "
                        "glyph, not a font encoding")
    if front.get("pdf") == "local":
        # The banner's instruction names the machine holding the bytes, and
        # this script cannot know it: `host_name()` is whichever machine is
        # running the sweep, which is not necessarily the one that filed the
        # paper. A banner naming the wrong host is worse than no banner.
        return "", "", ("`pdf: local` -- the banner would have to name the "
                        "machine holding the PDF, which this run cannot know")

    # FROM THE BODY. Never from `raw`: the banner below quotes the very
    # characters it is about.
    verdict = symbol_font_suspect(body)
    if not verdict:
        return "", "", ""

    lines = preamble.split("\n")
    close = next((i for i in range(1, len(lines)) if lines[i].strip() == "---"),
                 -1)
    if close < 0:
        return "", "", "no closing `---` on the front matter"
    lines.insert(close, f"symbol_font: {verdict}")

    # Present: checked at the top of this function.
    cite = next(i for i, ln in enumerate(lines)
                if ln.startswith(mm.CITE_LINE_PREFIXES))
    banner = symbol_font_banner(key, verdict, front.get("pdf", "zotero"),
                                f"`{host_name()}`")
    lines[cite:cite] = [banner, ""]

    new = "\n".join(lines) + "\n" + body
    # THE GUARANTEE, per file and before anything is written.
    if split_generated(new)[1] != body:
        return "", "", "the body would move -- refusing to write this file"
    return new, verdict, ""


def main() -> int:
    ap = argparse.ArgumentParser(
        description="Add the symbol_font: flag to extracts that predate it.")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT,
                    help="mirror directory")
    ap.add_argument("--write", action="store_true",
                    help="actually rewrite the extracts; without it this is a "
                         "dry run")
    ap.add_argument("--only", nargs="*", default=[],
                    help="limit to these citation keys")
    ap.add_argument("--version", action="version",
                    version=f"offprint {__version__}")
    args = ap.parse_args()

    text = args.out / "text"
    if not text.is_dir():
        sys.exit(f"error: no text/ under {args.out}")
    files = sorted(text.glob("*.md"))
    if args.only:
        want = set(args.only)
        files = [f for f in files if f.stem in want]
        missing = want - {f.stem for f in files}
        if missing:
            sys.exit(f"error: no extract for {', '.join(sorted(missing))}")
    if not files:
        sys.exit(f"error: no extracts under {text}")

    what = "writing" if args.write else "DRY RUN -- nothing is written"
    print(f"offprint {__version__} symbolsweep: {what}")
    print(f"  {len(files)} extract(s) under {text}\n")

    changes, refusals, clean = {}, {}, 0
    for f in files:
        raw = f.read_text(encoding="utf-8", errors="replace")
        new, verdict, refusal = sweep_one(raw, f.stem)
        if refusal:
            refusals.setdefault(refusal, []).append(f.stem)
        elif new:
            changes[f.stem] = (raw, new, verdict)
        else:
            clean += 1

    # TWO KINDS OF "not touched", and merging them makes the designed
    # behaviour read as a problem. `ocr: true` is 96 extracts in this library
    # and a documented exclusion; "already flagged" is what every run after
    # the first one sees. Neither needs a person, and listing them under `!`
    # beside the ones that do is the `zotero_inbox` leftover line's mistake:
    # a line that makes the normal case look like unhandled work.
    for reason, keys in sorted(refusals.items()):
        expected = reason == "already flagged" or reason.startswith("`ocr:")
        mark = "  -" if expected else "  !"
        print(f"{mark} {len(keys)} not touched: {reason}")
        if not expected:
            for k in keys[:10]:
                print(f"      {k}")
            if len(keys) > 10:
                print(f"      ... and {len(keys) - 10} more")

    print(f"\n{len(changes)} extract(s) would gain the flag; {clean} have "
          f"nothing wrong with them.")

    if not changes:
        # A pass that does no work does not report success. On a second run
        # this is the right and expected outcome, so it says which it is.
        done = len(refusals.get("already flagged", []))
        if done:
            print(f"Nothing to do: {done} already carry the flag. This is what "
                  f"a second run looks like, not a failure.")
        else:
            print("Nothing matched. If that is a surprise, check --out.")
        return 0

    sample_key = sorted(changes)[0]
    s_raw, s_new, _v = changes[sample_key]
    print(f"\n--- sample: text/{sample_key}.md "
          f"-------------------------------------")
    old_lines, new_lines = s_raw.split("\n"), s_new.split("\n")
    added = [ln for ln in new_lines if ln not in old_lines]
    for ln in added:
        print("  + " + (ln[:150] + " ..." if len(ln) > 150 else ln))
    print("-" * 70)

    # Per-file, not asserted: the body is what `findings/` quotes verify
    # against and what `citemap.extract_sha` hashes.
    # The REAL `extract_sha`, imported rather than reimplemented. A second
    # copy of a format rule drifts from the first and then reports agreement.
    # It costs this script a pymupdf dependency it never calls, which the
    # header declares because a dependency belongs to whoever reaches it.
    import citemap as cm
    moved = [k for k, (r, n, _v) in changes.items()
             if cm.extract_sha(r) != cm.extract_sha(n)]
    if moved:
        sys.exit(f"error: {len(moved)} file(s) would move their extract_sha "
                 f"({', '.join(moved[:5])}). Nothing written.")
    print(f"\nextract_sha is unchanged on all {len(changes)}: no citations/ "
          f"file goes stale, and no findings/ quote moves.")

    if not args.write:
        print("\nDry run. Re-run with --write to apply.")
        return 0

    stamp = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime())
    backup = mirror_state_dir(args.out) / f"symbolsweep-{stamp}.json"
    # The ORIGINAL PREAMBLE of every file touched, which is all that changes
    # and is enough to put any of them back exactly. In `.mirror/` rather than
    # a cache, for the reason `zotero_delete.py`'s backup is: the undo travels
    # with the thing it undoes.
    save_json(backup, {"version": __version__,
                       "preambles": {k: split_generated(r)[0]
                                     for k, (r, _n, _v) in changes.items()}})
    print(f"\noriginal preambles saved to {backup}")

    written = 0
    for k, (_r, new, _v) in sorted(changes.items()):
        (text / f"{k}.md").write_text(new, encoding="utf-8")
        written += 1
    print(f"{written} extract(s) rewritten.")
    # AN INSTRUCTION, NOT A CLAIM. This said "is deleted now that it has
    # run", which the script does not do and cannot do -- the operator runs
    # it against a library, and the source lives in a clone that is somebody
    # else's to change. `library` caught it the same afternoon, with the file
    # still on disk at the moment the sentence printed. That is not a
    # sentence that went stale; it was false the first time it ran, in a line
    # saved into a run log, which is the `choose_attachment` docstring all
    # over again.
    print("\nThis was a migration and its work is done. Ask the offprint repo "
          "to delete this script: a migration that outlives its migration "
          "becomes an accommodation nobody can safely remove. Nothing else "
          "imports it.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
