# File Atlas for everyone: easy fixing, real folders, voice, installer

Date: 2026-12-12. Status: approved in conversation ("Yes, go with that … Your pick").

## Why

Today File Atlas works well for its author, who can read code and edit JSON. The goal is that
**anyone** can download one installer, run it on their own laptop and use Atlas without Python,
LM Studio or editing files. Atlas also needs to fix its own mistakes easily, turn the structure
it shows into real folders when you ask, and take spoken requests.

It stays **fully offline after setup**. The one exception is the first-start model download,
which the user agrees to and which shows its size first.

## Order (each part ships, is tested and is committed before the next starts)

1. **Easy fixing:** a "Wrong place?" button, a Rules screen in plain language, a Settings screen
   and a first-start guide.
2. **Make it real:** move a topic, course, unit or category's files into real folders, with a
   preview, shared-file choices and Undo.
3. **Voice:** speak (or type) a request; Atlas proposes the action and you confirm it.
4. **Installer:** a `FileAtlas-Setup.exe` with a built-in AI engine and a first-start model
   download, tested in Windows Sandbox.

## Anti-goals (would make it a failure even if it "works")

- Any audio, file text or file name leaving the machine. That includes the browser's or Windows'
  online speech recognition, and any telemetry.
- Files moving on disk without an explicit click. Only real-folder batches move files, and every
  batch can be undone.
- Breaking the author's current setup. The LM Studio mode keeps working, and his index and
  corrections survive every step.
- A new user getting stuck in a JSON file or a terminal.

---

## Part 1: Easy fixing

### 1a. "Wrong place?"
- A **Wrong place?** button on every result card, in the details panel, and in a right-click
  menu on file rows in the tree.
- It opens one dialog titled "Where does *{file}* belong?", with three pickers: Category,
  Course / unit and Topics (the same choices the details panel has today).
- After a pick, the existing learning options appear:
  - **Just this file**, the default
  - **Also similar files**, with the look-alike preview and tick boxes, as today
  - **Always (make a rule)**, which opens the rule builder from 1b already filled in
- It reuses today's endpoints (`/api/category`, `/api/course`, `/api/topics`, `/api/preview`,
  `/api/propose_rule`). The details-panel pickers stay.
- **Why here, in one line:** the dialog shows the current place and its reason ("learned from
  your examples: similar to …"), so the user knows what they're overriding.

### 1b. Rules in plain language
- The **Rules** screen gets a **New rule** button and an **Edit** button per rule.
- Each rule reads as a sentence, for example:
  > If **what it's about** mentions "logo" → put in **Logos & brand assets** · 14 files
- **Field names in plain words:**

  | Stored field | Shown as |
  |---|---|
  | name | File name |
  | description | What it's about |
  | kind | What Atlas thinks it is |
  | extension | File type |
  | folder | Folder |

  The operators read as *contains / starts with / is*.
- **Rule targets** (`target_type`):
  - **category** (existing)
  - **topic** (existing)
  - **course** (new): target `"<subject_key>|<unit or empty>"`. It places files no course pin
    covers, after pins and before course examples. A manual pin always beats it.
- **Describe it in your own words:**
  - A text box ("payment screenshots go in Payment proofs") sends the sentence to the local chat
    model with a JSON schema: field, op, value, target_type, target, chosen from the real
    lists.
  - The dropdowns are filled in and **nothing is saved until the user clicks Save**.
  - If the model is unavailable or the answer doesn't match a real target, the dropdowns stay
    empty with the message "Couldn't work that out. Pick the parts below."
- **Preview before saving:** "This rule would put 12 files in Payment proofs", listing up to 20
  names. This uses `learning.match_rule` over current items.
- Content rules still beat name rules, and the conflict handling is unchanged.

### 1c. Settings screen
A gear button opens Settings. It writes the user's settings file: `config.local.json` in a dev
checkout, or `%LOCALAPPDATA%\FileAtlas\settings.json` once installed (part 4). Fields:
- **Folder to organise.** It has a **Browse…** button (pywebview folder dialog). Changing the
  folder warns "Atlas will index the new folder; files from the old one leave the index" and
  then starts an index job.
- **Files bigger than __ MB** are listed but not read (`max_read_mb`).
- **Check for new files every __ seconds** (`watch_seconds`).
- **Read handwriting and scans automatically** (`auto_ocr`).
- **Extra words that mark a file as private.** These are added to the protected-name check
  (new key `private_words`, a list).
- **AI:**
  - In LM Studio mode: the server address, chat model, embedding model and image model.
  - In built-in mode (part 4): Standard or Best quality, plus the model folder.
  - Remote addresses stay refused.
- **Re-scan everything:** a full index of the folder.
- **Show the welcome guide again.**

Saved settings take effect immediately where possible. Folder, AI and size limit trigger the
right job; the port needs a restart and says so.

### 1d. First-start guide
- Shown the first time the window opens, when `setup_done` is not set in settings.
- **Screen 1: what Atlas does,** in 3 lines plus a picture of the tree.
- **Screen 2: choose the folder to organise.** Defaults to Downloads, with Browse….
- **Screen 3: how to fix a wrong place,** showing the button.
- Finish sets `setup_done` and starts the first index.
- Part 4 adds the model-download screen between screens 2 and 3.

---

## Part 2: Make it real

### What the user does
- **Make this a real folder** sits on any topic, course, unit or category heading: in its view
  header and in the tree's right-click menu.
- It opens a preview: the destination folder, editable, plus a table of every file and what will
  happen to it, then **Move files** / **Cancel**.
- **Destination defaults,** all inside the organised folder (the root):
  - topic → `<root>\<Topic name>\`
  - course → `<root>\Courses\<Course name>\` with units as `Unit N - <title>\`, and files on the
    course itself in the course folder
  - unit → `<root>\Courses\<Course>\Unit N - <title>\`
  - category → `<root>\<Heading name>\`
  - Names have characters that Windows forbids removed and are trimmed to 80 characters.

### Shared files (decided)
- **When a file belongs to several containers that are not real yet,** the preview asks which
  one should hold it. For example: ONGC logo.png is also in Logos & brand assets. (●) ONGC
  ( ) Logos & brand assets. A **"Use ONGC for all of these"** button sets them all.
- **If the user keeps it in the other container,** the file isn't moved now. When that container
  is made real later, the file is moved there normally.
- **When a file already lives in another real folder,** the preview offers:
  - **Link here** (default): a hard link, the same file shown in both folders with no extra
    space, editing one edits both
  - **Copy here**
  - **Skip**
- Hard links need the same NTFS volume, which is always true inside one root. If linking fails,
  Atlas falls back to offering Copy.

### Never moved
- Protected files and incomplete downloads, shown as skipped with the reason.
- **Files that are open or locked:** skipped and reported after the batch.
- **Name clashes at the destination:** the moved file gets " (2)", " (3)", ….
- **Folder bundles** (project folders Atlas treats as one item) move as a whole folder.

### Undo
- Every batch is written to a journal **before** each operation: a new table `disk_ops` with
  batch_id, seq, op (`mkdir`, `move`, `link`, `copy`), src, dst, sha1, size, done and created,
  plus a `disk_batches` table holding the label, container and time.
- **Undo** reverses a batch in reverse order:
  - moved files go back to `src`, unless `src` is occupied, in which case that file gets " (2)"
  - links and copies are deleted only if their content is unchanged (sha1 or size+mtime);
    changed ones are kept and reported
  - folders Atlas created are removed only if empty
- **Changes on disk** in Settings lists recent batches, each with an Undo button. The journal
  survives restarts.
- **A crash mid-batch** leaves the journal showing which steps finished, so Undo still works.

### Keeping the index right
- A move made by Atlas updates `items.path`/`rel` in the same transaction as the journal step, so
  the watcher sees nothing new and all corrections, pins, order and topics stay. Nothing is
  re-read.
- Links and copies become new items. The duplicate check already marks them as copies of the
  original, with the label "linked" or "copy".
- A real container is remembered in a new table `real_folders` (container key, path, created).
  The tree shows a folder badge on it.
- **New files later found to belong to a real folder are not moved automatically.** The
  container shows "3 new files belong here", and **Move them** opens the same preview limited to
  those files.
- Folder-based rules see the new folder, which is expected, and the rule preview shows it.

---

## Part 3: Voice

- **Tell Atlas:** a command bar opened with a mic button next to the search box, or with
  **Ctrl+Space**.
  - Hold the mic (or press it once to start and once to stop) and speak. The words appear in the
    bar, editable.
  - **Enter** sends it. Typing a request works the same way.
- **Speech to text runs on the laptop** using whisper.cpp (`whisper-server.exe`, started on
  demand on 127.0.0.1 and stopped when idle) with a multilingual model: base in Standard, small
  in Best. The browser's own speech recognition is never used, because it sends audio to Google
  or Microsoft.
- **Audio capture:** in-page `getUserMedia`, recorded as 16 kHz mono WAV and posted to
  `/api/voice`. The audio is held in memory only, never stored on disk.
- **Understanding:** the text goes to the local chat model with a JSON schema listing the allowed
  actions:

  | Action | What it does |
  |---|---|
  | `search` | runs at once |
  | `ask` | runs at once |
  | `open` | opens a file by name; runs at once |
  | `set_category` | needs confirmation |
  | `set_course` | needs confirmation |
  | `add_topic` | needs confirmation |
  | `make_rule` | needs confirmation |
  | `make_real` | needs confirmation |
  | `undo_last_move` | needs confirmation |
  | `open_settings` | runs at once |

  Files are named by the user ("Coping.pdf", "the ONGC logo", "payment screenshots"). Atlas
  resolves them with its own search (top matches) and shows them.
- **Every change is a proposal card:** "I'll put these 6 files in Payment proofs." [Do it]
  [Change] [Cancel]. [Change] opens the matching normal screen (Wrong place, Rules, Make real)
  pre-filled. Nothing that changes data runs without a click.
- **If the request can't be understood,** the reply says what it heard and suggests running it
  as a search.
- **Mic permission:** the app window must allow the microphone for its own local page only.
  - If no mic is found, the button is hidden.
  - If permission is denied, the bar explains how to allow it.

---

## Part 4: Installer

### Engine
- A built-in **AI engine**: llama.cpp's `llama-server.exe` (Vulkan build, which works on NVIDIA,
  AMD and Intel graphics and falls back to CPU), shipped inside the app.
- Atlas starts and stops it itself on 127.0.0.1 ports only, with two processes: **chat** and
  **embeddings**.
- **Image work** (descriptions, handwriting) swaps the chat process for the vision model with its
  `mmproj`, then swaps back. This replaces the `lms` CLI swaps.
- **Two AI modes,** set in settings as `ai_backend`:
  - `builtin` (default for installs)
  - `lmstudio` (the author's current setup, unchanged)
- `llm.py` keeps one OpenAI-compatible client. The chat and embedding base URLs can differ.

### Models
- Downloaded on first start after the user agrees, with sizes shown:
  - **Standard** (works on most laptops): a ~3B instruct chat model, nomic-embed-text v1.5, a
    small vision model and whisper base.
  - **Best quality** (graphics card with 8 GB+): the 7B chat model, a larger vision model and
    whisper small.
- Exact GGUF files and their SHA-256 values are fixed in the plan.
- **Hardware check:** it reads the graphics memory (DXGI / WMI) and recommends a set.
- **Downloads** come from Hugging Face over HTTPS:
  - each is checked against its SHA-256
  - they can be resumed and cancelled
  - they're stored in `%LOCALAPPDATA%\FileAtlas\models`
- After that, Atlas never touches the network. A setting can point to models the user already
  has.
- **The embedding model's vectors must match.** Changing the embedding model re-embeds the
  index, and Atlas says so.

### Packaging
- **PyInstaller** one-folder build of `app.py` (pywebview, numpy, PyMuPDF, Pillow and the rest),
  plus the `web/` folder, `headings.json`, `llama-server`, `whisper-server` and the Windows OCR
  script.
- **Inno Setup** installer (`FileAtlas-Setup.exe`):
  - installs per user into `%LOCALAPPDATA%\Programs\FileAtlas`, so no admin is needed
  - Start menu and Desktop shortcuts
  - an uninstaller that asks whether to keep the index and models
- **Data, settings, models and log** live in `%LOCALAPPDATA%\FileAtlas`, never in the program
  folder.
- WebView2 comes with Windows 11. On Windows 10 the installer checks for it and offers the
  Microsoft link.
- **Unsigned:** the README explains the "Windows protected your PC" → *More info* → *Run
  anyway* step.
- **Release:** a GitHub Release asset, published only when the author asks.

### Testing before release
1. **Windows Sandbox,** a clean Windows 11 with no Python and no LM Studio. It must:
   - install the build
   - run first start and download the Standard models
   - index a test folder
   - search, Ask AI and voice (if the Sandbox has a mic; typing otherwise)
   - fix a wrong place, make a rule, make a folder real and undo it
   - uninstall
2. **The author's machine:** the installed app in `builtin` mode on a copy of his Downloads
   index, plus the dev checkout still working in `lmstudio` mode.

---

## Left to the builder
- Visual details of the new dialogs and screens. They follow the current night-map style and
  type scale (Bahnschrift / Segoe UI Variable, S–XL sizes).
- Exact JSON schemas for rule parsing and voice actions.
- Port numbers for the engine processes, with a fallback to free ports.
- How the idle-stop timers for whisper and vision work.

## Calls I made (the user said "your pick")
- Rules can target a course/unit, so "where a file should go" covers courses too.
- Real folders sit inside the organised folder, with courses grouped under `Courses\`.
- New files for a real folder wait for a click; nothing moves automatically.
- Voice lives inside the app (Ctrl+Space), not as a system-wide dictation tool.
- The installer installs per user (no admin) and is unsigned for now.
