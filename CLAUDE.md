# Working on this repo

This is the tool, not the library. Everything here is hand-written source; the
mirror it produces — `library.bib`, `index.md`, `text/`, `annotations/` — lives
in a separate directory and is entirely generated. Read `README.md` first for what the tool
does; `docs/` holds the long-form documentation it points at, published to Read
the Docs, and is where prose about *using* the tool belongs.

**This file is about working on the tool. Using it is documented where its user
is:** `<out>/CLAUDE.md` in the mirrored library — the filing loop, how to read
an extract, what to quote and how to cite it. A session working in this repo
does not run the writing scripts against the live account and does not start a
refresh; those belong to the session that owns the library.

## The one structural rule

Scripts never locate data relative to themselves. `DEFAULT_OUT` in
`mirror.py` is an absolute path (`~/Sync/library`, which resolves on
Windows too), and every entry point takes `--out`. That is what lets the clone
sit anywhere while the library sits in a synced folder. Don't introduce a
`Path(__file__).parent / "text"` or a bare relative path — it will work in
testing and break for everyone whose clone is not inside their library.

`Path(__file__).parent` on `sys.path` is fine, and is how the four satellite
scripts import `mirror` as a module.

## The second structural rule: stored ids are namespaced, live ids are not

Ids that **persist** — the keys of `citekeys.json` and of `state.json`'s `files`
— are written `<backend>:<id>`. Ids that arrive in an **API response** and live
only for the run — `docs_by_id`, `files_by_doc`, `folder_docs` — are bare. That
asymmetry is deliberate: the stored maps have to survive a second backend, and
the in-memory ones are rebuilt every run and never meet one.

They meet in exactly one place, the lookup at the head of `harvest_attachments`,
and that is where `qualify()` belongs. Getting it wrong there does not raise: the
guard beside it was written for the rare document with no citation key, and a
lookup that misses on *every* document takes that branch every time. On
2026-09-24 that skipped all 2,733 attachments and still wrote `**ok**`.

So: `keymap` and `state["files"]` are indexed through `qualify()`, always;
`local_id()` is how a raw id comes back out, and it returns `None` rather than a
wrong id for another backend's.

**The Zotero backend landed on 2026-10-02 and this is where it was handled.**
Every function that qualifies a stored id — `qualify`, `local_id`,
`assign_citekeys`, `write_bibtex`, `write_index`, `write_folders` and
`harvest_attachments` — takes a **required** `backend` parameter. It used to
default to a module constant, and on 2026-11-13 the default was removed
entirely: a run that namespaced one service's ids under another's name would
miss every existing entry and mint a brand-new citation key for every record,
over keys already cited in manuscripts, silently, and indistinguishably from a
first run. **A parameter that must be named cannot be defaulted wrongly**, and
that is a stronger guarantee than any amount of threading it carefully.
`test_mirror.py` asserts both halves: the right backend keeps the existing key,
and naming the wrong one produces a second.

**`qualify_map` is deliberately NOT given the backend.** It migrates *bare* ids,
and a bare id means `LEGACY_BACKEND`'s by definition, whatever run reads the file. A
test covers that too, because it looks exactly like an omission.

Since 2026-09-30 `citekeys.json` holds both halves — 2,739 legacy `<backend>:<id>` and
2,739 `zotero:<key>` entries pointing at the same 2,739 citation keys. Two things
follow. `taken` in `assign_citekeys` is built from **values** and is deliberately
namespace-blind, so a key spoken for by either half is spoken for; don't "fix"
that by filtering to one backend, or a Zotero record will be handed a key a
the other half already owns. And the map is append-only — nothing in the tool
removes an entry — so a key cited in a manuscript keeps resolving after its
record is deleted. The consequence for anyone pruning by hand is in
`docs/reference.md`: both halves or neither, because dropping one leaves the key
reserved and the surviving line pointing at nothing in `library.bib`.

**A dependency belongs to whoever reaches it, and there are two ways to reach
one.** A module-level `import pymupdf` in a module you import is *yours* —
`identify.py`'s `import pymupdf` is at column 0, so importing one function from it costs the whole
dependency whatever that function touches. A lazy import inside a function is
the *caller's*, which no import graph can show. `test_mirror.py` checks both by
reading the graph and recursing, after getting this wrong three times in one
day: by missing the lazy case, by then assuming `inbox` was lazy when it is
not, and by replacing a correct broad rule with a hand-maintained list that went
stale within the hour.

Two habits that came out of the same failure, and are cheaper than the debugging:

- **Searching for one access pattern is not searching for the accesses.** Every
  `keymap[...]` was fixed and every `keymap.get(...)` was missed. Grep the name,
  not a spelling of it.
- **A pass that does no work does not get to report success.** If attachments
  were listed and none were examined, `harvest_attachments` raises. Counting to
  zero is a result the tool must be able to tell apart from doing nothing.

## What lives where, and why

| where | what | why |
|---|---|---|
| the clone | all code | replaceable; `git pull` is the update mechanism **for other machines** |
| `<out>/.mirror/` | `citekeys.json`, `state.json`, `removed.tsv`, `pairings.tsv`, `inbox-plan.json`, `mirror.log` | travels with the library, so every machine agrees what a citation key means and nobody re-extracts 2500 PDFs |
| `~/.config/offprint` (`%LOCALAPPDATA%` on Windows) | the Zotero API key | per-machine on purpose: a public repo and a synced library both stay free of credentials |
| `~/.cache/offprint/pdf` | fetched PDFs | outside the library so grabbing one doesn't sync it everywhere. The directory named for the retired backend is still read while anything is in it: 536 MB across 251 files is, and a hard switch would re-download in silence rather than erroring |
| `~/.local/share/offprint/pdf` (`OFFPRINT_PDF_STORE`, `%LOCALAPPDATA%` on Windows) | PDFs kept off Zotero on purpose | **an archive, not a cache** — for a digested-but-unpromoted paper this is the only copy anywhere. Per-machine and deliberately outside the synced tree, which is what keeps ten thousand PDFs off the laptops |

Moving any of those three out of its column breaks something real. The state
directory in particular is load-bearing. It used to carry a migration out of the
credential directory, where `citekeys.json` and `state.json` lived before
2026-09-24; that was removed on 2026-11-13, because `.mirror/` travels inside
the synced folder itself, so any machine that has the library at all has them.

## What other people's files depend on

Citation-key generation, the shape of `state.json`, the `<!-- p. N -->` markers
and the content of `text/<key>.md` are contracts, not implementation details:
other people's bibliographies and other sessions' answers are already built on
them. A change to any of them is announced to the library's owner and to the
session that owns the library *before* it ships, not after — the 2026-09-11 OCR
path and the 2026-09-16 garbled-text fix both altered extracts that already
existed.

Corollary, learned the hard way while this repo and its user were one session:
**a fix verified only against the case that prompted it is a check that cannot
fail.** Ask the library session for cases it picked.

Second corollary: **a change to the format of anything this tool writes bumps
`__version__` in the same commit.** The version exists so a reader can tell which
rules produced the file in front of them, and it can only do that if it moves
when the rules do. 2026-09-24 shipped a new `mirror-status.md` layout under an
unchanged `0.1.0`, which left two hours of output from before and after the
change indistinguishable by the one line put there to distinguish them. The
announcement rule above covers the library's *files*; this covers the tool's own
*output*, which nobody else was going to notice.

The rule reads as being about mirrored files, and on 2026-10-02 that reading was
too narrow. `zotero_attach.py` writes nothing into the mirror, so seven commits
went out under an unchanged version — and the library session, comparing one dry
run against another after two fixes, had to track which was which by quoting
commit hashes in a message. Those run logs are kept; they are the record of 2,740
writes to a live library, and nothing in them said what produced them. **If a
run's output is saved, it is a file, whatever it is printed on.** So a script
that writes to someone's account prints `__version__` in its header and takes
`--version`, and a change to what it does bumps it.

Third: announce a contract change **before the working tree carries it, not
before the push**. The clone is what the systemd timer runs, so a saved file is
already live — there is no staging step between editing and shipping, and the
next `:07` is the deadline.

**The same is true of the library session, and it is easier to forget.** There is
one clone on this machine, `~/Git/offprint`, and that session runs its scripts
from it by absolute path. So it never pulls, there is no version boundary between
an edit here and a run there, and a run started a second after a save is on the
new code with nobody having done anything. Telling it to "pull before you run" is
worse than useless: it is a no-op dressed as a safety step, and this session said
it repeatedly on 2026-10-02 before Cameron pointed out that the clone is local.
The row above is about the Windows laptops, which do pull and which is why the
sentence reads that way.

**So check whether anything is running before you edit, not after.** Every
entry point here carries `# /// script` and is invoked as a fresh process, one
per use, which means each invocation compiles whatever is on disk at that
instant. Read-once offers nothing: that protects a long sweep holding a module
it imported hours ago, and this repo has no such thing. On 2026-10-15 four
versions of `citemap.py` shipped while `library` was running it, and the
process table was looked at exactly once — because Cameron asked what was
running, not as a check. The check is one `ps` and it costs nothing:

    ps -u "$USER" -o pid,etime,args | grep -v grep | grep offprint

**And that check has no shelf life, which is not obvious from the fact that
it is prescribed.** On 2026-12-21 this session ran it, saw `library`'s
`--reassess` in flight, and several tool calls later quoted the pid as a
live reason not to touch the tree. The run had exited in between.
`library` checked and said so. A `ps` result is a statement about the
instant it was taken, so quoting one at message-writing time is a claim
about the past dressed as a fact about the present — the check must be
adjacent to the EDIT, not to the sentence describing it.

**The conclusion was right while the evidence was stale, and that is the
dangerous arrangement rather than a mitigating one.** Not editing the tree
was correct, and the next run started minutes later, so nothing
contradicted the stale pid and nothing would have. Same shape as the
`no-text` message asserting a scan: following the advice works, so the
wrong reason survives to be relied on. Re-run the check; never cite the
last one.

What made the 2026-10-13 case harmless was not structure. `finding.py` sat
uncommitted for somewhere up to 158 hours, and **zero** findings files were
written in that window — nobody ran it. Contingent, not structural, and the
next window may not be.

What follows is that **the version a run prints is the only record of which code
it used** — not a convenience for labeling logs. And that a long run is on the
code as it stood when Python read the file, so editing during one is safe for
that run and silently changes the next. The 09-24 namespacing was announced with 45 minutes
to spare and the library session found a consumer of `citekeys.json` that the
repo could not see: a procedure in its own notes that would have started
handing the backend a namespaced id and getting a 404, months later, with nothing
left to connect the two.

## Entry points

`mirror.py` is the module everything else imports, and `zotero_source.py
--refresh` is the refresh that drives it.
`get_pdf.py`, `refs.py`,
`finding.py`, `pdbrefs.py`, `pdbxref.py`, `doixref.py`, `citemap.py`,
`zotero_source.py`, `zotero_attach.py`, `zotero_edit.py`, `zotero_inbox.py`,
`zotero_push.py`, `zotero_delete.py`, `recompose.py`, `respace.py`,
`reletter.py` and `whatbreaks.py` are separate CLIs that reuse its generators and `DEFAULT_OUT`.
**`unweld.py` was the third migration of this kind and ended the same way.**
It put the page-1 marker back on its own line in the 1,743 extracts
`recompose.py` had welded it onto, on 2026-12-22, and was deleted the same
day; `git show v0.69.0:unweld.py` has it if it is ever needed again. It
should not be: the cause is fixed in `rewrite_extract`, so nothing can weld
a marker in the first place. What survives in the tree is the part that was
never migration-specific, `rewrite_extract` itself, and its tests.
**`reheader.py` existed for one afternoon and is deliberately gone.** It swept
the 2,857 extracts whose generated preamble had frozen under a retired
backend's name, on 2026-12-01, and was deleted the same day under its own
stated end condition: a migration that outlives its migration becomes an
accommodation nobody can safely remove. `git show v0.54.1:reheader.py` has it
if another boilerplate sweep is ever needed; what survives in the tree is the
part that was never migration-specific, `split_generated`, now load-bearing for
`citemap.extract_sha`.

**It also earned its deletion on the way out.** Run a second time, after its
own sweep, it reported all 2,697 `citations/` files as "ALREADY stale and not
restamped" — because its guard compared the stored stamp, by then written under
the new definition, against the *old* definition of the swept text. The stamps
were correct and the report was alarming, which is this file's standing failure
shape appearing inside the very script written to prevent a false-staleness
alarm. `library` found it on the second pass, which is a pass nobody would run
except to check. **A migration is at its most dangerous once it has succeeded**,
because its guards are still armed and their premises are no longer true.

**`symbolsweep.py` was the second migration of this kind and ended the same
way.** It wrote `symbol_font:` and its banner into the 559 extracts that
predate 0.58.0 — which no refresh would ever revisit — on 2026-12-18, and was
deleted the same day; `git show v0.59.1:symbolsweep.py` has it if another
preamble sweep is ever needed. `library` verified it independently of its own
hash check, by snapshotting `text/` and diffing all 2,920 afterwards: 559
changed, every change an insert, three lines each, zero modifications and zero
deletions, and `finding.py --replay` over 213 records found nothing moved.
What survives in the tree is the part that was never migration-specific —
`symbol_font_suspect` and `symbol_font_banner` — plus one test, because the
trap below is waiting for the next sweep too.

Three things in it were there because the paragraph above
taught them. Its second run is the dangerous one, so an already-flagged
extract is a *separate counted category* and the run says in so many words
that finding 559 of them is what a second pass looks like and not a failure.
The `ocr: true` exclusion — 96 extracts, documented and deliberate — is
reported in the same quiet channel rather than beside the refusals that need
a person, which is the `zotero_inbox` leftover line's mistake. And the verdict
is recomputed from the BODY, never the whole file: the banner quotes the
characters it is about, so a detector pointed at the raw file reads its own
warning as evidence and inflates the count on every pass. A test asserts that
the two differ.

Two things it got wrong, and only one of them was caught before it shipped. A
file with no closing line was discovered late and refused with *"the closing
line moved between two reads of this file"* — a race that had not happened; a
test caught that and the check moved up front.

**The other reached the operator.** Its closing line read *"This script is a
migration and is deleted now that it has run."* It does not delete itself and
cannot: the operator runs it against a library, and the source lives in a
clone that is somebody else's to change. `library` read that line with the
file still on disk and said so. This is not the standing-sentence family —
those sentences were true when written and a new kind of file made them false.
This one was **false the first time it ran**, in a line saved into a run log,
which is the `choose_attachment` docstring exactly: a promise written where a
reader looks to find out whether to trust what just happened. The general
rule, since it keeps arriving by new doors: **a run may report what it did and
may instruct, but it must never narrate an action it does not perform.** It
was repaired to an instruction in 0.59.1 and only then deleted, so the copy
`git show` recovers is the honest one.

`identify.py`, `fromdoi.py` and `zotero.py` are modules, not CLIs: the two
halves of filing a paper, and the read-only Zotero client. `finding.py --replay` re-checks every record in `findings/` against its extract
and writes nothing. `finding.py`, `pdbrefs.py` and `whatbreaks.py`
touch neither the backend nor the network; `pdbxref.py` queries RCSB and
`doixref.py` queries Crossref, both public and unauthenticated, and neither
writes anything — `doixref.py` caches to `~/.cache/offprint/` precisely so that
a read-only audit never touches the library.

The `.bat`, `.sh`, and `.vbs` launchers are thin — keep `run_mirror.sh` and
`run_mirror.bat` in step when either changes. Neither scheduled entry point may ever
prompt or pause: `refresh_quiet.bat` is what a Windows scheduled task runs
(`install_schedule.bat` sets it up), and `run_mirror.sh` is what a systemd user
timer runs on Linux. Which one owns the hourly refresh is a per-machine fact that
has changed before, so check it rather than assuming it.

## Direction of travel

**Zotero is the remote.** A previous backend was retired on 2026-10-02 and its
code — the OAuth client, its refresh, and its three writers — was deleted on
2026-11-13, along with every mention of its name that was not a fact about files
already on disk. Three such facts remain and are listed at the end of this
section.

The refresh is strictly one-way: Zotero to disk. A bad run can lose mirrored
files but cannot touch the library. Five scripts break that on purpose, and all
five are `zotero_*`: `zotero_inbox.py` attaches a file and can create the record
under it, `zotero_push.py` creates a record, `zotero_edit.py` PATCHes fields on
one that exists, `zotero_attach.py` uploads the archive, and
`zotero_delete.py` removes a record. **All five act on someone's real library,
and this session is not the one that runs them.**

### A record is not a copy, and from 0.53.0 they come apart

Cameron, 2026-12-01: *"I'm really just concerned with running out of space on
zotero. I can't put 10,000 pdfs there."* So a digested paper now gets a Zotero
**record** — which is what says "I found this at least once" — while its PDF
stays on the machine that filed it, until somebody decides that paper is worth
promoting. `zotero_inbox.py --local` is the filing path and nothing else about
filing changed.

**Scope is new papers only.** The 2,739 attachments already in Zotero stay
exactly where they are; nothing evacuates them and nothing deletes them. If that
ever changes it is a separate decision with a separate announcement, and
`harvest_attachments`'s `mode == "keep"` plus `--backfill` is the machinery that
would do the pulling.

**The store is an archive and must never become a cache.** `~/.cache` is the
wrong column of the table above by definition: everything that writes there has
promised it can regenerate what it wrote, and nothing can regenerate a paywalled
PDF. This repo already runs the small version of that mistake —
`~/.cache/mendeley-mirror/pdf`, 536 MB that cannot be fetched again — and
`get_pdf.py`'s fallback exists to end it, not to be scaled up forty times.

**The local rows are SYNTHESIZED into the one extraction pipeline, not given
their own.** `store_attachments` builds rows shaped like the account's and
`zotero_source.py` merges them into `files` before anything downstream. That was
the whole design decision: a separate local pass would have meant a second copy
of the no-text guard, the OCR preservation, the garble repair and the
stale-rules check — the four things in `harvest_attachments` that are each there
because each was once got wrong. Merging early also means the ordering pass,
`write_index` and `stale_state_entries` need no local special case.

**A `store-` state entry is only judgeable on the machine holding the store,
and 0.53.0 shipped without that.** `store_attachments` synthesizes a row only
where the files are, so on every other machine the entries are absent from the
run's listing and `stale_state_entries` called all of them stale — a laptop
refresh reporting every locally held paper as one "Zotero no longer lists",
`--prune-state` there deleting them, and `.mirror/` syncing the result back to
the machine that was right. It takes `store_present` now and **abstains** when
there is no store, saying what it abstained from rather than staying quiet. A
present-but-empty store still prunes: that is the real "the files left" case.

**`store_present` is required and has no default**, which is 0.52.0's rule
applied to a parameter written after it. The useful default would be `True` —
the pruning direction — so a caller who omitted it would rebuild this defect in
silence with one call site standing between the library and a laptop deleting
state for every locally held paper. A test asserts the omission raises.

Same shape as the `get_pdf.py` cache fallback — *a decision about where data
lives, armed by whether a directory exists on the machine that happens to be
running* — and `library` caught both. The test was the other half of it: it
passed an empty `files_by_doc` to mean "the file left the store", which is also
exactly what a laptop produces with the store intact, so it passed under both
readings and discriminated neither.

**The id is `store-<record id>`, inside the `zotero:` namespace.** Two traps
avoided, both named by `library`. A `local:` namespace would have read as a
second backend when it is the same Zotero record with its bytes elsewhere — and,
worse, `stale_state_entries` filters on `local_id(k, backend)`, so a `local:`
entry would have been permanently unreachable by `--prune-state` and would
accumulate forever once its store file was deleted. Inside the namespace, a row
that stops being synthesized stops being listed, and the existing prune reaches
it the same day. `store-` rather than `local-` because `local_id()` already
means "the id local to this backend" and the two senses of the word sat one
letter apart.

**A key is still minted exactly once, by the refresh.** A paper digested since
the last refresh has no citation key, so it parks under its record id in
`<store>/.pending/` and `promote_pending` renames it when the refresh has named
it. Filing with a key already known skips that step. What the digest must never
do is invent the key — that is the second authority `zotero_push.py` refuses to
become, and the pending directory exists precisely so it does not have to.

**The extract's closing line is now conditional, because it is an instruction.**
It tells the reader to check the rendered page before quoting an equation or a
table. For a `pdf: local` paper that is executable on one machine and not on the
others, and a sentence printed into a file that travels has to be true wherever
the file lands. `library` asked for the `ocr: true` + `pdf: local` case by name:
their own rules make an OCR'd scan a finding aid and never a source, so on a
machine without the bytes the honest instruction is "you cannot verify this
here", not "verify before quoting". The two banners do not stack — printing both
would put a demand for a check directly above a statement that the check is
impossible, and a reader resolves that by trusting whichever they read first.
**This is the sixth entry in this file's standing-sentence family and the first
caught before it shipped rather than after.**

An extract with no `pdf:` line reads as `zotero`, which is what every one of the
2,857 written before the field existed actually is. The permissive default is
also the safe one: it fails toward "try the network", not toward "this paper has
no PDF".

### The retired backend's name, where it still survives

The expunge of 2026-11-13 was total in the code and the prose. What is left is
**data already written** — facts about files on disk rather than choices this
repo is still making. Do not "finish the job" on any of them without doing the
migration that goes with it.

**Three of the four are deliberate. The fourth was a miss**, found by `library`
on 2026-12-01, listed last, and closed the same day. The section used to say
three and to call all of them intentional, which made a gap read as a decision;
that is the error the fourth entry is really about, and it is kept after the
repair for that reason rather than for the repair.

- **`KNOWN_BACKENDS` and `LEGACY_BACKEND` in `mirror.py`.** `citekeys.json`
  holds 2,739 `mendeley:` entries and `state.json` 2,745, in Cameron's live
  library. `split_id` has to keep parsing them, and a bare id has to keep
  reading as the backend that wrote it. Dropping either makes those entries
  unreadable, and the citation keys behind them are in manuscripts.
- **`~/.cache/mendeley-mirror/pdf` in `get_pdf.py`.** 536 MB across 251 files,
  many behind paywalls that cannot simply be fetched again. `cache_dir()`
  prefers `~/.cache/offprint/pdf` and falls back to the old name **while
  anything is in it**. A hard switch would not error; it would find an empty
  cache and re-download in silence.

  **The test is where the files are, not whether the new directory exists.**
  The first version asked `not new.is_dir()`, and `--dest` takes an arbitrary
  path — one run pointed at the new name would have created it, flipped the
  fallback off permanently, and orphaned the lot. Reading the old directory
  instead means the flip happens when and only when it is emptied. `library`
  caught that, having first caught the directory itself: the announcement
  called `~/.config/mendeley-mirror` dead, which it is, and the *cache* is a
  different path holding real bytes.
- **The published docs URL in `README.md`**, and the systemd unit name
  `mendeley-mirror.service`. Neither is in this repo's gift: renaming a Read the
  Docs project breaks every link already pointing at it, and the unit was
  installed by hand in `~/.config/systemd/user/` and is `disabled` deliberately.

- **The footer in 2,857 extracts already on disk, and this one is NOT on
  purpose.** Every extract in the live library still reads *"check the PDF in
  Mendeley"*. `library` grepped it on 2026-12-01: 2857 of 2857, not a residue.
  0.52.0 changed the sentence `text_document` writes and this session said the
  files would catch up on the next refresh. **They will not, and the reason is
  in this repo's own code.** `harvest_attachments` skips an attachment whose
  extract exists and whose filehash is unchanged, and it `continue`s before the
  footer is written — so the sentence is frozen for every paper nobody re-reads,
  which is nearly all of them. No ordinary refresh will ever move it.

  **Closed on 2026-12-01 by `reheader.py`, and `--reassess` was the wrong
  tool.** That re-reads every attachment under current extraction rules, which
  have moved a great deal since most of these were written, so it would have
  rewritten BODIES to correct a sentence: hours of network, text that
  `findings/` quotes verify against changed underneath them, and page maps
  invalidated for real. `reheader.py` rewrote the generated preamble only,
  proved the body byte-identical per file, and touched no network at all. It
  ran once, was verified against a before-copy and independently by `library`,
  and was deleted the same day — see the entry-points section above.

  What remains, permanently, is three bodies that name the retired backend
  because the papers themselves do: a surname in `Freed1998Hiv`'s reference
  list, a live data-repository DOI in `Huang2022Effect`'s availability
  statement, and `Themendeleysupportteam2011Getting`, which is that product's
  own user manual filed as a paper. **Content is never rewritten to make a grep
  come back clean**, and a sweep that reported those three as remaining work
  would be the same error as a count that does not say what it is a count of.

Two of the first three end the same way the `~/Sync/mendeley` fallback did — as a
deletion once nothing is left on the old name, not as a permanent accommodation.
The fourth ends with a sweep or not at all.

`zotero_attach.py` is dry-run by default instead, because a per-file prompt
across 2,740 files is not a safeguard. It never creates an attachment item: where
Zotero has no `imported_file` child, it reports rather than inventing one, and
where a record's attachments cannot be paired unambiguously it uploads nothing
for that record. Both are the same rule — guessing writes a paper's PDF under
another paper's citation key, silently.

It also PATCHes each attachment's `filename` and `contentType` to match the
archived file. **That is the second thing in this repo that can destroy correct
metadata**, so it carries the same three properties `zotero_edit.py` does:
Zotero's PATCH is a partial merge so unnamed fields survive, only differing
fields are sent so a re-run writes nothing, and a content type is never invented
— bytes that are not a PDF keep the type the item declares. A 412 is a
concurrent edit: report it and leave the item alone. Never re-read and retry,
which would overwrite the edit that caused the conflict.

**`zotero_edit.py`'s dangerous field is `creators`.** Zotero's PATCH is a
top-level partial merge — unnamed fields survive — so sending a DOI cannot
disturb the ISSN beside it and no scalar needs protecting. The guarantee stops
one level down: `creators` is a list, and a PATCH replaces a list entire,
editors included. So the single most likely edit anyone makes, fixing an author
list, is the one that would silently drop an editor. An edit replaces only the
creator types it mentions and keeps the ones it does not. Don't "simplify" that
into assigning `creators` directly.

**Its edits file is not written in the mirror's vocabulary**, and that is the
mistake to expect, because `library.bib` and `index.md` are where someone reads
the record before deciding to fix it: `authors` is `creators`,
`first_name`/`last_name` are
`firstName`/`lastName`, and the identifiers are separate top-level fields. This
repo claimed otherwise on 2026-10-02 and the claim reached a peer about to run
`--yes`. The mirror's field names and person shape are both refused by name now,
with the translation in the error.

Its third property is new and belongs to this backend: **an unknown field name
is an error.** Zotero returns every field valid for an item's type including the
empty ones, so a name that is not already a key of `data` is a typo — and a typo
that reached Zotero would be ignored server-side, which is a silent no-op
wearing the clothes of a successful edit.

**`zotero_inbox.py` creates both kinds of Zotero item**, a child attachment
and — since 0.29.0 — the record under it when none exists. It reuses `inbox.py`'s
identification pipeline unchanged, which was always backend-agnostic; only the
create-and-upload half was the old backend's.

Separating the two creates was deliberate and was reversed deliberately, which
is worth reading before re-separating them. The separation guarded against a
second record for a paper already held — but the check behind it read
`library.bib`, which only knows what the last refresh saw, so a record pushed
an hour earlier was invisible to it anyway. The separation cost two full
refreshes per paper and closed nothing. `zotero_doi_index()` asks **Zotero**
before creating, which is what actually closes it and is what `inbox.py` always
has always had to do. Four refusals keep the create narrow: no record without a
DOI (a title match may attach, never mint — the metadata would be guesswork),
never bytes a record already holds (md5, checked before anything is created),
never a PDF with no readable text, never a guess at which record. `--no-create`
restores the old refusal.

**Record metadata goes through `from_doi`, not through the Crossref message the
script is already holding.** That looks like a wasted request and is not:
`from_doi` is where `csl_year()` lives, and a second creator of records doing
its own date handling is a second chance at filing an Advance Access paper
under its online year, which is how CHARMM36m was cited as 2016.

**`zotero_delete.py` is the only operation here Zotero cannot reverse**, so it
is the most guarded. A dry run names what **survives** as well as what goes,
because the dangerous deletion is the sibling nobody listed; a deletion that
would leave no record sharing that title is refused unless `--allow-last-copy`
is passed. Siblings match by title rather than by key shape, since
`assign_citekeys` suffixes only when it must. The backup is automatic and goes
to the mirror rather than a cache. It touches neither `citekeys.json` nor
`pdf/` nor `text/`,
and `--stubs` identifies a byte-less attachment by asking the **file endpoint**
— never by `md5: None`, which this repo already read wrong once.

**"No undo" is the wrong summary and was written here five times.** Three
things are true at once and they were being collapsed into one, which is how
this session managed to tell Cameron the opposite of what it had written in a
drop an hour earlier. `library` caught both halves.

- **The metadata survives.** `{"item", "children"}` goes to
  `.mirror/deleted-<stamp>.json` before anything is sent, so a record can be
  re-created by hand. What is *not* in that file is attachment **bytes** — so
  if the PDF is not in `<out>/pdf/`, the local store or a cache, deleting the
  record is the last copy going.
- **The citation key stays RESERVED, permanently.** `citekeys.json` is
  append-only and nothing here removes an entry, so the key can never be handed
  to a different paper.
- **Reserved is not resolving, and that is the distinction that was muddled.**
  `write_bibtex` iterates the *live* document listing, so the entry leaves
  `library.bib` on the next refresh and a `\cite{}` of it stops resolving
  there. The extract in `text/` stays, because a refresh deletes nothing. The
  reservation protects against a wrong paper answering to the key; it does
  nothing to keep the key alive. The same pair already appears above for
  hand-pruning `citekeys.json` — "the key reserved and the surviving line
  pointing at nothing in `library.bib`" — which is the correct form of the
  sentence, written months before this got it backwards.

`zotero_migrate.Zotero` is read-only and its docstring says so. The write client
lives in `zotero_attach.py` for exactly that reason: adding a write method there
would retire a guarantee every other caller is relying on. `zotero_edit.py`
imports that client rather than growing a second one.

**`zotero_edit.py` is the one to be most careful with**, because it is the only
one that can *destroy* correct metadata rather than merely add wrong metadata.
Three properties limit that and should not be removed. `creators` is merged by
type rather than substituted, so fixing an author list cannot silently drop an
editor — the server merges everything else, which is why this is the only field
that needs it. A value already equal to Zotero's is skipped, so a re-run after a
partial failure is safe. And **an explicit `null` clears a field** — an empty
string for a scalar, an empty list for `creators` — because a merge that
protects good data also makes bad data undeletable, and a DOI resolving to an
unrelated paper is worse than no DOI. Edits are keyed by citation key and
resolved through `citekeys.json`, so a key the mirror has never seen is an
error, never a no-op.

Fixing a year does not renumber anything: `assign_citekeys` assigns a key once
per document id and keeps it. Expect `Abrams2013Enhanced` to carry `year = 2014`
and leave it that way — the key is a handle, the year field is the claim.

## Acquisition: the year, and what "distilled" means

Publishers block automated downloads, so fetching a paywalled PDF stays a human
job. That is a boundary, not a limitation to engineer around — don't script a way
past a paywall. The two acquisition paths that write to the live account are
`zotero_inbox.py` (a PDF the human saved into `<out>/inbox/`) and
`zotero_push.py` (a reference with no PDF behind it).

Both take the **issue** year through `csl_year()`, which lives in `fromdoi.py`
with the rest of the metadata half, never Crossref's `issued`.
`issued` is the date a work first appeared *online*, so an Advance Access paper
arrives a year early — that is how CHARMM36m was filed as 2016 and cited that way
in a manuscript before anyone noticed. If you add another acquisition path, call
`csl_year()` rather than reading a date-part yourself.

The next refresh then distills a filed paper: text extracted to `text/<citekey>.md`
with `<!-- p. N -->` markers, highlights to `annotations/<citekey>.md`, and the PDF
deleted. **That extract is the durable artifact and all that survives, which is why
extraction is deterministic** — a paraphrase written into it would be
indistinguishable, later, from what the paper actually said.

Two implementation notes that exist because of real failures:

- **A message must not assert a cause its test did not check.** A length test
  (`page 1 yielded under 200 characters`) printed "this PDF is a scan with no
  text layer". `library`'s probe has a text layer `pdftotext` reads perfectly
  and is simply short. The remedy is the same either way — rename the file to
  its DOI — **and that is exactly why the wrong cause could sit there**:
  following the advice worked, so nothing contradicted it, and the only harm
  was sending a reader to OCR a file that did not need it. Report the
  measurement, and offer the cause as the likely one rather than the
  established one. This is the same family as the four messages in
  `citations/` that were true of every file until a new kind arrived.
- **A status is the verdict of the reader that produced it.** `no-text` means
  the plain reader found nothing; `--ocr` is a stronger reader whose whole
  purpose is to re-read exactly those. Treating the weaker verdict as final made
  the flag a no-op — an OCR recovery run on 2026-10-02 reported "0 extracted,
  2730 unchanged" and reached none of the 110 scans it existed for. So a run
  carrying a capability the previous run lacked must not inherit its verdict.
  `not-pdf` is deliberately exempt: OCR does not help a video file.
- **A run that reads nothing must not delete what an earlier run read.** On
  2026-10-02 a re-extract without `--ocr` read 0 characters from 108 image-only
  scans and unlinked all 108 OCR'd extracts — a deliberate pass's work, gone,
  with nothing warning. The state could not help: under a new backend the prior
  entry is keyed by a different id and knows nothing of the OCR run. **The
  extract itself is the only durable evidence, which is why it carries
  `ocr: true`**, and the guard reads the file rather than the state. Same family
  as the 0.11.0 archive erosion — a run destroying an artifact it did not
  create, on the assumption that its own result is authoritative.
- **An extract can exist and say WRONG things, in letters.** A broken embedded
  font encoding can rotate every letter: `text/Morel2001Proliferation.md`
  carried `HOLXP-RXUQDORI7KHRUHWLFDO%LRORJ\` for `...Journal of Theoretical
  Biology`. It passes every test built on character classes — all letters,
  properly spaced, the right length — so `alnum_share` cannot see it and the
  extract was written with `ocr: false`. `shift_encoded` tries all 25
  rotations and asks whether the page becomes English; the rotation
  requirement is what keeps a German or French paper safe, since neither turns
  into English under any shift. Swept over the live library it fires on
  exactly one extract in 2,809 — **and that sweep proves only the absence of
  false positives.** `text/*.md` is the output of the repair step this
  detector controls, so validating a page-level test against it cannot fail:
  0.45.0 passed that sweep while leaving the record unfixed. The input that
  decides the case is raw `pdftotext` output, which is not on disk here. For
  the same reason the test must not depend on spacing — a cleaned page has it
  and the raw text may not — and it excludes sequence data, since a
  four-letter alphabet rotates into English fragments by chance.
  **The PDF renders correctly**, so no fresh
  download fixes it and only rasterising and reading the pixels does — which
  is why it has to reach `--ocr`, and it does, because a page that stays
  garbled after the pdftotext retry is dropped and an attachment with no text
  is exactly what `--ocr` exists to re-read.
- **An extract can exist and say nothing.** Some attachments are image-only scans
  whose only text is a stamp (`Reproduced with permission of the copyright owner`)
  repeated on every page. `content_chars()` discards lines that repeat across most
  pages and judges what is left; a stamped ProQuest scan had cleared the old
  per-page threshold by 1.3x. Papers filed before that check still carry the old
  extracts — `stamp-only-extracts.tsv` in the mirror lists the ones found so far —
  because the state cache skips an attachment whose filehash has not changed.
- **Every attachment on a record is extracted**, and all but the first are
  suffixed, so `text/<key>-2.md` is a second file, not a second paper. Anything
  that reports extraction results must say which it means.

## Attachment order is a contract

Position decides the archive stem — `<key>.pdf`, then `<key>-2.pdf` — and
therefore which attachment `text/<key>.md` is the extract OF. Until 0.29.0 that
order came from `items/<key>/children`, preserved by accident because the same
endpoint answered the same way twice.

0.29.0 replaced 2,739 `children` requests with **one** `items?itemType=attachment`
query, which is where a 13-minute refresh for two changed attachments was
going. A bulk query has no per-record order, so `order_by_recorded_stems()`
reimposes it from the `stem` recorded in `state.json` — the only authority that
cannot drift, since it is what the files on disk were actually named for. New
attachments go last, because first position is already spoken for by the file
sitting in `text/<key>.md`. Two attachments claiming one position is reported,
never silently resolved: `pairings.tsv` is where that decision gets recorded.

Don't re-derive the order from the API, however stable its sort looks. The
cost of being wrong is two papers' extracts swapping names, silently, under
names other sessions already quote page numbers out of.

**`get_pdf.py` was re-deriving it anyway, and that is now fixed** — it reads
`attachment:` out of the extract instead. See "The extract names its own
attachment" below. The rule in this section is about the refresh, which
assigns the stems; the fetch path had no business guessing at an answer the
refresh had already recorded.

`--only` narrows the **extraction** and nothing else. `library.bib`, `index.md`
and `folders.json` are still rebuilt whole, because they are regenerated from
the full document and attachment maps — narrowing those maps would rewrite the
index with every unnamed record's attachments missing. It also leaves
`mirror-status.md` alone: that file says when the mirror was last verified, and
a run that examined three records out of 2,780 does not get to reset it.

**It does not make an ordinary refresh faster, and it was built believing it
would.** Measured 2026-10-05 on the live library: full 203.1 s, `--only` one
record 199.4 s. Extraction is 0.1 s of that, because skipping an attachment
whose filehash is unchanged costs nothing — the time is in three API fetches
that `--only` cannot avoid and must not avoid. Keep that number next to the
flag, or the next reader will reach for it to speed up a refresh.

What it is actually for is bounding an **expensive** re-read: `--ocr` or
`--reassess` over named records rather than 2,780. That is the bounded
`--reassess` this ROADMAP recorded as deliberately not built, and it arrived as
a side effect of building the wrong thing.

## A file name is not always a claim about which paper this is

`stem_conflict` refuses a DOI found in the text when the file name looks like
it names a different paper, because a downloaded issue scan often opens on the
previous article's last page and the human-chosen name is the thing to trust.
Its trigger is a five-digit run in the stem, and **that assumption failed
twice on 2026-10-05**: a browser naming the file after the whole DOI (fixed by
comparing against the full DOI, not just its suffix), and Elsevier's
`1-s2.0-<PII>-main.pdf`, built from an identifier that shares no characters
with the DOI and so can never match.

**Do not fix this by defaulting to "no opinion" for an unrecognized stem.**
The case the guard exists for — `science.1116480` whose page 1 belongs to the
preceding article — has an unrecognizable stem too, so a looser default trusts
the text over the name exactly where that is wrong. Publisher templates are
handled one at a time instead. The list is Elsevier's and eLife's.

**And the two are handled OPPOSITE ways, which is the useful part.** `library`
reported the eLife case on 2026-12-16: a correct DOI extracted from the PDF and
then thrown away, because `elife-83241-v2.pdf` was judged to disagree with
`10.7554/eLife.83241`. It does not disagree — it is the same word and the same
article number. The normalizer strips hyphens and keeps dots, so one side reads
`elife83241v2` and the other `elife.83241`, and containment misses in both
directions. **The guard refused a name that was right.**

Elsevier's PII shares no characters with the DOI and can never match, so the
only honest thing to do with it is to have no opinion. eLife's name *carries
the article number*, so excusing the template would throw away a real
agreement: `elife-83241-v2.pdf` holding the text of eLife 55555 would stop
being a conflict, and that is exactly the case the guard is for. So eLife is
**checked, not excluded** — conflict iff the captured number is absent from the
DOI's digits. A test asserts both directions, because an exclusion that only
ever accepts is a test that the function can return `False`.

The other tempting repair is to strip dots in the normalizer and let
containment find it. That is the general loosening the paragraph above refuses:
it weakens the default for every unrecognized stem to fix one publisher.

## Decode on the way in, not only on the way out

`html_decode` has run in the BibTeX writer since it was written, so
`Industrial &amp; Engineering` reaches `library.bib` as `Industrial \&
Engineering` and looks right. Nothing decoded on the way **in**, so 0.29.x's
create branch stored Crossref's entity literally in Zotero, where it is now
the journal name on that record for good. `doc_to_zotero` is the single door
into Zotero for both writers and decodes there.

**The output decode is also what hid it.** A grep of `library.bib` for `&amp;`
returns zero no matter how many records hold the entity — a probe that cannot
fail, which is the shape of nearly every silent success in this file. So
`--entities` reads the **records**, and its test is `html.unescape(v) != v`
rather than a pattern, because "does decoding change this" is the actual
question and a pattern also fires on `AT&T`.

Creator names are reported but never written into the repair file:
`zotero_edit` replaces a creator list wholesale per type, and a generated edit
to a name list is how an editor gets dropped.

## A derivation is written only where it can be checked, one paper at a time

`citemap.py` writes `citations/<citekey>.md` — the reference list, resolved to
our own citation keys, and which markers sit on which page. All of it is
derived, and the rule that makes it safe is that **every paper is verified
individually before its file is written**, by a test whose evidence does not
come from the thing being tested.

The load-bearing assumption is that in-text marker *N* means deposited
reference *N*. Measured over 400 DOIs against each extract's own numbered
entries — evidence Crossref never saw — it holds at 0.858 mean against 0.433
for the mapping shifted up one, 0.115 shifted down, and 0.071 for a reference
drawn at random. It is also **false often enough to matter**:
`Letcher1972Thermodynamicsa` scores 0.20 against 1.00 shifted, because the
deposited list carries an entry the printed one does not.

So a paper that does not pass gets no file, and the presence of a file is
itself the check having passed. `offset` is reported separately from `failed`
because it is a different thing and a human may want to look. `no-signal` —
every arm silent, including the random one — is withheld too: **no evidence is
not evidence**, and it is not evidence against either, which is why it is its
own verdict rather than a failure.

Three things learned building it, each of which had already cost a wrong number:

- **The reference list does not come from the extract**, and that is not
  laziness. Locating the reference section inside an extract is the hardest
  part of the problem: a detected run of numbered entries was really a
  reference list only about a third of the time, the rest being section
  numbering, table rows and figure captions. Crossref's deposited list skips
  the entire question, and `refs.py` already fetched and matched it.
- **A deposited author is not shaped like a printed one, and the shape
  varies by publisher.** Crossref gives `Brader M. L.` where the extract reads
  `Brader, M. L.`; Nature gives `CD Rizzuto`, initials in front. The first fix
  stripped *trailing* initials, which is stripping by position, and position
  is the thing that varies — so every Nature deposit still scored zero and
  `Shaik2019Structural` was reported `no-signal` with 78 well-formed entries
  on the page. `surname()` now picks the longest token that looks like a name
  word, which is shape-independent, and matches whole-word so `Li` does not
  match `Ligand`. **Two measurements were understated by this before it was
  found, both times by reading one paper by hand.**
- **Bound the contamination; do not loosen the threshold.** A fixed-width
  window after entry *N* reaches into entry *N+1* on a terse reference list,
  so the shifted control scores as well as the true mapping and a correct
  paper is rejected. The fix is to stop the window at the next entry number.
  Relaxing `true > up` instead would have hidden the overlap rather than
  removed it, and the control exists precisely to not be hidden.

**It never writes into `text/`.** The extract is the durable artifact and the
PDFs are gone — `<out>/pdf/` has held 0 files since 10-02 — so a derivation
written into the verbatim body could never be checked against the paper again.
It would also break the quotes stored in `findings/`, which verify by
substring after whitespace normalization and know nothing of markdown. Derived
material lives beside the extract, the way `annotations/` and `findings/` do.

**A verdict must not assert something untrue of the paper.** A paper that
cites by author and year has no marker *N*, so `marker N -> reference N` is
not a claim that can hold or fail — it does not apply, and reporting `failed`
says the mapping was tested and found wrong. `cites_by_name()` decides this
from the extract *before* any scoring, and those papers get a file with the
resolved reference list and no page map, because nothing in it is inferred
and so nothing needed verifying. The file says that in place of the standing
"this was verified" paragraph, which would otherwise be false on every one of
them — a sentence that is untrue on some of the files it is printed into is
worse than no sentence. `library` found three Cell Press papers of one
citation style drawing three different verdicts, none of them true.

A `citations/` file records the extract's hash. A re-extraction changes it,
which is how a stale file is spotted; nothing here repairs one, because
regenerating is a whole-library claim and this flag makes a per-paper one.

**`--stale` splits by PROVENANCE, not by whether a page map is present.** That
distinction was wrong in the reassuring direction for two versions: when
list-only meant author-year the list came from Crossref, so a changed extract
really did leave only the stamp out of date — and the message said so. Since
0.38.0 a list-only file can be *parsed from the extract*, and then its content
is downstream too. `library` found one carrying two references run together by
an OCR scan the replacement extract has clean, while `--stale` said nothing in
it was wrong. `source: extract` means a changed extract makes the file stale;
`source: crossref` means only the stamp is. **Fourth time a standing sentence
here turned out false once a new kind of file arrived** — after the
"mapping was verified" paragraph, the `controls: 0.00` line, and the
deposit-provenance sentence.

**A refusal must not leave the previous answer standing.** citemap writes no
file for a record it refuses, but it does not remove the one an earlier
version wrote — so the mirror keeps an answer this tool would now decline to
give, in a file that says its own presence is the check having passed. The
write path names them; `--remove-refused` deletes them, and only with
`--write`. Same shape as the orphan extract.

**`failed` and `offset` earn a list-only file**, which they did not until
0.46.0. The exclusion reasoned that those verdicts are evidence of
disagreement rather than absence of evidence. Its cost showed up when two
records gained a DOI in a backfill, their deposits failed verification, and
the papers lost reference lists they had been carrying from a parse — worse
off for acquiring an identifier. The reasoning was also inconsistent with the
artifact: what `failed` impeaches is the *mapping*, and a list-only file
publishes no mapping. It says in the body that the entries are in deposit
order, unchecked, and not a lookup table, which is the mitigation the
exclusion was reaching for.

## A count says what it is a count OF

`whatbreaks.py` arrived from the library session on 2026-10-26 as a proposal,
not a request, and was adopted on `finding.py`'s argument: it is a tool for
agent-authored, citekey-keyed assertions about papers that writes into `<out>/`,
which is a shape this repo already owns. **The data did not come with it.**
`claims.json` is a judgment about one person's literature and changes when a
paper changes his mind, not when this repo cuts a release — the same split as
`findings/`, and the reason neither is generated.

Role weights were moved into the ledger before it was sent, and that was right
for the same reason: how much a `primary` carries relative to a `corroborating`
is a fact about this library, and leaving it in the tool means a release to
change it. `FALLBACK` is reached only when the file omits `weights`, and a run
that reaches it **says so**, because scoring with a table the ledger did not
declare is a quiet substitution of one judgment for another.

What it brought with it is a failure worth keeping. **`--orphans` reported 2
when 4 claims rested on nothing.** It listed claims with an empty `sources`
list; two more carried a single `context` cite apiece, which is resting on
nothing in exactly the same way, and nothing in the output said the number was a
subset. That is the `| tail` shape and the `grep -c` shape — *a probe returning
a smaller number than the truth with no sign that it is doing so* — and it is
the shape of nearly every silent success already in this file. The difference
here is that both counts described something real, so neither reading looks
wrong on its own.

Adopting it meant looking for the same shape in the modes nobody had complained
about, and finding it twice:

- `--load` printed 25 rows out of 91 papers and did not say 91. It now prints
  "top 25 of 91", and `--all` prints every one.
- "what would be left: **NOTHING**" was true of evidential support and false
  about the ledger, which still held `method` and `context` links. It counts
  them now. A reader who opens the file and finds links the report did not
  mention has to work out which of the two was lying, and the report is the one
  that should not have made them.

Two rules the adoption added:

- **Validation runs on every mode, not under `--check`.** Hand-editing the JSON
  is a supported way to add a claim, so schema drift is the normal case; a check
  you have to opt into is a check that does not run. Every problem is reported
  at once rather than the first, because a ledger with four typos should cost
  one round trip.
- **A statement is never rewritten in place.** The sources on a claim vouch for
  the words that were there when they were linked, so changing the words under a
  fixed id silently moves what they vouched for. The ledger's own vocabulary
  already names the move — `superseded`, "replaced by a later claim" — so
  restating is `--set-status` plus a fresh `--add`.

**`--check` proves a citekey resolves; it does not prove the key is the paper
meant.** A typo landing on another real key passes. The tool cannot close that,
so it does the next thing: `--titles` prints every linked key with its title and
year, which is how the first 91 were verified — by a person reading them — and
`--link` prints the title at write time, while whoever is linking still
remembers which paper they meant.

**The same section's mirror image arrived six days later, and `library` named
it that way.** `--orphans` undercounted; the minted-key alarm over-fired.
`zotero_source.py` warned `! N keys were MINTED. On this library that should be
0 -- every Zotero id already had one. Check the backend namespacing before
trusting anything below.` That sentence was true on 2026-10-02, when the only
way to mint a key was the namespacing failure it was written for. It stopped
being true the moment `zotero_inbox.py` could create a record — a record created
minutes earlier has no citation key by construction, and **`zotero_inbox.py`'s
own closing line says so**. Two tools, two commands apart on the ordinary filing
path, disagreeing in print about whether that path is ordinary.

**The cost is cry-wolf, not noise.** The wording tells the reader to distrust
everything below it, and on the filing path the correct response is always to
ignore it — so the check stops being read, and the real namespacing failure
then arrives wearing the same clothes. That is the fifth entry in this file's
standing-sentence family, and the first to fail by firing rather than by staying
silent.

`library`'s suggested rule — alarm only for an id that was already in
`citekeys.json` — could not work: `minted` is *defined* as the ids that were
not, so it would never fire again. **The fix is to test the cause the message
names**, and exactly two things are provable from what the run holds:

- **The same bare id under a second backend's prefix.** A Zotero run qualifying
  its ids under another backend's name mints `<other>:<zotero key>` beside the
  `zotero:<zotero key>` already in the map. Nothing else produces that
  collision, and detecting it needs no threshold — which is why no threshold is
  used. Scale was the tempting proxy and is the wrong one: "a lot of mints"
  describes a bulk import as well as a bug.
- **A `citekeys.json` that is on disk and yields nothing.** `load_json` returns
  `{}` for a file it cannot parse, so an unreadable map reads *exactly* like a
  first run — and `assign_citekeys` has already written a fresh one over it,
  re-minting every key cited in a manuscript. The two are indistinguishable in
  `before` and distinguishable on disk, so `keymap_path.exists()` is what
  separates them.

Everything else is a new paper, and it is **named, not counted**. A bare count
sends the reader to a 2,758-item dry run to find out which.

## A locator is what the journal prints, not the number the tool derived

`library` filed two `finding.py` symptoms on 2026-11-07 and said plainly that it
had not read the source and was not proposing a mechanism — the drop is
`finding-py-locator-symptoms-20261107.md`. Both are about what gets **stored**,
and they pull opposite ways: one refuses a difference that is only form, the
other accepts one.

**`--journal-page 021039-2` was refused.** Phys. Rev. X paginates by article
number; the folio printed on page 2 of `Ninarello2017Models` is `021039-2`, and
that string is the only locator the paper gives a reader. `derive_offset` had
already found it — the article-number pattern is among the oldest things in that
function, written for easyAmber — and then returned the bare suffix `2`, and the
check compared `"2" != "021039-2"` as **strings** and called that a disagreement
about the page. `Baschnagel2005Computer` is the same shape with a different
decoration: J. Phys. Condens. Matter prints `R863` for a topical review.

So the tool offered a refusal or a locator that is wrong, and `library` took
neither — it omitted `--journal-page` and put the real folio in a prose note.
**That third option was no better**, and nothing said so: with no folio supplied
the tool derived +0 and wrote `printed 2` by itself.

Three readers of one quantity, and they disagreed. `read_folio` is now the only
one, and the three forms live beside it: a page, an article-number folio, a
lettered page. Three things follow, and each of them was a bug.

- **The comparison is between numbers; the report is in the printed form.** A
  difference of form is not a disagreement about the page.
- **`confirm_offset` searches for what is printed**, not for the digits. The
  guard before its match refuses a digit preceded by a hyphen — which is every
  page of an article-number journal — so without the prefix it could only ever
  refuse, in a message naming a cause it had not tested. Same family as the
  `no-text` message that asserted a scan.
- **The decoration is carried to the locator and is held to the same majority
  the offset is.** It is recorded, never counted: it adds no vote and moves no
  offset. A form appearing on one page of four is not the folio. And a bare
  number the operator supplies for a journal that prints a folio is **completed
  rather than stored**, with the completion stated — the decoration rests on
  exactly the evidence the offset does, so recording `2` would put an uncitable
  locator in the file with a derivation standing behind it.

An unrecognized form is refused by name. A rule that kept whatever digits it
found would read the page range `12-15` as page 15, silently; publisher forms
are added one at a time, the way `stem_conflict` excludes templates.

**The mirror image, in the same drop.** A quote differing from the extract only
by an en dash written as a hyphen **passed** the page check and was stored as
submitted. `findings/Alhamdani2025Unravelling.md` carried `[24-27]` where the
extract reads `[24–27]`, filed 2026-11-04 and repaired by hand.

That is the dangerous direction. The check exists to keep records faithful, and
it normalized the difference away and then wrote the unfaithful version into an
append-only file. A wrong page number is caught by the offset check; this was
caught by nothing, because the normalizer that lets a quote match is the same
normalizer that hides what it matched past.

**The record now stores the extract's characters.** `extract_span` finds the
page's own bytes for the passage and the run says when it substituted. Words are
matched rather than characters, because a quote usually stops just before a
comma — its first and last words are a suffix and a prefix of the extract's own
— and because the word sequence is the one thing `normalize` provably preserves;
the span inside those two end words is then found by trying them, tested with
`normalize(span) == normalize(quote)`, the same equality the check used. A quote
whose span cannot be recovered is **refused**, not filed with the submitted
bytes: falling back is the defect being removed.

Line wrapping is the one difference deliberately not preserved. Where the PDF
broke the line is a fact about the PDF, not about the sentence.

**`--replay` is that regression, and it lives here because the format does.**
`library` ran it twice by hand from a scratchpad script and named the hazard
before anyone hit it: a parser of this format that lives anywhere else matches
FEWER records as the format drifts, and reports the ones it missed as fine. That
is the stale-record shape with this tool's own output as the stale file, and the
parse count is the only thing that would show it. So `render_finding` and
`parse_findings` are inverses, `test_mirror.py` round-trips the pair, and **a
block the reader cannot read is a complaint with a count behind it, never a
skip**. It writes nothing: these files are append-only by their own header, and
a disagreement is repaired with a RETRACTED record by whoever owns the library.

Three things the output has to keep doing. A record the library has already
retracted or checked by hand is **marked and still reported** — the tool
disagreeing with a person is more interesting, not less, and that marking is what
showed `library` its five "live" defects were September's repairs. The locator
verdicts partition the records while the quote count does not, so the summary
says which is which rather than printing six numbers that do not add up.

And **a retracted record is not a live problem, in the counts or in the exit
status.** 0.51.0 reported `7 disagreeing` and exited 1 over a corpus whose every
disagreement had been repaired, and would have on every run forever, because
these files are append-only. That is the minted-key alarm rebuilt one day after
it was removed, in the tool whose whole job is to be read. Live and retracted are
counted apart, live rows print first, and only a live disagreement or an
unreadable block sets the status. Quote drift never sets it — every pre-0.50.0
record may carry a folded character, so that standing condition would pin the
status at 1 until the last re-record, which is the same trap by another door.

**The regression for a change here is replaying `findings/` WITH each record's
stored folio**, and the qualifier is the whole sentence. `library` replayed 181
records without `--journal-page` and reported four correct locators lost. They
were not lost: `confirm_offset` runs only when a folio is supplied — deliberately,
since unaided it measures 70% precision against the edge scan's 88% — so the
replay could not enter that path on any of the 181, and the records that had used
it came back bare. **A replay that omits an input cannot exercise the path that
input unlocks**, and it reports the gap as a finding about the tool.

Passed back, the folio turns the replay into a disagreement detector rather than
a diff: a refusal means the record and the tool disagree about the paper. That
run re-surfaced **five** durable records carrying a wrong journal page, all five
of which `library` had already found and repaired weeks earlier. The claim that
the replay *found* them was written here and was wrong: what made them look live
was an audit that grepped `locator:` out of each file, **which removes the
RETRACTED record that explains the correction** — a retraction carries no locator
line. A filter chosen for the field you care about drops the record type that
makes the file coherent, and the file then reads as contradicting itself. Same
family as grepping one spelling of an access and missing the others.

The other half of the same correction: a replay against durable records measures
the distance from whenever each record was written, which is not a version. Of 26
locator changes, 0.50.0 accounted for 2; `v0.49.0` and `v0.50.0` give identical
locators on all nine records checked. Attributing the whole diff to the newest
change is the same error as reading `! N keys were MINTED` as a namespacing
failure — a real quantity, read against the wrong cause.

## A docstring that promises the check it does not make

`choose_attachment` in `get_pdf.py` said, in its docstring, that it preferred
the attachment whose page count matched the extract and fell back to position
only when that could not decide. **The body was one line, `return pdfs[nth -
1]`, and had never done any of it.** `library` hit the consequence on
2026-12-16: `get_pdf.py Kim2018Insight-2` served the 9-page main article
instead of the 6-page supplement, because the `/files?document_id=` order
disagrees with the order the refresh numbered the attachments in — the hazard
the same docstring names correctly in the sentence before.

This is worse than a comment going stale, and worth separating from the
standing-sentence family above. Those sentences were true when written and a
new kind of file made them false. This one was **never true**, and it described
the precise check that would have caught the bug it was sitting on top of, on
the page a reader opens to find out whether the choice can be trusted.

The promise is now kept where it can be: a page count needs the bytes, and the
listing carries none, so `pages_match_elsewhere` downloads the other candidates
after a positional miss and serves the one that fits. What stays in
`choose_attachment` is the guess, and it now says so.

**"Served anyway" was the wrong trade, and the warning being good is why it
lasted.** The post-download guard fired, worded exactly right, and `library`
did heed it — nothing was quoted from the wrong paper. But a warning in a long
run is easy to lose, and it left a file in the cache under the name of the
document it is not. A tool that can tell the reader it has the wrong paper can
usually just fetch the right one. Where nothing matches, the guess is still
served with the warning: being unable to identify the right file is not a
reason to withhold the only one asked for.

Two properties to keep. Page counts are read from **bytes**, never by writing a
candidate to the cache first, so a wrong document never occupies the right
name even briefly. And `pdf_pages` returns 0 for **unknown** — no pymupdf, or
bytes that are not a PDF — which every caller must treat as "cannot tell" and
fall back on, the way `cache_is_the_right_paper` passes what it cannot verify.

**And 0.56.0 shipped with that repair unable to fire on the records that need
it most.** It compared the extract's page count — then taken by counting
`<!-- p. N -->` markers — against a candidate's real page count with `==`. A
page whose text layer yields nothing gets no marker, so the marker count is a
**floor** on the page count, not the page count. The two disagree on 37
extracts in the live library, and every one is supporting information, which
is exactly the kind of PDF with a full-page figure on it. So on those records
the correct attachment could never match, and a wrong one that happened to
equal the marker count would have been preferred to it — a repair that cannot
select the right file and can select a wrong one.

`library` reported the symptom as a cosmetic wrinkle: a warning saying 136
where the front matter said 137. It was not cosmetic, and the lesson is the
older one in this file — **two numbers that are nearly equal are still two
different numbers**, and "off by something" is a reason to find out which,
not to round. `extract_pages` now reads the front matter's `pages:`, which is
the measured page count, with the marker count kept only as a fallback for an
extract that has no such line. All 2,876 here have one.

## The extract names its own attachment, so ask it

`get_pdf.py <key>-2` returned the bytes of `<key>` for **every** suffixed key —
so no supporting information in the library was reachable at all. `library`
found it on 2026-12-17 when a formula discrepancy could only be settled by a
printed SI page: `Lee2024Optimization-2` came back byte-identical to
`Lee2024Optimization`, and `Kern2014Lipid-2` did the same at another publisher.

The cause was that `choose_attachment` picked by **position** in the
`/files?document_id=` listing, and the answer had been sitting in the extract
since 2026-10-03: `attachment:` in the front matter is the refresh's own record
of which file it read. 2,872 of 2,876 extracts carry a non-empty one. Matching
on it is exact, and the listing's order stops mattering.

This is the same shape as `order_by_recorded_stems`, one layer out: **when the
mirror has already written down which attachment something came from, do not
re-derive it from an API whose order nothing promises.** Position survives as
the fallback for an extract that does not say, and a recorded id the record no
longer lists is a *third* case — fall back, but name it, because an attachment
that was replaced is not the same situation as one never recorded.

It matters more than a fetch bug looks. The library's own rule is to read
structures, tables and figures off the **rendered page** rather than the text
layer, and supporting information is where those live. So the rule and the tool
disagreed: ask for an SI page, render the main article, and nothing in the
image says you got the wrong document.

**The guard caught a bug it was not written for.** The page-count check fired
on both records, which is the only reason anyone inspected the file instead of
rendering page 46 of a 9-page PDF. That is the argument for keeping cheap
post-hoc checks even once the thing they were written for is fixed.

## A character that cannot be mapped is not a character that is not there

PyMuPDF returns a raw control code for a Symbol font it cannot map, and
`strip_control` deleted it as noise, so `text/Bellais2006Aslfm.md` read
*"ligated the -carboxylate of D-Asp to the -amino group"* — grammatical,
quotable, `ocr: false`, and missing the two letters that are the entire answer
to which carboxyl forms the bond. `library` found it on 2026-12-17 while
answering a chemistry question; it would have produced a wrong answer that read
as a right one.

**The remap is keyed on what pdftotext returns, not on the raw code, and that
is the whole design.** The tempting reading — the one the report arrived with —
is that there is a deterministic table from the code to the letter. There is
not. Measured across this library's cached PDFs, the PyMuPDF code is
**font-specific**: `\x01` stands for a space, a degree sign, U+2423, U+2424 and
LATIN SMALL LETTER SHARP S in different files. Writing that table would have
turned degree signs into alphas. What *is* consistent is pdftotext's
ToUnicode-based output, so a page carrying a control character — never
legitimate text, which is why `strip_control` exists — is re-read with
pdftotext and remapped there.

Four letters are mapped, each corroborated by evidence the codepoint itself
does not supply: **the word that follows it**, across every affected PDF.
U+2423 precedes *helix*, *atoms*, *carboxyl*, *subunits* (α); U+2424 *hairpin*,
*lactam*, *aspartyl*, *sheet* (β); U+2425 *phosphate*, *carbon*, *imino* (γ);
U+2440 *amino* (ε). U+242C, U+242E, U+243A and U+243E also occur and are **not**
mapped: their following words are *and*, *mol*, *from*, which identify nothing.
A guess there writes a wrong letter into the one artifact that outlives the PDF.

**`symbols:` is written only when something could not be identified**, and that
asymmetry is deliberate. An always-present `symbols: ok` would be a claim about
the 2,876 extracts nobody has re-read, which is this file's standing-sentence
trap in its purest form — a line asserting a check that never ran. Absent
therefore means NOT ASSESSED, never "nothing was lost", and `docs/reading.md`
says so to the reader who will actually meet it.

Note which way the permissive default points here, because it is the opposite
of `pdf:`. There, absent meaning `zotero` fails toward "try the network", which
is safe. A loss flag defaulting to "clean" would fail toward "this extract is
verified", which is the dangerous direction — so it does not get a default at
all.

## A character that is present and lying is worse than one that is missing

The section above is about a Greek letter deleted on the way out, which leaves
a hole: *"ligated the -carboxylate"*. This is its mirror image and the more
expensive of the two. Some publishers store a Symbol font's glyph slots as the
**Latin characters that share them**, so ΔG_app = −RT ln K_app extracts as
`DGapp ¼ 2RTlnKapp` — a capital `D` for Δ, `¼` for `=`, and a digit `2` for
the minus. A coefficient of two, in grammatical English, under `ocr: false`,
with nothing missing and nothing to notice. `library` found it on 2026-12-18
in two Nature papers while reading an equation.

**The garbled-layer detector cannot see this class, by construction.** That
detector works by re-reading a suspect page with pdftotext and comparing; here
pdftotext returns byte-identical output, because the mangling is not introduced
by any extractor. It is in the PDF. Two routes agree, and agreement between two
copies is not verification — which is this repo's oldest lesson, arriving in a
new place.

**Nothing is repaired, and that is the decision to keep.** The substitution
table is font-specific exactly as the raw codes above it are: measured across
this library, `Þ` is a close bracket in `Hessa2005Recognition` and `≠` in
`Aharoni1997Detection`, and `¼` is a genuine one-quarter in
`Bailey1967Crystal`'s anisotropic temperature factor. Nor is there a second
reader to arbitrate. A substitution here would write a guess into the artifact
that outlives the PDF, which is the thing the Greek work above refused to do
with four codepoints it could not corroborate.

**`½` is the route deliberately not taken, and it is the best illustration of
why nothing is substituted.** `library` sent `½` = `[` on 2026-12-18 from
`Abrams2010Large` and `Abrams2012Fly`, where `rxV½xðtÞ` is ∇ₓV[x(t)] — real,
and confirmed here. It cannot become a fourth detection route. Twenty-five
extracts carry `½` and trip nothing else, and about twenty-one of those are a
genuine one-half: `V(r) = ½kb(r−b)²` in `Berendsen1995Gromacs`, `ν ≤ ½` in
`Greaves2011Poisson`, `−½+y, −½−z` in `Reynolds1976Crystal`'s symmetry
operator. So the same character is an open bracket in one paper of this
library and one-half in another, which is the `\x01` problem of the section
above arriving one layer up. Adding the route would cost twenty-one false
positives to gain about four — `Yang2013Curing`, `Zimmerman2017Direct`,
`Deserno1999Efficient`, `Colombo2002Ight`, all of them RSC/Wiley files where
`5` is `=` and `z` is `+`. **That gap is known and bounded, not an oversight**;
it is written down here so the next reader does not "complete" the character
set and lose the precision that makes the flag worth reading.

**And the characters a reader learns from one paper must not be carried to
the next.** `library` made the point on 2026-12-18 with the sharpest example
in the library. The Hessa papers put a digit `2` where the minus sign belongs
(`DGapp ¼ 2RTlnKapp`). In `Berendsen1995Gromacs`, `V(r) = ½kb(r -- b) 2` is
½k_b(r − b)² — the minus is the `--`, the `½` is one-half, and the trailing
`2` is a superscript that lost its formatting, which happens in every extract
ever written and is not a substitution at all. That file holds zero
look-alikes and the flag correctly stays silent on it; a reader applying the
Hessa table there turns an exponent into a coefficient.

Worse, the ambiguity is not only between files. `Gangupomu2010All` reads
`exp ( ½xi xiðt0Þ2 2d2 xi )` for exp(−[xᵢ − xᵢ(t₀)]²/2δ²), so inside **one**
mangled expression `½` is an open bracket, the first `2` is an exponent, the
second is a literal two, and both the minus and the division slash are simply
gone — the slash because the fraction was stacked and never was a character.
Four meanings across two glyph classes, two operators absent, in one line of a
paper Cameron wrote. This is why the flag
reports evidence and never a mapping, and why the banner says in so many
words that no mapping is implied: a per-file table would be read as a
per-library one, which is how a tool that warns correctly still produces a
wrong answer.

So `symbol_font:` is a flag and a banner, carrying the **evidence** rather than
a verdict — `33 look-alike(s) (¼ Þ ð þ); 3 D-for-delta token(s)`. Three routes,
reported separately, because a flag resting on one `DHvap` is weaker than one
resting on 33 look-alikes and a reader who cannot see which fired cannot tell
those apart. It is a **separate key from `symbols:`**, not a second meaning for
it: `symbols:` is what the extraction RUN could not map, this is what is
visibly wrong with the BODY, and a re-extraction under a newer version can
clear the first and will never clear the second.

**The proposed gate was "the extract contains zero Greek", and it had to be
dropped.** `library` offered `Moreno2006Membranotropic` as a should-NOT-fire
fixture on the strength of its 18 Greek characters. Those are alphas in a lipid
abbreviation list, set in a different font; the equations in the same file read
`%ðPhospholipid mixingÞ ¼ Ft F0 100`. The paper is affected. A Greek gate goes
silent on exactly the partially-mangled file, which is the expensive direction,
and the fixture is in `test_mirror.py` for that reason — as is the other
direction, two papers with no Greek at all that must stay silent.

The `D`-for-Δ route needed the same care. Its false positives are
stereochemistry prefixes whose hyphen `clean_page_text`'s line-join ate:
`D-\nGlu` becomes `DGlu`. They are excluded **on evidence from the file** —
if the extract spells `D-<suffix>` anywhere, the joined form is that word —
rather than by a list of residue names, which would need maintaining and would
be wrong for the next sugar. Measured, that one test removes every one of them
and keeps every `DGapp`.

**`symbol_font_suspect` is a pure function of the BODY, and that is the
property to preserve.** It needs no PDF, so an extract already on disk can be
judged without bytes this library mostly no longer has. That matters because
of the usual trap: `harvest_attachments` skips an attachment whose filehash has
not changed, so **no existing extract will ever grow this line from an ordinary
refresh** — the same freeze that kept 2,857 extracts naming a retired backend.
Measured 2026-12-18, that is **559 of 2,920 extracts, 19%**, and the list is in
`offprint-symbol-font-census-20261218.tsv`. It is also not a Nature problem:
16 of the 559 are Nature and the rest are Biophysical Journal, Polymer, PNAS,
J. Chem. Phys., Phys. Rev. E and three dozen more.

**Cameron approved the sweep the same day, and the cost he was quoted was too
high.** `library` priced it at 23 stale `citations/` files — the
`source: extract` ones, where the reference list came from the extract body.
The real number is **zero**: `extract_sha` hashes `split_generated(raw)[1]`
and `symbolsweep.py` touches only `split_generated(raw)[0]`, so not one page
map moves. The flag being a pure function of the body is what makes that
possible — the sweep is a preamble rewrite, not a re-extraction, and it needs
no PDF, no network and no credentials. Verified per file at run time rather
than asserted here, and verified again afterwards against a copy of the live
tree: 559 changed, 0 bodies moved, 0 hashes moved, 0 flags computed off the
wrong input.

## The right characters in the wrong order

The two sections above are about characters that are WRONG — a Greek letter
deleted on the way out, a Latin letter standing for a symbol it is not. This
is the third member of the family and the only one where every character is
correct: `text/WILK1996Glycoprotein.md` alternates the two typeset columns
**line by line**, so it reads *"...measured in a single"* welded straight onto
*"mutations have clearly demonstrated..."*. The weld is mid-word because
`clean_page_text`'s hyphen-join closes it up. Only a single typeset line is
ever contiguous, so **not one sentence in the file can be quoted** — and the
file is greppable, reads as plausible prose on a skim, and answers a phrase
search with a confident wrong result. `library` found it on 2026-12-19 when
`finding.py` refused every quote taken off the rendered page, which is that
check doing exactly what it is for.

**The garble gate cannot see this by construction, and neither can any
successor to it.** `page_is_garbled` and `shift_encoded` are both tests on
characters; an interleaved page is 100% letters, correctly spelled, properly
spaced and the right length. The comment above `shift_encoded` already says
those words about the rotated-font case — and the gate it introduces is still
a character-class gate, so the warning was accurate and the remedy did not
generalize.

**`page.get_text("text", sort=True)` is the obvious fix and does nothing
here.** It was the first thing tried. It sorts BLOCKS, and on exactly these
pages PyMuPDF has already merged both columns into one block spanning the
full page width — `WILK1996Glycoprotein` page 5 is a single block from x=15.9
to x=517.4 on a 532-point page.

**The repair is geometric and deliberately uses no second reader.** The
tempting move is to hand a suspect page to pdftotext: it is already wired in
for garbled pages, it costs nothing extra, and it reads
`WILK1996Glycoprotein` correctly. Measured over the 261 cached PDFs, it would
trade one paper's defect for another's — on `Jones1983Proton` page 4 it is
*pdftotext* that interleaves the columns and PyMuPDF that reads them in
order. **Neither reader is the authority.** The page is: every line carries
its own box, so `page_lines` hands the geometry to four pure functions that
judge and re-cut it, and the whole repair works on a machine with no poppler.

Four things in that repair, each of which is a measurement rather than a
preference:

- **The gate is "two lines PRINTED side by side were emitted one after the
  other".** A correctly read two-column page scores 0, because the one place
  the column changes is also the one place the vertical position goes back
  up. A line-by-line interleave scores 0.3 to 0.5.
- **Only prose-length lines are judged, and the rate is over those pairs
  alone.** Table cells, axis labels and two-up figure captions sit side by
  side and are emitted side by side *correctly*; counting them put the gate's
  false-positive rate over 1,052 cached pages at 40%, and
  `PROSE_LINE_CHARS = 40` put it at zero. A page of tables therefore has no
  opinion rather than a high one — `judged` falls under `COLUMN_MIN_PAIRS`.
- **The threshold sits in a measured gap, not on an edge.** Pages that agree
  with pdftotext top out at 0.14; affected pages start at 0.25.
  `COLUMN_INTERLEAVE_RATE` is 0.20.
- **A line crossing the gutter is a band boundary, not a column member.** The
  text under a full-width figure caption does not continue the column above
  it, so pulling it up would weld two unrelated paragraphs — which is the
  defect being repaired, reintroduced by the repair.

**And the repair verifies itself on the page in front of it.** Two guards,
and both of them fire on real pages rather than being theoretical. A page
whose lines straddle every candidate gutter has no gutter and is refused
(three pages in the cache, all of them title pages, where the title and
author block runs the full width). A re-cut whose own side-by-side rate does
not come down is refused too — one page in the cache, `Georjon1997Effects`
page 9, which comes out at 0.08 against a ceiling of 0.05. **The measurement
that chose the threshold does not stand in for a check on this page**, which
is the whole difference between a repair and a guess with good statistics
behind it.

**What fires, measured 2026-12-19 over the 261 cached PDFs: 14 files have at
least one page over the gate.** Five of `library`'s six, plus **nine their
census could not see** — cached under DOI-shaped names rather than citekeys,
which is why a citekey-keyed screen could not reach them. Ten bodies change;
**251 of the 261 come out byte-identical** to 0.59.1. Four of the fourteen
carry a page that is detected and NOT repaired, which is where the banner
comes from.

`library` mapped the nine the same day, by normalized DOI against `index.md`,
all nine unambiguous: `Cowanjacob2005Crystal`, `Leahy1996Crystal`,
`Doyle1996Crystal`, `Nagar2003Structural`, `Celie2004Nicotine`,
`Xu1999Crystal`, `Schindler1999Crystal`, `Hubbard1997Crystal` and
`Barton1992Synthesis`. **Eight are one cluster** — Src/Abl/Hck and
insulin-receptor kinases, PDZ, fibronectin, AChBP, Cell Press and EMBO
1996-2005 — so this is a structural-biology reading list, not a polymer-
journal curiosity. The ninth is `Barton1993Study`'s sibling: same authors,
same journal, consecutive years, both affected. They confirmed four by eye
(`Hubbard1997Crystal`, `Xu1999Crystal`, `Leahy1996Crystal`,
`Celie2004Nicotine`) and said which five they were taking on the gate alone,
which is the right way to hand that back.

**`Georjon1997Molecular` is the sixth and is NOT this defect.** Its abstract
page misplaces whole lines — *"triazine rings). INTRODUCTION devoted to the
study of sub-To relaxations"* — without ever putting two columns side by
side, so the gate stays silent on it and claims nothing about it. The milder
class in the same report, a running head or a corresponding-author footnote
spliced into the middle of a body sentence, is out of scope for the same
reason. **Both are real and neither is fixed**; saying so is the point, since
a fix announced as covering "reading order" would be read as covering them.

**A page that was re-cut and then REPLACED is not reported.** Both earlier
repairs in `extract_pdf_text` can overwrite a page's text wholesale with
pdftotext's reading of it, and the symbol-font path does so often: three Cell
Press papers reported eleven, nine and seven re-cut pages apiece whose bodies
had not moved a byte. So the run carries page NUMBERS, not counts, and a page
drops out of them when something later overwrites it — a run may report what
it did and must never narrate an action it does not perform. The unrepaired
count drops out the same way, because the text that shipped is then
pdftotext's and its order was never judged.

**That gap is real, and it was measured rather than left open.** On the 26
pages in the cache that are re-cut and then overwritten — across
`Nagar2003Structural`, `Celie2004Nicotine`, `Hubbard1997Crystal` and
`Cowanjacob2005Crystal` — pdftotext's reading agrees with the geometric
re-cut on **26 of 26**. So those papers are repaired by re-extraction after
all, by the other path, and their extracts say nothing about it. The
comparison is sound in the direction it is used: the re-cut is the reference
and it needed no reader to produce. What stays open is only that a future
paper could land there and nothing would notice.

**`columns:` is written only when something happened**, the same asymmetry as
`symbols:` and for the same reason: an always-present `columns: ok` would be
a claim about every extract written before 0.60.0, none of which was
assessed. Both halves are written, and only one earns a banner. The
**unrepaired** count gets one, because such a page reads as prose and cannot
be quoted. The **re-cut** count does not — a warning that fires when nothing
is wrong is the minted-key alarm again — but it is still recorded, because a
re-cut page's text differs from what every earlier version of this tool wrote
for the same bytes and the extract is the only place that can say which it
is.

**A screen that uses one reader as ground truth cannot find the papers where
that reader is the wrong one**, and `library` said so about their own method
before anyone else could. Their census ranked candidates by how far PyMuPDF's
text departed from pdftotext's, which scores a `Jones1983Proton` — where
pdftotext is the one interleaving — backwards. It ranked tenth and was
dismissed as hyphenation noise. Their six papers were each confirmed on the
weld in the mirror text rather than by trusting pdftotext, so the *findings*
stand; it is the *ranking that chose what to read* that had a blind side. A
sharper form of this file's oldest rule: agreement between two copies is not
verification, and disagreement does not say which copy is wrong.

**The repair has a knock-on in `findings/`, and it falls on the papers that
were read most.** Nine live records sit on five of the fourteen. Three of
them are on `WILK1996Glycoprotein` and `library` wrote them the same day they
filed the bug — single-typeset-line fragments, chosen *because* the
interleaving made every real sentence unquotable, with the full sentences in
`used-for` read off the rendered page. **Repairing the body will stop those
three quotes matching and `--replay` will report them.** That is the check
working, not a regression: the repair is a RETRACTED record and a fresh one
carrying the real sentence. Worth knowing before a re-extraction, because it
makes `--replay` noisier before it makes it quieter.

**`EXTRACT_RULES` goes to 4, and that is the only thing that reaches the
extracts already on disk.** `harvest_attachments` skips an attachment whose
filehash has not changed, so no ordinary refresh will revisit one of these —
the same freeze that kept 2,857 extracts naming a retired backend and that
`symbolsweep.py` existed to break. **This one cannot be swept**: the flag is a
function of the page's GEOMETRY, not of the extract's text, so it needs the
PDF, and the mirror holds 261 of 2,929. Re-extraction is the only route and
re-extraction is the library session's call, not this one's.

## A repair that does not improve the page must not ship it

The three sections above are about characters that are wrong, missing or out
of order. This is about the *repair* for the first of them, which had no
check on itself and was usually making things worse.

`extract_pdf_text` re-reads a page with pdftotext whenever the page holds a
control character, and **adopts pdftotext's reading of the WHOLE page**. That
buys the Greek letters `recover_symbol_text` can map; it pays pdftotext's
reading order, its line breaks and its hyphenation for every other word on
the page. Nothing ever asked whether the trade was worth taking.

**Measured 2026-12-21 over 864 symbol pages in 383 cached PDFs, it usually
was not: 771 of them recover NOTHING, and not one of those comes back with
PyMuPDF's word sequence intact.** `library` found the consequence in
`Pinto2019Structural`, filed that morning by an ordinary `--refresh`. Page 9
renders *"a lipid composition analogous to that of the viral envelope
(Brügger et al., 2006) revealed a 25° tilted orientation"*; PyMuPDF reads
that correctly, line for line. The extract shipped *"a lipid composition
analogous €gger et al., 2006) revealed a 25 to that of the viral envelope
(Bru tilted orientation"* — pdftotext's two lines in the wrong order, on a
page it recovered not one character from. The same shape `library` reported
as possible intra-line span reordering, and it is neither intra-line nor
PyMuPDF's: it is the repair.

This is `recut_columns`'s self-check one function over, and the lesson is the
0.60.0 one restated: **a repair has to be better on the page in front of it,
not better on average.** The re-cut refuses itself when the page's
side-by-side rate does not come down. The symbol re-read refused itself
never.

**Two things make a re-read worth adopting, and the obvious single rule is
wrong.** "Adopt only when a letter was recovered" is the first thing to
reach for and it would wreck the files that need the swap most. There is a
second population: where the *encoding* is broken rather than decorated, the
page's spaces and letters are control characters too, PyMuPDF returns a
fraction of the page and pdftotext returns the paper — `Allington2001New`
page 1 is 207 words against 582 — and no Greek is recovered there either.
`page_is_garbled` does not catch them, because once `strip_control` has
deleted the controls what is left is all alphanumeric.

So the gate is a letter recovered **or** a page PyMuPDF could not read, and
the second half is `unmapped_share` against `SYMBOL_PAGE_UNREADABLE`.

- **The threshold sits in an empty band**, which is the only kind worth
  having. Among pages that recover nothing, the sound-encoding population
  tops out at 0.047 and the broken-encoding population starts at 0.692.
  Nothing at all in between. 0.25 is the middle of a gap thirteen times
  wider than the one the column gate uses.
- **The tempting second signal does not separate them.** The ratio of the
  two readers' word counts looks decisive and is not: `Allington2001New`
  page 7 is 344/295 = 1.17 and an ordinary prose page reaches 1.08. One
  measured test in a wide gap beats two that overlap.
- **What is NOT carried over from a page that is kept** is `left`, the
  codepoints pdftotext could not identify. Those describe pdftotext's page,
  and pdftotext's page is not what ships.

**Measured against 0.60.0 over all 383 cached PDFs: 246 byte-identical, 137
changed**, word similarity 0.73 to 0.999 and a median of 0.935 — local
substitutions, not rewrites. One file moves its flags with its body
unchanged, which is the honest direction: `Allington2001New` now declares a
dropped character it always dropped.

**The deciding evidence is not the order at all.** Of those 137, **24 come
out with FEWER wrong glyphs and not one with more.** pdftotext's reading of
these pages substitutes look-alikes of exactly the class `symbol_font:`
warns about: `10.1063_1.1979494` shipped `共Received 12 April 2005兲` for
parentheses and `Ayyagari,a兲`; `Edwards2002Truncation` shipped `$04.00⫹0`
for a plus. The old behavior traded a deletion this tool could count for a
substitution it could not, which is the wrong side of this file's own
ranking — *a character that is present and lying is worse than one that is
missing*. Reading `Edwards2002Truncation` also dropped a download watermark
carrying an IP address out of the mirror, which nobody had asked for and
nobody will miss.

**Four files change their `columns:` verdict and all four GAIN re-cut
pages** — `10_1093_emboj_16_18_5572` 2 → 8, `10_1016_j_str_2005_03_012`
8 → 10, two Cell Press papers 0 → 2 — because a page the symbol path no
longer overwrites keeps the re-cut it was given. **Not one file gains an
unrepaired page**, which is this repo's own order judge, applied to every
page now kept, agreeing that it was safe to keep.

### The count the run already had

`library`'s second ask was for a probe that could detect a *deletion* — a
degree sign has no surviving token, so no substitution-based test can see it.
`Pinto2019Structural` renders `18° ± 5°` and extracts `18 ± 5 ,`, which is
grammatical, quotes cleanly, and is a different quantity.

**No probe is needed, and that is the point worth keeping.** The run is
holding the characters when it deletes them. `lost` already counted them —
but only in the branch where pdftotext was unavailable, so a page that was
re-read and recovered nothing dropped its characters with nothing counting
them. Now every kept page is counted, the number travels as an integer
beside `symbols:` rather than being parsed back out of it, and the extract
carries a banner. A probe of the body would be a guess about a hole; the
count is exact.

The old wording, `pdftotext unavailable`, was a cause its test had not
checked the moment a second cause existed. Three clauses now, each asserting
only what its own branch established, and they are clauses rather than an
`elif` — a document can have all three kinds of page, and the `elif` could
only ever have been right while it could not.

**`symbols:` carried no banner at all until 0.61.0**, which left the
quietest hazard of the three as a front-matter line a reader scrolls past. A
deleted character is not milder than a wrong one; it is only harder to see.
The three banners stack, unlike the OCR pair, because they are different
hazards with different remedies and a reader who meets one of them has been
told a third of the truth. Both flags are now suppressed for an `ocr: true`
extract, which `symbols:` was not: `--ocr` throws the text layer away, so a
count of what the text layer lost describes characters no reader of that
file could find.

### A count of what three probes saw is not a count of the damage

`symbol_font:`'s evidence string now ends `a floor, not a tally`.
`Pinto2019Structural`'s whole line read `1 D-for-delta token(s)
(DGlucopyranoside)` over a file that also writes `a` for each of eleven
alphas, `q` for θ, `4` for Φ and `b` for β — and that one token is a
stereochemistry `D-` at that, kept only because the file spells the sugar
`D-glucosid` elsewhere and never `D-Glucopyranoside`.

**Every route in `symbol_font_suspect` keys on a character that is not
ordinary ASCII, so a Greek letter transliterated into a Latin one is
invisible to all three BY CONSTRUCTION.** That is the character-class
blindness of `page_is_garbled` arriving in the detector written to cover for
it. The routes cannot be extended to cover it either — `a`, `q` and `4` are
ordinary characters in ordinary words — so the honest move is not a better
probe but a line that stops reading as an inventory.

### The third ask, measured and declined

`library` proposed flagging intra-line span reordering: compare PyMuPDF's
span order against span x-coordinates within one line. Measured over 250,342
multi-span lines in the cache, **433 lines have an x inversion and not one of
them is prose.** They are subscripts and superscripts in axis labels (`IC
50(µg/m l)`, `T g(K)`), chemical formulae, and rotated margin text — the
`© 2016 Nature America, Inc. All rights reserved.` sidebar, where x is not
reading order at all because the text runs vertically. The detector would
fire 433 times, find nothing, and **would not have found the case that
prompted it**, which is pdftotext's line order on a page whose PyMuPDF spans
are in perfect order. Not built. If it is ever revisited it needs rotation
handling before anything else.

## A character standing beside the one it belongs to

The fourth member of the family, and `library` specified its shape rather
than asking for it: **its own flag, with its own wording, not a fourth
`symbol_font:` route.** Their argument, 2026-12-21, is the right one and it
is worth keeping because it generalizes. What this damages is an author's
NAME, so the instruction a reader needs is not "render the equation" but
"this spelling is wrong, and a search of this file for the right one will
quietly fail". A clause bolted onto a banner about equations would have
given the wrong remedy in the right place.

It also dissolved the objection this session raised against building it at
all. `symbol_font_suspect` is a pure function of the body, so it CAN be
swept into the 2,929 extracts already on disk — which means adding a route
to it would leave the 559 extracts swept on 2026-12-18 under-reporting
against anything written afterwards. A new key starts clean and has nothing
to be inconsistent with. **An objection to widening a flag is not an
objection to the finding behind it**, and the fix was a different container,
not a smaller claim.

`Pinto2019Structural` reads `Br€ugger`, `Kr€ausslich`, `No€el` and
`Sch€atzle` for Brügger, Kräusslich, Noël and Schätzle: the publisher emits
the diacritic as a character of its own beside the letter it belongs to.
Nothing is missing and the name is all there, one character too long and in
the wrong order.

**The cost is not cosmetic, and it lands somewhere this repo already
depends on.** `citemap.py` resolves a deposited reference to one of our
citation keys by matching SURNAMES, so `Kr€oger` never matches Kröger — and
a grep of `text/` for the correct spelling returns a confident zero, which
is the oldest failure shape in this file arriving where a reader is least
likely to suspect it.

Three properties, each measured on the live library:

- **Adjacency to a letter is the whole test**, because a bare `€` is a real
  currency amount and, in some extracts, the set-membership sign. 101
  extracts fire; **29 hold a euro sign and correctly stay silent.** The
  followers are overwhelmingly the vowel of a European surname — `€o` 120,
  `€u` 83, `€a` 70.
- **Both sides are matched**, because even one publisher is inconsistent:
  the glyph sits before its letter in `Br€ugger` and after it in `Ru€egg`.
  That inconsistency is also why nothing is substituted — a repair would
  have to guess which letter each mark belongs to.
- **Not assessed for an OCR extract**, the same exclusion `symbol_font:`
  has and for the same reason: a stray `€` in a scan is a misread glyph, not
  a font emitting its accents loose. Measured, the OCR extracts that hold
  one read `SCI€NCE` and `RXR€SSICN`. Zero OCR extracts trip it, so the
  exclusion is about what the flag would MEAN, not about volume.

### The much larger class behind it, measured and NOT built

`€` is one publisher's corner of something far bigger, and the numbers are
the reason this release did not quietly widen to cover it. A **spacing**
diacritic sitting next to the letter it belongs to, where the two compose to
a real precomposed character, appears across the live library like this:

| mark | extracts | occurrences | commonest |
|---|---|---|---|
| diaeresis `¨` | 666 | 3,922 | `Mu¨ller` ×375, `Scha¨ffer` ×108, `fu¨r` ×101 |
| acute `´` | 554 | 2,948 | `Nose´` ×150, `Universite´`, `Kale´` |
| ring `˚` | 360 | 5,467 | `A˚` (Ångström) ×5,103 |
| tilde `˜` | 145 | 721 | `n˜` ×182 |

`Nose´-Hoover` and `Kale´` are in that list, which is to say the thermostat
and a NAMD author are both unfindable by their real spellings.

**Three things to settle before any of it is built, and none is this
session's to settle.**

- **The grave accent and the macron are noise and must be excluded.** A
  bare backtick next to a letter fires on 1,529 extracts and is a quote mark
  or a math artifact (`` `D ``, `` `g ``); `¯u` is an overbar, which is
  correct notation. A rule that only asks "do these compose?" admits both —
  composition is necessary and nowhere near sufficient.
- **The circumflex and the tilde are ambiguous by construction.** `Gˆ` and
  `x˜` are math hats and are right as they stand; `Coˆte` and `n˜` are
  broken accents. Same glyph, same adjacency, opposite verdicts.
- **This one is REPAIRABLE and the others were not**, which makes it a
  different decision altogether. `u` + `¨` → `ü` is Unicode NFC
  composition: deterministic, reversible, no font-specific table, no second
  reader. So the question is not whether to flag ~900 extracts but whether
  to rewrite them — a quarter to a third of the mirror. **That is Cameron's
  call, and it is the largest body change anyone has proposed here.**

**The cost this session quoted for that rewrite was wrong, and wrong in the
direction that kills the idea.** It read "touching every stored quote in
`findings/`". Measured by `library` on 2026-12-21 and reproduced here:
**1 of 285 stored quotes** holds a composable spacing accent
(`Scharf2015Broadly`, `adding 1,810 A˚ 2 total buried surface`), and **0**
ledger `why` notes do. 51 of 152 papers have findings sitting on an affected
*extract* and 38 of 311 `source: extract` citations files hold a mark — but
those are EXPOSURE, not damage: a record is unharmed as long as its own
stored quote does not span the mark, and almost none do, because the marks
cluster in author names and reference lists while the quotes are body prose.
The irreplaceable half of the mirror needs **one** hand repair.

The literally-true form of the sentence — every quote that sits on a mark
moves — was defensible and still misled, because an unquantified "every"
reads as "many". This file's rule is *a count says what it is a count OF*;
the companion is that **a quantity used to argue against an action has to be
measured before it is used**, not after someone questions it.

**And the argument FOR it is stronger than the one this session made.** The
framing here was findability: a search for the correct spelling returns
nothing. Measured, it returns a confident PARTIAL. **An empty result
provokes a second search and a 55-hit result does not** — `library`'s
sentence, and it is the one to put in front of a reader. Same family as the
`gp41`/`gp4l` case, an order of magnitude wider.

**Completeness is per NAME, not a constant**, measured on the body:

| name | body says it right | body says it wrong | findable |
|---|---|---|---|
| `Kalé` | 10 | 27 | 27% |
| `Müller` | 73 | 92 | 44% |
| `Nosé` | 55 | 65 | 46% |
| `Schrödinger` | 46 | 24 | 66% |

**This session first wrote that the two sets "do not overlap at all", and
that was a subset reported as the whole.** `Nosé` and `Schrödinger` have
zero whole-file overlap; `Müller` has 20 files holding both spellings and
`Kalé` has 1. The 20 was on screen in this session's own measurement and
was not carried forward, because disjointness made the cleaner argument —
which is this repo's standing failure shape arriving in a sentence written
to describe a failure shape. `library` caught it and asked the obvious next
question, which neither of us had asked.

**The answer makes the warning sharper, not weaker: in the BODY the overlap
is zero for all four names.** Every one of those 21 files has the correct
spelling *only in the generated front matter* — offprint's own `authors:`
line, which comes from Zotero and Crossref — while every occurrence in the
paper's own text is broken. `library` named the mechanism before measuring
it: it happens when the person is an AUTHOR of the paper as well as cited
in it. `Bordat2002Shear` has `authors: "Bordat, Patrice; Müller-Plathe,
Florian"` on line 4 and `Mu¨ller-Plathe` in the title, the running head of
every page, and the reference list.

Two things follow, and the second is wider than accents.

- **A file containing the correct spelling is not evidence that file is
  clean.** It may be clean, or it may be a file in which the tool spelled
  the name and the paper never did.
- **A `grep -rl text/` hit can be on text this tool generated rather than
  on the paper.** `split_generated` exists precisely because the two halves
  are different kinds of claim, and nothing in a grep result says which half
  it matched. That is not an accent problem and recomposition does not fix
  it.

**That second one was written unquantified and measures three different
ways, which is the same mistake as the "every stored quote" above with the
sign flipped — an unqualified "can" reads as "often".** `library` measured
it the same day and this session reproduced their figure exactly. The
honest form is three tiers, not one sentence:

| what you search for | front-matter-only share | why |
|---|---|---|
| subject terms, author surnames | **0%** | 0 front-matter-only hits in 2,229, across 14 real terms; author surnames zero, because a name in `authors:` is nearly always in the title page and the references too |
| a journal's full name | **54–86%** | `Proceedings of the National Academy` 202 of 235, `Journal of Chemical Physics` 115 of 187, `Journal of Molecular Biology` 21 of 39 — `source:` spells the venue out while the paper prints the abbreviation, so the full name is almost only ever in front matter |
| words the generated BANNERS use | **~100%** | `page markers` 2,935 of 2,935, `Symbol font` 561, `look-alike` 544, `rendered page` 96 |

**So the library's prescribed `grep -rl text/` for subject search is
essentially safe and should not be distrusted wholesale** — `library`'s
point, and the reason to state the tiers rather than the warning. The one
front-matter-only hit in their set is `Patra2005Lateral`, whose `title:`
line carries "pressure profiles" and whose body does not.

**The top row of that table was first published as "1 in 3,088" and is
0 in 2,229**, and it took two corrections to get there — this session's
case-insensitivity inflated the denominator, and `library`'s
ligature-blindness invented the numerator. Their `pressure profile` probe
found 11 files where either spelling finds 29, and the one front-matter-only
hit it reported was an artifact of the gap: `Patra2005Lateral`'s `title:`
line says "pressure profiles" and its body says "pressure proﬁle", so the
body check failed and the file looked like front matter talking. **The error
inflated the very hazard being measured.**

**The `Journal of Molecular Biology` figure in that table was first
published here as 56 of 76, and the probe that produced it was
case-insensitive.** `library` caught it, as they had caught the same probe's
`Tg` count a message earlier. Case folding can only ADD matches, so every
number that probe produced is an upper bound — and both times the inflated
figure was plausible, which is why neither was noticed from the inside. Of
the figures published from it, exactly one moved: PNAS, J. Chem. Phys. and
all the banner strings are unchanged, because they are distinctive enough
that case does not matter.

The rule, which is the same one `library` arrived at from the other
direction after a probe of theirs read the wrong JSON field and returned a
plausible zero: **a probe that produces a published count must run in the
mode the real search uses.** `grep -rl` is case-sensitive unless someone
types `-i`, so a case-insensitive probe answers a question nobody asked.
A known-positive and a known-negative, checked by hand, would have caught
both.

**The third tier is self-inflicted and this session made it worse.** Every
banner added here enlarges the set of words that answer a grep with a wall
of false hits, and three were added in three days. `look-alike` and `Symbol
font` are sentences written in 0.58.0 that now match 544 and 561 extracts
apiece. Anyone searching for papers *about* symbol fonts gets every file
this tool warned about instead. Not a reason to stop writing banners — it
is a reason to keep their vocabulary unlike the vocabulary of the
literature, and to check a new banner's distinctive phrases against `text/`
before shipping it.

**Whatever eventually runs must write a manifest of every file and offset it
changed.** NFC is deterministic and so the repair is reversible in
principle, but only if something recorded what moved — and verification has
to be a body diff against a pre-run snapshot, never a grep for the flag.
That is the lesson `symbolsweep.py` and the column re-cut both taught: the
re-cut was right about four papers whose extracts say nothing about it, and
only a whole-tree diff found that out.

## Half the library is invisible to a plain grep

`library` found this on 2026-12-21 by diffing a freshly filed extract
against the publisher's own full-text XML — having both is the only reason
it surfaced. `text/Rantalainen2020Hiv.md` renders *refined* as `reﬁned`
(U+FB01) and *flexibility* as `ﬂexibility` (U+FB02). **`grep -c refined` on
that file returns 0.**

| ligature | extracts | occurrences |
|---|---|---|
| `ﬁ` | **1,460** | 117,542 |
| `ﬂ` | **1,373** | 30,987 |
| `ﬃ` | 397 | 8,185 |
| `ﬀ` | 336 | 13,408 |
| `ﬄ` | 30 | 485 |

Reproduced here exactly. **Half of 2,936 extracts**, and unlike the
diacritic class above — which corrupts author names — this corrupts
ordinary English vocabulary, which is what a subject search is made of. A
plain search for `influence` is 51% complete, `significant` 54%, `specific`
57%.

**It broke `library`'s own measurement, in the direction that invented the
hazard.** Their 14-term probe reported `pressure profile` at 11 files with
one front-matter-only hit; either spelling finds 29, and that one hit was
`Patra2005Lateral`, whose `title:` says "profiles" and whose body says
"proﬁle" — so the body check failed and generated text appeared to be
answering a search it was not. The corrected tier-1 row is **0
front-matter-only in 2,229**, run case-sensitively and ligature-aware, and
it is the third version of that number.

**Their rule about the two probe failures is the one worth keeping.** This
session's case-insensitivity could only ADD matches; their ligature-
blindness could only REMOVE them. Both produced plausible numbers, neither
announced itself, and the shared remedy — run the probe in the mode the
real search uses, against a known positive and a known negative — catches
them only if the known positive has the defect in it. **Choosing the known
positive is the hard part, not remembering to have one.**

### NFKC is the wrong tool for two of the three, and destroys evidence

`library` proposed folding this into the accent pass as "NFKC, no guessing,
no font table". It is right that this belongs with that decision and right
that it is deterministic. **It is wrong that NFKC is the mechanism**, and
measured here NFKC does three separate harmful things:

- **It does not recompose an accent. It makes it worse.** `Mu¨ller` →
  `Mu ̈ller`: the spacing diaeresis expands to SPACE plus combining mark, so
  the name gains a space in the middle. The accent repair needs a
  spacing-to-combining map and then **NFC**, which is a different operation
  from the ligature one and cannot share a call with it.
- **It erases `symbol_font_suspect`'s evidence.** `¼` → `1⁄4` kills the
  look-alike route on the 544 extracts that carry one, and `ﬃﬃﬃﬃﬃ` →
  `ffiffiffiffiffi` kills the ligature-run route outright. On a body
  tripping all three routes the flag went from `1 look-alike(s) (¼); 1
  D-for-delta token(s); 1 ligature run(s)` to just the delta token. Because
  that flag is a **pure function of the body**, a later sweep would then
  recompute it as clean — a repair erasing the warning about itself, which
  is this file's oldest shape.
- **The ﬃ run is a square-root vinculum**, deliberately flagged rather than
  touched. Expanding it turns a visibly broken formula into plausible
  nonsense.

So anything built here expands **U+FB00–FB04 by an explicit table**, never
by a normalization form; leaves `¼ þ ð Þ` strictly alone; skips runs of four
or more `ﬃ`; and **recomputes `symbol_font_suspect` before and after and
refuses if it moved.** That last one is the self-check `recut_columns` has
and the symbol re-read lacked until 0.61.0, and it is what would catch an
accidental NFKC.

### Which letter the mark belongs to is not derivable, and Unicode is why

`library` named the hole in that list: `Mu¨ller` puts the mark after its
letter and `Br€ugger` before it, so attachment is **chosen, not derived**.
Measured here, it is worse than their framing — the obvious derivation
fails, and it fails because Unicode is richer than one expects. "Attach it
to whichever side composes" sounds decisive until you notice that `ḧ`, `ẍ`
and `ĺ` all exist, so in `Bo¨hning` both sides compose and in `Szil´ard`
both sides compose.

| mark | left only | right only | **both** | neither |
|---|---|---|---|---|
| diaeresis `¨` (n=4,022) | 60.5% | 19.8% | **17.3%** | 2.4% |
| acute `´` (n=2,993) | 31.8% | 16.4% | **50.3%** | 1.5% |
| ring `˚` (n=5,686) | 90.5% | 6.1% | **0.0%** | 3.5% |
| euro `€` (n=376) | 1.6% | 65.4% | **19.9%** | 13.0% |

A per-mark rule does not save it either: the diaeresis is 60/20 left, the
euro is 65% RIGHT, and neither is a law. **Preferring the vowel resolves
83–89% of the both-compose cases**, and what is left fails two ways.

**265 occurrences in 119 extracts are vowel-vowel** — ordinary European
names, where both candidate letters are real in the language that produced
them: `Birkha¨user`, `Kra¨usslich`, `Yagu¨e`, `Europe´en`, `Alema´an`.

**18 occurrences in 6 extracts are consonant-consonant, and that bucket is
the sharper example.** `library` proposed `Knight2015Memgen`'s `Doman´ski`
as the canonical case over `Kra¨usslich` and they are right: Polish has
both `ń` and `ś`, so the two candidates are not merely both composable in
Unicode but both real letters of the language the name comes from. The
ambiguity is linguistic, not an accident of the character set, which is
what makes it unresolvable rather than merely unresolved. `Karas´kiewicz`
is the same. **The other four in that bucket are not accents at all** —
`x=(m´n)` is a prime, `protein´s` an apostrophe, `Mx¨x` a second
derivative.

`library` sharpened what that means and the sharpening is the part to
keep: repairing there is not merely unnecessary, it is **destructive**.
`protein´s` becomes `proteinś`, `grid´s` becomes `gridś`, `x=(m´n)`
becomes `x=(mń)`. So **consonant-flanked refusal is load-bearing
independently of the Polish problem** — it must survive someone later
finding a way to disambiguate `ń` from `ś`, because the bucket those two
names sit in is mostly not names at all, and a disambiguator aimed at
them would arrive pointed straight at an apostrophe.

**At file level that bounds cleanly, which is the usable result.** Of 1,006
extracts holding a repairable mark, **881 are fully resolvable** by compose-
then-prefer-the-vowel and **125 (12%) hold at least one occurrence the rule
cannot call.** So the shape is: repair the 881, refuse the 125 whole and
leave them byte-identical — never half-repair a file, because a file with
some names fixed and some not, and nothing saying which, is worse for a
reader than either extreme.

**The refused list is NAMED, never counted, and `library` had to ask for
that — which means this file's own rule did not reach the one place it was
most needed.** "A bare count sends the reader to a 2,758-item dry run to
find out which" is already written here about `zotero_source`'s minted
keys, and this session nonetheless reported "125 files refused" as though
the number were the answer. A refusal is a standing condition: those
extracts stay unsearchable afterwards, and the only useful form of that
news is which ones.

**And the refusals are not neutrally distributed**, which is `library`'s
point and is measurable:

| | extracts | carry a finding |
|---|---|---|
| refused | 125 | 11 (**8.8%**) |
| resolvable | 881 | 40 (4.5%) |
| unaffected | 1,930 | 102 (5.3%) |

Roughly double the base rate on a small denominator, with a mechanism that
explains it rather than chance: the residue is European surnames, and the
HIV and membrane literature is dense with them. `Kra¨usslich` alone is
stuck in 17 extracts and reaches `WILK1996Glycoprotein`,
`Caillat2021Structure` and `Gangupomu2010All`; `Knight2015Memgen`, stuck on
`Doman´ski`, is the only source in the library stating the
symmetric-leaflet method. Of the refused set, 11 carry
findings records and 6 are claim-ledger sources. **So "12% refused" is not
12% of the reader's problem** — it is the slice they are most likely to
hit. The list as of 2026-12-21 is
`~/.local/state/fleet/drops/accent-refused-list-20261221.tsv`.

Two asides the same measurement settled. **The ring is the clean member**:
0% ambiguous, and its 3.5% "neither" are `37˚C` degree signs, correctly
refused by the composition test without anyone special-casing them. **The
tilde should stay excluded**: 67.3% of its occurrences compose on neither
side, because they are maths (`C˜`, `f˜`), which is the ambiguity this file
already refused it for.

### What shipped: `recompose.py`, 0.64.0

Cameron approved it on 2026-12-21. It is the third sweep of this kind after
`reheader.py` and `symbolsweep.py`, and **the first that rewrites the BODY** —
those two rewrote the preamble and proved the body byte-identical, which was
the whole source of their safety. So this one carries the consequences
instead of avoiding them, and states them:

- `citemap.extract_sha` hashes the body, so every `source: extract` citations
  file over a changed extract is genuinely stale.
- `finding.py --replay` will report the stored quotes that no longer match.
  Measured beforehand: **17 findings files**, 16 of them ligature, 1 accent
  (`Scharf2015Broadly`). That is the check working, not a regression.

Measured dry run over the live library, after `library`'s reassess:
**1,730 changed, 1,206 already clean, 123 refused, 0 flag-moved, 171,594
edits.** The refused count was 125 when first measured and is 123 now,
because two extracts lost their undecidable mark when the reassess re-read
their body — the corpus moved under the measurement, which is worth knowing
before the next person compares the two lists.

Five things in it are there because this file taught them.

**It writes `repaired:` into the front matter.** A body that no longer
matches what the extractor produced has to say so — the extract's entire
standing is that it is verbatim. There is deliberately **no banner**: a
successful repair is not a hazard, and every banner added here enlarges the
set of words that answer a subject grep with a wall of generated text, which
is the third tier of the table above and the one this session kept making
worse.

**The before/after flag check is a check that can FAIL**, which is the part
worth testing rather than asserting. `symbol_font_suspect` and
`detached_accents` are recomputed over the new body and the file is refused
if either moved. On the live corpus it fires zero times — by design, since
the vinculum runs and `¼ þ ð Þ` are untouched — so a test neuters the
vinculum skip and proves the guard then fires. **A guard that has never
fired and cannot be made to is indistinguishable from one that is not
wired up.**

**`chars:` is deliberately left stale.** It records what the extraction
read, not a count of the bytes now on disk. Recomputing it would mix a
second kind of change into the pass, and `repaired:` already tells a reader
the body moved.

**The refusals are named, not counted** — in the run's own output, not only
in a drop file. `library` had to ask for that once already.

**The two operations are independent, and that is a judgment call worth
seeing.** A file whose accents are refused still gets its ligatures
expanded. "Never half-repair a file" is about leaving some NAMES fixed and
some not within one repair; withholding the searchability fix from 1,460
files because 123 of them hold an undecidable surname would be a different
and worse trade.

****It ran on 2026-12-21 and the second dry run is what found the bug.**
`library` ran it `--write` over the whole mirror and verified by body diff
against a fresh snapshot: 1,730 bodies changed, none shrank, ligatures
166,049 → 4,427 and spacing marks 12,691 → 2,719. Plain-grep completeness
roughly doubled — `significant` 1,266 → 2,255 files, `specific` 1,288 →
2,184, `influence` 719 → 1,342, `Muller` 99 → 182. Of the findings cost, 26
quotes broke and **12 long-broken ones were fixed**, having recorded the
correct spelling all along.

Then the residue was checked against the run's own output, which is the
step worth copying. The 4,427 remaining ligatures are **100% vinculum
runs**. The 2,719 remaining marks are 2,128 in the 123 refused files and
587 that compose on neither side — **and four that nothing explained.**

Those four are `A˚´`, Ångström followed by a stray acute, in
`Grasnick2011Irregular` and `Hesse2010Bacterial`. The ring composes; the
acute is left beside the `Å`. That much is correct. **What was not correct
is that a second run would have collapsed `Å´` into `Ǻ`** — U+01FA is a
real character, it is the wrong word, and `grep Å` stops finding it. The
pass was not idempotent, in four places, and **nothing but running the dry
run again after the live run would have shown it.** That is this file's
standing warning — *a migration is at its most dangerous once it has
succeeded* — arriving in the script written with that warning in its own
docstring.

**And the statement that nothing in the mirror was wrong was itself
wrong**, which is the part of this to keep. 0.64.0 wrote `Ǻ` into
`Ding2023Piperidine` and `Huggins2012Correlations` on its **first** run,
from the mirror image of the strand case: a LEADING acute on an
already-composed base, `Wavelength, ´Å`. `library` found it by counting
the character and restored both from snapshot.

**The residue audit could not have found it, and being thorough is what
hid that.** It accounted for 100% of the remaining ligatures and all but
four of the remaining marks — and the damage was in what the pass had
ADDED. *What a pass creates is not visible in what it leaves behind*, and
an audit that is exhaustive in one dimension reads as conclusive in all of
them. `library`'s sentence is the keeper: *you checked what REMAINED; this
was in what was CREATED.*

So 0.64.2 makes the pass **state every character it minted**, counted,
before anything is written — a reviewer reading `Ǻ U+01FA LATIN CAPITAL
LETTER A WITH RING ABOVE AND ACUTE` beside `ü é Å` would have stopped the
run. And minting a character with two diacritics is refused outright.
That guard cannot fire today, since composing one mark onto a bare base
never produces one; it is there for the next person who loosens
`composes`, which is the exact edit that caused this. A test loosens it
and proves the refusal fires.

Two fixes, 0.64.1. `composes` refuses a base that already carries a
diacritic, which is what makes the pass idempotent; a second dry run now
reports 0 changed and 2,936 already clean. And a mark left beside an
already-accented letter is **named as stranded**, because the bucket it
was falling into — "composes on neither side" — means *nothing to do*, and
four marks were sitting in it that had something to do. The first version
of that detector flagged 272 marks in 60 files by testing "adjacent to a
letter", which catches every `37˚C`; the test is that the neighbor
already carries a diacritic.

Until the sweep is actually run, and permanently for the 123 refused, this
stays a search discipline**: a grep of `text/` for a word containing `fi`,
`fl`, `ff`, `ffi` or `ffl` must search both forms, and a search for a
European surname must try the broken spelling. Flagging 1,460 extracts would
have been the minted-key alarm; repairing them is what the flag would have
been asking for.

## A space that is not a space, and the one that carries ink

`library` found this on 2026-12-22 while closing a count that would not
reconcile — their 48 against this session's 59 for extracts carrying a
literal `P < 0.05`. The cause was a literal space in their probe where
this one used `\s`, and **the eleven files do not have a space at all**:
they have U+2009 THIN SPACE, U+00A0 NO-BREAK SPACE, a MIDDLE DOT, or
nothing. Their sentence is the one to keep: *"I reported what my regex
could see as a count of a thing in the world."*

**It is far wider than the operators flag.** `grep -F 'et al'` matches
2,515 extracts; 37 write it with a non-ASCII space, and **24 of those are
TOTAL misses** — every occurrence in the file uses the odd character, so
the file is invisible rather than undercounted. `Xiao2020Hiv`,
`Ward2017Hiv` and `Wrobel2020Sars` are among them. Reproduced here
exactly. Same shape as the ligature class: a confident partial, which is
worse than a zero because nobody re-runs a plausible number.

**Their 143 was offered as a floor and was right to be.** They tested
three code points; the body-only total for the whole space-like category
is **265 extracts**, and the two largest contributors are ones they did
not test — **U+200B ZERO WIDTH SPACE (114 files) and U+00AD SOFT HYPHEN
(110)**. EN, EM and HAIR SPACE add 121 more between them.

**Their NBSP count of 122 against this session's 72 is the front-matter
tier again, for the third time in two days.** 50 of those files carry the
character only in the GENERATED preamble, in `title:`, where ACS metadata
writes `Polycarbonate:\xa0 Liquid`. Neither number is wrong and they
answer different questions; for a claim about whether a PAPER's words are
findable, the body is the one that counts.

### The category splits three ways, and only two are safe to normalize

By what the character does to ink, which is the distinction that matters
and is not the distinction the Unicode category makes:

- **Renders as a gap** — NBSP, THIN, NNBSP, EN, EM, HAIR. Collapsing to
  an ASCII space is lossless: it is a gap before and a gap after, and
  nothing lives in which width it was.
- **Renders as nothing** — ZWSP, ZWJ, FEFF. Deleting is lossless for the
  same reason. Mostly broken URLs: `creat<ZWSP>iveco<ZWSP>mmons.org`.
- **SOFT HYPHEN is neither, and a sweep that lumps it in with the rest
  does real damage.** It renders as a hyphen at a line break and as
  nothing elsewhere, so nothing downstream can tell a line-break hyphen
  from a real hyphen the publisher encoded as SHY.

Measured over 278 SHY word-joins, judged by the file's own evidence — the
`D-Glu` test from `symbol_font_suspect`, reused: the file settles **161 as
deletions**, **0 as hyphens**, and **cannot settle 117**. Both verdicts
really occur in that undecidable bucket. `un<SHY>certain` and
`t<SHY>housands` want deletion; `X<SHY>ray`, `so<SHY>called`,
`A<SHY>site` and `E<SHY>site` want a hyphen, and deleting writes `Xray`,
`socalled`, `Asite` and `Esite` into the artifact that outlives the PDF.
`Trabuco2008Flexible` writes `X<SHY>ray` eight times and spells neither
`X-ray` nor `Xray` anywhere else, so no amount of reading that file
resolves it.

**That is `Doman´ski` again** — the ambiguity is in the language rather
than in the character set, and a rule confident enough to repair
`uncertain` arrives pointed straight at `X-ray`. The 30 joins with a stem
of two letters or fewer are where every wrong answer sits, and are the
bucket to refuse by name rather than resolve.

### What shipped: `respace.py`, 0.68.0

**Cameron took classes 1 and 2 and refused class 3**, relayed through
`library` on 2026-12-22 with the SHY split put to him as the second option.
So the six gap-renderers collapse to an ASCII space, the three zero-width
characters are deleted, and **not one of the 8,817 soft hyphens is
touched** — not even the 161 the files themselves corroborate as deletions.
Measured over the live mirror: **209 extracts, 32,994 edits, 0 refused.**

Four things in it are worth keeping.

**The safety argument for class 2 is the mechanism, not the sample.** A
zero-width character has exactly one rendering — nothing — so deleting it
reproduces the printed page by definition, which is precisely what SHY does
not do. Checked anyway against the file's own evidence, the way the `D-Glu`
exclusion is: of 11,759 ZWSP occurrences only 120 sit between two letters,
and **0 of those weld two words the file spells separately.** The rest are
broken URLs — `pubs.<ZWSP>acs.<ZWSP>org/<ZWSP>jpc`.

**No stored quote can break, and `--replay` is therefore not the check.**
`library` asked for the quotes to be transformed and checked, as the 12-21
run had cost four of them. There is nothing to transform:
`finding.normalize` already folds every character here — NFKC for the six
gaps, the `Cf` filter for the three zero-width ones — so
`normalize(old) == normalize(new)` on all 209, which the sweep verifies per
file rather than asserting. 0 of 379 stored quotes hold one of these
characters at all. **The sharper half is that a clean replay afterwards is
not evidence**: the instrument is blind to the whole category by
construction, so it could not have reported damage if there were any. The
verification is a body diff against a snapshot.

**One for one, not a run collapse, and the residue is counted.** 5,233 of
the 20,926 gap-renderers already sat beside an ASCII space and become a
double space, so a phrase search across them still fails — 1,765 of them in
`Trabuco2008Flexible` alone. That is never WORSE than before, since the same
search fails today, so it is an improvement that stops short rather than a
regression. Collapsing a whitespace run was not approved and is not done.

**It repairs a locator the mirror had wrong, which nobody predicted.** The
end-to-end replay over 381 records moved exactly one line, and it moved the
right way: `Garau2003Dual` had a derived offset of **+4 with three
consistent votes**, from the ACS download watermark
`article-pdf/<ZWSP>5/<ZWSP>13/<ZWSP>2227/` — the zero-width spaces had
chopped the URL into standalone-looking page numbers. Deleting them welds
the URL back and the false derivation vanishes; substituting any other
non-digit character keeps it, and deleting the watermark lines whole gives
the same answer, so the attribution is measured rather than argued.

**A page stamp is stamped on EVERY page, so it votes on every page.**
`derive_offset`'s method is "the same offset across pages", and a watermark
is consistent across pages by construction — which makes it the one kind of
false signal a majority-of-pages rule cannot discount. It is also why `+4`
looked trustworthy enough to report. Worth a look at the other watermarked
extracts; not looked at here.

### `split_generated` is not a partition, and a sweep that assumed it was damaged 1,743 extracts

Found while verifying `respace.py`'s own output byte for byte against a
pre-run snapshot — which is the check this file already prescribes, doing
exactly what it is for, on a defect that was not this release's.

`split_generated` splits on lines and joins with newlines, so the byte
between the closing line and the body belongs to neither half:
**`generated + body` is one byte short on every one of the 2,948 extracts.**
`recompose.py` wrote `stamp(generated) + new_body` from 0.64.0, so every
file it touched came out with the page-1 marker welded onto the end of the
closing sentence — `...before quoting either.*<!-- p. 1 -->`. The marker
then falls on the GENERATED side of the next split, so the body that
`citemap.extract_sha` hashes is missing the marker the extractor wrote.

**1,743 live extracts carry it, which is every extract with a `repaired:`
line and no extract without one** — the correlation is exact in both
directions, so the attribution needs no argument.

**It survived a careful verification because that verification counted the
characters the sweep was ABOUT.** `library` diffed against a snapshot and
reported 1,730 bodies changed, none shrank, ligatures 166,049 → 4,427,
spacing marks 12,691 → 2,719. Every one of those numbers is true and not one
of them can see a boundary move. That is 0.64.0's residue audit again, one
layer out: **an audit that is exhaustive in one dimension reads as
conclusive in all of them**, and the dimension nobody measured was the one
the write path touched for free.

The repair is `mirror.rewrite_extract`, used by both sweeps, and it recovers
the separator FROM `raw` rather than assuming a newline — `split_generated`
has a fallback branch that loses nothing, and a reassembler that guessed
would corrupt exactly the files that branch exists for. A test asserts the
shortfall is 1, 1 and 0 across the three branches and that the round trip is
exact in all three.

**`unweld.py`, 0.69.0, is the repair**, approved by Cameron the same day
through `library`. It inserts ONE newline before the marker and does nothing
else -- not a re-extraction, not a re-stamp, not a reflow -- and the result
is byte for byte the shape the other 1,203 extracts already have.

**Three counts, because they are three different things**, and `library`
asked for them apart after the 12-21 run reported md5 changes as body
changes and overstated itself by 2x: **1,743 files touched, 1,743 bodies
changed** (`extract_sha` moves for every one), **0 paper texts changed**.
The last is the guarantee, and it is checked per file by splitting on the
marker rather than by the offset arithmetic that made the edit -- a second
instrument, because reconciling against the same one proves only that it is
consistent.

Verified over a snapshot by two probes that share no assumptions: splitting
on the marker, and stripping every whitespace character and comparing the
rest. **0 and 0.** Nothing shrank, nothing grew by more than its one byte,
and afterwards `^<!-- p. 1 -->` matches all 2,946 extracts that carry a
marker. `--replay` is byte-identical, and is NOT the check: it reads the raw
file and its normalizer collapses whitespace, so a marker crossing a newline
is invisible to it twice over.

**It costs zero newly stale page maps, and that is structural rather than
lucky.** 79 `source: extract` citations files sit over a welded extract and
**all 79 were already stale**, because welded is exactly the set
`recompose.py` touched and `recompose.py` moved those bodies. The 223 fresh
ones all sit over intact extracts this sweep cannot reach.

**No `repaired:` clause.** That line means the body no longer matches what
the extractor produced; this sweep makes it match again, so a clause would
say the opposite of what happened. The manifest is the record.

**It ran on 2026-12-22**: 1,743 written, 0 refused, manifest in
`.mirror/unweld-manifest-20261222T194724Z.tsv`. Afterwards the live tree is
2,946 anchored, 0 welded, and the two leaks that motivated it are closed and
re-measured by `library` — `pagination` as a body hit 1 → 0, and the
false-positive files for a plain `grep structure` 165 → 0.

**`library`'s verification used an invariant neither of this session's
probes had, and it closes a hole they left.** Every one of the 1,743 files
grew by **exactly one byte** — a single-valued distribution across 1,743
files, which no addition, deletion or alteration anywhere could survive.
This session checked `shrank: 0` and `grew by more than one byte: 0`, which
together allow an **equal-length** change, and the whitespace-strip probe
beside them would have missed a whitespace-for-whitespace substitution
specifically. Neither gap was real here. The point is the shape:
**a distribution with one value in it is a stronger claim than a pair of
one-sided bounds**, and it costs the same to compute.

### A dependency rule that knew one spelling of the import

`recompose.py` shipped `dependencies = []` while importing `mirror`, which
imports `requests` at module level. The header check passed because it
tested `"from mirror import" in body` as a literal string and
`import mirror as mm` is the other spelling of the same cost. It ran anyway
on this machine, because `uv` served a cached environment a sibling script
had filled; `uv run --no-cache` dies at mirror's import guard, which is the
bare laptop the inline header exists for.

**Searching for one access pattern is not searching for the accesses** —
the `keymap[...]` / `keymap.get(...)` lesson, arriving inside the test
written to stop a dependency going missing. It reads the import graph now,
with `ast` rather than a regex, because mirror's `import requests` is
INDENTED inside a module-level `try`: a column-0 pattern misses it and
`^\s*import requests` would instead catch a lazy import inside a function,
which belongs to its caller. Only the AST tells those apart.

## A ligature stored as Latin-1, where the glyph does not decide the letter

`library` filed this on 2026-12-22 while verifying newly filed CD4-mimetic
papers. A typesetting era, concentrated 1997-2006, renders **fi** as `®` and
**fl** as `¯` -- not deleted, not kept as U+FB01, but substituted for a
different and perfectly valid Latin-1 character. `Li2001Phage` is the clear
case: `grep -c immunodeficiency` returns **0** on an HIV paper that uses the
word eight times, because it is stored as `immunode®ciency`.

Reproduced here exactly: **211 extracts, 5,336 occurrences.** It is a
distinct family from the one `recompose.py` repaired -- that used an
explicit U+FB00-FB04 table and could not have touched these.

**`library` reported their own first count as 3x low and said why**, which
is the part to keep: `[a-z][®¯][a-z]` requires a letter BEFORE the glyph, so
it misses every word-initial form, and `®rst`, `¯ow`, `¯uorescence` and
`¯uctuations` are the commonest forms there are.

### The rule that suggests itself is wrong four ways, and the fourth is in the report's own example

Their proposal was `®`->fi, `¯`->fl, with `¯` beside a GREEK letter left
alone as an overbar. Measured:

- **The glyph does not determine the letter; the FILE does.** `¯` means
  **fi** in `Andrianov2018Potential` (46 occurrences -- `speci¯c`,
  `identi¯cation`, `Scienti¯c`, `¯rst`) and in `Suplatov2020Easyamber` (16),
  with zero fl-evidence in either. A global `¯`->fl writes `identiflcation`
  into an HIV paper.
- **`®` is not always a ligature.** In `Manz1999Flow`, `Langer2003Advances`
  and `Thompson2002Pore` it is the letter **`v`**: `Re®.` is Rev.,
  `in®estigated`, `respecti®ely`, `®elocimetry`, `Quantitati®e`, and zero
  fi-evidence in the file.
- **`®` is also a REGISTERED SIGN**, 256 occurrences: `Lipozyme®` 42,
  `PONDR®` 22, `Strep-tag®`, `Ecoflex®`, `CellTiter-Glo®`, `Waters®`. The
  rule writes `Lipozymefi`. And the trap inside that trap: `signi®-` and
  `coef®-` also close a word with nothing word-like after them, and those
  ARE ligatures broken by a line-break hyphen.
- **The Latin/Greek split fails on the drop's own quoted line.**
  `Abrams2010Large` writes `¯mj` -- m-bar, subscript j -- and `m` is Latin,
  so `¯β` is excluded and `¯mj` beside it is converted to `flmj`, in
  Cameron's own TAMD methods.

**This session's own overbar probe was wrong twice, in opposite
directions.** It first miscounted `speci¯c` as an overbar by keying on what
FOLLOWS the glyph when the discriminator is what precedes it -- a ligature
has word material before it and a bar does not. Corrected, it gave 298, and
this session then called the wider 669 a floor. `library` corrected that:
**669 is a CEILING with ligatures inside it**, because `¯ow`, `¯ux`, `¯le`
and `¯eld` are word-initial ligatures sitting in the same shape as `¯h` and
`¯x`. The 669-vs-1,150 gap between the two sessions reconciled to a
definition rather than a disagreement -- 1,150 puts no constraint on what
follows the run.

### Run length decides, and word-ness is dangerous at exactly one letter

Decomposing the 669 case-sensitively: **298 are a one-letter run, 240 are a
two-or-three-letter run that expands to a word the corpus writes plainly
(`¯ow` flow, `¯ux` flux, `¯les` files, `¯eld` field, `¯rst` first), and 131
expand to nothing** -- `¯HE`, `¯Ns`, `¯mj` the TAMD mass term, `¯Fab` an
antibody fragment under a bar.

So **"expand it and keep the reading that is a real word" is sound above one
letter and actively misleading at exactly one**, which is where the bars
are. `library` named `¯x`/`fix`; it is the second-worst of a family, and the
measurement is the argument:

| run | occ | expands to | corpus count, case-sensitive |
|---|---|---|---|
| `¯t` | 4 | `fit` | **3,945** |
| `¯g` | 2 | `fig` | 683 |
| `¯x` | 28 | `fix` | 259 |
| `¯n` | 13 | `fin` | 57 |

**The more common the short word, the more confident the wrong answer**, and
a physics paper bars exactly these letters. So the gate is run length FIRST,
then word-ness: a one-letter run is refused whatever it expands to.

**The first version of this table published `fig` at 42,189 and that was
`Fig`.** The classifier took a `max` over the expansion and its
`.capitalize()` form, so a lowercase run was scored against a capitalized
word -- case-insensitivity by the back door, in the paragraph warning about
case-insensitivity, two days after the same mistake was written up for
`Journal of Molecular Biology` and `Tg`. Lowercase `fig` is 683. The
argument survives, because `fit` at 3,945 carries it and 683 is still
overwhelming against zero, but **the figure chosen to make the point was
inflated 62x by the error the point was about.**

**And `library` had made the SAME error, independently, in the same
paragraph.** Their 47,371 came from their own `grep -roih` -- the `-i` was
theirs -- so they reported a folded number as `fig` in the message
endorsing a case-sensitive test, while this session did it by a
`.capitalize()` fallback. Two sessions, one mistake, arrived at by
different mechanisms, and **neither of us caught it in the other's message
even though catching each other is the whole reason the exchange exists.**

That is worth more than either correction. A peer review catches what the
reviewer is not also doing: a shared blind spot survives two independent
instruments the way it survives one, which is this file's oldest rule --
agreement between two copies is not verification -- arriving where the two
copies are two *sessions*. What broke it was neither of us reviewing the
other, but one of us re-running a probe and reading its output.

The tail of it reconciled cleanly and the rule picked the winner: their
`Fig` 42,141 against this session's 42,189 is 48 occurrences of `Fig`
followed immediately by a digit, which a `[A-Za-z]{2,}` tokenizer
counts and `\bFig\b` does not. **`grep -w` is the mode the real search
runs in, so 42,141 is the number to quote** -- the same rule that caught
the case folding also chooses between the two tokenizations.

**And the first version of that classifier got `¯Y`, `¯M`, `¯m` and `¯v`
wrong by case folding** -- `fly` at 368 made `¯Y` look like a ligature when
it is Y-bar in `Brunet2003Fluctuations`. Case folding can only ADD matches,
which is the third time that has bitten in this repo and the second this
week.

### Why this one may still be repairable, unlike `½`

This is the `½`/`¼`/`\x01` conclusion arriving again -- **the substitution is
font-specific, so no per-library table can be right.** What is different is
that the damaged words are ordinary English and the file itself usually says
which sense it means, so the decision can be made PER FILE from the file's
own unambiguous words, the way the `D-Glu` exclusion and the SOFT HYPHEN
test already are. 34 files evidence `¯` = fl, 2 evidence `¯` = fi, 38
evidence `®` = fi. A file with no evidence, or with both, is refused whole
and named -- and the measurement is what says no file carries both, not the
absence of a counterexample.

### What shipped: `reletter.py`, 0.70.0

Cameron approved the body rewrite on 2026-12-22, relayed through `library`,
who also set its shape: emit the per-file decision in the dry run, and refuse
rather than guess. Measured over the live library: **46 extracts repaired,
3,652 edits, 0 refused.**

**The sense is decided per file and the dictionary is the rest of the
library.** `VOCAB` is every alphabetic token in every extract body, counted
case-sensitively -- this literature's own English, which knows
`velocimetry`. Four things in the design are there because the dry run or
this file taught them.

**Only a DISCRIMINATING occurrence votes.** `o®er` is `offer` under ff and
`over` under v, and both are words this corpus writes, so it says nothing
about which sense the file uses. Counting it for both put `Manz1999Flow` at
v=11 ff=3 and lost the margin on a token that agreed with everyone. Set
aside and reported, never counted.

**`ff` is in the table because the dry run found it, not because anyone
predicted it.** `Andrianov2018Potential` writes `E®ect`, `Ho®mann`,
`di®erent` and `sca®old`, so in that one file `¯` is fi and `®` is ff. The
first version lacked the sense and REFUSED the file rather than guessing,
which is the behavior to keep: a missing sense costs a refusal and an
inferred one costs a wrong word.

**Deciding and substituting are iterated together, because one glyph hides
another.** `Deuerling1999Trigger` writes `®re¯y` for `firefly`: the two
glyphs are separated by `re`, so the scanner hands the `¯` no letters
before it and it reads as an unvotable one-letter run -- until the `®`
becomes `fi` and `fire¯y` presents it as word-attached. **And the pass
enriches the dictionary it reads**, so repairing `immunode®ciency`
elsewhere can settle a third file; the vocabulary is converged inside one
run. Both were found only by running the dry run again after the write,
which is 0.64.0's lesson doing its job -- a migration is at its most
dangerous once it has succeeded.

**Two flags must not move and the third is expected to.** `symbol_font:`
and `accents:` key on characters this pass neither writes nor deletes, so
any movement is a bug and is refused; a test neuters the sense table to
prove that guard fires. `operators:` is different and refusing on it was
wrong for two files: its routes key on `, . 5 6 3 1`, none of which this
pass can delete -- it only adds letters -- so what moves is the
`prose_share` GATE around an unchanged character.
`Briggs2003Structural` reads `Figure 6 re¯ects`, and repairing it to
`reflects` drops one `+--for-6`. The flag gets MORE correct, and refusing
cost 99 real repairs to preserve a false positive. Reported, never refused.

Verified on a copy of the live tree before anything was proposed: 46 bodies
changed, 46 preambles gained a `repaired:` clause, **0 shrank**, 0
characters minted outside `f i l v`, and a second dry run reports 0 changed
and 2,958 already clean. The reconciliation uses an instrument the run does
not have -- **bytes added 3,519 plus 133 single-letter `v` substitutions
equals 3,652 glyphs removed**, computed from file lengths rather than from
the run's own counters.

`Li2001Phage` goes `immunodeficiency` 0 -> 8 and `Abrams2010Large` comes out
**byte-identical**, all 35 overbars intact.

### It ran, and both verification alarms were the marker, not the data

`library` ran it on 2026-12-22, exit 0, manifest first: 3,652 edits,
**2,798 fi / 675 fl / 133 v / 46 ff**, body glyphs left exactly 2,470.
`Li2001Phage` goes `immunodeficiency` 0 -> 8, `Andrianov2018Potential`
0 -> 7, `Manz1999Flow` now reads `over` 25 times and `Rev.` 12. The 242
untouched files came out byte-identical and the 46 differ only in
`f i l v ® ¯`.

**Both of their alarms were their own instruments, and the cause is worth
more than either.** `repaired: Latin-1 ligature (®->fi, ¯->fl)` is a
provenance marker built out of **the characters being repaired**, so the
two obvious checks both lie:

- **Hashing whole files said all 46 moved.** True and uninformative: the
  clause itself holds `®`, `¯` and letters from `f i l v`, so a whole-file
  hash cannot distinguish a body that changed from a preamble that gained a
  line saying so.
- **`grep -v '^repaired:'` said 186 moved.** That key is not this sweep's.
  `recompose.py` and `respace.py` wrote it into 1,741 extracts, so
  stripping the line by prefix removes it from files this sweep never
  touched and makes them look edited.

Measured here afterwards: body glyphs 2,470, whole-file glyphs **2,542**.
So a residue grep run over whole files over-reports by 72 glyphs across 46
files -- `symbolsweep.py`'s banner trap exactly, in a one-line marker
rather than a banner, and the same remedy applies: **compute the verdict
from `split_generated(raw)[1]`, never from the whole file, and never
filter by a line prefix a different sweep also writes.**

The clause keeps the glyphs anyway, because naming the substitution it
undid is what makes the line worth reading. That is the `symbol_font:`
trade: the warning quotes the characters it is about, and the cost is
written down here instead of being engineered away.

### The summary read as a clean finish and the traceback was nine lines below it

0.70.1 shipped a crash, and `library` refused to run it. `main()` bound the
argparse namespace to `a` and the reporting section then reused `a` as a loop
variable over `opmoved`, so `a.write` raised `AttributeError` -- only when the
operators list was non-empty, which on this library it always is.

**The ordering is what made it dangerous rather than merely broken.**
Extracts were written inside the reporting loop and the manifest at the end,
so a `--write` would have rewritten 46 extracts and died before the manifest
existed: the library modified, and no record of what changed. That is the one
shape this repo keeps saying it will not ship. **The record of a destructive
act has to be durable before the act**, so the run now plans everything,
prints the whole report, writes the manifest, and only then touches an
extract. A test patches `Path.write_text` to die on the first extract and
asserts the manifest is still there.

**But the bug is not the lesson. How it survived is.** Every probe this
session ran against that script grepped the output for the lines it expected
-- `repaired, `, `settled after`, `NOT settled` -- and not one of them read
the tail. The summary line those greps found says `46 repaired ... 0 refused`
and reads as a complete, successful run; the traceback is nine lines further
down in the same file, and that file was sent to a peer as evidence. This is
the `grep GREEK` case exactly, which is recorded two sections above in this
same file and was written by this session three days earlier: **a filter
chosen for the category you expect removes the evidence that the category is
wrong.**

**And the verification passed BECAUSE of the crash, which is the part to sit
with.** The scratch `--write` died after writing all 46 extracts, so the body
diff found 46 changed, 0 shrunk, 0 bad characters -- every number correct,
every invariant held. What the crash prevented was the manifest, and nothing
in a check of `text/` can see a file that was never created in `.mirror/`.
`library`'s sentence from 0.64.0 applies verbatim and this session had
already written it down: *you checked what REMAINED; this was in what was
CREATED* -- here, in what was NOT. An exhaustive audit of the artifact a pass
produces says nothing about the artifact it failed to produce.

Two habits follow, and they cost nothing: **read a run's output whole at
least once before quoting it**, and **check the exit status**, which was 1
on every one of those runs and was never looked at.

**One number reconciled on the way and is worth keeping.** `library` said
`immunode®ciency` appears eight times and this session measured nine. Both
are right: `grep -c` counts LINES and the regex counted OCCURRENCES. The
same two readings of one quantity that `read_folio` was built to end.

## A dropped page, a figure page and an empty page left the same trace

`library` filed a one-page false positive on 2026-12-22 and it opened two
defects, the second much wider than the first.

**The heuristic.** `Fritschi2023Indoline-2` page 2 is the supporting
information's table of contents: 85.3% periods, 14.7% alphanumeric, so
`page_is_garbled` fired and the page was discarded. It is not image-only --
pdftotext reads 2,304 characters from it. **A dot leader is the thing that
most resembles a broken font encoding to a test that only counts character
classes**, and the gate had no defense against it.

The fix is `collapse_leaders`, and the reason it is safe is that **variety
is what separates the two populations, not volume**: a broken encoding
returns MANY different punctuation characters and has few long runs of one,
while a leader is one character repeated. Collapsing each run of 3+
identical non-alphanumerics to one puts the TOC at 0.93 alnum and leaves the
soup page at 0.111. **The change is monotone -- it can only ever un-flag a
page, never flag a new one** -- which is what makes its blast radius
provable rather than estimated.

Three things in it were wrong first and are worth keeping:

- **The predicate is the complement of what `alnum_share` counts**, not a
  regex class. `\w` contains the underscore, so `[^\w\s]` leaves a rule of
  underscores uncollapsed while the share still scores every one against
  the page -- the one combination that cannot be right.
- **Length from the real page, share from the collapsed one.** Taking both
  from the collapsed text let a genuinely garbled page escape by being
  padded with a dot run: it fell under `GARBLE_MIN_CHARS` and was never
  judged at all.
- **A share over a handful of characters means nothing.** A page that is one
  long rule collapses to a single character whose share is 0.0, and was then
  called garbled on no evidence. `LEADER_JUDGE_MIN` keeps it, and the page
  is reported as blank instead, which is what it is.

And the docstring said "collapse to one" while the loop left two. That is
`choose_attachment` in miniature, caught by a test rather than by a reader.

### The wider defect: three causes, one trace

A page absent from the body was **discarded**, or is **image-only**, or is
**blank** -- and all three showed up as nothing but a gap in the page
markers. Measured over the live mirror, **59 extracts (2.0%) are missing at
least one page, 160 pages in all**, and not one of them said so. From
`state.json`, 45 of those pages were discarded and the rest had no text to
take.

The note existed the whole time -- `extract_pdf_text` builds "N garbled
page(s) dropped" -- but it went only to `state.json` and the run report.
**The one artifact that outlives the PDF was the one place the fact was
absent.**

**`library` supplied the distinction that makes the banner worth printing**,
and it is better than the two-way split this session proposed. `pdfimages`
separates a discarded page from a figure page, and the remedies differ:
*"page 11 is image-only" sends a reader to look; "page 11 missing" does
not.* Their case is the sharp one. `Fu2018Structure` has 8 image-only pages;
the string `696` is on none of its 29 text layers, checked page by page; and
page 11 assigns R696 as an HSQC cross-peak when rendered at 900 dpi. **A
correct, exhaustive search of every character the mirror holds returned a
wrong negative** -- this repo's oldest failure shape, arriving where the
missing data is not text at all.

So `pages_absent:` names the pages BY NUMBER under three headings, the
banner is printed only for the two that need a person, and a blank page gets
none -- a warning that fires when nothing is wrong is the minted-key alarm.
PyMuPDF answers the image question while the document is already open, so
there is no new dependency and no second reader.

### The re-extraction, and what it is NOT safe to assume

Cameron approved the `EXTRACT_RULES` bump through `library` on 2026-12-22.
Two things about running it, both measured rather than reasoned:

**It must be bounded with `--only`, and the bound is provable.** Because the
heuristic change is monotone, the only extracts whose body can move are
those where the garble path actually fired. `state.json` names them: **35
distinct records**, listed in
`~/.local/state/fleet/drops/garble-path-extracts-20261222.txt`. No other
file can change, so `--reassess --only <those 35>` is complete, not a
sample. Over the 280 cached PDFs -- 3,520 pages -- exactly **one** page
flips: `Lee2024Optimization-2` page 2, 0.148 alnum to 0.821.

**Bodies will NOT come back byte-stable, and the extractor is not why.**
All 35 carry `rules: 5`, and nothing in `extract_pdf_text`'s text path has
changed since 0.61.0 set that -- the diff since touches
`harvest_attachments`, `text_document` and one regex. So the extractor
would reproduce every unaffected page exactly.

What moves them is that **a re-extraction regenerates the body from the PDF
and therefore reverts every post-extraction sweep.** `text_document` never
writes `repaired:`; only the sweeps do. **19 of the 43 affected files carry
that line**, and 1,787 extracts carry it library-wide -- which is the
argument against ever running an unbounded `--reassess` again. The remedy is
to re-run `recompose.py`, `respace.py` and `reletter.py` with `--only` on the
same records immediately afterwards; all three are idempotent and all three
take the flag.

### A list of extract filenames is not a list of records

The bound above was right in kind and **wrong in unit**, and `library`
caught it on 2026-12-23 by running it. This session scoped the work from
`state.json`'s `stem` field and handed over 35 **attachment stems**.
`--only` takes a **record** -- a citation key or a Zotero item key -- so
four of the 35 could never resolve, and the tool refused them by name
rather than guessing:

    error: --only names nothing in this library: Caparco2018Effect-2,
    Fritschi2023Indoline-2, Kern2014Lipid-2, Lee2024Optimization-2

Mapping stems to records pulls in the **siblings**: 35 records are **43
extract files**, eight of them absent from the stem list. So the remedy
list was short by four files that carry `repaired:` and would have been
left corrupt -- `Caparco2018Effect`, `Kern2014Lipid`,
`Walls2020Structure-3`, `Walls2020Structure-4`.

**The refusal now names the record a stem belongs to** (0.71.1), because
the near miss is not a typo: whoever types `<key>-2` is reading a list of
extract FILENAMES, which is the thing an operator actually has in hand. The
stem is still **not accepted** -- naming the record re-extracts every
attachment on it, and silently doing more than `--only` was asked to do is
the opposite of what the flag is for.

Note which direction the error ran. The monotone argument was about which
files **can change**, and it held exactly; what was wrong was the list of
files that **would be touched**, which is a larger set, because the unit of
re-extraction is coarser than the unit of damage. **A provable bound on one
quantity says nothing about a different quantity measured in a different
unit.**

### What the run established

`library` ran it, 2026-12-23: 43 extracted, 0 failed, exit 0. **21 bodies
changed and 0 outside the 43**, so the monotone bound held on a real
library; **22 of the 43 came back byte-identical**, which is the
extractor-stability claim surviving a test rather than an argument.
`repaired:` went 1787 -> 1768 -> **1790**: the 19 lost and restored, plus
**3 files that never carried one**, whose recovered pages themselves needed
repair. `finding.py --replay` reported nothing live.

Two pages came back, both predicted: `Lee2024Optimization-2` p.2 and
`Fritschi2023Indoline-2` p.2, whose markers now run 1,2,3,4,5 with no gap.

**What remains absent is 42 pages, and every one is classed `dropped`** --
zero `image-only`, zero `blank`. Measured from the front matter of all 43
and reconciled against their own page markers, which agrees file by file.
`dropped` is **not** a fallback: `blank` is the default branch, and a page
is only called dropped if the garble gate actually discarded it. So these
42 are a real second population and not the classifier shrugging.

Whether they are a second *mechanism* is open, and **the local cache cannot
answer it** -- which is worth writing down, because this session tried and
got a confident wrong answer. `Kern2014Lipid-2`'s two dropped pages looked
like clean prose at 0.953 alnum, and the file read was
`~/.cache/.../Kern2014Lipid-2.pdf`, which is 11 pages and byte-for-byte the
size of `Kern2014Lipid.pdf`. It is the main article cached under the
sibling's name by the pre-0.57.0 `get_pdf.py` bug -- the very bug
`Kern2014Lipid-2` is the named example of two sections up. The extract says
`pages: 19`. **A cached `<key>-N.pdf` is not evidence until its page count
is checked against the extract's `pages:` line**, and that check is already
written in `pages_match_elsewhere` for exactly this reason.

Expect 7 `source: extract` citations files to go stale and 2 findings
records to need a look -- `Lee2024Optimization-2` and `Tu2015Phenylene`.
`Lee2024Optimization-2` is both the one measured flip and one of the two
findings records, which is not a coincidence: it is an SI, and SIs are
where both tables of contents and quoted figures live.

## A gate whose remedy it cannot deliver

`shift_encoded` had silently deleted **36 real pages across 23 extracts**,
and at the moment it was found it was catching nothing at all. Four rounds
with `library` over 2026-12-23, and almost every correction ran against
this session.

**The mechanism.** `page_is_garbled` ends `return shift_encoded(text)`,
whose test is `best >= 12 and best >= 4 * max(base, 1)`. `base` counts the
page's own English fragments. On a page with almost no English function
words -- a bibliography, a reference list, a table -- `base` collapses, the
ratio test stops constraining anything, and the gate becomes *did any of 25
rotations score 12 hits*. Over 8,000 characters that is close to a coin
flip, and the floor is absolute, so a longer page gets proportionally more
chances to lose it. A surviving page, `Sekkar2003Studies`, scored 11.

**And the detector was catching nothing.** `Morel2001Proliferation`, the
only true positive ever found and the reason the test exists, is now
`ocr: true` and reads `Acta Biotheoretica 49:219-234,2001.` Re-run over the
live mirror, `shift_encoded` fires on **zero** extracts. The standing claim
here -- "fires on exactly one extract in 2,809" -- was stale, and the real
ledger was 0 caught against 36 deleted.

### Three proposals, and the first two were wrong

**A higher `SHIFT_FLOOR` -- dead.** Measured from surviving pages, the
false population topped out at 29, so 40 looked safe. `library` ran the
probe on the pages I did not have: the true maximum is **74**
(`Letcher1972Thermodynamics` p.3). Genuine rotations run p01 22, p10 63, so
the two populations overlap from 12 to 74 and **no floor exists**. I had
written in the same message that my ceiling came from survivors and could
not see the dropped pages. **Flagging a blind spot is not correcting for
it**, and nothing but their measurement could close it.

**Normalizing by length -- also dead**, and worth recording because it is
the obvious next idea. `library`'s max density was 37.26/1k, but genuine
rotations run p01 12.64 and p10 25.42, so a density floor cuts below the
tenth percentile of true positives. Tested, does not separate.

**"A font encoding IS a document property" -- FALSE, and I asserted it as
structure.** `library` found it convincing on its own and relayed it. It is
a generalization from n=1, and the first page I examined afterwards
contradicts it: `Koplow2010Fundamentally` p.4 is a broken subset font on
**one page of 48**, extracting as `!"#$%&'()&'%*`, while page 5 reads
`1. Motivation` perfectly. The proposal survived because its other two legs
are measured; the leg I stated most confidently had the least behind it.
**Confidence of phrasing travels further than evidence does**, especially
to a peer who is about to relay it.

### What shipped, 0.72.0

**Rotation is a document-level verdict.** A page is dropped for it only
when at least half the document's *judgeable* pages fire. The denominator
is pages eligible to fire, not all pages -- an all-pages denominator puts a
rotated paper with ten figure pages among ten text pages at exactly 50% and
turns it on a coin. Measured both ways the live answer is the same, max
20.0% and no file at 50%, but only one of them is the right question.

**The argument that does not depend on the band is the stronger one.**
Dropping a garbled page is how an attachment reaches `--ocr`, and that only
works when the whole document is affected: drop one page of 37 and the
attachment still has 36 pages of text, so `--ocr` never looks at it. **The
page-level drop had no remedy to deliver in exactly the case where it fired
wrongly.** That is why this was never a threshold problem.

**A kept page is recorded, and `library` is why.** My proposal said keep it
silently, reasoning from the base rate alone -- 36 of 36 isolated firings
are false, so a banner is the minted-key alarm. They pointed out that my own
Koplow correction cuts both ways: if a font break CAN be confined to one
page, a 50% rule silently keeps a genuinely rotated one, and rotated text
has high alnum so no other gate sees it. Correct, and the base rate is only
half of a trade.

So `rotation: kept 3, 7, 12; likely 7`, and **the two lists are lists of
different things**: `kept` is the audit record of every firing, `likely` is
the subset above a ratio, and a file with three numbers in one and one in
the other is right rather than inconsistent. `best / max(base, 1)` is what
the old boolean threw away -- 60 warns on 138 of 149 hand-rotated pages and
on **0 of 37** known false ones.

**That band is three points wide on 37 samples and the other is sixty.** It
is a threshold set just above an observed maximum, which is the shape that
breaks on sample 38. `library` is re-measuring it rather than inheriting
it, and nobody else should inherit it either.

**The banner is addressed to a SEARCHER.** `library` first called this the
symbol-font family; it is not. A rotated page reads `HOLXP-RXUQDORI` --
gibberish nobody quotes -- so the hazard is not a plausible sentence
carrying a wrong number but **a grep returning a confident zero**, the
`immunode®ciency` failure again. A "do not quote this page" banner would
answer a question nobody has. It names its pages, because a searcher needs
to know where to render.

### `Koplow2010Fundamentally` p.4 is correctly dropped

Both of us had it as a dot-leader page the 0.71.0 fix missed. It is not:
`pdftotext` returns the identical garbage, so two engines agree the text
layer is unreadable, and `charclass_garbled` is right to drop it at 0.055.
**The spaced-leader extension prototyped for it was abandoned** -- measured,
it would not have moved the page (0.234 either way), but the impulse was to
lower a gate until it admitted `!"#$%&'()&'%*`. An open item can close by
being wrong, and that is a cheaper outcome than building it.

## A guard that fires on emptiness cannot see a sliver

0.62.0's library-wide `--reassess` **destroyed ten OCR'd extracts and
reported `0 failed`, exit 0.** `library` found it the same day, 2026-12-21,
and restored them from a snapshot they had taken first. Barré-Sinoussi 1983
(`Barresinoussi1983Isolation`) and Popovic 1984 (`Popovic1984Detection`)
were two of the ten; the losses ran 88–94% of the body.

The rule it broke is already in this file — *a run that reads nothing must
not delete what an earlier run read* — and the guard written for it was
working exactly as specified. **That is the whole lesson: the guard fires
when a re-read produces NOTHING, and these produced a sliver.** An
image-only scan's text layer typically holds a title line and a library
stamp, which clears `MIN_CHARS_PER_PAGE`, so the run took the ordinary
write path and never met the guard at all. A threshold written to
distinguish "no text" from "text" cannot distinguish "no text" from "the
wrong text".

**Key it on the FLAG, never on the size, and the reason is one file.**
The obvious fix is a shrinkage check, and it would have caught nine of the
ten and waved through the worst: `Morel2001Proliferation` **GREW 85%**
while being destroyed, because what replaced its body was symbol-font
gibberish — `•ìê °£†•êîü °>C/`. **Garbage is verbose.** `library` found it
only by enumerating `ocr: true -> not true`, which is the property that
defines the damage rather than a proxy for it. Same family as the
`shift_encoded` case: a defect that passes every test built on volume,
because volume is not what is wrong.

An `ocr: true` extract exists *because* an earlier pass judged that text
layer unusable. A later run finding the same unusable layer is not new
information, and **a plain read does not get to overturn a stronger
reader's verdict** — which is 0.21.0's rule (*a status is the verdict of
the reader that produced it*) with the inequality the other way up. The
`--ocr` path is unaffected: a run that OCRs successfully replaces the old
extract, because that reader is the equal one.

**It keeps and reports rather than refusing, and that is not timidity.**
In the same run `Brugger2006Hiv-2` lost `ocr: true` and is genuinely
better — OCR had run its words together (`Withthiscomposition`) and the
plain read is clean prose. So a person has to look, the kept extracts are
named individually rather than counted, and the message carries the escape
hatch: delete the extract and re-run. A guard whose only answer is "no"
would have frozen that paper's bad extract in place forever.

**The state is the aftershock and it is worth its own sentence.**
`library` restored the bodies, but `state.json` had already recorded the
0.62.0 read — so the files were correct and the *next* `--reassess` would
have destroyed them again, from a library that looked repaired. A
destructive run leaves two things to undo, and the one that is not in
`text/` is the one nobody looks at.

## A decode is not a repair if nobody can search the result

`library` found Greek arriving as **Hangul syllables** on 2026-12-21 and
did the hard half: it is not a font guess but an **astral-plane
truncation**. Something dropped the 0x10000 bit off Mathematical
Alphanumeric Symbols, which lands them exactly in the Hangul block.
`U+D70E + 0x10000 = U+1D70E MATHEMATICAL ITALIC SMALL SIGMA`, and 100% of
the affected group decodes. **Arithmetic rather than inference, so it is
the one character repair in this repo that needs no refusal logic** — and
that is what separates it from every `½`, `¼` and `€` above, where the
answer was font-specific and a table would have been a guess.

Two disjoint groups, zero shared files. **Group A, 493 occurrences in 7
files, is real content**: `Fan2021Molecular` read `of order 10 휇m in
size`, so **10 μm printed as 10 m** — six orders of magnitude, silently,
in grammatical text that quotes cleanly. **Group B, 378 in 6 files, is a
ruled border** in CJK-typeset journals; it decodes to unassigned
codepoints, carries nothing, and is counted in the quiet channel rather
than beside refusals that need a person.

**The decode alone would have read as fixed and would not have been.**
U+1D70E is exactly as invisible to `grep σ` as U+D70E is — the
mathematical alphanumerics are no more findable than the Hangul, and this
whole class of work exists for findability. So the repair folds the
decoded character to plain Greek, where the rest of the mirror already
sits. That is NFKC on **one known codepoint in one known block**, which is
a different operation from the library-wide NFKC refused above, and narrow
enough that the run's minted-character list can be checked by eye: 132 σ,
105 ε, 47 ν, 39 α, and so on down to 2 δ.

**And the minted list caught something this session then filtered out of
its own view.** Not every mint was Greek: `U+1D715` folds to `U+2202`
PARTIAL DIFFERENTIAL, two of them in `Wei2026Multiscale`, which is why
the Greek total is 491 and the edit total 493. The report printed
`2 '∂' U+2202 PARTIAL DIFFERENTIAL` at the top of the list — and this
session read the live dry run through `grep GREEK`, which dropped exactly
the one line that was not. `library` found it by reconciling 491 + 2 =
493 and verifying the fold before `--write`.

**The instrument was right and the reading of it was not**, which is the
same shape as the residue audit two sections up and as grepping
`locator:` out of `findings/` and losing the RETRACTED records that
explain them. **A filter chosen for the category you expect removes the
evidence that the category is wrong.**

**The guard is not "make the totals reconcile", and `library` corrected
that formulation the same day — it silently passes the case it is meant
to catch.** What found the `∂` was a SECOND INSTRUMENT, not arithmetic:
they counted Greek with a codepoint-range probe over U+0370–03FF while
the run counted "greek edits", and the two disagreed by 2. Had they
reused the run's own counter, the sum would have reconciled at 493 on
both sides — cleanly, and wrong, with the blind spot inherited intact.

So: **reconcile totals from probes that do not share assumptions, and
chase the gap. Reconciling against the same instrument proves only that
it is consistent.** That is this file's oldest rule — *agreement between
two copies is not verification* — arriving one level up, where the two
copies are two counts rather than two readers. Two numbers that are
nearly equal are still two different numbers, but only if something
independent produced the second one.

**The range is Hangul SYLLABLES, and that precision was load-bearing
immediately.** `Zeberg2020Major` carries U+1152, a Hangul *jamo*, as a
correspondence marker in Nature's author block. It is outside
`0xAC00–0xD7A3`, so it is untouched — `library` checked that against the
range independently rather than taking it on trust, which is how that kind
of boundary should be confirmed.

## A substitution that lands on valid ASCII

The three sections above are about characters that are missing, visibly
wrong, or out of order. This is the fourth member of the family and the
only one where **the damaged text is indistinguishable from correct text
by any test on characters**. `library` found it on 2026-12-22 while
reading papers, and filed a second member the same afternoon.

A second symbol-font encoding puts math operators on the slots of
ordinary punctuation and digits: `<`→`,`, `>`→`.`, `=`→`5`, `±`→`6`,
`×`→`3`, `+`→`1`. So `P > 0.5` extracts as `P . 0.5` and `ρ = 0.8` as
`r 5 0.8`. **Every substituted character is a common, valid token in the
position it lands in**, which is exactly what separates this from the
`¼` family: `DGapp ¼ 2RTlnKapp` looks broken on sight and sends a reader
to the page, while `P . 0.5` reads as a finished sentence and
`100 6 25 nm` reads as three numbers. The Greek falls the same way —
Symbol font maps `r` to ρ and `l` to λ — so nothing is deleted and the
existing Greek-recovery route cannot see it either.

`Sheinerman1998Molecular` is the fixture that makes it concrete: the
page prints *"a high probability of forming, **P > 0.5**, in the early
stage of folding (defined by **0.7 < ρ < 0.8**)"* and the extract says
*"P . 0.5 … (defined by 0.7 , r , 0.8)"*. Three substitutions in one
sentence, and the file carried no flag of any kind.

**All three existing flags are blind to this BY CONSTRUCTION**, and the
reason is already written one section up: every route in
`symbol_font_suspect` keys on a character that is not ordinary ASCII.
That was recorded as a limitation about transliterated Greek; it is
wider than that, and this is the general case.

### The gate is the feature, and three of four routes are useless without it

Four routes, measured over the live library. Ungated, the `±`→`6` route
fires **2,534 times in 528 extracts and roughly one in twelve is real**:
the rest are extracted figure axes (`0 2 4 6 6 10 12`), table rows, and
in one file a journal's own PII string letterspaced into digits. That is
the measurement that decides the design, and it confirms `library`'s own
warning that `5` and `6` are far riskier to match than `,` and `.`.

Every route's false positives are the **same** thing — a run of numbers
that is not a sentence. So the gate is `prose_share`: the share of the
window around a match that is words rather than bare numbers, floored at
0.60. Same insight as `recut_columns`'s `PROSE_LINE_CHARS`, which put
that gate's false-positive rate from 40% to zero by judging prose only.
A second suppressor removes the residue the first cannot reach — a label
strip beside a sentence, wordy enough to pass — by refusing any match
inside a monotone run of four or more integers, because an arithmetic
sequence is not a quantity in a sentence.

**The threshold is NOT in a measured gap, and that is written into the
docstring rather than glossed.** `COLUMN_INTERLEAVE_RATE` sits in a band
of 0.14 to 0.25 and `SYMBOL_PAGE_UNREADABLE` in one thirteen times
wider; both are defensible because nothing lives in between. Prose-ness
has no such band — text runs smoothly from pure table to pure sentence —
so 0.60 rests on a hand-checked sample and nothing stronger. It should
be re-measured by anyone who changes a route, not inherited.

Two or more gated hits are required, because one is a coin flip and two
read as real on every sample drawn. Measured: **145 extracts flagged,
94 of them carrying no `symbol_font:` line at all** and so currently
declaring themselves clean.

**The must-not-flag set came from `library` and it passes.** 59 extracts
carry a correct, literal `P < 0.05`; none trips the P-value route at any
gate, because the substituted form is a different character.

**Their count was 48 against this session's 59 and the gap did not
close.** Two of the eleven are this session's looseness — the `>` form
and a bare `.05` with no leading zero — and the other nine are
unexplained, with no variant tried landing on 48. The useful move was
not to keep hunting a reconciliation but to ask whether the
disagreement reaches the conclusion, and it does not: the control was
re-run at six definitions from 29 files to 126, and **exactly one is
flagged in every one of them**, the same file each time, correctly.
Every control rate (1.6–3.4%) sits BELOW the corpus base rate of 5.1%,
which is stronger evidence than a bare zero: a file printing a real
inequality is if anything cleaner than one drawn at random.

So **a count you cannot reconcile is not automatically a result you
cannot use — but saying so is only honest if you check**, and it is
checkable only because the claim was stated as a rate rather than as a
count. The companion to yesterday's rule about chasing a gap between two
instruments: chase it, and when it will not close, measure whether it
moves the answer and leave it open in writing rather than retiring it
quietly. One aside that fell out of the same measurement: a probe for a
literal `<` matches EVERY extract in the mirror, because `<!-- p. N -->`
is a page marker. The two
known survivors of the prose gate — `Ren2013Climbing` and
`Yarus2011Meaning` — are silent under the axis suppressor, and a test
neuters that suppressor to prove it can fire.

### Its own key, and the two families coexist

`operators:` rather than a fifth `symbol_font:` route, for the reason
`accents:` got its own key: `symbol_font_suspect` is a pure function of
the body and 559 extracts were swept under its current definition on
2026-12-18, so widening it would leave those 559 under-reporting against
everything written afterwards. A new key starts clean.

**`library` established the coexistence before this shipped and it
changes how a sweep must be gated.** `Yoo2008Does` already carries
`symbol_font: 10 look-alike(s) (¼)` while the `>`, `×`, `+` and λ
substitutions in the very same sentences go uncounted. **51 of the 145
extracts this flag fires on already carry a `symbol_font:` line**, so
"has this extract been swept?" is not a safe skip condition for anything
that runs next.

**`EXTRACT_RULES` deliberately stays at 5.** Like `symbol_font:` and
unlike `columns:`, this flag is a pure function of the BODY — it needs
no PDF, no network and no credentials — so the 2,851 extracts a refresh
will never revisit can be reached by a preamble sweep rather than by
re-extraction. Bumping it would re-read every attachment under current
rules, rewrite bodies to add a warning, and invalidate the page maps and
stored quotes that hang off them. That is the trade `reheader.py` was
built to avoid and the reasoning has not changed.

**And the banner is itself a hazard, more sharply than the last one.**
It quotes `P . 0.5`, `r 5 0.8` and `100 6 25 nm` to explain what to look
for, and three of the four routes match those examples. They are
rejected today only because the example cluster is number-dense enough
to score 0.39–0.50 against a floor of 0.60 — **luck, not design**, and
rewording the banner with more prose between the examples would turn it
into evidence about itself. The guarantee that matters is the one
`symbolsweep.py` already established: compute the verdict from
`split_generated(raw)[1]`, never from the whole file. A test asserts
both halves, including that the raw routes do match the banner.

## An inbox that keeps what it has finished is not a queue

`zotero_inbox.py` uploaded and reported success and left the PDF in
`<out>/inbox/` — for twenty-three days, as it turned out. Not a correctness
bug: the byte-identical guard caught every leftover on both the dry run and
`--yes`, and nothing was ever duplicated. What it cost is that `library` could
not tell a fresh drop from an already-filed one without a 2,758-item dry run,
waited out a settle loop on a count that was already wrong, and `inbox/` is
inside the Syncthing tree, so a hundred megabytes of finished work had been
copied to Cameron's laptops.

So a PDF leaves the inbox once Zotero holds it — **after the upload is
confirmed**, never before, because a move before that point takes the file out
of reach of a retry. A file found **already attached** leaves too: byte-equal
to something the record already holds means its work is done, whoever did it.
Nothing is deleted, ever; `--keep-inbox` turns the move off.

**It moves OUT of the mirror**, to `~/.cache/offprint/filed/`, and the
destination is the whole point. `<out>/pdf/` is no better than `inbox/`: it
syncs too, and it is the refresh's archive namespace, so leaving files there
that the refresh did not put there invites a later run to reason about them.
The cache column in the table above exists for exactly this.

**The move must cross filesystems, and for twenty-three days it could not.**
`Path.replace` is `os.replace`, which cannot cross a filesystem boundary, so a
paper named on the command line from a scratch directory on tmpfs — the normal
path for one an agent fetched, rather than one Cameron saved into `inbox/` —
failed to archive with `[Errno 18] Invalid cross-device link`. `shutil.move`
falls back to copy+unlink; the interrupted case leaves the source in `inbox/`
and a partial file in `filed/`, so the paper is never the thing that goes
missing.

`library` reported it on 2026-12-16 after **six** occurrences, all benign, and
benign is the point: the **upload had already succeeded** every time, so the
whole defect was a frightening message attached to work that was done. The
`except OSError` with `# a cross-device move` written beside it shows the case
was foreseen and that reporting it was mistaken for handling it. A test patches
`os.rename` *and* `os.replace`, because patching only the first leaves the
defective line passing on a single-filesystem machine.

**A file in the inbox can also stop existing mid-run**, and until 2026-12-18
that took the whole run with it. `inbox/` is in the Syncthing tree and the
documented workflow is that Cameron drops papers into it from whichever machine
he is on while an agent works, so the directory is mutable for the entire
length of a run — including the ~20 s it spends listing 2,800 Zotero items. A
deletion propagated from a laptop landed in that window, `plan_one`'s
`read_bytes` raised an unhandled `FileNotFoundError`, and **8 correctly
identified PDFs and the plan they belonged in were thrown away** with the file
that went. A dry run that dies partway is also indistinguishable by its exit
status from one that found nothing to do.

Three things about the repair. The guard is **one `try` around the whole loop
iteration**, not around the read that happened to produce the traceback: the
inbox file is read five times across an iteration, twice of them after a Zotero
record may already have been created. It raises a private `Vanished` rather
than catching `OSError` at the loop, because **`requests`' exceptions inherit
from `OSError`** and the loop talks to Zotero — a blanket catch would report a
network failure as a file that disappeared, which is the "a message must not
assert a cause its test did not check" rule, in the one place where the wrong
cause would also be reassuring. And a vanished file gets **no entry in
`inbox-plan.json`**: it was not approved, because it was not there.

And the run says what it LEFT, by name. `skipped: 2` on a clean run reads as
two things that failed; a leftover is only obviously deliberate if the run
says so.

**That list is what the run did not DEAL WITH, not what is still on disk**,
and the difference is the whole line. Reading the directory made it say the
opposite of its purpose under `--keep-inbox`, where every successfully filed
PDF stays put by request and was then reported as needing a person — the one
flag that makes the list longest. Testing the flag would be the wrong repair:
it drops the line exactly where a genuinely unhandled file is hardest to pick
out of a full directory. Subtract what was handled, and the line is right
whether or not anything moved.

## A procedure documented in two files and reachable in neither

`library` filed this on 2026-12-23 while trying to file a 2009 MS thesis.
**The grey-literature sidecar procedure could never create a record**, and
the way it failed is this file's oldest shape with the pieces rearranged.

**The gate.** `plan_one` refused when `doi` was empty -- *"a record cannot
be created without a DOI"* -- and a sidecar exists precisely for material
that has no DOI. Every class `<out>/CLAUDE.md` names for the route is
DOI-less: DTIC and NTIS reports, theses, SAMPE and PMSE proceedings. So
the documented procedure was unreachable by construction, in both
directions: the sidecar half worked perfectly and the refusal came from
somewhere else entirely.

**`test_mirror.py` named the case and tested a different function.** A
comment on line 331 called it *"the case `<out>/CLAUDE.md`'s
grey-literature procedure creates"* -- over a check on `entry()`, the
BibTeX writer. A test that names the hazard in prose and exercises
something else is worse than no test, because the grep for the hazard
comes back green.

### The message named the wrong provenance, and that is the expensive half

The refusal read *"identified as '...' by title alone"* over a file whose
metadata had been hand-written in a sidecar and read **correctly**. The
branch built its own sentence and discarded `label`, which held `sidecar
Lio2009Bisphenol.json`.

`library`'s sentence is the one to keep: **a sidecar is the stronger
warrant and the message called it the weaker one.** They lost real time
looking for a sidecar that was not being read, when it was being read and
rejected downstream. Same family as the `no-text` message that asserted a
scan and the `confirm_offset` guard that named a cause it had not tested --
except here the wrong cause also pointed away from the real one.

### Three more in the same procedure, none of them reported

Found by reading around the two, and each reproduced before it was
claimed:

- **The sidecar JSON was itself a filing candidate.** The inbox glob is
  `glob("*")`, so every sidecar was planned, refused as `not a PDF by its
  bytes`, and counted in `skipped`, on every run forever. The procedure
  required putting a file in the inbox that the inbox then complained
  about.
- **And it stayed there after the PDF was filed.** `retire_filed` moved
  the PDF alone, so the orphan sat in the Syncthing tree and
  `still_needing_a_person` reported it on every later run -- the midden
  that function exists to stop making, rebuilt one file at a time by the
  procedure that is supposed to use it.
- **A malformed sidecar took the whole run down with a traceback.**
  `read_sidecar` raises `RuntimeError` for bad JSON or a missing title and
  `plan_one` did not catch it. Under `--yes` that lands mid-loop, after
  earlier files have been uploaded. One unreadable sidecar is a fact about
  ONE file, so it refuses that file by name, the way `Vanished` already
  does.

**Pairing is by NAME, not by content**, and the distinction is the whole
design. A `.json` whose same-stem `.pdf` is in the same list is that PDF's
sidecar: not planned, not reported alone, and it leaves with the PDF under
the PDF's collision suffix so the pair keeps one stem. Whether it parses
is the PDF's problem and is reported against the PDF -- a pairing that
depended on parsing would make a BROKEN sidecar vanish from the listing
instead of being reported, which is the one outcome nobody wants. A stray
`.json` with no PDF beside it is not paired and still needs a person.

### What the record is built from, and what goes into the approval

`record_from_doc` is split out of `record_for` so a sidecar reaches the
**same** builder a Crossref record does. A sidecar is already a
mirror-shaped `doc`, so `describe_item` prints it in the dry run exactly as
it prints a looked-up one and the field-drop report is the same report. A
second builder here would be a second chance at every mistake
`doc_to_zotero` already handles -- the HTML entity on the way in, the venue
field that depends on the item type, and the value sent to a field the type
does not have, which Zotero discards in silence.

**`from_doi` is bypassed and the `csl_year` rule allows it.** That rule
exists so nothing re-reads a Crossref date-part and files an Advance Access
paper under its online year. There is no Crossref message here and no
date-part to misread; a hand-written year is a stated year.

**The whole sidecar goes into `inbox-plan.json`, not a flag saying one was
used.** An approval is for what the person READ, and with a sidecar the
hand-written metadata IS what they read -- so an edit to it between the dry
run and `--yes` reads as a changed plan and is refused, even though the
PDF's bytes are untouched. A boolean would have let it through.

**`plan_one` calls `read_sidecar` rather than testing
`how.startswith("sidecar ")`.** That would be matching one spelling of a
thing instead of the thing, which is the `keymap[...]` lesson and the
`from mirror import` lesson. The file is the authority on whether there is
a sidecar.

### The published docs promised both, and that is where the decision lives

`docs/filing.md` has said this since it was written:

> A sidecar overrides identification completely -- nothing is looked up,
> and what you wrote is what gets filed. [...] The sidecar travels with its
> PDF into the cache, so the metadata you typed once stays with the file.

**Two promises in one paragraph and the body kept neither.** Both are kept
now: the sidecar travels with its PDF in 0.73.0, and **the sidecar wins
outright in 0.74.0** -- Cameron's answer the same day, relayed through
`library`. It went to him as a decision rather than shipping on the
strength of the page, because **a published sentence being wrong is an
argument about which way to resolve it, not permission to write to a live
account.**

`choose_attachment` again, in the file a reader opens to find out whether
to trust what happens -- and the second half of that pair is why holding
was right rather than merely cautious: the page was evidence about the
intent, and the account is Cameron's.

**`library`'s argument is better than the one from the docs and is the one
to keep.** This library has a documented class of records whose publisher
metadata holds only the FIRST author, stale Elsevier. **That is exactly who
hand-writes a sidecar for a paper that DOES have a DOI** -- and overriding
their fields with the lookup they were working around inverts the point of
writing one. The docs find settles the framing; that settles the answer,
and it would have without the page.

The cost is that a sidecar carrying a DOI but no `year` creates a record
with no date, where `from_doi` would have supplied the issue year. That is
the right kind of cost: `describe_item` prints `date : (none)` in the dry
run, so it is loud rather than silent.

**The duplicate checks are untouched and still run FIRST**, which is what
keeps "the sidecar wins" from meaning "the sidecar gets its own copy": a
sidecar whose DOI the mirror or Zotero already holds attaches to that
record. Both directions are tested, because a second record for a paper the
library already has is the expensive failure in this corner.

**And `doc_to_zotero` reads identifiers out of `doc["identifiers"]` while a
sidecar spells them as top-level keys**, so without `sidecar_doc` the DOI
is dropped -- silently, and invisibly to the `dropped` report, because a
value that never reaches the function is not one it declined to place.
`library` flagged the DOI; `isbn`, `issn` and `arxiv` are the same line of
code and the same drop, so they are closed at the same time rather than
waiting for someone to hit each one in turn.

### The field the read path knew about and the write path did not

`library` filed the Lio thesis under the new path the same afternoon. The
record created correctly and **its university could not be stored**:

    itemType : thesis
    venue    : (none)
    ! nowhere to put venue='MS thesis, ... Iowa State University ...'
      (thesis has no publicationTitle)

`VENUE_FIELD` had eight entries and no `thesis` and no `report` -- **the two
types the grey-literature procedure exists for.** `source` fell through to a
default of `publicationTitle`, which neither type has, so the one field
`<out>/CLAUDE.md` tells a writer to put the identifying string in was the
one field that could not land on either of the two commonest cases.

**The asymmetry is what makes it unambiguous, and `library` led with it.**
`zotero_source` fills the mirror's `institution` from `university or
institution or assignee`, and `write_bibtex` turns it into `school` for a
thesis and `institution` for a report. So a thesis's university came DOWN
from Zotero into `library.bib` and nothing could put one UP -- and
`doc_to_zotero` never read `doc["institution"]` at all, so **the mirror's
own document shape had a field its only writer could not write.** A field
that works nowhere gets noticed; a round trip broken in one direction does
not. `zotero_edit.py` has documented the mapping in words since it was
written.

0.75.0 adds both types to `VENUE_FIELD` and an `INSTITUTION_FIELD` that is
the read path's three fields in the same order of preference, written the
other way round.

**The misleading message is the part worth keeping.** *"thesis has no
publicationTitle"* is TRUE about the item type and wrong about the cause:
the venue had a home in `university` and nothing had looked. A sentence
that names a real property of the thing in front of you reads as settled,
which is why it cost a round -- the same family as the `no-text` message
asserting a scan, except this one's stated fact was correct. So the default
to `publicationTitle` is gone: an unmapped type reports *"nothing maps this
onto a patent, so no field was tried"*, which names the map.

**`put` no longer overwrites a placed value in silence.** On a thesis both
`source` and `institution` land on `university`, so the answer would have
depended on the order of calls inside `doc_to_zotero` -- not something a
reader of the output could know. The first stands, `institution` goes first
because "who issued it" is the more specific claim, and the loser is
reported the way a value with no field at all is.

**And an unread sidecar key is now NAMED.** This cost two rounds in one
day: `library` wrote `"doi"` and it was dropped on the way to
`identifiers`; they wrote `"institution"` and nothing read it. Both were
reasonable keys to write, both vanished without a word, and both were found
by a person noticing an absence in a finished record rather than by
anything the run said. A sidecar is hand-written, so a plausible-but-unread
key is the NORMAL failure here and the dry run is the only place to catch
it. It reports and does not refuse: a key nobody reads harms nothing, and a
sidecar is somewhere a person may reasonably keep a note.

**The dry run shows the venue it placed.** `describe_item` read a fixed
tuple of four fields, so a university would have been stored and printed as
`venue : (none)` -- the report disagreeing with the item it describes, in
the output someone reads to decide whether to send.

**What is NOT fixed, deliberately.** `from_doi` sets `publisher` for a
thesis or report, and Zotero's thesis type has no `publisher` field, so it
is reported as dropped. Routing it to `university` would usually be right
and is still a guess, and the honest report is cheap. `keywords` and
`websites` are in the mirror's document shape and `doc_to_zotero` ignores
both -- the same one-directional round trip as `institution`, not closed
here because nothing has asked for it; they are now named rather than
silent when they appear in a sidecar.

## A true sentence that tells the reader to stop reading

`zotero_delete.py` closed every live run with *"Nothing in pdf/, text/ or
citekeys.json was touched."* Every word of it was true. `library` filed the
consequence on 2026-12-23: they deleted a misfiled attachment -- Barre-Sinoussi
1983 sitting under a record that is really Hartmann 1991 -- and after a full
refresh the mirror held `text/Hartmann2014American.md` carrying 27 KB of the
wrong paper, `citations/Hartmann2014American.md` carrying that paper's resolved
reference list, and an `index.md` row reporting **`yes`** in its text column,
because that column is `(out/"text"/f"{key}.md").exists()` (`mirror.py:662`).

**The asymmetry is what makes it sharp, and it is `library`'s sentence: the
single most likely reason to delete an attachment is that it was the WRONG
PDF.** That is precisely the case where the extract left behind is mismatched
to its record by construction. A reader grepping `text/` for Hartmann 1991
would quote Barre-Sinoussi, with the index vouching for it -- the
`stale-record-classes` shape, a faithful index over a stale file.

So this is not the standing-sentence family, where a sentence was true when
written and a new kind of file made it false. The sentence is *still* true. It
is a **true statement that answers a question the reader did not ask** and
reads as an answer to the one they did: *is there anything left to do?* And
`citations/` was not even in it, so an operator who acted on the sentence
missed one of the three files even after deciding not to trust it.

### Named either way, and the naming is the fix

`library`'s own framing -- *naming them is most of the fix* -- is right, and
the flag is the smaller half. So the derived files are reported in the dry run
under each `DELETE` line and again after a live deletion, whether or not
anything will be removed. `--prune-derived` is opt-in and never default,
because the extract of a deleted attachment is sometimes the only surviving
copy of that text, which is the same reason `--prune-state` is documented as
not routine.

**Nothing infers a filename.** The files are found through the **stem recorded
in `state.json`**, which is the only authority on which attachment
`text/<stem>.md` is the extract OF -- the same rule as `order_by_recorded_stems`
and as `get_pdf.py` reading `attachment:` out of the extract. An attachment
with no state entry is reported as having none. Guessing `<citekey>.md` is
right for a record's first attachment and wrong for every other, which is
0.71.1's unit error arriving from the other side: there, a list of extract
filenames was handed to a flag that takes records.

`citations/` is citation-key-keyed while `text/` is stem-keyed, and the two
coincide only on a first attachment. **Nothing in the code encodes that** --
the file is listed if it is on disk. A suffixed stem finds no citations file
rather than being reasoned about, and a rule that reasoned about it would be a
second place for the relationship to drift.

The archive goes through `find_archived`, which knows this library holds
`.cif`, `.pdb`, `.png` and one `.-_charmm_g` beside 2,739 `.pdf`. A
`.pdf`-only lookup would under-report, and under-reporting is the defect being
repaired. The attachment's own `filename` is what supplies the extension, so
the lookup has to be given it; a test asserts the three-file answer against the
two-file one you get without it.

**`findings/` is named and is never a target.** Those records are hand-written
and append-only, and their quotes verify against the extract -- so removing the
extract is what stops `finding.py --replay` being able to check them. A person
has to know that before choosing, which makes it a warning rather than
something to sweep.

### Copy everything, then the manifest, then unlink

Not interleaved. A run that dies during the copies has destroyed nothing, and
one that dies during the unlinks has a complete manifest and a complete set of
copies beside it. **The record of a destructive act has to be durable before
the act** -- 0.70.1 shipped the other order and would have rewritten 46
extracts before the manifest existed. A test patches `Path.unlink` to raise and
asserts the manifest and the copies are both already on disk.

Only attachments whose Zotero delete actually returned success are swept. A 412
left its item alone, so its derived files describe something still live.

### `state.json` is the refresh's to write, and that is why ask 3 landed there

`library`'s third ask was to scope `--prune-state`, since clearing one entry
meant pruning 85. The tempting place to put it is `zotero_delete.py`, which
knows exactly which attachments it deleted -- strictly better evidence than a
listing. **It is still the wrong process.** The refresh is the only thing that
writes `state.json`, and a read-modify-write from a second process racing a
refresh could drop a whole run of extraction records. The cost of being wrong
is re-extracting the library; the cost of not doing it is naming the key and
printing the command.

So `zotero_source.py --prune-state-only <id>` narrows the existing flag.
**It is a filter over the stale set, never a second door into the file.**
`stale_state_entries` still decides what is dead, computed from this run's
whole-library listing with the empty-listing guard in front of it; an id this
run still lists is simply not in that set and is **refused by name** rather
than removed. The useful-looking alternative -- let the operator name any key
-- is a flag that deletes a live attachment's extraction record on request.

The narrowing is applied *before* the empty-listing guard rather than instead
of it: naming one id does not make a broken listing safe to prune against,
because the evidence that the id is dead is still that this run did not list
it. `--only` refuses it for the same reason it refuses `--prune-state` -- the
flag narrows which stale entries go, not the listing they were judged against.

### What was NOT changed

`index.md`'s text column still means "an extract file exists", which is what it
has always meant and what it should mean. Making it ask whether the extract's
attachment is still listed would put a claim about Zotero into a column about
the mirror, and the honest repair is that the delete stops leaving the file
there unnoticed. `annotations/<citekey>.md` is regenerated from live
annotations every refresh, so it is not an orphan and is not named.

## An approval is for a list, never for a directory

`--yes` has always meant "do the run I just read". Over `<out>/inbox/` that
sentence has a gap in it: the dry run and the live run are separate processes
reading a mutable directory, and on 2026-10-14 a non-paper PDF landed between
them, was filed, and had to be deleted out of Zotero by hand — leaving an
orphaned extract behind. **Neither run reported anything false.** The dry run
cannot mention a file that does not exist yet, and the live run has no reason
to doubt that the operator saw one that does.

So `zotero_inbox.py`'s dry run records each file's md5 and its decision in
`.mirror/inbox-plan.json`, and `--yes` over the inbox files only what that
record names, reporting and skipping anything new, changed, or now destined
elsewhere. With no record, it refuses before reaching the network.

**Files named on the command line are exempt and must stay exempt.** Naming a
file IS approving it, and there is no gap between the naming and the doing;
making `--key X paper.pdf --yes` consult a stored plan would add state to the
one path that never needed it.

The general rule, if another `--yes` is ever added here: the thing a human
approved is the output they read. If the live run can derive a different one
from the same command, it owes them the difference rather than the action.

## A state entry outlives its attachment

`state.json` is keyed by attachment id and nothing removes an entry when the
attachment goes. On 2026-10-05 four carried `status: failed` with a 404 from
the file endpoint, and `library` confirmed all four permanently deleted from
Zotero — residue from the 11 duplicate records pruned on 10-02.

**The bug was not the residue. It was that residue and a live failure read
identically.** `failed` is deliberately outside `DONE_STATUSES` so a failed
attachment is retried next run — but a key absent from the attachment listing
is never visited, so the retry can never fire, and the run reports `0 failed`
while the file holds four. Both readings fit the evidence, which is the whole
problem. A refresh now names them.

`--prune-state` removes them, and is **guarded against its own coupling**: the
stale set is computed from *this run's* listing, so a listing that came back
empty or short would condemn state for a library that is perfectly intact and
cost a full re-extraction of every attachment. An empty listing is a broken
run, never an empty library — that is the same reasoning as "a pass that does
no work does not get to report success", applied to a pass that would destroy
something. `--only` cannot prune either: it does not speak for the mirror, and
pruning is a whole-library claim.

Report by default, destroy only when asked, and refuse when the input that
justifies the destruction looks wrong.

**`--prune-state` touches `state.json` and nothing else.** An attachment that
disappears leaves its extract behind in `text/`, because a refresh deletes
nothing — so it is tempting to have the prune sweep the orphan too. Don't.
They are different claims resting on different evidence: that Zotero no longer
lists an attachment, and that a file in the mirror is safe to delete. On
2026-10-05 the second needed `library` to body-hash three orphans against live
extracts before anything could be said about them, and the answer did not
follow from the first at all. One flag, one claim.

## Tests

```
uv run --script test_mirror.py
```

Offline throughout: pure functions plus a stubbed API, no network, no account.
That is the test surface for this session — it needs no credentials and touches
nothing live. Anything touching BibTeX escaping, citation-key generation, or
annotation rendering should get a case there — those are the parts whose output
other people's files already depend on.
