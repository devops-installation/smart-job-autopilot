# SJA-004C1 — Unified Candidate Profile Architecture Audit & Implementation Plan

> **Audit Date:** 2026-12-20  
> **Branch / Commit:** `feature/sja-004-product-profile-experience` @ `1ce4bd8` (`dev` @ `9105806`, `main` @ `356ef80` untouched)  
> **Scope:** Audit & design only. Zero source code, DB schema, or extension changes made.

---

## 1. Existing Candidate Data Architecture (Verified)

- **Identity & Auth:** `backend/auth.py` (`users.user_id` → 1:1 `candidate_profile.candidate_id` via `CandidateIdentityService`).
- **Repository & Services:** `backend/candidate/repository.py`, `services.py`, `normalization.py`, `trial_service.py`, `extension_service.py`.
- **API Surface:** `backend/routers/candidates.py` (`/api/candidates/me/*`), `trial.py` (`/api/trial/*`), `extension.py` (`/api/extension/*`).
- **Frontend:** `OnboardingPage.tsx` (9-step wizard), `LandingPage.tsx`, `TrialActivationPage.tsx`, `ExtensionSetupPage.tsx`, and legacy `ProfileResumesPage.tsx` (`profile_data.json` + `config.json`).

---

## 2. Complete 9-Section Field Mapping

| Section | Fields | Existing Table / Column | Existing API | Gap / Migration Needed | Sensitive / Repeatable |
| --- | --- | --- | --- | --- | --- |
| **1. Personal Info** | Photo, `include_photo_in_applications` (opt-in), First/Middle/Last Name, Email, Phone CC/Number, Country, State, City, Street, ZIP, Timezone, Languages + Proficiency | `candidate_profile`, `candidate_contacts`, `candidate_addresses`, `languages` | `GET/PUT /api/candidates/me`, `/contacts`, `/addresses`, `/languages` | **Additive:** `candidate_profile.timezone`, `profile_photo_ref`, `include_photo_in_applications` (default `0`) | Phone/Email/Address: Yes; Languages: **Repeatable** |
| **2. Profile Info** | Headline, About You (`3,000` chars), Years of Experience, Skills (comma/paste), Certifications (comma/paste), Projects (`name`, `description`, `project_url`) | `candidate_profile`, `candidate_skill_evidence`, `certifications`, `employment_projects` | `/skills`, `/certifications`, `/employment/{id}/projects` | **Additive:** `candidate_profile.headline`, `about_you`; `employment_projects.project_url`; standalone `/projects` endpoint | Skills/Certs/Projects: **Repeatable** |
| **3. Academic & Professional Background** | School/Institution, Highest Qualification, Degree, Major/Specialization, GPA/Score System/Score Value, Education Status, Start/End Month & Year, Graduation Year, Location | `education_records` (all core columns already present) | `GET/POST/PUT/DELETE /api/candidates/me/education` | **Additive:** `education_records.display_order`, `start_month`, `start_year`, `end_month`, `end_year` | Education: **Repeatable** |
| **4. Experience** | Job Title, Company, Location, Start/End Month & Year, Currently Working, Description | `employment_records` | `GET/POST/PUT/DELETE /api/candidates/me/employment` | **Additive:** `employment_records.display_order`, `start_month`, `start_year`, `end_month`, `end_year` | Employment: **Repeatable** |
| **5. References** | Reference Type, Name (required), Designation, Company, Relationship, Email, Phone CC/Number, Notes | **None** | **None** | **New Table + API:** `candidate_references` + `/api/candidates/me/references` | Contact PII: Yes; **Repeatable** |
| **6. Documents** | Resumes (`PDF/DOC/DOCX <= 10 MB`, primary badge, View/Download/Delete/Replace w/ confirm), Showcase Video (`MP4/MOV/WEBM <= 120s, <= 500 MB`), Cover Letter (`send_cover_letter` toggle + `5,000` char template) | `document_references` | `GET/POST /documents/upload`, `DELETE /documents/{doc_id}` | **Additive:** `candidate_profile.send_cover_letter`, `cover_letter_template`; `PUT /documents/{doc_id}/primary`, `GET /documents/{doc_id}/download`, chunked streaming upload | Private docs; **Repeatable** |
| **7. Work Preferences** | Expected/Current Salary + Currency + Negotiable, Citizenships, Country Work Authorizations (+ `no_work_authorization` flag), Security Clearance, Notice Period, Work Arrangement, Relocate, Travel, Driver's Licence, Background/Drug Consents | `candidate_compensation`, `candidate_availability`, `candidate_preference_items`, `candidate_work_authorizations` | `/preferences`, `/availability`, `/compensation`, `/work-authorization` | **Additive:** `candidate_preferences_ext` or columns on `candidate_availability` (`security_clearance`, `willing_to_relocate`, `willing_to_travel`, `drivers_license`, `background_check_consent`, `drug_test_consent`, `no_work_authorization`) | Consents never preselected; Work Auth: **Repeatable** |
| **8. Links & Social Media** | LinkedIn, GitHub, Twitter/X, Portfolio, Additional Links (`link_name`, `url`) | `candidate_contacts` | `GET/POST /api/candidates/me/contacts` | **Additive:** `candidate_contacts.link_label`, `PUT/DELETE /contacts/{contact_id}`, `twitter_x` contact type | Additional Links: **Repeatable** |
| **9. Demographics** | Privacy choice (`Use my answers` \| `I'd rather not share` \| `Withdraw and clear`), DOB, Gender, Gender Identity, Sexual Orientation, Pronouns, Marital Status, Ethnicity, Race, Religion, Disability, Veteran, Criminal Record | `candidate_onboarding_state.eeo_declarations_json` | `GET/PUT /api/candidates/me/onboarding` | **UI + explicit `DELETE /api/candidates/me/demographics` withdraw endpoint** (never preselected, never inferred, never auto-sent) | **Highly Sensitive** (all optional) |

---

## 3. Sensitive-Data Findings
- `candidate_passports` encrypts with stdlib CTR+HMAC (`normalization.py`, `production_ready: False` — KMS/AES-256-GCM deferred to pre-prod).
- `candidate_work_authorizations` never infers from nationality/passport/visa.
- `eeo_declarations_json` is never preselected, never inferred, and must never be included in job-application payloads without explicit per-application authorization.

---

## 4. Proposed Profile Completion Rules (Dynamic, Never Hardcoded)
- **Required (60% weight):** Personal Name (First + Last), Primary Email, Primary Phone, Country/City, >= 1 Education OR >= 1 Employment record, Primary Resume uploaded.
- **Recommended (40% weight):** Headline/About You, >= 3 Skills, Work Preferences (Salary + Notice Period + Work Arrangement), LinkedIn/Portfolio link.
- **Optional (0% penalty when empty):** References, Showcase Video, Cover Letter, Passport/Visa, Demographics/EEO.

---

## 5. SJA-004C2 & SJA-004C3 Implementation Plan
- **SJA-004C2 (Backend):** Additive `sja_004c_profile_expansion.py` migration (`candidate_references`, new columns on `candidate_profile`/`education_records`/`employment_records`/`employment_projects`/`candidate_contacts`/`candidate_availability`), CRUD endpoints for `/references`, `/projects`, `/contacts/{id}`, `/documents/{id}/download` & `/primary`, chunked video upload (`1 MB` stream), dynamic `/api/candidates/me/completion`, and unit/isolation tests.
- **SJA-004C3 (Frontend):** Build `ProfilePage.tsx` with Profile Header (display name, completion bar, photo, autosave pill) + 9-section left sidebar + 9 section editors reading/writing the exact same `/api/candidates/me/*` records as `OnboardingPage.tsx` (keeping `ProfileResumesPage.tsx` as legacy/engine settings).
- **SJA-004D Dependency:** `ProfilePage.tsx` will expose stable record IDs (`record_id`, `contact_id`, `project_id`, `reference_id`) and `version`/`updated_at` fields ready for `800 ms` debounced autosave.
