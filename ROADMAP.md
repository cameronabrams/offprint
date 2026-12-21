# Roadmap

What this tool is likely to do next, why, and — for the things deliberately not
being done — what would change that. Items move by being finished or by being
struck out with a reason; nothing here is a promise about a date.

---

## 1. Zotero as a second backend, then the primary one

**Why.** Mendeley's API is running on inertia. The developer portal's most
recent content is dated **2 November 2020**, and the last substantive change was
the February 2021 round that *removed* endpoints. There is no sunset notice and
no sign of maintenance either. Meanwhile Elsevier encrypted the local Mendeley
database, so Zotero's local importer only works against Mendeley Desktop 1.18,
from before the encryption; the supported migration path is an **online import
through the same API this tool depends on**. The escape route runs through the
thing that might fail, which is the argument for not being caught flat-footed.

Zotero, by contrast, is developed by a non-profit whose whole team it employs,
is open source, and keeps its data in a local SQLite database you can read
without asking anyone. The longevity case is not that the organization will
outlive Elsevier — it is that if it did not, the data is still readable.

**Exposure today is low and should be stated plainly**, so this is done
carefully rather than urgently: the mirror is one-way, so `library.bib`, the
page-marked extracts, `annotations/` and `findings/` are already a complete,
service-independent corpus. If the API went dark tonight, what stops is refresh
and filing — not the library.

**The hard part is not the API. It is the citation keys.**

`assign_citekeys` assigns a key once per *document id* and never changes it, and
those keys are cited in manuscripts and are the file names under `findings/`.
A naive re-import under Zotero item ids would reassign all ~2,700 of them: every
citation in a draft would rot and every findings file would orphan. So:

- [x] Namespace the identifiers (`mendeley:<id>`, `zotero:<id>`) in
      `citekeys.json` and in `state.json`, which is keyed by Mendeley *file* id.
      **Done 2026-09-24**, before any key is assigned from a second source, which
      was the whole point — it is impossible to retrofit safely afterwards.
      Migration is automatic and idempotent; a bare id still reads as Mendeley's,
      so a map written by an older version stays readable. Verified against the
      live library on a copy: 2,727 of 2,727 keys resolve to the same paper, no
      key text changed, and 2,733 of 2,733 attachment states keep their filehash,
      so nothing re-extracts.
- [x] Write the migration map by matching old records to new: DOI first, then
      title+year, then by hand. Report the unmatched rather than guessing —
      roughly 17% of this library's records carry no DOI.
      **Done 2026-09-29**, `zotero_migrate.py`: **2,739 of 2,739**, nothing left
      by hand. DOI 2,291 · title+year 405 · duplicate group 36 · title 4 · fuzzy
      title 3. The map is a bijection, and its keyset is exactly `library.bib`'s
      — checked by the library session against the `.bib` rather than against
      `citekeys.json`, so it is not the same list agreeing with itself.

      Verified against fields the matcher never reads, **over all 2,739 pairs**:
      first-author surname agrees on 2,738, and the one that differs is a
      mangled name in the source (`Binder, M.Woods, L.`, a missing separator,
      split differently by each side). Year agrees on 2,738, with one record
      carrying no year on either side.

      The first run of that check reported 2,731 of 2,736 and 2,735 of 2,735,
      which is the failure this file keeps recording in other forms: **a
      denominator that shrinks to fit the numerator reads as a perfect score.**
      Both gaps were the checker's, not the map's — it folded diacritics by
      deleting the letter, and it read Zotero creators only where
      `creatorType == "author"`, which silently dropped all three of this
      library's patents: `Abrams2016Compositions`, `Antczak2003Methods` and
      `Brinn1969Purification`, each `itemType: patent` in Zotero, with `inventor`
      creators, a null `date` and the year in `issueDate`. Named here so the
      claim is checkable, which is how the library session confirmed it: all
      three are in `library.bib` with author and year present. Every record in
      the `.bib` except `BenkikindYaml` carries both, so the skips were the
      Zotero-side read and never missing data. See item 7 for why they were hard
      to find from the `.bib` side.

      A check that skips a record must say how many it skipped, in the same
      breath as the score.

      Two things made the difference between 98.5% and 100%. Zotero's import
      writes `&#8208;` where the BibTeX has a hyphen, so normalizing punctuation
      before entities left `8208` standing as a word in otherwise identical
      titles — half the initial misses. The rest are records filed two or three
      times in Mendeley with no DOI; where both sides hold the same number of
      copies they are interchangeable and get paired in a stable order, and where
      the counts differ nothing is guessed.
- [x] Assert, as a test, that every pre-migration citation key still resolves to
      the same paper afterwards. This is the acceptance criterion; everything
      else is mechanics. It is in `test_mirror.py` and it covers the case that
      matters next: entries from a second backend added to an existing map must
      not renumber the first backend's.

**The mechanics really are mechanics.** The Mendeley-specific surface in
`mendeley_mirror.py` is one base URL, one media type string, one `Mendeley`
class and two `document_id` references. Extraction, page markers, BibTeX,
annotations and findings all work on a generic document/file/annotation shape.

- [x] **Test the escape hatch before relying on it** — run Zotero's online
      importer once and confirm items, attachments and annotations arrive intact.
      An exit nobody has tested is not an exit.
      **Done 2026-09-28**, into the real library rather than a throwaway, because
      by then it was the migration and not a rehearsal. 2,739 records, and the
      four Mendeley folders arrived as subcollections of an import wrapper — so
      `folders.json` keys gain one level of prefix under Zotero. Attachments:
      2,745 real files (2,739 PDF + 6 other), which is exactly what the mirror
      holds, counted independently. The 2,894 the API first reports include 149
      `linked_url` bookmarks that are links, not bytes.

      Annotations were the one thing that did not come across cleanly, and it
      does not matter: Mendeley held 15, all of them `(p. 0)` publisher strings
      like `Publisher: Royal Society of Chemistry`. Not one highlight in the
      library. Zotero shows 2 annotations and 14 notes, the same nothing.

      The real size was **4.48 GB** (4.17 GiB — `du -h` prints the second and
      storage tiers are sold in the first), so Zotero's 6 GB tier covers it. It
      may not be needed at all: with file sync off the API returns **404** for
      `/items/<key>/file`, which is the measurement that settles the backend
      shape — records from the API, PDFs from local disk.
- [x] Abstract the client behind the small interface the rest of the code
      already implies: list documents, list files, fetch file, list annotations.
      **Done 2026-11-13.** `harvest_attachments` takes a
      `fetch(file_id) -> bytes` and no client at all — that function is the
      entire backend interface, and it is required rather than defaulted, so a
      caller cannot reach a backend it did not name. The retired client went
      with it.

      **CORRECTED 2026-10-02. The first version of this item said Zotero holds
      no attachment bytes at all, and it was wrong by 39%.** The claim rested on
      a 12-item sample in which every attachment reported `md5: None`, and then
      on a whole-library dry run reporting "already in Zotero: 0". The live
      upload answered `{"exists": 1}` for **1,060 of 2,608**.

      The error is one inference: **`md5: None` in item metadata does not mean
      no bytes in storage.** It means the item does not record a file. Only the
      upload-authorization request consults storage, and a dry run never makes
      one — so the dry run could not have known, and its zero was a restatement
      of the same unreliable field rather than a second source. The caveat
      originally kept beside the number ("`md5: None` strictly means 'not in
      zotero.org storage'") was itself the mistaken reading, stated as the
      careful one. The library session found this and recorded it as its own.

      What survives: the adapter must carry each attachment's **filename**, not
      just an id, because the archive is named `<citekey><real suffix>` and the
      suffix comes from that filename. An adapter exposing only an id and a
      download URL cannot find the bytes it needs.

      What does not survive: "the local archive is the only source of bytes."
      Zotero could already serve a large minority of them before the upload, and
      after it, all 2,608. `find_archived()` is resilience and bandwidth, not
      the sole supply. `<out>/pdf/` was the copy that was not behind a service
      — until 2026-10-02, when Cameron deleted it; see item 19. The durability
      argument was his to make and he made it differently.
- [x] Decide what "primary" means for the writing scripts. **Closed
      2026-11-13 by deletion rather than by decision**: there is one account,
      every writer is a `zotero_*` one, and the three that could have pointed
      at a second are gone. If a second backend ever lands, this question
      returns and the answer is not inherited from here.
- [ ] **Decide whether the first Zotero refresh re-extracts everything.** It
      will by default, and that is not a small default. `state.json` is keyed by
      attachment *file* id; Zotero's ids are not Mendeley's, so every attachment
      reads as new, `prior` is empty, the filehash cannot match, and all ~2,700
      are downloaded and extracted again. Checked, not assumed.

      That is not harmful — a failed extraction leaves the existing text file
      alone — but it decides a real question. Re-extraction needs every PDF
      readable, which means either Zotero File Storage (the API serves files only
      from there, not from WebDAV or linked files) or the files on local disk.
      **The alternative is an adoption path**: where a citation key already has
      `text/<key>.md` and the new attachment is otherwise unknown, record the
      state entry as adopted instead of re-extracting. That trades verification
      for bandwidth, and the citation key is the anchor either way.

      Re-extracting also regenerates every extract with current code, which
      would clear the 1,087 carrying control characters as a side effect. The
      adoption path does not, and those two facts have to be decided together.

---

## 11. Getting the PDFs into Zotero — `zotero_attach.py`, built 2026-10-01

Cameron bought the 6 GB tier and granted write on the existing API key the same
day. The archive is 2,740 files and 4,468,935,079 bytes — 4.47 GB, 4.16 GiB —
so it fits either way the tier is counted.

**This is smaller than it sounds, because the attachment items already exist.**
The 09-28 import created every one as `imported_file` with a parent, a filename,
a content type and `md5: None`. So the job is supplying bytes for items that are
already linked, not creating 2,740 attachments. `zotero_attach.py` **never
creates one**: where Zotero has no `imported_file` child, it reports. Inventing
an item is a different kind of write and nobody asked for it.

Protocol verified against Zotero's own docs on the day rather than written from
memory: authorization POST with `If-None-Match: *`, then `prefix + bytes +
suffix` to the returned URL under the content type it names, then a registration
POST carrying the upload key. `mtime` is milliseconds; the docs say so twice and
seconds would be accepted and wrong.

**Pairing is the one place this can be wrong without anyone noticing.** 71
archived files carry a `-N` suffix across 62 records. One archived file against
one attachment is unambiguous and covers the rest. Several are paired on file
extension only where that is unique on both sides and the two sets agree;
anything else is **reported, not guessed**, which is the rule that took
`zotero_migrate.py` from 98.5% to 2,739 of 2,739. A wrong pairing files one
paper's PDF under another's citation key, and nothing downstream would ever say
so.

Zotero's child order is never used to decide anything. It is *measured*: on
every record paired by extension, the run reports whether child order would have
agreed. Enough agreement and index order becomes a defensible fallback for the
records that cannot be paired at all — but that is a later decision made on
evidence, not a shortcut taken now.

- [ ] **The first live run is `literature`'s**, and should start with `--limit`
      or a single `--key`. A dry run performs no write at all: it stops before
      the authorization, which is itself a POST.
- [x] **Both metadata decisions made by Cameron, 2026-10-01: do them.** The
      script now PATCHes each attachment to describe the file it is given,
      before uploading it.

      `Vanommeslaeghe2009Charmm` declared `application/octet-stream` for a
      complete PDF under a mangled `.-_charmm_g` filename, so Zotero would have
      stored a PDF it did not treat as one. And Mendeley's filenames are
      replaced throughout by the archive's own `<citekey><ext>`, which is the
      name `library.bib`, `text/<key>.md` and `findings/` already use — one name
      for one paper across the whole system, instead of a per-service accident.

      Three properties keep a bulk metadata write from being the dangerous kind,
      and they are the same three `mendeley_edit.py` needed. Zotero's PATCH is a
      real partial merge, so unnamed fields are untouched. Only fields that
      actually differ are sent, so a re-run after a partial failure writes
      nothing. And a content type is never invented: bytes that are not a PDF
      keep whatever the item declares, because `looks_like_pdf` knows one thing
      and the function must not pretend to know more.

      A 412 is reported and the item left alone — never re-read and retried,
      since a retry overwrites exactly the edit that caused the conflict.
      `--no-metadata` uploads bytes only.

### What the first dry run found, 2026-10-01 — including two defects in this script

`literature` ran it against `3e35d96` and wrote the log up at
`~/.local/state/fleet/drops/zotero-attach-dryrun-20261001/`. 2,582 would upload,
4,212,233,505 bytes; 2,582 + 158 stranded = 2,740 exactly, so every archived file
is accounted for. Zero already in Zotero, which confirms the 12-item sample as a
census. `Vanommeslaeghe2009Charmm` is the only content-type correction in the
whole run; every other PATCH is a filename.

**My estimate of the at-risk set was low, and wrongly scoped.** I said 71 files
across 62 records from counting `-N` suffixes in the archive. The real figure is
158 files across 88 records, because `-N` only describes *one* of three ways
pairing fails. The other two I had not thought of: **24 records whose Zotero item
has no `imported_file` attachment at all**, and 3 count mismatches. The 61
no-unambiguous-pairing records are the class I did estimate, and that part was
close.

**Defect 1: a record with nothing archived was invisible.** `Hoover1979Exact`
appears nowhere in 5,263 lines. Its only attachment was the PNG that was deleted
that morning, so it has no archived file, and the problem report was keyed on
records that *have* files. A record with nothing to upload said nothing at all —
the same silence 0.12.0 fixed in the extraction report, arriving by a different
road and in a script written after that fix. Those records are now listed under
their own heading.

**Defect 2: I asked for a number the code could not produce.** The child-order
agreement figure was computed only for records already paired by extension, and
a record pairs by extension only when its extensions differ — which is never the
case for the records that needed the evidence. The measurement could not fire in
the one situation it was designed to inform, and it printed nothing at all when
the count was zero, so its absence was indistinguishable from a zero. I then
told the library session to report a figure I had never seen the code emit. It is
gone, replaced by `--pair-by-order`: an explicit, off-by-default guess whose
proposed pairing the dry run prints for every record it would apply to, so the
decision is checked by a person rather than inferred from a statistic.

**Pairing now allows the counts to differ**, which fixes two of the three
mismatches honestly. All three were that morning's deletions — Zotero still holds
a stub for each removed file — so `Bailey1967Crystal` is one archived `.pdf`
against a `.pdf` and a `.cif`, and a unique extension match is not a guess.
`Shan2011How` stays reported: two PDFs among three attachments cannot be told
apart.

- [x] **The 24 records with "no attachment to put them in" had one.** Not a
      migration finding at all — a third link mode the filter dropped. Zotero
      has four and **two of them are storage-backed**: `imported_file` and
      `imported_url`. The filter kept one.

      All 24 have exactly one child and all 24 are `imported_url`, each with
      `application/pdf`, an `m-api-<uuid>.pdf` filename and `md5: None` — the
      same shape as every `imported_file` in the census. A real bookmark looks
      nothing like it: the `linked_url` child of `Vanommeslaeghe2009Charmm` has
      no filename and an empty content type. `imported_url` is what Mendeley's
      import produced for attachments it had recorded as fetched from a URL; the
      provenance differs, the storage behavior does not.

      **The function was called `imported_files`, and that is how this stayed
      invisible.** The name made the filter look obviously correct, and the
      docstring reasoned carefully about the mode it excluded on purpose while
      never mentioning the one it excluded by accident. A comment explaining why
      one thing is out reads, at a glance, as an account of everything that is
      out. It is now `storage_attachments`, with all four modes named and a
      reason beside each.

      The second half is worse than the 24 and the library session flagged it
      without being able to measure it: **a record holding both an
      `imported_file` and an `imported_url` child.** The old filter saw one of
      them, so the arithmetic ran against a short count and "1 archived file
      against 1 attachment" came out *unambiguous* — a confident wrong pairing,
      which is the one outcome this script is built to refuse. With both modes
      counted it is two `.pdf` candidates and therefore a report.

- [x] **ANSWERED, and at a scale nobody set out to measure.** `library`
      reported 2026-10-05 that `Weeks1971Role` was step 1 of the upload and
      came back with 857,517 bytes, matching md5 and a `%PDF-` header. That is
      one record, and it rests on `Weeks1971Role` having been `imported_url`,
      which is asserted rather than shown here.

      The stronger evidence is already on disk and needed no write and no
      query. `state.json` holds a status per attachment, and `ok`, `ocr`,
      `garbled`, `no-text` and `not-pdf` are all verdicts a reader can only
      reach **after receiving bytes**. On the Zotero side: 2,652 `ok`, 121
      `ocr`, 12 `garbled` — **2,785 of 2,789 attachments demonstrably served
      their bytes back.** Whichever 24 the `imported_url` records are, they are
      in that 2,785 unless they are among the four below. The upload path works
      for both storage-backed modes; that is settled.

- [ ] **NEW 2026-10-05, found while checking the above: four attachments have
      no bytes, and no refresh has said so.** `2EPBZYCA`, `W2Q4HEVE`,
      `EWTQJLR8`, `M7HLHPRC` each carry `status: failed` with a **404 from the
      file endpoint** — the item exists, the file does not.

      `failed` is deliberately not in `DONE_STATUSES` (1b9ca98: "a failed entry
      is unfinished work, not a result"), so every refresh should retry these
      four and report four failures. `library`'s last two runs reported **0
      failed**. Both cannot be true, and the likely reconciliation is that
      these four are **stale entries for attachments no longer in Zotero** —
      the current run lists 2,780 attachments against 2,789 state entries, so
      at least nine entries describe things that are gone.

      That is worth fixing either way, because the two cases are
      indistinguishable from the file: **nothing prunes a state entry whose
      attachment has disappeared, so a dead `failed` looks exactly like a live
      one.** If instead they ARE live, the refresh is reporting a clean run
      over four attachments it cannot read, which is the silent-skip family
      this repo has now hit five times.

      **RESOLVED the same day.** `library` checked all four read-only against
      `items/<key>`, the file endpoint and Zotero's deleted log, with
      `Q5IWNJIM` as a positive control (200 and 302). All four are 404 on both
      and present in the deleted log; a trashed-but-not-emptied item would
      still answer with `data.deleted=1`, so these are permanently deleted.
      None appears in `.mirror/deleted-20261003T223611Z.json`, so
      `zotero_delete.py` did not remove them — most likely they were children
      of the 11 duplicate records pruned on 10-02, which `library` marked
      UNVERIFIED rather than asserting.

      So they are **not** `--stubs` candidates after all: there is nothing left
      in Zotero to delete. That item stays open.

      **DONE and independently verified, 2026-10-05.** `library` pruned on
      0.29.9 and diffed `state.json` against a pre-prune backup
      (`~/.local/state/library/state.json.pre-prune-20261005`): exactly the 7
      named keys removed, **0 added, 0 changed**, and the extract body-hash
      diff unchanged.

      That check verifies the property the design rests on and that no test
      here asserts: **the set destroyed is the set that was named.** A prune
      that silently took an eighth entry would have looked identical in the
      run output, because the run output is what named the seven. Only a diff
      against a copy taken beforehand can tell those apart — which is why the
      backup, not the report, is what made this safe.

      0.29.7 reports stale entries on every refresh and names any recorded
      `failed`, which closes the ambiguity. `--prune-state` removes them and is
      guarded against its own coupling: the stale set comes from *this run's*
      listing, so an empty or short listing would condemn state for an intact
      library and cost a full re-extraction. An empty listing is a broken run,
      not an empty library. `--only` cannot prune, because pruning is a
      whole-library claim and `--only` does not speak for the mirror.

      **The three `ok` stale entries lose no text if pruned**, checked by
      `library` 2026-10-05: R83UG3SX and 6DB5XCSI were parked copies of
      sibling records' PDFs (Hirota2000Effecta, Daoulas2005Detailed) whose
      text lives on under the siblings, and HNH4IS55 equals `Shan2011How.md`.
      Caveat kept in their words: for the first two the match is pages+chars,
      not a body hash, because those bodies are no longer on disk — strong,
      not proof.

      **`citations/` is a second orphan directory, since 2026-10-16.** When
      `library` deleted three duplicate `Sullivan1998Induced*` records at
      Cameron's word, the next refresh left **four** files behind, not two:
      `text/` and `citations/` for each. A citations file for a deleted record
      is worse than a stale extract — it carries resolved citation keys and
      reads as current. `--stale` now names them, by the record's absence from
      `library.bib` rather than by a missing extract, because a refresh
      deletes nothing and the extract survives too. It still removes nothing:
      one flag, one claim.

      **Four orphan extracts remain in the mirror** —
      `Shan2011How-3.md`, `Hirota2000Effect-2.md`, `Daoulas2005Molecular-2.md`
      — all byte-identical in body to live extracts — and, since 2026-10-14,
      `Abraham2015Gromacs-2.md` (attachment H529ZEWH), which is a different
      case: not a duplicate of anything but the extract of a non-paper PDF
      that reached Zotero through the `--yes` race item 33 records, and whose
      attachment `library` then deleted. Sweeping them is OPEN and
      is deliberately **not** attached to `--prune-state`: that flag's claim is
      "Zotero no longer lists this attachment", and a file being safe to delete
      is a different claim on different evidence. It took a body-hash
      comparison to establish, and it did not follow from the first at all.

      The method is worth copying: `library` ran a **positive control** through
      the same two endpoints in the same session. Without it, four 404s are
      equally consistent with "these are gone" and "my credentials or base URL
      are wrong" — and the second has been the true answer before in this
      fleet.
- [x] **The headline counter reported lines as records.** On `8970622`: 2,608
      to upload, 4,250,487,080 bytes, and the arithmetic closes at 2,740. But
      the header announced "123 record(s) uploaded nothing" where the truth is
      **131** — 69 with no archived file plus 62 that could not be paired, no
      overlap.

      One list held both the per-record headline and the indented
      `--pair-by-order` hint lines, and `len()` of it was printed as a count of
      records: 62 records plus 61 hints is 123. It **under**-reported, which is
      the direction that hides records rather than inventing them, and it landed
      close enough to the real figure to read as right. The third instance today
      of the same family, and the first where the number was present and wrong
      rather than absent.

      Two rules out of it, both now enforced by a test. A count of records comes
      from a list holding only records — `unpaired`, `no_archive` and
      `write_errors` are three lists because they are three different things,
      and the last is per-attachment and must not be added to a record count.
      And **the file arithmetic has to close**: every archived file is uploaded,
      already present, stranded, or withheld, and the tool says whether that
      sums to what is in `pdf/` rather than leaving a reader to check. The
      library session did that addition by hand and that is how this was caught.

**An honest negative, recorded because a fix with no instances is still worth
distinguishing from one that repaired something.** Zero records in this library
hold both an `imported_file` and an `imported_url`, so the confident-wrong-
pairing hazard was real in principle and had no instances here. It was checkable
only because the failure message prints the link modes — which is the argument
for printing them.

**And the `--pair-by-order` hint lines earned their place.** The library session
could see that `Brenner1990Empirical` would pair correctly, and that
`Won2001Influence` would hand a Won paper a Shan filename, and that
`Theodorou1989Variablea` would pair melt-surfaces against melt-solid-interfaces.
The filenames carry author names and subject words; a person reads that in
seconds. The agreement statistic that this replaced could not have shown it, and
could not have been computed at all. If the 62 are ever to be resolved
automatically, that filename text is the signal to use — not ordering.

### The upload ran, 2026-10-02

Cameron authorized it directly, to the library session, after declining to have
it lifted by relay through here. **Done and verified independently:** a random
sample of 30 single-attachment records compared Zotero's md5 against the local
file's — 30 of 30 match, 0 mismatch, 0 missing.

    uploaded 1,548 · already in Zotero 1,060 · patched 2,599
    1,548 + 1,060 + 132 stranded + 0 withheld = 2,740, the archive exactly

One transient: `authorize` on `PMNRQQQJ` returned HTTP 502, was retried once and
succeeded. `Zheng2008Random` carries its md5. The retry path earned itself.

**A fourth counter defect, same family as the other three.** The summary printed
`uploaded: 1548 (4,246,587,930 bytes)` — but that byte total accumulated for
every file the run read and offered, including the 1,060 Zotero already had. The
library session proved it arithmetically rather than by reading the code: the dry
run over 2,608 files reported 4,250,487,080 bytes, the live run 4,246,587,930,
and the difference of exactly 3,899,150 is the six files already done under
`--key` and `--limit 5`, which `needs_upload()` then skipped before the read. So
the figure was bytes *considered*, attached to a count of files *sent*. Bytes
actually uploaded were not recoverable from the output at all.

Now two totals: `sent_bytes`, incremented only after a successful transfer, and
the read-and-offered total, labeled as such. And a dry run says plainly that it
cannot know how much would really be sent, because it never authorizes.

**Four counting defects in one tool in two days** — a silent zero, a measurement
that could not fire, lines counted as records, and a byte total labeled as a
different byte total. Three of the four read as plausible and only one looked
missing. Every one was found by someone running the tool and adding the numbers
up by hand, none by reading the code. That is the argument for the tool doing
the addition itself, which it now does.

### The 62 are done — 2026-10-02, by hand, with evidence

`literature` worked through every one and uploaded them.

    pairings.tsv: 126 lines, each carrying its evidence
    uploaded 85 (152,674,932 bytes sent) · already in Zotero 41 · patched 126
    85 + 41 + 6 stranded + 0 withheld = 132, reconciles

It verified 18 of the evidence-based pairings by md5 — chosen as the ones where a
swap would be a real error, supplement-against-paper and part I-against-part II —
18 correct, 0 wrong.

Both of the day's late fixes earned themselves on this run. The sent-versus-read
split printed `85 (152,674,932 bytes sent)` beside `read and offered:
216,503,800 across 126`; under the old single counter it would have reported
216 MB as sent. And the dry-run caveat about `md5: None` printed exactly where it
was needed, because 41 of the 126 turned out to be already held.

**Two records still refuse, correctly** — not three. `literature` first reported
`Won2001Influence` as a merge and withdrew it before it reached Cameron;
Crossref settles it, and all six DOIs below were re-checked here against
`api.crossref.org` rather than taken on report.

`Won2001Influence` is **one paper with the wrong author list**. The record's
journal, volume, issue and pages are `10.1002/app.1171` — Shan, Robertson,
Verghese & Burts, *Influence of vinyl ester/styrene network structure…*, JAPS
80(7) 917–927 — and both archived files are that paper. Won, Fulchiron &
Douillard's JAPS 80(7) paper is `10.1002/app.1185`, *Effect of the pressure on
the crystallization behavior of polyamide 66*, 1021–1029, a different subject
that is not in this archive at all. The Zotero filename reading "Won, Fulchiron,
Douillard - 2001 - Influence of vinyl ester/styrene…" is the mislabel: it puts
Won's name over Shan's title. Pairing was safe, both files uploaded.

The other two are real merges, each a pair of companion papers in one issue:

| record | the record's own DOI | the second paper |
|---|---|---|
| `Daoulas2005Molecular` | `10.1021/ma050177j`, Macromolecules 38(13) 5796–5809, Harmandaris et al. | `10.1021/ma050176r`, 38(13) 5780–5795, Daoulas et al. |
| `Hirota2000Effect` | `10.1021/jp0014418`, JPCB 104(42) 9904–9908, Gong et al. | `10.1021/jp001438o`, 104(42) 9898–9903, Hirota et al. |

**All three share one shape, and that is the finding worth more than the three
records.** Each carries identifiers — DOI, volume, issue, pages — from one paper
and an author list headed by a *different* paper's first author. The citation
keys prove it without reading the records, because `make_citekey` builds them
from the stored first-author surname: `Won2001Influence` on a Shan paper,
`Daoulas2005Molecular` on a Harmandaris paper, `Hirota2000Effect` on a Gong
paper. Identifiers from A, authors from B, three times. That is a pattern, not
three coincidences, and it is almost certainly a Mendeley import artefact.

- [x] **`doixref.py` finds the class.** Cameron asked for it 2026-10-02. It
      queries Crossref — public, unauthenticated — and **never writes to the
      library**, caching to `~/.cache/offprint/` so that a read-only audit stays
      one. `pdbxref.py` is the precedent and the naming.

      **The comparison is three-way, and the obvious two-way version would have
      been wrong.** Crossref's first author against the *citation key's* surname
      flags every record whose authors were ever legitimately corrected, because
      a key is frozen at assignment. So it compares key · `library.bib`'s current
      first author · Crossref, and reports on the middle against the right; a key
      disagreeing with a bib author that agrees with Crossref is counted
      separately as a frozen key doing its job.

      Two classes, both candidates and not verdicts: **author** (the DOI's title
      matches but its first author does not — the class the three belong to) and
      **title** (the DOI resolves to a different paper altogether, which is worse
      and is how `Wu1982Potts` nearly acquired the wrong PDF).

      Nothing scores similarity. A surname agreeing only on its last
      whitespace-separated token — `van der Waals` against `Waals` — gets its own
      heading rather than being counted as agreement, because the two errors do
      not cost the same: a false agreement hides a defect and a false mismatch
      costs a reader a second. Every unchecked record is counted and named beside
      the score, since a denominator that shrinks to fit its numerator reads as a
      perfect result and this repo has produced that twice.

      **Validated against the three cases the library session picked, not
      against a case of its own choosing:** all three land in the author class
      with their titles agreeing, and `Abrams2013Enhanced` agrees as a control.
      That is the shape confirmed mechanically — identifiers from one paper,
      authors from another.

- [ ] **Run it over the whole library.** ~2,270 of 2,739 records carry a DOI;
      the rest cannot be checked this way and the report says how many. That run
      is the library session's, and detached — it is 2,270 round trips.

**And fixing an author list does not rename anything.** `assign_citekeys` gives a
key once per document and keeps it, so `Won2001Influence` stays
`Won2001Influence` while its author field says Shan — the same way
`Abrams2013Enhanced` carries `year = 2014`. The key is a handle; the field is the
claim. Anyone who meets that record later will think it is broken, which is why
it is written down here.

**The discriminators that actually worked, worth keeping if this is ever
automated:** page-1 text of the extract against the Zotero filename, and
Crossref. `Mao2013Molecular` resolved four PNAS DOIs to four titles exactly;
`Theodorou1989Variablea` split on page ranges, 4578–4589 against 4589–4597.
**Similarity scores failed three times** and are not the route — which matches
what `zotero_migrate.py` found, where fuzzy title matching was the last resort
and settled 3 pairs out of 2,739.

### The version rule was read too narrowly — `0.14.0`

Seven commits built and then repeatedly corrected `zotero_attach.py` under an
unchanged `0.13.0`. The reasoning each time was that `__version__` says which
rules produced a *mirrored file*, and this script writes none. That is literally
true and it was the wrong reading.

It bit the same day, in the shape the rule exists to prevent. The library session
ran a dry run, two defects were fixed, it ran another — and to say which log was
which it quoted commit hashes in a message, because the tool stamped nothing.
Those logs are saved in `~/.local/state/fleet/drops/` and they are the record of
2,740 writes to a live library.

**If a run's output is kept, it is a file, whatever it is printed on.** September's
version of this was two hours of `mirror-status.md` made indistinguishable by a
layout change under a frozen version; this is the same failure arriving through a
script nobody counted as producing output. `zotero_attach.py` now prints
`offprint <version>` in its header and takes `--version`.

- [x] The retired backend's three writers had the same property and not the
      same problem — interactive, single-record, and nobody kept their logs.
      Moot since 2026-11-13: they were deleted. Every surviving writer prints
      `offprint <version>` and takes `--version`.

### The 132 stranded files are the library session's job, and it now has the tool

Cameron's line, 2026-10-02: resolving them belongs to `literature`, "once it
knows it has the tools it needs from you to accomplish" it. It did not, and the
gap was specific rather than general.

The 132 are two different problems and only one of them is a pairing problem.

**69 records have no archived file at all.** Nothing can be uploaded for them
because nothing exists locally. That is acquisition, not pairing, and the tools
for it already exist — `get_pdf.py`, the fetch queue, `inbox.py`. Nothing new is
needed here, and building something would have been motion.

**62 records cannot be paired by any rule**, holding the other ~125 files. The
tool could refuse, and could guess in bulk with `--pair-by-order`, and had
nothing in between. There was **no way to record a decision once a person had
made one** — so the only routes were all-or-nothing, and the bulk route is known
to be wrong for some of them.

`.mirror/pairings.tsv` closes that, beside `removed.tsv` and for the same
reason: a human decision that has to travel with the library and outlive any
one session. One `stem<TAB>attachmentKey` line, date and reason optional. A
stem named there bypasses every rule, and **partial coverage is the quickest
route** — deciding one attachment on a record often leaves the rest unique
enough for the extension rule to settle, which a test asserts directly.

The other half of the gap was that a refusal printed no way to act on it.
"2 archived against 2, no unambiguous pairing" tells a reader a decision exists
and gives them nothing to decide with. It now prints every archived file with
its size and every Zotero attachment with its **key**, filename, link mode and
content type — the key being what a `pairings.tsv` line has to name, and the
filename being what the decision actually turns on.

**This file is checked harder than anything the tool decides for itself**, and
deliberately so: it is the one place a human assertion overrides the tool's
refusal to guess. A key that is not on that record, two stems claiming one
attachment, or a line missing its key each stop the run. That is the opposite of
`removed.tsv`, where a bare stem is a complete entry and tolerating a sloppy line
*protects* a file — there, strictness would cause the harm it exists to prevent.
Same shape of file, opposite failure direction, and the reason is which way a
mistake cuts.

Once this has run, the exposure in item 1 changes shape: the PDFs stop being a
single local copy excluded from every replica, and Zotero becomes a second place
they exist. That does not retire `<out>/pdf/` — a mirror whose bytes live only
behind a service is the thing this tool exists to avoid — but it does end the
period where one disk on panacea is the only copy.

## 12. The cutover happened — `--retire`, and what is now stranded

Cameron to the library session, 2026-10-02: *"we are not using Mendeley at all
now. Zotero is now the remote."*

**So the mirror is a frozen snapshot**, as of the last refresh,
2026-09-30 16:21 UTC. Checked rather than assumed: only `mendeley_mirror.py`
writes `library.bib`, `index.md`, `folders.json`, `text/` and `annotations/`,
and nothing else in the repo can un-freeze them.

### The part that fails silently, and why the obvious fix does not fire

`mirror-status.md` reads `**ok**` and "Everything in this folder is current as
of the run above". Both were true on 09-30 and neither is now — and the
library's own `CLAUDE.md` says *"Check it before concluding that something is
absent from the library."* That instruction is now unsound and nothing in the
file says so.

Same family as the silent `not-pdf` skip and the counter that said 123, with one
difference that matters: **the line is not missing, it is confidently wrong, and
it will keep being wrong forever.** `write_status` runs only during a refresh.
When refreshes stop, the status file freezes too — so changing the code that
writes it changes nothing. The fix has to be a deliberate one-time write.

`--retire [REASON]` is that write, `0.15.0`:

- rewrites `mirror-status.md` as a standing notice naming the date, what is
  still true (`library.bib`, `text/`, `annotations/`, `pdf/` remain a valid
  snapshot — quoting and citing are as sound as ever), and the one consequence
  the library's instructions rest on: **absence here is no longer evidence of
  absence**;
- removes the false sentence rather than leaving it under the banner, where a
  skimming reader meets it first;
- leaves `.mirror/retired.json`, which makes a later refresh **refuse** rather
  than fail — writing `**FAILED**` over the notice would replace the one
  sentence this folder still needs with a transient one;
- is undone by deleting that file.

**Its limit, stated rather than discovered later: Cameron's two laptops run
older code and will not honour the marker.** If their Windows scheduled task
fires against a retired Mendeley account it will overwrite the notice with a
`FAILED` banner and sync that. Disabling those tasks is a per-machine action and
his, not something this repo can reach.

### Stranded with nowhere to write

`mendeley_edit.py` writes to Mendeley. Nothing writes Zotero *item* metadata —
`zotero_attach.py` PATCHes attachment `filename` and `contentType` only. So the
library session is holding, with no destination:

- 55 prepared author edits (7 mojibake repairs, 48 refetched author lists), dry-run clean
- 15 records with scrambled author order
- 2 merged records (`Daoulas2005Molecular`, `Hirota2000Effect`)
- and whatever `doixref.py` turns up across the other ~2,270

- [x] **`zotero_edit.py`**, built 2026-10-02. Keyed the same way as
      `mendeley_edit.py`, and **the edits-file format does NOT port unchanged** —
      this file claimed it did, and it was wrong. The library session's
      Mendeley-shaped file needed `authors` → `creators` and
      `first_name`/`last_name` → `firstName`/`lastName`.

      The unknown-field check stopped it on the first record, which is exactly
      what it is for; under a silent no-op it would have sent 55 patches, exited
      clean, and left the library unrepaired while reporting success. But a
      claim someone acts on with `--yes` has no business being wrong, so: the
      Mendeley field names are now named as Mendeley's and translated in the
      error, and Mendeley's person shape is refused rather than stored as a
      creator with empty names — which would be an edit that looks successful
      and destroys the field it meant to repair.

      All 55 went through after the translation: 0 conflicts, verified from
      Zotero rather than from the tool's own count — zero `??` in the 7 mojibake
      records, and 6 of the 48 re-read with full author lists.

      **The dangerous field moved, and that is the finding worth keeping.**
      Mendeley kept DOI, ISSN and PMID in one nested object its PATCH replaced
      wholesale, which is why `identifiers` is merged by hand there. Zotero's
      PATCH is a top-level partial merge, so those are separate fields and the
      hazard is simply gone — and it **reappears one level down**, in
      `creators`, a list that a PATCH replaces entire, editors and translators
      included. The same protection therefore sits in a different place: an edit
      replaces only the creator types it mentions and keeps the ones it does
      not. Porting the old guard literally would have protected a field that no
      longer needs it and left the one that does exposed.

      Order is used exactly as written, because order is the correction in 15 of
      this library's records rather than an incidental detail.

      A third property is new and belongs to this backend: **an unknown field
      name is an error.** Zotero returns every field valid for an item's type
      including the empty ones, so a name that is not already a key of `data` is
      a typo — and a typo that reached Zotero would be ignored server-side,
      which is a silent no-op wearing the clothes of a successful edit.
- [x] **The damage was not a Mendeley artefact.** The library session checked
      Zotero's own pre-edit records and found `Gonz??lez-Nilo`, `C??sar Augusto
      F` and a single-author `Y. Tamai` there too, so the migration carried the
      defects across intact rather than introducing or healing them. Fixing
      Zotero was the right and only target — there was never a version of this
      where correcting Mendeley would have helped.

- [x] **A Zotero-backed refresh** — item 1, which was written as a contingency
      and became the live question. **Started 2026-10-02** with
      `zotero_source.py`; **finished 2026-11-13**, when the retired refresh was
      deleted and `mendeley_mirror.py` became `mirror.py`: the generators, with
      no backend of their own.

## 13. The Zotero-backed refresh — started, and verifiable before it is wired up

`zotero_source.py` translates Zotero items into the document dicts
`bib_entry`, `assign_citekeys`, `write_index` and `annotation_markdown` already
take. **The generators do not change**; what changes is where documents come
from. The whole consumed surface turned out to be 16 fields, which is what makes
an adapter the right shape rather than a rewrite.

**It was built first because it can be checked before anything is integrated.**
`library.bib` is a frozen, known-good rendering of the same 2,739 records
produced by the Mendeley path, and `citekeys.json` holds a verified bijection
between the two backends' ids. So `--compare` regenerates every entry from
Zotero and diffs it against that file. The oracle was produced by an independent
path over the same library, which is the standard this repo keeps failing to
meet by comparing a thing against a copy of itself.

A difference is either a translation defect or a real improvement, and the diff
forces someone to say which.

What the translation already has to know, each because of a failure this file
records: the venue lives in a different field for each item type (four types
were silently dropping it until 09-30); a patent has no `date` and keeps its
year in `issueDate` (all three of this library's patents, and the migration
checker lost exactly those and scored 2,735 of 2,735); a corporate creator has a
single `name` and splitting it invents an author; PMID has no Zotero field and
lives in `extra`; and an unmapped item type degrades to `generic`/`@misc`
rather than raising.

### The identifier rescue ran — 1,174 PMIDs are in Zotero

`patched 1174, conflicts 0`, verified by sampling 12 PMIDs out of the frozen bib
and finding all 12 in Zotero's `extra`. The carry-forward worked: 149 records
already had an `extra` and every one was preserved, `arXiv: cond-mat/0510639`
becoming `arXiv: cond-mat/0510639\nPMID: 16626184`.

**But the library session had to split the file, because the generator emitted
something its own consumer refuses.** `--rescue-identifiers` assigned a typed
`ISBN` to 103 records; a sample of 40 were *all* `journalArticle`, which has no
`ISBN` field. `zotero_edit.py`'s unknown-field guard stopped the run on the
first one — correctly — and 1,174 PMIDs were queued behind it in the same file.

**A producer that can emit what its own consumer refuses has a missing check,
not a typo.** The generator routed on the *value's shape* and never asked
whether the item type had anywhere to put it. Shape alone cannot decide that: an
ISBN-shaped value on a journal article is a mislabel in the source, exactly like
the 45 ISSN-shaped `isbn` values already being rerouted, and **the item type is
what says so**. Every typed field is now checked with `can_hold()` before it is
offered, and what cannot land is named under its own heading with the type that
cannot hold it.

Two other gaps the same run measured, both fixed:

- **14 of 31 arXiv ids were skipped as "already present"** on the strength of
  the word `arXiv` appearing somewhere in `extra`. The ids arrive bare,
  prefixed and versioned — `1106.1296`, `arXiv:1401.0387v1`, `cond-mat/0510639`
  — and a containment test on the literal string answered a different question
  from the one being asked. Ids are normalized now and compared as ids.
- **25 lost `url`s were not rescued at all** because the generator never looked
  at `url`. 23 are `journalArticle`, which has the field.

**And a gap that is not one.** 12 lost `volume`s and 13 lost `number`s belong to
records typed `report`, `book` or `bookSection`, which have no such field in
Zotero. The data has nowhere to live. Rescuing those needs the item types
corrected, which is a PATCH that drops every field the new type lacks — which is
why `zotero_edit.py` refuses `itemType` and should keep refusing it.

### Two things this file said with more confidence than it had

**"201 ISBNs lost" was really 9, and "TYPE_MAP damage surfacing a third time"
was overdrawn.** Both corrected 2026-10-02 by the library session.

Of 192 `isbn` values the rescue refused, **91 are already in Zotero as an ISSN**
in a different format — `Yang2009Comparison` holds `00219606` against the frozen
bib's `0021-9606` — and **101 are junk**: `1060510618`, `5143983797`,
`1493605872292`, none of them an ISSN or an ISBN, and every one of those records
already carrying a correct ISSN. Nine were real.

The message was wrong for the 91, and wrong in a way that teaches something
false: *"on a journalArticle, which holds neither"* says the **type** cannot hold
the value, when the type holds it fine and the value is already there. Those are
opposite situations calling for opposite actions.

**The first attempt at fixing that made the same mistake one level down**, and
the library session caught it by spot-checking six records against the live
library rather than reading the counts. "Already in Zotero in another format, no
action" was printed for all 192 — but only 91 are the record's own ISSN
differently punctuated (`0021-9606` against `00219606`). The other 101 are junk
digit strings that are **not that record's identifier in any format**:
`Agarwal2005Role` has `isbn = 1060510618` against an ISSN of `0002-7863`.

The *action* is identical — send nothing — and the *fact* is not. Only the
second says the frozen bib is carrying a hundred junk values, which is a finding
about the bib that nobody would ever go looking for. Counted and listed
separately now: `already_same` and `discarded_junk`.

**A label that merges two facts because they share an action is the same defect
as a label that merges two actions.** Both were in this file within an hour.

**And then it happened a third time, in the fix.** `already_same` was decided by
a normalized whole-string equality, which reported 41 same / 160 junk against
the library session's measured 91 / 101. The frozen bib's `isbn` often holds a
**pair** with PubMed's labels — `1091-6490 (Electronic)\r0027-8424 (Linking)` —
which is the journal's electronic and print ISSN, and Zotero stores one of the
two. `Yun2008Mutation` and `Yao2015Viral` carry the *identical* bib value and
Zotero kept the opposite member in each. Calling those "not this record's
identifier in any format" is simply false, and it was about to be printed as a
finding someone would act on.

The test is now whether the value **contains** an ISSN-shaped token matching the
record's, not whether the whole string equals it — and the remainder splits
again, because it is still two things: a value with ISSN structure matching
nothing is a genuine disagreement about which ISSN the journal has
(`Bajaj1987Tertiary`, `0006-3002` against `01674838`), and a value with no ISSN
structure at all (`1060510618`, `3014024724`) is the junk worth reporting.

Three rounds of the same mistake, each one caught by the library session reading
records rather than counts. The pattern underneath all three: **when an output
groups things by what the tool will do about them, it will keep merging facts
that deserve to be said separately** — the action is the obvious axis and it is
the wrong one. The six cases it was finally fixed against are fixtures in
`test_mirror.py` now, by name, so the next refactor has to keep agreeing with
the live library rather than with me.

### The fourth split was real and the right answer was to stop

`issn_differs` was also mislabeled: resolved through Crossref's `/journals`,
`Brooks2009Charmm`'s `1096-987X` and `0192-8651` are **both** the *Journal of
Computational Chemistry*, and `Bartesaghi2013Prefusion`'s pair are both *Nature
Structural & Molecular Biology*. Print and electronic ISSN, both correct, the two
sources having kept different members of a legitimate pair. Only
`Bajaj1987Tertiary` is a real mismatch — BBA general against BBA Protein
Structure.

So a fifth bucket was available. The library session's call, and it is right:
**a breakdown that needs a fifth axis before it stops implying a problem should
lead with the verdict instead.** Roughly 105 of 215 are not defects in anything,
and the other 110 harm nothing — those records already carry a correct ISSN and
the bib field holding the junk no longer feeds any output. The report now opens
with *"Nothing to send. No action is required of anyone"* and offers the
breakdown as a curiosity rather than a work list.

**Knowing when to stop refining a list is part of the craft and not a retreat
from it.** Four splits each found a true distinction; the fifth would have too;
and the reader was still going to come away thinking there was something to fix.

**The denominator question, answered from the code rather than deferred.** The
library session measured 215 where this reports 201 and suspected the gap was
`--compare`'s lost set. It is not: `rescue_identifiers` walks *every* entry in
the frozen bib, and the `isbn` branch skips any record whose Zotero item already
holds an ISBN, because there is nothing to restore for those. The 14 are the
books Zotero already has right. Benign, and now in the docstring so the next
person comparing two tallies does not have to re-derive it.

**And the no-field list is not the type inventory**, which this file claimed it
was. All 192 entries are `journalArticle` records with junk in `isbn`. A report
typed as a report has no ISBN to refuse, so a mistyped record never appears in
it at all — `Berman2000Protein` is not there. "Records that refused a field" and
"records whose type is wrong" are different sets, and treating the first as an
inventory of the second was an inference with nothing behind it.

### A stranger's filesystem reached the live library

`Alberty1958Application`'s rescued `url` was three URLs joined by a literal
`\n`: a publisher link, a `papers2://` scheme, and
`file:///Users/fingolfn/Dropbox/...` — a local path from someone else's Mac, by
way of an import years ago. It is now in Cameron's live library.

The library session named the miss as its own — it read the tail of the dry run
rather than the body — and that is right as far as it goes. But **the tool
offered the value**, and a rescue that hands a third party's filesystem path to
a live library has no business waiting for a human to catch it. `clean_url()`
now requires a single `http(s)` URL with no embedded newline and no whitespace.

It does **not** take the first of several and offer that. A concatenation is a
defect in the source, and which part is canonical is a judgement about someone's
library — the same reason the single-field author names are reported rather than
split. The value is refused and named with its parts shown, so the decision is
cheap for whoever makes it.

### The real type inventory, built by the library session

All 2,739 items paginated and cross-referenced against Crossref's own type:
**2,687 of 2,739 are `journalArticle`, and of the 2,229 with a cached Crossref
type, 2,221 agree.** Zotero's types are overwhelmingly right and the damage is
far smaller than three separate paragraphs of this file implied.

The 8 that disagree: `Flood2018Selective` and `Masaro1999Physical` (book),
`Katyal2017Expression`, `Murphy2006Csf`, `Naji2005Theoretical` and
`Wong2011Allosteric` (bookSection), `Vashishta2006Multimillion`
(conferencePaper), `Patil2026Structure` (preprint).

**The 25 reports fall outside that check because not one has a DOI**, which is
exactly why they were invisible to it. Read directly, 17 carry a journal venue —
*Nucleic Acids Research*, *Annu. Rev. Biochem*, *Journal of Virology* eleven
times — plus `Humphrey1996Vmd`, the VMD paper, which the venue flag missed
because its `extra` is empty. So roughly 18 of 25 are journal articles. The
genuine reports are `Snow1991Dilatometry`, the US EPA record and
`Bindermwoods`.

### Where the reports came from: one bad import, filed two or three times

`Frankel1998Hiv` a/b/c are three records with identical titles.
`Moore1993Immunochemical`, `Sullivan1993Effect`, `Thali1993Characterization` and
`Wyatt1992Relationship` are a/b pairs. With the unsuffixed keys that is **5
papers across 13 records**, and the PDFs are byte-identical within each group —
Moore's three all `a1a5ddc5`, Wyatt's three all `9a70d7cd`. One bad import batch,
filed repeatedly, all typed `report`. That is where the report population comes
from, and it is a library matter rather than a tool one.

Note for whoever prunes them: `citekeys.json` is append-only, so a deleted
record keeps its key reserved and a key cited in a manuscript keeps resolving.
Both halves or neither — `docs/reference.md` has the procedure.

**Closed 2026-10-02.** Cameron approved the sweep and `library` ran it. The 11
suffixed extracts were **moved, not deleted**, to
`~/.local/state/fleet/drops/orphan-text-20261002/`, and `text/` now has zero
keys missing from `library.bib`. The 5 plain-key records and their extracts
survive.

Two things that session did unprompted and that are worth naming, because both
are conventions this repo had to learn the hard way: it reported **what
survives** alongside what moved, which is `zotero_delete.py`'s whole design
principle arriving from the other side; and it moved rather than deleted, which
is what every destructive path here now does. Neither was in the handover.

### What `--compare` found, 2026-10-02 — 1,366 identical, 1,373 differ

**The finding that matters: 1,174 PMIDs are in the frozen `library.bib` and not
in Zotero.** The migration did not carry them, nothing in either the frozen bib
or the Zotero record says they were ever there, and for a library this
biomedical that is the identifier people actually search by. 31 arXiv ids are
gone the same way.

**So `<out>/library.bib` is currently the only place 1,205 identifiers exist,
and a Zotero-backed refresh that overwrites it destroys them.** That is the
whole argument for having built `--compare` before wiring the refresh up: this
would have been a silent, total loss discovered months later, and the file that
proved it is the file that would have been overwritten.

`--rescue-identifiers` is the repair rather than a note about it: it writes a
`zotero_edit.py` edits file restoring PMID and arXiv into Zotero's `extra`, and
DOI/ISSN/ISBN into their own fields. Two refusals are built in. It never appends
blindly to `extra` — the field is free text, a PATCH replaces it, and a re-run
must not double a line. And **it does not restore an `isbn` that is not shaped
like one**: 45 of the frozen bib's 201 `isbn` values are ISSNs Mendeley
mislabeled, and copying a known defect into the live library because it sits in
a file we trust is how a defect becomes permanent. Those are routed to `ISSN`
and counted as reclassified.

The other differences, with the library session's reading of them:

- **28 journal gained, 54 note lost — resolved, and it was half a fix and half
  a bug of mine.** The library session checked every one. 28 are
  `journalArticle` with a real `publicationTitle`: exactly the 28 that gained
  `journal`, the 0.10.0 venue workaround landing properly, and their notes must
  **not** be restored. The other 26 had no venue from Zotero at all, because the
  migration parked the venue of every *non*-`journalArticle` in `extra` as a
  `Publication Title:` line and `zotero_source` did not look there. 20 reports,
  3 books, a patent, a thesis. **No venue is lost anywhere** — `library.bib` is
  not load-bearing for venues, only for identifiers. Fixed; the typed field
  still wins where it exists.

  **The lesson is the library session's and it is the better half of the
  finding.** Its first answer was "these are a fix", its second was "15 of 18
  are unrecoverable losses", and both were wrong the same way: each looked only
  at the one field its hypothesis predicted. The true answer needed checking
  every venue-bearing field. That is this repo's own rule — *searching for one
  access pattern is not searching for the accesses* — arriving from the data
  side, and it is why the second, more alarming answer was no more trustworthy
  than the first.

- **20 of those 26 are `itemType: report` and are plainly journal articles** —
  `Berman2000Protein` is the PDB paper in *Nucleic Acids Research*, and six are
  *Journal of Virology*. That is the old `TYPE_MAP` damage from the Mendeley
  side, now frozen into Zotero's item types. Reading the venue gives them a
  venue; it does not make them articles. Changing an item's type is a PATCH that
  can drop every field the new type does not define, which is why
  `zotero_edit.py` refuses `itemType` and should keep refusing it.
- **201 isbn, 25 url, 13 number, 12 volume** — unexamined.
- **86 authors differ; 55 are the library session's edits and 31 were neither
  of ours. All 31 are now accounted for**, in three groups, and the biggest
  group was noise hiding the only real loss.

  **17 are Unicode normalization and are not differences at all.** The frozen
  bib is decomposed, Zotero is precomposed: `Mullerplathe1998Microscopic` has a
  combining diaeresis on one side and a precomposed `ü` on the other. All 17 are
  equal under NFC. `--compare` now normalizes both sides, because **a diff that
  reports a difference nobody can act on trains its reader to skim it** — and
  the library session nearly skipped past the patents for exactly that reason.

  **3 are real data loss: the patents.** `Abrams2016Compositions`,
  `Antczak2003Methods` and `Brinn1969Purification` are `itemType: patent` with
  `creatorType: inventor`, 11 inventors between them, and `zotero_source` emitted
  **no author at all** — Cameron's own patent generating authorless under a
  citation key that says Abrams. Not `person()`: the filter read only
  `creatorType == "author"`. Zotero's primary creator type depends on the item
  type, and these records are correctly typed; it is the reader that was wrong.
  Fixed, with `inventor`, `programmer`, `presenter` and the rest as primary —
  and **a creator type in neither set is now treated as an author and named**,
  because an extra author is visible in the bibliography and a missing one is
  not. This library has lost authors silently once; the fail-visible direction
  is the one to default to.

  **11 are brace-wrapped single-token creators, and mostly an improvement.**
  `{WHO}`, `{US Environmental Protection Agency}` and `{The Mendeley Support
  Team}` are correct BibTeX for a corporate name. Two shapes are not:

  - **`{others}` is a bug and is fixed.** `and others` *is* BibTeX's et-al.
    marker; wrapping it produces a literal author surnamed "others", in
    `Saibil1993Atp`, `Demeyts1973Insulin` and `Ullrich1985Human`.
  - **`{J. B. Ames}` is a data defect, not a rendering one, and is deliberately
    not "fixed" in the renderer.** Zotero holding a name in a single field is
    Zotero asserting that the name is unstructured, and braces are the faithful
    rendering of that — correct for `{WHO}`, wrong here, and nothing in the
    bytes distinguishes them. Guessing would be splitting "Research Council of
    Norway" into an author called Norway. `looks_like_a_person()` names
    candidates for `zotero_edit.py` and changes nothing. `Jbames1997Molecular`
    is the record whose citation key is already wrong from this name shape, and
    the key stays as it is.

- [ ] **Run `--compare`.** That is the library session's, and it is the step
      that decides whether this translation is right. Until it has run, nothing
      here is known to be correct — the fixtures only prove the translation does
      what I expected, which is the check that cannot fail.
- [x] **The refresh is wired up**, `zotero_source.py --refresh`, 2026-10-02. The
      generators are untouched: what changed is where documents come from and
      where bytes come from. An offline end-to-end test runs it against a
      stubbed Zotero with the PDF on local disk and asserts the thing that
      matters most — **no citation key is minted and none moves**, which is the
      whole purpose of namespacing the ids in September.

      It supersedes `.mirror/retired.json` rather than being blocked by it: that
      marker says the mirror is frozen *as a Mendeley mirror*, and this is
      precisely the thing that stops being true. The standing staleness notice
      is replaced by a real status line on the first successful run.

      **Three things it does not do, said out loud rather than left to be
      found.** It does not write `annotations/` — Zotero keeps annotations as
      child items of attachments and `ZoteroSource` does not read them yet; the
      cost is known and low, since the migration found 15 Mendeley annotations
      and every one was a publisher string rather than a highlight. It does not
      write `folders.json`, for the same reason. And it deletes nothing, so a
      record removed from Zotero leaves `text/` and `pdf/` orphans that
      `get_pdf.py --attachments` finds.

### And the recovery run was a no-op — `0.19.1`

`--refresh --ocr` reported **0 extracted, 2730 unchanged** and reached none of
the 110 scans it existed to recover. The destructive run had left them as
`status=no-text`, which is in `DONE_STATUSES` — and `has_artifact` is satisfied
by that status *without a file*, so every one skipped.

**A status is the verdict of the reader that produced it.** `no-text` means the
plain reader found nothing. `--ocr` is a different and stronger reader, and
treating the weaker one's verdict as final made the flag a no-op in precisely
the case it was built for. A run carrying a capability the previous run lacked
must not inherit its verdict.

`not-pdf` is deliberately exempt — OCR does not help a video file, and retrying
those every run would be motion.

This is the third consecutive defect in the same conceptual place: what the tool
is entitled to treat as settled. `failed` was unfinished and looked done; an
existing extract was evidence and the state was not; `no-text` was a verdict
that a stronger reader must overturn. Each was found by running the thing and
counting, and each one made the next visible.

### The re-extract worked, and destroyed 108 OCR'd extracts — `0.19.0`

Everything the re-extraction was for happened: control characters 1,087 → 1,
page markers intact, `pdf/` untouched, annotations and collections read. And
extracts went **2,740 → 2,632**, with `ocr: true` going **109 → 0**.

A plain re-extract of an image-only scan reads 0 characters, which is the
`no-text` branch — and that branch did `text_target.unlink(missing_ok=True)`.
108 extracts produced by a deliberate OCR pass in September were deleted by a
run that had read nothing. `text/Weeks1971Role.md` is simply gone.

**Nothing warned, and from inside the run nothing could.** That is the part
worth keeping. The state cannot help: under the new backend the prior entry is
keyed by a Zotero id and knows nothing about an OCR pass performed under
Mendeley ids. **The extract itself is the only durable evidence that it was
OCR'd — which is exactly why it carries `ocr: true`** — so the guard has to read
the file, not the state.

The rule now: **a result of nothing never deletes an extract that has
something.** If this run read less than the file already holds, the file stays,
the state records `ocr` or `ok` rather than `no-text`, and the report says the
extract was kept and that `--ocr` was not given. A header-only file is still
removed, so a genuine no-text scan is reported rather than hidden behind an
empty extract.

Same family as the 0.11.0 archive erosion, and the resemblance is exact: a run
destroying an artifact it did not create, on the assumption that its own result
is the authoritative one. That one was about bytes and this one about text, and
both were found by someone counting files afterwards.

Recovery is an `--ocr` pass, which regenerates them.

### One attachment the API would not describe stopped the whole run — `0.18.2`

`annotations_by_doc` made **one request per attachment**, 2,745 of them, and
`items/HNH4IS55/children` answers **400**. The exception left the refresh with
0 of 2,732 extracted and **no status written at all**, so `mirror-status.md`
still carried the word of a run that never finished.

**CORRECTED 2026-10-05.** This said "the `.avi` on `Shan2011How`" for three
days. `library` checked: an attachment cannot have children, so **every**
attachment key answers 400 — the status code carries no information about what
HNH4IS55 held, and the `.avi` was an inference of mine written down as an
observation. Shan2011How's live children are two PDFs; HNH4IS55's own state
entry records `ok`, 3 pages, 11,861 chars, which only a PDF read produces, and
it equals `Shan2011How.md` exactly.

The correction strengthens the fix rather than weakening it. The per-attachment
walk was not unlucky enough to meet one bad file among 2,745 — it was asking an
endpoint that cannot answer for *any* of them. And one thing stays unexplained
on purpose: if every key 400s, the walk should have died on the first, and this
one reached HNH4IS55. Probably it was simply first. Nobody has shown that, the
item is deleted, and **a plausible story is exactly what put the `.avi` here**,
so it is recorded as unknown.

Third misattribution of mine in two days, all the same shape: a fact adjacent
to an observation, written down as the observation. The others were
`fleetrestore` and the `.git/info/exclude` line, and "the title matcher" for
what was really `stem_conflict`.

Three defects in one, all mine and all in code written an hour earlier:

- **The expensive irreplaceable work sat behind the cheap optional work.**
  Annotations ran before extraction. This library has roughly two annotations
  and 2,732 extracts; the ordering was exactly backwards. Extraction now runs
  first, so a failure in the second costs only the second.
- **A per-item failure aborted the run.** `harvest_attachments` has carried
  "one bad file shouldn't stop the run" since the beginning, and the new code
  did not. Annotations and collections now degrade to "could not be read" with
  the reason, and the refresh continues.
- **A crash left the previous status standing.** `mendeley_mirror.main()` has
  always had a handler that writes FAILED on an exception; `refresh()` had
  nothing equivalent, so an unexpected raise was silent in the one file whose
  job is to say what happened. It writes the failure now.

**And the design was wrong beneath the bug.** Asking `itemType=annotation` once
and grouping by `parentItem` replaces 2,745 requests with one, is three orders
of magnitude faster, and has no per-attachment failure to be killed by. The
400 that exposed this is now unreachable rather than merely survivable — which
is the better kind of fix, since the next odd attachment will not need its own
handler.

### And the fix for that one was masked by the skip — `0.18.1`

The re-run on `0.17.1` extracted nothing. The 2,732 `failed` entries the broken
run had written carried the right filehash, and `text/<key>.md` still existed
from the Mendeley era — so the skip condition matched on both and counted every
one as *unchanged*. **A failed extraction had become indistinguishable from a
finished one**, and the re-extraction silently did nothing.

It surfaced only because two other attachments failed outright and tripped the
status that `0.17.1` had just made honest. Had those two succeeded, the run
would have reported **ok**, `2732 unchanged`, with 2,732 papers never extracted
and a mirror that looked complete.

**The cause is what the skip treated as evidence.** It asked "is there a text
file?" — and a text file written by an earlier run, under a different backend,
is not evidence that *this* attachment was extracted. The stored status is the
authoritative record and the file is only a guard against a status claiming `ok`
with nothing on disk.

`DONE_STATUSES` is now an explicit list of what counts as examined — `ok`,
`ocr`, `garbled`, `no-text`, `not-pdf` — and anything else, including `failed`,
an unrecognized value, or nothing at all, is unfinished work and gets
re-examined. **Deliberately a list of what IS done rather than of what is not:**
a failure status added later should default to being retried, not to being
skipped, and that default is the whole difference between this bug and no bug.

No state editing is needed to recover: the 2,732 `failed` entries now fall
through on their own.

### The first real run failed 2,734 of 2,734 and said **ok** — `0.17.1`

Three defects, and the middle one is mine in brand-new code.

**The cause: a lazy import nobody declared.** `extract_pdf_text` imports
`pymupdf` lazily, `zotero_source.py`'s PEP 723 header declared only `requests`,
and `uv` therefore installed only `requests`. Every attachment raised
`ModuleNotFoundError` inside the per-attachment `except Exception`, was counted
as a failure, and the reason was thrown away. 2,734 times. The PDFs were read
off disk perfectly — `re-used 2729 PDFs already on disk` — so the failure was
entirely downstream of everything that had been tested.

**The dependency test passed, and its rule was the problem.** It judged
`pymupdf` by a direct `import pymupdf` alone, on the stated grounds that
mendeley_mirror imports it lazily "so it is NOT transitive". That was true while
only scripts importing it directly reached the PDF stack, and it became false
the moment `zotero_source.py` called `harvest_attachments`. **A lazy import is
still a dependency of whoever reaches it.** The rule now counts a reference to
`harvest_attachments`, `extract_pdf_text` or `ocr_pdf_text` as requiring it.

**`write_status(out, True, started)` was hardcoded**, so a run that failed
everything wrote `**ok**` and "Everything in this folder is current as of the
run above". That is the fifth instance of this family in this repo and **the
first I introduced in new code, in the same session as documenting the other
four.** Knowing a failure mode by name does not stop you writing it. The status
reflects the run now, a failed run exits non-zero, and a failed run does **not**
clear `retired.json` — it has not earned the right to declare the mirror live
again.

**And the handler discarded `exc`.** "2734 failed" with no reason for any of
them turns a one-line diagnosis into an investigation. The first five failures
are logged individually now and the sixth says that further ones are not,
because five is enough to recognize a systematic cause and 2,734 lines is not a
log.

Nothing was destroyed: `library.bib` and `index.md` were correct throughout, the
archive was untouched, and the 2,734 `failed` state entries mean a re-run
retries all of them.

- [x] **Annotations and folders from Zotero**, `0.18.0`. `--refresh` is now a
      complete replacement rather than a replacement for the parts that matter.

      **Zotero hangs an annotation off the ATTACHMENT, not off the record.** A
      run that walked each record's own children would find none and look
      exactly like a library with no annotations — which is what this library
      looks like anyway, so the empty result would have been indistinguishable
      from working. `annotations_by_doc` takes the attachment map for that
      reason.

      **Ordering comes from `annotationSortIndex`, not from the rectangles.**
      PDF coordinates increase *upward*, so sorting highlights by a raw `y`
      prints every page backwards; the sort index is `pageIndex|offset|y`,
      already in reading order, and its offset field goes in as the `y` that
      `annotation_markdown` sorts on. The printed `annotationPageLabel` is
      preferred over `pageIndex`, because a page label is what a reader cites
      and the index is zero-based and counts the cover.

      A highlight carrying a comment keeps both: the comment is the reader's
      own words and the one part of an annotation that cannot be recovered from
      the PDF.
- [ ] **Then the three decisions in item 1** become answerable with evidence
      rather than argument.
**Two numbers in this file about control characters were wrong, measured
2026-10-02 by the library session against all 2,740 extracts.** The count is
**1,087**, not 2,459. And the reason given for caring was false: these files are
*not* invisible to search. GNU grep treats a file as binary on a NUL or an
encoding error, and **not one of the 2,740 extracts contains a NUL** — `grep -rl`
finds `Barnett2002Computer` and its 10,024 control bytes without complaint.

The mechanism is real and `test_mirror.py` proves it, using a NUL. What was
never checked is whether the library's own extracts contain one. They do not, so
a test that passes has been standing behind a claim about files it does not
describe — the same shape as a fix verified only against the case that prompted
it, with the verification one step further from the thing it is trusted for.

Stripping them is a **text-quality** argument, not a findability one. Still worth
doing at zero network cost; just not for the stated reason.

- [ ] **Re-extraction is now cheap, which changes that decision.** Item 1 framed
      it as trading verification for bandwidth: re-extracting ~2,700 attachments
      meant re-downloading them. It does not any more — `<out>/pdf/` holds every
      one and `find_archived` reads it off local disk, so a full re-extraction
      costs no network at all and would regenerate every extract with current
      code, clearing the 1,087 that carry control characters. The adoption path
      was the right answer to the old question and is probably the wrong answer
      to this one.

## 14. The toolkit after the cutover — what has a Zotero counterpart and what does not

Cameron, 2026-10-02: *"your toolkit is still incomplete!"* The library session
checked the clone rather than recalling it, and was right: nothing in the repo
created a Zotero item at all.

| Mendeley tool | Zotero counterpart | state |
|---|---|---|
| `mendeley_mirror.py --refresh` | `zotero_source.py --refresh` | done |
| `mendeley_edit.py` | `zotero_edit.py` | done |
| `inbox.py` | **`zotero_inbox.py`** | done, 2026-10-02 |
| — | `zotero_attach.py` | fills existing slots only, by design |
| `mendeley_push.py` | `zotero_push.py` | done, 2026-10-02 |
| — | `zotero_delete.py` | done, 2026-10-02 |

`get_pdf.py`, `refs.py`, `finding.py`, `doixref.py` and `pdbxref.py` read the
mirror files and are backend-agnostic by construction. `get_pdf.py` still serves
from `~/.cache/mendeley-mirror/pdf/` and works unchanged.

**The blocking gap was filing a PDF fetched by hand.** Ten of the eleven papers
on the current fetch list are published versions of records that already hold a
preprint, so filing one means creating a *second* attachment on an existing
record — and `zotero_attach.py` has no way to create an attachment at all. There
was no route from a downloaded PDF into the library except dragging it onto the
item in the Zotero client.

`zotero_inbox.py` closes it, and reuses `inbox.py`'s identification pipeline
unchanged: the DOI out of the filename, the PDF metadata and the first page,
resolved through Crossref and checked against the page in front of you. That
half was always backend-agnostic; only create-and-upload was Mendeley's.

**One known consequence, stated rather than discovered.** It uploads to Zotero
and does not write to `<out>/pdf/`, because the stem an attachment is archived
under depends on its position in the record's attachment list and is not known
until the next refresh reads it back. So the archive lags by one refresh for a
newly filed paper. That matters because the archive being complete is the whole
reason it exists.

- [x] **Whether a text-mode refresh should archive bytes it fetched: answered
      by deletion, 2026-10-02.** The question assumed `<out>/pdf/` was a
      durable store worth keeping complete. Cameron's view, and his library:
      it was a **transit buffer** for the Mendeley → Zotero round trip, both
      ends of which are now done. So a refresh owes it nothing, the `zotero_inbox`
      lag is not a lag, and the right answer was to stop keeping it rather than
      to keep it better. See item 19.

## 18. `get_pdf.py` on Zotero — and the archive answers almost every call

Asked for by Cameron 2026-10-02. The script fetched from Mendeley, which is
retired, so the only thing still working was a cache hit.

**Three sources now, and the first needs nothing.** The cache; then
`<out>/pdf/` when there is one; then Zotero. **That middle source went away the
same day** — see item 19 — so on this library every call now reaches Zotero. The
branch stays because it costs a dict lookup and is right for any machine that
does hold an archive.

**The archived file is served in place.** It belongs to the mirror, so this
never copies, renames or quarantines it — the cache-hygiene branch that moves a
wrong-page-count file aside is about files this script put there, and applying
it to the archive would have made a reader's tool a writer of someone else's
directory.

The archive index is built by **listing** `pdf/` once rather than probing
candidate names, because here the question is "what is there" and one pass
answers it for every key — including whatever suffix each was archived under,
`.cif`, `.pdb` and one mangled `.-_charmm_g` among the `.pdf`.

**The Mendeley path is deleted rather than kept as a fallback.** A fallback that
always fails is worse than none: it turns "this paper is not in the archive"
into an authentication error, which is a different problem with a different
remedy.

`--attachments` took a client and now takes **rows**. It was always built around
one bulk `/files` call — asking per document is the difference between a sweep
somebody repeats and a sweep nobody runs twice — and what it actually needs is
the rows that call returns. Zotero's `itemType=attachment` is the direct
analogue, with `parentItem` for `document_id`. Decoupling it is what let the
Mendeley code go, and it simplified four test stubs into four lists.

Verified against the live library rather than the suite alone: a cached paper,
an archived one served from `pdf/`, and an unknown key reported without a
credential prompt.

## 15. `zotero_push.py` — adding a reference by DOI or arXiv id, built 2026-10-02

The last of the four gaps. `from_doi` and `from_arxiv` are reused from
`mendeley_push.py` unchanged — resolution through doi.org content negotiation
answers for DataCite DOIs that `api.crossref.org` 404s on, and none of that was
ever Mendeley-specific. Only the create half was.

`csl_year()` decides the year, as it must: CSL `issued` is the earliest date a
work appeared, so an Advance Access paper arrives a year early. CHARMM36m went
online in November 2016, appeared in the January 2017 issue, and was filed and
cited as 2016 before anyone noticed.

**Fields are checked against Zotero's own template for the item type**, fetched
from `/items/new`, and anything with nowhere to go is reported. Zotero **ignores
an unknown field silently** rather than refusing it, so a value sent to a field
the type lacks does not fail — it vanishes. A `report` has no `volume` and no
`publicationTitle`, and without the template a pushed report would quietly lose
both. This is the same hazard `zotero_edit.py` guards by requiring a field to
exist on the item being edited; here there is no item yet, so the template is
the equivalent.

Two refusals. It will not create a record the library already has, checked by
DOI and then by normalized title through the same `existing_document` the inbox
uses — a duplicate is not a tidy-up later, it is two citation keys for one paper
and `assign_citekeys` will mint the second one happily. And **it does not assign
a citation key**: the key comes from the next refresh, where `assign_citekeys`
mints it once and keeps it forever. A key invented here would be a second
authority for the one thing in this system that must have exactly one.

A dry run needs no credentials, because the client is built only at the create
step — useful for seeing what a DOI resolves to before deciding whether the
paper belongs in the library at all.

### The dependency rule, wrong three times before it was right

1. **Judging by a direct `import pymupdf` alone** missed `zotero_source.py`
   calling `harvest_attachments`, which imports it lazily. 2,734 extractions
   failed and reported as a successful run.
2. **Widening it to "anything importing from `inbox`"** caught that — and I then
   replaced it with a hand-maintained list of PDF-reaching function names, on
   the belief that `inbox.py` imported `pymupdf` lazily like `mendeley_mirror`
   does. **It does not: `inbox.py:60`, column 0.** So `zotero_push.py` shipped a
   header that could not run, and the library session hit it on the first dry
   run. *The broad rule had been right, and I narrowed it on an assumption
   nobody checked — including me, in the same session that keeps writing down
   "verify, do not recall".*
3. **The function-name list was also incomplete**, which the suite caught at
   once: `get_pdf.py` imports `pymupdf` itself, lazily, to page-count a cached
   PDF, and no name in the list appeared in it.

The rule is now **derived from the import graph** rather than from any list.
A script needs `pymupdf` if it imports it at any indentation of its own; or if
it imports a local module whose import *runs* `import pymupdf`, found by reading
that module and recursing; or if it calls one of the three functions in
`mendeley_mirror` that import it lazily, which no import graph can show.

Column 0 matters in exactly one of those three and not the others, and that
distinction is the whole content of the rule: **a module-level import in a
module you import is yours; a lazy import is the caller's.** The library
session's one-line statement of it is better than the three paragraphs it took
to get there.

## 16. `zotero_delete.py` — built 2026-10-02, from what was done by hand

The library session hand-rolled 16 DELETEs: 11 duplicate records and 5
byte-less attachment stubs. Exact keys, `If-Unmodified-Since-Version`, backed up
first, verified after — and it flagged that itself, in the right terms:
**discipline standing in for a tool, and the next person will not necessarily
bring it.** Asked what it needed, it specified from those 16 rather than from
imagination, and the first ask is the one worth keeping.

**A dry run names what SURVIVES as well as what goes.** *The dangerous deletion
is not the one you listed, it is the sibling you did not.* Deleting
`Frankel1998Hiva/b/c` is only correct if `Frankel1998Hiv` is still there and
still holds its attachment — a fact about the records you are **not** naming,
which no amount of care about the ones you are naming will tell you. So the
survivors sharing each title are printed with their attachment counts, and a
deletion leaving **no** survivor is refused unless `--allow-last-copy` says
otherwise: that is a paper leaving the library, not a duplicate being tidied,
and it should have to be spelled.

Siblings are matched by **title**, not by the shape of the key.
`assign_citekeys` appends a letter only when it must, so two records can
collide without either being suffixed, and a key-prefix rule would miss exactly
the pair that looks least like a duplicate.

The backup is automatic, item plus children, written *before* anything is sent,
to `.mirror/deleted-<timestamp>.json` — in the mirror rather than a cache so it
travels, because deletion is the one operation here with no undo.

**One correction to the spec, from a mistake this repo already made.** A
byte-less attachment cannot be identified by `md5: None`. That field says the
item records no file, which is a different claim: on 2026-10-02, 1,060
attachments reported `md5: None` and Zotero held bytes for every one of them —
the error this file had to withdraw in item 1. `--stubs` asks the **file
endpoint** and treats a 404 as the evidence, which is a read and is
authoritative.

Two deliberate non-features, both at the library session's request and both
right. It never touches `citekeys.json`: append-only by design, a deleted key
stays reserved, and a key cited in a manuscript keeps resolving. And it never
deletes from `pdf/` or `text/` — `Frankel1998Hiva/b/c` held a *different* scan
from the record that survived them, so deleting the records was right and
deleting their archived files would have destroyed a unique copy. Tidying
orphans needs the uniqueness check in `get_pdf.py --attachments` and is a
separate, deliberate step.

## 19. The archive is gone, deliberately, and the durability argument changed

Cameron deleted `<out>/pdf/` on 2026-10-02: all 2,740 files, 4.2 GB. His
reasoning, from `RENAMED-FROM-mendeley.md` in the library: **it was always a
transit buffer for the Mendeley → Zotero round trip, not a durable store**, and
both ends of that trip are done.

**Verified per record before the deletion, not by hash-set membership**: 2,725
of 2,734 attachments hold exactly the bytes their extract was made from, 4 more
were uploaded that day and not yet extracted, and 5 were byte-less stubs that
were removed. That is a stronger check than this repo asked for anywhere.

**This file had the argument the other way round and was wrong about whose it
was.** `--backfill` was built in September to make a copy that outlived a
subscription; several entries here call `<out>/pdf/` "the copy that is not
behind a service, which is the reason it exists". It served that purpose exactly
once, for the migration, and the premise expired when the papers landed in
Zotero. Durability of someone's library is their call, not the tool's, and the
tool's job was to make the copy available for as long as it was wanted.

What follows, and it is stated rather than argued:

- **The PDFs now exist only in Zotero.** That is one service, with an account
  behind it, and it is a different exposure from yesterday's. Cameron knows; the
  verification above is what makes it a decision rather than a loss.
- `find_archived` always misses on this library, so a re-extraction downloads
  every attachment from Zotero. That works and is slower.
- `get_pdf.py`'s archive branch never fires here. It stays because it costs a
  dict lookup and is right for any machine that does hold an archive — including
  this one, if `--backfill` is ever run again.
- `--backfill` still works and is still the way to rebuild one. Nothing about it
  changed; what changed is that nobody currently wants what it produces.

## 20. The refresh ignored `pairings.tsv`, and two keys served the wrong paper

Found by `library`, 2026-10-03. After the 15:47 UTC refresh,
`text/Hirota2000Effect.md` held *"Effect of Charge"* — the sibling's paper —
and `text/Daoulas2005Molecular.md` held *"Detailed Atomistic"*. **The unsuffixed
key, the one anyone cites, resolved to a different paper.** Silently, and
visible only by reading page 1.

**Two things assign a stem and only one of them was reading the decision.**
`zotero_attach.py` consulted `.mirror/pairings.tsv` when choosing which
attachment to fill — that file exists precisely because 62 records could not be
paired by any rule and a person decided them by hand. The refresh numbered
attachments by the order Zotero's children endpoint happened to return, and
never opened the file. When they disagreed, the refresh won, because the refresh
is what writes the extracts.

That is my gap, and it is the shape worth remembering: **a decision file is only
authoritative over the paths that read it**, and I built one for the writer
without asking which other code decides the same thing.

`order_by_pairings` puts a named stem at its own index and leaves everything
else in its existing relative order, so a record the file does not mention is
untouched — the negative case that must not break is every ordinary
article-plus-supplement pair. A pairing naming an attachment the record does not
have is **reported**, because a stale authority is worse than none.

### Reordering alone would have repaired nothing

This is the half that would have made the fix look like it worked. The skip
tests the filehash and whether a file exists at the target — and after
reordering, the bytes are unchanged and `text/Hirota2000Effect.md` still exists,
*holding the other paper*. Every one of those records would have been skipped as
unchanged.

So `state.json` records the **stem** each attachment was written under, and a
stem that has moved reads as unfinished work. Third member of that family now:
`failed` is not a result, `no-text` is only the plain reader's verdict, and a
verdict belongs to the **name it was written under** as well as to the reader
that produced it. An entry predating this carries no `stem` and still skips, so
nothing re-extracts for want of a field that did not exist.

`state.json` gains a key, so `__version__` moves — `0.25.0`.

## 25. The stale-rules counter counted things it did not mean — `0.28.1`

`library`, the morning after a full `--reassess` put every entry on rules 3:
the refresh printed **"22 extracts were produced under older extraction rules
(now 3)"**, and it had just filed exactly 22 new attachments, which extracted
fine. It asked whether the number was right. It was not.

A brand-new attachment has **no prior entry at all**, so `prior.get("rules", 1)`
returns the default — for a record that was never produced under any rules. The
count sat at the decision point, before the skip, so it counted two things its
sentence did not say: attachments being extracted fresh in that very run under
the current rules, and attachments about to be re-read for some other reason,
such as a moved stem.

Counted now where the attachment is actually **left alone**, so the number means
what the sentence claims: *extracts on disk, produced under older rules, that
this run did not re-read.* That is also the only version of it anyone can act
on, since `--reassess` is the action and it applies to exactly those.

**Caught by arithmetic, again** — "I had just filed exactly 22" — which is how
every counting defect in this tool has been found. Not one was found by reading
the code, including by me, including in the sessions where I was looking for
precisely this.

## 24. A stamp on every page is not a text layer — `0.28.0`

`library`'s 0.27.0 run: **status ok, exactly six extracts changed, all six the
new OCR set, no OCR extract lost.** The six are the JSTOR-class fix working. And
`Kirkpatrick1983Optimization` still was not reached.

Its per-page text lengths are `[1067, 152, 152, 152, 152, 152, 152, 152, 152,
152, 152]` — page 1 is JSTOR's cover, pages 2–11 are image scans each carrying
**only** the identical 152-character JSTOR footer. So every page "has text", the
page-fraction test saw 11 of 11, and OCR never ran.

**This is the ProQuest stamp again, and `content_chars()` was written for it in
September.** That function already drops lines repeated across most pages, and
the whole-document test beside it was already built on its result. The
page-fraction test I added in 0.26.0 was built on *raw* text — in the same
function, two lines apart from the one that knew better.

`content_per_page()` is that logic factored out per page, and the fraction is
measured on it. Kirkpatrick is then 1 page in 11.

`library` asked for the negative case to be kept and it is: a born-digital
paper whose running header repeats but whose pages carry body text must not be
OCR'd, and that scores 1.00. An earlier version of that fixture repeated one
paragraph on every page and scored 0.00 — correctly, since a document whose
every page is identical *is* boilerplate all the way down. **The test was wrong
and the detector was right**, which is worth recording because the reflex is the
other way.

### The cost of a rules bump, stated

`EXTRACT_RULES` moves to 3, so `--reassess` is again the whole library: 2,741
attachments, about 93 minutes on the last run. That is the second full pass in
two days and it is the honest price of changing what extraction decides.

`library` asked whether the last one re-reading all 2,741 was expected. It was:
entries written before 0.27.0 carry no `rules` key at all, so every one read as
older. This one is the same, and after it every entry carries `rules: 3`, so the
*next* bump can be measured rather than assumed.

### Verified, and the arc is closed

`library`, against a pre-run snapshot: status ok, **exactly four extracts
changed, all four newly OCR'd** — `Kirkpatrick1983Optimization` (2,712 → 60,215
characters), `Barresinoussi1983Isolation`, `Popovic1984Detection`,
`Hartmann2014American`. Nothing else moved and no OCR extract was lost; the
count is 120.

It also checked `Kirkpatrick`'s **page offset** against the rendered page at
both ends — +669 — which tests the `<!-- p. N -->` contract rather than merely
that text appeared. An OCR pass that produced text under the wrong page numbers
would have passed every other check in this report.

**A consequence worth drawing, and resolved the same day.**
`stamp-only-extracts.tsv` lists the papers found to carry a repeated stamp and
nothing else — exactly the class this fix reaches. `library` checked all 22
entries: **every one is still attached and now `ocr: true`, at 11k to 147k
characters.** So the content test missed nothing on the list, and the class is
clear across its whole known membership rather than only the four that moved in
the last run.

It kept the file and added a `resolved` column rather than emptying it, which is
the better call and not the one I suggested: **no tool reads that file, so it is
a historical record, and emptying it would destroy the evidence that the problem
existed and was fixed.** The same reason this roadmap keeps its wrong turns.

**What the five rounds have in common**, since the arc is worth one sentence:
each fix was correct and each was defeated by something it could not see — a
verdict's stem, a verdict's rules, a stamp counted as text. The pattern is
adding a new judgement without asking which existing judgement already answers
the same question. `content_chars()` had the answer to the last one before any
of it started.

## 23. The 0.26.0 run worked, and found two more — `0.27.0`

`library`'s diff: **Hirota and Daoulas repaired, none of the 59 had stale text,
all 110 OCR extracts survived.** The snapshot-then-diff is what made those three
statements possible, and the middle one is the answer to question B that I could
not give from here.

**`--ocr` failed 116 times instead of once.** rapidocr is deliberately not in
any header — it is a large optional stack for an occasional pass, passed in with
`uv run --with rapidocr-onnxruntime` — and the cost of that choice is that
forgetting it is easy. The failures landed inside the per-attachment handler.
**A missing dependency is a property of the run, not of an attachment**, which
is written in a comment beside the pymupdf check in `zotero_source.refresh` and
was not applied in the same file two days later. `require_ocr_stack()` now fails
once, at the start, and prints the exact command.

**And `Kirkpatrick1983Optimization` was skipped as already done**, so the JSTOR
fix never reached the one paper it was written for. It had been extracted under
the old rules, stored `ok`, and the run that *shipped* the new rules treated
that verdict as final.

This is the fourth time in the same place — `failed` is not a result, `no-text`
is the plain reader's verdict, a verdict belongs to its stem — and the
generalization it was missing: **an `ok` is a verdict reached under a particular
set of extraction rules.** `EXTRACT_RULES` is stored per entry and moves when the
extraction *decision* changes, not when the code does and not with
`__version__`.

A run **reports** how many extracts predate the current rules and does not
re-read them by default; `--reassess` acts on it. Automatic re-extraction on
every rules bump is a real cost and the wrong default, but silence was what let
this happen, so the count is printed either way.

### A notice that had never printed

Fixing that surfaced an older one. `kept` — the 0.19.0 notice saying an OCR'd
extract had been **preserved** from a run that read nothing — was nested inside
`if archived or unarchived:`, the backfill branch. **It could only ever print
during a `--backfill`, and has never appeared on an ordinary refresh.** I added
it there by matching the indentation of the line above it.

So the message written to end a silence was itself silent, for four days, in the
one case it was for. Both it and the new rules notice are now at run level where
they belong.

## 22. 0.25.0's repair was blocked by a branch 0.25.0 added — `0.26.0`

The repair refresh reported the two extracts **unchanged** and they still served
the wrong papers. The cause is a compatibility branch I wrote in the same commit
as the fix, and asserted in a test: *"an entry predating this carries no `stem`
and still skips, so nothing re-extracts for want of a field that did not
exist."*

The `Hirota2000Effect` entries were written by **0.24.0**, which recorded no
stem. So the fix could not see that the wrong attachment had written the file,
and skipped it as unchanged — on exactly the records it shipped to repair.
**The fourth test in this suite found asserting its own defect**, and the first
where I wrote the test and the defect in one sitting.

**No recorded stem means the stem cannot be vouched for**, and that is
unfinished work. The cheap alternatives do not survive contact: a record's
*current* attachment count says nothing about which attachment wrote an existing
file — after the parked duplicate was deleted, `Hirota2000Effect` had exactly
one attachment and the extract on disk was still the other one's.

**The cost is one full re-extraction**, 2,740 fetches from Zotero, once. That is
the price of having shipped `state.json` without the stem, and every entry
written afterwards carries it.

**And the extract now names the attachment that produced it.** `attachment:` in
the front matter, beside `record_id:` (renamed from `mendeley_id:`, which named
the wrong service and the wrong thing). An extract could not previously say
whether it belonged under the stem it sat at; two of them sat under the wrong
one with nothing in the file to show it. This makes the question answerable from
the library alone, forever after, without the state.

`text/<key>.md` gains a front-matter field and `state.json` a key, so both
contracts moved — announced to `library` before the working tree carried it.

### B, answered the way it was asked

`library` asked whether "59 reordered, 0 re-extracted" meant those 59 already
matched, or 59 more records silently wrong — **with a check that could come out
either way**. It is the same defect as above at scale, and there is no way to
tell from the outside: the extract did not record which attachment wrote it.
Under `0.26.0` the next refresh re-extracts every entry with no stem, which both
answers the question and repairs whichever answer it is. The new `attachment:`
field is what makes it checkable cheaply next time.

### C: a scan whose cover page carries all the text

`Kirkpatrick1983Optimization` is a JSTOR PDF: 11 pages, page 1 is JSTOR's cover
*with a text layer*, pages 2–11 are images. 2,986 characters over 11 pages clears
`80 × 11 = 880` comfortably, so OCR never ran and the article body was invisible
to search.

The volume test cannot see this, so the new test is **how many pages carry
text** — counted from the `<!-- p. N -->` markers, which already are the answer
since a page with nothing on it produces no chunk. Half is the line, and the
negative case sets it: a born-digital paper with a figure-only page or two must
not be OCR'd wholesale, and that is nine pages in eleven against this scan's
one.

It changes **when OCR runs** and not what counts as `no-text`. A document whose
few pages of text are real text is not a scan, and calling it one would delete a
usable extract.

### D: `pairings.tsv` belongs to the library session

Asked and answered: **the tool reads it and never writes it**, so it is
`library`'s to edit. The three stale entries should go. The refresh reporting
them is the file doing its job — it is meant to be the authority, so it naming
an attachment that no longer exists is worth a line rather than a silent skip.

## 21. `zotero_delete.py --attachment` — one attachment, bytes and all

Asked for by `library` the same day, and blocking: `--key` deletes records and
`--stubs` deletes 404s, and neither can remove a single attachment that holds a
file. The two parked duplicates from the pairing work are exactly that.

Same guards as the record path — a dry run naming survivors, an automatic
backup, a version precondition, a refusal to leave a record with no attachment
at all unless `--allow-last-copy` says so.

**One guard belongs only here: annotations hang off the attachment, not the
record.** They go with it, and they are the one part that re-uploading the file
cannot bring back — a reader's own highlights and comments. The dry run counts
them and the backup carries them.

## 26. What has actually been run, and what has not

Written 2026-10-04 before this session's context was compacted, because it is
the one class of thing held nowhere else: a summary keeps conclusions and drops
the question *has anyone ever done this against the real library?* Eight tools
were built in three days and they have not been exercised equally.

**Exercised against the live library, with a result reported back:**
`zotero_source.py --refresh` (many times, five rounds of defects),
`zotero_attach.py` (2,608 uploads, 30-record md5 sample),
`zotero_edit.py` (55 author edits, then 1,174 PMID restores),
`zotero_delete.py` (`--key` on 11 records; `--attachment` on 2),
`zotero_inbox.py` (22 attachments filed 10-04), `zotero_migrate.py` (the
migration itself), `get_pdf.py` (cache and archive paths).

**Built and never run against the live library** — each is a claim this repo
makes and has not tested:

- **`doixref.py`.** Built 10-02, validated on four records I chose, handed over,
  and **no full run has been reported.** The ~2,270-record audit it was built
  for has not happened, so the author-mismatch class is measured at three
  records and inferred beyond that.
- ~~**`zotero_push.py`.** It has never created a record.~~ **CLOSED
  2026-10-05.** `library` created three records with it — FABXX33S (Woo 1994),
  DQR4XUQZ (Srinivasan 1997), IM69RVAQ (Chang 2000) — and all three were then
  filed and extracted without incident. The template check, the duplicate
  refusal and "no citation key is assigned" are exercised.
- **`--pair-by-order`.** The 62 ambiguous records were done by hand instead,
  which was the right call — so this code path has never run at all.
- **`zotero_delete.py --stubs`.** The five byte-less stubs were deleted by hand
  before the tool existed. The file-endpoint test that distinguishes a stub from
  an attachment with `md5: None` has never met a real one.
- **`get_pdf.py`'s Zotero fallback.** Every call so far was answered by the
  cache or the archive. Now that `<out>/pdf/` is empty it is the only path left,
  so the first real use will exercise it.
- ~~**An `imported_url` upload.**~~ **CLOSED 2026-10-05**, and not by the test
  that was planned. `state.json` already held the answer: 2,785 of 2,789
  Zotero attachments carry a status that only a reader holding bytes can
  produce. The 24 are inside that number. **The measurement existed for three
  days before anyone read it as an answer to this question** — the item asked
  for a write that was never needed, which is its own lesson about what
  "unverified" means. Flagged by `library`, who had a single-record
  measurement from 10-01 and asked whether it counted.

**Added 2026-10-05 in 0.29.0 and CLOSED the same day on 0.29.6.**
`zotero_inbox.py` creating the record when none holds the paper has now run
live: two records (P2U2F798, NZA2Z5EM), Kinloch & Taylor Parts I and II. The
refresh assigned `Kinloch2002Toughening` and `Kinloch2003Toughening`, extracts
came out at 28 and 15 pages matching each PDF, and `library`'s body-hash diff
over the whole mirror was **2 added, 0 changed, 0 removed**.

Three properties were exercised at once, and a clean run only proves them if
someone writes down what they were:

- **The Zotero DOI index did its job, silently and correctly.** Its whole
  purpose is to find a record `library.bib` cannot see; its failure mode is
  matching nothing, which looks exactly like "no record exists" and mints a
  duplicate. Two creates for two genuinely absent papers, and no second record
  for anything already held.
- **Two companion papers with near-identical titles did not collapse into
  one.** `assign_citekeys` separated them on year. The suite has carried a
  fixture for that case since the Mendeley era; this is the first time it has
  been met in the wild.
- **A `crossref title search` identification was strong enough to create
  from** — the weakest of the four routes, since the DOI is inferred from
  page-1 text rather than printed on it. It held. But what made that
  acceptable was `library` reading the 0.29.6 metadata preview against page 1
  before passing `--yes`: the tool's safeguard is *showing* the record, and
  the judgement stayed with the person holding the PDF. Had the preview
  landed a day later, the same run would have been a guess that happened to
  be right.

Refresh with the two new extracts: 136.7 s, against 130.0 s idle.

**A path deliberately not taken**, and the reasoning rather than the verdict:
`--reassess` re-reads the whole library on every rules bump, ~93 minutes. A
bounded version is available — read `text/*.md` locally, find the extracts whose
own page pattern suggests the new rules would change them, re-read only those.
It was not built, because four of the five extraction defects in this file came
from a clever filter that looked right and could not fire, and building a fifth
under time pressure to save 90 minutes is the wrong trade. **If someone builds
it later, that is the argument it has to beat, not the cost.**

## 2. Make a failing refresh loud

**Why.** The failure this tool is least equipped to notice is silent
authentication death: the timer keeps firing, `mirror-status.md` keeps being
rewritten, and a reader three weeks later sees a file that *looks* maintained.
Every claim about mirror state has a shelf life of under an hour, and nothing
currently shouts when that stops being true.

- [x] Distinguish an auth failure from a transient network failure in the status
      file and the log, and say which. `classify_failure` returns auth / network /
      interrupted / other, and each gets different advice. Failing to *reach* the
      token endpoint classifies as network, not auth, which is the confusion this
      item was written about.
- [x] Surface consecutive-failure count, so "failed once" and "has not succeeded
      in nine days" do not read the same. `.mirror/health.json` holds the streak
      and its start; one success clears it.

**Brought forward 2026-09-24.** The Mendeley backend is being retired, so the
account's behavior will change. An auth failure arriving as a shrug was a
general risk when this item was written; against an account nobody is
maintaining it is a specific one.

**Corrected 2026-10-01, and the correction is the point.** What was established
on 09-24 is that the membership **auto-renews** 2027-01-01 and that cancelling
was the plan. Four other passages in this file then said the account **lapses**
2027-01-01 — a near-opposite claim about the same date, since auto-renew means it
continues unless someone acts. Nobody introduced the error; it arrived by
repetition, a hedged fact restated until the hedge fell off, and this repo's own
commit messages and the 09-27 evacuation procedure carry it.

Cameron has not confirmed any lapse date: on 09-28, "what cancellation? that's on
hold", and on 10-01, "we are migrating away from mendeley altogether" with no
date. The migration is real; the date is not established and is not stated here
until he states it. The library session reports he has already downgraded to the
free tier, which if so is a change in the account's behavior today and not on
some future date.

A deadline nobody set is worse than no deadline: it makes a thing look safe until
a date, and this one was used as the argument for several decisions.

**Two things the library session added by reading its own transcript rather than
accepting the trace above**, and both are worth more than the date:

- Its *notes* said "renews" throughout — the correct direction. So grepping its
  own records for the error came back clean and proved nothing; the drift was in
  what it had told Cameron on evacuation day ("these files survive the
  subscription lapse"), twice. **A claim can be right in the file and wrong in
  the mouth**, and auditing the file does not catch that. Nothing in this repo's
  verification habits reads what anyone actually said.
- **"Lapses" is passive, and it erased the only mechanism ever operating.** The
  attachment files were never at risk from an automatic expiry — they were at
  risk from a decision, which is precisely what occurred on 2026-10-01 when the
  account was downgraded to the free tier. An action, with no date attached to it
  in advance. A passive verb invents a deadline and hides an agent; a date then
  makes the invention look checkable. When a note says something *will happen*,
  ask what would have to do it.

Still open, and now the interesting part: **nothing reads the status file unless
a person opens it.** The streak is recorded and legible, but a mirror that has
not refreshed in nine days still announces it only to whoever looks. That is
acceptable while the library session reads the file routinely; it stops being
acceptable the moment nobody does.

This matters more given item 1: an auth failure is exactly the signal that says
*migrate now*, and it should not arrive as a shrug.

---

## 3. Continuous integration

**Why.** 220 offline checks that pass on one laptop and nowhere visible. Now
that the repo is licensed and published, a green badge is the cheapest possible
evidence that it works, and the test suite needs no credentials and no network.

- [ ] A GitHub Actions workflow running `uv run --script test_mirror.py` on push.
- [ ] Run it on Windows as well as Linux — the Windows launchers exist precisely
      because that platform behaves differently, and nothing tests them.

---

## 4. Better page-offset derivation

**Why.** Re-measured 2026-09-23 against the 2,425 extracts whose bib entry
records a numeric first page — a larger set than the 2,129 the `derive_offset`
docstring quotes, because the library has grown, so the two are not directly
comparable. The edge scan derives 2,109 offsets: **1,789 right, 320 wrong**, and
refuses 316. Every one of those 320 is a plausible-looking journal page that
nobody will re-check.

**What the 09-21 tie-refusal cost, which was never measured at the time.**
Before `d902a36` the scan derived 2,322: 1,903 right and 419 wrong. So that fix
removed 99 wrong derivations and 114 correct ones — precision 82.0% → 84.8%,
and **137 papers that used to derive correctly now refuse**. The trade is
defensible (a refusal is loud, a wrong locator is silent and gets copied into a
manuscript) but it was made blind, and `literature` found it as a regression
against a locator its own findings file already carried: `Knight2015Memgen`,
derived +2896 on 09-09, refused on 09-23.

Of those 137, `confirm_offset` accepts the true first page for **120** once the
operator passes `--journal-page`. Seventeen still need a hand-recorded locator.

- [ ] Recover the 17 the confirm path cannot reach.
- [ ] Treat the bib page range as evidence when the record has one. The
      derivation currently ignores a number the library already knows — and it
      is the cheap oracle that would have caught this regression on the day.
- [x] Regression corpus — **built and run 2026-09-23 by `literature`**, which
      proposed it. Every `## N · FINDING ·` record in its `findings/*.md` carries
      a (citekey, marker page, printed page) tuple checked by hand when it was
      written: 98 records across 57 files, an oracle this tool did not generate.
      Replayed against `53cedcc`: 89 agree, 4 disagree, **0 lost, 0 gained**, 5
      bare-marker records with nothing to compare. No paper that carried a
      printed page lost one.

      All four disagreements are papers the 09-21 hand audit had already caught
      and retracted — Ikeno2011Molecular, Lin1999Effect, Hamerton1996Molecular,
      Kendrick1990Calculated. Four of four known positives, zero false alarms,
      and the first time the code and that audit name the same four papers.

      It lives in the library session because that is where the findings are.
      This repo's own suite cannot replace it: `test_mirror.py` fixtures are
      written by whoever writes the code, and three of them this month encoded
      an assumption rather than a fact. An oracle built by the tool's *user*,
      before the change existed, is the only kind that can contradict it.

**Measured and rejected 2026-09-23:** widening the edge window from characters
to whole lines (first and last *n* non-blank lines, in addition to
`EDGE_CHARS`). It recovers real papers — 1,880 correct at *n*=2 against 1,789 —
but carries 368 wrong against 320, so precision falls to 83.6%. Deriving is the
silent path; buying recall with precision there is backwards. The same insight
*was* a clean win in `confirm_offset` (`53cedcc`), where the human supplies the
hypothesis and the wrong-claim rate did not move at all.

---

## 5. Mark a proof extract at extraction, not at inspection

> Ranked below the orphan hazard in item 6 after testing, not before.

**Why.** Fourteen extracts in this library carry placeholder pagination —
`xxx–xxx`, `XXXX, XXX, 000–000` — because the PDF is an accepted proof rather
than the version of record. Nothing says so. `get_pdf.py --attachments` lists
them and names which of a pair to cite, but that is a report someone has to run;
a proof filed on its own still reads as a normal paper.

Fourteen is this pattern's count, and it is not obviously the right one. A
tighter pattern run by the library session found five, of which it judged one
spurious — but that one, `Price2008Hydrogen`, is genuine: the line is the
article's own ASAP footer, `Biochemistry XXXX, xxx, 000–000 … Published on Web
05/22/2008`. Every one of the fourteen sits beside a journal name and a DOI on
inspection, which is what an article-level footer looks like and not what a
reference to someone else's in-press paper looks like. That is evidence, not
proof, and the number should be settled by the extraction-time check below
rather than by comparing two regexes.

The consequence is specific: an extract's own front matter invites a reader to
cite it, and the page markers of a proof are not the journal's pages. It is the
same failure family as the OCR'd scans, where `ocr: true` and a banner were
added precisely so a machine-read extract could not be quoted as if typeset.

- [ ] Detect placeholder pagination during extraction and record it in the front
      matter, the way `ocr: true` is recorded, with a line in the extract saying
      the page numbers are not citable.
- [ ] Announce it first: this changes `text/<key>.md`, which is a contract, and
      it only takes effect on re-extraction.
- [ ] Consider whether `finding.py` should say so when asked about a proof. It
      does **not** currently derive a wrong page from one — that claim was made
      here without running it, and it is wrong. Tested on five of the ten proofs
      filed alone: all emit a bare `locator: marker p. 1`, and an
      operator-supplied `--journal-page` is refused, because `000–000` is not a
      number the scan can match. The confirm-only design already fails safe. No
      proof in this library has produced a locator in any findings record.

      So this item is worth doing for the **label**, not to close a live
      wrong-locator path. Priority accordingly.

---

## 6. An orphaned extract can be the only citable copy

**Why.** `Shan2011How-3` is both the orphan and the only copy with real page
numbers. The extract that cannot be re-fetched is the published version; what
Mendeley still holds is the proof. Deleting it would lose no *content* — the pair
is 99.3% alike — only the **pagination**, which is the one thing that differs and
the only reason anyone wants that copy. `Caparco2018Effect` is worse in a
different way: its base is a proof and its `-2` is supporting information, so the
record holds no citable copy at all.

`get_pdf.py --attachments` now says `IRREPLACEABLE` for the Shan shape, which
inference it states as one — the file listing does not say which attachment went
missing, so it is read from the numbering.

- [ ] Nothing *protects* such an extract. The re-extraction procedure that fixed
      the NUL bytes deletes `text/<key>.md` to force a rebuild, and doing that to
      an orphan destroys it. That procedure grew a restore-from-backup step for
      exactly this reason, but the protection lives in a one-off script rather
      than in the tool.
- [ ] Detect the no-citable-copy case (`Caparco2018Effect`): every extract of a
      record is a proof or supporting information. Needs an SI heuristic, which
      is a second guess stacked on the proof one — worth measuring before
      shipping.

---

## 17. The library directory, renamed — `~/Sync/mendeley` -> `~/Sync/library`

Cameron, 2026-10-02. The directory had outlived the service it was named after:
nothing in it is Mendeley's any more.

**Both names resolve, and that is not politeness.** There is one clone on this
machine and no pull step, so a hard switch would have broken every tool in the
window between saving `DEFAULT_OUT` and the `mv` — and the two Windows laptops
share the folder over Syncthing and will be renamed at some other time, or not
at all. `_default_out()` prefers `library`, accepts `mendeley`, and gives a
fresh install the new name. Same pattern as `zotero_config_dir()`, and the same
end: when nothing is left on the old name it becomes a deletion rather than a
migration.

Changed in sixteen places: `DEFAULT_OUT`, the README and `docs/index.md`
premise and trees, `docs/operating.md`'s table, two structural rules in
`CLAUDE.md`, a docstring in `zotero_source.py`, and six live commands in the
`file-inbox` skill.

**Two things this is NOT.** `~/.config/mendeley-mirror` and
`~/.cache/mendeley-mirror` keep their names — they are per-machine, invisible,
and moving credentials is a real cost against no benefit. New credentials
already go to `~/.config/offprint/`. And the README's claim that renaming the
directory "would break every machine's sync configuration to fix a word" is
withdrawn: it was an argument against doing it, Cameron decided otherwise, and
the tolerant default is what makes the cost smaller than that sentence claimed.

**What the repo cannot reach**, and is Cameron's: the Syncthing folder
configuration on panacea and both laptops, and the library session's working
directory — which under the 2026-09-18 split *is its identity*, so it is told
rather than left to discover it.

## Renamed, and what still carries the old name

The project became **offprint** on 2026-09-21, in anticipation of Zotero: a module
called `mendeley_mirror` that also talks to Zotero would be actively misleading.
An offprint is a separately printed copy of one article, pulled from the issue and
kept — which is what this produces, and what survives when the service does not.

Changed: the GitHub repository, the clone directory, the documentation, and the
name the tool prints in `mirror-status.md` and `--version`.

**No longer deliberate: the config and cache directories.**

`~/.config/mendeley-mirror` was kept on the grounds that the path is invisible to
users, so renaming it buys nothing against the cost of a credential migration.
**That reason expired on 2026-09-29**, when the answer to "where does the Zotero
API key go?" turned out to be a directory named `mendeley-mirror` and Cameron
asked whether we were married to the name. A path that names the service its
credentials belong to is not invisible; it is wrong as soon as it holds two.

What happens instead of a migration:

- **New credentials go to `~/.config/offprint/`**, starting with `zotero.json`.
- Mendeley's `config.json` and `tokens.json` **stay exactly where they are**.
  Nothing moves, so the hourly refresh and the OAuth tokens are never at risk —
  re-authorizing is a real cost against an account being retired.
- `config_dir()` reads the new location first and falls back to the old, which
  turns the eventual cleanup into a deletion rather than a migration.

Two config directories side by side is a smell, and a bounded one: it resolves
in the backend abstraction in item 1, which is where `mendeley_mirror.py`'s own
rename already belongs, for the same reason — one refactor rather than two.
`~/.cache/mendeley-mirror/pdf` moves in that same change; it is already
backend-agnostic in everything but its name.

**Still called mendeley-mirror, deliberately:**

- The systemd unit `mendeley-mirror.service`/`.timer`, which is referenced from
  the file-inbox skill, the library's own CLAUDE.md, and `inbox.py`'s
  `REFRESH_UNIT`. Renaming it is a stop/disable/enable dance on the one job that
  must not silently stop.
- The Read the Docs project, so the published URL is still
  mendeley-mirror.readthedocs.io. Renaming it there changes a URL the README
  advertises.
- `mendeley_mirror.py` and the `from mendeley_mirror import` in eight scripts.
  **This one is deferred on purpose:** it belongs in the same change as the
  backend abstraction in item 1, so there is one refactor rather than two.
  `mendeley_push.py` and `mendeley_edit.py` keep their names permanently — they
  write to Mendeley specifically, and that stays true.

## 7. The BibTeX writer drops the venue, and some references cannot be cited

**This is the most urgent item on this list**, and it is numbered last only
because the numbers are referenced from `test_mirror.py`. It is a correctness
defect in `library.bib`, which is the tool's primary output and which two other
sessions build bibliographies from.

`bibtex_entry` emits `source` for three of seven entry types — `article` takes it
as `journal`, `inproceedings` and `incollection` as `booktitle` — and there is no
`else`. For `@misc`, `@techreport`, `@phdthesis` and `@book`, **66 records here**,
it is discarded without trace.

The result is not an entry that looks incomplete. It is an entry that looks
complete and cannot be cited:

- Across the whole file, **68** records carry `volume`, `number`, `pages`, `doi`
  or `issn` and no `journal` or `booktitle`; **40** carry citation apparatus and
  no venue field of *any* kind — not `publisher`, not `school`, not
  `institution`. **54** and **28** of those are in the four types that drop
  `source`, which is the part this item can fix.
- `Berman2000Protein` is the Protein Data Bank paper. The entry gives volume 28
  and number 1 and names no journal, so a bibliography prints `28(1)` with
  nothing to put it in.
- `Park2004Calculating` carries volume, number, pages, DOI, ISSN and PMID, and
  does not say *J. Chem. Phys.*
- `Snow1991Dilatometry` is reduced to author, title and year. What it lost was
  `NRL Memorandum Report 6848, Naval Research Laboratory (DTIC ADA239276)`.

**The other 14 are not this bug, and the acceptance criterion has to say so.**
Twelve `@article` and two `@incollection` records also have no venue — but the
writer *does* emit `source` for those types, as `journal` and `booktitle`. Their
venue is missing because Mendeley holds none, so fixing the writer cannot touch
them. Anyone re-measuring "records with no venue" after the fix will still find
14 and may read it as the fix having half-worked.

So the criterion is **not** "no record lacks a venue". It is: *every record whose
backend `source` is non-empty carries that text somewhere in its entry.* Measured
against the backend, not against the output — the output is the thing under test,
and a test that reads only its own subject cannot fail in the interesting
direction.

**And not measured from the extracts either**, though they are on disk, faithful
and carry `source:` in their front matter, which makes them the obvious shortcut.
**71 of the 2,739 references have no `text/<key>.md` at all** — among them
`Abraham2015Gromacs`, `Berendsen1995Gromacs`, `Abrams2004Dual` and
`BenkikindYaml` — and **five of the 71 sit in the four source-dropping types**.
A front-matter sweep would therefore test 61 of the 66 records this item exists
to fix, find them all good, and report a pass it never ran on the rest. Either
query the API, or state the 71 as unmeasured. The five, so the criterion has
something to be checked against:

| citekey | type | apparatus in the entry |
|---|---|---|
| `BenkikindYaml` | `@misc` | none |
| `Bindermwoods2009Comparative` | `@techreport` | none |
| `Delia1998Kognitiv` | `@misc` | volume, number, pages, issn |
| `Ribeiro2020Psfgen` | `@misc` | none |
| `Shirts2004Calculating` | `@phdthesis` | none |

Two of those are already known from the other direction: `BenkikindYaml` is the
single record with no year on either side of the Zotero map, and
`Bindermwoods2009Comparative` is its single author disagreement — `Binder,
M.Woods, L.`, a missing separator that also built the citekey. **A record
surfacing in two independent audits is worth one repair, not two.** This is the third distinct shape of
the same failure in one afternoon — a probe that cannot find what the format
discarded, a denominator that shrank to fit its numerator, and now a sample that
quietly omits the cases under test — and the only defence that has worked each
time is naming the denominator out loud.

The 14 are named in the library session's notes; four are damaged records rather
than sparse ones, and two more (`Abrams2004Dual`, `RAUCHER1983Sorption`) have
venues recoverable from Crossref on the DOI they already carry. All of that is a
Mendeley edit and the library's repair — **item 7 does not inherit it**, and a
writer change must not be judged by whether those records improved.

**And the library's own filing procedure writes into the field the writer
discards.** `<out>/CLAUDE.md:279`, on grey literature:

> Put the accession number in `source` — there is no identifier field for it, and
> it is what someone needs to find the thing again.

Reports, theses and patents are exactly what become `@techreport` and `@misc`.
So the documented procedure puts the one thing that makes the reference findable
into a field the documented output throws away, and has been doing so on every
such record.

## The type collapse, which is the same bug seen from further back

`TYPE_MAP` (`mendeley_mirror.py:547`) collapses 14 Mendeley types into 7 BibTeX
ones, and nothing downstream records what was collapsed. **2,727 of 2,739
records — 99.6% — sit in a bucket that lost information.** Only twelve survive
one-to-one.

| BibTeX | count | Mendeley types collapsed into it |
|---|---|---|
| `@article` | 2,660 | journal · magazine_article · newspaper_article |
| `@misc` | 34 | web_page · computer_program · patent · generic |
| `@techreport` | 25 | report · working_paper |
| `@incollection` | 8 | book_section · encyclopedia_article |
| `@book`, `@inproceedings`, `@phdthesis` | 12 | one-to-one |

It is not recoverable after the fact: `.mirror/state.json` keeps extraction state
only — filehash, chars, pages, status — so the source type exists nowhere on disk
and can only be asked of the backend.

**Found by a probe that could not have succeeded.** On 2026-09-29 the library
session searched `library.bib` for patent-shaped records, grepping `patent`,
`assignee`, `inventor` and US-style numbers, and found none — because the writer
had already deleted every one of those tells. It reported a library with no
patents while holding three. This file's usual lesson is a check that cannot
fail; this is its mirror image, **a check that cannot succeed**, and the format
under it is what made it so.

**The patents are not the expensive case.** `@article` conflating a journal with
a magazine and a newspaper is 2,660 records, and a newspaper piece rendered as a
journal article is a wrong venue in someone's manuscript — the same class of harm
as the `issued`-vs-issue-year bug that filed CHARMM36m as 2016.

**And one mapping does the opposite: it invents.** Mendeley has a single `thesis`
type; `TYPE_MAP` renders it `@phdthesis`, asserting a doctorate the source never
claimed. Losing a distinction is bad; manufacturing one is worse, and it is the
failure the extraction rules already forbid in prose.

The library holds the demonstration. `Deserno2000Counterion` is a dissertation —
*Dissertation zur Erlangung des Grades Doktor der Naturwissenschaften*, Johannes
Gutenberg-Universität Mainz, 165 pp. `Deserno1999Efficient` is **chapter 3 of
it**, printed pp. 95–141, the offset verified at both ends by the library session
(extract marker p. 1 → printed 95, p. 47 → 141). Both carry `@phdthesis`, under
different years. On the chapter, that type asserts two false things at once: that
it is a thesis, and that it is a *separate* one.

**The bib is lossier than this tool's own extract, for data Mendeley already
holds.** Mendeley records `source` as `PhD Thesis, Ch 3` on that record, and
`text/Deserno1999Efficient.md` preserves it in its front matter. `library.bib`
drops it: the entry carries author, title and year, and nothing else.
`bibtex_entry` only emits `source` for three of the seven entry types — `article`
takes it as `journal`, `inproceedings` and `incollection` as `booktitle` — and
there is no `else`, so for `@misc`, `@techreport`, `@phdthesis` and `@book`,
**66 records in this library**, it is discarded without trace. The one record
where a human typed the disambiguating fact by hand is the one where the writer
throws it away.

- [x] **Emit `source` when no other field claimed it.** **Done 2026-09-29**,
      `0.10.0`. Anything not taken by `journal` or `booktitle` goes to `note`,
      which is valid in every standard entry type. `@article` and
      `@incollection` are untouched, so the 2,668 entries that were already
      right do not change. Demonstrated on the named records: `Berman2000Protein`
      gains `note = {Nucleic Acids Research}` beside its bare `28(1)`;
      `Snow1991Dilatometry` gains the full `NRL Memorandum Report 6848, Naval
      Research Laboratory (DTIC ADA239276)`; `Park2004Calculating` gains
      `Journal of Chemical Physics`. Real `bibtex` parses the result with zero
      warnings.
- [ ] Keep the source type whenever `TYPE_MAP` flattens it — **but not as
      written, and worth less than it looks now.** `note` prints. Putting
      `note = {journal}` on 2,660 `@article` entries would append the word
      *journal* to almost every reference in every bibliography built from this
      file, which is a larger harm than the one it fixes. And the box above
      already recovers most of its value: a magazine is told from a journal by
      its name, and the name is now in the entry. What remains is the case where
      the venue name alone does not settle it. That needs a field that does not
      print, which is a format decision rather than a bug fix, so it waits for
      one rather than being smuggled in beside a correctness change.
- [x] Stop asserting `@phdthesis` for an unqualified `thesis`. **Done
      2026-09-29**, `0.10.0`, and without changing the entry type: standard
      styles let `type` override the printed label, so the entry stays
      `@phdthesis` — which is what styles and `school` know how to handle — and
      carries `type = {Thesis}`. No style now prints a degree Mendeley never
      recorded. `Deserno1999Efficient`, which is chapter 3 of someone else's
      dissertation, comes out as `type = {Thesis}` with
      `note = {PhD Thesis, Ch 3}`: still the wrong entry type for a chapter, but
      no longer claiming a doctorate, and now saying what it actually is.
- [ ] Decide separately whether `@patent` is worth emitting. Base BibTeX styles
      do not define it and biblatex does, which is presumably why `misc` was
      chosen. Not losing the fact and rendering it are different questions, and
      only the first is urgent.

This is a change to `library.bib`, which other people's bibliographies are built
on, so it is announced before it ships and bumps `__version__` in the same
commit.

Separately, and the library's to judge rather than the tool's: none of the three
patent records carries a patent number in any field, so nothing in them lets a
reader find the document again. That is a defect in the records, not in the
writer, and the library session is raising it with Cameron.

## 8. A default refresh erodes the archive that --backfill built

`--backfill` (0.8.0) put 2,745 attachments, 4.48 GB, into `<out>/pdf/` so the
library would survive the Mendeley account going away. A default
refresh — `--attachments text`, which is what the timer and every scheduled entry
point run — deletes from that directory:

```python
if mode == "text" and local.exists():
    local.unlink()   # the text is the artifact; Mendeley keeps the PDF
```

That comment was true when it was written and is now false — but not because the
account is going away, which is how this was first argued and is the weaker case.
That argument has since needed retracting on its own account (see item 2), which
is the second reason not to have rested on it. The defect stands without any
expiry date: `<out>/pdf/` is an archive somebody built deliberately, and a
refresh deletes from it. A deadline only sets a deadline on noticing.

**On a static library the loss is zero**, which is what makes it easy to miss.
The skip branch fires when the filehash matches and the extract exists, and
`continue`s long before the unlink, so all 2,745 currently skip. The exposure is
exactly the attachments that changed in Mendeley since the last run: each one is
reprocessed, and its archived copy is then removed. One changed paper, one PDF
gone. Nothing reports it, because deleting the PDF is the documented behavior of
that mode.

**This is the standing configuration, not a hazard of some future manual run.**
`run_mirror.sh` passes `"$@"`, and the unit's `ExecStart=%h/Git/offprint/run_mirror.sh`
carries no arguments, so every hourly fire runs `--attachments text`. The archive
survived ~48 hours of that intact — 2,745 files, none modified since the
evacuation finished — only because nothing changed in Mendeley in the meantime.

And it is **not currently safe, only quiet**: the timer is `inactive` but still
`enabled`, so it returns at the next login or reboot. Worse than returning on
schedule — the timer is `OnCalendar=*:07` with **`Persistent=true`**, and
`~/.local/share/systemd/timers/stamp-mendeley-mirror.timer` records a last
trigger of 2026-09-29 11:08:12 EDT. So the moment it becomes active again
systemd sees a missed elapse and fires **immediately**, not at the next `:07`,
with no arguments, in delete mode. The unit's own comment says catching up after
the machine was asleep is the whole point, and it is: the behavior is correct
and predates the archive it now threatens.

panacea has been up since 2026-09-16, so a reboot is ordinary rather than
imminent — which is the kind of interval that makes a latent defect look like a
safe one. The archive's protection today rests on the machine not restarting.

**Until this is fixed, a refresh on this library is run with `--attachments
keep`.** That path never unlinks. But a flag an operator must remember, on a
schedule nobody watches, is not a fix — which is why the second box below is not
optional.

- [x] Do not delete a PDF this run did not download. **Done 2026-09-29**,
      `0.11.0`: the unlink is guarded by `not from_disk`. `text` mode writes
      nothing to `pdf_dir` — extraction runs on bytes in memory — so what stays
      reachable is a zero-byte stub from a failed download, which is still
      cleared because it is nobody's archive.

      **Two existing tests asserted the defect.** `test_mirror.py` staged a PDF
      on disk, ran the mode the timer runs, and *required* the file to be gone
      afterwards — the erosion written down as a specification, which is why it
      survived every previous reading of that code. They now assert the
      opposite. The new check fails without the fix, verified by restoring the
      old line and watching it go red.
- [ ] **Make the scheduled path safe without anyone remembering a flag.** Either
      the code fix above makes `text` harmless to an existing archive, or the
      unit and `refresh_quiet.bat` carry `--attachments keep` before the timer is
      ever restarted. The code fix is the better of the two: it protects a
      machine whose unit nobody edited, and `run_mirror.sh` and
      `refresh_quiet.bat` have to be kept in step either way.
- [x] `systemctl --user disable mendeley-mirror.timer` on panacea. **Done
      2026-09-29**; stopping it was not enough, since an enabled timer comes
      back. `mendeley-mirror.service` is `static`, so it stays startable on
      demand and `inbox.py`'s `REFRESH_UNIT` path still works.

      **Do not re-enable it as a repair.** A disabled hourly timer reads like
      something broken, and it is not. Two separate reasons put it there, and
      only one of them has been fixed:

      1. The archive hazard above — **fixed** in `0.11.0`, so this reason no
         longer applies on a machine running that code.
      2. Cameron is retiring the Mendeley backend. The library is final, and a
         refresh against an account nobody is maintaining would fail loudly and
         regenerate nothing anyone wants. **This reason still stands**, and it
         is his decision to reverse, not a defect to repair.

      The reboot on 2026-09-30 is the evidence that the disable holds: the
      archive came back byte-identical at **2,745 files / 4,476,820,874 bytes**,
      and `stamp-mendeley-mirror.timer` was still 2026-09-29 11:08:12,
      unrewritten. Those two numbers are the baseline for any later check.

**Still open: Cameron's two laptops.** Neither session can see their units, and
the Windows scheduled task runs `refresh_quiet.bat`. The code fix protects them
without anyone editing anything, which is the argument for having done it that
way — but it only protects them once they pull.

## 10. An attachment can be discarded without anything saying so — FIXED 0.12.0

Reported by the library session 2026-10-01 and confirmed in code, not on trust.
`Vanommeslaeghe2009Charmm` — the CGenFF paper, that record's only attachment —
had no extract, and `extraction-report.md` did not mention it. The bytes in
`pdf/` are a complete 20-page PDF with an intact text layer: 20 pages, 99,318
characters, no garbling, verified against the archived file itself.

Three defects, and the first is the smallest:

- [x] **The MIME type decided what a PDF was.** `is_pdf = "pdf" in mime_type`
      was the whole test, so a backend that misreports a type removes a paper
      from every text search of the library. The bytes decide now
      (`looks_like_pdf`). The MIME type is a hint.
- [x] **The skip was silent, and that is the real defect.** Six attachments were
      examined, judged and discarded, and the judgement was written nowhere —
      no counter, no row, no section. `extraction-report.md` is the one file
      whose job is to explain a missing extract, and for this class it said
      nothing, which reads as nothing being wrong. Every skip now carries a row
      and a reason, and `not-pdf` joined the re-report list so the row survives
      the next refresh rather than appearing once. That last clause is not
      theoretical: it is exactly how 108 OCR rows emptied out of this file in
      September.
- [x] **The archive could not be read back.** `keep` and `--backfill` write the
      attachment's real extension; the reuse lookup was hardcoded to `.pdf`. So
      six archived files were unreachable and a changed attachment went to the
      network for bytes already on disk — against an account that has since been
      downgraded to the free tier. `find_archived` is the inverse of
      `archive_suffix`, and the two now have to stay inverses.

**A third test was found asserting its own defect.** `erode.n == 1` had "the
.cif only" written beside it as though re-fetching a non-PDF were expected
behavior; it was the hardcoded `.pdf`. The two before it were the 0.11.0
erosion pair. All three were found by changing the code and watching a test go
red — none by reading the test, and each had been read several times.

**Blast radius is honest: one recoverable paper today**, plus five rows that
should always have been printed. The reason it was worth doing now is the first
Zotero refresh, which re-examines ~2,700 attachments at once against metadata
nobody has audited. Whatever that run skips, it skips into a cached verdict that
no later refresh revisits, and this file is the only instrument that would say
so.

**And the Zotero side was checked rather than assumed, same day.** Item
`Q8E9FEKN`, child `2YFEGK72`: `contentType: application/octet-stream`, filename
ending `.-_charmm_g`. **Both halves of the defect crossed the migration intact**,
because Zotero imported through the same Mendeley API that produced them. Under
pre-0.12.0 code the first Zotero refresh reproduces the identical silent skip.
So `looks_like_pdf()` is a prerequisite for the migration, not a patch to a
backend being retired. In a 12-item sample every other attachment was
`application/pdf`, so CGenFF is the anomaly on both backends and from one
source.

- [x] **The cached `not-pdf` entries cleared** by the library session, after
      this shipped and not before: the download at the head of the branch
      precedes the `continue`, so clearing first buys a re-download and the same
      verdict. Code, then state, in that order. Only
      `Vanommeslaeghe2009Charmm`'s was cleared — Cameron deleted the other five
      attachments the same day, and their entries are what keep a plain refresh
      from fetching them again.
- [x] **A deliberate deletion is recorded, not inferred — `0.13.0`.** Deleting
      those five from `<out>/pdf/` was not enough on its own. `--backfill` tests
      only whether a file is on disk, so it read each gap as evacuation it had
      not finished and would have fetched all five back. The one command written
      to be safe to repeat was the one that undid the deletion, and the state
      entries do not stop it: the backfill block sits inside the skip branch and
      never reads the stored status.

      `.mirror/removed.tsv` is the difference between "never evacuated" and
      "evacuated, then removed on purpose". It is keyed by stem rather than
      attachment id, because the citation key is the handle that survives a
      change of backend. It **withholds a fetch and never causes a deletion** —
      a list of filenames the tool consults is exactly how a third
      archive-eroding path would arrive, and the test for that asserts a listed
      file that is present stays present.

      The library session's point, kept because it bounds the problem: the
      window closes on its own. Zotero holds no attachment bytes, so once the
      mirror is Zotero-backed there is no backfill source at all, and the
      deletion can only be undone while Mendeley still serves files. A permanent
      marker is still the right answer — Cameron's, 2026-10-01 — but the
      alternative was "do not run `--backfill` before the switch", which is a
      smaller question than it first looked.

## 9. A generated `metadata-report.md` — REQUESTED, NOT DECIDED

Filed by the library session 2026-10-01, relayed as being at Cameron's
direction. **Recorded here because a peer's relay is not approval; nothing is
built until Cameron says so himself.** Spec and runnable probes:
`~/.local/state/fleet/drops/metadata-report-spec-20261001/`.

The case for it is the honest one: library defects live in the library session's
memory, tool-side conclusions live in this repo's commits and `docs/`, neither
session reads the other's, and **both go stale** — the library session's did
twice in one day. A hand-maintained shared list would catch the same disease, so
it should be derived from `library.bib` on every refresh, the way
`extraction-report.md` already is.

What makes the proposal more than a list of greps is its organizing principle:
**every line names who fixes it.**

| bucket | fixer |
|---|---|
| the writer dropped it | this repo, in code |
| the Mendeley record is wrong | Cameron, in Mendeley |
| unfixable by design | nobody, and the report must say so |

That third row is the one that earns the file. The three frozen-year keys are
correct behavior, and without an explicit "do not report this" at the point of
discovery they get rediscovered every few months by whoever next notices a 2002
key on a 1976 paper. `f2e00a5` says it in `docs/`; a reader of the report is not
reading `docs/`.

**Verified before recording, not taken on trust:** `--selftest` passes 22
fixtures in both directions, and the probes reproduce the shipped baseline
byte-identical against the live 2,739-reference library.

### What it would cost, and why it is Cameron's call and not mine

- A new generated file in the library is a **new output format**: `__version__`
  bumps, and the library session is told before the working tree carries it.
- It is a **ninth entry point's worth of surface** that must stay offline, and
  every probe arrives with the fixtures it must reject as well as accept. That
  is not negotiable: on this family of probes the first draft was wrong by an
  order of magnitude *every time* — 163 → 5, 103 → 2, 3 → 2.

### The display rule the spec now carries, which came out of verifying it

Verifying turned up a defect in the *reporting* rather than the detection: the
`and others` rows printed a fixed-width **tail** of the author field, so
`De Meyts, P. and Roth, J. and Neville, D.M. and others` displayed as
`nd Roth, J. and Neville, D.M. and others` — a mangled author name the report
had invented, and precisely the line a reader would then re-report as a defect.

**Fixed in the spec, and it was in two further places** the library session
found by looking rather than by patching what was named: titles were sliced at
60 characters mid-word with the BibTeX brace still attached, and the report
printed `hits[:40]` *silently*, so a section longer than 40 would have
under-reported itself with no sign that it had. The rule is now explicit —
**never a blind slice**: clip on a word boundary with a visible ellipsis, and a
truncated section says `... and N more NOT SHOWN`.

Re-verified here after the fix: 26 fixtures pass both directions, and the output
is byte-identical to the regenerated baseline against the live library.

Worth carrying across if this is built, because it generalises past this file: a
generated report that manufactures a finding is worse than no report, and a
silent `[:40]` is the same failure as a denominator that shrinks to fit its
numerator.

### The part worth preserving if it is built

The library session is deliberately **not** handing over every probe, because
what made this work was disjoint blind spots — this repo's comma probe could not
see `Jbames` (zero commas, not two); its front-matter probe could not see
`Abrams2002Biphasic` (no extract). If every probe moves into the tool and both
sessions read the same generated report, the cross-check dies and two copies of
one opinion remain. Known classes go in; the hunt for unknown ones stays out.


## 27. Filing a new paper, 0.29.x — what was measured and what was guessed

Asked for by `library` on 2026-10-05, at Cameron's request, after he asked why
every inbox drop needs a refresh. Four steps and roughly 26 minutes of refresh
per new paper. Three things came out of it and they are not equally solid.

**MEASURED, by `library`:** a refresh that extracted two changed attachments
took 13.3 minutes. That is the only timing in this item taken from a real run.

**FOUND BY READING:** `ZoteroSource.files_by_doc` asked `items/<key>/children`
once per record — 2,739 serial requests. At a round trip plus the 0.05s paging
sleep that accounts for roughly 11 of the 13.3 minutes. It is now **one**
`items?itemType=attachment` query. `annotations_by_doc`, the method directly
below it, had been converted to a bulk query a week earlier and its docstring
explains the reasoning at length; nothing applied it to its neighbour. A lesson
written down next to the code that needs it is not the same as a lesson applied.

**MEASURED 2026-10-05 on 0.29.2, by `library`: 203 s, down from 798 s.** I had
predicted "about a minute" and said so to a peer who then went and checked it.

The prediction is worth dissecting, because the arithmetic in it was *right*.
595 seconds disappeared; 2,739 requests at the ~0.22 s each I assumed accounts
for 594 of them. What was wrong was not the estimate of the part I removed but
the **assumption that everything else was near zero**. I never estimated the
remainder at all, and the remainder is now the whole cost.

That is a general failure mode in optimisation and it is worth naming: *the
confident number was about the part I understood, and the error lived entirely
in the part I had not looked at.* The same shape as item 26 — what has actually
been run versus what is merely believed.

0.29.3 therefore instruments the refresh by phase rather than guessing again.
Roughly 60 HTTP requests remain (28 pages of records, 28 of attachments, one
for annotations, one per collection) and they cannot account for 203 s either,
so the next number has to come from a run, not from me.

### The phase report, and what `--only` turned out to be for

`library` ran both on 0.29.3, 2026-10-05:

```
    69.3s  fetch records (items/top)
    53.5s  fetch attachments (one bulk query)
     0.4s  write library.bib
     0.1s  extract text (0 read, 2780 skipped)
     0.1s  fetch annotations
    79.7s  fetch collections (5)
   203.1s  total          --only Woo1994Phase: 199.4s
```

**`--only` saves 3.7 seconds and was built to save minutes.** Extraction is a
tenth of a second, because skipping an attachment whose filehash is unchanged
costs nothing — the premise that a targeted run avoids expensive work was
simply false, and nothing checked it before the flag existed.

It is kept rather than retired, for a reason it was not built for: it bounds an
**expensive** re-read. `--reassess --only KEY` re-reads one record under new
extraction rules instead of 2,780, which is the bounded `--reassess` recorded
further up this file as deliberately not built. It arrived as a side effect of
building the wrong thing, which is not a vindication — the measurement is now
written beside the flag in three places precisely so the next reader does not
reach for it to speed up a refresh.

**The collections row was the real finding, and my own label hid it.** The
phase printed "(5, one request each)". It is not five requests; it is five
*paged walks* over collections holding most of the library, and at 79.7 s it
was 39% of the refresh. Every item already carries the collections it belongs
to, so folder membership now comes off the records already in hand, for no
requests at all. **A label I wrote asserting a cost model is what made a 79.7 s
line look reasonable** — `library` flagged it as "looks wrong" from the
arithmetic, which is the second time in two days that someone doing division on
my output found something I had not.

### Verified, and where this stops

`library` on 0.29.4, 2026-10-05: **130.0 s total** — records 73.3, attachments
56.1, collections 0.1, everything else under a tenth of a second. 0 failed.
`folders.json` byte-identical before and after (md5 59b656…), which is the
check that matters: collection membership is now derived from a different
source than it was, and the output did not move.

**798 s to 130 s, and the remaining time is fully accounted for.** 129.4 of the
130.0 is two paged fetches of 28 pages each against the Zotero API, at roughly
2 s per page of 100. There is no unexamined remainder left to be wrong about —
which, twice over in this item, is what the wrong predictions were made of.

**Stopping here is a decision, not an omission.** Two routes remain and
neither is taken:

- *Concurrent paging.* 56 requests at ~2 s could overlap. Zotero publishes
  `Backoff` and `Retry-After` headers and this client honours neither, so
  adding concurrency means first handling rate limiting correctly — new
  failure modes on the one path that rebuilds every file in the mirror, to
  save at most two minutes on a job nothing waits for.
- *`since=` incremental sync.* Zotero will return only what changed since a
  library version, which would make an idle refresh nearly free. But
  `library.bib` and `index.md` are regenerated from the **whole** document set
  every run, so this requires caching that set in `.mirror/` and patching it.
  A cached copy of someone else's library that drifts from the original is
  precisely the failure in this repo's own notes: a faithful index over a stale
  file is invisible to cross-checking, because every copy agrees. The refresh's
  one durable virtue is that it reads the truth each time.

The honest trade is that 130 s is already below the threshold where anyone
cares — the timer is hourly and a manual run is two minutes — and both routes
spend correctness on speed nobody has asked for. **Revisit only if someone
reports waiting on it**, and if the answer is `since=`, build the cache
validation before the cache.

**One last correction, and it is `library`'s own:** the "~69 s unaccounted for"
in their first phase report was their `grep -v 'items/top'`, added to hide the
paging progress lines, also eating the `fetch records (items/top)` timer row.
Worth keeping because the shape recurs — a filter written against noise that
silently removes signal matching the same pattern. The number was never
missing; the line naming it had been filtered out of the evidence before
anyone read it. Compare the `| tail -N` defect in `inbox.py`: output discipline
and filtering discipline fail the same way, by making an absence look like a
fact.

### The order problem the speedup created

Attachment position decides the archive stem (`<key>.pdf`, `<key>-2.pdf`) and
therefore which attachment `text/<key>.md` is the extract OF. The per-record
walk preserved that order by accident — the same endpoint answered the same way
twice. A bulk query has no per-record order at all.

The tempting fix is to sort the bulk result the way Zotero sorts `children`.
That was rejected: it is a guess about an API's default that would be right
until the day it changed, and the failure mode is two papers' extracts swapping
names silently, under names other sessions already quote page numbers out of.
`order_by_recorded_stems` instead takes the order from the `stem` recorded in
`state.json` since 0.26.0 — the only authority that cannot drift, because it is
what the files on disk were actually named for. New attachments append. Two
attachments claiming one position is reported, never resolved.

**VERIFIED against the live library, 2026-10-05, and this is the strongest
check anything in this repo has had.** `library` ran the first full 0.29.2
refresh and body-hashed all 2,784 extracts against a pre-run snapshot: **3
added (the three newly filed papers), 0 changed, 0 removed.** Zero "claim
position(s) twice" lines, zero records reordered, no sync-conflict files.

That is the real test, not the fixtures. Every multi-attachment record in the
library was a chance for the bulk query to hand back a different order and
rename two papers' extracts onto each other; 2,781 unchanged hashes say it did
not. Note what made the check possible: `library` keeps pre-run body-hash
snapshots in `~/.local/state/library/pre-*`. Without them the only available
evidence would have been "the run finished", which is what every one of this
repo's silent failures also looked like.

### What `library` reported and what it actually was

`library` reported `10.1002_(SICI)1097-4628(19970404)64.pdf` refused with
"found DOIs but none matched the text on page 1", diagnosed as the title
matcher losing a hyphen at a line break.

The title matched at 16/16 overlap with the four-word phrase found.
`stem_conflict` refused it: the stem was compared against the DOI's *suffix*,
on the assumption that a stem is suffix-shaped the way a person names a file
(`387527a0`, `science.1116480`). A browser names it after the whole DOI, so
`10.1002sici...` was searched for inside a string beginning `sici...` and could
never be found. All three files in the inbox were named that way.

Two things worth keeping from it. First, **the refusal named the function's
summary rather than the test that failed** — "none matched the text on page 1"
is what `identify` says when its loop runs out, whatever stopped each
candidate. It now names the stage, and says outright when page 1 was *not* the
problem, because that is the thing a reader otherwise goes and investigates.
Second, the diagnosis came from running the file and printing every
intermediate, not from reading the code. Consistent with item 26: this repo's
defects are found by execution, and its tests encode what their author already
believed.

## 28. HTML entities stored literally — FIXED 0.30.0, and what the decode exposed

`library` found `Inamdar2018Thermoplastic` in Zotero with `publicationTitle`
set to `Industrial &amp; Engineering Chemistry Research`, created the same day
by 0.29.x's new create branch. Crossref serves it that way; `doc_to_zotero`
passed it through. Fixed at intake, where `html_decode` should always have
been — it has run in the BibTeX writer since that writer existed, and
**decoding on the way out is what hid the defect**: a grep of `library.bib`
for `&amp;` returns zero however many records hold the entity.

`--entities` reads the records instead, and found **15 fields in 15 records
against the 8 visible in front matter** — the extra 7 in fields front matter
does not print: 2 abstracts, 3 titles, 2 URLs. All 15 patched with
`zotero_edit`, 0 conflicts, rescan clean.

### What the decode produced, checked rather than assumed

Three of the entities decode to characters this repo has handled badly before,
so the output was put through `bib_entry` rather than trusted:

| entity | decodes to | in `library.bib` |
|---|---|---|
| `&#8208;` | U+2010 HYPHEN | `-`, via `TEX_MAP` |
| `&angst;` | U+00C5 (composed, not U+212B) | `Å` |
| `&ring;` | U+02DA RING ABOVE | `\textdegree{}`, already mapped |
| `&gt;` | `>` | `>`, unescaped |

No regression: every one was already handled. The hyphen case had a test
already, for the author field, from the Pascault entry.

### The obvious follow-up is a trap, which is why it is not being done

`<` and `>` render as inverted punctuation under LaTeX's OT1 font encoding, so
escaping them to `\textless{}`/`\textgreater{}` looks like the natural next
fix. **138 entries in `library.bib` contain a raw `<` or `>`, and some of them
are DOIs** — Wiley's SICI scheme puts angle brackets in the identifier itself:

```
doi = {10.1002/(sici)1096-9136(199807)15:7<539::aid-dia668>3.0.co;2-s}
```

Escaping that corrupts the DOI for anyone copying it out of the bib. A correct
version would have to escape text fields and never identifier fields, which is
a per-field rule where today there is one escaper — a real change, touching
138 entries, for a typesetting nicety under a font encoding almost nobody
still uses. T1 and fontspec render both characters correctly.

*What would change it:* someone reporting a `.bib` that typesets wrong, with
the field named. Not before.

## 29. `stem_conflict` assumes a file name is a DOI claim — it often is not

Two false refusals on 2026-10-05, hours apart, both from `library`, both the
same assumption: **a run of five digits in the file name means the stem is a
DOI suffix.**

1. `10.1002_(SICI)1097-4628(19970404)64.pdf` — a browser naming the file after
   the whole DOI, prefix included, compared against only the DOI's suffix.
   Fixed in 0.29.1 by comparing against the full DOI as well.
2. `1-s2.0-S2211124720314170-main.pdf` — Elsevier's default download name,
   built from the **PII**. A PII is a different identifier for the same
   article and shares no characters with `10.1016/j.celrep.2020.108428`, so it
   can never match any DOI by containment. Every Elsevier download was refused
   as its own name disagreeing with its own text. Excluded by template in
   0.30.1.

### Why this is excluded by name rather than fixed in general

The tempting repair is to default to "no opinion" when the stem is not
recognizably a DOI. **That cannot be done**, and the reason is the case the
guard exists for: a file correctly named `science.1116480` whose page 1 is the
*previous article's* last page, so the text resolves to a different paper. The
stem there is unrecognizable too — there is nothing distinguishing it from a
blob name — so a looser default would silently trust the text over the name in
exactly the situation the guard was written to catch. Four papers in one batch
were about to be filed that way.

So each publisher template is excluded as it turns up. That is slow and
visibly incomplete, and it is the only shape that cannot weaken the default.
**Known templates: Elsevier `1-s2.0-<PII>-main`. That is the whole list.**
Expect to add to it; do not redesign around it without an answer to the
previous-article case.

*What a real fix would need:* a positive test for "a human or a DOI-derived
process chose this name", which nothing in the file can currently supply.

## 34. Which claims are citation-supported — `citemap.py`, 0.33.0

An extract preserves what a paper says. It does not distinguish the authors'
own result from a restatement of someone else's, and a quotation pulled out of
the second kind reads exactly like the first. `findings/` inherits the hazard:
a record locates a verified quote, and if that quote were a restatement the
record would look identical.

Cameron asked whether the distillations retain enough about citation-supported
claims, then whether structured markdown with real links to a reference list
would improve matters. Both questions were answered by measurement rather than
argument, and the measurement moved the design twice.

### What the extracts actually retain

Better than expected. Nothing truncates — `extract_pdf_text` keeps every
character of every readable page — so reference lists survive whole
(`Abrams2013Enhanced` carries all 244). Markers survive in all three styles,
including superscripts, which land glued to the terminal period:
`"in the bulk.1-4"`, `"network.2"`, `"properties.3–6"`.

What degrades is older text layers: `Roefs1994Adsorption` has `F10ry` for
Flory, `Jorgensen1984Optimized` renders CAS `110-54-3` as `11054-3`, and
`Duering1994Structure-2` numbers its entries `5, 6, 1, s` where 7 and 8 belong.

### The bottleneck was somewhere nobody was looking

Not marker detection, and not resolution. **Locating the reference section.**
On a 60-paper sample a detected run of numbered entries was really a reference
list only about a third of the time; the rest were section numbering, table
rows and figure captions. The checker for *that* was also wrong —
`Sougrat2007Electron` scored zero on a list reading `1. Dalgleish AG, Beverley
PC, ... Nature 312: 763–767.` because the pattern wanted `A. B.` and PLoS
writes `AG`.

Four detector bugs in one investigation, each of which moved the headline. No
corpus coverage figure is recorded here, because every one I produced was a
statement about my own regexes.

### What made it buildable

Crossref's publisher-deposited reference lists skip the question entirely.
Of 40 DOIs sampled from `library.bib`: 39 had a deposited list, median ~52
references, 90% of entries carrying a DOI, 14% resolving to a record the
library already holds. And `refs.py` already fetched and matched them — the
entry-to-citekey half was built, which is why `citemap.py` imports it rather
than growing a second copy.

### The assumption that had to be tested

That marker *N* means deposited reference *N*. Over 400 DOIs, scored against
each extract's own numbered entries:

| mapping | mean agreement |
|---|---|
| **marker N -> reference N** | **0.858** |
| control: N -> reference N+1 | 0.433 |
| control: N -> reference N-1 | 0.115 |
| control: N -> a random reference | 0.071 |

It held at >=0.90 for 62 of the 78 papers that produced signal, and failed for
10. `Letcher1972Thermodynamicsa` scored 0.20 against 1.00 shifted — a clean
off-by-one where the deposit carries an entry the printed list does not.

**So the verification runs per paper, before anything is written, and a paper
that does not pass gets no file.** The presence of a `citations/` file is the
check having passed.

### Two bugs found before shipping, not after

- **A deposited author is not shaped like a printed one.** Crossref gives
  `Brader M. L.`; the extract reads `Brader, M. L.`. A substring test scores a
  window plainly holding the right name as a miss — which is how the 400-paper
  measurement understated itself, found only by reading one paper by hand
  (`Huus2006Ligand`, "no signal" at 0.00, actually 0.96).
- **A fixed-width window reaches into the next entry.** On a terse reference
  list the shifted control then scores as well as the true mapping and a
  correct paper is rejected. Bounding the window at the next entry number
  removes the contamination; loosening `true > up` would have hidden it, and
  the control exists in order not to be hidden.

### What it does not do

It never writes into `text/`. The extract is the durable artifact, the PDFs
are gone since 10-02, and a derivation written into the verbatim body could
never be checked against the paper again — besides breaking the 156 quotes in
`findings/`, which verify by substring. Derived material lives beside the
extract, as `annotations/` and `findings/` do.

### What a first pass looks like

Dry run over the first 500 records with a DOI, 2026-10-15:

| verdict | n | |
|---|---|---|
| **confirmed — a file would be written** | **152** | 9,786 references, **877 already records in this library** |
| unverifiable | 167 | the deposit names too few usable surnames, or too few entries could be compared |
| no-signal | 92 | the extract's own entries could not be located at all |
| failed | 44 | the mapping does not hold |
| no deposited list | 39 | Crossref has none for that DOI |
| offset | 1 | the deposit carries an entry the printed list does not |

Two obvious recoveries were checked and are not there: only **2 of the 167**
unverifiable have author names hiding in Crossref's `unstructured` text, and
only **2 of the 92** no-signal extracts number their entries AIP-style
(`5J. E. Mark`), which the entry pattern does not match. The rejections are
real, not a detector that can be sharpened.

**The threshold's cost is measured, not guessed.** Seven of the 44 failures
scored >= 0.50 with both controls under a quarter of that —
`Debnath1999Structure` at 0.74 against 0.11 and 0.06 — mappings that are
almost certainly right and merely verified in part. That is 1.4% of the corpus
withheld for strictness, kept deliberately: a withheld file costs a
convenience, a wrong one misattributes a claim inside the tool built to stop
that. The contrast-based alternative is written into `citemap.py` beside the
constant rather than adopted, because 500 records is not enough to set a
threshold on.

### What `library` found on first use — FIXED 0.34.0

A clean 250-record pass on 0.33.1 (79 write / 79 unverifiable / 41 no-signal /
27 failed / 21 no-list / 2 no-extract / 1 offset), with two misclassifications.
Report: `~/.local/state/fleet/drops/library-citemap-0331-report-20261015.md`.

**`Shaik2019Structural`: `no-signal` with 78 well-formed entries on the page.**
Their guess was the reference list being split across non-adjacent extract
pages. It was not — it was `surname()` a third time. Nature deposits
`CD Rizzuto`, initials in FRONT, and the fix shipped that morning stripped
*trailing* initials. Stripping by position is what kept being wrong, because
position is what varies between publishers. `surname()` now takes the longest
token that looks like a name word, which is shape-independent. The paper now
confirms at **0.98 on 48 entries**. Two separate measurements in this file
were understated by this bug, each found by reading one paper by hand.

**Author-year papers reported `failed`, which asserts something untrue.**
`failed` means the mapping was tested and does not hold. A Cell Press paper
has no marker *N* at all, so the mapping does not *apply* — and `library`
found three papers of one journal family and one citation style drawing three
different verdicts, none true of any of them. `cites_by_name()` now decides
this from the extract before any scoring, and those papers get a file holding
the resolved reference list with no page map: nothing in it is inferred, so
nothing needed verifying. Of the five structural-virology papers `library`
knows best, all five refused on 0.33.1 and all five produce a file now.

Writing that file exposed two sentences of my own that were false on it — the
standing "the mapping was verified" paragraph, and a `controls: 0.00` line
reporting a score never taken. Both are now conditional. A sentence that is
untrue on some of the files it is printed into is worse than no sentence.

**`--report PATH`** writes a TSV naming every record and its verdict.
`library` asked for it because the console names only the refusals that might
be mistakes, so 143 of 250 records could not be audited without a re-run.

### The full corpus, and the check the scorer cannot make

`library` ran all 2,325 records on 0.34.0: **833 confirmed + 215
not-applicable = 1,048 files, 60,386 references, 5,889 already records here.**
Refused: 782 unverifiable, 209 with no deposited list, 131 failed, 117
no-signal, 28 with no extract, 9 offset, 1 too short. TSV:
`~/.local/state/library/citemap-full-20261015.tsv`.

**And they made the check this tool structurally cannot.** The scorer tests
surnames against the printed list; `library` read the citing SENTENCE against
the reference the mapping lands on — nine markers across ACS superscript and
Elsevier bracketed styles, all nine correct. `"equation.29"` landing on
Pascault's Tg equation, `"polybenzoxazines ... as has been observed.30,31"`
landing on Ishida. They flagged it as corroboration rather than a rate, small
n and papers chosen for familiarity, which is the right reading.

That is the in-range false positive the range test cannot see, and it is the
second time a measurement this repo could not make came from the session that
runs the tool.

### `--stale`, 0.35.0

A refresh never deletes `citations/`: it unlinks only its own targets and
sweeps no directory it does not own. But it rewrites `text/` on a
re-extraction, which can move the page markers the file points at. Each file
already recorded the character count of the extract it read and **nothing
read it back** — an incomplete feature, not a new one. `--stale` reads it,
reports, and deletes nothing: regenerating is `--only`, and removing someone's
file is a different claim on different evidence.

Author-year files are reported apart. They carry no page map, so a changed
extract leaves nothing in them wrong except the stamp, and saying otherwise
would send a reader chasing 215 files that are fine.

### Written, and two things found by the output — 0.36.0

Cameron settled both open questions: `citations/` stays under `~/Sync/library`
and syncs, and a file regenerates when its extract changes. `library` ran
`--write`: **1,048 files, 14.7 MB**, and `--stale` reported all 1,048 in step.

**The record is a hash now, not a character count.** `library` asked for this
and was right: a count collides. An OCR correction that swaps characters
without changing the length moves the page markers and leaves the count
identical — a faithful index over changed source, invisible to
cross-checking, which is the exact failure the check exists to catch. Verified
rather than argued: a 40,452-character extract edited to 40,452 characters is
invisible to the count and caught by the hash. The hash covers the **body
only**, because a frontmatter-only rewrite moves no page marker and marking
1,048 files stale for one would teach the reader to ignore the report. Files
written before the hash stay checkable by their count — weakly, but a weak
check that names the file beats none — and each becomes hash-backed when it is
next regenerated.

`--refresh-stale` rewrites only the files whose extract moved. Author-year
files whose extract moved are **named and skipped**: they carry no page map,
so nothing in them is wrong but the stamp, and rewriting 215 files to correct
a stamp would churn a directory that now syncs to Cameron's laptops.

### The page map was reading bibliographies as citations

`library` audited the written output and found `Demir2021Automated` mapping
`p. 8 — [1]...[54]`, where extract page 8 *is* its reference list. **332 of
the 801 numbered files showed it; 18% of all mapped markers.** Verification
and reference resolution were unaffected — only "Markers by page", whose whole
job is to say where a citation-supported claim sits. A bibliography page
carries no claims, so listing it says a paper's last pages are its most
densely cited, which is backwards.

Their suggested fix was the reference-section boundary "you already locate".
**This tool does not locate one, on purpose** — item 34 records that a
detected run of numbered entries is really a reference list only about a third
of the time, which is why `verify_ordinal` searches the whole body instead.

So the cut comes from the **verification's own confirmed entry positions**.
Every offset where the true mapping matched a surname is a reference entry
established by evidence, and markers at or after the first such offset *on
that page* are bibliography. Per page, not one global cut: Nature puts Methods
after the references, so `Shaik2019Structural` has entries on extract pages 5,
6 and 8 with prose on 7, and a single cut point would have thrown page 7 away.
It keeps its markers.

One artifact had to be fixed on top: `verify_ordinal` loops from n=2, because
`"1."` is the commonest token in a paper and scoring it would import that
noise. Entry 1 therefore had no recorded position and sat on the prose side of
the cut — `Demir` still mapped `p. 8 — [1]`. Entry 1 is now **located but
never scored**, same evidence standard, no effect on any measurement.

Measured against the files `library` had already written:

| record | mapped markers before | after | removed |
|---|---|---|---|
| `Demir2021Automated` | 111 | 57 | 54 — its whole reference list |
| `Abraham2015Gromacs` | 97 | 50 | 47 — likewise |
| `Shaik2019Structural` | 59 | 57 | 2 |

Those removals equal each paper's reference count exactly, which is what
`library` predicted. A run now reports how many numbers it left out as
bibliography.

*The 1,048 written files carry the old page maps and need regenerating. Their
extracts have not changed, so `--stale` will not flag them — a tool change,
not a source change.*

### Reference lists for the refusals that are about evidence — 0.37.0

Cameron asked why only 1,048 of 2,762 records got a file, and `library` made
the argument back to me with my own words: **the refusal is about
VERIFICATION, not data.** The deposited list needs no checking — it is the
publisher's own, matched to `library.bib` by `refs.py`'s rules — and only the
marker mapping does. That exemption already existed for author-year papers;
the same sentence is true of a paper whose deposit simply names too few
authors to test. 763 of the 782 `unverifiable` records fail for exactly that
reason, 346 of them with **zero** names deposited.

So `unverifiable` and `no-signal` now get a file carrying the reference list
and no page map. Their measurement, on a 15-record sample: 844 references, 96
already here, 11.4% — against 9.75% in the written set. Theirs, and flagged by
them as a shape rather than a rate.

**`failed` and `offset` are deliberately excluded.** Those verdicts are not an
absence of evidence; they are evidence that the deposit and the printed list
disagree, and the entry numbering is the thing in dispute. Report when you do
not know, refuse when you know it is wrong.

### The hazard their constraint exposed

`library` asked that a reader be able to tell a list-only file from a verified
one **without reading the front matter**, so that `citations/` holds two kinds
of file and not three. Meeting that surfaced something I would otherwise have
shipped: a list-only file for a **numerically**-citing paper renders entries
numbered 1..N, and that paper's text is full of numbered markers — so a reader
would reasonably resolve one against the other by hand. That correspondence is
exactly what could not be checked.

Those files now say the entries are in the publisher's **deposit order**,
unchecked against the paper's own numbering, and are a list of works cited
rather than a lookup table. Author-year files do not carry that caution,
having no marker to resolve.

The sentence "there is no page map here, which is a property of the paper and
not a failure" survives **only** on author-year files. For the rest the
absence is a refusal — we could not check — and keeping the sentence
everywhere would dress a limit of the evidence as a property of the paper. A
test caught that; the first draft had it on all three.

### The printed list, when there is no deposit — 0.38.0

Cameron asked why coverage was not complete, pointing out that he can read any
paper's reference list himself. For most refused records it is sitting in the
extract in clean text, so `refs.py`'s `text_refs` is now the fallback where
Crossref has no deposit — and records with **no DOI at all** are assessed for
the first time, since a record with no DOI can have no deposit but its paper
still printed a list.

**The parser was the problem, not the text.** `Belohorcova1997Structure`
recovered 13 of its entries, starting at Brooks rather than Alper. Two bugs,
the first caused by our own extraction:

- `clean_page_text` turns a single newline inside a paragraph into a space, so
  `REFERENCES` on its own line becomes `REFERENCES Alper, H. E., and T. R.
  Stouch. 1995. ...` and the anchored `HEADING` pattern never fires. That
  record found **zero** headings and fell through to a block scan.
- That block scan tolerates a 3-line gap between entries, which silently
  truncates a list whose entries wrap. With a heading found, everything after
  it that opens like an entry belongs to the list, and the scan is only for
  extractions that lost the heading.

Stripping the glued heading exposes the entry behind it, which is the
difference between 49 and 50 — and between starting at Bassolino-Klimas and
starting at Alper. **13 → 50.**

### Why this is labeled rather than refused, and what the label has to carry

A deposit is the publisher's own record. A parse is derived from text that can
be garbled, reflowed, or missing a page, and its characteristic failure is a
SHORT parse — which looks exactly like a short bibliography once the file is
written. There is no internal evidence of what was dropped. So:
`source: extract (PARSED from the printed list — derived, not publisher
data)`, a body warning that an entry which did not survive extraction leaves
no trace, and the parse's own account of its losses — `Bagley1997Structural`
says `20 entries did not survive extraction (1-17, 25, 47-48)`.

**A parsed list never earns a page map.** Verification compares deposited
surnames against the extract's own entries; when the entries ARE the parse,
that check is circular and proves nothing.

`library` argued for a third provenance value rather than a third kind of
file, and was right: `citations/` still holds two kinds, with or without a
page map.

**The shared provenance sentence had to be split.** "What follows is the
publisher's deposited reference list … with nothing inferred" is true of three
verdicts and false of `parsed`, where it contradicted the warning printed
directly beneath it. That is the third time a standing sentence in this file
turned out false on one kind of file the directory holds — after the
"mapping was verified" paragraph and the `controls: 0.00` line. A sentence
printed on every file has to be true of every file.

### The parse could invent a list outright — FIXED 0.39.0

`library` graded 20 parses against the papers: 16 sound, **4 inventing a
reference list where the paper has none.** `Levine1997System` read PAGE
NUMBERS with body text attached (699, 700, 702); `Nicholson2001Diffusion`
claimed 859 entries; `Jaynes1957Information` cites in footnotes and has no
list; `Abrams2016Compositions` is a patent whose entries are numbered
paragraphs.

**The worst part was a feature I had added for honesty.** "20 entries did not
survive extraction (1-17, 25, 47-48)" makes a fabrication read as *more*
rigorous than a plain list — it asserts a 44-entry bibliography that never
existed, in the one sentence a reader would most trust. This is the only
failure in the tool that is invisible from inside the file: it looks like a
reference list and accounts for its own gaps. So it is **rejected, not
labeled** — a label cannot help a reader who has no way to see the thing is
wrong.

**The discriminator is the bottom of the length distribution, not the
middle.** A real list has short entries in it; a run of body paragraphs does
not. The median rejects `Rubin1965Random`, which `library` named in advance as
a sound partial recovery — six entries, one a discursive footnote that
Physical Review of 1965 really did number among its references.

| | sound (6) | false (4) |
|---|---|---|
| p25 entry length | 47–397 | 524–5619 |
| highest label ÷ entries recovered | 1.0–3.0 | 3.2–144 |

`list_quality` refuses above 450 characters at the first quartile, or a
highest entry number more than 8× the count. Each threshold sits in a gap, and
each decides cases the other cannot: p25 catches the patent and the footnotes,
the ratio catches page numbering outright. All ten graded cases now sort
correctly, including both that `library` warned against over-rejecting.

**Tuned on ten cases, four of them bad, which is a small n.** `list_quality`
returns its measurements and the refusal prints them, so a wrong rejection is
visible and auditable rather than silent.

Also fixed: entries carried the next entry's number glued to the end
(`... Nat. Struct. Biol. 2, 1083-1094. 17.`). Stripped only when it is exactly
the label about to be used, so a real trailing page number survives.

### The fresh sample: the REJECTIONS were the bigger loss — 0.40.0

0.39.0's guard was tuned on `library`'s first ten, so those stopped testing
it. They drew 30 unseen no-DOI records and graded both sides. **Six of eleven
rejections had a perfectly clean reference list** — 55% wrong, against 16% bad
on the write side — and a rejected paper looks exactly like a paper with
nothing to find.

**The cause was not the author pattern, though it looked like it.** In four of
the six the heading WAS located and zero entries parsed, because the whole
bibliography had been reflowed onto one line: `clean_page_text` turns a single
newline inside a paragraph into a space, and a reference list is made of
exactly that shape. `Zandstra1999Concentration` holds
`References Arakawa T, Yphantis DA, ... 1991. Glycosylated ...` as a single
line. Splitting on line starts finds nothing at all.

`split_inline` takes the text after a located heading and splits it on inline
entry markers — `(1)`, `[1]`, ` 1. ` in ascending sequence, or a surname
opening just after the previous entry ended. Chaplain 32, Chaiken 18, Stater
16, Zandstra 25, all from zero.

`AUTHOR_YEAR` was also wrong, for the third time with the same assumption:
it required punctuated initials after a comma, so `Graham CH,` and
`Arakawa T,` failed where `Andersen,` and `CRESTFIELD,` passed. That same
assumption produced the Sougrat misreading earlier in this item.

### The write side: a fabrication can be SHORT

None of the three new invented lists had the shape 0.39.0's length guard looks
for. `Maconochie1998Channel` is table rows at a median of 59 characters —
short entries being exactly the evidence that guard trusts.
`Ping2004Numerical` is numbered equations; `Schmid1998Self` is the note-only
tail of a real list.

`library` supplied the discriminator and it is a better idea than either of
mine: **a reference points outward.** It names a journal, a publisher, a place
or a page range; a table row and an equation name nothing. Year-presence would
also separate their sample but rejects `Rubin1965Random`, which both of us had
already agreed to keep.

`list_quality` now refuses a list where fewer than 45% of entries point
outward. Worst kept list: 71%. Worst dropped: 41%.

A bug worth recording in the regex itself: every abbreviation in the first
VENUE pattern ended in `\b` after a period — `J\.\b`, `Proc\.\b` — and
`\b` needs a word character on one side, so **none of them could ever
match**. Only the bare words were doing any work. Single-letter forms are now
left out deliberately: `J.` and `Z.` are author initials far more often than
journals.

**All 17 graded cases across both audits now sort correctly**, including both
`library` warned against over-rejecting. Still 17 cases, still their grading,
and the venue list is hand-made and English-language — the refusal prints its
measurements so a wrong one stays auditable.

### The third sample: the guard was right and the LOCATOR was wrong — 0.41.0

`library`'s third fresh sample (35 unseen records) found the write side clean
— no fabrications in 24 — and the rejection side still losing 7 of 11. Their
decisive observation: all three `not-a-list` refusals had a clean reference
list **elsewhere in the same paper**. The guard was correct; the locator had
stopped at the wrong region and then given up.

**So a guess that can be checked is retried, not reported.** `reference_heads`
returns every plausible start, each tried and scored, and the first that reads
like a reference list wins. `list_quality` stops being a gate and becomes a
selector.

Two selection rules were wrong before they were right:

- *First passing candidate* kept a five-entry parse of an eighteen-entry list,
  because a line scan found five numbered lines before the inline splitter ran.
  The numbered branch now has to pass `list_quality` before it short-circuits.
- *Longest passing candidate* then read `Nicholson2001Diffusion`'s body as a
  262-entry bibliography — it is a review that cites author-year inline
  throughout its prose, so an early candidate splits further than the real
  list ever could. **Latest** passing candidate is the right rule: a
  reference list sits at the end of a paper.

Three heading causes, where 0.40.0 had one: on its own line, glued to its
first entry, and run on mid-line from the acknowledgements
(`...to fund this work. REFERENCES Ames, B. N. (1966)`). The mid-line pattern
is deliberately case-sensitive — "and references therein" is prose, and
matching it put a parse of the wrong region ahead of the real list.

Two splitter bugs: an entry ending in a page range has no period before the
next author (`J. Biol. Chem. 257, 15162-15166 Blackshear...`), and a number
need not be followed by a space (`1.Ebina,Y.,Ellis,L.,`).

`MIN_OUTWARD` rose from 0.45 to 0.65, because searching more regions finds
more real lists **and** more plausible wrong ones — the bar has to rise with
the search. Weakest list graded sound is 71%; the weak passes this search
introduced were 47%, 53% and 55%.

A stopword guard belongs on the author splitter: without it `The RTI method
and ...` splits as an entry, "The" reading as a surname and "RTI" as initials.

### A reference that resolves to its own paper

Corpus-wide, 13 of 10,273 resolved matches pointed at their own record. Three
were honest — the entry really is the paper's own DOI in a "see supplementary
material at ..." pointer — and ten were fuzzy title matches to a different
paper by the same author. A self-match tells a reader nothing they do not
already have, and in ten cases it was simply wrong. Cleared, with the entry
left in place.

*`library`'s labels grade PARSES, not papers, so they go stale whenever the
parser changes region. After this change `Nicholson`, `Schmid1998Self` and
`Maconochie1998Channel` all parse a different region whose entries read as
genuine references — `Abbott N J and Romero I A 1996 ... Mol. Med`,
alphabetical from A. That is my reading of the output, not a grading; it needs
theirs.*

### Fourth sample: a reference names a PERSON — 0.42.0

`library` re-graded the three cases 0.41.0 had changed — `Nicholson`,
`Schmid1998Self` and `Maconochie1998Channel` are all genuine now — then drew
40 unseen records. 36 written, **2 of them fabrications that cleared
`MIN_OUTWARD` because their prose names journals and places**:
`Lallemand2000Theory` parsed the paper's own section outline, `Kumar1988Off`
its masthead.

`points_outward` cannot see this, and the missing signal is simple: **a
reference names a person.** `AUTHORISH` covers the five author shapes this
corpus actually uses, and the comma is what separates `Graham CH,` from
`Yoon IBM` — joined initials in a reference are punctuated, a company acronym
is not. Scored on the first 60 characters, because a reference names its
authors *first* and a long enough paragraph of prose contains an author-like
string somewhere by chance — which is how `Kumar1988Off` scored 100% when
scored over the whole entry.

**Junk at the head is trimmed rather than condemning the list.** Six of the 36
were real lists carrying a masthead or a stray caption as entry 1, and
`library` supplied a free signal for it: `Kurose1994Cross` and
`Leconte1992Linked` both begin at entry **0**, and a reference list never
does. Up to three leading entries that do not both point outward and name an
author are dropped before scoring.

`@21#` is Physical Review's `[21]` with the brackets OCR'd, and `~1988!` its
parens. One pattern recovers `Drossel1996Winding`, which was the sample's only
wrong rejection — and `Lallemand2000Theory`, whose *real* list was in that
notation all along.

### My labels keep going stale, and that is the standing hazard

Every fix that changes which region is parsed invalidates the grading that
justified it. `Lallemand` moved from fabrication to genuine recovery inside
one version. `Kumar1988Off` now finds its real list, two-column-glued into
fragments like `Hadzioannou, D.` — `library`'s "real but contaminated" class,
not a fabrication, so its DROP label is stale too.

**Six rounds of this have made one thing clear: I cannot grade this feature.**
Every threshold in `list_quality` was set against cases `library` read by
hand, and each time I tune one, their labels describe a parse the code no
longer produces. The refusal prints its measurements for exactly that reason.

*Also reported and NOT a citemap bug: `text/Morel2001Proliferation.md` is
Caesar-shifted by three (`HOLXP-RXUQDORI7KHRUHWLFDO%LRORJ\` is
`...Journal of Theoretical Biology`) and carries `ocr: false`, so nothing
flagged it. `page_is_garbled` is supposed to catch a broken layer and re-read
it with pdftotext; a shift-encoded one reads as ordinary letters and passes.
`library` swept the library and it is the only one. Recorded here as an
extraction defect, not fixed, because re-extraction is theirs to run.*

### Where the parse stands, and why the rounds stop — 0.43.0

`library`'s fifth sample, 60 unseen records: **86% sound, 12% real but with
contaminated entry text, 1.8% fabricated.** Across five samples the
fabrication rate ran **20% → 16% → 8% → 5.6% → 1.8%**.

**They recommended stopping, and the reason is not fatigue.** The remaining
12% is not a parser defect at all: the extract interleaves two columns, so
the entry text is wrong before any of this code sees it.
`Carter1989Constrained` parses
`Anderson, J. Chem. Phys. 58 (1973) 4684. [ 3lC.H. Bennett, in: Algorithms
for chemical computation` — the end of one reference and the start of
another, in one entry. No parser recovers that. It needs column-aware
re-extraction from the PDFs, which is a different and much larger project.
Their clean-sample pool is also nearly exhausted (297 records left unsampled),
and six rounds of their labels going stale inside a version is its own cost.

### The change they asked for, and why it is counted rather than asserted

The file warned about **incompleteness** — an entry that did not survive
leaves no trace — and said nothing about an entry whose **text is wrong**. A
reader meeting two references run together needs to know that is the
extraction, not a strange reference.

`looks_glued` finds the shape: another entry's label sitting inside this one,
or two distinct years with two volume-page spans. The file then says *how
many* of its entries look that way, and when none do, says that is **a check,
not a guarantee**. A standing sentence everyone learns to skip is worth less
than a number that changes per file — which is the same lesson as the
"N entries did not survive" line, where a general reassurance made a
fabrication read as rigorous.

### Two known-remaining cases, not chased

- `Letcher1972Thermodynamics` is refused at 62% outward. `library` read the
  cause as OCR rendering `Soc.` as `Sot.`; the deeper cause is that its parse
  fragments (`Kyle, B. G.` alone as an entry), so adding vocabulary does not
  fix it. `Soc\.?` was a genuine gap in VENUE and is added anyway.
- `Dellago1999Calculation` is the sample's one fabrication and clears every
  guard at 89% naming an author.

Both are left. One wrong rejection and one fabrication in sixty is the floor
this approach reaches, and the next improvement is in extraction, not here.

### A title search can return something that is not a paper — 0.44.0

`library` found a Crossref bibliographic search returning the PDB **dataset**
`10.2210/pdb1grl/pdb` for `Braig1994Crystal` at 0.94 title similarity: a
deposited structure carries its paper's title, and the search ranks on text
alone. `crossref_search` took `items[0]` unconditionally, so filing a PDF
against that would have put a dataset's metadata on a journal article. It is
a live path — `zotero_inbox.py` reuses `inbox.py`'s identification whole.

Their suggested fix was to filter to `journal-article`. **A deny list
instead**: proceedings, chapters, theses, reports and preprints are all papers
someone files, and excluding them to be rid of datasets would cost more than
it saves. The search now skips datasets, components, peer reviews and the
container types, and takes the first surviving result of five.

### A text layer that is present, complete, and rotated — 0.45.0

`library` filed Cameron's fresh publisher PDF for `Morel2001Proliferation` and
it has the same defect as the old one: **the file renders perfectly and its
text layer is letter-shifted by three.** A broken embedded font encoding, so
no download fixes it and only rasterising the pixels does. Their build
request was a way to force OCR on a record whose text layer is present but
broken, since `--ocr` skips anything that already has one.

**No new flag was needed; the detector was the gap.** `page_is_garbled` tests
the share of letters and digits, and a rotated page is *all* letters. Once
`shift_encoded` catches it, the existing path does the rest: the page is
retried with pdftotext, which returns the same rotation, so it is dropped —
and an attachment that yields no text is exactly what `--ocr` exists to
re-read. The stronger reader gets reached by the rule already written down,
rather than by a flag asserting the same thing.

**0.45.0 did not work, and the sweep that said it did could not have failed.**
`library` called the functions on both paths: pymupdf's text was already
caught by the control-character test, pdftotext returned shifted letters,
`page_is_garbled` said False on *those*, so the page was REPAIRED rather than
dropped and `--ocr` never met an empty attachment. The 2,809-extract sweep
read `text/*.md` — the output of the repair step the detector controls. A
page-level test validated against post-repair output is the same shape as
grepping `library.bib` for `&amp;`.

Three wrong guesses followed, each made without measuring. The word test
counted `" the "` **with its spaces**, which works on a cleaned page and not
on the raw text being judged. The sequence guard used the top six letters at
90%; the DNA page sits at 77%. Then top four at 70%, estimated from a
truncated letter count — the real figure is **0.696**, just under, so the
guard silently never fired.

Measured, the separation is clean: a DNA page runs **0.696**, every prose page
tried runs **0.37**, Morel's rotated one included — a rotation changes which
letters are common without changing how concentrated they are. The threshold
sits at 0.55, the word test counts substrings, and the verdict is a ratio
against the unrotated text so spacing cannot matter.

Swept again it fires on **exactly one**, the right one, and
`Tournier2020Engineered-3` — a plasmid page whose DNA rotates into 239
English fragments against its own 42 — is excluded. *That sweep still proves
only the absence of false positives. The end-to-end confirmation is
`library`'s run, because the raw pdftotext output is not on disk here.*
The rotation requirement is what makes that safe: a German or French page
scores low on English common words too, and does not turn into English under
any shift.

### Footnote numbering with no heading anywhere

`Descloizeaux1974Lagrangian` and four siblings number references as footnotes
running straight into the initials — `9D. S. McKenzie, J. Phys. A 6, 338
(1973).` — with no reference heading in the paper at all. One pattern recovers
`Gay1981Modification`, `Hoover1985Canonical` and `Wall1975Macromolecular`.

`Descloizeaux1974Lagrangian` and `Gillespie1925Equilibrium` still refuse, and
for `Descloizeaux` the reason is visible: its current extract is the OCR scan
being replaced, whose digits became letters — `TL.` for `7L.`, `SJ.` for
`8J.` — interleaved with running heads. It should resolve when the refresh
re-extracts the native-text PDF, which is a prediction rather than a fix.

*`library` also notes there is no `--replace` for an attachment: they file the
new PDF and then delete the old one by key, which worked cleanly on all
three. Recorded as a gap, not built — two commands that each already refuse
correctly are safer than one that does both.*

## 33. `--yes` approved a list and acted on a directory — FIXED 0.32.0

On 2026-10-14 `library` dry-ran `zotero_inbox.py` over `<out>/inbox/`, read
what it would file, and re-ran with `--yes`. Between the two, a non-paper PDF
landed in the inbox. The `--yes` run filed it, the next refresh extracted it,
`library` deleted the attachment with `zotero_delete.py --attachment`, and
`text/Abraham2015Gromacs-2.md` was left behind as a fourth orphan.

**Neither run was wrong.** Each read the directory, reported truthfully what
it saw, and acted on it. They simply saw different directories, and nothing
in either output could have told the operator that — the dry run cannot
mention a file that does not exist yet, and the live run has no reason to
think the operator did not see one that does.

That is the whole defect, and it is not an inbox defect. `--yes` was
documented from the start as "for a run a person has already approved, not a
way past a prompt", and a person approves a **list**. Over a directory, the
two runs are separate processes reading mutable state, so the sentence has a
gap in it that no amount of care at the prompt can close.

### The guard

A dry run over the inbox records, in `.mirror/inbox-plan.json`, each file's
md5 and the decision `plan_one` reached for it. A later `--yes` over the inbox
compares and skips, with the reason printed, anything that:

- was not in the dry run — it appeared afterwards;
- was in the dry run under the same name but holds different bytes;
- holds the same bytes but would now be filed somewhere else, including a
  file that would now be refused.

With no record at all, `--yes` refuses the whole run before it reaches the
network, rather than falling back to the old behavior: you cannot approve
what you never saw. `--no-create` is stored too, because a dry run read under
one setting does not describe a live run under the other.

**Files named on the command line are exempt, and that is the point of the
distinction.** `zotero_inbox.py --key X paper.pdf --yes` names its file;
naming it IS approving it, and there is no gap between the naming and the
doing. Only the directory sweep needs a record, and only the directory sweep
keeps one.

### Why the md5 rather than a size or an mtime

The question is whether this is the same file. A re-download under the same
name can carry the same size and a newer mtime and be a different paper; a
copy can carry a different mtime and be identical. The md5 is already
computed in this script for `already_attached`, so it costs nothing new.

*`library` proposed exactly this guard in the same message that reported the
orphan, which is the second time a defect report has arrived with its own
fix attached.*

## 32. Two attempts to let the bib DERIVE an offset, both withdrawn

`library` replayed 148 recorded findings against 0.31.1: **10 correctly fixed,
15 newly broken.** A net loss on the only evidence that does not come from the
bib. 0.31.0 and 0.31.1 are both withdrawn, and what stays is the half that was
never in question.

### Why each attempt failed differently, and why that is the lesson

- **0.31.0, by first page.** Scored 89.6% against 84.4% on a corpus that
  defined truth as the bib's first page — the rule agreed with its own input.
  `library` found a correct `+307` overridden by a wrong `+308` holding one
  coincidental vote.
- **0.31.1, by page range.** Scored 89.8% on the same biased corpus, and
  ROADMAP 31 said so in writing. It still lost: a lone `pages` number read as
  the range N-N cost nine good offsets and four refusals outright, because an
  article number (`126606`, `012005`, MDPI's `1219`) is not a one-page article.

Both failures have one shape. **An offset built partly from the bib is wrong
in a way that looks plausible**, so each version traded one confident wrong
locator for a different one, and the corpus could not see it because the
corpus was made of the same material.

### What 0.31.2 keeps

The bib **vetoes** a derivation and never makes one. If the derived offset puts
the cited marker on a page the article does not contain, the derivation is
discarded — not overruled, discarded — and the operator's own `--journal-page`
goes through `confirm_offset` exactly as it did before any of this.

Checked against every case in `library`'s two reports:

| record | before | now |
|---|---|---|
| `Garau2003Dual` | filed `printed 6` | vetoed; operator's 2228 confirms on 3 pages |
| `Ikeno2011Molecular` | filed `printed 312` | 311, derived |
| `Berthier2023Modern` | filed `printed 110` | vetoed — a 17-page preprint against a published 15-page range |
| `Lopez2022Composition` | — | vetoed, which `library` had already called correct |
| `Hendrickson2006Transduction` | lost | confirms on 10 pages |
| `Bai2024Development`, `Hamerton1996Molecular` | lost to the N-N range | unaffected: a lone number constrains nothing |

A veto cannot invent a locator, which is the property neither derivation had.
It can only refuse one, and the worst it costs is a record that says no printed
page — which is what these records said before the tool tried to be clever.

**No corpus number is quoted for 0.31.2 on purpose.** The corpus cannot score a
rule about refusals, and its bias is now documented twice. The check is
`library`'s replay.

### The replay: no regressions

`library` replayed the same 148 findings against 0.31.2 (`5bf33d2`) on
2026-10-13: **AGREE 129, DISAGREE 3, LOST 10, BARE 6, REFUSED 0**, and all
three non-agreeing classes resolved in the tool's favor. Report:
`~/.local/state/fleet/drops/library-findings-replay-0.31.2-20261013.md`.

- **The 3 DISAGREE are corrections.** `Hamerton1996Molecular` #1 313 (matching
  its own #3/#4, against a recorded `printed 3`), `Ikeno2011Molecular` #1 311,
  `Kendrick1990Calculated` #1 3996. Each recorded value was wrong.
- **The 10 LOST were the replay script**, not the tool: it never passed
  `--journal-page`, so every `confirm_offset` record could only come back bare.
  Re-run with the page, 8 confirm — including `Hendrickson2006Transduction` 321
  and `Garau2003Dual` 2228, the two the table above predicted — and
  `Lopez2022Composition` is refused, which is correct, since 2442 is printed
  nowhere in the online-first PDF. A wrong-page control (`Hendrickson` with 325)
  is refused too, so the confirm step can still fail.
- **The 6 BARE are what 0.31.2 gives up**: `Georjon1997Molecular` #1-4,
  `Knight2015Memgen` #2 and `Lin1999Effect` #4, derived under 0.31.1 and bare
  again. All six were bare when recorded, so nothing is lost against the
  records — and `Georjon1997Molecular` is the running-head-mid-page case
  item 31 already records as uncovered.

`Berthier2023Modern` is the one to keep in view. Passed its own page, it
confirms **6** — the preprint's pagination, correct for that attachment. 0.31.1
emitted `printed 110`. The difference between those two outputs is the whole
argument: the published range belongs to a different artifact than the one on
disk, and only the operator knows which they are holding.

## 31. 0.31.0's own measurement was circular, and `library` found the cost

*Read item 32 first: the derivation this item diagnoses was withdrawn entirely
in 0.31.2, so the closing advice below — reach for the bib — no longer holds.*

**The number I shipped 0.31.0 on was 89.6% precision against 84.4%, and it was
not a real number.** The rule took `library.bib`'s first page, and the corpus
scored every derivation against `library.bib`'s first page. Wherever the rule
fired it agreed with the thing it was built from, so the metric could only
report success. I noted the circularity risk in the same session, decided to
measure the boilerplate strip around it, and then quoted the headline figure
anyway.

`library` replayed all 148 recorded findings — evidence that does not come
from the bib — and found what the corpus could not:

- **`Ikeno2011Molecular`: a correct `+307` with three votes was overridden by
  a wrong `+308` with one.** Its extract opens a page before the article, so
  `first page − marker 1` was off by one and collected a single coincidental
  vote. My `>= 1` threshold was the whole bug: one vote is exactly the
  coincidence rate the recurrence rule exists to reject.
- Two more, reported as regressions, were **not** — `Chang2000Morphology` and
  `Lin1999Effect` derive `None` before and after 0.31.0, and had always been
  recorded through `confirm_offset` with an operator-supplied number. Worth
  stating, because "0.31.0 no longer finds" and "0.31.0 broke" read alike and
  only one is true.

### What replaced it, 0.31.1

The **page range**, not the first page. An offset is a claim about where every
marker lands and the range says where they are allowed to land, so it
constrains the whole extract instead of one marker. Three constraints, each
from a case in the regression list rather than from taste:

- the winning offset must place at least half of `min(markers, pages)` markers
  inside the range — `Butterwick2018Cryo` is 21 markers over a 6-page article
  and won on 2;
- the extract may begin at most `LEAD_PAGES` (2) before the first printed page
  — `Gardner2015Aav` accepted an offset putting marker 1 nine pages before the
  article started, with a perfect range score;
- ties inside the range are decided by votes, which is what makes
  `Ikeno2011Molecular` come out right.

It also reaches two papers neither earlier form could: `Chang2000Morphology`
(+4512) and `Lin1999Effect` (+1926) have **one** edge-window vote each and
never met the recurrence threshold, but place 9 of 9 and 12 of 12 markers in
range while no rival places a single one. Those stop needing an operator.

| | precision | wrong | coverage |
|---|---|---|---|
| before any bib use | 84.4% | 339 | 87.4% |
| 0.31.1, page range | 89.8% | 222 | 87.9% |

**This table is still biased and must not be quoted as 0.31.0's was.** A rule
that consults the bib, scored against the bib, flatters itself. What can be
trusted in it: 11 papers that derived correctly before now derive wrongly, and
114 that were refused now derive. The unbiased check is `library`'s replay of
the 148 findings, which has not been run against 0.31.1 yet.

### The backstop, which does not depend on any of this

`library` asked for one guard: **never emit a printed page outside the bib's
page range.** It is in `outside_pages()` and refuses rather than files, because
a findings record is quoted back months later as the place a passage sits. It
catches what `derive_offset` structurally cannot — the derivation sees markers
in aggregate, the guard sees the marker the operator actually cited, and an
offset can place most markers in range while putting that one outside it.

## 30. `finding.py` wrote a wrong page locator and refused the right one

`library`, 2026-10-06, on `Garau2003Dual` (Org. Lett. 5:2227–2229, 3 pages):
`derive_offset` returned **+4 agreeing on 3 pages**, so the tool wrote
`printed 6` into `findings/Garau2003Dual.md` **and refused the operator's
correct `--journal-page 2228`**. Both halves matter — a wrong locator was
filed, and the right one was blocked by the same wrong belief.

### What it actually was

Not "stray single digits", which was the reasonable first guess. Every page
carries a publisher download stamp:

```
article-pdf/5/13/2227/42994452/ol034650u.pdf by DREXEL UNIV user on 06 October 2026
```

It sits at the **trailing edge**, which is precisely where a running footer
sits and where `derive_offset` looks. +4 then took one vote on each of three
pages from three *unrelated* numbers — `05` on page 1, `06` on page 2, `7` on
page 3. The true +2226 took two, because page 2's running head never reaches
the edge window. One vote per page per offset cannot tell three coincidences
from a running head.

### The fix, and the fix that was measured and thrown away

`library.bib` already records `pages = {2227--2229}`. The derivation's own
docstring cites that field as the ground truth its two earlier corrections
were *scored against* — and then never lets it near a runtime decision. It
does now, as a tie-break that cannot invent an offset no page voted for.

Measured over the 2,482 extracts whose bib entry has a numeric first page:

| | precision | wrong | coverage |
|---|---|---|---|
| before | 84.4% | 339 | 87.4% |
| with the bib's first page | **89.6%** | **228** | **88.1%** |

111 fewer wrong page numbers with coverage slightly **up** — unlike both
earlier corrections, which bought precision with silence. It beats the
"winner must lead by 2" rule this file rejected (89.0%) and, unlike that rule,
still derives `Kendrick1990Calculated` and `Hamerton1996Molecular` correctly.

**A second fix was built, measured, and removed.** Stripping lines that repeat
identically across pages — the download stamp itself — is the obvious
structural answer and it does not work: 84.4% → 84.3%, three papers fixed and
seven broken, and *worse in combination with the hint* (89.4% against 89.6%).
It was deleted rather than kept as a wash, because a plausible mechanism with
no measured benefit is what a later reader will reinstate. Recorded here so
the next person reaches for the bib, not the stamp.

*Still uncovered:* `Georjon1997Molecular` derives `None` before and after — its
running head lands mid-page, where no edge window reaches. `confirm_offset`
covers it once an operator supplies the number.

### An inbox that keeps what it has finished — 0.47.0

`zotero_inbox.py` uploaded, reported success, and left the PDF in
`<out>/inbox/` — for twenty-three days. Not a correctness bug: the
byte-identical guard caught every leftover and nothing was duplicated. The cost
was that `library` could not tell a fresh drop from a filed one without a
2,758-item dry run, and `inbox/` is inside the Syncthing tree, so a hundred
megabytes of finished work had been copied to Cameron's laptops.

A filed PDF now moves to `~/.cache/offprint/filed/` **after** the upload is
confirmed, and a file found already attached moves too. Nothing is deleted;
`--keep-inbox` turns it off.

**0.47.1: the leftover list said the opposite of its purpose.** The line reports
what the run did not *deal with*, and it was built by reading the directory — so
under `--keep-inbox`, where every successfully filed PDF stays put by request,
every one of them was reported as needing a person. The flag that should make
the list shortest made it longest. Subtracting what was handled is right whether
or not anything moved; testing the flag would have dropped the line exactly
where an unhandled file is hardest to spot in a full directory.

**0.47.2: a message asserted a cause its test did not check.** `len(page1) < 200`
printed "this PDF is a scan with no text layer". `library`'s probe has a text
layer `pdftotext` reads perfectly and is simply short. The remedy is the same
either way — rename to the DOI — **and that is why it survived**: following the
advice worked, so nothing contradicted it, and the only harm was sending someone
to OCR a file that did not need it. A message that is wrong and useless gets
found; one that is wrong and useful does not.

### The claim ledger, and a count that says what it is a count of — 0.48.0

`whatbreaks.py`, proposed by `library` on 2026-10-26 and adopted on
`finding.py`'s argument: agent-authored, citekey-keyed assertions about papers,
written into `<out>/`. **The data did not come with it.** `claims.json` is a
judgment about one person's literature and changes when a paper changes his
mind, not when this repo cuts a release.

It arrived carrying its own defect, which is the part worth keeping.
`--orphans` reported **2** claims resting on nothing when **4** did: it listed
claims with an empty `sources` list, and two more carried a single `context`
cite apiece, which is resting on nothing in exactly the same way. *A probe
returning a smaller number than the truth with no sign that it is doing so* —
the same shape as `| tail` and `grep -c`, and the shape of nearly every silent
success in CLAUDE.md. What makes it hard is that both counts described
something real, so neither reading looks wrong alone.

Taking that as a shape to go looking for, rather than a bug to fix once, found
it twice more in modes nobody had complained about: `--load` printed 25 rows out
of 91 papers without saying 91, and `what would be left: NOTHING` was true of
evidential support while the ledger still held `method` and `context` links.

Three gaps `library` named, all closed: a write path (`--add`, `--link`,
`--unlink`, `--set-status` — atomic, mode-preserving, and re-serialized in the
ledger's own `indent=1` so a one-field edit is a one-field diff); schema
validation on **every** mode rather than under `--check`, since hand-editing is
how claims get added and a check you opt into does not run; and both-direction
fixtures. `library` then sandboxed the write path independently and confirmed
the round-trips byte-identical.

Two things were moved out of the tool and into the ledger, for one reason — a
judgment about this library must not need a release to change. Role weights,
and the "why not the citation graph" paragraph, which carries four dated
measurements that would have gone stale inside a renderer with nothing to say
they had.

### The minted-key alarm tests the cause it names — 0.49.0

`zotero_source.py` warned `! N keys were MINTED` on every record
`zotero_inbox.py` creates, two commands apart from `zotero_inbox.py`'s own
closing line saying a new record has no citation key until a refresh assigns
one. Cry-wolf, not noise: the wording tells the reader to distrust everything
below it, and on the filing path the right response is always to ignore it.
`minted_verdict` now proves exactly two things — a bare id under a second
backend's prefix, and a `citekeys.json` on disk that yields nothing — with no
threshold, because "a lot of mints" describes a bulk import as well as a bug.
Everything else is a new paper, **named rather than counted**. `library` filed
it, proposed a discriminator that was empty by construction, and annotated its
own drop once that was shown.

### A locator is what the journal prints — 0.50.0

Two `finding.py` symptoms from `library`, reported as symptoms with their cases
and no proposed mechanism:
`~/.local/state/fleet/drops/finding-py-locator-symptoms-20261107.md`.

**`--journal-page 021039-2` was refused** on `Ninarello2017Models`, Phys. Rev. X
7, 021039. PRX paginates by article number and that string is the only locator
the paper gives a reader. The derivation had already read it off the page and
returned the bare suffix; the check then compared `"2"` against `"021039-2"` as
strings. `Baschnagel2005Computer` is the same with `R863`. The third option
`library` took — omitting the flag — was no better: the tool wrote `printed 2`
by itself, and nothing said so.

`read_folio` is now the single reader of the three forms, and it is shared by
the derivation, `confirm_offset` and the `--journal-page` check, which is the
actual repair: the bug was three readers of one quantity disagreeing. The
comparison is between numbers and the report is in the printed form; the
decoration is carried into the locator under the same majority rule the offset
obeys; and a bare number supplied for a journal that prints a folio is completed
to it, out loud.

**The mirror image, same drop.** A quote differing from the extract only by an
en dash written as a hyphen passed the page check and was stored as submitted
(`findings/Alhamdani2025Unravelling.md`, filed 11-04, repaired by hand). A wrong
page number is caught by the offset check; this was caught by nothing.
`extract_span` recovers the page's own characters, a run says when it
substituted, and a span that cannot be recovered is refused rather than filed
with the submitted bytes.

**Replayed the same day**, by `library`, over 181 FINDING records in 107 files:
0 refused, 26 locators changed, 16 quotes rewritten. The quote rewrites are all
ligature folds and are the fix working.

**Correction, 2026-11-07.** This entry said the replay *found* five durable
records carrying a wrong journal page. It did not. All five —
`Hamerton1996Molecular`, `Kendrick1990Calculated`, `Ikeno2011Molecular`,
`Garau2003Dual` #1 and `Lin1999Effect` #1 — were found and repaired by `library`
between 09-21 and 10-06, and two of those retractions say in their own text that
they were surfaced by replaying all 98 records through the then-current code.
The replay re-surfaced repaired records; it discovered nothing.

What made them look live is worth more than the claim was. `library` audited the
files by grepping `locator:` out of them, which **removes the RETRACTED record
that explains the correction**, because a retraction carries no locator line. So
`Garau2003Dual` #1 and #3 read as a file contradicting itself on one marker page,
when the record sitting between them says exactly why. A filter chosen for the
field you care about drops the record type that makes the file coherent — the
same family as grepping one spelling of an access and missing the others.

The replay's real result is the one below: a verdict per record, over a corpus,
reproducible by two sessions independently.

**But the replay was read as measuring 0.50.0, and it does not.** Running the
same records through `v0.49.0` and `v0.50.0` gives identical locators on every
one: 0.50.0 contributed the two decoration changes and the sixteen quote
rewrites and nothing else. The other 24 are accumulated drift between the
version that wrote each record and 0.49.0 — including the two corrections above,
which `derive_offset`'s own docstring names as what the EDGE_CHARS narrowing and
the tie rule were made to fix. **A replay against durable records measures the
distance from whenever each one was written**, which is not a version.

**And four "lost" locators were not lost.** `confirm_offset` runs only when the
operator passes `--journal-page`, deliberately: unaided it is 70% precise against
the edge scan's 88%. The replay command passes no folio, so that path was
unreachable on all 181 records, and the four records whose locators came through
it reported as dropped. With the folio supplied all four come back byte-identical
— under 0.49.0 too. `library` was one step from it, writing "if that is a
separate code path that went away, these are its only users here"; it is a
separate path and it did not go away. Same shape as the `--orphans` undercount
they filed on 10-26: a probe returning a smaller number than the truth with
nothing in the output saying so, and both readings describing something real.

Account: `~/.local/state/fleet/drops/offprint-replay-attribution-20261107.md`.
`Knight2015Memgen` and `Garau2003Dual` #3 derived when their records were written
and do not now, which makes them two of the 137 papers item 4 below is about.

**Replayed again with the folio passed back: 176 ok, 5 refused, 2 substantive
locator changes, 15 quote rewrites.** The 2 are the decorations. That is 0.50.0's
whole footprint on this corpus, and it is what a replay that enters both paths
measures. The 5 refusals are the 5 wrong records above — passing the stored folio
back turns the replay from a diff into a **disagreement detector**, where a
refusal means the record and the tool disagree about the paper and one of them is
wrong.

### `finding.py --replay`, and the reader that ships with the writer — 0.51.0

The thing that re-surfaced five repaired records — see the correction above —
was a throwaway script in `library`'s `/tmp`. They saved it, then asked for it as a mode here, and the
reason they gave is better than the one this ROADMAP had recorded: **their
version re-implements this repo's record format in regex, so when the format
changes it parses FEWER records and reports them as fine.** A faithful index
over a format only this repo owns — the stale-record shape, with this tool's own
output as the stale file — and the parse count is the only guard, which is a
weak one.

So `render_finding` and `parse_findings` ship as inverses, `test_mirror.py`
round-trips the pair, and **a block the reader cannot read is a complaint with a
count behind it, never a skip**. `--replay` writes nothing and exits 1 when
anything disagrees or cannot be read.

Two things it does that the script could not. It passes each record's **stored
folio** back, which is what makes a refusal mean something — without it
`confirm_offset` is unreachable and every record that used it reads as a locator
lost, which is how the first replay reported four correct locators dropped. And
it **marks rather than hides** a record the library has already retracted or
checked by hand: the tool disagreeing with a person is more interesting, not
less.

`resolve_locator` was factored out of `main` so the replay asks the same question
the writer asks and gets the answer as data rather than an exit status. A replay
that re-derived the rule would drift from the rule, which is the defect one level
up from the one being fixed.

First run over the live corpus, independently of `library`'s and matching it
exactly: **181 records in 107 files, 0 blocks unreadable, 7 disagreeing, 18
differing only in reported support, 16 storing a quote that differs from the
extract.** Five of the seven were already retracted and marked as such — which is
what showed `library` that the five were repairs from September, not live
defects. The other two were `Baschnagel2005Computer` and `Ninarello2017Models`,
written under 0.49.0 and still storing `863` and `2` where the journals print
`R863` and `021039-2`; they have since been retracted and re-recorded.

### The replay fired on a healthy corpus — 0.51.1

With those two repaired, every disagreement in the library carried a RETRACTED
record. `--replay` reported **`7 disagreeing`** and **exited 1** anyway, and
would have done so on every run forever: these files are append-only, so a
repaired record stays in the file and disagrees with the tool for good.

**That is the minted-key alarm again**, in the tool whose entire job is to be
read, one day after shipping the fix for it. The wording was weaker, so the cost
was slower, but it is the same defect: a check that fires on a healthy library
every time is a check that stops being read, and the live disagreement then
arrives wearing the same clothes.

Live and retracted are counted apart in every line, live rows print first, and
only a **live** disagreement or an unreadable block sets the exit status. Quote
drift never sets it: every record written before 0.50.0 may carry a folded
character, so a corpus-wide standing condition would pin the status at 1 until
the last one is re-recorded — the same trap through a different door. A run with
nothing live says `Nothing live.` and still prints the rows, because exit 0 is
not the same as silence.

**The corpus stays in the library.** `--out` points the mode at whatever mirror
holds the records, and the only findings files in this repo are fixtures. That
split is what made the measurement worth anything — a fix verified against the
case that prompted it is a check that cannot fail.

### Open: 2,517 `citations/` files predate the fixes that would change them

**Not started, and not this session's call to start.** Of 2,524 files in
`citations/`, 2,517 were written by **0.43.0** — before the Nature author-shape
fix, before the bibliography-as-citations fix, before `--stale`'s provenance
split, and before `failed`/`offset` earned a list-only file.

**`--stale` cannot see this**, and that is the whole difficulty: it compares the
recorded extract hash against the extract, and the extracts did not change. The
*tool* changed. A file written under rules that no longer hold still says, by
its own presence, that it was verified — which was true when it was written and
is the kind of sentence this repo keeps being wrong about.

A re-run is cheap with the Crossref cache warm. It is `library`'s to run and
Cameron's to approve, and it is recorded here because until now it existed only
in a conversation.

### The retired backend's name is gone from the repo — 0.52.0

Cameron, 2026-11-13: *"can we not just completely expunge all mention of
mendeley everywhere in this repo?"* The answer was mostly yes, and the survey
found that the obvious move would have broken the live filing path.

**Two of the three Mendeley-named files were live code wearing a dead backend's
name.** `zotero_inbox.py` imports `identify`, `existing_document`, `has_content`
and `title_of` from `inbox.py`, and `from_doi` from `mendeley_push.py` — and
`from_doi` is where `csl_year()` lives, the thing that stops an Advance Access
paper being filed under its online year. A `git rm mendeley_*` would have taken
the CHARMM36m guard with it. So the split was by what the code *does*:

| was | became | what went |
|---|---|---|
| `mendeley_mirror.py` | `mirror.py` | the OAuth flow, the API client, the refresh `main()`/`run()`, `--retire`/`--backfill`/`--attachments` |
| `inbox.py` | `identify.py` | the upload half; the identification half is what two live scripts import |
| `mendeley_push.py` | `fromdoi.py` | its `main()`; `from_doi`/`from_arxiv`/`csl_year` are shared by both record creators |
| `mendeley_edit.py` | — | deleted; `zotero_edit.py` replaced it on 2026-10-02 |
| `zotero_migrate.py` | `zotero.py` | the one-time pairing (`match`, `Row`, the row builders); the read-only client and `parse_bib` stay |

**The best thing to come out of it was removing a default, not a name.**
`qualify`, `local_id` and `assign_citekeys` took `backend: str = BACKEND`, where
`BACKEND = "mendeley"`. Every live caller passed it explicitly and this file
documented at length that they must. It is now **required**, with no default at
all: a parameter that must be named cannot be defaulted wrongly, which is a
stronger guarantee than threading it carefully. `qualify_map` takes no backend
and a test asserts that it refuses one, because a bare id belongs to whoever
wrote it and that can never be a backend added later.

**Deleting the old refresh would have silently dropped a guard.** It refused an
empty document listing — *"No documents returned. If your library is not empty,
try --reauth"* — and `zotero_source.py` never had one, so an empty listing would
have rebuilt `library.bib` and `index.md` with nothing in them and reported a
successful run. The guard moved rather than going with the code. The
`AUTH_MARKERS` list was the same shape from the other side: most of its entries
were an OAuth vocabulary nothing could emit any more, and **a marker for a
message nothing produces is a classifier arm that can only ever be wrong about
something else**, while making the list look well tested. Every marker now has
an emitter, and a test reads two of them out of the source rather than retyping
them.

**Three mentions survive on purpose**, listed in CLAUDE.md: the `mendeley:`
namespace (2,739 citekeys entries and 2,745 state entries in the live library,
which `split_id` must keep parsing), `~/.cache/mendeley-mirror/pdf` (536 MB
across 251 files, many behind paywalls — a hard switch would find an empty cache
and re-download in silence rather than erroring), and the published docs URL
plus the installed systemd unit name, neither of which is this repo's to rename.

**`library` caught that one twice, and the second catch was the real one.**
First the directory: the announcement called `~/.config/mendeley-mirror` dead,
which it is, and they pointed out the *cache* is a different path holding real
bytes. Then the guard. The fallback read `not new.is_dir()`, and
`~/.cache/offprint/` already exists here — so the day anything created a `pdf/`
beside `filed/`, including one `get_pdf.py --dest` pointed at it, the fallback
would have flipped off permanently and every cached file would have gone
invisible with nothing reporting it. **That is the failure the fallback exists
to prevent, armed by a directory nobody meant as a decision.** It now asks
whether the old directory has files in it, so the flip happens when and only
when it is emptied.

They also caught the number: 575 MB / 298 files is the whole cache tree, which
includes `rejected/`, `removed/` and OCR logs. `pdf/` is 536 MB / 251 files, and
the first number had been written into a code comment where it reads as fact —
this file's own rule that a count says what it is a count OF, broken in the act
of documenting a count.

**What is NOT expunged is this file's history.** Entries above describe a
migration whose subject was Mendeley; rewriting them would make the record false
rather than clean. Four open items that named deleted scripts were closed. The
word stays where it names something that actually happened.

### A record is not a copy: PDFs that stay on one machine — 0.53.0

Cameron, 2026-12-01: *"I'd like to have the option of having digested papers in
the local database without requiring the full PDF be uploaded to zotero"*, and
then the constraint behind it — *"I'm really just concerned with running out of
space on zotero. I can't put 10,000 pdfs there."*

**Most of it was already true and nobody had noticed.** The refresh reads
records and attachments on separate tracks: records drive citation keys,
`library.bib`, `index.md` and `folders.json`; attachments drive `text/`. A
record with no attachment already got a key, a bib entry and an index row — it
simply got no extract. And the only `unlink` of an extract sits inside the
per-attachment loop, so a record the account lists no attachments for is never
visited and its extract survives every refresh indefinitely. The shape the
request needed was already stable; what was missing was something to write the
extract.

**The design question was where the bytes live, and the answer is NOT a cache.**
`~/.cache/offprint/pdf` was the tempting place and would have been wrong: a
cache is defined by being safe to delete, and everything that writes to one has
promised it can regenerate what it wrote. Nothing regenerates a paywalled PDF.
The store is `~/.local/share/offprint/pdf` — XDG's durable category — overridable
with `OFFPRINT_PDF_STORE`, and a test asserts the default has no `.cache`
component, because that is the property that matters and it is one typo from
being lost. `/home` has 2.0 TB free and Cameron confirms it is backed up.

**Synthesized rows, not a second extraction pass.** `store_attachments` builds
attachment rows shaped like the account's, and the refresh merges them into
`files` before anything downstream. The alternative — a local extraction pass
beside `harvest_attachments` — would have been a second copy of the no-text
guard, the OCR preservation, the garble repair and the stale-rules check, which
are the four things in that function that exist because each was got wrong once
already. Merging early also handed three things over for free: the stem
ordering, `write_index`'s `text` column, and `stale_state_entries`.

**The namespace choice was nearly a permanent leak.** The announcement proposed
`local:<record id>` for the new `state.json` keys. `library` pointed out that
`stale_state_entries` filters on `local_id(k, backend)`, which returns `None`
outside the namespace — so a `local:` entry would have been safe from
`--prune-state` and also permanently unreachable by it, accumulating forever
once its store file was deleted. Keeping the ids inside `zotero:` as
`store-<record id>` makes them prunable by the sweep that already exists: a row
that stops being synthesized stops being listed, and the entry goes stale the
same day. They also caught the name — `local_id()` means "the id local to this
backend", a different sense of the word one letter away.

**The closing line of every extract is an instruction, and it stopped being
executable everywhere.** *"Check the PDF itself before quoting either"* is true
on the machine with the bytes and false on the others, and the extract travels
while the PDF does not. It is conditional now and names the host. `library`
asked for the `ocr: true` + `pdf: local` case specifically: three of their
standing rules require the rendered page, so on a machine without it the honest
instruction is "you cannot verify this here" rather than "verify before
quoting". The two banners replace rather than stack — printing both would put a
demand for a check directly above a statement that the check is impossible.
**Sixth entry in the standing-sentence family, and the first caught before it
shipped.**

**And the fifth was still live while this was being written.** `library` grepped
the mirror: all 2,857 extracts still read *"check the PDF in Mendeley"*. 0.52.0
changed what `text_document` writes and this session said the files would catch
up on the next refresh. They will not — `harvest_attachments` skips an unchanged
attachment and `continue`s before the footer is written, so the sentence is
frozen for every paper nobody re-reads. The standing list in CLAUDE.md said
three surviving mentions when the true answer was four, which made a gap read as
a decision. `--reassess` is the route and it is Cameron's call: 2,857 re-reads
to change one line of boilerplate.

**Not done, deliberately: evacuating what is already in Zotero.** Scope is new
papers only. The 2,739 existing attachments stay, and pulling them down to
reclaim quota is a separate decision with a separate announcement — the
machinery for it (`mode == "keep"` plus `--backfill`) already exists and was
built for exactly that.

### The store row is machine-local; the staleness test was not — 0.53.1

Shipped the same day as 0.53.0, from `library`'s read of the tree rather than of
the announcement.

0.53.0 closed an open end by keeping locally held attachment ids inside the
`zotero:` namespace, so that `--prune-state` could reach an entry whose store
file had been deleted. **That reasoning was sound on the machine holding the
store and inverted everywhere else.** `store_attachments` synthesizes a row only
where the files are; off that machine it synthesizes none, the entries are
absent from the run's listing, and `stale_state_entries` reported every locally
held paper as an attachment "Zotero no longer lists". `--prune-state` on a
laptop would have deleted them, and `.mirror/` is in the Syncthing tree, so the
pruned file goes back to the machine that was right.

The harm is the report rather than the data: the prune touches `state.json`
only and panacea would re-extract what it dropped. But a confident count of
records the account has supposedly lost is the sentence an operator acts on,
and at ten thousand locally held papers it is not a small number.

**The distinguishing fact is whether this machine COULD have spoken, not
whether it did.** `stale_state_entries` takes `store_present` and abstains for
`store-` keys when there is no store, printing what it abstained from — a run
that skips a check has to say so, or the absence of a warning reads as the check
having passed. A present-but-empty store still prunes, since that is the real
"the files left" case. The gap that remains is a store on a volume that fails to
mount; the default store is on the home filesystem, and the function says what
would need to change.

**The test was the other half of the defect.** It passed an empty `files_by_doc`
to mean "the file left the store" — which is also precisely what a laptop
produces with the store untouched. One input, two causes, and the assertion held
under both, so it passed in the broken reading and discriminated nothing. It now
tests the two separately, and asserts that an ordinary Zotero orphan is still
caught from anywhere, since the account answers for those on every machine
equally.

Third time this shape has been written down here, and the second found by
`library`: **a decision about where data lives, armed by whether a directory
exists on the machine that happens to be running.** The others were
`get_pdf.py`'s cache fallback asking `not new.is_dir()` in 0.52.0, and the
`~/Sync/mendeley` path fallback before it.

### Generated boilerplate is not the paper — 0.54.0

Cameron, 2026-12-01: *"nothing should refer to mendeley anymore -- what is
going on with those extracts?"*

**What was going on is a property of the refresh that is otherwise entirely
good.** An attachment whose filehash has not changed is skipped before anything
is written, which is what makes a refresh over 2,780 records take seconds. The
cost, unnoticed until `library` grepped for it, is that the generated preamble
of `text/<key>.md` freezes at whatever version wrote it. 0.52.0 changed the
closing sentence; all 2,857 extracts still carried the old one, and no ordinary
refresh would ever have moved them. Not 2,857 references — one sentence, 2,857
times, plus a dead `mendeley_id:` field on the four oldest files.

**`--reassess` was the wrong tool and was recommended twice before anyone
looked hard.** It re-reads every attachment under current extraction rules,
which have changed a great deal since most of these were written — garbled-page
repair, page-repeated stamp detection, shift-encoding. It would have rewritten
BODIES to fix a sentence: hours of network, text that `findings/` quotes verify
against changed underneath them, and page maps invalidated for real. The right
tool reads no PDFs and touches no network.

**The repair exposed a promise `extract_sha` had never kept.** Its docstring
says it hashes "the BODY and not the whole file", precisely so a front-matter
rewrite does not mark 1,048 page maps stale. It split on `---` and kept
everything after the front matter — which includes the heading and the closing
sentence. So the exemption stopped one line short of the thing most likely to
change, and correcting the frozen copies would have marked all 2,697
`citations/` files stale: a false alarm at scale, in the report whose whole job
is to catch real drift. `split_generated` now draws the line where
`text_document` draws it.

**Its fallback was chosen on reasoning, because no evidence could reach it.**
For a file with no closing line, returning "the whole file is body" was the
first instinct and would have silently withdrawn the *front-matter* exemption
from exactly those files. It degrades to the pre-0.54.0 split byte for byte
instead, which cannot hide anything the older rule did not already hide. No
extract in the live library takes that path, which is why a test does.

**What makes an automated edit over 2,857 irreplaceable files defensible is
the per-file proof, not the pattern.** Each rewrite must return a
byte-identical body and preserve its line endings, or it is refused and
reported. That check earned itself immediately: `Piepenbrink2009Methods-2` is
CRLF throughout and the only one, so a rewrite in text mode would have
re-terminated all 1,040 of its lines to correct one sentence. It is also the
only file still carrying the 2025 wording (`*Extracted text. Cite as ...`), has
no `ocr:` key, and carries `mendeley_id:` — the oldest surviving extract, and a
four-way outlier that a sample of one would have missed in every direction.

**The restamp carries the sharper guard.** A `citations/` file whose stored
hash had ALREADY drifted is drifting for a reason this migration did not cause,
and restamping it would erase the one signal the stamp exists to carry. Those
are measured under the old definition against the original text, before
anything is touched, and left stale. Two of 2,697 were — `Kidd2002Angiogenesis`
and `Sine1979Functional` — found by the guard on live data rather than by a
test. Fixing a cosmetic staleness while hiding a real one would have been worse
than doing nothing.

**Three mentions survive permanently and are content, not residue.**
`Freed1998Hiv` cites a person whose surname contains the string;
`Huang2022Effect`'s data-availability statement names a live data repository
with a working DOI; and `Themendeleysupportteam2011Getting` is that product's
own getting-started guide, filed as a paper, with a citation key that is a
contract. A substitution narrow enough to be safe — the whole sentence, not the
name — puts all three structurally out of reach, since the body is concatenated
back unexamined. **Content is never rewritten to make a grep come back clean.**

Verified before release on a copy of the live mirror rather than on fixtures:
2,857 files, 0 bodies changed, 0 line endings changed, 2,695 stamps updated and
2 correctly left stale.

### The sweep ran, and the migration deleted itself — 0.55.0

2026-12-01, same day as 0.54.0. Cameron: *"run footer sweep"*.

**It ran against the live mirror and it did what it claimed.** 2,857 extracts
rewritten, 0 refused, 2,695 stamps updated, 2 left stale on purpose. Verified
against a copy taken immediately beforehand: **0 bodies changed, 0 line endings
changed**, 0 extracts left carrying the retired name in boilerplate, 0 dead
`mendeley_id:` fields. `library` then verified it independently and separately
from my numbers — `Piepenbrink2009Methods-2` intact at 382 CRLF lines with CR
count equal to LF count, `finding.py --replay` reporting nothing live, and
`citemap --stale` clean. The 16 quote drifts it found are the known pre-0.50.0
ligature and dash condition and none were caused by the sweep.

**Then `library` ran it a second time, which nobody would do except to check,
and it lied.** With the sweep already done it reported all 2,697 `citations/`
files as *"ALREADY stale before this run and are not restamped"* — a sentence
engineered to stop the reader, attached to a library in which every stamp was
correct. The cause is the guard outliving its premise: pass 2 compares the
stored stamp against `legacy_extract_sha()` of the current text, and after the
sweep the stored stamp is a **new**-definition hash while the text is swept
text, so the comparison can never match again. The guard was right on the first
pass and structurally wrong on every pass after it.

That is this repo's standing failure shape — a message asserting a cause its
test did not check — and it appeared **inside the script written to prevent a
false-staleness alarm**. The lesson is narrower than the shape, though:
**a migration is at its most dangerous once it has succeeded.** Its guards are
still armed and their premises have quietly stopped being true, and the only
run that exposes that is the redundant one.

**So it was deleted rather than fixed**, which is what its own docstring said to
do when every extract had been rewritten once — and its final dry run said so
itself: `0 to rewrite, 2857 already current`. Fixing pass 2 would have bought a
correct report for a script with no remaining work and two substitution patterns
that now match nothing. `git show v0.54.1:reheader.py` has it if another sweep
is ever wanted. What stays is the part that was never migration-specific:
`split_generated`, now load-bearing for `citemap.extract_sha` and tested on both
closing forms, CRLF, and the no-closing-line fallback.

Same ending as the `~/Sync/mendeley` path fallback and the credential-directory
migration before it: **a deletion, not a permanent accommodation.** Third time
that pattern has closed cleanly in this file, and the first where the thing being
deleted had started misreporting before anyone got round to it.

### Three defects from a week of filing — 0.56.0

`library` filed four against 0.55.0 on 2026-12-16, with reproductions, after a
week in which nothing was blocked: 4 papers and 2 supplements filed cleanly,
and the only wrong document served was caught by this tool's own page-count
guard. Three were real and are fixed; the fourth was not ours.

**`get_pdf.py` served a document it knew was wrong.** `Kim2018Insight-2`
returned the 9-page main article instead of the 6-page supplement, because the
`/files?document_id=` order disagrees with the refresh's numbering.
`choose_attachment`'s docstring had promised to prefer the attachment whose
page count matched the extract; its body had never done so. `pages_match_elsewhere`
now downloads the other candidates after a positional miss and serves the one
that fits, reading page counts from bytes so a wrong document never reaches the
cache under the right name. Where none matches, the guess is still served with
the warning. The reasoning is in `CLAUDE.md` under "A docstring that promises
the check it does not make".

**`zotero_inbox.py` could not archive across a filesystem.** `Path.replace` is
`os.replace`; the normal path for an agent-fetched paper is a scratch directory
on tmpfs, so six runs reported `[Errno 18]` after an upload that had already
succeeded. `shutil.move` now falls back to copy+unlink.

**An eLife download name was judged to disagree with its own DOI.**
`elife-83241-v2.pdf` against `10.7554/eLife.83241` — the same word and the same
article number, missed because the normalizer strips hyphens and keeps dots.
Handled opposite to Elsevier's PII: eLife's name carries the article number, so
it is **checked** against the DOI rather than excused, and a conflict with a
different eLife DOI still refuses.

**The fourth was ruled out rather than argued about.** A bare-UUID `.tmp` in
`inbox/`, byte-identical to a PDF beside it. Nothing here writes one: both
`.tmp` writers in this repo (`mirror.save_json`, `whatbreaks`) derive the
temporary name from the destination, so neither can produce a bare UUID, and
neither writes into `inbox/`.

Worth recording about the tests rather than the fixes. The cross-device test
patched `os.rename` only at first, which the **old** line would have passed —
`Path.replace` calls `os.replace`, so on a one-filesystem machine the defect
would have sailed through a test written to catch it. All three were then run
against reverted source to confirm each fails there: a regression test nobody
has watched fail is a claim, not a test.

### Silent deletion, unreachable SIs, and a repair that could not fire — 0.57.0

Three from `library` on 2026-12-17, each with reproductions and both-direction
fixtures. Two were found by them; the third was found while fixing the second
and is a defect 0.56.0 introduced.

**Greek letters were being deleted in silence.** Cadmus-typeset journals embed
a Symbol font whose character map lands outside Greek; PyMuPDF returns a raw
control code and `strip_control` removed it, so `Bellais2006Aslfm` read
"ligated the -carboxylate of D-Asp to the -amino group" — grammatical,
quotable, `ocr: false`, with the answer deleted. A page carrying a control
character is now re-read with pdftotext and remapped. Keyed on pdftotext's
output rather than the raw code, because the raw code is font-specific: `\x01`
is a space, a degree sign, U+2423 and U+00DF in different files, and the table
the report proposed would have turned degree signs into alphas. Four letters
are mapped, each corroborated by the word that follows it across every
affected PDF; four other codepoints occur and are deliberately left alone.

**No supporting information was reachable.** `get_pdf.py <key>-2` returned the
bytes of `<key>` for every suffixed key, because `choose_attachment` picked by
position in a listing whose order nothing promises. The extract has recorded
`attachment:` since 2026-10-03; it is now read. 2,872 of 2,876 carry one.

**And 0.56.0's page-count repair could not fire on the records that needed
it.** It compared marker count against real page count with `==`, and a page
with no text layer yields no marker — so on the 37 extracts where those
disagree, all of them supporting information, the right attachment could never
match and a wrong one that equalled the marker count would have been preferred.
`library` reported this as a cosmetic wrinkle in a warning's wording (136
against a front matter 137). It was the load-bearing half.

**`symbols:` is the first front-matter field written only on bad news.**
Cameron chose that over a line on every extract: an always-present `symbols:
ok` would assert a check that never ran on the 2,876 files nobody has re-read.
Absent means NOT ASSESSED. Note that this is the opposite default from `pdf:`,
and deliberately — there, absent-means-`zotero` fails toward "try the network";
here, absent-meaning-clean would fail toward "this extract is verified".

No re-extraction was run. Affected extracts are repaired whenever a refresh
next reads them, which is Cameron's call and a separate decision.

### A character that is present and lying, and a file that stops existing — 0.58.0

Two unrelated reports from `library` on 2026-12-18, one afternoon's filing.

**The mirror image of 0.57.0's deleted Greek, and worse.** Some publishers
store a Symbol font's glyph slots as the Latin characters that share them, so
ΔG_app = −RT ln K_app extracts as `DGapp ¼ 2RTlnKapp` — a coefficient of two,
in grammatical English, under `ocr: false`, with nothing missing. The
garbled-layer detector cannot see this class by construction: pdftotext returns
byte-identical output, because the mangling is in the PDF rather than in any
extractor, and two routes agreeing is not verification.

Nothing is repaired. The table is font-specific — `Þ` is a close bracket in
`Hessa2005Recognition` and `≠` in `Aharoni1997Detection`, and `¼` is a real
one-quarter in `Bailey1967Crystal` — and there is no second reader to arbitrate,
so a substitution would write a guess into the artifact that outlives the PDF.
A `symbol_font:` line and a banner carry the evidence instead, and send the
reader to the rendered page.

Two corrections to the report, both from measuring. Its proposed gate — "the
extract contains zero Greek" — had to be dropped: `Moreno2006Membranotropic`,
offered as a should-NOT-fire fixture on the strength of its 18 Greek
characters, is affected (`%ðPhospholipid mixingÞ ¼ Ft F0 100`); those alphas
are a lipid abbreviation list in a different font. And it is not a Nature
problem. The census it asked for: **559 of 2,920 extracts, 19%**, 16 of them
Nature and the rest Biophysical Journal, Polymer, PNAS, J. Chem. Phys. and
three dozen more. None carries the line yet — `harvest_attachments` skips an
unchanged attachment, so no ordinary refresh will write it. The list is in
`offprint-symbol-font-census-20261218.tsv`; repairing them is a whole-library
run and Cameron's call.

**And a file that disappears mid-run took the run with it.** `inbox/` is
replicated, a deletion from a laptop landed between the directory listing and
the read, and an unhandled `FileNotFoundError` discarded 8 correct
identifications and the plan they belonged in. One guard now wraps the whole
loop iteration — the file is read five times across one, twice after a record
may already exist — raising a private `Vanished` rather than catching `OSError`
at the loop, because `requests`' exceptions inherit from `OSError` and a
network failure reported as a vanished file is a comfortable lie.

### The flag reaches the files that needed it — 0.59.0

Cameron approved the sweep on 2026-12-18. `symbolsweep.py` writes
`symbol_font:` and its banner into the 559 extracts that predate 0.58.0, which
no refresh would ever revisit: `harvest_attachments` skips an attachment whose
filehash has not changed, the same freeze that left 2,857 extracts naming a
retired backend.

**The cost he approved was overstated and the real one is zero.** It was
priced at 23 stale `citations/` files; `extract_sha` hashes the body and this
rewrites only the generated preamble, so no page map moves and no `findings/`
quote shifts. Checked per file at run time, and again afterwards against a
copy of the live tree: 559 changed, 0 bodies moved, 0 hashes moved.

Built dry-run-by-default at `library`'s request, and run by them against their
own library rather than from this clone — the tool is this session's, the
library is theirs. **It ran on 2026-12-18 and was deleted the same day**, the
way `reheader.py` was; `git show v0.59.1:symbolsweep.py` has it. `library`
verified it independently of the script's own checks — snapshot, then diff all
2,920 — and found 559 changed, every change an insert of three lines, zero
modifications, zero deletions, and `finding.py --replay` clean over 213
records.

It also shipped one false sentence, which `library` caught: the run printed
that the script *"is deleted now that it has run"*, which it never does. That
is not a sentence that went stale — it was false on its first run, in a line
saved into a log. Repaired to an instruction in 0.59.1 before the deletion, so
the recoverable copy does not carry it.

### The right characters in the wrong order — 0.60.0

`library` filed it on 2026-12-19: `text/WILK1996Glycoprotein.md` alternates
the two typeset columns line by line, welding *"measured in a single"* onto
*"mutations have clearly demonstrated"*, so not one sentence in the file can
be quoted. They found it because `finding.py` refused every quote taken off
the rendered page — the check doing its job on an input nobody designed it for.

**The gate that exists could not see it and no successor to it could.**
`page_is_garbled` and `shift_encoded` test characters; this page is 100%
letters, correctly spelled, properly spaced and the right length. The one
thing wrong with it is the order.

`page.get_text("text", sort=True)` was the suggested starting point and does
nothing: it sorts blocks, and PyMuPDF has already put both columns in one
block spanning the full page. **The fallback already wired in would have been
worse than nothing** — on `Jones1983Proton` page 4 it is pdftotext that
interleaves the columns and PyMuPDF that reads them correctly, so trusting
the second reader trades one paper's defect for another's.

So the repair is geometric and needs no second reader: the lines carry their
own boxes, a page is judged by how often two lines PRINTED side by side are
EMITTED one after the other, and a page that fails is re-cut at its own
gutter. Only prose-length lines are judged — tables and axis labels sit side
by side legitimately, and counting them put the false-positive rate at 40%
over 1,052 cached pages against zero with the filter. The threshold sits in a
measured gap: clean pages top out at 0.14, affected ones start at 0.25.

**14 of the 261 cached PDFs have a page over the gate, and nine of them are
papers `library`'s census could not see** — Cell, Structure, Neuron,
Molecular Cell, EMBO J, cached under DOI-shaped names rather than citekeys,
firing on nearly every page. They mapped all nine the same day, unambiguously,
and eight turn out to be one cluster: the Src/Abl/Hck and insulin-receptor
kinase structures, PDZ, fibronectin, AChBP. Ten bodies change and 251 of the 261 come out
byte-identical to 0.59.1. Both refusals fire on real pages: three title pages
have no gutter to cut at, and `Georjon1997Effects` page 9 fails the self-check
at 0.08 against a ceiling of 0.05. Those pages keep their text and get a
banner saying the sentences on them may be spliced.

Two things it does NOT do, both named rather than quietly left out.
`Georjon1997Molecular`, the sixth paper in the report, misplaces whole lines
without ever putting two columns side by side; the milder class in the same
report — a running head or a corresponding-author footnote spliced into a
sentence — is the same shape. Neither is fixed.

**And the first version of the counting was a false report.** Three Cell
Press papers announced eleven, nine and seven re-cut pages apiece whose
bodies had not moved a byte: the symbol-font path had overwritten every one
of those pages with pdftotext's reading afterwards. The run carries page
numbers now and drops a page when something later replaces it — the same rule
`symbolsweep.py` broke on its way out, caught this time by comparing against
0.59.1 over the whole cache rather than by a reader noticing.

**The cost lands in `findings/`, not in `citations/`.** Only 2 of the 14 carry
a `source: extract` reference list; 9 live findings records sit on 5 of the
papers, three of them written on `WILK1996Glycoprotein` the day the bug was
filed, as single-line fragments chosen because no real sentence was
quotable. Repairing the body will break those three on `--replay`, correctly,
and the repair for them is a retraction plus a fresh record.

**Nothing reaches the extracts already on disk.** `EXTRACT_RULES` goes to 4,
which marks them, and that is all: the flag is a function of the page's
geometry, so unlike `symbol_font:` it cannot be swept into existing files —
it needs the PDF, and the mirror holds 261 against 2,929 extracts.
Re-extraction is the only route, and it belongs to the library session.

### A repair with no check on itself — 0.61.0

`library` filed an undercount against `symbol_font:` on 2026-12-21 and the
undercount was real, but the file they filed it against had a larger problem.
`Pinto2019Structural` page 9 shipped *"a lipid composition analogous €gger et
al., 2006) revealed a 25 to that of the viral envelope (Bru tilted
orientation"* — two lines spliced out of order on a page **PyMuPDF had read
correctly**. The splice came from the symbol-font repair: a page holding any
control character is re-read with pdftotext and pdftotext's reading of the
whole page is adopted, and on that page it recovered nothing at all.

Measured over 864 such pages in 383 cached PDFs, **771 recover nothing and
every one of them comes back with its word sequence changed**. The repair had
no self-check, which is what `recut_columns` has and this does not: a repair
has to be better on the page in front of it, not on average.

The obvious gate — adopt only when a letter was recovered — is wrong, and the
measurement is what says so. A second population exists where the *encoding*
is broken rather than decorated: `Allington2001New` page 1 is 207 PyMuPDF
words against pdftotext's 582, because the page's spaces are control
characters, and no Greek is recovered there either. So the gate is a letter
recovered **or** `unmapped_share` over `SYMBOL_PAGE_UNREADABLE`, and the
threshold sits in an empty band — sound pages top out at 0.047, broken ones
start at 0.692.

Against 0.60.0 over all 383 cached PDFs: **246 byte-identical, 137 changed**,
median word similarity 0.935. The deciding evidence turned out not to be the
reading order: **24 of the 137 come out with fewer wrong glyphs and not one
with more**, because pdftotext's reading of these pages substitutes
look-alikes — `共Received 12 April 2005兲` for parentheses in
`10.1063_1.1979494`, `$04.00⫹0` for a plus in `Edwards2002Truncation`. The
old behavior traded a deletion the tool could count for a substitution it
could not. Four files gain re-cut column pages and none gains an unrepaired
one.

Three smaller things in the same release, each from one of `library`'s three
ranked asks:

- **The deletion is counted, not probed.** They asked for a heuristic to spot
  a vanished degree sign (`18° ± 5°` extracting as `18 ± 5 ,`, which quotes
  cleanly as a different quantity). None is needed: the run holds the
  characters when it deletes them. `symbols:` now reports an exact count and
  the extract carries a banner, which it never did. Pinto's reads `37
  character(s) dropped, unidentified by either reader`.
- **`symbol_font:`'s evidence says it is a floor.** Every route keys on a
  non-ASCII character, so an α arriving as `a` is invisible to all of them by
  construction. Pinto's whole line was `1 D-for-delta token(s)` over a file
  with eleven of them.
- **The intra-line span-reordering detector was measured and declined.** 433
  of 250,342 multi-span lines in the cache have an x inversion and not one is
  prose — they are subscripts, formulae and rotated margin text. It would also
  not have caught the case that prompted it.

Measured and NOT built: a fourth `symbol_font:` route on `€` standing for a
diacritic (`Kr€oger`, `Schr€odinger`). 94 of 2,929 extracts carry `€` next to
a letter and the precision looks near-perfect, but it is a different hazard
from the one the banner describes — it corrupts author names, which
`citemap.py`'s surname matching depends on — and adding a route changes what
a `symbolsweep`-style pass would write into files already on disk. That is
the library's call, not a side effect of this one.

`EXTRACT_RULES` goes to 5. As with 4, nothing reaches the extracts already on
disk: both halves need the PDF.

### An accent that became a character of its own — 0.62.0

0.61.0 measured this and declined it on two grounds; `library` accepted the
first and dissolved the second the same day. The hazard is a corrupted
author NAME, not an unquotable equation, so it needs its own wording — and
giving it its own key rather than a fourth `symbol_font:` route is exactly
what keeps the 559 extracts swept on 2026-12-18 internally consistent. An
objection to widening a flag was not an objection to the finding.

`accents:` fires on a diacritic emitted as a character beside its letter:
`Br€ugger`, `No€el`, `Schr€odinger`. **101 of 2,935 extracts fire and the 29
that hold a bare euro sign — real money, or set membership — correctly stay
silent**, because adjacency to a letter is the whole test. Both sides are
matched, since the glyph precedes its letter in `Br€ugger` and follows it in
`Ru€egg`; that same inconsistency is why nothing is substituted. Not
assessed for an OCR extract, where a stray `€` is a misread glyph.

What it costs when it is missed: `citemap.py` matches deposited references
to our citation keys by surname, so `Kr€oger` never matches Kröger, and a
grep of `text/` for the right spelling returns a confident zero.

**The larger class is measured and deliberately not built.** Ordinary
spacing accents do the same thing far more widely — diaeresis in 666
extracts (`Mu¨ller` ×375), acute in 554 (`Nose´` ×150, `Kale´`), ring in 360
(`A˚` ×5,103). Three things have to be settled first and none of them is the
tool's to settle: the grave and the macron are noise and must be excluded
(1,529 extracts, mostly quote marks and overbars); the circumflex and tilde
are genuinely ambiguous (`Gˆ` is a math hat, `Coˆte` is broken); and
**unlike every other member of this family it is REPAIRABLE** — `u` + `¨` →
`ü` is NFC composition, deterministic and reversible. So the real question
is whether to rewrite a quarter to a third of the mirror. Cameron's call.

**The cost quoted above for that rewrite was wrong.** It said the repair
would move every stored quote in `findings/`; measured, it is **1 of 285**
(`Scharf2015Broadly`) and zero ledger notes. 51 of 152 papers and 38 of 311
`source: extract` citations files sit on an affected extract, but that is
exposure rather than damage — the marks are in names and reference lists and
the quotes are body prose. A quantity used to argue against an action has to
be measured before it is used.

The argument for it is also stronger than the one given: the correct
spelling returns a confident PARTIAL, not nothing. An empty result provokes
a second search; a 55-hit result does not. Completeness is per name, not a
constant — measured on bodies, `Kalé` 27%, `Müller` 44%, `Nosé` 46%,
`Schrödinger` 66%.

The claim that the two sets never overlap was also this session's, and it
was a subset reported as the whole: true of `Nosé` and `Schrödinger`, false
for `Müller` (20 files) and `Kalé` (1). `library` caught it. Measuring where
the overlap sits makes the warning sharper rather than weaker — in the BODY
it is zero for all four, and those 21 files carry the correct spelling only
in the generated `authors:` front matter, which comes from Zotero. So a file
holding the right spelling is not thereby clean.

The companion claim — that a `grep -rl text/` hit can be on generated text —
was true and unquantified, which `library` then measured: **1 front-matter-
only hit in 3,088 across 14 real search terms, and zero for author
surnames**, so a subject grep is essentially safe and should not be
distrusted wholesale. It is NOT safe in two places neither of us had tested:
a journal's full name (`Proceedings of the National Academy` 202 of 235,
`Journal of Chemical Physics` 115 of 187, because `source:` spells the venue
out while the paper prints the abbreviation) and any word the generated
banners use (`page markers` 2,935 of 2,935, `Symbol font` 561). That last
tier grows every time a banner is added here, and three were added in three
days.

One figure in that set was published wrong — J. Mol. Biol. as 56 of 76, from
a case-insensitive probe; it is 21 of 39. Case folding can only add matches,
so everything that probe produced is an upper bound, and `library` caught
two of its numbers in consecutive messages. A probe behind a published count
has to run in the mode the real search uses.

Whatever runs must write a manifest of what it changed and be verified by a
body diff against a snapshot, not by grepping its own flag.

### Ligatures: half the library is invisible to a plain grep — found, not built

`library` found it on 2026-12-21 against a publisher's full-text XML.
`ﬁ` appears in 1,460 of 2,936 extracts (117,542 occurrences), `ﬂ` in 1,373,
so `grep refined` returns zero on a file reading `reﬁned`. Unlike the accent
class this corrupts ordinary vocabulary rather than names: plain-form search
completeness is `influence` 51%, `significant` 54%, `specific` 57%.

It also broke the measurement two entries up, in the direction that invented
the hazard: their `pressure profile` probe saw 11 files where either
spelling sees 29, and the single front-matter-only hit it reported was an
artifact of the gap. The tier-1 row is **0 of 2,229** and that is its third
version — this session's case-insensitivity inflated the denominator,
`library`'s ligature-blindness invented the numerator.

**NFKC is NOT the mechanism, though it was proposed as one.** Measured: it
expands `Mu¨ller` to `Mu ̈ller`, inserting a space rather than recomposing;
it turns `¼` into `1⁄4` and so erases `symbol_font_suspect`'s look-alike
evidence on 544 extracts; and it expands the four-or-more `ﬃ` run that flag
reports as a square-root vinculum. Since the flag is a pure function of the
body, a later sweep would recompute it clean — a repair erasing the warning
about itself.

Anything built here expands U+FB00–FB04 by an explicit table, leaves
`¼ þ ð Þ` alone, skips `ﬃ` runs, and recomputes `symbol_font_suspect` before
and after, refusing if it moved. Until then it is a search discipline:
search both forms. Flagging 1,460 extracts would be the minted-key alarm.

`library` then named the hole in that list: which letter a mark attaches to
is chosen, not derived. Measured, the obvious derivation fails — `ḧ`, `ẍ`
and `ĺ` all exist, so both sides compose in 17.3% of diaeresis cases and
50.3% of acute ones. Preferring the vowel resolves 83–89% of those, and the
residue fails two ways: 265 occurrences in 119 extracts are vowel-vowel
(`Birkha¨user`, `Kra¨usslich`, `Europe´en`), and 18 in 6 extracts are
consonant-consonant. The canonical case is the latter — `Doman´ski` in
`Knight2015Memgen`, since Polish has both `ń` and `ś`, so the ambiguity is
linguistic rather than an accident of Unicode. Four of those 6 are not
accents at all (`x=(m´n)` a prime, `protein´s` an apostrophe, `Mx¨x` a
second derivative), and repairing there would be destructive rather than
merely useless — `protein´s` becomes `proteinś`. So consonant-flanked
refusal has to survive any future fix for the Polish case: the bucket is
mostly not names.
**At file level: 881 of 1,006 affected extracts fully resolvable, 125 (12%)
not.** So the shape is repair the 881 and refuse the 125 whole, never
half-repair a file — and the refused set is NAMED, not counted, which
`library` had to ask for even though this repo already has that rule
written down for minted keys. The refusals are also not neutrally
distributed: 8.8% of them carry a findings record against 4.5% of the
resolvable set, because the residue is European surnames and the HIV and
membrane literature is dense with them. `Kra¨usslich` is stuck in 17
extracts, reaching `WILK1996Glycoprotein` and `Caillat2021Structure`. The ring is the clean member (0% ambiguous; its
"neither" cases are `37˚C` degree signs, refused without special-casing);
the tilde stays excluded (67.3% compose on neither side, being maths).

### Built and RUN: `recompose.py`, 0.64.1 — the ligature and accent repair

Cameron approved it 2026-12-21. Two operations in one sweep, never sharing a
call: U+FB00–FB04 expanded by explicit table, and spacing diaeresis/acute/ring
mapped to combining form and composed with NFC. Not NFKC, for the three
measured reasons in CLAUDE.md.

Dry run over the live library after `library`'s reassess: **1,730 changed,
1,206 already clean, 123 refused, 0 flag-moved, 171,594 edits.** It writes a
manifest of every file and offset, adds a `repaired:` front-matter line, and
names its refusals in its own output.

Still to happen, and not this session's to do: the run itself, against a
snapshot, verified by body diff rather than by grepping a flag. Expect
`finding.py --replay` to report 17 records and every `source: extract`
citations file over a changed extract to go stale.

### Built and RUN: Greek arriving as Hangul — 0.65.0

`library` found it 2026-12-21 and did the hard part — it is not a font
guess, it is an **astral-plane truncation**. Something dropped the 0x10000
bit from Mathematical Alphanumeric Symbols, which lands them squarely in
Hangul syllables. Verified here independently: `U+D70E + 0x10000 = U+1D70E
MATHEMATICAL ITALIC SMALL SIGMA`, and **100% of group A decodes**, 493
occurrences in 7 files. So the repair needs no refusal logic, which makes
it unlike every other character repair in this repo.

Two disjoint groups, zero shared files, which is what makes the split
safe:

- **Group A, 493 occurrences in 7 files, real content.** `Fan2021Molecular`
  reads "of order 10 [mu] m in size", so **10 μm prints as 10 m** — six
  orders of magnitude, silently, in grammatical text. The others are
  `Lequieu2019Cpn`, `Liu2024Gmxpolymer`, `Masuduzzaman2021Effects`,
  `Santossilva2019Asphaltene`, `Sridhar2019Yield`, `Wei2026Multiscale`.
- **Group B, ~378 occurrences in 6 files, a RULED BORDER** in CJK-typeset
  journals. It does not decode, carries no information, and must be left
  alone.

**The decode is not the whole repair, and stopping there would look
fixed.** `𝜎` (U+1D70E) is exactly as invisible to `grep σ` as `휎` is — the
mathematical alphanumerics are no more findable than the Hangul. So the
target is plain Greek: decode `+0x10000`, then fold that one character to
U+03C3. That is NFKC applied to a single known codepoint, which is a very
different thing from the library-wide NFKC this repo refused, and it lands
where every other extract in the mirror already is.

Cameron approved it separately. Shipped in 0.65.0 as a third operation in
`recompose.py` rather than a fourth script: same manifest, same minted
report, same before/after flag guard, and the other two operations are
idempotent so a re-run does only the Greek work. Group B is left and
counted quietly.

## Deliberately not doing

**Packaging (PyPI, conda-forge, console entry points).** The PEP 723 headers
mean `uv run --script` needs nothing installed, which is what makes this work on
a bare Windows laptop. A package would add a release process paid on every
change, for the benefit of users who do not exist yet.
*What would change it:* a second person needing to install it, or a machine in
the fleet that should run it without a clone.

**A pyproject.toml purely to deduplicate the ten dependency headers.** The test
suite now checks that every header matches what its script actually imports, and
fails on both a forgotten dependency and a spurious one. The duplication is
visible and verified rather than silent.

**Rewriting the test runner as pytest.** It is a bespoke runner, which is
unusual, but it is offline, dependency-light and prints a line per check. The
cost of converting is paid immediately and the benefit arrives with the first
outside contributor.
*What would change it:* an outside contributor.
