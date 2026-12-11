# General File Organiser Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn File Atlas from a course organiser into a general one. Every file gets one category, any number of topics, labels, a description and explained connections, and the owner can correct things and have Atlas learn from them.

**Architecture:** The new pipeline runs after the existing `indexer.index()` and `structure.build()`. Each stage is its own module:
1. preflight
2. labels
3. kind (deterministic, then a model pick)
4. image description (background job sharing the OCR model swap)
5. category resolution (manual → rules → examples → kind → unknown)
6. topics (courses unchanged, plus entity topics and suggestions)
7. links

`engine.py` serves the new tree and details, `server.py` adds endpoints, and `web/` adds the controls. Course/unit placement (`items.node_id`, `structure.py`) stays as it is.

**Tech Stack:** Python 3.10+ stdlib + numpy + Pillow + PyMuPDF (already required), SQLite, LM Studio (Qwen 2.5 7B, nomic-embed, Gemma 4 12B), plain JS. Tests use pytest (installed) with throwaway SQLite files; model calls are faked.

**Spec:** `docs/superpowers/specs/2026-12-11-general-organiser-design.md`

## Global Constraints

- No new Python dependencies; no network use except LM Studio on 127.0.0.1 (enforced by `config.py`).
- Protected files: name only. No text extraction, embeddings, captions or model calls, ever.
- Atlas never moves, renames or deletes files on disk.
- Every model result is cached by file sha1 (plus the heading-list version for kind picks); unchanged files are never re-processed.
- Course/unit detection and placement in `structure.py` must not change. `scratchpad/rebuild_diff.py`-style comparison must show 0 course placement changes.
- Exactly one category per item (`items.kind_id`); zero or more topics (`item_topics`); anything set by hand is never changed by the pipeline.
- Example thresholds: cosine ≥ 0.85 (≥ 0.80 when the target has 3+ examples) and a margin ≥ 0.03 over every other target.
- Topic creation: ≥ 2 files sharing a specific subject, not only versions/copies, subject not generic; > 40 files → suggestion, not a topic.
- No confidence percentages anywhere in the interface.
- Background jobs (image description, kind picking) can be stopped and resume; search and browsing keep working meanwhile.

## Review Focus

1. **A file whose name looks secret but is ordinary** (`token_ring_notes.pdf`) and **a real key with an innocent name** (`notes.txt` containing `-----BEGIN OPENSSH PRIVATE KEY-----`). The first should be treated like any other file; the second must be protected before any text is stored. Tested in Task 3.
2. **The owner's hand-set category or removed topic surviving a full rebuild and re-index.** Pinned values must not move. Tested in Task 8 and Task 10.
3. **Gemma unavailable or returning junk JSON for an image.** The image stays "description pending", the job continues, and nothing crashes. Tested in Task 7.
4. **Renaming or hiding a heading that files or rules point to.** The files keep the same `id`; a hidden heading's files show under "Other & unsorted › Unknown files" with a note. Tested in Task 2 (ids stay stable) and Task 12 (hidden heading's files).
5. **Huge or odd images** (100 MP photo, animated GIF, SVG, corrupt PNG). They must be downscaled or skipped without blocking the job. Tested in Task 7.

---

### Task 1: Test harness and schema migration

**Files:**
- Create: `tests/conftest.py`, `tests/test_db_migration.py`
- Modify: `atlas/db.py` (schema + `migrate(con)` called from `connect`)

**Interfaces:**
- Produces: fixture `con` (fresh migrated DB in `tmp_path`), fixture `add_item(con, **cols) -> int` (inserts an `items` row with sane defaults: `path`, `rel`, `name`, `kind='file'`, `ext`, `size`, `mtime`, `sha1`, `category`).
- Produces schema:
  - `items` + `description TEXT, main_subject TEXT, kind_id TEXT, kind_source TEXT, kind_reason TEXT, describe_status TEXT`
  - `edges` + `reason TEXT`
  - new tables:
    - `headings(id TEXT PRIMARY KEY, grp TEXT, name TEXT, description TEXT, hidden INT DEFAULT 0, user_added INT DEFAULT 0)` (owner overrides only)
    - `labels(item_id INT, dim TEXT, value TEXT, source TEXT, PRIMARY KEY(item_id, dim, value))`
    - `item_topics(item_id INT, node_id INT, source TEXT, reason TEXT, PRIMARY KEY(item_id, node_id))`
    - `item_topic_blocks(item_id INT, node_id INT, PRIMARY KEY(item_id, node_id))`
    - `examples(item_id INT, target_type TEXT, target TEXT, created REAL, PRIMARY KEY(item_id, target_type, target))`
    - `rules(id INTEGER PRIMARY KEY, target_type TEXT, target TEXT, field TEXT, op TEXT, value TEXT, basis TEXT, enabled INT DEFAULT 1, created REAL)`
    - `suggestions(id INTEGER PRIMARY KEY, kind TEXT, payload TEXT, status TEXT DEFAULT 'open', created REAL)`
  - `nodes.kind` may be `'topic'`.

- [ ] **Step 1: Write failing tests.** `test_fresh_db_has_new_tables` asserts each new table exists via `sqlite_master`. `test_migrates_old_db` builds a DB with the pre-change `items` and `edges` columns, calls `db.connect` on it, and asserts `description`, `kind_id` and `edges.reason` now exist and existing rows are intact.
- [ ] **Step 2: Run** `python -m pytest tests/test_db_migration.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `migrate(con)` in `atlas/db.py`: `CREATE TABLE IF NOT EXISTS` for the new tables, plus `ALTER TABLE … ADD COLUMN` guarded by `PRAGMA table_info`. Call it at the end of `connect()`.
- [ ] **Step 4: Run** the tests; then `python -c "from atlas import config,db; db.connect(config.load()['db_path'])"` on a *copy* of the real DB. Expected: PASS, no error.
- [ ] **Step 5: Commit** `feat: schema for categories, topics, labels, rules and examples`.

### Task 2: Heading list

**Files:**
- Create: `atlas/headings.json`, `atlas/headings.py`, `tests/test_headings.py`

**Interfaces:**
- Produces:
  - `headings.json`: `{"version": 1, "groups": [{"id": "images", "name": "Images & graphics", "headings": [{"id": "images.logos", "name": "Logos & brand assets", "description": "...", "includes": [...], "excludes": [...], "broad": ["image", "document"]}]}]}`. `broad` lists which `items.category` values may get this heading.
  - `load(con) -> list[dict]`: shipped headings merged with `headings` table overrides; each dict has `id, group, group_name, name, description, includes, excludes, broad, hidden, user_added`.
  - `by_id(con) -> dict[str, dict]`
  - `candidates(con, broad: str) -> list[dict]` (visible headings allowed for that category)
  - `list_version(con) -> str` (shipped version + hash of overrides; used in cache keys)
  - `set_override(con, id, *, name=None, hidden=None, description=None)` and `add_heading(con, group_id, name, description) -> str` (id `user.<slug>`)
  - Constants: `UNKNOWN = "other.unknown"`, `PROTECTED = "protected.credentials"`, `INCOMPLETE = "other.incomplete"`, `ARCHIVES = "other.archives"`.

- [ ] **Step 1: Write `headings.json`** with exactly the 12 groups and headings of spec §5.2. Ids used by other tasks must exist with these exact names: `study.syllabus, work.reports, records.identity, images.photos, images.logos, images.icons, design.sources, design.fonts, design.3d, media.companion, code.projects, code.scripts, code.notebooks, code.datasets, code.ai_models, code.databases, code.config, code.engineering, code.circuits, games.games, games.mods, games.saves, software.apps, software.disk_images, software.logs, software.links, communication.emails, communication.contacts, protected.credentials, other.archives, other.unknown, other.incomplete`. Group ids: `study, work, records, images, design, media, code, games, software, communication, protected, other`. Each heading has a one-sentence `description` and the tie-break wording from the spec in `includes`/`excludes` (e.g. `records.identity` includes "scans or photos of ID cards and passports"; `images.photos` excludes "photos of documents (use the document's own heading)").
- [ ] **Step 2: Write failing tests:**
  - `test_every_heading_unique_and_grouped`: ids unique, 12 groups, ≥ 80 headings.
  - `test_override_renames_but_keeps_id`
  - `test_hidden_heading_excluded_from_candidates`
  - `test_add_heading_appears_in_candidates`
  - `test_list_version_changes_when_overridden`
  - `test_candidates_by_broad`: `candidates(con, "image")` contains `images.logos` and not `media.music`.
- [ ] **Step 3: Run** `python -m pytest tests/test_headings.py -v`. Expected: FAIL.
- [ ] **Step 4: Implement** `atlas/headings.py`.
- [ ] **Step 5: Run** the tests. Expected: PASS.
- [ ] **Step 6: Commit** `feat: fixed heading list with owner overrides`.

### Task 3: Preflight (protected and incomplete files)

**Files:**
- Create: `atlas/preflight.py`, `tests/test_preflight.py`
- Modify: `atlas/extract.py` (call preflight before extracting), `atlas/indexer.py` (`purge_secrets` also purges content-detected secrets)

**Interfaces:**
- Produces: `check(path: str, name: str) -> str | None`. It returns `"protected"`, `"incomplete"` or `None`, and reads at most the first 4 KB of the file for content markers.
- Markers:
  - `-----BEGIN [A-Z ]*PRIVATE KEY-----`
  - `-----BEGIN PGP PRIVATE KEY BLOCK-----`
  - extensions `.kdbx .keystore .jks .pem .key .pfx .p12 .ovpn`
  - the existing `extract.SECRET_NAMES` name rule, **tightened**: `token`/`secret`/`key` must stand alone or as `api_key`, `secret_key`, `access_token`, `.key`.
- Incomplete extensions: `.crdownload .part .partial .tmp .download .opdownload`.

- [ ] **Step 1: Write failing tests:**
  - `test_private_key_with_innocent_name_is_protected`: `notes.txt` containing an OpenSSH header → `"protected"`.
  - `test_token_ring_notes_is_not_protected`: `token_ring_notes.pdf` → `None`.
  - `test_env_and_kdbx_protected`
  - `test_crdownload_incomplete`
  - `test_unreadable_file_returns_none_not_crash`: missing path → `None`.
- [ ] **Step 2: Run** `python -m pytest tests/test_preflight.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `check`. In `extract.py`, when `check(...) == "protected"`, return the existing "skipped (looks like a secret/credential file)" result. When it is `"incomplete"`, return `[]` with note `"incomplete download"`.
- [ ] **Step 4: Run** the tests plus a full `python run.py index` on a DB copy. Expected: PASS; the log shows no new errors.
- [ ] **Step 5: Commit** `feat: preflight protects keys by content and skips partial downloads`.

### Task 4: Labels

**Files:**
- Create: `atlas/labels.py`, `tests/test_labels.py`

**Interfaces:**
- Produces: `compute(item: dict, path: str) -> list[tuple[str, str]]` as `(dim, value)` pairs, and `store(con, item_id, pairs, source="auto")`, which replaces that item's `auto` labels and keeps `manual` ones.
- Dims and values:
  - **format:** the extension without the dot.
  - **origin:**
    - `ai-generated` from the name regex `(?i)^(chatgpt image|dall[·.\-]?e|midjourney|firefly|gemini_generated|leonardo|stable.?diffusion|sd_)` **or** PNG text chunks `parameters`/`Software` containing `Stable Diffusion|DALL|Midjourney|ComfyUI|NovelAI` **or** a C2PA `jumb` box.
    - `screenshot`: name `(?i)screenshot|screen shot|snip|capture` or a common screen size.
    - `camera`: EXIF `Make`/`Model`.
    - `whatsapp`: name `WhatsApp (Image|Video|Audio)|IMG-\d{8}-WA`.
    - `handwritten`: `ocr_pages` rows exist.
    - `scanned`: `needs_ocr = 1`.
  - **characteristic:** `editable-source` (psd, ai, fig, xd, blend, kicad_pcb, …) and `transparent` (alpha channel).
  - **status:** see Task 8.

- [ ] **Step 1: Write failing tests** with tiny generated images (Pillow) in `tmp_path`:
  - `test_chatgpt_name_is_ai_generated`
  - `test_png_parameters_chunk_is_ai_generated`
  - `test_plain_photo_not_ai_generated`
  - `test_exif_camera`
  - `test_whatsapp_name`
  - `test_transparent_png`
  - `test_manual_labels_survive_store`
- [ ] **Step 2: Run** `python -m pytest tests/test_labels.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** with Pillow (`Image.open(...).info`, `getexif()`), reading only headers. Wrap each probe in `try/except`; a probe that fails adds nothing.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: format, origin and characteristic labels`.

### Task 5: Deterministic kind

**Files:**
- Create: `atlas/kinds.py`, `tests/test_kinds.py`

**Interfaces:**
- Consumes: `headings.by_id`, `headings.PROTECTED/INCOMPLETE/UNKNOWN`.
- Produces: `rule_kind(item: dict, preflight: str | None) -> tuple[str, str] | None` returning `(heading_id, reason)`. It checks, in order:
  1. preflight
  2. bundles: `category` `code-project → code.projects`, `game-mod → games.mods`, `tool → software.apps`
  3. `is_anchor → study.syllabus`
  4. the extension table: fonts `.ttf .otf .woff .woff2 → design.fonts`; `.iso .img .vhd .vmdk → software.disk_images`; `.torrent .url .webloc .lnk → software.links`; `.srt .vtt .ass .m3u .m3u8 → media.companion`; `.gguf .safetensors .onnx .pt .pth .ckpt → code.ai_models`; `.ipynb → code.notebooks`; `.exe .msi .apk .msix .appx .dmg → software.apps`; `.sqlite .db .sql → code.databases`; `.pkt .m .slx .mlx .ino .ttt .ned .step .stp .dwg .dxf → code.engineering`; `.kicad_pcb .sch .brd .asc → code.circuits`; `.psd .ai .fig .xd .sketch → design.sources`; `.blend .fbx .obj .stl .glb .gltf → design.3d`; `.patch .diff → code.scripts`; `.eml .msg → communication.emails`; `.vcf .ics → communication.contacts`; `.kml .gpx .geojson .csv .parquet .jsonl → code.datasets`; `.log .dmp → software.logs`; `.json .yaml .yml .toml .ini .cfg .conf → code.config` (when not a dataset by size > 1 MB); code extensions in `scan.CODE_EXT → code.scripts`; `.gba .nds .nes .sfc .gb .gbc .n64 .z64 → games.games`; `.mca`/`.mcworld`/save folders → `games.saves`
  5. tiny images ≤ 64 px on both sides → `images.icons`
  6. otherwise `None`.

- [ ] **Step 1: Write failing tests:** one parametrised test `test_rule_kind_table` covering one extension per row above, plus `test_protected_wins`, `test_bundle_category`, `test_cif_anchor_is_syllabus`, `test_tiny_png_is_icon`, `test_plain_pdf_returns_none`.
- [ ] **Step 2: Run** `python -m pytest tests/test_kinds.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `rule_kind`. Every returned id must exist in `headings.json`, so add `test_all_rule_ids_exist`.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: deterministic kinds for unambiguous formats`.

### Task 6: Model kind picking (documents and other text)

**Files:**
- Modify: `atlas/kinds.py`
- Test: `tests/test_kinds_model.py`

**Interfaces:**
- Consumes: `LLM.chat_json(messages, schema, max_tokens)` (existing, cached in `llm_cache`), `headings.candidates`, `headings.list_version`.
- Produces: `model_kind(llm, con, item: dict, description: str) -> tuple[str, str, str] | None` returning `(heading_id, reason, main_subject)`. The schema is `{"kind": {"enum": [candidate ids]}, "reason": str, "main_subject": str}`. The cache key includes `sha1 + list_version`. It returns `None` on a model error or an id outside the candidates.
- Produces: `doc_description(con, item_id) -> str`, with no model call. For documents it is the title/first heading plus the first ~600 characters of extracted text. For audio, video, archives, installers and other files it is the name, folder, size, duration/dimensions where cheap to read (Pillow for images, and the extension's container header is not parsed beyond that), and for archives the first 40 entry names already read by `extract.py`.
- Produces: `run_kinds(cfg, con, progress, stop) -> int`. It processes every non-protected item without `kind_id` (or whose cached version differs): `rule_kind` first, then `model_kind`; it stores `kind_id`, `kind_source='kind'`, `kind_reason`, `main_subject`, and falls back to `headings.UNKNOWN` with reason "no heading fits". Items whose `describe_status` is `pending` (images awaiting Gemma) are skipped. It returns the count processed and commits every 25 items.

- [ ] **Step 1: Write failing tests** with a fake LLM class (`chat_json` returns canned dicts):
  - `test_model_choice_must_be_candidate`: the fake returns `"media.music"` for a PDF → `None`.
  - `test_valid_choice_stored`
  - `test_cache_key_includes_list_version`
  - `test_run_kinds_falls_back_to_unknown`
  - `test_run_kinds_skips_protected`
  - `test_run_kinds_respects_stop`
- [ ] **Step 2: Run** `python -m pytest tests/test_kinds_model.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.** The prompt gives: file name, folder (`rel` parent), description, and the candidates as `id: name — description (includes …; excludes …)`. Rules: "choose by what the file is used for; format and origin don't decide".
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: local model picks a document's heading from the fixed list`.

### Task 7: Image description job (Gemma)

**Files:**
- Create: `atlas/describe.py`, `tests/test_describe.py`
- Modify: `atlas/ocr.py` (move `_swap_to_vision`, `_swap_back` and `_ask` into a shared helper `atlas/vision.py`; `ocr.py` imports them, with no behaviour change)

**Interfaces:**
- Produces in `atlas/vision.py`: `swap_to_vision(cfg, log)`, `swap_back(cfg, log)`, `ask_image(cfg, jpeg: bytes, prompt: str, max_tokens: int) -> str`.
- Produces in `atlas/describe.py`:
  - `prepare_image(path) -> bytes | None`: first frame; SVG rendered via PyMuPDF; downscaled to ≤ 1024 px; JPEG; `None` if corrupt or > 200 MP.
  - `describe_image(cfg, path, candidates: list[dict]) -> dict | None`: parses JSON `{caption, visible_text, main_subject, kind, is_document_photo}`; `kind` must be one of the candidate ids, otherwise it is dropped; `None` when the model output can't be parsed.
  - `pending(con) -> list[row]`: images with `describe_status` NULL or `'pending'`, not protected, and not tiny icons; newest first.
  - `run_describe(cfg, con, progress, stop) -> int`: swaps models once, processes the pending images, and swaps back in a `finally`. For each image it stores `description` (caption + visible text), `main_subject`, `describe_status='done'`, embeds the description with nomic into `items.vec`, and adds a `chunks` row so search finds it. When `describe_image` returns `None` it sets `describe_status='failed'` and continues.
  - The cache is `llm_cache` keyed `img:<sha1>:<list_version>`.

- [ ] **Step 1: Write failing tests** with a monkeypatched `vision.ask_image`:
  - `test_prepare_handles_gif_svg_corrupt_huge`: 4 fixture files; the corrupt and huge ones → `None`, the others → bytes ≤ 1024 px.
  - `test_junk_json_marks_failed_and_continues`
  - `test_kind_outside_candidates_dropped`
  - `test_description_becomes_searchable`: after `run_describe`, an FTS query for a caption word finds the item.
  - `test_stop_swaps_back`: `stop` returns True after the first image, and `swap_back` was still called.
- [ ] **Step 2: Run** `python -m pytest tests/test_describe.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `vision.py` (a move, not a rewrite) and `describe.py`. The prompt asks for a one-to-two-sentence plain caption, any visible text, the main subject as a short noun phrase (brand, project, person-free description), and a kind from the listed image headings.
- [ ] **Step 4: Run** `python -m pytest tests -v`. Expected: all PASS. Then `python run.py ocr` on a DB copy still works (no regressions).
- [ ] **Step 5: Commit** `feat: describe images with the local vision model`.

### Task 8: Category resolution, rules and examples

**Files:**
- Create: `atlas/learning.py`, `atlas/organise.py`, `tests/test_category.py`

**Interfaces:**
- Produces in `learning.py`:
  - `match_rule(rule: dict, item: dict, labels: set[str]) -> bool`. Fields are `description | name | folder | extension | kind`; ops are `contains | starts_with | equals`; matching is case-insensitive.
  - `rule_basis(field) -> str`: `"content"` for description/kind, `"name"` for the rest.
  - `example_targets(con, target_type) -> dict[str, np.ndarray]` (the stacked vectors of each target's examples).
  - `nearest_target(vec, targets) -> tuple[str, float, str] | None`: returns `(target, score, example_item_name)`, applying the thresholds from Global Constraints.
  - `preview(con, item_id, target_type, target) -> list[dict]`: the files that would also change if this item became an example.
  - `suggest_rule(con, item_id, target_type, target) -> dict`, using the strongest clue in this order: description keyword shared with other files in the target → kind → folder → longest common name prefix of ≥ 3 characters.
- Produces in `organise.py`: `resolve_category(con, item: dict, labels, rules, cat_examples) -> tuple[str, str, str, bool]` returning `(kind_id, source, reason, conflict)`, in this order:
  1. manual
  2. content rule
  3. name rule, unless the content kind differs → keep the content kind with `conflict=True`
  4. example
  5. kind
  6. unknown
- Produces: `apply_categories(con) -> dict` (counts). It writes `kind_id`/`kind_source`/`kind_reason` for non-manual items, and sets the status labels `needs-review`/`rule-conflict`. Manual items are never touched.
- Produces: `set_category(con, item_id, kind_id, remember: bool)`. It sets `kind_source='manual'` and the label `manually-placed`, and, when `remember` is set, inserts an `examples` row.

- [ ] **Step 1: Write failing tests:**
  - `test_manual_category_survives_apply`
  - `test_content_rule_beats_kind`
  - `test_name_rule_loses_to_content_and_flags_conflict` (the spec's IMG_001 + ONGC logo case: name rule `IMG → images.photos`, content kind `images.logos` → `images.logos`, conflict=True)
  - `test_name_rule_applies_when_content_agrees_or_unknown`
  - `test_example_threshold_and_margin` (cosines 0.86 vs 0.84 → none; 0.90 vs 0.80 → match)
  - `test_three_examples_lower_threshold`
  - `test_preview_lists_lookalikes`
  - `test_suggest_rule_prefers_description_keyword`
- [ ] **Step 2: Run** `python -m pytest tests/test_category.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** both modules.
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: category resolution with rules, examples and conflict flags`.

### Task 9: Entity topics and suggestions

**Files:**
- Create: `atlas/topics.py`, `tests/test_topics.py`
- Modify: `atlas/structure.py` (`cluster_rest` no longer creates `cluster` nodes; it hands its clusters to `topics.add_cluster_suggestions`). `mark_personal`/`personal` nodes are removed (those files now get Records categories via kinds); `attach_clusters` becomes `attach_topics` (an entity topic whose files are mostly in one course gets `parent` = that course).

**Interfaces:**
- Produces:
  - `normalise_subject(s: str) -> str | None`: lowercases, singularises with `structure._stem`, strips noise, and maps known aliases (course aliases, `EXTRA_ALIASES`). Generic subjects return `None`, using the stop-list `GENERIC_SUBJECTS = {"notes","note","report","image","photo","document","assignment","file","screenshot","presentation","lab","task","project","diagram","logo","icon","template","form","untitled","copy"}` plus any subject held by ≥ 8% of all items.
  - `build_topics(con) -> dict`. It groups items by normalised `main_subject`, plus exact entity mentions in names. For groups with ≥ 2 items that are not all mutual duplicates/versions:
    - if ≤ 40 → creates or updates a `nodes(kind='topic', name=<display subject>)` and `item_topics(source='entity', reason="about <subject>")`
    - if > 40 → a suggestion
    - It never adds a pair listed in `item_topic_blocks`, never removes `source='manual'` rows, and deletes topics that have no members left.
  - `add_cluster_suggestions(con, clusters: list[tuple[str, list[int]]])`, stored as `suggestions(kind='topic', payload={"name","items"})`. Duplicates of existing open suggestions are skipped.
  - `accept_suggestion(con, sid, name=None)` and `dismiss_suggestion(con, sid)`
  - `set_topics(con, item_id, add: list[int|str], remove: list[int], remember: bool)`: a string means a new topic name. A removed topic is added to blocks. With `remember`, an `examples(target_type='topic')` row is added.
  - `apply_topic_rules_and_examples(con)`: topic rules and topic examples (same thresholds) add `item_topics` with `source` `rule` or `example`.
  - `migrate_old_groups(con)`, run once: `personal` nodes deleted; `cluster` nodes → suggestions (or topics when ≥ 60% of members share a normalised subject); item `node_id`s that pointed at those nodes are cleared.

- [ ] **Step 1: Write failing tests:**
  - `test_two_files_same_subject_make_topic` (ONGC logo + ONGC proposal)
  - `test_versions_only_do_not_make_topic`
  - `test_generic_subject_ignored`
  - `test_over_40_becomes_suggestion`
  - `test_file_in_two_topics`
  - `test_blocked_topic_not_readded_after_rebuild`
  - `test_manual_topic_kept_after_rebuild`
  - `test_accept_and_dismiss_suggestion`
  - `test_migrate_personal_and_clusters`
- [ ] **Step 2: Run** `python -m pytest tests/test_topics.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `topics.py` and the `structure.py` changes.
- [ ] **Step 4: Run** `python -m pytest tests -v`, then the rebuild-and-compare script (`scratchpad/rebuild_diff.py`, extended to print course/unit `node_id` changes separately). Expected: tests PASS; 0 course/unit placement changes.
- [ ] **Step 5: Commit** `feat: entity topics, suggestions and multi-topic membership`.

### Task 10: Connections with reasons

**Files:**
- Create: `atlas/links.py`, `tests/test_links.py`
- Modify: `atlas/structure.py` (`similarity_edges` writes `reason`), `atlas/indexer.py` (`mark_duplicates` writes `reason`)

**Interfaces:**
- Produces: `build_links(con) -> dict`, which replaces edges of the kinds `series`, `mentions` and `together` (the others are untouched).
  - **series:** same folder, and names equal after stripping a trailing `[-_ ]?\d+|[-_ ](front|back|side|profile|hero|3q|top|bottom|left|right)` and `( \(\d+\))?`. Reason: "same series: <stem>".
  - **mentions:** a's `description`/text (first 8000 chars) contains b's topic subject or b's distinctive name stem (≥ 5 chars, not generic). Reason: "mentions '<term>'".
  - **together:** same folder, `|mtime_a − mtime_b| ≤ 120 s`, item-vector cosine ≥ 0.6. Reason: "downloaded together".
- Produces: `connections(con, item_id, limit=10) -> list[dict]` returning `{id, name, kind, reason, weight}`, strongest first, across all edge kinds.

- [ ] **Step 1: Write failing tests:**
  - `test_series_april_tags`: `april_36h11-0..6.png` are linked, and `april_36h11-5 (1).png` is a duplicate, not a separate series member.
  - `test_series_bob_views`
  - `test_mentions_topic_subject`
  - `test_together_requires_similarity`
  - `test_connections_sorted_and_limited`
- [ ] **Step 2: Run** `python -m pytest tests/test_links.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** `links.py`. Fill `reason` in the existing edge writers ("same content", "newer version", "similar content (0.87)").
- [ ] **Step 4: Run** the tests. Expected: PASS.
- [ ] **Step 5: Commit** `feat: series, mention and downloaded-together links with reasons`.

### Task 11: Pipeline wiring and background jobs

**Files:**
- Modify: `atlas/organise.py` (add `organise(cfg, con, progress, stop) -> dict`), `atlas/server.py` (`run_job`), `run.py` (new command `organise`), `atlas/engine.py` (`stats`)
- Test: `tests/test_pipeline.py`

**Interfaces:**
- Produces: `organise(...)`, which runs, in order:
  1. labels for new or changed items
  2. `kinds.run_kinds`
  3. `organise.apply_categories`
  4. `topics.build_topics` + `apply_topic_rules_and_examples` + `attach_topics`
  5. `links.build_links`
  6. `db.bump_version`

  It returns counts.
- `server.run_job` order:
  1. index
  2. `structure.build` (if changed)
  3. `organise`
  4. OCR (existing rule)
  5. `describe.run_describe` if `auto_ocr` and images are pending, then `organise` again

  The state gains `"describing": bool` and the stop flag is reused.
- New endpoint `POST /api/describe {start|stop}`, mirroring `/api/ocr`.
- `stats()` gains `categorised, unknown, topics, describe_pending, review_count`.

- [ ] **Step 1: Write a failing test**, `test_organise_end_to_end`, with fake LLM/vision on a temp DB containing: a PDF, a ChatGPT image (fake caption "ONGC logo"), an ONGC proposal PDF (fake `main_subject` "ONGC"), a `.ttf`, a `.crdownload`, and `id_rsa`. Assert:
  - categories `images.logos`, `work.reports`, `design.fonts`, `other.incomplete`, `protected.credentials`
  - a topic "ONGC" with both ONGC files
  - nothing protected has a `description` or `vec`
- [ ] **Step 2: Run** `python -m pytest tests/test_pipeline.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement** the wiring and `run.py organise`.
- [ ] **Step 4: Run** `python -m pytest tests -v`, then `python run.py organise` on a DB copy. Expected: PASS; the log shows counts; it finishes in < 20 min with the real Qwen.
- [ ] **Step 5: Commit** `feat: run the organiser after indexing, image description in the background`.

### Task 12: Engine and API for the new tree, details and corrections

**Files:**
- Modify: `atlas/engine.py` (`tree`, `item`, `graph`, `search`), `atlas/server.py`
- Test: `tests/test_api.py` (starts `make_server` on a free port with a temp DB and fake models; calls with `X-Atlas: 1`)

**Interfaces:**
- `GET /api/tree` → `{"topics": [course nodes as now + topic nodes], "categories": [{"key","label","count","children":[heading nodes with items, empty ones with count 0]}], "smart": [{"key","label","count"}]}`. A file appears under its category and each of its topics; group counts are distinct files.
- `GET /api/smart?key=needs-review|recent|duplicates|versions|handwritten|logos|ai-generated` → `{items:[...]}`; `needs-review` includes the open suggestions.
- `GET /api/item?id=` adds `category {id,name,source,reason}`, `topics [{id,name,source,reason}]`, `labels {dim:[values]}`, `description`, `connections` (from `links.connections`).
- `POST /api/category {item, kind_id, remember, rule}` → `{"moved": [...], "rule": {...}|null}`. With `rule: true` and no rule body, it returns the `suggest_rule` proposal without saving; with a rule body it saves it.
- `POST /api/preview {item, target_type, target}` → `{"items": [...]}`
- `POST /api/topics {item, add:[id|name], remove:[id], remember}`
- `GET/POST /api/rules` (list with `count`, create, update, `enabled`, delete)
- `GET/POST /api/headings` (list, rename, hide, add)
- `POST /api/suggestion {id, action: accept|dismiss, name?}`
- `POST /api/conflict {item, action: keep|follow}`: `keep` pins the current category; `follow` pins the rule's target and marks the rule `basis='name-strict'` so content no longer overrides it.
- `search()` also matches `items.description` and labels (via `rebuild_item_fts`), and result rows include `category` and `topics`.
- `graph()`: topic and category-group hubs; files link to each of their topics and to their category group; edges carry `reason`.

- [ ] **Step 1: Write failing tests**, one per endpoint above, including:
  - `test_file_listed_under_category_and_topic`
  - `test_conflict_follow_makes_rule_strict`
  - `test_hidden_heading_files_show_under_unknown_with_note`
  - `test_search_finds_image_by_caption`
- [ ] **Step 2: Run** `python -m pytest tests/test_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `python -m pytest tests -v`. Expected: PASS.
- [ ] **Step 5: Commit** `feat: API for categories, topics, smart views, rules and headings`.

### Task 13: Interface

**Files:**
- Modify: `web/index.html`, `web/app.js`, `web/graph.js`, `web/style.css`

**Interfaces:**
- Consumes the Task 12 endpoints.
- **Sidebar:** three sections, *Topics* (Courses ▸ units as now, then topics), *Categories* (groups ▸ headings; count-0 headings in the muted colour) and *Smart views* (Needs review shows a count badge).
- **Details panel**, from top to bottom:
  1. name/path/open buttons (as now)
  2. **Category ▾** (searchable select of visible headings)
  3. **Topics** chips with × and "+ add topic" (autocomplete; typing a new name creates one)
  4. after any change, an inline bar: ☐ Remember for similar files (shows "would also change N files", an expandable list with per-file untick), ☐ Always (make a rule) (shows the editable rule: where to look / contains-starts-with-equals / value / target; name-based rules show "may be overridden by content"), [Save]
  5. labels as small tags
  6. description
  7. connections list with reasons
  8. reason lines for the category and each topic
- **Needs review view:** rule conflicts with [Keep] / [Follow my rule]; topic suggestions with [Make topic] [Rename…] [Dismiss].
- **Settings drawer:** "Rules" (table with count, enable toggle, edit, delete) and "Headings" (rename, hide, add with a one-line description).
- **Status bar:** "Describing images 34/191 [Stop]", next to the handwriting job.
- **Network:** the scope select gains "Topics & categories"; tooltips on edges show the reason.

- [ ] **Step 1: Implement the sidebar and smart views.** Run the app (`pythonw app.py`) and check: every file is reachable; the ONGC fixture logo appears under both places (use a temp root in `config.local.json` with the Task 11 fixture files).
- [ ] **Step 2: Implement the details panel controls and the remember/rule bar.** Check: changing a category with Remember shows the preview count; saving moves the listed files; reopening after a restart keeps them.
- [ ] **Step 3: Implement Needs review, Rules and Headings.** Check: a name-rule conflict appears; Follow makes it stick across `python run.py organise`; a heading rename shows everywhere.
- [ ] **Step 4: Implement the status bar job and the network changes.** Check: Stop halts describing within one image; the network shows topic hubs and edge reasons on hover.
- [ ] **Step 5: Commit** `feat: interface for categories, topics, corrections and review`.

### Task 14: Real-data rollout and verification

**Files:**
- Modify: `audit.py` (add category/topic checks), `README.md`
- Create: `scripts/verify_organiser.py` (reads the live DB read-only and prints the metrics below)

- [ ] **Step 1: Back up** `data/atlas.db` to `data/atlas.backup-<date>.db` (git-ignored). Run `python run.py organise`, then start the app and let image description finish (~50 min, in the background).
- [ ] **Step 2: Run** `python scripts/verify_organiser.py`. Expected:
  - every item has `kind_id`
  - `other.unknown` < 5% of items
  - 0 course/unit `node_id` changes versus the backup
  - no protected item has `description`/`vec`/`chunks`
  - topic count and size distribution printed: no topic > 40, and none consisting only of versions
- [ ] **Step 3: Spot check** 50 random non-course files (the script prints them with category, topics and reasons). Expected: ≥ 45 sensible. Fix the heading definitions or thresholds where they aren't, then rerun Step 2.
- [ ] **Step 4: Search check.** "ONGC logo" / "logo I generated" finds the generated logo images; "binary exponential backoff" finds that PDF.
- [ ] **Step 5: Update `README.md`** (categories, topics, labels, corrections, rules, image description) and commit `docs: general organiser` plus any tuning changes.
