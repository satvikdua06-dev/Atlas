# Guided tour Implementation Plan

**Goal:** a spotlight tour of the main screen, offered once after the first read and replayable from a ? button.
**Spec:** docs/superpowers/specs/2026-12-13-guided-tour-design.md

### Task 1: `tour_done` setting
- Test (tests/test_settings.py): `save_settings({"tour_done": True})` round-trips; `"yes"` is refused; default is False.
- atlas/config.py: default `tour_done: False`, validator `_bool`, label "Guided tour".

### Task 2: tour UI
- web/tour.js (new): `startTour()`, `offerTour()`, steps table `{sel, title, text, before?}`; spotlight hole + note, positioned and clamped to the window, repositioned on resize; skip missing targets; Esc / arrows; saves `tour_done` on finish, skip, Not now.
- web/index.html: `?` button `#help` in the top bar; load tour.js.
- web/app.js `refreshStatus`: when not busy, items > 0, and the tour has not been offered this session → `maybeOfferTour()`.
- web/style.css: `.tour-*` styles, reduced motion.
- Verify in the browser pane against a copy of the data (no changes to real files).
