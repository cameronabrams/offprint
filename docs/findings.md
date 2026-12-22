# Findings

A record of what was asked of a paper and where the answer sat — the one hand-written directory in an otherwise generated mirror.

## Findings: what was asked, and where the answer was

The mirror preserves what a paper *says*. `finding.py` preserves what was *asked* of
it, so a question answered once is not re-derived from nothing six months later.

```
uv run --script finding.py --key Jo2007Automated \
    --question "does it optimize the protein's embedding?" \
    --page 2 --asked-by pestifer-manuscript \
    --quote "one should align it in a local machine and then upload it"
```

Records land in `findings/<citekey>.md`, one file per paper, **append-only**. A
finding later found wrong gets a `RETRACTED` record pointing at it and the original
stays, so how long a wrong claim stood is visible rather than tidied away. A
`CHECKED` record is likewise appended, carrying who checked and when — which makes
"what fraction of these has anyone verified?" a question with an answer.

**There are three append verbs.** `--check N` writes `CHECKED`: a person
re-verified the record against the PDF. `--retract N` writes `RETRACTED`: the
record is withdrawn. `--note-on N --text "…"` writes `NOTE`: information that
arrived later and is neither — a code printed in the paper turning out to be a
typo, a figure read off the rendered page at 450 dpi. Only the first two settle
anything, and `--replay` counts a `NOTE` without letting it change a verdict.

A `NOTE` takes free prose over as many lines as it needs, which the other two do
not; their bodies stay a single `re: N` line. Write one with:

```bash
uv run --script finding.py --key Grenier2020Optimization --note-on 1 --by cfa \
    --text "the PDB code printed in the paper is a typo; the real entry is 6ONH"
```

Two properties do the real work:

- **The quote is verified before the record is written.** It must actually appear in
  `text/<citekey>.md` under the marker page claimed for it, after Unicode and
  whitespace normalization. A quote that cannot be found is refused, not filed with a
  warning. If it turns up on a different page, the error says which.
- **The locator is the string the journal prints.** Not every journal paginates by
  page: Phys. Rev. X prints `021039-2` on the second page of article 021039, and a
  topical review in J. Phys. Condens. Matter prints `R863`. `2` and `863` are not
  places a reader can look up, so `--journal-page` takes the folio whole, the
  derivation carries the printed form into the record, and a bare number supplied
  for a journal that prints a folio is completed to it — out loud. An unrecognized
  form is refused by name rather than stripped down to its digits, which would read
  the page range `12-15` as page 15.
- **The record stores the extract's characters, not the submitted ones.** The quote
  check normalizes en dashes, typographic quotes and ligatures on both sides, so a
  quote can pass it and still differ from the page. What goes into the append-only
  file is the extract's own wording, and the run says when it substituted. Where the
  PDF broke the line is not preserved: that is a fact about the PDF, not the sentence.
- **The page offset is derived, never trusted.** `finding.py` reads the recurring
  page number out of each page's running head or footer and takes the offset a
  majority of pages agree on. On fourteen papers whose offsets had been worked out by
  hand it got thirteen right and refused the fourteenth — a two-page note with no
  usable footer. It has never returned a wrong offset, which is the property that
  matters: a refusal costs a minute, a wrong locator ships.

## Re-checking what is already written

```
uv run --script finding.py --replay              # every record, every file
uv run --script finding.py --replay --key Lin1999Effect
uv run --script finding.py --replay --all        # including wording-only differences
```

`--replay` re-runs every record in `findings/` against its extract and **writes
nothing**. It passes each record's own stored folio back to the tool, which is what
makes a refusal mean something: a record and the tool disagreeing about the printed
page is a claim one of them is wrong, and over the first real corpus that found five
durable records carrying a wrong journal page. Two of those needed no tool at all —
a sibling record in the same file, on the same marker page, already held the right
answer.

Records the library has already retracted or checked by hand are marked and still
reported, because the tool disagreeing with a person is more interesting rather than
less — and that marking is what showed, the first time it ran, that five apparent
defects were repairs made weeks earlier.

**A retracted record is not a live problem, in the counts or in the exit status.**
These files are append-only, so a repaired record stays in the file and disagrees
with the tool forever; live and retracted are counted apart, live rows print first,
and quote drift never sets the status: every record written before 0.50.0 may carry
a folded character, and a standing condition like that would pin it at 1 until the
last one is re-recorded. A run with nothing live says so and still prints the rows —
exit 0 is not silence.

**The status says which kind of problem it found**, because the two it can find
are not the same kind of thing:

| exit | meaning |
|---|---|
| 0 | nothing live |
| 1 | a **live disagreement**: this tool and a stored record read a paper's page differently, and a person has to decide which is right |
| 3 | only **block(s) this tool could not read**, which is a complaint about a file's format and implicates no paper at all |

1 wins when both are present, and both are listed either way. Before 0.66.0 both
exited 1, so a replay run as a go/no-go went red over two correct prose paragraphs
that had nowhere to live, and told you nothing about whether any paper was
involved — a check that is always failing is a check nobody reads.

**Nothing is repaired:** the fix is a `RETRACTED` record written by whoever owns
the library.

**A record locates a passage; it never substitutes for one.** Consulted instead of
the extract it becomes a paraphrase indistinguishable from the source, which is what
deterministic extraction exists to prevent. Every file says so in its own header.
