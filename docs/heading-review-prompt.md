I'm building a desktop app and I'd like you to review a list of headings (categories) it uses. Please read the context first, then the list, then answer the questions at the end.

## What the app does

"File Atlas" is a fully offline desktop app that organises a messy Downloads folder (about 1,000 files today, growing). Nothing leaves the laptop: it uses local AI models via LM Studio (a text model, an embedding model for search-by-meaning, and a vision model that can describe images and read handwriting).

It reads every file it can (PDF, Word, PowerPoint, Excel, notebooks, code, archives, images via the vision model) and:
- builds a tree of headings so every file has exactly one "home",
- links related files to each other (same subject, one mentions the other, versions/duplicates, same series like `logo_v1/v2/v3`, downloaded together) and shows why each link exists,
- lets me search or ask questions in plain language ("the ONGC logo I generated", "what do I need for Unit 3 of DSP?") and open the files from the app.

How a file's home heading is chosen, in priority order:
1. **Files I moved by hand** stay where I put them.
2. **Rules I confirmed** (e.g. "images whose description says logo → Logos"). Content-based rules beat name-based ones: if a rule says "files named IMG… → Photos" but the picture is the ONGC logo, the content wins and the app flags the conflict for me.
3. **Learning from examples**: every time I move a file, it becomes an example, and new files that closely resemble it go under the same heading.
4. **Topics**: if two or more files are about the same thing (e.g. an ONGC logo, an ONGC proposal PDF and an ONGC pitch deck), they get a topic heading ("ONGC"), with file types mixed inside. University courses are a special kind of topic: a course information file (CIF/syllabus) defines the course's units, and notes, slides and assignments are placed under the right unit.
5. **Kind of content**: otherwise the file goes under the heading for what kind of thing it is (the list below).
6. **Unsorted**: if none of the above is confident.

Every file also carries a small "kind" label (e.g. "logo", "screenshot") even when it lives under a topic, so I can still filter for "all logos".

The list below is the fixed set of **kind headings** (step 5). Empty headings are fine; they're shown greyed out. The goal is that **any file a typical student/developer/gamer might download has an obvious, unambiguous home**.

## The heading list

**Study & learning**
- Courses (from syllabus files, with units)
- Lecture notes & slides
- Handwritten notes
- Textbooks
- Assignments & lab reports
- Question papers & exams
- Tutorials & how-tos
- Cheat sheets & formula sheets
- Research papers & articles

**Work & projects**
- Reports & proposals
- Presentations
- Spreadsheets & data tables
- Plans & timelines
- Meeting notes
- Templates & forms
- Resumes & cover letters
- Contracts & agreements
- Invoices & quotations

**Personal & admin**
- Identity documents (ID card, passport, national ID)
- Bank & financial statements
- Cheques & payment proofs
- Tax documents
- Receipts, bills & orders
- Tickets & bookings
- Medical records
- Insurance
- Government & legal forms
- Certificates & awards
- Letters & correspondence
- Passwords, keys & recovery codes (listed only; contents are never read or indexed)

**Images**
- Photos (people, places, events)
- Screenshots
- Logos & brand assets
- Icons & UI assets
- AI-generated images
- Illustrations & artwork
- Diagrams & charts
- Photos/scans of documents
- Memes & stickers
- Posters, flyers & banners
- UI designs & mockups
- Characters & renders
- QR codes, barcodes & markers
- Maps
- Wallpapers

**Design & creative**
- Design source files (PSD, AI, Figma, XD)
- Vector graphics (SVG, EPS)
- Fonts
- 3D models & scenes (Blender, FBX, OBJ, STL, GLB)
- Textures & materials
- Brand guides & colour palettes
- Video/audio editing projects (CapCut, Premiere)

**Audio**
- Music
- Voice notes & recordings
- Lecture & podcast audio
- Sound effects & samples
- Ringtones

**Video**
- Personal videos
- Screen recordings
- Lecture & tutorial videos
- Clips & reels
- Movies & shows
- Gameplay recordings

**Code & engineering**
- Code projects
- Scripts & snippets
- Notebooks
- Datasets
- AI models & weights (GGUF, safetensors, ONNX)
- Databases & SQL dumps
- Config files
- Saved web pages
- Simulation & engineering files (MATLAB, Packet Tracer, OMNeT++, CoppeliaSim, Arduino, CAD)
- Circuit & PCB designs
- Datasheets & manuals

**Games & entertainment**
- Games
- Game mods
- Save files & worlds
- E-books & comics (leisure reading)

**Software & system**
- Installers & apps
- Drivers & firmware
- Tools & utilities
- Plugins & extensions
- Disk images (ISO)
- Software licences
- Logs & crash reports
- Backups

**Communication**
- Chat exports
- Emails
- Contacts
- Calendar files

**Archives**
- Compressed archives (only when the contents can't place them anywhere better; a ZIP of logos goes to Logos)

**Unsorted**
- Unknown files
- Incomplete downloads (.crdownload, .part, .tmp)

Notes: duplicates and versions are labels and links, not headings (a duplicate lives wherever its original lives).

## What I'd like from you

1. **Gaps**: kinds of files that have no clear home in this list. Give concrete examples of the files (e.g. "a .torrent file", "a boarding pass PDF").
2. **Overlaps / ambiguity**: pairs of headings where the same file could reasonably go in either (e.g. "Textbooks" vs "E-books & comics", "Photos/scans of documents" vs "Identity documents"). For each, suggest a tie-break rule or a merge.
3. **Misplacements**: headings that sit under the wrong group.
4. **Too fine / too coarse**: headings that are unlikely to ever be used and could be merged, or headings that will clearly fill up with unrelated things and should be split.
5. **Naming**: headings whose names a normal person wouldn't immediately understand.
6. **Your revised list**: the full list again with your changes applied, in the same format, with your changes marked.

Please be specific and practical rather than exhaustive for its own sake. The list should stay short enough to browse in a sidebar.
