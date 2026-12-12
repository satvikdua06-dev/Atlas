# Part 1: Easy fixing — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:executing-plans to implement this plan task-by-task.

**Goal:** Anyone can fix a wrong placement, write and edit rules in plain language, and change
settings without touching files.

**Architecture:**
- **Backend:** new behaviour lives in `atlas/learning.py` (rule text and matching), `atlas/views.py`
  (rules, rule parsing, settings endpoints), `atlas/courses.py` (course rules) and `atlas/config.py`
  (saving settings).
- **Frontend:** a new `web/fixing.js` holds the Wrong place dialog, Rules screen, Settings and the
  welcome guide, reusing the helpers in `organiser.js` and `app.js`.

**Tech Stack:** Python stdlib server, SQLite, pywebview, plain JS/CSS, pytest.

**Spec:** `docs/superpowers/specs/2026-12-12-share-ready-atlas-design.md` (Part 1).

## Global Constraints
- **Offline:** no network calls, and remote AI addresses stay refused (`config.LOCAL_HOSTS`).
- **No file changes on disk** in this part. Atlas only writes its own data and settings.
- **Corrections survive:** pins, examples, rules, order and topics are untouched by the new code paths.
- **UI style:** current night-map style and type scale; plain words, sentence case.
- **Tests:** run `python -m pytest tests -q`; the suite must stay green (207 passing before this part).

## Review Focus
1. **Rule parsing with no AI running, or AI returning a non-existent target:** returns an error
   and never saves.
2. **A course rule against a file with a manual course pin:** the pin wins.
3. **Saving settings with a bad value** (negative MB, an unknown key, a folder that doesn't exist,
   a remote AI address): it is refused with a message, and the file is unchanged.
4. **Private words:** a file named with one becomes protected on the next index, and its stored
   text is purged.
5. **The welcome guide:** never shown to an existing user, i.e. a non-empty index.

---

### Task 1: Rules read as sentences, rule preview, course rules

**Files:** Modify `atlas/learning.py`, `atlas/views.py`, `atlas/courses.py`, `atlas/server.py`.
Test: `tests/test_rules_plain.py`.

**Interfaces:**
- Produces:
  - `learning.FIELD_LABEL: dict[str,str]`
  - `learning.describe_rule(rule) -> str`, e.g. `'what it\'s about mentions "logo"'`
  - `learning.rule_members(con, rule) -> list[dict]`: matching items, excluding copies
- `views.rules(eng, body)` gains:
  - `action:"preview"` → `{count, sample:[names≤20], target_name}`
  - `action:"update"` recomputes `basis`
  - `target_type:"course"` with target `"<subject_key>|<unit or ''>"` and a `target_name` like
    `"PTS › Unit 4"`
- `courses.apply_course_rules(con)` runs inside `courses.apply_course_pins` after pins and before
  examples. `views._reapply` also calls `courses.apply_course_pins`.

- [ ] Tests:
  - `test_describe_rule_plain_words`:
    - `{"field":"description","op":"contains","value":"logo"}` → `'what it\'s about mentions "logo"'`
    - `{"field":"name","op":"starts_with","value":"IMG"}` → `'file name starts with "IMG"'`
    - extension equals `pdf` → `'file type is "pdf"'`
  - `test_rule_preview_counts_without_saving`: preview of a name rule over 3 items where 2 match
    → count 2, rules table still empty.
  - `test_course_rule_places_unpinned_file`: a course node with `code="PTS"` and a unit 4 node; a
    rule `name contains "stress"` → target `"pts|4"`; after `apply_course_pins` the matching
    file's `node_id` is the unit node, with reason starting `"your rule"`.
  - `test_course_rule_loses_to_pin`: same, but the file has a course pin to unit 3 → stays in unit 3.
  - `test_update_rule_recomputes_basis`: updating the field from name to description → basis
    `"content"`.
- [ ] Run, see them fail; implement; run the whole suite → all pass; commit
  `"Rules read as sentences; preview a rule; rules can put files in a course or unit"`.

### Task 2: Describe a rule in your own words

**Files:** Modify `atlas/views.py`, `atlas/server.py`. Test: `tests/test_rule_parse.py`.

**Interfaces:**
- Produces `views.parse_rule(eng, text) -> {"rule": {...}} | {"error": str}` at `POST /api/rules`
  with `{action:"parse", text}`.
- It asks `eng.llm.chat_json(messages, schema)`. The schema has:
  - `field` ∈ FIELD_LABEL keys
  - `op` ∈ contains|starts_with|equals
  - `value` a string
  - `target_type` ∈ category|topic|course
  - `target_name` a string
- The prompt lists the visible heading names, topic names, and course/unit labels.
  `target_name` is mapped back to an id by exact case-insensitive match against those lists. No
  match, an empty value or an LLM error → `{"error": "Couldn't work that out. Pick the parts below."}`.

- [ ] Tests (fake `eng.llm` with a `chat_json` returning a fixed dict, or raising):
  - `test_parse_maps_heading_name_to_id`: the model returns target_name "Payment proofs" →
    the rule target is that heading's id.
  - `test_parse_unknown_target_is_error`
  - `test_parse_llm_down_is_error`
  - `test_parse_never_saves`: the rules table is empty after each.
- [ ] Red → implement → green suite → commit `"Describe a rule in your own words; the local AI fills the form"`.

### Task 3: Settings you can change from the app

**Files:** Modify `atlas/config.py`, `atlas/preflight.py`, `atlas/server.py`, `app.py`.
Test: `tests/test_settings.py`.

**Interfaces:**
- `config.SETTINGS: dict[key, (type, check)]` lists exactly these keys:
  `root`, `max_read_mb` (int 10–100000), `watch_seconds` (int 3–3600), `auto_ocr` (bool),
  `private_words` (list[str], each 2–40 chars), `llm_base_url` (local only), `chat_model`,
  `embed_model`, `vision_model`, `setup_done` (bool).
- `config.settings_path() -> Path`: `BASE/"config.local.json"`.
- `config.save_settings(changes: dict) -> dict`:
  - validates everything first
  - merges into the existing file, keeping unknown existing keys
  - writes atomically via a temp file and rename
  - returns the new full config
  - raises `ValueError("<plain message>")` and writes nothing on any bad value
- `preflight.set_private_words(words)`: names containing any of the words (case-insensitive,
  whole word) are `"protected"`. `config.load` calls it.
- `GET /api/settings` → `{values, needs_restart_keys:["port"], index_empty: bool}`.
  `POST /api/settings` `{changes}` → saves; if `root`, `max_read_mb` or `private_words` changed,
  starts the index job; replies `{ok, values}` or `{error}`.
- `app.py` exposes `pick_folder()` to JS via `webview.create_window(js_api=Api())`, returning
  the chosen path or `None`.

- [ ] Tests:
  - `test_save_settings_roundtrip` (tmp `BASE` via monkeypatch)
  - `test_bad_value_writes_nothing`:
    - `max_read_mb=-5`
    - unknown key
    - `root` pointing to a missing folder
    - `llm_base_url="http://example.com/v1"`
  - `test_private_word_protects_name`
  - `test_api_settings_get_reports_index_empty`
- [ ] Red → implement → green suite → commit `"Settings you can change from the app"`.

### Task 4: Wrong place? dialog

**Files:** Create `web/fixing.js`; modify `web/index.html` (script tag, dialog root),
`web/app.js` (card button, tree right-click), `web/organiser.js` (export the picker HTML/bind
for reuse), `web/style.css`.

**Interfaces:**
- `openWrongPlace(id)` opens a modal containing the Category / Course-unit / Topics pickers
  plus the current place and its reason.
- Changing a picker shows the existing `teach()` bar inside the modal. Save closes it and
  refreshes the tree and the details.
- `card()` gets a **Wrong place?** button. Tree file rows get `contextmenu` with "Wrong place?",
  "View", "Open", "Show in folder". The details panel gets a **Wrong place?** button next to
  Open.
- Escape or the backdrop closes it, and focus returns to the opener.

- [ ] Check in the app (preview server on a DB copy): open the dialog from a card, a tree row
  and the details; move a file to another category with "Just this file"; the tree updates.
- [ ] Commit `"Wrong place? button on every file"`.

### Task 5: Rules screen in plain language

**Files:** `web/fixing.js`, `web/organiser.js` (replace the rules part of `showManage`),
`web/style.css`.

**Interfaces:**
- The rules list shows sentences, each like: "If **what it's about** mentions "logo" → put in
  **Logos & brand assets** · 14 files", with [Edit] [Turn off] [Delete].
- **New rule** opens the builder:
  - a "Describe it in your own words" box with an [Understand] button that calls
    `action:"parse"`
  - dropdowns: field (plain labels), op, value, then target type (Category / Topic / Course or
    unit) and target
  - a live preview line from `action:"preview"`, listing up to 20 names
  - [Save rule]
- **Edit** opens the same builder filled in and saves with `action:"update"`.
- The teach bar's "Always" form uses the same plain labels.

- [ ] Check in the app: create a rule from a sentence, edit it, see counts change, delete it.
- [ ] Commit `"Rules screen in plain language with New and Edit"`.

### Task 6: Settings screen and welcome guide

**Files:** `web/fixing.js`, `web/index.html` (gear button), `web/style.css`.

**Interfaces:**
- **Settings** has these fields, with Browse… where `window.pywebview` exists:
  - folder
  - large-file MB
  - check seconds
  - auto-read toggle
  - private words (chips)
  - **AI** fields under a collapsed "Advanced"
- It also has a [Re-scan everything] button, [Show the welcome guide], and [Save] showing errors
  inline.
- **The welcome guide** has three screens as in the spec. It shows when
  `!values.setup_done && index_empty`. Finish saves `setup_done:true` and `root`, then starts
  the index.

- [ ] Check in the app: change the MB limit and see the error for -5; private word added; guide
  forced via the "Show the welcome guide" button.
- [ ] README section "Fixing things and settings". Commit `"Settings screen and welcome guide"`.
