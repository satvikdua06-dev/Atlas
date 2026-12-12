# Part 2: Make it real — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** On request, move the files of a topic, course, unit or category into real folders inside the organised
folder, with a preview, shared-file choices, links or copies for files already filed, and Undo.

**Architecture:**
- A new `atlas/realfolders.py` does planning, running and undo. Its journal tables are added by `db.migrate`.
- Containers are identified by the tree's stable `okey`: `topic:…`, `course:<key>|<n>`, `course:<key>|` and `h:<id>`.
- One endpoint, `/api/real`, serves it. The UI is in `web/fixing.js`.

**Spec:** `docs/superpowers/specs/2026-12-12-share-ready-atlas-design.md` (Part 2).

## Global Constraints
- **Destination:** files only ever move inside the organised folder (`cfg["root"]`). A destination outside it is refused.
- **Never moved:** protected or incomplete files.
- **No silent moves:** nothing moves without a `run` call from the preview's button.
- **Journal first:** every disk operation is journalled before it happens and marked done after.
- **Undo safety:** Undo never deletes a file whose content changed since Atlas made it, nor a link that is the last
  copy of the file.
- **DB in step:** Atlas's own moves update `items.path/rel/name` at once, so pins, topics, order and examples stay.
- **Tests:** `python -m pytest tests -q` must stay green.

## Review Focus
1. **Name clash at the destination:** the moved file gets " (2)".
2. **Undo after the user edited a copy:** the copy is kept and reported.
3. **Undo when the original spot is now taken:** the file goes back as "name (2)".
4. **A locked or vanished file mid-batch:** it is skipped and reported; the rest of the batch completes.
5. **A file shown in a topic and a category:** it defaults to the container being made real, and the other is listed.

### Task 1: Plan and run a batch (`atlas/realfolders.py`, `atlas/db.py`)

**Interfaces:**
- `members(eng, container) -> (node, [(item, subdir)])`: items in the node and its children, each with a subfolder
  relative to the destination.
- `default_dest(eng, container) -> str`:
  - topic or heading → `root/<label>`
  - course → `root/Courses/<label>`
  - unit → `root/Courses/<course label>/<unit label>`
  - Labels are cleaned of `<>:"/\|?*` and trimmed to 80 characters.
- `plan(eng, container, dest=None) -> {container, label, dest, rows}`.
  - Each row has `{id, name, src, dst, action, reason, also}`.
  - `action` is `move` | `link` | `skip`.
  - `also` lists the other containers the file is in.
- `run(eng, container, dest, choices: {id: "move"|"link"|"copy"|"skip"}) -> {batch, moved, linked, copied, skipped:[{name, reason}]}`
- `undo(eng, batch) -> {restored, removed, kept:[{name, reason}]}`
- `batches(con) -> list`, `real_folders(con) -> {container: path}`
- New tables:
  - `disk_batches(id, container, label, dest, created, undone)`
  - `disk_ops(batch_id, seq, op, src, dst, size, mtime, item_id, done)`
  - `real_folders(container PRIMARY KEY, path, created)`

- [ ] Tests in `tests/test_realfolders.py`, using real files in `tmp_path`:
  - `test_plan_defaults_and_skips`
  - `test_run_moves_and_updates_index`
  - `test_name_clash_gets_suffix`
  - `test_already_filed_file_is_linked`
  - `test_copy_choice`
  - `test_undo_restores_everything`
  - `test_undo_keeps_changed_copy`
  - `test_undo_when_original_spot_taken`
  - `test_locked_or_missing_file_is_skipped`
  - `test_dest_outside_root_refused`
  - `test_course_units_get_subfolders`
- [ ] Red → implement → green suite → commit.

### Task 2: API and screens (`atlas/server.py`, `web/fixing.js`, `web/app.js`, `web/style.css`)

**The API:**
- `POST /api/real`:
  - `{action:"plan", container, dest?}` → plan
  - `{action:"run", container, dest, choices}` → result
  - `{action:"undo", batch}` → result
- `GET /api/real` → `{folders, batches}`. Bump the version after run and undo.

**The screens:**
- The view header of a topic, course, unit or heading gets **Make this a real folder**. A real container shows
  "Real folder: path" and, when some members are outside it, "N files belong here → Move them".
- Right-click on those tree rows offers the same.
- **The preview dialog** has:
  - the destination input
  - a "Will move" list
  - an "Also in other places" list, with a radio per file (here / the other place, default here) and a
    "Use this folder for all" button
  - an "Already in another real folder" list, with Link / Copy / Skip (default Link)
  - a "Not moved" list with reasons
  - [Move files] [Cancel]
- **After running:** a summary with [Undo].
- **Settings → Changes on disk** lists batches, each with [Undo].

- [ ] Check in the preview on a throwaway folder (never the real Downloads): make a topic real, undo it.
- [ ] Commit.
