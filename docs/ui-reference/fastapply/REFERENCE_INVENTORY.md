# FastApply UI/UX Reference Inventory (Verified via Browser)

- **Source folder:** `https://drive.google.com/drive/folders/1TAEaksgp47lpxHuLcuAd_juYObCmZgBv?usp=sharing`
- **Folder name:** `onboarding` (no subfolders)
- **Total files found & inspected:** **11 `.webp` images** (**9 unique Profile screens** + 2 duplicate captures)
- **Unreadable files:** None (`0`)
- **Sample-data rule:** All prefilled candidate values seen in screenshots are treated strictly as visual examples — **never** used as default candidate data.

## Shared Page Shell Observed Across All 11 Images
- **Left Sidebar (`PROFILE SECTIONS`)** with green checkmarks / percentage completion rings:
  1. `Personal Information` — *Name, contact, and address*
  2. `Profile Info` — *Skills, certifications, projects...*
  3. `Education` — *Degrees and certifications*
  4. `Experience` — *Work history and roles*
  5. `References` — *Professional and personal...*
  6. `Documents` — *Resume, video and cover...*
  7. `Work Preferences` — *Salary, visa, notice period*
  8. `Links & Social Media` — *LinkedIn, portfolio, and more*
  9. `Demographics` — *EEO and screening answers*
- **Profile Header & Bar:** Profile name + `Rename`, `Clone Profile`, `+ New Profile`, `ACTIVE PROFILE` selector, `Profile Completion` progress bar, and top-right autosave pill (`All changes saved`).
- **SJA Architecture Note:** Smart Job Autopilot keeps **ONE Candidate → ONE Unified Profile** (do not confuse candidate identity with future job-target configurations).

## Screenshot Inventory (Oldest → Newest)

| # | Filename | Section | Notes |
| --- | --- | --- | --- |
| 1 | `ChatGPT Image Dec 20, 2026, 07_29_29 PM.webp` | **1. Personal Information** | Photo + opt-in checkbox (`Send this photo with my applications`), 2-col grid (Name, Email, Phone CC+Number, Country, State/Region, City, Street, ZIP, Timezone), repeatable `LANGUAGES` rows + proficiency select + `Add`. |
| 2 | `ChatGPT Image Dec 20, 2026, 07_29_49 PM.webp` | **2. Profile Info** | `PROFESSIONAL HEADLINE`, `ABOUT YOU` textarea (`3,000` char counter), `YEARS OF EXPERIENCE`, `SKILLS` chip/comma-paste input, `CERTIFICATIONS` chip/comma-paste input, repeatable `PROJECTS` cards (`PROJECT NAME`, `DESCRIPTION`, `PROJECT URL (OPTIONAL)`). |
| 3 | `ChatGPT Image Dec 20, 2026, 07_29_57 PM.webp` | **3. Education** | Repeatable `EDUCATION #1` card with Up/Down reorder & Trash icons: `SCHOOL`, `DEGREE` (select), `MAJOR`, `GPA`, `START DATE` (Month+Year), `END DATE` (Month+Year), `LOCATION`. `+ Add Education`. |
| 4 | `ChatGPT Image Dec 20, 2026, 07_30_06 PM.webp` | **4. Experience** | Repeatable `EXPERIENCE #1..#5` cards with Up/Down reorder & Trash icons: `JOB TITLE`, `COMPANY`, `LOCATION`, `START DATE` (Month+Year), `END DATE` (Month+Year), `DESCRIPTION`. `+ Add Experience`. |
| 5 | `ChatGPT Image Dec 20, 2026, 07_30_24 PM.webp` | **5. References** | Empty state (`No references yet`), help text (`A name is required for each reference; the other fields are optional`), `+ Add Reference`. |
| 6 | `ChatGPT Image Dec 20, 2026, 07_30_33 PM.webp` | **6. Documents** | `RESUMES` (Primary badge, View/Download/Delete, dropzone `DOC, DOCX, PDF max 10 MB`), `SHOWCASE VIDEO` (`MP4, MOV, WEBM up to 120s max 500 MB`), `Send cover letter` toggle, `COVER LETTER TEMPLATE` textarea (`5,000` char counter). |
| 7 | `ChatGPT Image Dec 20, 2026, 07_30_44 PM.webp` | **6. Documents** *(duplicate)* | Identical capture of #6. |
| 8 | `ChatGPT Image Dec 20, 2026, 07_30_50 PM.webp` | **7. Work Preferences** | Expected/Current Annual Salary + Currency + `open to negotiation` checkbox, `CITIZENSHIP(S)` chips, `WORK AUTHORIZATION BY COUNTRY` rows (Country + Basis + Remove + `+ Add a country` + `I have no work authorization in any country`), 8 dropdowns (`SECURITY CLEARANCE`, `NOTICE PERIOD`, `WORK ARRANGEMENT PREFERENCE`, `WILLING TO RELOCATE`, `WILLING TO TRAVEL`, `DRIVER'S LICENCE`, `BACKGROUND CHECK CONSENT`, `DRUG TEST CONSENT`). |
| 9 | `ChatGPT Image Dec 20, 2026, 07_30_57 PM.webp` | **8. Links & Social Media** | `LINKEDIN PROFILE`, `GITHUB PROFILE`, `TWITTER / X PROFILE`, `PORTFOLIO WEBSITE`, repeatable `ADDITIONAL LINKS` (`Link name`, `URL`, `Add`). |
| 10 | `ChatGPT Image Dec 20, 2026, 07_31_09 PM.webp` | **8. Links & Social Media** *(duplicate)* | Identical capture of #9. |
| 11 | `ChatGPT Image Dec 20, 2026, 07_31_16 PM.webp` | **9. Demographics** | Privacy banner (`Use my answers` \| `I'd rather not share` + `Withdraw and clear my answers`), `DATE OF BIRTH`, Gender & sexuality (`GENDER`, `GENDER IDENTITY` Yes/No/Prefer not to say, `SEXUAL ORIENTATION`, `PRONOUNS`), Background (`MARITAL STATUS`, `ETHNICITY`, `RACE`, `RELIGION OR BELIEF`, `DISABILITY STATUS`, `VETERAN STATUS`, `CRIMINAL RECORD`). |

## Missing Reference Screens (Not Present in Folder)
- Public landing page & 7-day free trial activation screen
- Chrome extension installation / connection screen
