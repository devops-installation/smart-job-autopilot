# Field Discovery Report

`GenericAdapter.extract_form_fields()` (`backend/adapters/generic_adapter.py`) walks visible DOM, open shadow roots, and same-origin frames, stamping each control with a run-scoped `data-sja-uid="f1..fN"` and extracting:
- `uid`, `question_id` (`el.id || el.name || uid`), `question_text` / `field_label`, `placeholder`, `nearby_context`, `constraints` (`min`, `max`, `pattern`, `max_chars`), `field_type` (`text`, `number`, `email`, `tel`, `textarea`, `select`, `combobox`, `radio`, `checkbox`, `date`), `available_options`, `required`, `current_value`, and `selector_metadata`.
- Radio groups preserve both the group-level question (`aria-label` / `<legend>` / container heading) and the full `available_options` list without confusing an option label (`Yes`/`No`) for the question.
