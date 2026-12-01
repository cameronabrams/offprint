# Adding papers to the library


```{note}
**The commands, in one place:**

    uv run --script zotero_inbox.py              # dry run over <out>/inbox/
    uv run --script zotero_inbox.py --yes
    uv run --script zotero_inbox.py --key Abrams2013Enhanced paper.pdf --yes

Identification — everything on this page about working out which paper a file
is — lives in `identify.py` and was never backend-specific. What
`zotero_inbox.py` adds is the other half: it **creates an attachment** on a
record that already exists, and since 0.29.0 **the record
under it** when the paper has a DOI and nothing in Zotero holds it. A paper
identified by title alone is reported, not added: a title match is enough to
attach to a record a human already made, not to mint one. `--no-create`
restores the older refusal.

It refuses three further things, each because the alternative is a library that
is wrong rather than one that is missing something: a file whose bytes are
already attached to that record (checked by md5 before anything is created), a
PDF with no readable text, and a record it had to guess at.

Since 0.32.0, **`--yes` over the inbox files what the dry run listed and
nothing else.** The dry run records each file's bytes and its decision; a file
that appears in `inbox/` afterwards, or whose bytes or destination have
changed, is reported and left alone, and `--yes` with no dry run behind it
refuses outright. A file you name on the command line is exempt — naming it is
approving it.

The archive lags by one refresh for a newly filed paper: the bytes go to Zotero,
and `<out>/pdf/` gets its copy when the next refresh fetches them back.
```

Two paths into the library: a PDF you downloaded by hand, and a reference with
no PDF behind it. Both write to your live account, and both are dry-run by
default.

## Filing PDFs you downloaded yourself

Open access covers under half the library, and publisher sites block scripted
downloads even for articles that are free to read — so fetching a paywalled PDF
stays a human job. Uploading it afterwards does not.

Save the PDF into `inbox/` under whatever name the publisher gave it, then:

```
uv run --script zotero_inbox.py --dry-run    # what it thinks each PDF is
uv run --script zotero_inbox.py --yes        # file exactly what that listed
```

It works out which paper each file is, attaches it to the matching Zotero
record — creating the record from the DOI if it is new — and moves the file out
of the inbox into the cache outside the mirror, so finished work does not sync
to every machine. Run the refresh afterwards and the text appears in `text/`
like any other paper. Your part is one Save As; Zotero never has to be
opened.

Identification tries the file name, the PDF's embedded metadata, a DOI printed
on the first two pages, and finally a Crossref search on the first page's text.
Whatever it finds is checked before use: the title the DOI resolves to has to
appear on page 1. Anything that fails that check stays in the inbox with a note
rather than being filed against the wrong reference.

Two things follow from that. A scanned PDF has no text to check against, so
name it for its DOI — `10.2172_219366.pdf`, first underscore standing in for
the slash — and it will be filed, marked as unverified. And DOIs from outside
Crossref resolve too (OSTI reports, Zenodo deposits, most theses), because
lookups go through doi.org rather than one agency's API.

Some things have no DOI to be identified by at all — DTIC and NTIS reports,
theses, conference proceedings. For those, drop a JSON file next to the PDF
with the same stem, holding the fields a record needs:

```json
{ "type": "report",
  "title": "Dilatometry on Thermoset Resins",
  "year": 1991,
  "source": "NRL Memorandum Report 6848, Naval Research Laboratory (DTIC ADA239276)",
  "authors": [{"first_name": "Arthur W.", "last_name": "Snow"}] }
```

A sidecar overrides identification completely — nothing is looked up, and what
you wrote is what gets filed. Since there is no DOI to match on, duplicates are
caught by an exact title match instead. The sidecar travels with its PDF into
the cache, so the metadata you typed once stays with the file.

A paper that is new to the library has no citation key until the next refresh,
so its cached PDF is named for its DOI at first. `get_pdf.py` renames it the
moment the key exists, rather than downloading a second copy.

The folder syncs, so you can drop a PDF on the Windows desktop and file it from
anywhere. Nothing is uploaded until you confirm.

### Keeping the PDF off Zotero

Zotero's storage will not hold ten thousand papers. `--local` files the
**record** and keeps the file here:

```
uv run --script zotero_inbox.py --local --yes
```

The record still goes to Zotero, because the record is what says you found this
paper at least once — it is only the bytes that stay behind, in
`~/.local/share/offprint/pdf`. Everything else about filing is unchanged:
the same identification, the same four refusals, the same dry run.

The next refresh gives the paper its citation key, renames the stored file to
match, and extracts it exactly as it would a paper in Zotero — the same
no-text check, OCR handling and garbled-page repair, because it runs through the
same code. Until that refresh the file waits under its record id in
`<store>/.pending/`, since a citation key is minted once, by the refresh, and
nothing else is allowed to invent one.

The extract that comes out says `pdf: local` in its front matter and names the
machine holding the file, because on any other machine `get_pdf.py` cannot
produce the page and the usual advice to check a quotation against it does not
apply there.

**Promoting a paper later** is the command you already have:

```
uv run --script zotero_inbox.py --key Muller2020Yield \
    ~/.local/share/offprint/pdf/Muller2020Yield.pdf --yes
```

After that the record has a real attachment, the next refresh re-extracts from
Zotero's copy, and the front matter stops saying `local`. An OCR'd extract is
not downgraded by that re-read: the refresh keeps the better of the two.


## Adding a paper with no PDF behind it

The mirror is one-way. `zotero_push.py` adds a single reference to Zotero itself
from an arXiv ID or a DOI:

```
uv run --script zotero_push.py --arxiv 2507.07887              # dry run
uv run --script zotero_push.py --doi 10.1088/2632-2153/ae4b07
uv run --script zotero_push.py --arxiv 2507.07887 --yes        # create it
```

It touches nothing in the mirror. The record is created in Zotero, and the
next refresh brings it back down like any other reference — with a citation key,
extracted text if you later attach a PDF, and a row in `index.md`.

Metadata comes from arXiv's Atom API or from Crossref, so you get real authors
and a real year instead of a stub to fix up by hand later. "Real year" means the
**issue** year: Crossref's `issued` is the date a paper first appeared *online*,
so for an Advance Access paper it is a year early. Both writers prefer
`published-print`, falling back to `issued` only for work that was never printed —
a preprint, a data set, a born-digital journal. arXiv preprints go in
as `type: journal` with `source: arXiv`, because the mirror's document shape
has no preprint type and journal + source is the convention the whole library
already uses.
