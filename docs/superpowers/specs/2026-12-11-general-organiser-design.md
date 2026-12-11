# File Atlas: from course organiser to general file organiser

Status: draft for approval · 2026-12-11

## 1. Why

File Atlas organises course material well (CIF → course → unit) but everything else, 567 of 991 files today,
sits in type buckets: all 191 images, 42 audio, 23 video, 68 archives, 82 code files. The 24 automatic
"topics" only work for documents with text, and some are lumps (an 83-file "Engineering & SCADA Documents").

The owner remembers files by **what they show or say**: "the ONGC logo I generated", "the PDF about
binary exponential backoff". Atlas should become a general organiser built on that:
every file gets a plain-language description, a category, the topics it belongs to, labels, and visible
connections to related files, and the owner can correct placements and have Atlas learn from the corrections.

## 2. Goals, non-goals, anti-goals

**Goals**
- Every file has exactly **one category**: a **kind heading** from a fixed list ("Logos & brand assets"),
  or *Unknown files* if none fits.
- Every file is also in **zero or more topics**: a course and its unit, or something like "ONGC". A file
  shows up in **all** of its places at once: the ONGC logo is under *ONGC* and under *Logos & brand assets*.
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
   existing meaning-vectors) go to the same place. This works from the first correction, is instant, and
   explains itself ("similar to `club logo.png`, which you put in Logos").
2. **Rules (chosen, as an option).** Ticking "always" saves a rule. Rules can be **content-based**
   ("description mentions logo → Logos") or **name-based** ("name starts with IMG → Photos").
3. A trained classifier (scikit-learn). Rejected: it's a black box, needs many corrections and adds a
   dependency.

**Structure** (decided by the owner): files about the same thing are grouped into topics whatever their
type ("A"), **and** every file is also listed under its category. The two complement each other: a file
is never forced to choose between what it's about and what it is.

**Rule vs content conflict** (decided by the owner): content wins over a name-based rule and the conflict
is flagged for review. Content-based rules apply directly. Anything the owner set by hand is never changed by
anything. Because topics and categories no longer compete, a conflict is only ever about the category.

**Heading list** (decided by the owner, after an outside review): classify by **purpose**. Format and
origin become labels. The list is fixed, with IDs and definitions, and the model chooses from it and never
invents headings.

## 5. Design

### 5.1 The five layers of a file

| Layer | What it is | Example for `ChatGPT Image Jul 22 … .png` |
|---|---|---|
| Category | Exactly one fixed heading | Images & graphics › Logos & brand assets |
| Topics | Zero or more | **ONGC** |
| Labels | Format, origin, characteristics, status | PNG · AI-generated |
| Connections | Other files and why | ONGC_proposal.pdf (mentions ONGC) |
| Smart views | Virtual collections it appears in | All logos · AI-generated |

The file is listed in the tree under its category **and** under each of its topics.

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
  KEY-----`, `.kdbx`, wallet/keystore files) → category *Protected files*, no topics. Name only: no text, vectors, captions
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

**3. Category** (exactly one). The first that applies wins:
1. **Set by hand** → stays.
2. **Content-based rule** with a category target matches → its target.
3. **Name-based rule** matches → its target, **unless** the content clearly implies a different category
   (from the image description or the document). Then content wins, and the file gets *rule conflict* +
   *needs review* and appears in the Needs review list with [Keep] / [Follow my rule].
4. **Learned example:** the file's vector is close to category examples (cosine ≥ 0.85, or ≥ 0.80 when the
   category has 3+ examples) and that category beats every other by ≥ 0.03. Reason: "similar to X, which
   you put in Y".
5. **Kind** from step 2 (deterministic or chosen by the model).
6. **Unknown files.**

**4. Topics** (zero or more, all of these are added together):
- **Courses/units** by the existing CIF rules (one course, and one unit or course level, as now).
- **Entity topics** (5.5) whose subject this file has.
- **Topic rules** ("anything about ONGC → ONGC") and **topic examples** (same similarity test as above,
  per topic).
- Topics the owner **added by hand** stay. Topics the owner **removed by hand** are never re-added for that
  file.

Duplicates follow their original. Versions are linked and placed on their own.

### 5.5 Topics

- **Courses** are unchanged: CIF → course → units, with the placement rules built so far.
- **Entity topics** (like "ONGC") replace today's "auto groups" and "personal documents" groups:
  - Each described file yields a `main_subject` (Gemma for images; for documents, Qwen in the same call that
    picks the kind). Subjects are normalised (case, plurals, known abbreviations).
  - A file can belong to **several** topics (a report comparing ONGC and IOCL), each needing its own evidence.
  - A topic is **created** only when ≥ 2 files share a specific subject **and** they are not just versions
    or copies of one file **and** the subject is not generic (a stop-list: "notes", "report", "image",
    "document", "assignment"…, plus words common across many unrelated files).
  - Content-similarity clusters (today's grouping) no longer create topics by themselves. A cluster becomes
    a **suggestion** in Needs review ("Make a topic *RigVision* from these 7 files?"), and the owner
    accepts, renames or dismisses it.
  - A topic larger than 40 files is not created automatically; it becomes a suggestion to split or confirm.
  - Course-related entity topics attach under their course, as auto groups do today.
- Resumes, ID scans and similar files now go to their categories (Records & administration) instead of
  the "Personal documents" groups.

### 5.6 Connections

Stored in the existing `edges` table, each with a `reason` text. Types:

| Type | Detected by | Shown in |
|---|---|---|
| Duplicate | same sha1 (exists) | details panel, Duplicates view |
| Version | normalised name, e.g. `v6` / `v7_final` (exists) | details panel, network |
| Same series | name stem + running number or suffix (`april_36h11-0…6`, `bob_front/profile/hero`) | details panel, network |
| Same topic | a shared topic | network (implicit) |
| Mentions | a file's text or description names another file's topic/main subject or file stem | details panel, network |
| Similar content | vector similarity (exists, ≥ 0.82, top 3) | details panel, network ("content links") |
| Downloaded together | same folder, modified within 2 minutes, **and** some content similarity (≥ 0.6) | details panel only |

The details panel lists up to 10 connections, strongest first, each with its reason.

### 5.7 Corrections, learning and rules (interface)

In the details panel there are two controls:
- **Category: [Logos & brand assets ▾]** to change the one category.
- **Topics: [ONGC ×] [+ add topic]** to add to an existing or new topic, or remove from one.

Any change by hand is kept for good (label *manually placed*). After a change:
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
- A file appears under its category **and** under each of its topics. Smart views are filters too.
- Counts on groups count distinct files; "All files" shows the total once.
- **Network view:** topics and category groups are hubs and files are dots. A file in a topic sits in that
  topic's cluster with a line to its category hub. A file in several topics has a line to each. Connections
  are lines as now, with the new connection types.
- **Details panel:** category and topics (with reasons), labels, description (with the image caption),
  connections, and the Category/Topics controls.

### 5.9 Data model changes (SQLite, migrated in place)

- `items`: + `description TEXT`, `main_subject TEXT`, `kind_id TEXT` (the category), `kind_source TEXT`
  (manual|rule|example|kind|unknown), `kind_reason TEXT`. `node_id` stays for the course/unit placement.
- New tables: `headings` (owner edits/additions over the shipped JSON), `labels`,
  `item_topics(item_id, node_id, source, reason)` (source: manual|rule|example|entity),
  `item_topic_blocks(item_id, node_id)` (topics the owner removed), `examples(item_id, target_type, target,
  created)`, `rules(id, target_type, target, field, op, value, basis, enabled, created)` (target_type:
  category|topic), `suggestions(id, kind, payload, status)`.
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

- 0 files left in raw type buckets: every file has a category.
- Unsorted under ~5% of files.
- A rebuild-and-compare report on the owner's real index shows no course placements regressed.
- Spot check of 50 random non-course files: the category and topics make sense for ≥ 45.
- "the ONGC logo I generated"-style searches find images by what they show.
- Changing one file's category with "remember" moves at least the obvious look-alikes; adding a file to a
  topic with "remember" adds its obvious look-alikes; a name rule vs content conflict shows up in Needs
  review.
- The ONGC logo shows under both *ONGC* and *Logos & brand assets*.
