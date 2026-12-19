"""LinkedIn Easy Apply adapter: modal inspection, state machine, validation, and safe execution."""

from __future__ import annotations

import re
from typing import Any, Dict, List

from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion

LINKEDIN_WORKFLOW_STATES = (
    "JOB_SEARCH",
    "JOB_DISCOVERY",
    "JOB_RELEVANCE_CHECK",
    "DUPLICATE_CHECK",
    "EASY_APPLY_CHECK",
    "OPEN_EASY_APPLY",
    "INSPECT_CURRENT_MODAL_PAGE",
    "EXTRACT_FIELDS_AND_QUESTIONS",
    "CLASSIFY_FIELDS",
    "RESOLVE_CANDIDATE_FACTS",
    "FORMAT_AND_VALIDATE_ANSWERS",
    "FILL_AND_VERIFY_FIELDS",
    "HANDLE_VALIDATION_ERRORS",
    "CLICK_NEXT_OR_REVIEW",
    "INSPECT_NEXT_PAGE",
    "FINAL_REVIEW",
    "WAIT_FOR_APPROVED_SUBMISSION",
    "RECORD_APPLICATION_STATUS",
)


class LinkedInAdapter(BasePlatformAdapter):
    platform_name = "linkedin"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        d = (dom_html or "").lower()
        if "linkedin.com" in u:
            return 0.99
        if "jobs-easy-apply-modal" in d or "artdeco-modal" in d or "easy apply" in d:
            return 0.90
        return 0.0

    @classmethod
    def detect_modal_state(cls, dom_text: str = "", button_labels: List[str] | None = None, errors: List[str] | None = None) -> str:
        btns = [b.strip().lower() for b in (button_labels or []) if b.strip()]
        errs = [e for e in (errors or []) if str(e).strip()]
        if errs:
            return "HANDLE_VALIDATION_ERRORS"
        if any("submit application" in b for b in btns):
            return "WAIT_FOR_APPROVED_SUBMISSION"
        if any("review" in b for b in btns):
            return "CLICK_NEXT_OR_REVIEW"
        if any(b in ("next", "continue") or "next" in b for b in btns):
            return "INSPECT_CURRENT_MODAL_PAGE"
        if "application sent" in (dom_text or "").lower() or "your application was sent" in (dom_text or "").lower():
            return "RECORD_APPLICATION_STATUS"
        return "INSPECT_CURRENT_MODAL_PAGE"

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        title = ""
        company = ""
        location = ""
        body = ""
        try:
            title = await page.title()
        except Exception:
            pass
        try:
            info = await page.evaluate(
                """() => {
                    const pick = (sels) => {
                        for (const s of sels) {
                            const el = document.querySelector(s);
                            if (el && (el.innerText || '').trim()) return el.innerText.replace(/\\s+/g, ' ').trim();
                        }
                        return '';
                    };
                    const jobTitle = pick([
                        '.job-details-jobs-unified-top-card__job-title',
                        '.jobs-unified-top-card__job-title',
                        'h1.t-24',
                        'h1',
                    ]);
                    const company = pick([
                        '.job-details-jobs-unified-top-card__company-name a',
                        '.job-details-jobs-unified-top-card__company-name',
                        '.jobs-unified-top-card__company-name a',
                        '.jobs-unified-top-card__company-name',
                    ]);
                    const location = pick([
                        '.job-details-jobs-unified-top-card__primary-description-container .tvm__text',
                        '.jobs-unified-top-card__bullet',
                        '[data-job-location]',
                    ]);
                    const body = (document.body ? document.body.innerText : '').slice(0, 4500);
                    return { jobTitle, company, location, body };
                }"""
            )
            title = info.get("jobTitle") or title
            company = info.get("company") or "LinkedIn Employer"
            location = info.get("location") or ""
            body = info.get("body") or ""
        except Exception:
            try:
                body = (await page.locator("body").inner_text())[:4500]
            except Exception:
                body = ""
        return {
            "company": company or "LinkedIn Employer",
            "job_title": title,
            "location": location,
            "job_description": body,
        }

    async def detect_validation_errors(self, page: Any) -> List[Dict[str, str]]:
        try:
            return await page.evaluate(
                """() => {
                    const out = [];
                    const root = document.querySelector('.jobs-easy-apply-modal, .artdeco-modal') || document;
                    for (const el of root.querySelectorAll('.artdeco-inline-feedback--error, [role="alert"], [aria-invalid="true"]')) {
                        const msg = (el.innerText || el.getAttribute('aria-errormessage') || 'Invalid input').replace(/\\s+/g, ' ').trim();
                        if (msg) out.push({ message: msg, tag: (el.tagName || '').toLowerCase() });
                    }
                    return out;
                }"""
            )
        except Exception:
            return []

    async def inspect_easy_apply_modal(self, page: Any) -> Dict[str, Any]:
        """Inspect current LinkedIn Easy Apply modal page, controls, constraints, options, and buttons."""
        raw_fields = await self.extract_form_fields(page)
        errors = await self.detect_validation_errors(page)
        buttons: List[str] = []
        page_label = ""
        try:
            meta = await page.evaluate(
                """() => {
                    const root = document.querySelector('.jobs-easy-apply-modal, .artdeco-modal') || document;
                    const btns = Array.from(root.querySelectorAll('button'))
                        .filter(b => b.offsetParent !== null)
                        .map(b => (b.innerText || b.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim())
                        .filter(Boolean);
                    const hdr = root.querySelector('h2, h3, .jobs-easy-apply-content h3, [data-test-modal-id] h2');
                    const prog = root.querySelector('.artdeco-completeness-meter-linear__progress-element, [aria-valuenow]');
                    return {
                        buttons: btns,
                        page_label: hdr ? (hdr.innerText || '').replace(/\\s+/g, ' ').trim() : '',
                        progress: prog ? (prog.getAttribute('aria-valuenow') || '') : '',
                    };
                }"""
            )
            buttons = meta.get("buttons") or []
            page_label = meta.get("page_label") or ""
        except Exception:
            pass
        state = self.detect_modal_state(page_label, buttons, [e["message"] for e in errors])
        return {
            "portal": "linkedin",
            "workflow_state": state,
            "page_label": page_label,
            "fields": raw_fields,
            "validation_errors": errors,
            "buttons": buttons,
            "has_submit_button": any("submit application" in b.lower() for b in buttons),
        }

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        """Extract all visible Easy Apply inputs, textareas, selects, radio groups, checkboxes, and constraints."""
        modal = page.locator(".jobs-easy-apply-modal, .artdeco-modal").first
        root = modal if await modal.count() > 0 else page
        snapshot = await root.evaluate(
            """(rootEl) => {
                const root = rootEl || document;
                const fields = [];
                let uidCounter = 0;

                const isVis = (el) => {
                    if (!el || !el.getBoundingClientRect) return false;
                    const st = getComputedStyle(el);
                    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                    const r = el.getBoundingClientRect();
                    return r.width > 0 && r.height > 0;
                };

                const clean = (s) => (s || '').replace(/\\s+/g, ' ').trim();

                const findLabel = (el) => {
                    if (el.id) {
                        const lbl = Array.from(root.querySelectorAll('label')).find(l => l.htmlFor === el.id);
                        if (lbl && clean(lbl.innerText)) return clean(lbl.innerText);
                    }
                    const aria = clean(el.getAttribute('aria-label'));
                    if (aria) return aria;
                    const wrap = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, .artdeco-text-input--container, .form-group, fieldset');
                    if (wrap) {
                        const l = wrap.querySelector('label, legend, .fb-dash-form-element__label, span[aria-hidden="true"]');
                        if (l && clean(l.innerText)) return clean(l.innerText);
                    }
                    return clean(el.getAttribute('placeholder'));
                };

                const findError = (el) => {
                    const wrap = el.closest('.fb-dash-form-element, .jobs-easy-apply-form-element, fieldset') || el.parentElement;
                    if (!wrap) return '';
                    const err = wrap.querySelector('.artdeco-inline-feedback--error, [role="alert"]');
                    return err ? clean(err.innerText) : '';
                };

                // 1. Radio groups inside fieldset / [role="radiogroup"]
                const handledRadios = new Set();
                for (const grp of root.querySelectorAll('fieldset, [role="radiogroup"]')) {
                    const radios = Array.from(grp.querySelectorAll('input[type="radio"]'));
                    if (!radios.length) continue;
                    radios.forEach(r => handledRadios.add(r));
                    const uid = 'li_radio_' + (++uidCounter);
                    grp.setAttribute('data-sja-uid', uid);
                    const legend = grp.querySelector('legend, .fb-dash-form-element__label, span[data-test-form-element-label]');
                    const qText = clean(legend ? legend.innerText : (grp.getAttribute('aria-label') || ''));
                    const opts = [];
                    let checkedVal = '';
                    radios.forEach((r, idx) => {
                        let oLbl = '';
                        if (r.id) {
                            const l = Array.from(grp.querySelectorAll('label')).find(x => x.htmlFor === r.id);
                            if (l) oLbl = clean(l.innerText);
                        }
                        if (!oLbl && r.closest('label')) oLbl = clean(r.closest('label').innerText);
                        if (!oLbl) oLbl = clean(r.value || ('Option ' + (idx + 1)));
                        opts.push(oLbl);
                        if (r.checked) checkedVal = oLbl;
                    });
                    const err = grp.querySelector('.artdeco-inline-feedback--error, [role="alert"]');
                    fields.push({
                        uid,
                        question_id: grp.id || uid,
                        question_text: qText,
                        field_label: qText,
                        field_type: 'radio',
                        tag_name: 'fieldset',
                        input_type: 'radio',
                        available_options: opts,
                        required: grp.getAttribute('aria-required') === 'true' || /\\*/.test(qText) || radios.some(r => r.required),
                        current_value: checkedVal,
                        validation_message: err ? clean(err.innerText) : '',
                        constraints: { required: radios.some(r => r.required) },
                    });
                }

                // 2. Inputs, textareas, selects, checkboxes
                for (const el of root.querySelectorAll('input, textarea, select')) {
                    const itype = (el.getAttribute('type') || el.tagName).toLowerCase();
                    if (itype === 'hidden' || itype === 'submit' || itype === 'button') continue;
                    if (itype === 'radio' && handledRadios.has(el)) continue;
                    if (!isVis(el) && itype !== 'checkbox') continue;

                    const uid = 'li_ctrl_' + (++uidCounter);
                    el.setAttribute('data-sja-uid', uid);
                    const tag = el.tagName.toLowerCase();
                    const qText = findLabel(el);
                    let ftype = tag === 'textarea' ? 'textarea' : (tag === 'select' ? 'select' : itype);
                    if (el.getAttribute('role') === 'combobox') ftype = 'combobox';

                    let opts = [];
                    let curVal = tag === 'select'
                        ? (el.selectedOptions && el.selectedOptions[0] ? clean(el.selectedOptions[0].text) : '')
                        : (itype === 'checkbox' ? (el.checked ? 'Yes' : '') : clean(el.value));
                    if (tag === 'select' && el.options) {
                        opts = Array.from(el.options).map(o => clean(o.text)).filter(Boolean);
                    }
                    const maxLenAttr = el.getAttribute('maxlength');
                    const maxLen = maxLenAttr ? parseInt(maxLenAttr, 10) : null;
                    fields.push({
                        uid,
                        question_id: el.id || el.name || uid,
                        question_text: qText,
                        field_label: qText,
                        field_type: ftype,
                        tag_name: tag,
                        input_type: itype,
                        available_options: opts,
                        required: el.required || el.getAttribute('aria-required') === 'true' || /\\*/.test(qText),
                        current_value: curVal,
                        placeholder: clean(el.getAttribute('placeholder')),
                        inputmode: clean(el.getAttribute('inputmode')),
                        max_length: Number.isFinite(maxLen) ? maxLen : null,
                        min: el.getAttribute('min'),
                        max: el.getAttribute('max'),
                        step: el.getAttribute('step'),
                        pattern: el.getAttribute('pattern'),
                        validation_message: findError(el),
                        constraints: {
                            required: Boolean(el.required || el.getAttribute('aria-required') === 'true'),
                            max_length: Number.isFinite(maxLen) ? maxLen : null,
                            min: el.getAttribute('min'),
                            max: el.getAttribute('max'),
                            pattern: el.getAttribute('pattern'),
                            inputmode: clean(el.getAttribute('inputmode')),
                        },
                    });
                }
                return fields;
            }"""
        )
        for item in snapshot:
            uid = item["uid"]
            item["locator"] = root.locator(f"[data-sja-uid='{uid}']").first
            if item.get("field_type") == "radio":
                item["container_locator"] = item["locator"]
                item["radio_name"] = item.get("radio_name") or item.get("question_id") or ""
            item["selector_metadata"] = {
                "uid": uid,
                "id": item.get("question_id", ""),
                "tag_name": item.get("tag_name", ""),
                "inputmode": item.get("inputmode", ""),
                "max_length": item.get("max_length"),
                "validation_message": item.get("validation_message", ""),
                "constraints": item.get("constraints", {}),
            }
        return snapshot

    def normalize_questions(self, raw_fields: List[Dict[str, Any]], job_details: Dict[str, str]) -> List[NormalizedQuestion]:
        return [
            NormalizedQuestion(
                platform=self.platform_name,
                company=job_details.get("company", ""),
                job_title=job_details.get("job_title", ""),
                job_description=job_details.get("job_description", ""),
                question_id=f["question_id"],
                question_text=f["question_text"],
                field_label=f["field_label"],
                field_type=f["field_type"],
                available_options=f.get("available_options", []),
                required=f.get("required", False),
                current_value=f.get("current_value", ""),
                selector_metadata={
                    **(f.get("selector_metadata") or {}),
                    "job_location": job_details.get("location", ""),
                    "placeholder": f.get("placeholder", ""),
                    "max_length": f.get("max_length"),
                    "inputmode": f.get("inputmode", ""),
                },
            )
            for f in raw_fields
        ]

    async def advance_or_review_modal(self, page: Any, *, allow_submit: bool = False) -> Dict[str, Any]:
        """Advance Easy Apply modal only if valid; NEVER auto-submit unless explicitly allowed."""
        errors = await self.detect_validation_errors(page)
        if errors:
            return {"advanced": False, "state": "HANDLE_VALIDATION_ERRORS", "errors": errors}
        modal = page.locator(".jobs-easy-apply-modal, .artdeco-modal").first
        root = modal if await modal.count() > 0 else page
        for label in ("Review", "Next", "Continue"):
            btn = root.locator(f"button:has-text('{label}'):visible").first
            if await btn.count() > 0:
                await btn.click(timeout=3000)
                return {"advanced": True, "clicked": label, "state": "INSPECT_NEXT_PAGE"}
        submit_btn = root.locator("button:has-text('Submit application'):visible").first
        if await submit_btn.count() > 0:
            return {
                "advanced": False,
                "clicked": "",
                "state": "WAIT_FOR_APPROVED_SUBMISSION",
                "submit_protected": not allow_submit,
            }
        return {"advanced": False, "state": "FINAL_REVIEW"}
