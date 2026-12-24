#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["requests>=2.31"]
# ///
"""
zotero_delete.py -- remove a record or a byte-less attachment from Zotero.

**The one operation in this repo Zotero cannot reverse**, so it is the most
guarded. Not quite "no undo", which this file said until 2026-12-01: the
record's metadata and its children's are written to
`.mirror/deleted-<timestamp>.json` before anything is sent, so a record can be
re-created by hand. Attachment **bytes** are not in that file, and the citation
key stays reserved in `citekeys.json` while leaving `library.bib` on the next
refresh -- reserved is not resolving. `docs/reference.md` has the three
consequences in full. The
shape comes from 16 deletions the library session performed by hand on
2026-10-02 -- 11 duplicate records and 5 attachment stubs -- and from its own
account of what it had to remember rather than be given.

    uv run --script zotero_delete.py --key Frankel1998Hiva --key Frankel1998Hivb
    uv run --script zotero_delete.py --key Frankel1998Hiva --yes
    uv run --script zotero_delete.py --attachment R83UG3SX     # one attachment
    uv run --script zotero_delete.py --stubs            # byte-less attachments

**A dry run names what SURVIVES as well as what goes**, which is the library
session's first ask and the right one: *the dangerous deletion is not the one
you listed, it is the sibling you did not.* Deleting `Frankel1998Hiva/b/c` is
only correct if `Frankel1998Hiv` is still there and still holds its attachment,
and that is a fact about the records you are **not** naming.

So for every record named, the survivors sharing its title are printed with
their attachment counts, and **a deletion that would leave no survivor is
refused** unless `--allow-last-copy` says otherwise. That case is not a
duplicate being tidied; it is a paper leaving the library, which is a different
decision and should have to be spelled.

`--attachment` removes a single attachment **and its bytes**, which `--stubs`
deliberately cannot: a stub is a record of a file that no longer exists, and
this is a file that does. The same guards apply, plus one that only matters
here — **annotations hang off the attachment, not the record**, so they go with
it, and they are the one part that re-uploading the file cannot bring back. The
dry run counts them.

**Every item and its children are backed up before anything is sent**, to
`.mirror/deleted-<timestamp>.json`, whose path is printed. The library session
did this by hand and said it would not have under time pressure. It goes in
`.mirror/` rather than a cache so it travels with the library.

Two things it deliberately does **not** do, both at the library session's
request and both right:

- **It never touches `citekeys.json`.** The map is append-only by design, a
  deleted key stays reserved, and a key cited in a manuscript keeps resolving.
- **It never deletes from `pdf/` or `text/` unless asked.** `Frankel1998Hiva/b/c`
  held a *different* scan from the record that survived them, so deleting the
  records was right and deleting their archived files would have destroyed a
  unique copy. So `--prune-derived` is opt-in and never default.

**But it NAMES them, always, and that is the 0.76.0 repair.** The closing line
used to read *"Nothing in pdf/, text/ or citekeys.json was touched"* -- true,
and the defect. `library` deleted a misfiled attachment on 2026-12-23, and
`text/Hartmann2014American.md` stayed behind holding 27 KB of Barre-Sinoussi
1983 while `index.md` went on reporting `yes` in its text column, because that
column is `(out/"text"/f"{key}.md").exists()`. **The single most likely reason
to delete an attachment is that it was the WRONG PDF**, which is exactly when
the extract left behind is mismatched to its record by construction. A blanket
"nothing was touched" told the operator the one thing that let them stop
reading. `citations/` was not even in the sentence.

Nothing here infers a filename. The derived files are found through the
**stem recorded in `state.json`**, which is the only authority on which
attachment `text/<stem>.md` is the extract OF -- the same rule as
`order_by_recorded_stems` and `get_pdf.py`'s `attachment:` lookup. An
attachment with no state entry is reported as having none; a guess at
`<citekey>.md` would be the 0.71.1 unit error again, where a list of extract
filenames was handed to a flag that takes records.

**`findings/` is named and never offered.** A findings file is hand-written,
append-only, and its quotes verify against the extract -- so pruning the
extract is what breaks it, and a person has to know that before they choose.
It is a warning, not a target.

**On `--stubs`, one correction to the spec it was built from.** A byte-less
attachment cannot be identified by `md5: None` in the item metadata. That field
means the item records no file, not that no file is there -- on 2026-10-02,
1,060 attachments reported `md5: None` and Zotero held bytes for every one of
them. So a stub is an attachment whose **file endpoint answers 404**, which is
a read and is authoritative, and that is what this checks.
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent))

from mirror import (DEFAULT_OUT, __version__, find_archived,  # noqa: E402
                    load_json, mirror_state_dir)
from zotero_attach import storage_attachments  # noqa: E402
from zotero import Zotero, load_zotero_credentials, parse_bib  # noqa: E402


def die(msg: str):
    sys.exit(f"error: {msg}")


def norm_title(s: str) -> str:
    return "".join(c for c in (s or "").lower() if c.isalnum())


def siblings(bib_entries: dict, citekey: str) -> list:
    """Other citation keys in the bib whose title matches this one's.

    Title rather than citation key, because the keys of a duplicate set are not
    reliably related: `Frankel1998Hiv` and `Frankel1998Hiva` share a prefix, but
    `assign_citekeys` disambiguates by appending a letter only when it has to,
    and two records can collide without either being suffixed.
    """
    want = norm_title((bib_entries.get(citekey) or {}).get("title", ""))
    if not want:
        return []
    return sorted(k for k, f in bib_entries.items()
                  if k != citekey and norm_title(f.get("title", "")) == want)


def has_bytes(z: Zotero, item_key: str) -> bool:
    """Does Zotero actually hold a file for this attachment?

    **Not `md5 is None`.** That field says the item records no file, which is a
    different claim: 1,060 attachments in this library reported `md5: None` and
    Zotero served bytes for all of them. The file endpoint is the authority, and
    asking it is a read.
    """
    resp = z.session.get(f"{z.base}/items/{item_key}/file", timeout=60,
                         allow_redirects=False)
    if resp.status_code == 404:
        return False
    if resp.status_code in (200, 301, 302, 303, 307):
        return True
    resp.raise_for_status()
    return True


WHY_DERIVED = {
    "text": "the extract -- the durable artifact, and all that survives once "
            "the bytes are gone",
    "citations": "the reference list and page map derived FROM that extract",
    "pdf": "the archived copy of the bytes",
}


def derived_from(out: Path, state: dict, att_key: str,
                 filename: str = "") -> dict:
    """Every mirror file derived from ONE attachment, by path.

    Keyed off the **stem recorded in `state.json`**, never off a citation key.
    That is the same authority `order_by_recorded_stems` reimposes attachment
    order from and that `get_pdf.py` reads out of the extract's `attachment:`
    line: when the mirror has already written down which attachment a file came
    from, do not re-derive it. An attachment with no state entry gets an empty
    answer and says so, because the alternative -- assuming the stem is the
    citation key -- is right for a record's first attachment and wrong for
    every other, which is precisely the unit error 0.71.1 was about.

    `citations/` is citation-key-keyed while `text/` is stem-keyed, and the two
    coincide only on a record's first attachment. Nothing here encodes that:
    the file is listed if it is on disk and not if it is not, so a suffixed
    stem simply finds no citations file rather than being reasoned about.

    The archive is found through `find_archived`, which knows this library
    holds `.cif`, `.pdb`, `.png` and one `.-_charmm_g` beside 2,739 `.pdf`. A
    lookup hardcoded to `.pdf` would under-report, and under-reporting is the
    whole defect being repaired.

    `findings/<stem>.md` is returned SEPARATELY and is never a removal target.
    It is hand-written and append-only; what it needs is a reader who knows
    that pruning the extract is what stops its quotes verifying.
    """
    files = state.get("files") or {}
    state_key = f"zotero:{att_key}"
    stem = ((files.get(state_key) or {}).get("stem") or "").strip()
    found = {"state_key": state_key if state_key in files else "",
             "stem": stem, "paths": [], "finding": None}
    if not stem:
        return found
    for sub in ("text", "citations"):
        path = out / sub / f"{stem}.md"
        if path.exists():
            found["paths"].append(path)
    archived = find_archived(out / "pdf", stem, {"file_name": filename})
    if archived:
        found["paths"].append(archived)
    finding = out / "findings" / f"{stem}.md"
    if finding.exists():
        found["finding"] = finding
    return found


def report_derived(out: Path, found: dict, indent: str = "     ") -> None:
    """Print what one attachment leaves behind. Named, never counted."""
    if not found["stem"]:
        if found["state_key"]:
            print(f"{indent}derived: state.json knows this attachment but "
                  "recorded no stem, so no derived file can be named")
        else:
            print(f"{indent}derived: nothing -- the mirror has no state entry "
                  "for this attachment")
        return
    for path in found["paths"]:
        why = WHY_DERIVED.get(path.parent.name, "")
        rel = f"{path.parent.name}/{path.name}"
        print(f"{indent}derived: {rel}" + (f"  ({why})" if why else ""))
    if not found["paths"]:
        print(f"{indent}derived: nothing on disk under stem {found['stem']!r}")
    if found["state_key"]:
        print(f"{indent}derived: state.json key {found['state_key']} "
              f"(stem {found['stem']})")
    if found["finding"]:
        print(f"{indent}! findings/{found['finding'].name} holds hand-written "
              "records whose quotes verify against that extract. It is never "
              "removed here, and removing the extract is what stops "
              "finding.py --replay being able to check them.")


def delete_item(z: Zotero, item_key: str, version: int) -> bool:
    """DELETE one item. False means 412: it changed since this run read it."""
    resp = z.session.delete(
        f"{z.base}/items/{item_key}",
        headers={"If-Unmodified-Since-Version": str(version)}, timeout=60)
    if resp.status_code == 412:
        return False
    if resp.status_code == 403:
        die("Zotero refused the key (403). Deleting needs WRITE access.")
    resp.raise_for_status()
    return True


def prune_derived(out: Path, backup: Path, orphans: list,
                  do_it: bool) -> int:
    """Name -- and optionally remove -- what the deleted attachments derived.

    **Named either way.** The whole defect being repaired is a closing line
    that said nothing was touched and let the operator stop reading, so the
    naming is not conditional on the flag and the flag only decides whether
    anything is removed.

    Copy every file, THEN write the manifest, THEN unlink. Not interleaved:
    a run that dies during the copies has destroyed nothing, and one that dies
    during the unlinks has a complete manifest and a complete set of copies
    beside it. 0.70.1 shipped the other order -- extracts rewritten inside the
    reporting loop and the manifest at the end -- which would have left the
    library modified with no record of what changed. **The record of a
    destructive act has to be durable before the act.**

    `state.json` is deliberately NOT written here. It belongs to the refresh,
    which is the only process that writes it, and a read-modify-write from a
    second process racing a refresh could drop a whole run of extraction
    records. The state key is named and the refresh is told how to clear it.
    """
    seen, paths, states, findings = set(), [], [], []
    for att_key, found in orphans:
        if found["state_key"]:
            states.append((found["state_key"], found["stem"]))
        if found["finding"]:
            findings.append(found["finding"])
        for path in found["paths"]:
            if path not in seen:
                seen.add(path)
                paths.append((att_key, path))

    if not paths and not states:
        print("No derived file in the mirror referenced what was deleted.")
        return 0

    print("\nDerived from what was just deleted:")
    for att_key, path in paths:
        print(f"  {path.parent.name}/{path.name}   (from attachment {att_key})")
    for key, stem in states:
        print(f"  state.json key {key}  (stem {stem}) -- clear it with "
              f"zotero_source.py --refresh --prune-state-only "
              f"{key.split(':', 1)[-1]}")
    for path in findings:
        print(f"  ! findings/{path.name} is hand-written and is NOT removed "
              "here; its quotes verify against the extract above")

    if not paths:
        return 0
    if not do_it:
        print("  Left in place. Pass --prune-derived to remove the "
              "text/, citations/ and pdf/ files above -- but read them first: "
              "the extract of a deleted attachment is sometimes the only "
              "surviving copy of that text.")
        return 0

    dest = backup.with_name(backup.stem + "-derived")
    copied = []
    for _att_key, path in paths:
        target = dest / path.parent.name / path.name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)
        copied.append((path, target))
    manifest = dest / "manifest.tsv"
    manifest.write_text(
        "".join(f"{src}\t{dst}\t{src.stat().st_size}\n" for src, dst in copied),
        encoding="utf-8")
    print(f"  copied {len(copied)} file(s) to {dest}, manifest {manifest}")
    for src, _dst in copied:
        src.unlink()
    print(f"  removed {len(copied)} derived file(s). Nothing in findings/ or "
          "citekeys.json was touched, and state.json is the refresh's to "
          "clear.")
    return len(copied)


def main() -> int:
    ap = argparse.ArgumentParser(description="Delete a Zotero record or attachment stub.")
    ap.add_argument("--key", action="append", default=[],
                    help="citation key of a record to delete (repeatable)")
    ap.add_argument("--attachment", action="append", default=[], metavar="KEY",
                    help="Zotero key of ONE attachment to delete, bytes and all "
                         "(repeatable)")
    ap.add_argument("--stubs", action="store_true",
                    help="find attachments whose file endpoint 404s and remove them")
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT, help="mirror directory")
    ap.add_argument("--yes", action="store_true",
                    help="actually delete; without it this is a dry run")
    ap.add_argument("--allow-last-copy", action="store_true",
                    help="permit deleting a record with no surviving sibling -- "
                         "that is a paper leaving the library, not a duplicate "
                         "being tidied")
    ap.add_argument("--prune-derived", action="store_true",
                    help="also remove the text/, citations/ and pdf/ files "
                         "derived from each attachment actually deleted. "
                         "Opt-in, never default; each is copied into the "
                         "backup first. findings/ is never touched.")
    ap.add_argument("--version", action="version", version=f"offprint {__version__}")
    args = ap.parse_args()
    if not args.key and not args.stubs and not args.attachment:
        ap.error("nothing to do: give --key, --attachment, or --stubs")

    bib_path = args.out / "library.bib"
    if not bib_path.is_file():
        die(f"no library.bib at {bib_path}")
    bib_entries = {k: f for k, _t, f in parse_bib(bib_path.read_text(encoding="utf-8"))}
    keymap = load_json(mirror_state_dir(args.out) / "citekeys.json", {})
    # Read-only here. `state.json` belongs to the refresh, which is the only
    # thing that writes it -- see the closing note about --prune-state-only.
    state = load_json(mirror_state_dir(args.out) / "state.json", {})
    by_citekey = {v: k.split(":", 1)[1] for k, v in keymap.items()
                  if k.startswith("zotero:")}

    api_key, user_id = load_zotero_credentials()
    z = Zotero(api_key, user_id)

    print(f"offprint {__version__} zotero_delete: "
          f"{'DELETING' if args.yes else 'DRY RUN -- nothing is sent'}\n")

    # (label, item_key, version, backup payload, [(attachment key, filename)])
    # The attachment list is what the derived-file lookup runs over, and a
    # record carries its children's keys while an attachment carries its own.
    doomed: list = []
    refused: list = []

    for citekey in args.key:
        item_key = by_citekey.get(citekey)
        if not item_key:
            refused.append(f"{citekey}: no zotero: entry in citekeys.json")
            continue
        resp = z.session.get(f"{z.base}/items/{item_key}", timeout=60)
        if resp.status_code == 404:
            refused.append(f"{citekey}: Zotero has no item {item_key}")
            continue
        resp.raise_for_status()
        item = resp.json()
        children = z.paged(f"items/{item_key}/children", quiet=True)

        # What SURVIVES. The whole point: the risk is the sibling nobody listed.
        sibs = siblings(bib_entries, citekey)
        surviving = [s for s in sibs if s not in args.key]
        print(f"  DELETE  {citekey}  ({item_key}), "
              f"{len(storage_attachments(children))} attachment(s)")
        if surviving:
            for s in surviving:
                s_key = by_citekey.get(s, "")
                n = ""
                if s_key:
                    s_kids = z.paged(f"items/{s_key}/children", quiet=True)
                    n = f", {len(storage_attachments(s_kids))} attachment(s)"
                print(f"     survives: {s} ({s_key or 'no zotero entry'}{n})")
        else:
            print("     survives: NOTHING with this title")
            if not args.allow_last_copy:
                refused.append(
                    f"{citekey}: no surviving record shares its title. That is a "
                    "paper leaving the library, not a duplicate being tidied -- "
                    "pass --allow-last-copy if you mean it.")
                print("     ! refused")
                continue
        kids = [(c.get("key"), (c.get("data") or {}).get("filename") or "")
                for c in storage_attachments(children)]
        for k, fn in kids:
            report_derived(args.out, derived_from(args.out, state, k, fn))
        doomed.append((citekey, item_key, item.get("version"),
                       {"item": item, "children": children}, kids))

    for att_key in args.attachment:
        resp = z.session.get(f"{z.base}/items/{att_key}", timeout=60)
        if resp.status_code == 404:
            refused.append(f"attachment {att_key}: Zotero has no such item")
            continue
        resp.raise_for_status()
        att = resp.json()
        data = att.get("data") or {}
        if data.get("itemType") != "attachment":
            refused.append(f"{att_key}: that is a {data.get('itemType')}, not an "
                           "attachment. Use --key for a record.")
            continue
        parent = data.get("parentItem")
        siblings_here = []
        if parent:
            kids = z.paged(f"items/{parent}/children", quiet=True)
            siblings_here = [c for c in storage_attachments(kids)
                             if c.get("key") != att_key]

        # Annotations hang off the ATTACHMENT, not the record, so they go with
        # it. Said before the deletion rather than discovered after: they are a
        # reader's own highlights and comments, and the one part of an
        # attachment that cannot be recovered by re-uploading the file.
        notes = [c for c in z.paged(f"items/{att_key}/children", quiet=True)
                 if (c.get("data") or {}).get("itemType") in ("annotation", "note")]

        print(f"  DELETE  attachment {att_key}  {data.get('filename')!r}"
              + (f"  on {parent}" if parent else "  (no parent)"))
        if notes:
            print(f"     and {len(notes)} annotation(s)/note(s) on it, which go "
                  "with it and cannot be recovered by re-uploading the file")
        if siblings_here:
            for c in siblings_here:
                d = c.get("data") or {}
                print(f"     survives: {c.get('key')}  {d.get('filename')!r}")
        else:
            print("     survives: NOTHING -- this is the record's only attachment")
            if not args.allow_last_copy:
                refused.append(
                    f"attachment {att_key}: it is the only one on {parent}, so "
                    "deleting it leaves that record with no file at all. Pass "
                    "--allow-last-copy if you mean it.")
                print("     ! refused")
                continue
        report_derived(args.out, derived_from(args.out, state, att_key,
                                              data.get("filename") or ""))
        doomed.append((f"attachment {att_key}", att_key, att.get("version"),
                       {"item": att, "children": notes},
                       [(att_key, data.get("filename") or "")]))

    if args.stubs:
        print("  scanning for attachments with no bytes "
              "(the file endpoint, not md5)...")
        for a in z.paged("items", quiet=True, itemType="attachment"):
            data = a.get("data") or {}
            if data.get("linkMode") not in ("imported_file", "imported_url"):
                continue
            key = a.get("key")
            if has_bytes(z, key):
                continue
            print(f"  DELETE  stub {key}  {data.get('filename')!r} "
                  f"on {data.get('parentItem')}")
            report_derived(args.out,
                           derived_from(args.out, state, key,
                                        data.get("filename") or ""))
            doomed.append((f"stub {key}", key, a.get("version"),
                           {"item": a, "children": []},
                           [(key, data.get("filename") or "")]))

    for line in refused:
        print(f"  ! {line}")
    print(f"\n{len(doomed)} to delete, {len(refused)} refused")
    if not doomed:
        return 1 if refused else 0

    if not args.yes:
        print("\nDry run. Nothing was sent. Read the 'survives' lines before "
              "re-running with --yes, and the 'derived' lines before deciding "
              "whether to pass --prune-derived: a deleted attachment leaves "
              "its extract behind, and index.md goes on reporting `yes` for "
              "it because that column is whether text/<stem>.md exists.")
        return 0

    # The backup goes out BEFORE anything is deleted, and its path is printed.
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    backup = mirror_state_dir(args.out) / f"deleted-{stamp}.json"
    backup.write_text(json.dumps([d[3] for d in doomed], indent=2,
                                 ensure_ascii=False), encoding="utf-8")
    print(f"\nbacked up {len(doomed)} item(s) and their children to {backup}")

    gone = conflicts = 0
    removed_from: list = []     # attachments whose Zotero delete actually went
    for label, item_key, version, _payload, kids in doomed:
        if version is None:
            print(f"  ! {label}: no item version, refusing to delete without one")
            continue
        if delete_item(z, item_key, version):
            gone += 1
            removed_from.extend(kids)
            print(f"  deleted {label}")
        else:
            conflicts += 1
            print(f"  ! {label}: 412, changed since this run read it -- left "
                  "alone. Re-run to pick it up.")
    print(f"\ndeleted {gone}, conflicts {conflicts}")

    # Only the attachments that actually went. A 412 left its item alone, so
    # its derived files describe something still live and must not be swept
    # along with the rest -- the same reason --prune-state is computed from
    # this run's evidence rather than from what the run intended to do.
    orphans = [(k, derived_from(args.out, state, k, fn))
               for k, fn in removed_from]
    prune_derived(args.out, backup, orphans, args.prune_derived)
    print(f"citekeys.json was not touched -- the map is append-only and a "
          f"deleted key stays reserved. The backup is {backup}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except requests.HTTPError as exc:
        die(str(exc))
