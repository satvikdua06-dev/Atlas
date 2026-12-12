# Guided tour — short design

**Why:** people who get the exe have no one next to them to explain the screen. A tour shows them each part of the real app, with their own files.

**Goals:** spotlight one part at a time (dimmed screen, note beside it, "3 of 9", Back / Next / Skip, Esc closes); offered once when the first read finishes; replay any time from a **?** button in the top bar.
**Non-goals:** interactive "do it to continue" steps; a tour of the welcome guide itself.
**Anti-goals:** the tour never moves or changes files, never turns the microphone on, never blocks setup.

## Approaches
1. **Own small script, spotlight by box-shadow hole (picked).** No dependency, works offline, fits the plain-JS app.
2. Third-party tour library (Shepherd, Driver.js): more polish, but a new dependency to vendor for a 9-step tour.
3. Extra slides in the welcome guide: cannot point at the real screen and runs while the screen is still empty.

## Decisions
- Offer appears when indexing is not busy, files exist, setup is done and `tour_done` is false. "Not now", Skip and Finish all set `tour_done` (a saved setting, because the app's browser storage may not persist).
- Steps: search box, Search vs Ask AI, list on the left, Wrong place? on a file (the tour opens the first topic with files to show cards — viewing only), right-click in the list, Make this a real folder, Network tab, Tell Atlas, Rules & Settings (+ the ? button).
- A step whose part is not on screen is skipped.
- Clicks outside the note are blocked while the tour runs; keyboard: ←/→, Esc. Reduced motion respected.
