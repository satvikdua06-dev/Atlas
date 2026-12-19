# File Atlas

**A private, offline map and search engine for a messy folder.** File Atlas reads everything in a folder
(by default `Downloads`), gives every file a category, groups files about the same thing into topics, links
related files with the reason for each link, and lets you search or ask questions about it. It runs on your own computer with local AI models. Nothing is uploaded anywhere.

Built for a Downloads folder that mixes lecture notes, labs, handwritten scans, images, AI-generated logos,
receipts, resumes, games, mods and installers.

## What it does
- **Gives every file a category** from a fixed list of 82 headings in 12 groups (Study & learning, Work,
  Records & administration, Images & graphics, Media, Code & engineering, Software, …). Files are sorted by
  what they are *for*; how they were made (AI-generated, handwritten, scanned, screenshot, WhatsApp) becomes
  a label. Unambiguous formats are sorted by rule; everything else is sorted by the local AI, which can only
  choose from the list. Empty headings are still shown, so every kind of file has a place.
- **Describes images** with the local vision model, so an image is found by what it shows ("the ONGC logo I
  generated") even if it's called `ChatGPT Image Jul 22.png`.
- **Groups files into topics** when several are about the same thing (a logo, a proposal and a pitch deck about
  ONGC), whatever their type. A file can be in several topics *and* is always listed under its category.
  Looser groupings are offered as suggestions under **Needs review**.
- **Connects related files** and says why: copies, versions, a series (`logo_v1…v3`, `front/side/back`), one
  file mentioning another, downloaded together, similar content.
- **Learns from you.** In a file's details, change its course / unit, category or topics. A course or unit you
  choose is kept through re-indexing and rebuilds; typing a course's name in the topic box puts the file in
  that course instead of making a look-alike topic. Tick *Remember for similar
  files* (it shows which files would also move) or *Always* to make a rule (by description, name, folder,
  extension or kind). Your choices always win; if a name-based rule disagrees with what a file clearly is, the
  content wins and the file appears under **Needs review**. Rules and headings can be edited under
  **Rules & headings**.
- **Builds course trees from syllabus files.** It finds course information files (CIFs), syllabi and
  course packs, has a local AI pull out *Course → Units → numbered sections*, and places every note, lab
  and assignment under the right unit. Every placement records **why**: the file name, its folder, a
  section number like `4.2`, a topic title, or matching content.
- **Reads scans and handwriting.** In a scanned PDF, pages that already have text are kept as they are.
  Printed scans are read by Windows' built-in text recognition (offline, about a second a page); only what it
  can't read, i.e. handwriting, goes to the local vision model (Gemma 4). Mirrored, upside-down and sideways
  pages are straightened first, and unreadable parts are marked `[unreadable]` instead of guessed. Reading
  runs separately from indexing, so new downloads are never held up by a long read.
- **Searches by meaning or keyword,** understanding queries like `WCOM unit 3` or `CEC 4.2`. When you
  name a course, results come only from that course.
- **Ask AI:** a question in plain words gets an answer written only from your files and the syllabus, with
  numbered sources and **Open** / **Show in folder** buttons. The answer streams in as it's generated.
- **Built-in viewer:** PDFs and images open in a Viewer tab inside the app (zoom, page thumbnails, search
  within the PDF), at the page a search result points to. *Open in default app* is one click away.
- **Network view:** one cluster per course (units around the course, files around the units). Lines
  between courses show how much content they share. Click a course to zoom in.
- **Treats folders sensibly:** code projects, game mods and tools count as one item each instead of
  thousands of files, and duplicates (`file (1).pdf`) are merged.
- **Stays up to date by itself:** while the app is open it looks at the folder every few seconds. A new
  download is read, categorised, linked and (for images) described as soon as it has finished downloading;
  changed and deleted files are updated too. Only new or changed files are processed. A file that is still
  growing (a game downloading for hours) doesn't hold up the others.
- **Leaves big files alone:** files over 300 MB (`max_read_mb` in the config), like games, disk images and big
  archives, are listed by name and size under *Large files (not read)* without being opened or read.

## Privacy
- The app only listens on `127.0.0.1`. API calls need a custom header, and requests carrying a foreign
  `Host` header are rejected.
- Only AI servers on your own machine are allowed (LM Studio or Ollama on localhost); the config refuses
  anything else.
- Files that look like credentials (`.env`, keys, recovery codes, `password…`, or any file containing a
  private-key block) are listed by name only: never read, embedded, described or sent to a model.
- Your index (`data/atlas.db`) holds text extracted from your files. It is git-ignored and stays on your PC.

## Install (no Python or LM Studio needed)
Download `FileAtlas-Setup.exe` from the Releases page and run it. Because the installer isn't signed, Windows may show
"Windows protected your PC": click **More info → Run anyway**.

On first start, a short guide asks which folder to organise. It then offers the AI models that suit your computer:
- **Standard,** about 5.6 GB, which works on most laptops
- **Best quality,** about 13.5 GB, for graphics cards with 8 GB or more

They're downloaded once from huggingface.co and checked. After that, Atlas works fully offline. Everything else
(the AI engine and the speech engine) comes with the installer. To build the installer yourself, see
[packaging/README.md](packaging/README.md).

## Requirements (running from source)
- Python 3.10+
- [LM Studio](https://lmstudio.ai) (or Ollama) with these models downloaded:

| Role | Model | Size |
|---|---|---|
| Search by meaning | `text-embedding-nomic-embed-text-v1.5` | 84 MB |
| Course trees and answers | `qwen2.5-7b-instruct-1m` (any ~7B instruct model works) | 4.7 GB |
| Handwriting (optional) | `google/gemma-4-12b-qat` (any vision model works) | 7.2 GB |

- A GPU with 8 GB of memory is recommended. It also runs on CPU, but slowly.

## Quick start
```bash
pip install -r requirements.txt
# In LM Studio: download the models above and start the local server (port 1234)
python run.py all          # index your Downloads, build the structure, open http://127.0.0.1:8765
```
On Windows you can double-click `start.bat` instead; on macOS/Linux run `./start.sh`.

### Desktop app
File Atlas can also run in its own window instead of a browser tab:
```bash
python make_shortcut.py    # Windows: adds a "File Atlas" icon to the Desktop and Start menu
python app.py              # or start it directly (any OS)
```
The app checks for new or changed files when it opens and every 10 minutes after that, and closing the window
stops it. Its log is written to `data/atlas.log`.

Other commands:
```bash
python run.py index        # read new/changed files
python run.py structure    # rebuild course trees and placements
python run.py ocr          # read scanned/handwritten PDFs with the vision model
python run.py organise     # categories, topics, labels and links
python run.py describe     # describe images with the vision model
python run.py search "fourier transform"
python audit.py            # list suspicious placements
```

## Fixing things and settings
- **Wrong place?** Every file has a *Wrong place?* button (on its card, in its details, and when you right-click it
  in the list on the left). Pick a different category, course / unit or topic. Atlas changes just that file, unless
  you tick *Remember for similar files*.
- **Rules.** *Rules & headings → New rule* makes a rule that Atlas follows for every file, old and new, for example
  *If what it's about mentions "payment" → put in Cheques & payment proofs*. You can type the rule in your own words
  and the local AI fills in the parts for you to check. Before you save, it shows which files the rule matches.
  Rules can put files in a category, a topic, or a course or unit.
- **Settings** sets the folder to organise, the large-file limit, how often to check for new files, private words
  (a file whose name contains one is never read) and the AI models. It saves to `config.local.json`.
- **Make it a real folder.** On any topic, course, unit or category, *Make this a real folder* moves its files on
  disk into a matching folder inside the organised folder (for example `Downloads\Courses\PTS\Unit 4 - …`). A
  preview shows every file first. Files that are in several places ask where they should live. Files already in
  another real folder can be **linked** (the same file shown in both folders, no extra space) or copied. Private
  files and unfinished downloads never move. Every batch can be undone from the result or from *Settings → Changes
  on disk*. Nothing moves unless you click *Move files*.
- **Tell Atlas** (the microphone button, or **Ctrl+Space**). Say or type what you want: "find the ONGC logo",
  "what do I need to study for DSP unit 2?", "put payment screenshots in Payment proofs", "move Coping.pdf to PTS
  unit 4", "make ONGC a real folder", "files named IMG should always be photos". Searches and questions run at once.
  Anything that changes where files go is shown first and needs a click. Speech is turned into text on this
  computer by [whisper.cpp](https://github.com/ggml-org/whisper.cpp) (`tools/whisper/whisper-server.exe` with
  `models/ggml-base.bin`). Audio is never saved or sent anywhere. Without those files, typing still works.
- **Welcome guide.** The first time Atlas opens with an empty index, a three-step guide asks which folder to
  organise.

## Shared Atlas (this computer as the server)

Let other people on the **same Wi-Fi or office network** use Atlas from their own browser, each seeing only the
folders their access level allows. Everything still runs on this computer; their devices store and run nothing.

Turn it on from inside the app: **Settings → Share with people on my network → Switch to the shared Atlas**. The
window closes and reopens as the shared Atlas. **Switch to my personal Atlas** (in Settings, or People & access →
Network) goes back. File Atlas opens as whichever one was used last, so a restarted laptop comes back as the
server. Only one runs at a time, so the AI is never loaded twice. (`pythonw app.py --shared` / `--personal` and
the installer's "File Atlas (shared)" shortcut still work.)

- It has **its own folder, index and settings** (default folder `Documents\AtlasShared`; data in `shared\`, or
  `%LOCALAPPDATA%\FileAtlas\shared` for the installed app). Your personal Atlas is not touched or shown.
- The first time, create the **admin** account (only possible on this computer).
- **People & access** (admin):
  - **Levels & folders:** make access levels (e.g. *Finance staff*) and give each **View** or **Edit** on folders.
    A folder includes its subfolders; if two grants overlap, the stronger one wins.
  - **People:** add people with a temporary password and one access level; they choose their own password the
    first time they sign in.
  - **Waiting for you:** changes and uploads people asked for. Nothing changes until you approve it.
  - **Network:** the address to give people (`https://<this computer>:8780`), sharing on/off, and
    **Accept uploads automatically**, and **Questions answered at once** (4 by default: one copy of the AI works
    on up to 4 questions together; anyone past that sees "Waiting for a free spot…").
  - **Activity:** who signed in, searched, asked, viewed, downloaded, requested or uploaded what, and when.
- **View:** search, Ask AI, voice, view and download. **Edit:** also *Wrong place?*, Tell Atlas changes and
  **Upload**, all sent to the admin for approval. Uploads wait outside the shared folder until approved.
- Every search, AI answer, list, count and network view only uses files the person may see; Ask AI never gets
  text from other files. Settings, rules, re-indexing and real folders are admin-only.
- On other devices the browser warns once that the connection isn't private (Atlas makes its own certificate):
  choose **Advanced → Continue**. On this computer, allow Atlas through Windows Firewall for **private networks**.
  This computer has to stay on and awake while people use it.

## Configuration
Settings can be changed in the app (above). Defaults are in `config.json`. Your own changes go in
**`config.local.json`**, which is git-ignored, e.g.:
```json
{ "root": "D:/Study", "chat_model": "google/gemma-4-12b-qat" }
```
For Ollama, set `"llm_base_url": "http://127.0.0.1:11434/v1"`. Also set `OLLAMA_MAX_LOADED_MODELS=2` and
`OLLAMA_KEEP_ALIVE=-1` so both models stay loaded.

If you switch the embedding model, delete `data/atlas.db` and re-index, because vectors from
different models can't be compared.

## How placement works
Evidence is checked in this order, strongest first:
1. A section number in the file name that matches the CIF (`4.2 MQTT-CoAP.pdf` → section 4.2)
2. A file name that matches a CIF topic title
3. A course abbreviation or code in the name or folder
4. The course name repeated in the content
5. A distinctive CIF topic word
6. Content similarity, used only when it is clear and the file's folder doesn't disagree

Units come from section numbers, folder names (`Unit 3/`), leading Roman numerals (`III - …`),
`Unit N` in the name or first page, and CIF topic keywords. Books, templates and reports stay at course
level unless they name a unit.

## Project layout
```
atlas/
  scan.py       walk the folder; detect project / mod / tool folders
  extract.py    text from PDF, Word, PowerPoint, Excel, notebooks, code, archives
  indexer.py    incremental index, embeddings, duplicates
  structure.py  CIF -> course tree, placement rules, topic groups, personal docs
  ocr.py        handwriting reading with a local vision model
  vision.py     talking to the vision model and swapping it in for the chat model
  describe.py   image descriptions
  preflight.py  credential / incomplete-download checks before anything is read
  headings.py   the category list (headings.json) with your renames and additions
  labels.py     format / origin / characteristic labels
  kinds.py      category picking: fixed rules, then the local model
  learning.py   rules and examples from your corrections
  organise.py   the organiser pipeline and category decisions
  topics.py     topics, suggestions, multi-topic membership
  links.py      series / mention / downloaded-together links
  views.py      tree, smart views, details and corrections for the app
  engine.py     search, Ask AI, tree / graph / item APIs
  server.py     local web server
  models.py     keeps the models loaded in LM Studio
web/            the user interface (no external libraries)
app.py          desktop app: the same interface in a native window (pywebview)
make_shortcut.py  app icon + Desktop / Start menu shortcuts (Windows)
audit.py        placement audit
scripts/verify_organiser.py  read-only health check of categories, topics and protected files
```

## Limitations
- Photos of notes saved as images (JPEG/PNG) aren't read yet, only scanned PDFs.
- Handwriting reading takes about 25–30 s per page on an 8 GB laptop GPU. Ask AI pauses while it runs.
- Placement rules are tuned for university-style CIFs with numbered units and sections.

## License
MIT. See [LICENSE](LICENSE).
