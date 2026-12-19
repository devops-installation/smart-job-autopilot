# Live Diagnosis Log (Section 7 + Real Debug Captures)

**Date:** 2026-12-15
**Live Oracle Target:** `https://fa-etvl-saasfaprod1.fa.ocs.oraclecloud.com/hcmUI/CandidateExperience/en/sites/CX_1/job/148036/apply/section/1` (`Personal Info - Guidewire ClaimCenter Developer - Zensar Careers`)
**Related Debug Captures:**
- `logs/debug/apply_timeout_naukri_20261215_115715_800635.json`
- `logs/debug/turn_decide_error_20261215_115407_545543.json`

---

## Section 7 Live Oracle Cloud Diagnosis (Questions 1–6)

### Q1. Control tags, parent hierarchy, Shadow DOM & iframes (`First Name`, `Last Name`, etc.)
- Page has `iframeCount: 1`, `shadowHosts: 0`, Knockout `data-bind` templates (`<name-form>` -> `<form-builder>` -> `div.input-row.input-row--text` -> `div.input-row__control-container` -> `<input>`), and React `cx-select` (`data-bind="react: { component: 'cx-select', ... }"`) on comboboxes (`title-12`, `country-codes-dropdownphoneNumber`, DOB fields).
- Exact DOM order on `/apply/section/1`:
  1. `lastName-10` (`autocomplete="family-name"`, `aria-required="true"`, **no `type` attribute** — `el.getAttribute("type") === null`, DOM `.type === "text"`).
  2. `firstName-11` (`autocomplete="given-name"`, `aria-required="true"`, **no `type` attribute**).
  3. `title-12` (`name="title"`, `type="text"`, React `cx-select`, optional).
  4. `middleNames-13` (`autocomplete="additional-name"`, **no `type` attribute**).
  5. `email-14` (`type="email"`, `readOnly: true`, prefilled `"shubham.phanse.engineer@gmail.com"`, `opacity: 0.62`, plus edit button).
  6. `country-codes-dropdownphoneNumber` (`name="phoneNumber"`, `type="text"`, React `cx-select`, prefilled `"+91"`) + `<input type="tel" class="input-row__control phone-row__input">` (`Phone Number`).
  7. Date of Birth (`month-dateOfBirth-4`, `day-dateOfBirth-4`, `year-dateOfBirth-4`).
- Root cause of swapped/missed names & broken phone country code:
  - `GenericAdapter.extract_form_fields()` used CSS selector `input[type='text']:visible, ...`, which **skipped `lastName-10`, `firstName-11`, and `middleNames-13` completely** because their HTML `type` attribute is omitted (`null`).
  - Meanwhile it extracted `title-12` (`name="title"`, matching SQLite job title instead of optional salutation) and `country-codes-dropdownphoneNumber` (`name="phoneNumber"`, overwriting `"+91"` with `"8087577789"`), and `dateOfBirth` x3.

### Q2. Fill Ladder Steps 1, 2, 3 behavior on live Oracle controls
- On `#firstName-11` (`input-row--text` Knockout binding):
  - **Step 1 (native setter + synthetic `input`/`change`/`blur`):** Set `el.value = "ShubhamStep1"`, but `aria-invalid` remained `"true"` immediately after dispatch (`immediate.ariaInvalid: "true"`), clearing to `"false"` only ~700ms later after async blur validation. Immediate verification or stricter frameworks reject this.
  - **Step 2 (`execCommand('insertText')` + blur) & Step 3 (Playwright `press_sequentially` + `Tab`):** Dispatched trusted events, transitioning parent row from `.input-row--invalid` to `.input-row--filled` and `aria-invalid="false"`.
- On `#title-12` (`cx-select` React combobox):
  - Step 1 set `.value = "Mr."`, but did **not** trigger `.input-row--filled` or commit an option from the dropdown (`div[role="option"]`: `Doctor`, `Mr.`, `Mrs.`, `Ms.`).

### Q3. `event.isTrusted` capture check
- Capture-phase listener attached to `#firstName-11` logged:
  - Step 1 (`setter + dispatchEvent`): `input/change/blur` had `isTrusted: false`.
  - Step 2 (`execCommand`) & Step 3 (Playwright typing + `Tab`): `keydown/input/keyup/change/blur` had `isTrusted: true`.

### Q4. Why `"Verified 7/7"` was reported while First Name & Last Name were empty (and why `content.js` showed 17)
- `GenericAdapter` only matched **7** inputs having explicit `[type='text'|'email'|'tel']`, completely omitting `lastName-10`, `firstName-11`, and `middleNames-13`.
- `BasePlatformAdapter.verify_single_field()` read `el.input_value()` immediately without settling (`400ms -> Tab -> 200ms`), without checking `aria-invalid`, and without scanning visible `<p class="input-row__validation">The First Name field is required.</p>` alerts.
- `content.js` (`buildPageSnapshot`) did not filter out zero-size hidden inputs (`w=0, h=0`), counting **17** fields (7 hidden Step 2/3 fields like `Notice Period`, `Upload Cover Letter`, `Link 1`, `Relocation Reason`, consent checkbox, `Full Name`, plus hidden `oda-work-summary-text-area|input`) instead of the **10** actually visible inputs.

### Q5. Which button was highlighted green
- Footer on step 1 of 3 contains `BACK` (`disabled: true`) and `NEXT` (`button apply-flow-pagination__button theme-color-1 focused-tooltip`, `disabled: false`).
- `popup.js` unconditionally reported `"Paused before Submit (highlighted green) for review."` even though `NEXT` (a `step` button, not a `final` Submit button) was highlighted and visible page validation errors (`"The Last Name field is required."`, `"The First Name field is required."`, `"The national identifier is required."`) were active.

### Q6. Why `[NAUKRI] Scope: page (40 field(s))` persisted on the Oracle tab
- `chrome-extension/popup.js` listens for `PAGE_SNAPSHOT_UPDATED` without checking whether `sender.tab.id` matches the currently active tab (`activeTab.id`), allowing background Naukri tabs (`40` job cards/fields) to overwrite `#snapSummary` while viewing Oracle, and `onActivated` did not clear stale text synchronously.

---

## Live Naukri & Oracle Chat/Overlay Capture Findings
1. **Naukri Drawer (`logs/debug/apply_timeout_naukri_20261215_115715_800635.json`):**
   - `<div id="_hpymm7dkxDrawer" class="chatbot_Drawer chatbot_right">` contains checkboxes as **hidden/styled `<input type="checkbox">` siblings paired with `<label for="...">`** (where `id` contains spaces and commas such as `"Thiruvananthapuram, Kerala"` and `"Pune, Maharashtra"`, breaking CSS `#id` selectors).
   - The `Save` button is a non-`<button>` element hierarchy: `<div id="sendMsg__hpymm7dkxInputBox" class="send disabled"><div class="sendMsg" tabindex="0">Save</div></div>`, where the `disabled` class lives on the **parent** `div.send`, and is removed once a checkbox is ticked via clicking the `<label>`.
2. **False Overlay on Oracle `/apply/email` (`logs/debug/turn_decide_error_20261215_115407_545543.json`):**
   - `findActiveOverlay()` matched a large non-drawer section / `position: absolute` map or job-preview section on Oracle `/apply/email` (capturing `"Ai Architect"` / `"SEE MORE JOBS"` / `"Zoom In"` / `"Zoom Out"`) instead of strictly accepting `[role=dialog]`, `[aria-modal=true]`, or `position:fixed` overlays that appeared **after** clicking Apply (via `MutationObserver`), and failed to prioritize the normal form path when labelled text inputs (`Email Address`) are present.
