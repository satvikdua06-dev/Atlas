# File Atlas: from course organiser to general file organiser

Status: draft for approval · 2026-12-11

## 1. Why

File Atlas organises course material well (CIF → course → unit) but everything else, 567 of 991 files today,
sits in type buckets: all 191 images, 42 audio, 23 video, 68 archives, 82 code files. The 24 automatic
"topics" only work for documents with text, and some are lumps (an 83-file "Engineering & SCADA Documents").

The owner remembers files by **what they show or say**: "the ONGC logo I generated", "the PDF about
binary exponential backoff". Atlas should become a general organiser built on that:
every file gets a plain-language description, a home heading, labels, and visible connections to related
files, and the owner can correct placements and have Atlas learn from the corrections.

## 2. Goals, non-goals, anti-goals

**Goals**
- Every file has exactly **one home**: a topic (a course and its units, or something like "ONGC") if it
  belongs to one, otherwise a **kind heading** from a fixed list, otherwise **Unsorted**.
- Every file has a **description** of its content. Images get one from the local vision model.
- Every file has **labels**: kind, format, origin, characteristics and status.
- Every file shows **connections** to other files, each with a reason.
- The owner can **move** a file, tick **"remember for similar files"** (learning by example), or tick
  **"always"** (a rule, content-based or name-based). User choices always win.
- Everything stays **offline**, on the existing stack.

**Non-goals**
- Atlas does **not move, rename or delete files on disk**. It is a map. (Builder's call, consistent with
  the project so far; can be revisited later as a separate feature.)
- No audio/video transcription. Media is described from its name, folder and file info only.
- No confidence percentages in the interface. Reasons and the runner-up heading are shown instead.
- No changes to how courses and units are detected (the CIF rules stay as they are).

**Anti-goals (failure even if it "works")**
- A tree messier than the Downloads folder: hundreds of tiny or meaningless topics.
- Atlas silently overriding something the owner chose.
- Protected files (keys, passwords, recovery codes) being read, embedded, captioned or sent to any model.
- The app becoming slow to open or to search while background work runs.

## 3. Constraints

- Stack stays as is: Python 3.10+ standard-library server, SQLite (FTS5, WAL), numpy, LM Studio models
  (Qwen 2.5 7B for text, nomic-embed for vectors, Gemma 4 12B for vision), plain JS interface in the
  pywebview desktop window. No new Python dependencies.
- Gemma and Qwen cannot be loaded together on this laptop. Vision work uses the existing swap mechanism from
  handwriting reading (unload Qwen → Gemma → restore), runs in the background, can be stopped, and
  resumes.
- Re-indexing is incremental. Every model result is cached by file content (sha1), so an unchanged file is
  never re-described.

## 4. Approaches considered

**Learning from corrections** (decided by the owner: 1 + 2)
1. **Examples (chosen).** A moved file becomes an example. New files that closely resemble an example (by the
   existing meaning-vectors) go to the same home. This works from the first correction, is instant, and
   explains itself ("similar to `club logo.png`, which you put in Logos").
2. **Rules (chosen, as an option).** Ticking "always" saves a rule. Rules can be **content-based**
   ("description mentions logo → Logos") or **name-based** ("name starts with IMG → Photos").
3. A trained classifier (scikit-learn). Rejected: it's a black box, needs many corrections and adds a
   dependency.

**Structure** (decided by the owner): topic-first ("A"). Files about the same thing are grouped together
whatever their type, with the kind heading as the fallback and the kind also shown as a label.

**Rule vs content conflict** (decided by the owner): content wins over a name-based rule and the conflict
is flagged for review. Content-based rules apply directly. Hand-placed files are never moved by anything.

**Heading list** (decided by the owner, after an outside review): classify by **purpose**. Format and
origin become labels. The list is fixed, with IDs and definitions, and the model chooses from it and never
invents headings.

## 5. Design

### 5.1 The five layers of a file

| Layer | What it is | Example for `ChatGPT Image Jul 22 … .png` |
|---|---|---|
| Home | Exactly one place in the tree | Topic **ONGC** |
| Kind | Which fixed heading it would fall under | Images & graphics › Logos & brand assets |
| Labels | Format, origin, characteristics, status | PNG · AI-generated |
| Connections | Other files and why | ONGC_proposal.pdf (mentions ONGC) |
| Smart views | Virtual collections it appears in | All logos · AI-generated |

Kind is decided for **every** file, even ones whose home is a topic.

### 5.2 Headings (the fixed kind list)

Stored in `atlas/headings.json`, shipped with the app. Each heading has an `id`, `group`, `name`,
`description`, `includes`, `excludes`. Owner edits (rename, hide, add a heading with a short description)
are stored in the database and survive app updates. Empty headings are shown greyed out with 0.

The list (≈82 headings in 12 groups):

- **Study & learning:** Syllabuses & course outlines · Lecture notes & slides · Textbooks · Assignments &
  lab reports · Question papers & exams · Tutorials & how-tos · Cheat sheets & formula sheets ·
  Research papers
- **Work & general documents:** Reports & proposals · Presentations · Spreadsheets & data tables · Plans &
  timelines · Meeting notes · Templates & forms · Resumes & cover letters · General documents &
  references
- **Records & administration:** Identity documents · Bank & financial statements · Cheques & payment proofs ·
  Tax documents · Invoices, quotations, receipts & orders · Tickets & bookings · Medical records ·
  Insurance · Government & legal documents (incl. contracts) · Certificates & academic records
- **Images & graphics:** Photos · Screenshots · Logos & brand assets · Icons & UI assets · Artwork & renders ·
  Diagrams, charts & maps · Memes & stickers · Posters, flyers & banners · UI designs & mockups · QR codes &
  barcodes (incl. fiducial markers) · Other images & graphics
- **Design & creative:** Design source files (PSD, AI, Figma, XD, editable SVG/EPS) · Fonts · 3D models &
  scenes · Textures & materials · Brand guides & colour palettes · Video/audio editing projects
- **Media:** Music · Voice notes & recordings · Lecture & tutorial media · Podcasts & audiobooks · Sound
  effects & samples · Videos & clips · Screen recordings · Movies & shows · Gameplay recordings · Media
  companion files (subtitles, playlists)
- **Code & engineering:** Code projects · Scripts, snippets & patches · Notebooks (Jupyter) · Datasets &
  data exports · AI model files · Databases & database exports · Configuration files · Simulation, CAD &
  engineering files · Circuit & PCB designs · Technical documentation & manuals
- **Games & entertainment:** Games & ROMs · Game mods · Save files & worlds · Books & comics
- **Software & system files:** Apps, installers & utilities · Drivers & firmware · Plugins & extensions ·
  Disk images & boot media · Software licences · Logs & crash reports · Backups · Download links &
  shortcuts
- **Communication:** Chat exports · Emails & correspondence · Contacts & calendars
- **Protected files:** Credentials & private keys (listed by name only, never read)
- **Other & unsorted:** Compressed archives · Unknown files · Incomplete downloads

Tie-break rules from the review (purpose beats format/origin, the specific subject beats the generic one,
e.g. a passport scan goes to Identity documents) are written into each heading's `includes`/`excludes`, so the
model sees them when choosing.

### 5.3 Labels

Stored in a new `labels(item_id, dim, value, source)` table. Dimensions:
- **kind:** the heading's short name ("logo", "invoice").
- **format:** from the extension.
- **origin:** *AI-generated* only from evidence: name (`ChatGPT Image…`, `DALL·E…`, `Midjourney…`, …) or the
  generator info written inside PNG/JPEG files. Also *handwritten* (read by Gemma), *scanned* (PDF with no
  text), *screenshot* (name or screen-sized image), *camera* (EXIF camera data), *WhatsApp* (name pattern).
- **characteristics:** editable source, wallpaper, ringtone, transparent, geographic data.
- **status:** manually placed · needs review · rule conflict · protected · unreadable · unsupported ·
  description pending.

### 5.4 Processing pipeline

Runs after indexing, incrementally. Each step stops for a file once it has what it needs.

**0. Preflight (before anything is read)**
- **Protected:** today's secret-name rules, plus a content sniff for unmistakable markers (`-----BEGIN … PRIVATE
  KEY-----`, `.kdbx`, wallet/keystore files) → home *Protected files*. Name only: no text, vectors, captions
  or model calls. Today's purge of already-stored text stays.
- **Incomplete downloads** (`.crdownload`, `.part`, `.tmp`, `.download`) → *Incomplete downloads*, not read.

**1. Describe** (cached by sha1)
- **Documents with text:** title or first heading plus the first ~600 characters; nothing new to compute.
- **Images:** one Gemma call per image returning JSON:
  `{caption, visible_text, main_subject, kind_id (from image headings only), is_document_photo}`.
  Images are downscaled first; tiny icons (≤64 px) skip Gemma and get *Icons & UI assets* from their size.
  Gemma runs as a background job with the same swap, stop button and priority order as handwriting
  reading. Estimate: ~190 images × ~15 s ≈ 50 min one-time. It starts automatically when new images
  arrive, under the same setting as handwriting reading (`auto_ocr`), and the status bar has a button to
  start or stop it.
- **Audio, video, archives, installers, other:** name, folder and file info (duration and size where cheap
  to read; the list of names inside archives, which Atlas already reads).
- The description is stored on the item, embedded with nomic (so images become searchable by meaning), and
  added to the search index. **Ask AI and search use it.**

**2. Kind** (cached by sha1 + heading-list version)
- **Deterministic first** for unambiguous formats: fonts, ISO, `.torrent`/`.url`, `.srt`/`.m3u`,
  `.gguf`/`.safetensors`, `.ipynb`, installers, the bundles `scan.py` already detects (code projects, game
  mods, tools), Packet Tracer/MATLAB/Arduino/CAD extensions, and CIF/syllabus anchors.
- **Otherwise Qwen chooses** from the headings allowed for that file's broad type (documents see the
  document headings, etc.). It gets the name, folder, description and heading definitions, and must answer
  with a heading `id` from a fixed list (JSON schema, as course units do today) plus a one-line reason.
  ~500 documents ≈ 15 min one-time, in the background.
- If nothing fits → *Unknown files*.

**3. Home.** The first rule that applies wins:
1. **Hand-placed** (pinned) → stays.
2. **Content-based rule** matches → its target.
3. **Name-based rule** matches → its target, **unless** the content clearly says otherwise (the file belongs
   to a topic, or its kind comes from the image/description and differs from what the rule implies). Then
   content wins, and the file gets *rule conflict* + *needs review* and appears in the Needs review list
   with [Keep] / [Follow my rule].
4. **Learned example:** the file's vector is close to an example's (cosine ≥ 0.85, or ≥ 0.80 when the target
   has 3+ examples) and that target beats every other target by ≥ 0.03 → that target. Reason: "similar to
   X, which you put in Y".
5. **Topic** (course/unit by the existing CIF rules, or an entity topic, see 5.5).
   *Builder's call:* a learned example beats a topic, because it's something the owner taught. If the owner
   taught "logos → Logos", a new ONGC logo goes to Logos and is still connected to the ONGC topic. Course
   placements by the CIF rules (section numbers, "Unit 3" in the name, folder) are explicit evidence and
   beat examples.
6. **Kind heading.**
7. **Unsorted** (Unknown files).

Duplicates follow their original. Versions stay where they're placed and are linked.

### 5.5 Topics

- **Courses** are unchanged: CIF → course → units, with the placement rules built so far.
- **Entity topics** (like "ONGC") replace today's "auto groups" and "personal documents" groups:
  - Each described file yields a `main_subject` (Gemma for images; for documents, Qwen in the same call that
    picks the kind). Subjects are normalised (case, plurals, known abbreviations).
  - A topic is **created** only when ≥ 2 files share a specific subject **and** they are not just versions
    or copies of one file **and** the subject is not generic (a stop-list: "notes", "report", "image",
    "document", "assignment"…, plus words common across many unrelated files).
  - Content-similarity clusters (today's grouping) no longer create topics by themselves. A cluster becomes
    a **suggestion** in Needs review ("Make a topic *RigVision* from these 7 files?"), and the owner
    accepts, renames or dismisses it.
  - A topic larger than 40 files is not created automatically; it becomes a suggestion to split or confirm.
  - Course-related entity topics attach under their course, as auto groups do today.
- Resumes, ID scans and similar files now go to their kind headings (Records & administration) instead of
  the "Personal documents" groups.

### 5.6 Connections

Stored in the existing `edges` table, each with a `reason` text. Types:

| Type | Detected by | Shown in |
|---|---|---|
| Duplicate | same sha1 (exists) | details panel, Duplicates view |
| Version | normalised name, e.g. `v6` / `v7_final` (exists) | details panel, network |
| Same series | name stem + running number or suffix (`april_36h11-0…6`, `bob_front/profile/hero`) | details panel, network |
| Same topic | shared home topic | network (implicit) |
| Mentions | a file's text or description names another file's topic/main subject or file stem | details panel, network |
| Similar content | vector similarity (exists, ≥ 0.82, top 3) | details panel, network ("content links") |
| Downloaded together | same folder, modified within 2 minutes, **and** some content similarity (≥ 0.6) | details panel only |

The details panel lists up to 10 connections, strongest first, each with its reason.

### 5.7 Corrections, learning and rules (interface)

In the details panel, **Move to…** opens a picker of topics, kind headings and "New topic…". After choosing:
- The file is **pinned** there (label *manually placed*).
- ☐ **Remember for similar files:** adds it as an example. Before saving, Atlas shows "This would also move
  N files" with the list, which the owner can untick one by one.
- ☐ **Always (make a rule):** Atlas proposes a rule from the strongest clue, content first:
  description/caption keyword → kind → folder → name pattern. Editable fields: *where to look* (description,
  name, folder, extension, kind), *contains/starts with*, *target*. Name-only rules are marked
  "may be overridden by content".
- **Manage rules** lists rules with how many files each places, and lets the owner edit, disable or delete them.
- **Headings editor:** rename, hide, or add a heading (name + one-line description, so the model can use it).

### 5.8 Sidebar and views

```
Search your files…
Topics
  Courses ▸ Digital Signal Processing ▸ Unit 1…   (as now)
  ONGC · RigVision · …
Categories
  Study & learning (12) ▸ Lecture notes & slides (40) …
  Images & graphics (191) ▸ Logos & brand assets (9) …   empty headings greyed out
  …
  Protected files (4)
  Other & unsorted (23)
Smart views
  Needs review (6) · Recently downloaded · Duplicates · Versions
  Handwritten notes · All logos · AI-generated
```
- A file appears in exactly one place under Topics/Categories. Smart views are filters and can overlap.
- **Network view:** topics and groups are hubs, files are dots, and connections are lines (as now, with the new
  connection types).
- **Details panel:** home and reason, kind, labels, description (with the image caption), connections, Move to….

### 5.9 Data model changes (SQLite, migrated in place)

- `items`: + `description TEXT`, `main_subject TEXT`, `kind_id TEXT`, `home_source TEXT`
  (pinned|rule|example|topic|kind|unsorted), `pinned_target TEXT`.
- New tables: `headings` (owner edits/additions over the shipped JSON), `labels`, `examples(item_id, target,
  created)`, `rules(id, target, field, op, value, basis, enabled, created)`, `suggestions(id, kind, payload,
  status)`.
- `nodes` gains kind `topic` (entity topics); `cluster` and `personal` nodes are migrated: personal → kind
  headings, cluster → suggestions (or topics where a clear shared subject exists).
- Item vectors already exist; images get one from their caption.

### 5.10 Privacy and performance

- No network use beyond LM Studio on 127.0.0.1 (already enforced in config).
- Protected files: name only, everywhere.
- Image description and kind picking are background jobs with progress shown in the status bar, and can be
  stopped. Search and browsing keep working meanwhile (as with handwriting reading). Ask AI pauses while
  Gemma is loaded (as now).

## 6. What's left to the builder

- Exact thresholds (example similarity, series detection, generic-subject stop-list), tuned against the
  owner's real files with the rebuild-and-compare method used for the topic rule.
- Prompt wording for kind picking and image description.
- Order of work and how it's split into commits (proposed in the implementation plan).
- Interface details beyond the sketches above, in the existing visual style.

## 7. How we'll know it worked

- 0 files left in raw type buckets: every file has a home and a kind.
- Unsorted under ~5% of files.
- A rebuild-and-compare report on the owner's real index shows no course placements regressed.
- Spot check of 50 random non-course files: the home makes sense for ≥ 45.
- "the ONGC logo I generated"-style searches find images by what they show.
- Moving one file with "remember" places at least the obvious look-alikes; a name rule vs content conflict
  shows up in Needs review.
