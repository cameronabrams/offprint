#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]   # transitive: mirror imports it for DEFAULT_OUT
# ///
"""respace.py -- collapse the spaces that are not spaces, delete the ones that
are not there, and leave the one that carries ink.

    uv run --script respace.py --out ~/Sync/library            # DRY RUN
    uv run --script respace.py --out ~/Sync/library --write

`grep -F 'et al'` matches 2,515 extracts. Thirty-seven write it with a
non-ASCII space, and twenty-four of those are TOTAL misses -- every occurrence
in the file uses the odd character, so the paper is invisible to the search
rather than undercounted. `Xiao2020Hiv`, `Ward2017Hiv` and `Wrobel2020Sars`
are among them. That is worse than a zero: a confident partial does not
provoke a second search, which is the same thing the ligature class does to
ordinary English vocabulary.

## The category splits three ways by what the character does to INK

That is not the split Unicode's General_Category makes, and it is the only
split that decides what is safe to touch.

  * **Renders as a gap** -- NBSP, THIN, NNBSP, EN, EM, HAIR. Collapsing to an
    ASCII space is lossless: it was a gap before and it is a gap after, and
    nothing in the paper lives in which width it was.
  * **Renders as nothing** -- ZWSP, ZWJ, FEFF. Deleting is lossless for the
    same reason. Overwhelmingly broken URLs:
    `pubs.<ZWSP>acs.<ZWSP>org/<ZWSP>jpc`.
  * **SOFT HYPHEN is NEITHER, and is excluded entirely.** 110 files, 8,817
    occurrences, not one touched.

## Why SOFT HYPHEN is excluded, and why "the file corroborates it" is not enough

U+00AD renders as a hyphen at a line break and as nothing everywhere else, so
nothing downstream can tell a line-break hyphen from a real hyphen a publisher
encoded as SHY. Judged by the file's own evidence -- the `D-Glu` test
`symbol_font_suspect` uses, reused here -- over 278 word-joins the file settles
161 as deletions, 0 as hyphens, and CANNOT SETTLE 117. Both verdicts really
occur in that bucket: `un<SHY>certain` wants deletion, while `X<SHY>ray`,
`so<SHY>called`, `A<SHY>site` and `E<SHY>site` want a hyphen, and deleting
writes `Xray`, `socalled`, `Asite` and `Esite` into the artifact that outlives
the PDF. `Trabuco2008Flexible` writes `X<SHY>ray` eight times and spells
neither `X-ray` nor `Xray` anywhere else, so no amount of reading that file
resolves it.

That is `Doman<U+00B4>ski` again -- the ambiguity is in the LANGUAGE rather
than in the character set, and a rule confident enough to repair `uncertain`
arrives pointed straight at `X-ray`.

**Cameron was given the 161 as a second option and did not take it**, relayed
through the session that owns the library on 2026-12-22. So not even the
corroborated ones are deleted: a sweep that repaired 161 joins and refused 117
would leave 56 of these files half-done with nothing in them saying which
words were which, and "never half-repair a file" is the rule `recompose.py`
already settled for names.

## Why no stored quote can break, and why --replay is NOT the check

`finding.py` verifies a stored quote against the body by substring AFTER
`finding.normalize`, and that normalizer already folds every character this
script touches: NFKC turns all six gap-renderers into U+0020, and the
`Cc`/`Cf`/`Co` filter drops all three zero-width ones. So
`normalize(old_body) == normalize(new_body)` for every file, which is checked
PER FILE here rather than asserted, and a file where it does not hold is
refused.

Two things follow, and the second is the one worth saying out loud.

  * No quote that matched stops matching, and none that failed starts
    passing. Measured beforehand: 0 of 379 stored quotes hold one of these
    characters at all, and 31 findings files sit on an affected extract.
  * **`finding.py --replay` therefore cannot detect damage from this pass.**
    It is blind to the whole category by construction, so a clean replay
    afterwards is not evidence of anything. The verification is a BODY DIFF
    against a snapshot taken first -- which is what found the four papers the
    column re-cut silently repaired, and what caught 0.64.0 minting U+01FA.

## One for one, and the 5,233 gaps this does NOT close

A gap-renderer becomes exactly one ASCII space. It is not a whitespace-run
collapse, which was not approved and is a larger change: 5,233 of the 20,926
gap-renderers already sit next to an ASCII space, so those become a DOUBLE
space and a plain search for the two-word phrase across them still fails.

**It is never worse than before** -- that search fails today too -- so this is
an improvement that stops short rather than a regression. The sites are
counted and the worst files named, because a residue nobody can account for is
what this whole family of bugs is made of. 1,765 of them are in
`Trabuco2008Flexible` alone.

## The BODY only

The preamble is regenerated from the record, and the Zotero metadata behind it
holds the character: 50 extracts carry an NBSP only in the generated `title:`
line, where ACS writes `Polycarbonate:<NBSP> Liquid`. Normalizing it there
would be undone the next time that attachment is re-extracted, so the pass
would stop being idempotent at the level of the system even though the script
is idempotent by itself. The front matter's NBSPs are Zotero's to fix.

## What is space-like, present, and deliberately NOT touched

Named rather than counted, because a refusal is a standing condition and these
stay unsearchable afterwards. Beyond SOFT HYPHEN:

    U+2008 PUNCTUATION SPACE     880 occ   Xu2021Conformational, Steele2007Prion
    U+2006 SIX-PER-EM SPACE      190 occ   Xu2021Conformational
    U+3000 IDEOGRAPHIC SPACE       5 occ   Laurencin1996Tissue, Vacatello1980Computer
    U+2029 PARAGRAPH SEPARATOR 7,293 occ   Dahirel2011Coordinate

The first three are gap-renderers and would be safe; they are outside the list
Cameron approved and this script does not widen a decision on its own. The
fourth is not a gap at all -- it is a line break, category Zp, and it was
outside the Zs sweep this session measured the category with. **That is why
the 265-extract figure was a floor**, and the lesson is the one the SHY count
already taught: a probe sees the category it was pointed at.

## Running it twice

Idempotent by construction -- the table's outputs (an ASCII space, nothing)
are not among its inputs -- and asserted per file rather than reasoned about,
because a migration is at its most dangerous once it has succeeded.
"""

import argparse
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mirror as mm                                          # noqa: E402
import finding as fd                                         # noqa: E402

# Class 1: renders as a gap. Collapsing to U+0020 is lossless.
GAP = {"\u00a0": "NO-BREAK SPACE", "\u2009": "THIN SPACE",
       "\u202f": "NARROW NO-BREAK SPACE", "\u2002": "EN SPACE",
       "\u2003": "EM SPACE", "\u200a": "HAIR SPACE"}
# Class 2: renders as nothing. Deleting is lossless.
ZERO_WIDTH = {"\u200b": "ZERO WIDTH SPACE", "\u200d": "ZERO WIDTH JOINER",
              "\ufeff": "ZERO WIDTH NO-BREAK SPACE"}
# Class 3 and the unapproved remainder. Listed so the run can say what it
# LEFT, which is the only useful form of "something is still wrong".
UNTOUCHED = {"\u00ad": "SOFT HYPHEN (excluded: renders as a hyphen at a line "
                       "break and as nothing elsewhere)",
             "\u2008": "PUNCTUATION SPACE (a gap, but outside the approved list)",
             "\u2006": "SIX-PER-EM SPACE (a gap, but outside the approved list)",
             "\u3000": "IDEOGRAPHIC SPACE (a gap, but outside the approved list)",
             "\u2029": "PARAGRAPH SEPARATOR (not a gap: a line break, Zp)"}

TABLE = {ord(c): " " for c in GAP} | {ord(c): None for c in ZERO_WIDTH}


def respace_body(body: str) -> tuple[str, list]:
    """Apply the two approved operations.

    Returns the new body and `(offset, before, after)` per edit, offsets in
    the OLD body so the manifest describes what was read rather than what was
    written.
    """
    out, changes = [], []
    for i, ch in enumerate(body):
        if ch in GAP:
            changes.append((i, ch, " "))
            out.append(" ")
        elif ch in ZERO_WIDTH:
            changes.append((i, ch, ""))
        else:
            out.append(ch)
    return "".join(out), changes


def double_space_sites(body: str) -> int:
    """Gap-renderers already beside an ASCII space.

    Each becomes a second space, so the phrase search across it still fails.
    Counted rather than fixed: collapsing a whitespace run is a larger change
    than the one approved, and the search fails today too, so stopping here is
    an improvement that stops short rather than a regression.
    """
    return sum(1 for i, ch in enumerate(body)
               if ch in GAP and ((body[i - 1] if i else "") == " "
                                 or body[i + 1:i + 2] == " "))


def repair(raw: str) -> dict:
    """Decide one extract. Writes nothing; returns everything a caller needs."""
    generated, body = mm.split_generated(raw)
    res = {"body": body, "generated": generated, "new_body": body,
           "edits": [], "refused": "", "left": Counter(),
           "doubles": double_space_sites(body)}
    new_body, edits = respace_body(body)
    for ch in UNTOUCHED:
        n = new_body.count(ch)
        if n:
            res["left"][ch] = n
    if not edits:
        return res

    # Idempotence, checked on this file rather than reasoned about from the
    # table. `reheader.py` reported all 2,697 of its own files as stale on its
    # second pass, and 0.64.0 was not idempotent in four places that only a
    # second dry run after the live run would ever have shown.
    if respace_body(new_body)[1]:
        res["refused"] = "a second pass over the result still finds work"
        return res

    # Nothing may be MINTED but an ASCII space. What a pass creates is not
    # visible in what it leaves behind: 0.64.0's residue audit accounted for
    # 100% of the remaining ligatures and declared the mirror sound while the
    # damage sat in two characters the pass had ADDED.
    minted = set(new_body) - set(body) - {" "}
    if minted:
        res["refused"] = ("would mint "
                          + ", ".join(f"U+{ord(c):04X}" for c in sorted(minted)))
        return res

    # The quote guard. Every character here is folded by finding.normalize --
    # NFKC for the gaps, the Cf filter for the zero-width ones -- so a stored
    # quote cannot change verdict. That is a claim about `normalize`, not
    # about this table, so it is CHECKED against the real normalizer: if
    # someone later adds a code point it does not fold, this fires instead of
    # a findings record quietly going stale.
    if fd.normalize(body) != fd.normalize(new_body):
        res["refused"] = ("finding.normalize() sees the body move, so a "
                          "stored quote could change verdict")
        return res

    # The three body flags are PURE FUNCTIONS OF THE BODY, so a repair that
    # moved one would be certified clean by the next sweep that looked --
    # which is the shape `recompose.py` guards against and the symbol re-read
    # lacked until 0.61.0. Deleting a zero-width character is the plausible
    # route here: it closes a gap, and `detached_accents` keys on exactly the
    # adjacency of a mark to a letter.
    for name, fn in (("symbol_font", mm.symbol_font_suspect),
                     ("accents", mm.detached_accents),
                     ("operators", mm.ascii_operator_suspect)):
        was, now = fn(body), fn(new_body)
        if was != now:
            res["refused"] = f"{name}: {was!r} -> {now!r}"
            return res

    res["new_body"], res["edits"] = new_body, edits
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

    print(f"respace.py (offprint {mm.__version__}) over {text_dir}")
    print("DRY RUN -- nothing is written. Pass --write to act.\n"
          if not args.write else "WRITING.\n")

    files = sorted(text_dir.glob("*.md"))
    if args.only:
        want = set(args.only)
        files = [p for p in files if p.stem in want]
        for k in sorted(want - {p.stem for p in files}):
            print(f"  ! {k}: no such extract")

    changed, clean, refused = [], 0, []
    per_char = Counter()
    left = Counter()
    left_files = Counter()
    doubles, double_files = 0, Counter()
    partial = []
    manifest = []
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        r = repair(raw)
        for ch, n in r["left"].items():
            left[ch] += n
            left_files[ch] += 1
        if r["refused"]:
            refused.append((p.stem, r["refused"]))
            continue
        if not r["edits"]:
            clean += 1
            continue
        gap = sum(1 for _, b, _ in r["edits"] if b in GAP)
        zw = len(r["edits"]) - gap
        per_char.update(b for _, b, _ in r["edits"])
        doubles += r["doubles"]
        if r["doubles"]:
            double_files[p.stem] = r["doubles"]
        if "\u00ad" in r["new_body"]:
            partial.append(p.stem)
        did = ([f"{gap} gap space(s)"] if gap else []) + \
              ([f"{zw} zero-width"] if zw else [])
        changed.append((p.stem, did))
        base = len(r["generated"])
        for off, before, after in r["edits"]:
            manifest.append((p.stem, base + off, before, after))
        if args.write:
            p.write_text(mm.rewrite_extract(
                raw, mm.stamp_repaired(r["generated"], did), r["new_body"]),
                encoding="utf-8")

    for k, did in changed:
        print(f"  {k}: {', '.join(did)}")

    print(f"\n  changed            : {len(changed)}")
    print(f"  already clean      : {clean}  -- on a second pass this is all "
          "of them, and that is what a second pass looks like")
    print(f"  refused, SKIPPED   : {len(refused)}")

    if per_char:
        # Every character this pass took OUT, counted, beside every one it put
        # in. The only thing it may mint is U+0020, and `repair` refuses the
        # file if that is ever untrue.
        print("\n  characters removed (and what replaced each):")
        for ch, n in sorted(per_char.items(), key=lambda kv: -kv[1]):
            name = GAP.get(ch) or ZERO_WIDTH[ch]
            to = "U+0020 SPACE" if ch in GAP else "deleted"
            print(f"    {n:8d}  U+{ord(ch):04X}  {name:24} -> {to}")

    if doubles:
        print(f"\n  {doubles} of those gap-renderers already sat beside an "
              "ASCII space, so they")
        print("  become a DOUBLE space and a phrase search across them still "
              "fails. Not a")
        print("  regression -- that search fails today too -- but not a fix "
              "either. Worst:")
        for k, n in double_files.most_common(5):
            print(f"    {n:6d}  {k}")

    if partial:
        # Named, not counted. These files are improved and still broken, and
        # which ones is the only form of that news a reader can act on.
        print(f"\n  {len(partial)} file(s) still hold a SOFT HYPHEN and are "
              "therefore PARTIALLY repaired:")
        for k in partial[:8]:
            print(f"    {k}")
        if len(partial) > 8:
            print(f"    ... and {len(partial) - 8} more")

    if left:
        print("\n  space-like and deliberately NOT touched, still in the "
              "mirror afterwards:")
        for ch, n in sorted(left.items(), key=lambda kv: -kv[1]):
            print(f"    {n:8d} occ in {left_files[ch]:4d} file(s)  "
                  f"U+{ord(ch):04X}  {UNTOUCHED[ch]}")

    for k, why in refused:
        print(f"  ! {k}: nothing written -- {why}")

    if manifest:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        md = args.out / ".mirror" / f"respace-manifest-{stamp}.tsv"
        if args.write:
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text(
                "citekey\toffset\tbefore\tafter\n"
                + "\n".join(f"{k}\t{off}\tU+{ord(b):04X}\t{a!r}"
                            for k, off, b, a in manifest) + "\n",
                encoding="utf-8")
            print(f"\n  manifest: {md}  ({len(manifest)} edits)")
        else:
            print(f"\n  {len(manifest)} edits would be recorded in a manifest "
                  "under .mirror/")

    if changed and not args.write:
        print("\n  Verify afterwards by DIFFING BODIES against a snapshot "
              "taken first.\n"
              "  `finding.py --replay` is blind to this whole category -- its "
              "normalizer folds\n"
              "  every character here -- so a clean replay afterwards is not "
              "evidence of anything.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
