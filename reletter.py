#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]   # transitive: mirror imports it for DEFAULT_OUT
# ///
"""reletter.py -- put back the letters a Latin-1 glyph was standing in for.

    uv run --script reletter.py --out ~/Sync/library            # DRY RUN
    uv run --script reletter.py --out ~/Sync/library --write

A typesetting era, concentrated 1997-2006, stores the **fi** ligature as `®`
and **fl** as `¯` -- not deleted, not kept as U+FB01, but substituted for a
different and perfectly valid Latin-1 character. `Li2001Phage` is the clear
case: `grep -c immunodeficiency` returns 0 on an HIV paper that uses the word
eight times, because it is stored as `immunode®ciency`. Measured over the live
library: 211 extracts, 5,336 letter-adjacent occurrences.

This is a different family from the one `recompose.py` repaired. That used an
explicit U+FB00-FB04 table and could not have touched these.

## The glyph does not determine the letter. The FILE does.

That is the whole design, and the obvious rule is wrong four ways -- each
measured on this library, and each of them a wrong word written into the one
artifact that outlives the PDF:

- `¯` means **fi**, not fl, in `Andrianov2018Potential` (46: `speci¯c`,
  `identi¯cation`, `Scienti¯c`, `¯rst`) and `Suplatov2020Easyamber` (16), with
  zero fl-evidence in either. A global `¯`->fl writes `identiflcation`.
- `®` is not always a ligature. In `Manz1999Flow`, `Langer2003Advances` and
  `Thompson2002Pore` it is the letter **`v`**: `Re®.` is Rev., plus
  `in®estigated`, `respecti®ely`, `®elocimetry`, `Quantitati®e`.
- `®` is also a genuine REGISTERED SIGN, 256 occurrences: `Lipozyme®` 42,
  `PONDR®` 22, `Strep-tag®`, `CellTiter-Glo®`, `Waters®`. And the trap inside
  that trap: `signi®-` and `coef®-` close a word the same way and ARE
  ligatures, broken by a line-break hyphen.
- A `¯` with no letter before it may be a word-initial ligature (`¯ow`, `¯ux`,
  `¯eld`) or an OVERBAR on a variable (`¯h`, `¯x`, `¯mj`). `Abrams2010Large`
  writes `¯mj` -- m-bar, subscript j -- so a Latin/Greek split fails: `¯β` is
  excluded and the Latin `¯mj` beside it is not.

So the sense is decided **per file, from that file's own occurrences**, using
the rest of the library as the dictionary. A file whose sense cannot be
settled is refused WHOLE and named. A refused file is cheap; a wrong word is
not.

## Run length decides, and word-ness is dangerous at exactly one letter

For an occurrence with no letter before it, expanding the token and keeping
the reading that is a real word is sound above one letter and actively
misleading at exactly one, which is where the bars are:

    run  occ  expands to  corpus count, case-sensitive
    ¯t     4  fit         3,945
    ¯g     2  fig           683
    ¯x    28  fix           259
    ¯n    13  fin            57

**The more common the short word, the more confident the wrong answer**, and a
physics paper bars exactly these letters. A one-letter run is refused whatever
it expands to -- the gate is run length FIRST, then word-ness.

## What the dictionary is, and the one way it could mislead

`VOCAB` is every alphabetic token in every extract BODY, counted
case-sensitively, which is this literature's own English rather than a
dictionary that has never heard of `velocimetry`. Case matters: scoring a
lowercase run against a capitalized word is how `fig` was once reported as
42,189, which is `Fig`.

The corpus includes the damaged files, which is harmless in the direction
that matters -- a damaged token contains the glyph, so it can never be the
clean word a candidate is tested against. It does mean a file is judged
partly by its own clean words, which is intended: those are the file's own
evidence.

Idempotent: `®` and `¯` are not among the characters it writes, so a repaired
body offers nothing to repair. Asserted per file rather than reasoned about,
because a migration is at its most dangerous once it has succeeded.
"""

import argparse
import re
import sys
import unicodedata
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mirror as mm                                          # noqa: E402

GLYPHS = {"®": "REGISTERED SIGN", "¯": "MACRON"}
# What each glyph is allowed to stand for.
#
# **`ff` is here because the dry run found it, not because anyone predicted
# it.** `Andrianov2018Potential` writes `E®ect`, `Ho®mann`, `di®erent`,
# `cut-o®` and `sca®old`, so in that one file `¯` is fi and `®` is ff. The
# first version of this table lacked it and REFUSED the file rather than
# guessing, which is the behavior to keep: a sense missing from this tuple
# costs a refusal, and a sense wrongly inferred costs a wrong word.
#
# `v` is `®` only. Measured, no file evidences `¯` as a single letter, and
# admitting one would put every overbar in reach of a one-letter
# substitution.
SENSES = {"®": ("fi", "fl", "ff", "v"), "¯": ("fl", "fi", "ff")}
LETTER = re.compile(r"[A-Za-z]")
# A token is a run of letters, the glyph, and a run of letters: the glyph may
# sit at either end, so both runs may be empty.
OCC = re.compile(r"([A-Za-z]*)([®¯])([A-Za-z]*)")
# A word must be written this often, plainly, for the corpus to vouch for it.
MIN_CORPUS = 5
# How many times to re-run the substitution before giving up on a fixpoint.
MAX_ROUNDS = 6
# ...and how many times to rebuild the DICTIONARY and start over.
#
# **The pass enriches the dictionary it reads, so one round is not a
# fixpoint.** Repairing `immunode®ciency` puts `immunodeficiency` into the
# corpus, which can settle a different file that was one vote short -- and
# measured, it does: a second run over an already-swept library found
# `Deuerling1999Trigger` newly settled at fl=4. Converging here is what makes
# "run it twice" and "run it once" the same thing, which is the property
# 0.64.0 lacked in four places and that only a second dry run exposed.
VOCAB_ROUNDS = 8
# A file's sense needs this many settled occurrences before it is believed.
MIN_VOTES = 2
# ...and must beat the runner-up by this much.
#
# **Zero tolerance was the first rule and it was too strict**, for a reason
# worth keeping: one token can be genuinely ambiguous while the file is not.
# `o®er` is `offer` under ff and `over` under v, and both are words this
# corpus writes, so `Andrianov2018Potential` scored ff=20 v=1 and was refused
# over a single coincidence. The margin is what separates a file whose sense
# is contested from a file with one word that happens to read both ways.
DOMINANCE = 5
# Characters this sweep is allowed to mint. Anything else is a bug and the
# run says so by name rather than writing it.
MINTABLE = set("filv")


def build_vocab(paths) -> Counter:
    """Every alphabetic token in every BODY, counted case-sensitively."""
    vocab = Counter()
    for p in paths:
        _, body = mm.split_generated(p.read_text(encoding="utf-8",
                                                 errors="replace"))
        vocab.update(re.findall(r"[A-Za-z]{2,}", body))
    return vocab


def occurrences(body: str):
    """Yield (start, before, glyph, after) for every glyph in the body."""
    for m in OCC.finditer(body):
        if m.group(2):
            yield m.start(2), m.group(1), m.group(2), m.group(3)


def known(vocab: Counter, word: str) -> bool:
    return len(word) > 1 and vocab.get(word, 0) >= MIN_CORPUS


def vote(vocab: Counter, before: str, glyph: str, after: str) -> set:
    """Which senses turn this occurrence into a word the corpus writes?

    Only a WORD-ATTACHED occurrence votes -- letters on both sides. A
    word-initial run is exactly where the overbars are, and a word-final one
    is where the registered signs are, so neither gets to decide what the
    glyph means for the whole file.
    """
    if not (before and after):
        return set()
    return {s for s in SENSES[glyph] if known(vocab, before + s + after)}


def decide(vocab: Counter, body: str) -> dict:
    """Per glyph: the sense this file's own words settle, or why not."""
    out = {}
    for glyph in GLYPHS:
        tally, shared = Counter(), 0
        for _, before, g, after in occurrences(body):
            if g != glyph:
                continue
            v = vote(vocab, before, g, after)
            # **Only a DISCRIMINATING occurrence votes.** `o®er` is `offer`
            # under ff and `over` under v, and both are words this corpus
            # writes -- so it says nothing about which sense this file uses,
            # and counting it for both put `Manz1999Flow` at v=11 ff=3 and
            # lost the margin on a token that agreed with everyone.
            if len(v) == 1:
                tally[v.pop()] += 1
            elif v:
                shared += 1
        shown = ", ".join(f"{s}={n}" for s, n in tally.most_common())
        if shared:
            shown += f"; {shared} ambiguous, not counted"
        if not tally:
            out[glyph] = (None, "no word-attached occurrence resolves to a "
                                "word the corpus writes")
            continue
        (best, n), = tally.most_common(1)
        runner = max([v for k, v in tally.items() if k != best], default=0)
        if n < MIN_VOTES:
            out[glyph] = (None, f"only {n} occurrence evidences {best}; "
                                f"{MIN_VOTES} needed ({shown})")
        elif runner and n < runner * DOMINANCE:
            out[glyph] = (None, f"contested, no {DOMINANCE}x margin ({shown})")
        else:
            out[glyph] = (best, shown)
    return out


def substitute(vocab: Counter, body: str, senses: dict) -> tuple[str, list, Counter]:
    """Rewrite what the decided sense covers; leave and count the rest."""
    edits, left = [], Counter()
    pieces, at = [], 0
    for start, before, glyph, after in occurrences(body):
        sense = senses[glyph][0]
        why = None
        if sense is None:
            why = "file unsettled"
        elif before and after:
            why = None                      # word-attached: the decided case
        elif not before and after:
            # Word-initial. Run length FIRST, then word-ness.
            if len(after) < 2:
                why = "one-letter run (overbar)"
            elif not known(vocab, sense + after):
                why = "word-initial run expands to no corpus word"
        elif before and not after:
            # Word-final. A hyphen means the word continues on the next line,
            # which a registered sign never does.
            nxt = body[start + 1:start + 2]
            if nxt == "-":
                why = None
            elif not known(vocab, before + sense):
                why = "word-final, expansion not a corpus word (trademark?)"
        else:
            why = "isolated glyph (overbar or bare sign)"
        if why:
            left[f"{glyph}: {why}"] += 1
            continue
        pieces.append(body[at:start])
        pieces.append(sense)
        at = start + 1
        edits.append((start, glyph, sense))
    pieces.append(body[at:])
    return "".join(pieces), edits, left


def repair(vocab: Counter, raw: str) -> dict:
    generated, body = mm.split_generated(raw)
    res = {"edits": [], "left": Counter(), "minted": Counter(),
           "senses": {}, "refused": None, "new_body": None,
           "operators": None,
           "generated": generated}
    if not any(g in body for g in GLYPHS):
        res["senses"] = {g: (None, "glyph not present") for g in GLYPHS}
        return res
    # **Deciding and substituting are iterated TOGETHER, because one glyph
    # can hide another.** `Deuerling1999Trigger` writes `®re¯y` for
    # `firefly`: the two glyphs are separated by `re`, so the scanner hands
    # the `¯` no letters before it and the occurrence reads as word-initial
    # with a one-letter run -- unvotable and unrepairable. Only once the `®`
    # has become `fi` does `fire¯y` present the `¯` as word-attached, at
    # which point the file settles it as fl.
    #
    # Deciding once on the original body therefore leaves work that a later
    # run would do, which is the same non-idempotence 0.64.0 shipped. A
    # sense already settled is never revisited; later rounds only fill in
    # the glyphs that had no answer.
    senses, new_body, edits, left = {}, body, [], Counter()
    for _ in range(MAX_ROUNDS):
        fresh = decide(vocab, new_body)
        senses = {g: (senses.get(g, (None, ""))[0] and senses[g] or fresh[g])
                  for g in GLYPHS}
        new_body, more, left = substitute(vocab, new_body, senses)
        if not more:
            break
        edits += more
    else:
        res["refused"] = f"did not settle within {MAX_ROUNDS} rounds"
        return res
    res["senses"] = senses
    res["edits"], res["left"] = edits, left
    if not edits:
        return res

    # **Every character this pass mints, counted, before anything is written.**
    # 0.64.0 wrote `Ǻ` into two extracts and the residue audit could not see
    # it, because what a pass CREATES is not visible in what it leaves behind.
    # Counted as a DELTA, not as a set difference: every letter this pass
    # writes is already somewhere in the body, so `set(new) - set(old)` is
    # empty and would report nothing on a pass that is all substitution.
    delta = Counter(new_body) - Counter(body)
    res["minted"] = Counter({c: n for c, n in delta.items()})
    stray = {c for c in res["minted"] if c not in MINTABLE}
    if stray:
        res["refused"] = ("would mint a character outside the table: "
                          + " ".join(f"{c!r} U+{ord(c):04X} "
                                     f"{unicodedata.name(c, '?')}"
                                     for c in sorted(stray)))
        return res

    # **Two flags must not move, and the third is expected to.** `symbols:`
    # and `columns:` are not recomputed at all: they are facts about the
    # extraction run and the page geometry, which this pass cannot touch.
    #
    # `symbol_font:` and `accents:` key on characters this pass neither
    # writes nor deletes -- `¼ þ ð Þ`, a run of `ﬃ`, a `€` beside a letter --
    # so any movement in them is a bug in this script and is refused. The
    # D-for-delta route is the one that could plausibly move, by minting a
    # `DGxxx` token, and refusing is exactly right for that.
    #
    # `operators:` is different, and refusing on it was wrong for two files.
    # Its routes key on `, . 5 6 3 1`, none of which this pass can delete --
    # it only ever ADDS letters. So what moves is the `prose_share` GATE
    # around an unchanged character, not the evidence. `Briggs2003Structural`
    # reads `Figure 6 re¯ects`, and repairing it to `reflects` drops one
    # `+--for-6`: the flag gets MORE correct, and refusing cost 99 real
    # repairs to preserve a false positive. Reported, never refused.
    for name, fn in (("symbol_font", mm.symbol_font_suspect),
                     ("accents", mm.detached_accents)):
        if fn(body) != fn(new_body):
            res["refused"] = (f"{name} flag moved, which this pass cannot "
                              f"legitimately do: {fn(body)!r} -> "
                              f"{fn(new_body)!r}")
            return res
    before, after = (mm.ascii_operator_suspect(body),
                     mm.ascii_operator_suspect(new_body))
    if before != after:
        res["operators"] = (before, after)

    # **Idempotence, asserted rather than reasoned about.** A glyph surviving
    # the pass is not by itself a fault -- an overbar, a registered sign and a
    # one-letter run are all left on purpose -- so the check is that a SECOND
    # pass finds nothing more to do, which is the property a re-run depends on.
    _, more, _ = substitute(vocab, new_body, senses)
    if more:
        res["refused"] = (f"not idempotent: a further pass would make "
                          f"{len(more)} more edit(s)")
        return res
    res["new_body"] = new_body
    return res


def main() -> int:
    ap = argparse.ArgumentParser(
        description=__doc__.splitlines()[0],
        formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, default=mm.DEFAULT_OUT)
    ap.add_argument("--write", action="store_true",
                    help="write the repairs; without it this is a dry run")
    ap.add_argument("--only", nargs="*", metavar="KEY",
                    help="limit to these citation keys")
    ap.add_argument("--version", action="version", version=mm.__version__)
    args = ap.parse_args()

    print(f"reletter.py (offprint {mm.__version__}) -- "
          f"{'WRITE' if args.write else 'DRY RUN'} over {args.out}")
    text = args.out / "text"
    paths = sorted(text.glob("*.md"))
    if not paths:
        print(f"! no extracts under {text}")
        return 1
    if args.only:
        want = set(args.only)
        todo = [p for p in paths if p.stem in want]
        for k in sorted(want - {p.stem for p in todo}):
            print(f"! no such extract: {k}")
    else:
        todo = paths

    # The dictionary is every body, but only a body holding a glyph can ever
    # change -- so the rest is tokenized once and the loop re-reads the few.
    print(f"  building the dictionary from {len(paths)} extract bodies...")
    base, live = Counter(), {}
    for q in paths:
        _, body = mm.split_generated(q.read_text(encoding="utf-8",
                                                 errors="replace"))
        if any(g in body for g in GLYPHS):
            live[q] = body
        else:
            base.update(re.findall(r"[A-Za-z]{2,}", body))
    print(f"  {len(live)} of them hold a glyph; converging the dictionary...")

    vocab, rounds = None, 0
    for rounds in range(1, VOCAB_ROUNDS + 1):
        vocab = base.copy()
        for body in live.values():
            vocab.update(re.findall(r"[A-Za-z]{2,}", body))
        moved = False
        for q, body in list(live.items()):
            r = repair(vocab, "x\n---\n*Cite as `K`.*\n" + body)
            if r["new_body"] and r["new_body"] != body:
                live[q], moved = r["new_body"], True
        if not moved:
            break
    else:
        print(f"! the dictionary did not settle in {VOCAB_ROUNDS} rounds")
        return 1
    print(f"  settled after {rounds} round(s)")
    paths = todo

    changed = clean = refused = 0
    edits = 0
    minted, left, refusals, decisions = Counter(), Counter(), [], []
    opmoved, planned = [], []
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    manifest = args.out / ".mirror" / f"reletter-manifest-{stamp}.tsv"
    rows = ["key\toffset\tglyph\twrote"]

    for p in paths:
        raw = p.read_text(encoding="utf-8")
        r = repair(vocab, raw)
        for g, (sense, why) in r["senses"].items():
            decisions.append((p.stem, g, sense or "-", why))
        if r["refused"]:
            refused += 1
            refusals.append((p.stem, r["refused"]))
            continue
        left.update(r["left"])
        if not r["edits"]:
            clean += 1
            continue
        changed += 1
        if r["operators"]:
            opmoved.append((p.stem, *r["operators"]))
        edits += len(r["edits"])
        minted.update(r["minted"])
        rows += [f"{p.stem}\t{o}\t{g}\t{s}" for o, g, s in r["edits"]]
        did = sorted({f"{g}->{s}" for _, g, s in r["edits"]})
        planned.append((p, mm.rewrite_extract(
            raw, mm.stamp_repaired(
                r["generated"],
                [f"Latin-1 ligature ({', '.join(did)})"]),
            r["new_body"])))

    print(f"\n  {changed} extract(s) repaired, {edits} edit(s); "
          f"{clean} already clean; {refused} refused")

    print("\n  characters minted, counted before anything was written:")
    for c, n in minted.most_common():
        print(f"    {n:7d}  {c!r} U+{ord(c):04X} "
              f"{unicodedata.name(c, '?')}")

    settled = [d for d in decisions if d[2] != "-"]
    print(f"\n  per-file sense, {len(settled)} settled:")
    for key, g, sense, why in sorted(settled):
        print(f"    {key:34} {g} -> {sense:3}  {why}")

    # A file that never held the glyph, and one whose only occurrences are
    # overbars, are both "not settled" and neither is news. The named list is
    # for a file that HAS the shape and still could not be called.
    quiet = ("glyph not present", "no word-attached")
    unsettled = sorted(d for d in decisions
                       if d[2] == "-" and not d[3].startswith(quiet))
    if unsettled:
        print(f"\n  ! {len(unsettled)} glyph(s) present but NOT settled -- "
              f"named, because these stay unsearchable:")
        for key, g, _, why in unsettled:
            print(f"    {key:34} {g}      {why}")

    if opmoved:
        print(f"\n  {len(opmoved)} file(s) whose `operators:` flag changed. "
              f"This pass only ADDS letters, so no evidence character was\n"
              f"  lost -- what moved is the prose gate around one. Not a "
              f"refusal; listed so the front matter can be re-read:")
        for key, b, a in opmoved:
            print(f"    {key}\n        was {b!r}\n        now {a!r}")
    if left:
        print("\n  occurrences deliberately left, by reason:")
        for k, n in left.most_common():
            print(f"    {n:7d}  {k}")
    if refusals:
        print(f"\n  ! {len(refusals)} file(s) REFUSED whole:")
        for key, why in refusals:
            print(f"    {key}: {why}")

    if not args.write:
        print("\n  DRY RUN -- nothing written. Re-run with --write.")
        return 0

    # **The manifest is written BEFORE the first extract, and the whole
    # report is printed before either.** 0.70.1 did it the other way: it
    # wrote each extract inside the reporting loop and the manifest at the
    # end, so a crash anywhere in between left the library modified with no
    # record of what had changed -- which is exactly what happened. A
    # variable shadowing `args` raised `AttributeError` nine lines after a
    # summary that read as a clean finish, and a `--write` would have
    # rewritten 46 extracts and died before the manifest existed. The record
    # of a destructive act has to be durable before the act, not after it.
    if len(rows) > 1:
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("\n".join(rows) + "\n", encoding="utf-8")
        print(f"\n  manifest written FIRST: {manifest}")
    for q, text in planned:
        q.write_text(text, encoding="utf-8")
    print(f"  {len(planned)} extract(s) written")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
