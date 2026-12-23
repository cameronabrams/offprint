# Reading a paper you have

The extract answers most questions. These two commands cover the rest: when you need the page itself, and when you need to know what a paper cited.

## When you need the actual PDF

```
uv run --script get_pdf.py Muller2020Yield        # prints the path
uv run --script get_pdf.py --search "packed bed"  # find the key first
uv run --script get_pdf.py Muller2020Yield --open # and open it
uv run --script get_pdf.py Muller2020Yield-2     # the SECOND attachment
```

**Four sources, in order, and only the last needs an account.** This machine's
own PDF store; the local cache; then `<out>/pdf/`, if this machine holds an
archive — served *in place*, since that directory belongs to the mirror; then
Zotero.

The store comes first, and not for speed. Since 0.53.0 a paper can be digested
without its PDF going to Zotero at all — the record goes up, the file stays here
— and for those papers this directory holds the only copy that exists anywhere.
A lookup order that reached the network first would turn "the file is right
here" into an authentication error and then a 404 with no PDF behind it. It
lives at `~/.local/share/offprint/pdf` (`%LOCALAPPDATA%\offprint\pdf` on
Windows, or wherever `OFFPRINT_PDF_STORE` points), is served in place like the
archive, and is never emptied by a refresh.

**On another machine, a paper kept this way cannot be fetched**, and `get_pdf.py`
says so by name rather than reporting it as missing — a record with no
attachment used to mean one thing, that the file was deleted from the account,
and it now usually means the opposite. The extract carries the answer too: its
front matter says `pdf: local` and its banner names the machine holding the
bytes. An extract with no `pdf:` line predates the field and means `zotero`.

### `symbols:` — characters this extract could not identify

Some journals (Cadmus / Dartmouth Journal Services typesetting: JBC, Cell,
PNAS, Science, Biophysical Journal, JCP) embed a Symbol font whose character
map lands outside Greek, so a Greek letter arrives as an unmapped code. Those
are now recovered — α, β, γ and ε — rather than dropped, which they were until
2026-12-17. The failure that prompted it is worth knowing about as a reader:
`Bellais2006Aslfm` read *"ligated the -carboxylate of D-Asp to the -amino
group"*, which is grammatical, quotable, and missing the two letters that are
the whole answer.

Where a code cannot be identified it is **reported, never guessed at**, in a
`symbols:` line naming what was left:

```
symbols: 2 unidentified (U+242E, U+2432)
```

Where a character cannot be identified by **either** reader it is deleted, as
it always has been, and from 0.61.0 the line says how many and the extract
carries a banner:

```
symbols: 7 character(s) dropped, unidentified by either reader
```

**That count is exact, not an estimate.** The run held those characters before
it deleted them. Nothing in the body could recover the number afterwards,
which is the whole hazard: the sentence closes up over the hole and reads as
English. `Pinto2019Structural` renders *"average tilt angles of 18° ± 5°"* and
extracted *"average tilt angles of 18 ± 5 ,"* — a value that has lost its unit
and quotes cleanly as a different quantity. **Check every number, unit, sign
and Greek letter you take from an extract carrying this line.**

Three causes are reported separately, because they are not the same news.
`unidentified` means the character survived into the body as a visible
placeholder you can see. `dropped, unidentified by either reader` means it is
gone. `dropped, no second reader available` means pdftotext was not installed
on the machine that extracted it, so re-extracting elsewhere may recover
something.

**An extract with no `symbols:` line has NOT been checked — it does not mean
nothing was lost.** Every extract written before 2026-12-17 lacks the line, and
some of those are lossy; the line appears only on files the current extractor
has read and found something it could not place. So its absence is silence, not
a clean bill of health. A paper whose argument turns on a Greek letter is worth
checking against the PDF if its extract predates the fix. The dropped-character
half of the line cannot be swept into an old extract either, for the same
reason `columns:` cannot: it is a count taken from the PDF, not a property of
the body, so only a re-extraction can produce it.

### `symbol_font:` — characters that stand for other characters

A different failure, and the more dangerous of the two, because it leaves no
gap. Some publishers store a Symbol font's glyph slots as the **Latin
characters that share them**, so the equation

```
ΔG_app = −RT ln K_app
```

extracts as `DGapp ¼ 2RTlnKapp` — a capital `D` for Δ, `¼` for `=`, and a
digit `2` for the minus sign. That reads as a coefficient of two. Nothing is
missing, the prose around it is perfect English, and `ocr:` says `false`.
Every extraction route sees the same bytes — `pdftotext` and PyMuPDF agree
exactly — so there is no second reader to disagree and no repair to make.

An extract where this is suspected carries the evidence in its front matter
and a banner above the body:

```
symbol_font: 33 look-alike(s) (¼ Þ ð þ); 3 D-for-delta token(s) (DGaa, DGapp, DGflank)
```

**Nothing is substituted.** What each character stands for varies by font:
measured across this library, `Þ` is a close bracket in `Hessa2005Recognition`
and `≠` in `Aharoni1997Detection`. The flag tells you to render the page; it
does not claim to know what the page says.

**The counts are a floor and the line says so.** Every one of the three probes
keys on a character that is not ordinary ASCII, so a Greek letter
transliterated into a Latin one is invisible to all of them.
`Pinto2019Structural` reported `1 D-for-delta token(s)` over a file that also
writes `a` for each of eleven alphas, `q` for θ, `4` for Φ and `b` for β —
and whose one reported token was a stereochemistry `D-` at that. Read the
evidence as proof that this paper's typesetting does it, never as an
inventory of where.

As with `symbols:`, **absence means not assessed.** Measured on 2026-12-18,
559 of 2,920 extracts — 19% — trip this test. They were flagged by a one-off
sweep rather than by a refresh, because a refresh does not re-read an
attachment whose bytes have not changed; an extract added since then carries
the line from the moment it is written. An OCR extract is never assessed at
all, by design. It is also not a Nature problem: 16 of the 559 are Nature, and
the rest are Biophysical Journal, Polymer, PNAS, J. Chem. Phys., Phys. Rev. E
and three dozen others. Treat any equation, inequality, sign or Greek letter
in an extract as unverified until you have looked at the page, whatever the
front matter says.

On Cameron's library the middle one is empty: the archive was a transit buffer
for the migration between backends and was deleted on 2026-10-02 once every
attachment had been verified present in Zotero. So in practice a miss goes to
Zotero. The flags that rebuilt an archive wholesale went with the retired
refresh on 2026-11-13, so if one is ever wanted again it is rebuilt a paper at
a time, by `get_pdf.py` itself.

Fetched PDFs are cached *outside* the mirror (`~/.cache/offprint/pdf`, or
`%LOCALAPPDATA%\offprint\pdf`), so grabbing one to look at a figure does not
push it to every synced machine. A cache directory named for the retired backend
is still read while anything is in it: 536 MB across 251 files live under the
old name, many of them behind paywalls that cannot simply be fetched again, and a
hard switch would not error — it would find an empty cache and re-download in
silence.
Unknown keys, cache hits and archived papers are all handled before any network
call, so a typo never reaches an account.


### `columns:` — pages whose lines were read out of order

Some two-column papers come out of PyMuPDF with the two columns alternating
**line by line**, so a sentence breaks off and resumes in the other column.
The weld is usually mid-word, and the result is grammatical English that no
page actually says. Nothing is missing, nothing looks broken, and a phrase
search answers confidently and wrongly. `text/WILK1996Glycoprotein.md` read
that way until 2026-12-19.

From offprint 0.60.0 the extractor detects it from the page's own geometry
and re-cuts the page at its gutter. The front matter then says so:

```
columns: 5 page(s) re-cut into column order
```

That line is good news. It means those pages read correctly and that their
text differs from whatever an older extract of the same PDF held — worth
knowing if you are comparing two extracts, and nothing more.

The other half is the warning:

```
columns: 1 page(s) re-cut into column order; 2 page(s) read out of column order and NOT repaired
```

An extract with a `NOT repaired` count carries a banner above the body.
**Single words on those pages are sound and the page markers are sound; any
phrase that crosses a line break may not be.** Read the page —
`get_pdf.py <citekey>` — before quoting anything from such a file.

**No line at all means NOT ASSESSED**, exactly as for `symbols:`. Every
extract written before 0.60.0 lacks it, and some of those are interleaved: a
measurement over the 261 cached PDFs found 14 affected, and the library holds
2,929 extracts against PDFs that are mostly no longer on disk. The check
needs the PDF's geometry, so an existing extract cannot be swept for this the
way `symbol_font:` was — only a re-extraction can answer it.

Two things it does not cover, both found in the same report and both still
open: a page that misplaces whole lines without ever putting two columns side
by side (`Georjon1997Molecular`'s abstract), and a running head or
corresponding-author footnote spliced into the middle of a body sentence
(`Salzwedel1993Expression`, `Kinloch2002Toughening`).


### `accents:` — an accent that became a character of its own

Some publishers emit a diacritic as a separate character beside the letter it
belongs to, so **Brügger** arrives as `Br€ugger`, **Noël** as `No€el` and
**Schrödinger** as `Schr€odinger`. Nothing is missing: the name is all there,
one character too long and in the wrong order.

```
accents: 11 detached diacritic(s) (Br€ugger, Kr€ausslich, M€ucksch)
```

Two consequences, and the second is the one that bites quietly:

- A name copied out of the extract is **misspelled**.
- A search of the extract for the **correct** spelling returns nothing rather
  than a match. That is true of your own grep, of a reference list, and of
  `citemap.py`, which matches deposited references to our citation keys by
  surname — so `Kr€oger` never finds Kröger.

Across the library this produces a **confident partial** rather than an empty
result, which is worse: measured on extract bodies, a search for `Nosé` finds
55 and misses 65, `Müller` finds 73 and misses 92, `Kalé` finds 10 and misses
27. An empty result makes you search again; a 55-hit result does not.

**And a hit on the correct spelling does not mean that file is clean.** The
`authors:` line in an extract's front matter is generated from Zotero, so it
is spelled correctly even when every occurrence in the paper's own text is
broken — which is what happens whenever the person is an author of the paper
as well as cited in it. `Bordat2002Shear` reads `Müller-Plathe` on line 4 and
`Mu¨ller-Plathe` everywhere below it. More generally: a `grep` of `text/` can
match something this tool wrote rather than something the paper says, and
nothing in the result tells you which.

Read the name off the rendered page before citing it. As with the other two
flags, **absence means not assessed**; and note that the glyph sits before
its letter in `Br€ugger` but after it in `Ru€egg`, so nothing is substituted
— even one publisher is not consistent about where it goes.

Separately, and **not** flagged: the same thing happens with ordinary spacing
accents across a much larger part of the library — `Mu¨ller`, `Nose´`, `A˚`
for Ångström. Those are not reported anywhere yet. Treat an unusual-looking
name in any extract as worth checking against the page.

### `operators:` — math operators that arrived as ordinary ASCII

**The most dangerous of the four, because nothing about it looks wrong.** A
second symbol-font encoding puts math operators on the character slots of
ordinary punctuation and digits:

| the paper prints | the extract says |
|---|---|
| `P > 0.5` | `P . 0.5` |
| `0.7 < ρ < 0.8` | `0.7 , r , 0.8` |
| `T = 298 K` | `T 5 298 K` |
| `100 ± 25 nm` | `100 6 25 nm` |
| `50 Å × 72 Å` | `50 Å 3 72 Å` |

Every substituted character is a common, valid token in the position it lands
in. `P . 0.5` reads as a finished sentence; `100 6 25 nm` reads as three
numbers. **A comparison can be silently reversed, an uncertainty can vanish,
and a factor of ten can read as a digit** — and the three flags above are
blind to all of it, because each of them keys on a character that is not
ordinary ASCII. Greek set in the same font lands on Latin letters, so ρ is `r`
and λ is `l`.

```
operators: 3 x-for-times; 1 =-for-5; 16 <>-for-,.; a floor, not a tally
```

The line reports **evidence, not a mapping**, for the reason `symbol_font:`
does: the same character means different things in different papers, so a
table learned from one paper turns a real `3` into an operator in the next.

Two things to know about the count. It is a **floor** — every route keys on a
shape in prose, and operators inside tables and figure captions are invisible
to all four, deliberately, because judging those put the false-positive rate
at roughly eleven in twelve. And **this flag and `symbol_font:` coexist**: a
third of the extracts carrying one carry the other, with different sentences
damaged each way, so a `symbol_font:` line is no reason to think the operators
were checked.

Absent means NOT ASSESSED. The flag arrived in 0.67.0 and no extract written
before it carries the line; it is not assessed for an `ocr: true` extract
either, where a stray `5` is a misread glyph rather than a font on an ASCII
slot.

**If you need a number, an inequality or a unit out of a flagged extract, read
it off the page** — `get_pdf.py <citekey>`. Quoting one from the text is how a
wrong value gets into a manuscript looking entirely plausible.

### `rotation:`

    rotation: kept 3, 7, 12; likely 7

A page whose letters all appear shifted by a constant — a broken embedded
font — reads as `HOLXP-RXUQDORI7KHRUHWLFDO` where the paper says
`Journal of Theoretical`. **It is not a page anyone would quote. It is a
page no search can find**, which is the same failure as a ligature or a
broken accent and is why the line exists.

**The two lists are lists of different things, and a file carrying three
numbers in the first and one in the second is correct:**

- **kept** — every page that tripped the rotation test and was kept anyway,
  because the rest of the document did not corroborate it. This is an audit
  record. Most entries are false positives: bibliographies and reference
  lists trip the test because they contain almost no ordinary English words,
  and before 0.72.0 pages like these were silently DELETED rather than
  recorded.
- **likely** — the subset that looks like a real rotation rather than a
  sparse page, and the only one that earns a banner. Render these.

An **absent line means NOT ASSESSED**, as everywhere else here; it is not
written for an `ocr: true` extract, where the text layer was thrown away.

**A page is only dropped for rotation when at least half its document's
judgeable pages trip the test**, because a broken font is a property of the
font and usually sets the whole document. One page in thirty is a false
positive; thirty in thirty is `Morel2001Proliferation`.

### `pages_absent:`

A gap in the page markers — `<!-- p. 1 -->` then `<!-- p. 3 -->` — has three
very different causes, and until 0.71.0 they left the identical trace.
This line says which, **by page number**:

    pages_absent: dropped 2; image-only 11, 13, 15; blank 29

- **dropped** — the page had a text layer this run could not read, and
  neither could the second reader, so it was discarded. **Text that is in
  the PDF is not in this file.** A loss; render the page.
- **image-only** — the page carries images and no text at all. Nothing was
  lost in extraction, but **whatever the page shows cannot be found by
  searching this file, and a search that comes back empty has not ruled it
  out.** A figure can carry a residue number, a value or a label that
  appears nowhere else in the paper — `Fu2018Structure` assigns R696 only in
  a figure, and the string `696` is on none of its 29 text layers. Render
  the page.
- **blank** — nothing there. Nothing to do, and no banner.

An **absent line means NOT ASSESSED**, never "no page is missing": every
extract written before 0.71.0 lacks it, and 59 of them are missing at least
one page. It is not written for an `ocr: true` extract, where every page was
rasterised.

### `repaired:`

An extract body is normally verbatim: whatever the extractor read off the
PDF, unchanged. **A `repaired:` line in the front matter means that is no
longer strictly true** — a sweep has rewritten characters in the body after
extraction, and the line says which kinds, how many, and which version of
the tool did it.

There is **one `repaired:` line however many sweeps have run**: a later one
appends its clause to the existing line rather than adding a second key.

Repairs exist in three scripts, all deterministic and none a guess.
`recompose.py` writes the first three:

- **ligature** — `reﬁned` written back as `refined`, so the word answers a
  plain search. The single characters U+FB00–FB04 only; a run of four or
  more `ﬃ` is a square-root vinculum and is left alone.
- **accent** — `Mu¨ller` written back as `Müller`, where the publisher
  emitted a spacing diacritic beside the letter it belongs to.
- **greek** — a Greek letter that arrived as a Hangul syllable, because
  something dropped a plane bit off the mathematical-italic form. `10 휇m`
  written back as `10 μm`, which had been printing as `10 m`.

Nothing is substituted on a guess. Where the mark could belong to either
neighboring letter and no rule decides — `Kra¨usslich`, `Doman´ski` — the
**whole file** is refused and keeps its broken spellings, so a file is never
part-repaired. An extract with `ocr: true` gets ligature repair but never
accent repair: a stray diacritic in a scan is a misread glyph.

`respace.py` writes the other two:

- **gap space** — a NO-BREAK, THIN, NARROW NO-BREAK, EN, EM or HAIR space
  written back as an ordinary ASCII space. Each becomes exactly one space;
  this is not a whitespace-run collapse, so a gap space that already sat
  beside a real space becomes two spaces and a phrase search across it still
  fails.
- **zero-width** — a ZERO WIDTH SPACE, ZERO WIDTH JOINER or BYTE ORDER MARK
  deleted. These render as nothing, so deleting them reproduces the printed
  page; they are overwhelmingly inside broken URLs.

`reletter.py` writes the last one:

- **Latin-1 ligature** — a `®` or `¯` standing in for the letters it
  replaced, written back. The clause names the substitution it undid, as in
  `Latin-1 ligature (®->fi, ¯->fl)`, because **the glyph does not decide the
  letter and the file does**: `®` is `fi` in `Li2001Phage`
  (`immunode®ciency`), `ff` in `Andrianov2018Potential` (`di®erent`) and the
  letter `v` in `Manz1999Flow` (`®elocimetry`), while `¯` is `fl` in most
  files and `fi` in two.

  The sense is settled per file from that file's own words, using the rest of
  the library as the dictionary, and a file whose sense cannot be settled is
  left alone entirely. Three things are never touched: a genuine REGISTERED
  SIGN (`Lipozyme®`), an overbar on a variable (`¯β`, `¯mj`, the `G¯o` model),
  and a one-letter run — `¯x` expands to `fix`, which is a word, and x-bar is
  what was meant.

  Checking for leftover `®` or `¯` is a **body** question: the `repaired:`
  clause names the substitution it undid, so it contains those characters
  itself and a grep over whole files counts 72 of them that are not in any
  paper.

So if you are searching an extract that has **no** `repaired:` line, a word
containing `fi`, `fl`, `ff`, `ffi` or `ffl` may still be stored with a
ligature or a look-alike, and a European surname may still be broken. Search
both spellings.

**SOFT HYPHEN is never touched**, in any file. It renders as a hyphen at a
line break and as nothing elsewhere, and nothing downstream can tell those
apart: `un<SHY>certain` wants the character deleted and `X<SHY>ray` wants it
turned into a hyphen, and `Trabuco2008Flexible` writes `X<SHY>ray` eight
times without ever spelling either `X-ray` or `Xray`. So 110 extracts keep
their soft hyphens, 56 of them among the files `respace.py` otherwise
repaired — those are improved and still broken, and the run names them.

`chars:` still records what the extraction read, so on a repaired extract it
will differ slightly from the body's length. That is deliberate.

### Searching extracts: ligatures, and why a grep can be half complete

**Half the extracts write `fi` and `fl` as single ligature characters**, so
`refined` is stored as `reﬁned` and a plain `grep refined` on that file
returns **zero**. Measured over 2,936 extracts: `ﬁ` in 1,460 of them,
`ﬂ` in 1,373, `ﬃ` in 397, `ﬀ` in 336.

The effect on a search is a confident partial, not an error. Plain-form
completeness: `influence` 51%, `significant` 54%, `confirmed` 54%,
`flexible` 56%, `refined` 57%, `specific` 57%.

**So a grep of `text/` for any word containing `fi`, `fl`, `ff`, `ffi` or
`ffl` has to search both forms.** `pressure profile` finds 11 extracts,
`pressure proﬁle` finds 21, and either form finds 29. Nothing in the
11-hit result says it is 38% of the answer.

### Searching extracts: a space that is not a space

The same failure with a different character. `grep -F 'et al'` matches 2,515
extracts; **37 write it with a non-ASCII space, and in 24 of those every
occurrence uses the odd character**, so the paper is invisible to the search
rather than undercounted. `Xiao2020Hiv`, `Ward2017Hiv` and `Wrobel2020Sars`
are among them.

`respace.py` repairs two of the three kinds. What a search still has to
allow for afterwards:

- **SOFT HYPHEN**, 8,817 occurrences in 110 extracts, deliberately untouched.
  `charac<SHY>teristics` does not answer `grep characteristics`.
- **The gap this does not close.** 5,233 of the repaired gap spaces already
  sat beside an ASCII space, so they are now a double space. `grep
  'Polycarbonate: Liquid'` still misses `Polycarbonate:  Liquid`.
- **Four space-like characters outside the approved set**: PUNCTUATION SPACE
  (`Xu2021Conformational`, `Steele2007Prion`), SIX-PER-EM SPACE
  (`Xu2021Conformational`), IDEOGRAPHIC SPACE (`Laurencin1996Tissue`,
  `Vacatello1980Computer`) and PARAGRAPH SEPARATOR (`Dahirel2011Coordinate`,
  7,293 of them).

## What a paper cites

```
uv run --script refs.py FANG1995Polycyanate            # every reference
uv run --script refs.py FANG1995Polycyanate --have     # only the ones you hold
uv run --script refs.py FANG1995Polycyanate --missing  # only the ones you don't
```

Two sources, in order. First Crossref, keyed by the paper's DOI: the
publisher's own deposited reference list, structured, with DOIs on the
individual references. That is the good case, and it covers roughly three
quarters of the DOIs in the library — but almost nothing published before about
1995, because the practice did not exist yet. Failing that, the list is parsed
out of the extracted text, which handles numbered reference lists and
author-year lists that came out one entry per line, and does badly on reflowed
two-column ones. The output always names the source it used.

Each reference is then matched against `library.bib` and the rule is shown:
`doi` and `title` are reliable, `title-in-raw` and `author-year+` less so. The
matching is deliberately conservative — the same author publishing twice in a
year is common enough that surname-plus-year is not treated as a match — so the
error you should expect is a reference you own being reported as not found, not
a reference being tagged with the wrong key.

Which makes the useful reading of `--missing` "here is what to go look at",
and the useful reading of `--have` "here is what to cite from your own shelf".

## A record can have more than one attachment

`text/<key>-2.md` is a second *file* on the same reference, not a second paper —
supporting information, a corrigendum, sometimes the paper itself. Ask for it by
the same name the extract carries: `get_pdf.py <key>-2`.

The first attachment is not always the article. `Brenner1990Empirical`'s first
is a one-page errata sheet that opens with an unrelated erratum; the 14-page
paper is the second. Until 2026-09-24 `get_pdf.py` could only serve the first
and rejected `<key>-2` as an unknown citation key, so following the extract's own
advice to check a quotation against the rendered page produced a different
paper's document under the right name.

Two things now guard that. Asking for a plain key on a record with several
attachments says so on stderr and names the others. And a downloaded file whose
page count does not match what the extract records is served with a warning and
a non-zero exit, because the order this script sees is not promised to be the
order the refresh numbered them in.

### Which records actually have a second attachment

```
uv run --script get_pdf.py --attachments
```

One bulk listing, no downloads — `itemType=attachment` against Zotero, which is
the direct analogue of the `/files` call this was built around. It reports, for
every record with more than one extract, how many PDF attachments the library
currently holds, and names two different problems:

- **ORPHAN** — the mirror wrote `text/<key>-N.md` but the account no longer
  reports that many attachments. The file was deleted after it was extracted,
  so **the extract may be the only remaining copy of that document.**
  It cannot be regenerated, and it must not be deleted to force a re-extraction.
- **DUPLICATE** — two extracts of one record with the same body: the same file
  attached twice. Nothing is lost by ignoring it, though a search will hit the
  paper twice.
- **NEAR-DUPLICATE** — the same, where the two differ slightly, as two scans of
  one article do. A prompt to look, not a verdict: exact equality is too strict
  to catch these, and `Shan2011How`'s two extracts are the same paper at 99.3%.
- **NO BASE** — the first attachment produced no extract, so `text/<key>.md` does
  not exist and only `<key>-2` onward do. Such a record is in `index.md` and
  `library.bib` but appears in no extraction report, which is worth knowing
  before concluding the mirror does not have the paper.

Every pair of a record's extracts is compared, not each one against the base —
with no base there is nothing to compare against, and that is exactly the case
where two copies of one paper hide.

The bodies are compared rather than the files, because the front matter names the
key and so `<key>-2.md` and `<key>.md` always differ as bytes even when they came
from the same PDF.
