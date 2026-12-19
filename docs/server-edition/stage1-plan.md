# File Atlas Server Edition — Stage 1 plan and schedule

**Stage 1:** File Atlas runs on one central site (one or two 48 GB GPU servers). The files and the AI models live
there and every action runs there. Laptops are only access points: people sign in with their own account and see
only what their groups allow.
**Stage 2** (split into services across a cluster) is out of scope here; stage 1 is built so that stage 2 is moving
parts to other machines, not a rewrite. See [stage2-architecture.md](stage2-architecture.md).

---

## 1. Goals

- 10–20 people use Atlas from their own laptops, on any network, with nothing stored or run on the laptop.
- Each person has their own account. What they can **see** and **change** depends on their groups' grants on
  folder areas (collections).
- Everything that works today works through the server: search, search by meaning, Ask AI, voice, image
  descriptions, the topic list, the Network view, fixing wrong placements, rules.
- No answer, search result, count or saved AI answer ever reveals a file the person isn't allowed to see.
- Every sign-in, search, question, file view and admin change is recorded.

**Not in stage 1:** the multi-server cluster, automatic scaling, Kubernetes, mobile apps.
**Must not happen:** one user's files leaking into another user's search results or AI answers; data leaving
the organisation's servers.

## 2. Architecture

```
 Laptop (browser, or a small sign-in window)
        │  HTTPS only
        ▼
 ┌──────────────── Server 1 (or the only server) ──────────────────────────┐
 │ nginx (TLS) ─► Atlas API (FastAPI) ─► PostgreSQL + pgvector (row-level  │
 │                    │                    security enforces access)       │
 │                    ├─► Redis job queue ─► Ingestion worker(s)           │
 │                    │                      (read, extract, OCR, sort)    │
 │                    └─► Sign-in (Keycloak, or Microsoft Entra if used)   │
 │ GPU: vLLM — chat + image model (one vision-language model, ~32B AWQ)    │
 └──────────────────────────────────────────────────────────────────────────┘
 ┌──────────────── Server 2 (if two servers) ──────────────────────────────┐
 │ GPU: embedding service (nomic-embed, same model as today)               │
 │      speech-to-text (faster-whisper large-v3)                           │
 │      bulk reading of new files, so it never slows live questions       │
 └──────────────────────────────────────────────────────────────────────────┘
 File storage: the server's disk or a NAS, organised into collections
```

Everything runs in Docker containers (Docker Compose), on Linux with NVIDIA drivers and the NVIDIA container toolkit.

**GPU memory, one 48 GB server:** chat + image model ~20 GB · room for 10–20 conversations ~15–18 GB ·
search model ~1 GB · speech ~3–4 GB. With two servers, server 2 takes the search model, speech and bulk reading.
Model choices are confirmed by the benchmark in week 1.

## 3. Access model (agreed)

- **Accounts:** one per person. Admins and users are the only account-wide roles.
- **Groups:** e.g. Finance, Engineering, Project X. A person can be in several.
- **Collections:** folder areas on the server. Each collection has a list of grants: *group → View or Edit*.
  - **View:** search, Ask AI, voice, view files.
  - **Edit:** View, plus fix sorting and make rules in that collection.
- **Several groups on one folder:** allowed. A person's access is everything their groups grant added together;
  the stronger permission wins. There are grants only, no deny rules.
- **Subfolders** inherit their parent's grants and may add more. An admin can turn inheritance off for a subfolder
  that must be narrower.
- **Private collection** for each user.
- **Enforcement in one place:** every file and text piece carries its collection; PostgreSQL row-level security
  hides rows outside the signed-in user's list. Changes are refused outside their Edit list.
- **Ask AI** only receives text pieces the user can read. **Saved AI answers** are stored per access level.
- **Topics and the Network view** show each person only their visible files; topics with nothing visible are hidden.
- **"Make this a real folder"** (moving files on disk) is admin-only on the server.

## 4. What carries over from today's Atlas

| Reused as is or nearly | Changes |
|---|---|
| Text extraction, chunking, sorting into topics and courses, rules and learning logic | SQLite → PostgreSQL + pgvector (same tables, plus users, groups, collections, grants, audit) |
| The web screen (HTML/JS), tour, wrong-place dialog, rules builder | Python's built-in server → FastAPI behind nginx with HTTPS |
| The OpenAI-style AI calls (`atlas/llm.py`) | llama.cpp → vLLM; laptop edition keeps llama.cpp |
| Voice recording in the browser | whisper.cpp → faster-whisper on the GPU |
| Folder watching and the job pipeline | Polling → Linux file events; jobs move to a Redis queue and a separate worker |
| | Windows-only parts replaced: job objects, pywebview, Windows paths, Windows OCR (`winocr.py`) → Tesseract or the vision model |
| | "Open in default app" / "Show in folder" → view in the browser, or download if the role allows |

## 5. Schedule

Assumes **one developer** (with Claude Code), starting **Monday 4 January 2027**. With two developers, phases 2–3
and 4–5 overlap and the total drops from 17 weeks to about 11–12.

| Weeks | Dates (2027) | Phase | Done when |
|---|---|---|---|
| 1 | 4 – 8 Jan | **0. Decisions and server setup** | Open decisions (section 7) answered; server(s) running Ubuntu, NVIDIA drivers, Docker; vLLM benchmark: 20 parallel questions, model chosen |
| 2 – 4 | 11 – 29 Jan | **1. Foundations** | PostgreSQL schema with pgvector; migration script from a laptop `atlas.db`; FastAPI app serving today's screen; Redis queue + worker running indexing; runs on Linux in Docker Compose; all existing tests pass against Postgres |
| 3 – 5 | 18 Jan – 5 Feb | **2. AI services** (overlaps phase 1) | vLLM chat + images, embeddings and faster-whisper containers; Atlas uses them by address; image descriptions and voice work end to end; existing index search results match the laptop version |
| 5 – 8 | 1 – 26 Feb | **3. Accounts and access** | Sign-in (Keycloak or Entra) with two-factor; users, groups, collections, grants, inheritance; row-level security on every table with file data; admin screens; audit log |
| 8 – 10 | 22 Feb – 12 Mar | **4. Every feature behind access** | Search, Ask AI, topic list, Network, counts, viewer, fixes, rules, saved AI answers all filtered; file view/download per policy; real-folder moves admin-only |
| 10 – 11 | 8 – 19 Mar | **5. Laptop access point** | Works in a browser over HTTPS; optional small installer that opens a sign-in window to the server; nothing cached on disk |
| 11 – 13 | 15 Mar – 2 Apr | **6. Hardening and testing** | Automated leak tests pass (section 6); load test with 20 simultaneous users; backups and restore tested; monitoring and alerts; security review |
| 14 – 17 | 5 – 30 Apr | **7. Pilot** | 10–20 testers onboarded; feedback rounds weekly; blocking issues fixed; go / no-go for stage 2 |

**Milestones:**
- **M1 (end of week 5):** one-user Atlas running fully on the server with server AI. No accounts yet.
- **M2 (end of week 10):** accounts and access complete; every feature filtered.
- **M3 (end of week 13):** passes leak tests and load test; ready for testers.
- **M4 (end of week 17):** pilot finished; stage 2 decision.

## 6. Testing that must pass before testers get access

- **Leak tests (automated):** for users in different groups, check that each can't see the others' files through
  search, search by meaning, Ask AI (including the files it cites), the topic list, counts, the Network view,
  content links, the viewer, direct file URLs, saved AI answers and the audit log.
- **Permission rules:** several groups on one folder; a person in two groups (stronger wins); inherited
  subfolder; subfolder with inheritance turned off; private collection.
- **Load:** 20 users searching and asking at once. Target: search under 1 s, first words of an AI answer
  under 3 s.
- **Bulk reading during use:** 5,000 new files arriving while 10 people ask questions; questions stay within target.
- **Restore:** restore the database and files from backup onto a clean server.
- **Existing behaviour:** today's 268 tests pass on the server edition.

## 7. Decisions needed in week 1

| Decision | Options | Affects |
|---|---|---|
| Who decides access | Atlas admins set groups and grants (simplest) / copy an existing file share's permissions | Phase 3 size |
| Where files come from | Shared server folder or NAS / uploads from laptops / sync from each laptop | Phases 1, 4, 5 |
| Sign-in | Organisation's Microsoft accounts (Entra) / Keycloak run by us | Phase 3 |
| How people reach it | Company network or VPN only / open internet (needs much more hardening) | Phases 5, 6 |
| Downloads | View only in the browser / download allowed for some groups | Phase 4 |
| One or two servers | One (simpler) / two (bulk reading isolated, rehearses stage 2) | Phase 0 |
| Laptop edition | Continues as its own edition from the same code / retired | Phases 1–2 |

## 8. Risks

| Risk | What we do |
|---|---|
| A feature leaks files across groups | Access is enforced in the database (row-level security), not per feature; automated leak tests run on every change |
| Ask AI quotes a file the user can't open | Ask AI only ever receives the user's allowed text pieces; saved answers stored per access level |
| GPU memory runs out with many conversations | Fixed memory shares per service set at start; load test before the pilot; a smaller model is the fallback |
| Bulk reading slows live users | Separate queue with lower priority; on two servers, bulk work runs on server 2 |
| SQLite → Postgres move breaks sorting behaviour | Existing tests run against Postgres from phase 1; a migrated copy of a real index is compared with the laptop result |
| Open-internet exposure | Prefer VPN or company network for the pilot |
| Schedule slips | M1 is useful on its own (single-user server Atlas); phases 4–5 can trim scope (e.g. browser-only, no installer) |

## 9. Set up for stage 2

These stage 1 choices mean stage 2 is moving containers to other machines:
- The AI is reached only by address (OpenAI-style API), so it can move to the GPU servers.
- Reading runs in a separate worker behind a queue, so more workers can be added on CPU servers.
- PostgreSQL is a shared database from day one.
- Access is enforced in the database, so new services can't bypass it.
