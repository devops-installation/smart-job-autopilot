# Addendum Report — Complex Multi-Section Forms, Repeating Employment Cards & Education Data

## 1. Root-Cause Findings
1. **Missing Canonical Facts & Concepts (`gender`, `salary_currency`, `salary_bank_statements_available`, `form_16_available`):**
   - `profile_data.json` and `db.py` (`sync_candidate_facts_from_profile` `fact_specs`) did not include `gender`, `salary_currency`, `salary_bank_statements_available`, or `form_16_available`, and `question_matcher.py` lacked `CANONICAL_CONCEPTS` entries for them.
2. **Ambiguous Salary Prompt Guard Blocking Currency & Bank Statements:**
   - `_detect_ambiguous_prompt()` in `question_matcher.py` flagged `"Salary Currency *"` and `"Do you have salary bank statements available?"` as `"Ambiguous salary prompt"` before Stage 1/2 matching could run.
   - `"Current Annual Salary (INR) *"` was missing `"current annual salary"` in `last_drawn_ctc` `positive_phrases`.
3. **Flat Form Discovery Without Section / Repeating-Card Grouping:**
   - `GenericAdapter` only returned a flat list of fields without semantic section boundaries, repeating card `record_id` grouping, `Add Experience Details` / `Add Education Details` button detection, or CAPTCHA detection.
4. **No Chronological Employment Validation or Multi-Select Tag Handler:**
   - `db.py` lacked `employment_records` / `education_records` tables and chronological validation for overlapping, duplicate, or future employment dates (`> 2025-12-10`).
   - `BasePlatformAdapter` lacked a tokenized multi-select/tag-chip handler (`fill_multiselect_skills`).

## 2. Modified Files & Functions
- [backend/profile_data.json](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/profile_data.json): Added `gender: "Male"`, `salary_currency: "INR"`, `salary_bank_statements_available: "Yes"`, `form_16_available: "No"`, `education_start_date: "2011-06-15"`, `education_end_date: "2017-05-24"`, `education_location: "Karjat, Maharashtra, India"`.
- [backend/db.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/db.py): Added `employment_records` and `education_records` tables, `validate_employment_records()`, `upsert_employment_record()`, `list_employment_records()`, `upsert_education_record()`, `list_education_records()`, and synced the new facts in `sync_candidate_facts_from_profile()`.
- [backend/engine/question_matcher.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/engine/question_matcher.py): Added `gender`, `salary_currency`, `salary_bank_statements_available`, `form_16_available` concepts; added `"available to join"` phrases to `notice_period_days`; added `"current annual salary"` to `last_drawn_ctc`; updated `_detect_ambiguous_prompt()` and `current_location` negative keywords.
- [backend/adapters/generic_adapter.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/adapters/generic_adapter.py): Added `extract_sections_and_records(page)` for semantic section discovery, repeating card `record_id` grouping, `Add`/`Remove` button detection, and CAPTCHA detection.
- [backend/adapters/base_adapter.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/adapters/base_adapter.py): Added `fill_multiselect_skills()` for tokenized skill tag inputs.
- [backend/tests/test_complex_multisection_forms.py](file:///d:/shubham/AiDevopsAgent/extensioncrome/backend/tests/test_complex_multisection_forms.py): Added full regression suite covering all 16 addendum scenarios (`Ran 3 tests in 22.527s — OK`).
