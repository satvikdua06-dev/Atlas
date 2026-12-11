# File Atlas

**A private, offline map and search engine for a messy folder.** File Atlas reads everything in a folder
(by default `Downloads`), organises it into courses, units, topics and projects, and lets you search or ask
questions about it. It runs on your own computer with local AI models. Nothing is uploaded anywhere.

Built for students whose Downloads folder mixes lecture notes, labs, assignments, handwritten scans,
games, mods and installers.

## What it does
- **Builds course trees from syllabus files.** It finds course information files (CIFs), syllabi and
  course packs, has a local AI pull out *Course → Units → numbered sections*, and places every note, lab
  and assignment under the right unit. Every placement records **why**: the file name, its folder, a
  section number like `4.2`, a topic title, or matching content.
- **Reads handwriting.** Scanned or handwritten PDFs are read by a local vision model (Gemma 4). Mirrored,
  upside-down and sideways pages are straightened first, and unreadable parts are marked `[unreadable]`
  instead of guessed.
- **Searches by meaning or keyword,** understanding queries like `WCOM unit 3` or `CEC 4.2`. When you
  name a course, results come only from that course.
- **Ask AI:** a question in plain words gets an answer written only from your files and the syllabus, with
  numbered sources and **Open** / **Show in folder** buttons. The answer streams in as it's generated.
- **Network view:** one cluster per course (units around the course, files around the units). Lines
  between courses show how much content they share. Click a course to zoom in.
- **Sorts everything else:**
  - code projects, game mods and tools count as one item each instead of thousands of files
  - remaining documents are grouped into auto-named topics
  - resumes, cover letters and HR documents go to a separate *Personal documents* section
  - duplicates (`file (1).pdf`) are merged
- **Stays up to date:** it re-checks the folder every 10 minutes and only processes new or changed files.

## Privacy
- The app only listens on `127.0.0.1`. API calls need a custom header, and requests carrying a foreign
  `Host` header are rejected.
- Only AI servers on your own machine are allowed (LM Studio or Ollama on localhost); the config refuses
  anything else.
- Files that look like credentials (`.env`, keys, recovery codes, `password…`) are never read.
- Your index (`data/atlas.db`) holds text extracted from your files. It is git-ignored and stays on your PC.

## Requirements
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
python run.py search "fourier transform"
python audit.py            # list suspicious placements
```

## Configuration
Defaults are in `config.json`. Put your own changes in **`config.local.json`**, which is git-ignored, e.g.:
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
  engine.py     search, Ask AI, tree / graph / item APIs
  server.py     local web server
  models.py     keeps the models loaded in LM Studio
web/            the user interface (no external libraries)
app.py          desktop app: the same interface in a native window (pywebview)
make_shortcut.py  app icon + Desktop / Start menu shortcuts (Windows)
audit.py        placement audit
```

## Limitations
- Photos of notes saved as images (JPEG/PNG) aren't read yet, only scanned PDFs.
- Handwriting reading takes about 25–30 s per page on an 8 GB laptop GPU. Ask AI pauses while it runs.
- Placement rules are tuned for university-style CIFs with numbered units and sections.

## License
MIT. See [LICENSE](LICENSE).
