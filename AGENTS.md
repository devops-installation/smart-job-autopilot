# Smart Job Autopilot — Permanent Project Context & Engineering Governance

> **Status:** Active permanent project rules (always-on Antigravity workspace instructions).
> **Established:** 2026-12-20
> **Application source modified during setup:** None.

## 1. Project Identity

- **Project:** Smart Job Autopilot — a multi-user Candidate Intelligence and Job Application Automation platform.
- **Stage:** In development (1 active developer/user, 0 external customers).
- **Long-term target:** Reliable, secure, production-ready platform supporting ~10,000–20,000 users worldwide.
- **Hosting & deployment:** Currently developed and tested locally. Future hosting may use AWS or GCP. Do not prematurely introduce infrastructure not required for the current development stage.

## 2. Official Architecture Baseline

The official architecture baseline is the document describing:

**Candidate Onboarding + Structured Profile + Universal Data Intelligence**

> **Repository note (as of 2026-12-20):** No standalone file with that exact title exists in this repository yet. The existing repository architecture document is `UNIVERSAL_FORM_ENGINE_ARCHITECTURE.md` (7-layer universal form engine). When the standalone baseline document is added or provided, link its exact path here.

Major capabilities defined by the baseline:
1. Candidate onboarding and profile management.
2. Structured, relational candidate information.
3. Education and employment relationships.
4. Skills, projects, and certification records.
5. Canonical facts, aliases, and provenance.
6. Multiple representations of the same canonical answer.
7. Universal form question and field intelligence.
8. Candidate-specific answer bank.
9. Resume and document management.
10. Candidate preferences and availability.
11. Verification and audit history.
12. Multi-user data isolation.
13. SQLite development database with PostgreSQL migration readiness.
14. Universal browser form processing.

Rules:
- Treat this baseline as the foundation for all future technical decisions.
- Do not replace this architecture with a website-specific design.
- Do not assume an example screenshot, question, field, job portal, or ATS represents the entire product requirement.
- Treat examples supplied during development as evidence for improving reusable capabilities, not instructions to hardcode individual websites or questions.

## 3. Product-Wide Engineering Principles

- Extend the existing application; do not create a competing application.
- Inspect existing code before proposing changes.
- Preserve existing functionality unless a change is justified.
- Prefer reusable services and shared engines over duplicated logic.
- Keep candidate data structured, relational, and traceable.
- Never fabricate missing candidate information.
- Preserve fact provenance and verification status.
- Separate canonical facts from their output representations.
- Separate question intent, answer type, and browser control type.
- Keep browser-specific interaction separate from universal data intelligence.
- Do not introduce unnecessary AI calls or paid AI dependencies.
- **AI integration is NOT part of the active implementation scope.**
- The existing ChatGPT-tab communication bridge (`backend/ai_chat_bridge.py`, `chrome-extension/chat_turn.js`) is a separate integration concern and must not be assumed to be the core intelligence engine.
- Currently prioritize user-provided candidate data, structured data handling, extraction, normalization, matching, and validation.
- Maintain backward compatibility where practical.
- Never reset or destroy the existing database (`backend/naukri_applier.db`).
- Create backups before database migrations.
- Never claim implementation or testing succeeded without real evidence.

## 4. Current Development Scope

Active foundation: **Candidate data management and universal data intelligence.**

Prioritize:
- Candidate onboarding.
- Candidate data segregation.
- Canonical fact storage.
- Relationships between records.
- Multiple answer representations.
- Data extraction and normalization.
- Universal question and field classification.
- Correct matching of facts to questions.
- Validation and verification.

Explicitly out of scope unless requested:
- Amazon Bedrock integration.
- OpenAI API integration or any new model provider integration.
- Expanding into AI integration solely because a future architecture document mentions it.

## 5. Technology & Environment Principles

Preserve the existing stack unless a documented technical reason justifies changing it:
- **Browser interaction:** Chrome extension (`chrome-extension/`) — must remain responsible for interacting with the user's local browser; a remote backend must never attempt to directly control the user's local Chrome process.
- **Backend:** FastAPI (`backend/`).
- **Dashboard:** React + Vite + TypeScript (`frontend/`).
- **Development DB:** SQLite (`backend/naukri_applier.db`), prepared for future PostgreSQL migration via repository abstractions, relational schema design, and migrations (`backend/db_config.py`).
- **Automation / testing:** Playwright and Python `unittest` (`backend/tests/` — 32 test files currently).
- **Source control:** GitHub (`https://github.com/devops-installation/smart-job-autopilot.git`).

## 6. Permanent Working Procedure (Every Future Request)

Before making changes:
1. Read this project context (`AGENTS.md`).
2. Read the official architecture baseline (and `UNIVERSAL_FORM_ENGINE_ARCHITECTURE.md`).
3. Read the Project Development Tracker (Google Sheet below).
4. Inspect the current Git branch and working-tree status.
5. Identify existing modules relevant to the requested task.
6. Identify dependencies and potential regressions.
7. Record the planned task in the tracker.

After making changes:
1. Run relevant automated tests.
2. Run additional regression tests where appropriate.
3. Record actual results, including failures and skipped tests.
4. Update the tracker with changed files and implementation details.
5. Record outstanding issues and next steps.
6. Provide a concise completion report.

Do not mark a feature completed merely because code was written.

## 7. Git Branching & Release Governance

Branch model:
- `main`: stable production-ready branch.
- `dev`: integration and development branch.
- `feature/<short-description>`: new features.
- `bugfix/<short-description>`: bug fixes.
- `hotfix/<short-description>`: urgent fixes to stable releases.
- `refactor/<short-description>`: structural improvements without intended behavior changes.

Per independent feature or bug fix:
1. Start from the latest `dev`.
2. Create a dedicated branch.
3. Implement only the scope of that branch.
4. Run relevant tests.
5. Review the diff for accidental or unrelated changes.
6. Commit with a meaningful message.
7. Merge into `dev` only after required checks pass.
8. Push the updated `dev` branch to GitHub.
9. Record the branch, commit, merge, and test evidence in the tracker.

Hard rules:
- Never work directly on `main`.
- Never overwrite uncommitted user changes.
- Never force-push shared branches.
- Do not automatically merge failed or unverified changes.
- Stop and resolve merge conflicts carefully without discarding existing work.
- If GitHub authentication or remote access is unavailable, report that clearly; never claim code was pushed.

## 8. Project Development Tracker (Mandatory)

- **Workbook Title:** `Smart Job Autopilot – Project Development Tracker`
- **Status:** Created, formatted, populated, and verified (`2026-12-20`).
- **Spreadsheet ID:** `1UiRp0sVFb0BP0p4Z_P8NW9e3fYD2FhQO8rCuf11ziC0`
- **URL:** `https://docs.google.com/spreadsheets/d/1UiRp0sVFb0BP0p4Z_P8NW9e3fYD2FhQO8rCuf11ziC0/edit`

Required tabs:
1. **Project Overview** — Project name, Architecture baseline, Current development phase, Current milestone, Current development branch, Overall project status, Current focus, Active blockers, Last updated, Next planned milestone.
2. **Feature Tracker** — Feature ID, Feature name, Feature category, Description, Objective, Priority, Status (`BACKLOG` | `PLANNED` | `IN_PROGRESS` | `BLOCKED` | `IN_REVIEW` | `TESTING` | `COMPLETED` | `DEFERRED`), Planned start date, Actual start date, Target completion date, Actual completion date, Git branch, Related modules, Dependencies, Test status, Acceptance criteria, Blockers, Next action, Last updated.
3. **Engineering Work Log** — Work Log ID, Date, Start time, End time, Feature ID, Task description, Work performed, Files changed, Branch, Commit ID, Test results, Outcome, Pending work, Developer notes. *(Actual working periods only; never invent hours.)*
4. **Bug Tracker** — Bug ID, Date reported, Bug title, Description, Severity, Priority, Affected module, Reproduction steps, Root cause, Fix description, Bug-fix branch, Test evidence, Status, Resolution date.
5. **Change Log & Decision Register** — Change ID, Date, Change category, Previous behavior/design, New behavior/design, Reason for change, Impacted modules, Architecture decision, Related feature/bug ID, Git commit, Approval/status.
6. **Release History** — Release ID, Version, Release date, Source branch, Included features, Fixed bugs, Commit references, Test summary, Known issues, Deployment environment, Release status.

Tracker update rules:
- Read the existing tracker before starting every task.
- Create or update the relevant feature or bug entry (stable IDs, no duplicates).
- Add an Engineering Work Log entry for actual work.
- Record architectural decisions and scope changes without erasing history.
- Update test status with real evidence.
- Update branch and commit references.
- Record blockers and unfinished work.
- Update the Project Overview tab.
- Never claim the workbook exists or was updated unless verified.

## 9. Verified Repository & Technical Baseline (2026-12-20)

- **Repository root:** `D:/shubham/AiDevopsAgent/extensioncrome`
- **Branch:** `dev` (tracking `origin/dev`; only untracked file is `AGENTS.md`)
- **Branches present:** `dev`, `main`, `origin/dev`, `origin/main`
- **Remote:** `origin` -> `https://github.com/devops-installation/smart-job-autopilot.git`
- **Latest commits:**
  - `31da4e6` (2026-12-19) Merge `feature/universal-form-engine` into `dev`
  - `9c50864` (2026-12-19) feat: add 7-layer universal form engine, representations, cross-site mappings, and tests
  - `37074f6` (2026-12-19) Merge `feature/rapsys-phone-overlay-fixes` into `dev`
  - `502192d` (2026-12-19) fix: phone E.164/national formatting and Layer A/B Shadow DOM diagnostic overlay
  - `356ef80` (2026-12-19) feat: initial Smart Job Autopilot commit with multi-portal adapters, relational KB, and multi-user Copilot
- **Runtime environment:**
  - Python `3.14.5` (`backend/.venv/`): `fastapi 0.168.0`, `uvicorn 0.56.0`, `playwright 1.66.0`, `pydantic 2.14.4`, `requests 2.34.2`, `websockets 17.4`
  - Node `v24.11.1`, npm `11.9.0` (`frontend/`: React `18.3.1`, Vite `6.0.1`, TypeScript `5.6.3`, `lucide-react 0.468.0`)
- **Chrome extension (`chrome-extension/`):** MV3 `Smart Job Autopilot (Waiter)` v3.0 — `manifest.json`, `service_worker.js`, `content.js`, `chat_turn.js`, `popup.html`, `popup.js`
- **Backend (`backend/`):** 12 root `.py` modules, 11 portal adapters (`adapters/`), 14 engine modules (`engine/`), 6 FastAPI routers (`auth`, `dashboard`, `applications`, `knowledge`, `copilot`, `diagnostics`), `config.json`, `portals.json`
- **Frontend (`frontend/`):** 7 pages (`AuthPage`, `DashboardPage`, `ApplicationsPage`, `AutomationPage`, `KnowledgeBasePage`, `ProfileResumesPage`, `DiagnosticsPage`)
- **Tests (`backend/tests/`):** 32 `test_*.py` files + `fixtures/` (not executed during SJA-001 preparation)
- **Local database (`backend/naukri_applier.db`, ~52.0 MB, inspected strictly read-only):**
  - `backend/db.py` defines **36** `CREATE TABLE IF NOT EXISTS` tables; live DB contains **37** tables (extra empty legacy table: `applications` with `0` rows).
  - Backups present in `backend/backups/`: `naukri_applier_pre_milestone1.db` (180 KB), `naukri_applier_pre_personal_import.db` (4 MB).
  - Resumes directory (`resumes/`): 18 files (not enumerated).
  - **Tables WITH `user_id` (18):** `application_field_results`, `applied_jobs`, `candidate_facts`, `candidate_profile`, `certifications`, `control_metadata_snapshots`, `copilot_sessions`, `document_references`, `education_records`, `employment_records`, `extension_sessions`, `fact_representations`, `languages`, `learning_history`, `qa_bank`, `refresh_tokens`, `semantic_question_mappings`, `users`.
  - **Tables WITHOUT `user_id` (19):** `answer_formats`, `answer_provenance`, `application_events`, `applications`, `automation_runs`, `candidate_addresses`, `candidate_preferences`, `candidate_skill_evidence`, `company_aliases`, `diagnostic_events`, `employment_responsibilities`, `experience_approval_log`, `field_format_rules`, `pending_questions`, `portal_recipes`, `question_aliases`, `question_keywords`, `snapshot_diagnostics`, `snapshot_history`.
  - **Notable row counts (no PII):** `question_keywords: 596,607`, `application_field_results: 1,290`, `application_events: 1,149`, `answer_provenance: 621`, `applied_jobs: 377`, `qa_bank: 100`, `pending_questions: 89`, `diagnostic_events: 59`, `candidate_facts: 55`, `question_aliases: 48`, `automation_runs: 19`, `copilot_sessions: 14`, `answer_formats: 14`, `employment_responsibilities: 13`, `company_aliases: 12`, `portal_recipes: 10`, `field_format_rules: 8`, `employment_records: 5`, `languages: 4`, `candidate_preferences: 3`, `certifications: 2`, `candidate_skill_evidence: 2`, `candidate_profile: 1`, `candidate_addresses: 1`, `education_records: 1`, `experience_approval_log: 1`, `snapshot_history: 1`; **empty (`0` rows):** `users`, `refresh_tokens`, `extension_sessions`, `applications`, `fact_representations`, `semantic_question_mappings`, `control_metadata_snapshots`, `learning_history`, `document_references`, `snapshot_diagnostics`.
- **Notable gaps & unknowns:**
  - No dedicated `projects` table exists in `backend/db.py` or the live DB.
  - `users` table is empty (`0` rows) while legacy single-candidate tables contain populated records; multi-user ownership backfill strategy is needed in SJA-002.
  - Live `fact_representations`, `semantic_question_mappings`, `control_metadata_snapshots`, `learning_history`, `document_references` tables exist but currently have `0` rows.
  - `backend/main.py` configures `CORSMiddleware(allow_origins=["*"])` and `backend/db_config.py` includes a dev fallback secret; production hardening deferred to security/readiness milestone.
  - Standalone architecture document titled *"Candidate Onboarding + Structured Profile + Universal Data Intelligence"* is not yet in the repository.
  - GitHub push authentication and live test-suite pass status were not executed during SJA-001.

## 10. Milestone Register (Synced to Google Sheets 2026-12-20)

| ID | Milestone | Status | Notes |
| --- | --- | --- | --- |
| `SJA-001` | Project Baseline & Engineering Control | `COMPLETED` | Context (`AGENTS.md`), Git baseline, read-only technical baseline, and 6-tab Google Sheets tracker created and verified. Optional follow-up: upload standalone baseline doc when available. |
| `SJA-002` | Candidate Data Foundation & Canonical Profile Model | `PLANNED` | Next milestone (not started). Candidate-owned structured schema, `projects` & relational separation, canonical facts, aliases, answer representations, provenance/verification, missing/conflict handling, `user_id` scoping audit, SQLite + PostgreSQL readiness. |
| `SJA-003` | Candidate Onboarding & Structured Profile Management | `BACKLOG` | Not started. |
| `SJA-004` | Multi-User Isolation, Auth & Security Hardening | `BACKLOG` | Not started. |
| `SJA-005` | Canonical Fact Representations & Formatting Engine | `BACKLOG` | Partial schema/engine exists from `31da4e6`; live table `fact_representations` is empty (0 rows) — requires baseline audit & completion. |
| `SJA-006` | Universal Question & Field Classification Engine | `BACKLOG` | Partial 7-layer engine exists from `31da4e6`; requires alignment with official baseline & separation of intent/answer type/control type. |
| `SJA-007` | Resume & Document Management | `BACKLOG` | `document_references` table exists (0 rows); `resumes/` holds 18 local files. |
| `SJA-008` | Candidate Preferences, Availability & Verification Audit | `BACKLOG` | `candidate_preferences` (3 rows) and `experience_approval_log` (1 row) exist; full audit & `user_id` scoping pending. |
| `SJA-009` | Universal Browser Form Processing & Learning Safety | `BACKLOG` | MV3 extension + adapters + Playwright exist; requires clean separation from universal data intelligence and verified end-to-end validation. |
| `SJA-010` | PostgreSQL Migration Readiness & Regression Suite | `BACKLOG` | `backend/db_config.py` has URL switch only; repository abstraction and migration tooling not yet built. |
