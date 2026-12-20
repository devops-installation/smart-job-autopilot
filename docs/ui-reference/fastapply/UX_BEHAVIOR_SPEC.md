# SJA-004 UX Behavior Specification — Autosave, Navigation & Concurrency

1. **Debounced Autosave (700–1000 ms):**
   - Local React state updates immediately on keystroke; debounced timer (`800 ms`) triggers an authenticated `PUT`/`PATCH` against the stable record ID (`record_id`, `contact_id`, `project_id`, etc.) — **never** inserts a new record per keystroke.
2. **Explicit Save States:**
   - `Unsaved changes` → `Saving…` → `All changes saved` (only after HTTP `200` DB commit) or `Save failed — Retry` (retains local input, exposes manual Retry).
3. **Stale Response & Conflict Prevention:**
   - Track a monotonic per-section `requestSeq` on the client (ignore responses from older requests) and optional `updated_at` / `version` check on the backend.
4. **Navigation & Refresh:**
   - Switching left-nav sections or clicking Back/Next flushes any pending debounced save; `beforeunload` warns only when `Unsaved changes` or `Saving…` is active.
   - Browser refresh and logout/login reload directly from `/api/candidates/me` + `/api/candidates/me/onboarding` — **one unified source of truth** shared by both the Onboarding Wizard and the permanent Profile page.
5. **Create & Delete:**
   - Multi-record sections (Education, Experience, References, Documents, Links) create records explicitly via `+ Add` and delete only the targeted `record_id` after user confirmation.
