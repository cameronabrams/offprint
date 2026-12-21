#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""
recompose.py -- make the mirror's extracts findable by a plain grep.

    uv run --script recompose.py --out ~/Sync/library            # DRY RUN
    uv run --script recompose.py --out ~/Sync/library --write

Three operations, run in one pass and never sharing a call, because they are
different repairs that happen to need the same sweep.

**Ligatures.** Half the library writes `fi` and `fl` as single characters, so
`text/X.md` holding `re<U+FB01>ned` answers `grep refined` with a confident
zero. 1,460 of 2,936 extracts carry U+FB01, 1,373 carry U+FB02. This expands
U+FB00-FB04 by an EXPLICIT TABLE.

**Greek arriving as Hangul.** An astral-plane truncation: something dropped
the 0x10000 bit off Mathematical Alphanumeric Symbols, landing them in the
Hangul syllable block, so `10 um` prints as `10 m` -- six orders of
magnitude, silently, in grammatical text. Arithmetic rather than inference,
so this is the one repair here that needs no refusal logic.

**Accents.** Some publishers emit a spacing diacritic beside the letter it
belongs to -- `Mu<U+00A8>ller`, `Nose<U+00B4>`, `A<U+02DA>` for Angstrom -- so
the same grep fails on author names, and `citemap.py` resolves deposited
references by SURNAME. This maps the spacing mark to its combining form and
applies NFC.

## Why NOT NFKC, which is the obvious single call for both

Measured 2026-12-21, NFKC does three harmful things and only one useful one:

  * It does not recompose an accent, it makes it WORSE. `Mu<U+00A8>ller`
    becomes `Mu` + SPACE + combining diaeresis -- a space inserted into the
    middle of the name.
  * It erases `symbol_font_suspect`'s evidence: U+00BC becomes `1/4`, killing
    the look-alike route on 544 extracts, and a U+FB03 run becomes `ffi...`,
    killing the ligature-run route outright. That flag is a pure function of
    the body, so a later sweep would recompute it CLEAN -- a repair erasing
    the warning about itself.
  * That U+FB03 run is a square-root vinculum, flagged on purpose. Expanding
    it turns a visibly broken formula into plausible nonsense.

So: an explicit table, U+00BC U+00FE U+00F0 U+00DE left strictly alone, runs
of four or more U+FB03 skipped, and the flag recomputed before and after with
the file REFUSED if it moved. That last check is what would catch someone
later "simplifying" this into a normalization call.

## Which letter a mark belongs to is CHOSEN, not derived

`Mu<U+00A8>ller` puts the mark after its letter; `Br<U+20AC>ugger` puts it
before. "Attach to whichever side composes" sounds decisive and fails,
because Unicode is richer than one expects: U+1E27, U+1E8D and U+013A all
exist, so both sides compose in `Bo<U+00A8>hning` and in `Szil<U+00B4>ard`.
Measured over the live library, both sides compose in 17.3% of diaeresis
occurrences and 50.3% of acute ones.

Preferring the vowel resolves 83-89% of those. What is left is vowel-vowel
pairs -- `Birkha<U+00A8>user`, `Kra<U+00A8>usslich`, `Yagu<U+00A8>e`,
`Europe<U+00B4>en` -- and consonant-consonant ones. **Those files are refused
WHOLE and NAMED**, never half-repaired: a file with some names fixed and some
not, and nothing saying which, is worse for a reader than either extreme.

The consonant-flanked refusal is load-bearing beyond the Polish problem it
looks like. `Doman<U+00B4>ski` is ambiguous for a linguistic reason -- Polish
has both U+0144 and U+015B -- but four of the six files in that bucket hold no
accent at all: `x=(m<U+00B4>n)` is a prime, `protein<U+00B4>s` an apostrophe,
`Mx<U+00A8>x` a second derivative. Repairing there is not useless, it is
DESTRUCTIVE: `protein<U+00B4>s` becomes `protein` + U+015B. So that refusal
must survive any future disambiguator, which would arrive pointed straight at
an apostrophe.

## What this touches, and what it does not

It rewrites the extract BODY, which is the opposite of `symbolsweep.py` and
`reheader.py` -- they rewrote the preamble and proved the body byte-identical.
So the consequences are real and are reported rather than minimized:

  * `citemap.extract_sha` hashes the body, so every `source: extract`
    citations file over a changed extract becomes genuinely stale.
  * `findings/` verifies stored quotes against the body by substring, so a
    stored quote spanning a repaired character stops matching. Measured
    beforehand: 17 findings files hold such a quote, 16 of them ligature.
    `finding.py --replay` names them; the repair is a RETRACTED record and a
    fresh one, by whoever owns the library.

It adds one front-matter line, `repaired:`, naming what was done. A body that
no longer matches what the extractor produced must SAY so -- the extract's
whole standing is that it is verbatim. No banner: a successful repair is not
a hazard, and every banner added here enlarges the set of words that answer a
subject grep with a wall of generated text.

`chars:` is deliberately left alone. It records what the extraction read, not
a count of the bytes now on disk, and silently recomputing it would mix a
second kind of change into this pass.

## Accents skip an OCR extract; ligatures do not

A stray diacritic in an OCR'd scan is a misread glyph, not a font emitting
its accents loose -- the OCR extracts holding one read `SCI<U+20AC>NCE`. So
composing there would invent a letter. Ligature expansion is safe either way:
an OCR engine that emitted U+FB01 meant `fi`.

## Running it twice

The second run is the dangerous one -- that is the lesson `reheader.py`
learned by reporting all 2,697 of its own files as stale on its second pass.
Here both operations are idempotent by construction (there is no U+FB01 left
to expand, no spacing mark left to compose), so a second run reports
`already clean` as a SEPARATE counted category and says in so many words that
finding the whole corpus there is what a second pass looks like.
"""

import argparse
import re
import sys
from collections import Counter
import unicodedata as ud
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mirror as mm                                          # noqa: E402

# Expanded by an explicit table. NOT a normalization form -- see the module
# docstring; NFKC would take U+00BC and the U+FB03 runs with it.
LIGATURES = {"ﬀ": "ff", "ﬁ": "fi", "ﬂ": "fl",
             "ﬃ": "ffi", "ﬄ": "ffl"}
# Four or more in a row is a square-root vinculum that `symbol_font_suspect`
# reports on purpose. Expanding it would turn a visibly broken formula into
# plausible nonsense.
VINCULUM = re.compile("ﬃ{4,}")

# Diaeresis, acute and ring only. The tilde is out: 67.3% of its occurrences
# compose on NEITHER side, because they are maths (`C~`, `f~`). Grave and
# macron are out: a bare backtick beside a letter fires on 1,529 extracts and
# is a quote mark or a math artifact, and an overbar is correct notation.
SPACING = {"¨": "̈", "´": "́", "˚": "̊"}
VOWELS = set("aeiouyAEIOUY")

# Greek that arrived as Hangul. NOT a font guess and not a look-alike
# table: something dropped the 0x10000 plane bit off Mathematical
# Alphanumeric Symbols, which lands them exactly in the Hangul syllable
# block. U+D70E plus 0x10000 is U+1D70E MATHEMATICAL ITALIC SMALL SIGMA.
# Because it is arithmetic rather than inference, this is the one repair
# here that needs no refusal logic.
#
# THE DECODE IS NOT THE REPAIR, and stopping at it would look fixed:
# U+1D70E is exactly as invisible to a search for sigma as the Hangul is.
# So the decoded character is folded to plain Greek, where every other
# extract in the mirror already sits. That is NFKC on ONE known codepoint
# in ONE known block -- a different thing from the library-wide NFKC this
# script refuses, and narrow enough to check by eye.
HANGUL_FIRST, HANGUL_LAST = 0xAC00, 0xD7A3
MATH_ALNUM = (0x1D400, 0x1D7FF)


def composes(letter: str, combining: str) -> bool:
    """Does letter + combining mark collapse to ONE precomposed character?

    A base that already carries a diacritic is refused, and that refusal is
    what makes this pass idempotent. `A<U+02DA><U+00B4>` -- Angstrom followed
    by a stray acute -- composes its ring on the first run and leaves
    `<U+00C5><U+00B4>`. Unicode has U+01FA, A-with-ring-AND-acute, so a second
    run would happily collapse that into a character the paper never contained
    and that `grep <U+00C5>` no longer finds. Double-accented Latin is real,
    but a publisher emitting two loose marks for one letter cannot be told
    apart from a stray glyph, and guessing is what this whole script refuses
    to do.

    Found by dry-running the script again after the live run -- which is the
    only thing that would have shown it, and is this repo's standing lesson
    that a migration is at its most dangerous once it has succeeded.
    """
    if len(ud.normalize("NFD", letter)) > 1:
        return False
    return len(ud.normalize("NFC", letter + combining)) == 1


def decode_astral(body: str) -> tuple[str, list, int]:
    """Undo the plane-bit truncation, then fold to plain Greek.

    Returns the new body, the edits, and how many Hangul characters were
    LEFT. Those leftovers are the ruled border of a CJK-typeset journal:
    measured over this library they decode to unassigned codepoints and
    carry no information, so they are counted quietly rather than reported
    as work for a person.
    """
    out, changes, left = [], [], 0
    for i, ch in enumerate(body):
        if not (HANGUL_FIRST <= ord(ch) <= HANGUL_LAST):
            out.append(ch)
            continue
        tgt = chr(ord(ch) + 0x10000)
        folded = ud.normalize("NFKC", tgt)
        if (MATH_ALNUM[0] <= ord(tgt) <= MATH_ALNUM[1]
                and ud.name(tgt, "") and len(folded) == 1):
            changes.append((i, ch, folded))
            out.append(folded)
        else:
            left += 1
            out.append(ch)
    return "".join(out), changes, left


def expand_ligatures(body: str) -> tuple[str, list]:
    """Expand U+FB00-FB04, leaving vinculum runs alone.

    Returns the new body and a list of (offset_in_body, before, after).
    """
    keep = set()
    for m in VINCULUM.finditer(body):
        keep.update(range(m.start(), m.end()))
    out, changes = [], []
    for i, ch in enumerate(body):
        if ch in LIGATURES and i not in keep:
            changes.append((i, ch, LIGATURES[ch]))
            out.append(LIGATURES[ch])
        else:
            out.append(ch)
    return "".join(out), changes


def plan_accents(body: str) -> tuple[list, list]:
    """Decide every spacing-diacritic occurrence in a body.

    Returns (decisions, refusals). A decision is
    (start, end, replacement, before). A refusal is (offset, token, why) and
    one of them disqualifies the whole file for the accent operation.
    """
    decisions, refusals, claimed = [], [], set()
    for m in re.finditer("[" + "".join(SPACING) + "]", body):
        i = m.start()
        mark = SPACING[m.group(0)]
        left = body[i - 1] if i else ""
        right = body[i + 1] if i + 1 < len(body) else ""
        lok = left.isalpha() and composes(left, mark)
        rok = right.isalpha() and composes(right, mark)
        if not (lok or rok):
            # Not an accent. `37<U+02DA>C` is a degree sign, and the
            # composition test refuses it without anyone special-casing it.
            continue
        if lok and rok:
            lv, rv = left in VOWELS, right in VOWELS
            if lv == rv:
                tok = re.search(r"\S*" + re.escape(m.group(0)) + r"\S*",
                                body[max(0, i - 18):i + 18])
                refusals.append((i, tok.group(0) if tok else left + m.group(0) + right,
                                 "both sides compose and both are "
                                 + ("vowels" if lv else "consonants")))
                continue
            take_left = lv
        else:
            take_left = lok
        if take_left:
            start, end, src = i - 1, i + 1, left
            new = ud.normalize("NFC", left + mark)
        else:
            start, end, src = i, i + 2, right
            new = ud.normalize("NFC", right + mark)
        span = set(range(start, end))
        if span & claimed:
            refusals.append((i, body[max(0, i - 8):i + 8],
                             "two marks claim the same letter"))
            continue
        claimed |= span
        decisions.append((start, end, new, src + m.group(0) if take_left
                          else m.group(0) + src))
    return decisions, refusals


def apply_accents(body: str, decisions: list) -> tuple[str, list]:
    """Apply decisions right-to-left so earlier offsets stay valid."""
    out, changes = body, []
    for start, end, new, before in sorted(decisions, reverse=True):
        out = out[:start] + new + out[end:]
        changes.append((start, before, new))
    return out, list(reversed(changes))


def repair(raw: str) -> dict:
    """Decide one extract. Writes nothing; returns everything a caller needs."""
    generated, body = mm.split_generated(raw)
    is_ocr = "ocr: true" in generated[:600]
    res = {"ocr": is_ocr, "refusals": [], "lig": [], "acc": [],
           "stranded": [], "flag_moved": "", "minted": "", "greek": [],
           "hangul_left": 0, "body": body, "generated": generated}

    new_body, greek, res["hangul_left"] = decode_astral(body)
    new_body, lig = expand_ligatures(new_body)

    acc = []
    if not is_ocr:
        decisions, refusals = plan_accents(new_body)
        res["refusals"] = refusals
        if not refusals:
            new_body, acc = apply_accents(new_body, decisions)
    res["lig"], res["acc"], res["greek"] = lig, acc, greek
    res["new_body"] = new_body

    # A mark whose neighbour is ANOTHER mark falls through both arms: it
    # composes with neither side, so it is classified "not an accent" and left
    # silently. `A<U+02DA><U+00B4>` is the real case -- four occurrences in two
    # files. The ring composes to U+00C5 and the acute is then STRANDED beside
    # it. Composing the ring is still right and refusing the whole file for a
    # stray glyph would be worse, so the repair stands and the leftover is
    # REPORTED. It is counted here rather than left in the "not an accent"
    # bucket because that bucket means "nothing to do" -- and until this was
    # measured against the run's own output, four marks sat in it that had
    # something to do. A residue nobody can account for is the thing this
    # whole family of bugs is made of.
    res["stranded"] = [] if res["refusals"] else [
        (m.start(), new_body[max(0, m.start() - 12):m.start() + 6])
        for m in re.finditer("[" + "".join(SPACING) + "]", new_body)
        if any(c.isalpha() and len(ud.normalize("NFD", c)) > 1
               for c in (new_body[m.start() - 1] if m.start() else "",
                         new_body[m.start() + 1]
                         if m.start() + 1 < len(new_body) else ""))]

    # WHAT A PASS CREATES IS NOT VISIBLE IN WHAT IT LEAVES BEHIND.
    #
    # 0.64.0 wrote U+01FA into two files on its FIRST run, from a LEADING
    # acute on an already-composed base -- `Wavelength, <U+00B4><U+00C5>`.
    # This session audited the residue afterwards, accounted for 100% of the
    # remaining ligatures and all but four of the remaining marks, and
    # declared the mirror sound. It was not: the damage was in what the pass
    # had ADDED, and a residue audit is blind to that by construction. The
    # audit was thorough in the wrong dimension, which is what made it read
    # as conclusive. `library` found it by counting the character.
    #
    # So the pass now states what it MINTED, and refuses outright to mint a
    # character carrying two diacritics. Composing one mark onto a bare base
    # can never produce one, so this cannot fire today -- it is here to catch
    # the next person who loosens `composes`, which is exactly the edit that
    # caused it.
    minted = "".join(a for _, _, a in lig + acc + greek)
    doubled = sorted({c for c in minted
                      if c.isalpha() and len(ud.normalize("NFD", c)) > 2})
    if doubled:
        res["flag_moved"] = ("would mint "
                             + ", ".join(f"U+{ord(c):04X}" for c in doubled)
                             + ", which carries two diacritics")
        res["new_body"] = body
        res["lig"], res["acc"], res["greek"] = [], [], []
        return res
    res["minted"] = minted

    if new_body != body:
        # The self-check the symbol re-read lacked until 0.61.0. Both flags are
        # pure functions of the body, so a repair that erased its own warning
        # would be certified clean by the next sweep that looked.
        for name, fn in (("symbol_font", mm.symbol_font_suspect),
                         ("accents", mm.detached_accents)):
            was, now = fn(body), fn(new_body)
            if was != now:
                res["flag_moved"] = f"{name}: {was!r} -> {now!r}"
                res["new_body"] = body
                res["lig"], res["acc"], res["greek"] = [], [], []
    return res


def stamp_generated(generated: str, did: list) -> str:
    """Record in the front matter that the body was repaired after extraction.

    A body that no longer matches what the extractor produced has to say so:
    the extract's entire standing is that it is verbatim, and nothing else in
    the file would tell a reader otherwise.
    """
    line = f"repaired: {', '.join(did)} (offprint {mm.__version__})"
    lines = generated.splitlines(keepends=True)
    out, done = [], False
    for n, ln in enumerate(lines):
        if not done and n and ln.strip() == "---":
            out.append(line + "\n")
            done = True
        out.append(ln)
    return "".join(out) if done else generated


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1],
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

    print(f"recompose.py (offprint {mm.__version__}) over {text_dir}")
    print("DRY RUN -- nothing is written. Pass --write to act.\n"
          if not args.write else "WRITING.\n")

    files = sorted(text_dir.glob("*.md"))
    if args.only:
        want = set(args.only)
        files = [p for p in files if p.stem in want]
        missing = want - {p.stem for p in files}
        for k in sorted(missing):
            print(f"  ! {k}: no such extract")

    changed, clean, refused, moved, ocr_skipped = [], 0, [], [], 0
    stranded = []
    minted = Counter()
    hangul_left, border_files = 0, set()
    manifest = []
    for p in files:
        raw = p.read_text(encoding="utf-8", errors="replace")
        r = repair(raw)
        if r["flag_moved"]:
            moved.append((p.stem, r["flag_moved"]))
            continue
        if r["refusals"]:
            refused.append((p.stem, r["refusals"]))
            # Ligatures are a SEPARATE operation and are not held hostage by
            # an undecidable accent: "never half-repair" is about leaving some
            # NAMES fixed and some not, within one repair.
        if r["ocr"] and any(c in r["body"] for c in SPACING):
            ocr_skipped += 1
        if r["stranded"]:
            stranded.append((p.stem, r["stranded"]))
        minted.update(r["minted"])
        hangul_left += r["hangul_left"]
        if r["hangul_left"]:
            border_files.add(p.stem)
        if not r["lig"] and not r["acc"] and not r["greek"]:
            clean += 1
            continue
        did = ([f"{len(r['lig'])} ligature(s)"] if r["lig"] else []) + \
              ([f"{len(r['acc'])} accent(s)"] if r["acc"] else []) + \
              ([f"{len(r['greek'])} greek"] if r["greek"] else [])
        changed.append((p.stem, did))
        base = len(r["generated"])
        for off, before, after in r["lig"]:
            manifest.append((p.stem, "ligature", base + off, before, after))
        for off, before, after in r["acc"]:
            manifest.append((p.stem, "accent", base + off, before, after))
        for off, before, after in r["greek"]:
            manifest.append((p.stem, "greek", base + off, before, after))
        if args.write:
            p.write_text(stamp_generated(r["generated"], did) + r["new_body"],
                         encoding="utf-8")

    for k, did in changed:
        print(f"  {k}: {', '.join(did)}")

    print(f"\n  changed            : {len(changed)}")
    print(f"  already clean      : {clean}  -- on a second pass this is "
          "nearly all of them, and that is what a second pass looks like")
    print(f"  refused (accents)  : {len(refused)}")
    print(f"  flag moved, SKIPPED: {len(moved)}")
    if ocr_skipped:
        print(f"  ocr: true, accents not assessed: {ocr_skipped}  -- a stray "
              "mark in a scan is a misread glyph, not a loose accent")

    if refused:
        # NAMED, never counted. A refusal is a standing condition: these stay
        # unsearchable afterwards, and "125 files" sends the reader to a
        # 2,936-item dry run to find out which.
        print("\n  REFUSED for accents -- these keep their broken spellings:")
        for k, why in refused:
            toks = ", ".join(sorted({t for _, t, _ in why})[:3])
            print(f"    {k}: {len(why)} undecidable ({toks})")
    if hangul_left:
        # Quiet channel on purpose. These are ruled borders, they decode to
        # unassigned codepoints, and printing them beside the refusals that
        # need a person is the mistake zotero_inbox's leftover line made.
        print(f"  {hangul_left} Hangul character(s) in {len(border_files)} "
              "file(s) left alone: they decode to nothing and are the ruled "
              "border of a CJK-typeset journal")

    if minted:
        # Every character this pass PUT INTO the mirror, counted. A reviewer
        # reading this list would have seen U+01FA in the dry run, before
        # anything was written.
        print("\n  characters minted (what the pass ADDED, not what it left):")
        for ch, n in sorted(minted.items(), key=lambda kv: -kv[1]):
            print(f"    {n:8d}  {ch!r}  U+{ord(ch):04X}  "
                  f"{ud.name(ch, 'unnamed')}")

    if stranded:
        # Named, with the text, because the only useful form of "something is
        # still wrong in N files" is which ones and what it looks like.
        n = sum(len(v) for _, v in stranded)
        print(f"\n  {n} mark(s) in {len(stranded)} file(s) are STRANDED beside a "
              "letter and were not composed:")
        for k, hits in stranded:
            print(f"    {k}: " + "; ".join(repr(t) for _, t in hits[:2]))
        print("    A mark whose neighbour is another mark composes with "
              "neither side. The repair beside it still stands.")
    for k, why in moved:
        print(f"  ! {k}: a flag moved, so nothing was written -- {why}")

    if manifest:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        md = args.out / ".mirror" / f"recompose-manifest-{stamp}.tsv"
        if args.write:
            md.parent.mkdir(parents=True, exist_ok=True)
            md.write_text(
                "citekey\toperation\toffset\tbefore\tafter\n"
                + "\n".join(f"{k}\t{op}\t{off}\t{b}\t{a}"
                            for k, op, off, b, a in manifest) + "\n",
                encoding="utf-8")
            print(f"\n  manifest: {md}  ({len(manifest)} edits)")
        else:
            print(f"\n  {len(manifest)} edits would be recorded in a manifest "
                  "under .mirror/")

    if changed and not args.write:
        print("\n  Verify afterwards by DIFFING BODIES against a snapshot, "
              "never by grepping for the flag: the column re-cut was right\n"
              "  about four papers whose extracts said nothing about it, and "
              "only a whole-tree diff found that out.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
