# Shared Atlas (laptop as server) — short design

**Why:** test stage 1 now: the laptop hosts Atlas, other devices on the same network sign in and use it; each sees
only the folders their access level allows.

**Approaches:** (1) *picked* — a separate "shared" Atlas profile in the existing app (own folder, own index, own
settings), sign-in and access added to the current server; (2) the full stage 1 build (FastAPI, Postgres, vLLM) —
months, not a laptop test; (3) a share toggle on the personal Atlas — would expose the personal Downloads index.

## Decisions (agreed)
- Start with `python app.py --shared` (installed app: `FileAtlas.exe --shared`). Own data folder `shared/`, own
  settings, default folder `Documents\AtlasShared`. The personal Atlas is untouched.
- The laptop's window uses `http://127.0.0.1:8781`; other devices use `https://<laptop-ip>:8780` (certificate made
  by Atlas; each device accepts it once). Network sharing can be turned on/off by the admin.
- Accounts: the first account is created on the laptop itself and is the admin. The admin adds people with a
  temporary password; each person sets their own at first sign-in. Passwords: scrypt. 5 wrong tries → 5-minute
  wait. Sessions: 12 hours, HttpOnly SameSite=Strict cookie.
- **One access level per person**; each level has **View or Edit on chosen folders** (subfolders included; the
  stronger of two grants wins). Admin sees everything.
- View: search, Ask AI, voice, view, **download**. Edit: also request changes (fix placement, Tell Atlas changes)
  and upload. **Requests wait for admin approval.** Uploads wait in a holding area outside the shared folder unless
  "Accept uploads automatically" is on.
- Admin only: Settings, rules, reindex, reading scans/images, real folders, people & access, approvals, activity
  log. Open / Show in folder only on the laptop itself; others get Download.
- Every endpoint a non-admin can reach filters by their files: search (keyword and meaning), Ask AI (only their
  pieces reach the model), tree and counts, smart views, network, file details, related files, previews,
  viewer, downloads, Tell Atlas. Anything else is refused (deny by default).
- Activity log: sign-ins, searches, questions, views, downloads, requests, uploads, admin changes.
