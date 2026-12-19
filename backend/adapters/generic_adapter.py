from typing import Any, Dict, List
from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion


class GenericAdapter(BasePlatformAdapter):
    platform_name = "generic"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        return 0.1

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        return {
            "company": "Company Portal",
            "job_title": await page.title(),
            "job_description": (await page.locator("body").inner_text())[:4500],
        }

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        """
        Walk visible DOM + open shadow roots + same-origin frames, stamp visible fillable controls
        with data-sja-uid='f1..fN', skip hidden/zero-size/honeypot fields, and extract clean labels
        and composite phone attributes.
        """
        raw_items = await page.evaluate("""() => {
            function walkAll(root, fn, visited = new Set()) {
                if (!root || visited.has(root)) return;
                visited.add(root);
                for (const el of root.querySelectorAll('*')) {
                    fn(el);
                    if (el.shadowRoot) walkAll(el.shadowRoot, fn, visited);
                }
            }
            function isVis(el) {
                if (!el || !el.getBoundingClientRect) return false;
                const st = getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                const r = el.getBoundingClientRect();
                if (r.width <= 0 || r.height <= 0) return false;
                let cur = el.parentElement;
                let hops = 0;
                while (cur && hops < 12) {
                    const pst = getComputedStyle(cur);
                    if (pst.display === 'none' || pst.visibility === 'hidden' || parseFloat(pst.opacity || '1') === 0) return false;
                    cur = cur.parentElement;
                    hops++;
                }
                return true;
            }
            function findLabelByHtmlFor(el) {
                if (!el.id) return null;
                const targetId = String(el.id);
                const root = el.getRootNode ? el.getRootNode() : document;
                for (const lbl of root.querySelectorAll('label')) {
                    if (lbl.htmlFor === targetId) return lbl;
                }
                for (const lbl of document.querySelectorAll('label')) {
                    if (lbl.htmlFor === targetId) return lbl;
                }
                return null;
            }
            function cleanText(t) {
                return (t || '').replace(/\\s+/g, ' ').trim();
            }
            function isOpaqueToken(s) {
                const t = cleanText(s);
                if (!t) return true;
                if (/^(?:ca|q|field|input|ctrl|auto)[_-]?\\d+$/i.test(t)) return true;
                if (!/\\s/.test(t) && t.length >= 14 && /[a-z]/i.test(t) && /\\d/.test(t)) return true;
                if (/^[a-f0-9-]{16,}$/i.test(t)) return true;
                return false;
            }
            function extractLabel(el) {
                const idLow = (el.id || '').toLowerCase();
                const ariaLow = (el.getAttribute('aria-label') || '').toLowerCase();
                if (
                    idLow.includes('country-codes') ||
                    idLow.includes('country_code') ||
                    el.closest('.phone-row__prefix') ||
                    el.classList.contains('iti__selected-country') ||
                    el.classList.contains('iti__selected-flag') ||
                    (ariaLow.includes('country') && (ariaLow.includes('code') || Boolean(el.closest('.iti, [class*="phone"]'))))
                ) {
                    return 'Country code';
                }
                const rawPlaceholder = cleanText(el.getAttribute('placeholder') || '');
                const aria = cleanText(el.getAttribute('aria-label') || '');
                if (/^(month|day|year)$/i.test(rawPlaceholder)) return rawPlaceholder;
                if (/^(month|day|year)$/i.test(aria)) return aria;
                const forLbl = findLabelByHtmlFor(el);
                if (forLbl && cleanText(forLbl.innerText)) return cleanText(forLbl.innerText);
                const labelledBy = cleanText(el.getAttribute('aria-labelledby') || '');
                if (labelledBy) {
                    const parts = labelledBy.split(/\\s+/).map(id => {
                        const ref = document.getElementById(id);
                        return ref ? cleanText(ref.innerText) : '';
                    }).filter(Boolean);
                    if (parts.length) {
                        const lastPart = parts[parts.length - 1];
                        if (/^(month|day|year)$/i.test(lastPart)) return lastPart;
                        return parts.join(' ');
                    }
                }
                const wrapLbl = el.closest('label');
                if (wrapLbl && cleanText(wrapLbl.innerText)) return cleanText(wrapLbl.innerText);
                if (aria && !isOpaqueToken(aria)) return aria;
                const cxWrap = el.closest('.cx-select-container')?.parentElement;
                if (cxWrap) {
                    const cxLbl = cxWrap.querySelector('label, .input-row__label, span');
                    const cxTxt = cleanText(cxLbl ? cxLbl.innerText : cxWrap.innerText);
                    if (cxTxt && cxTxt.length <= 40) return cxTxt;
                }
                const row = el.closest('fieldset, .q-block, .input-row, .form-group, .field-wrapper, .oj-form-control, .question-container, [class*="field"], [class*="question"]');
                if (row && row.querySelectorAll('input, textarea, select').length <= 1) {
                    for (const rowLbl of row.querySelectorAll('label, .input-row__label, legend, h3, h4, h5, p, [class*="label"], [class*="question"]')) {
                        if (rowLbl.contains(el)) continue;
                        const t = cleanText(rowLbl.innerText);
                        if (t && !/^\\*?\\s*\\d+\\s+characters?\\s+left/i.test(t) && !isOpaqueToken(t)) {
                            return t;
                        }
                    }
                }
                if (rawPlaceholder && !isOpaqueToken(rawPlaceholder)) return rawPlaceholder;
                // Fallback for hashed CSS / React ATS forms (e.g. Ashby / Aviato) where wrapper divs lack 'field'/'question' classes
                let anc = el.parentElement;
                for (let depth = 0; depth < 4 && anc && anc !== document.body; depth++) {
                    const ctrls = anc.querySelectorAll('input:not([type="hidden"]), textarea, select');
                    if (ctrls.length > 1) break;
                    for (const cand of anc.querySelectorAll('label, legend, h3, h4, h5, p, span, div')) {
                        if (cand.contains(el) || el.contains(cand)) continue;
                        if (cand.children.length > 2) continue;
                        const t = cleanText(cand.innerText);
                        if (
                            t &&
                            t.length >= 2 &&
                            !/^\\*?\\s*\\d+\\s+characters?\\s+left/i.test(t) &&
                            !/^up to \\d+\\s*mb/i.test(t) &&
                            !/^choose file/i.test(t) &&
                            !isOpaqueToken(t)
                        ) {
                            return t;
                        }
                    }
                    anc = anc.parentElement;
                }
                const cleanName = isOpaqueToken(el.name || '') ? '' : cleanText(el.name || '');
                return cleanName;
            }
            function extractNearbyContext(el) {
                const container = el.closest('fieldset, .q-block, .input-row, .form-group, .field-wrapper, .oj-form-control, .question-container');
                if (!container) return '';
                const head = container.querySelector('legend, h3, h4, .section-title, .group-label, p');
                const txt = cleanText(head ? head.innerText : '');
                return txt ? txt.slice(0, 180) : '';
            }
            function findHost(el) {
                const r = el.getRootNode ? el.getRootNode() : null;
                if (r && r.host && r.host.tagName && r.host.tagName.includes('-')) return r.host;
                let c = el.parentElement;
                let h = 0;
                while (c && h < 4) {
                    if (c.tagName && c.tagName.includes('-')) return c;
                    c = c.parentElement;
                    h++;
                }
                return null;
            }

            document.querySelectorAll('[data-sja-uid]').forEach(n => n.removeAttribute('data-sja-uid'));
            document.querySelectorAll('[data-autopilot-container-qid]').forEach(n => n.removeAttribute('data-autopilot-container-qid'));
            const controls = [];
            walkAll(document, (el) => {
                if (el.matches("input, textarea, select, [role='radio'], [contenteditable='true'], [role='combobox'], button[aria-haspopup='listbox'], .iti__selected-country, .iti__selected-flag")) {
                    // Avoid duplicate control if a button/div wraps an already-matched input[role='combobox']
                    if (!el.matches("input, textarea, select") && el.querySelector("input[role='combobox'], select")) return;
                    controls.push(el);
                }
            });

            const out = [];
            const seenRadioGroups = new Set();
            let n = 0;
            for (const el of controls) {
                const rawType = (el.type || '').toLowerCase();
                const tag = el.tagName.toLowerCase();
                const isRadio = rawType === 'radio' || el.getAttribute('role') === 'radio';
                const isDropdownButton = (
                    el.getAttribute('aria-haspopup') === 'listbox' ||
                    el.getAttribute('role') === 'combobox' ||
                    el.classList.contains('iti__selected-country') ||
                    el.classList.contains('iti__selected-flag')
                );
                if (rawType === 'hidden' || rawType === 'submit' || rawType === 'reset' || rawType === 'file' || (rawType === 'button' && !isDropdownButton)) continue;
                const idLow = (el.id || '').toLowerCase();
                const nameLow = (el.name || '').toLowerCase();
                if (idLow.includes('honey-pot') || nameLow.includes('honey-pot') || nameLow === 'honeypot') continue;

                if (isRadio) {
                    const groupContainer = el.closest("[role='radiogroup'], fieldset, .q-block, .form-group, .field-wrapper, .styles--3aPac") || el.parentElement?.parentElement || el.parentElement;
                    const groupKey = el.name ? `name:${el.name}` : groupContainer;
                    if (seenRadioGroups.has(groupKey)) continue;
                    seenRadioGroups.add(groupKey);

                    const groupRadios = groupContainer
                        ? Array.from(groupContainer.querySelectorAll("input[type='radio'], [role='radio']"))
                        : [el];
                    const opts = [];
                    let groupReq = false;
                    let selectedVal = '';
                    for (const rEl of groupRadios) {
                        const rLbl = findLabelByHtmlFor(rEl) || rEl.closest('label');
                        const oTxt = cleanText(rLbl ? rLbl.innerText : (rEl.getAttribute('aria-label') || rEl.innerText || rEl.value || ''));
                        if (oTxt && !opts.includes(oTxt)) opts.push(oTxt);
                        if (rEl.required || rEl.getAttribute('aria-required') === 'true') groupReq = true;
                        if (rEl.checked || rEl.getAttribute('aria-checked') === 'true') selectedVal = oTxt || rEl.value || '';
                    }

                    let qText = '';
                    if (groupContainer) {
                        qText = cleanText(groupContainer.getAttribute('aria-label') || '');
                        if (!qText) {
                            const headCandidates = groupContainer.querySelectorAll('legend, h3, h4, p, label, span, div');
                            for (const hc of headCandidates) {
                                if (hc.querySelector("input[type='radio'], [role='radio']")) continue;
                                if (hc.closest('label')?.querySelector("input[type='radio']")) continue;
                                const t = cleanText(hc.innerText || '');
                                if (t && !opts.includes(t) && t.length >= 3) {
                                    qText = t;
                                    break;
                                }
                            }
                        }
                    }
                    if (!qText) qText = extractLabel(el);

                    const uid = `f${++n}`;
                    const qid = el.name || `radio_${uid}`;
                    el.setAttribute('data-sja-uid', uid);
                    if (groupContainer) groupContainer.setAttribute('data-autopilot-container-qid', qid);

                    out.push({
                        uid,
                        question_id: qid,
                        question_text: qText,
                        field_label: qText,
                        placeholder: '',
                        nearby_context: '',
                        constraints: {},
                        field_type: 'radio',
                        available_options: opts,
                        required: groupReq || qText.includes('*'),
                        current_value: selectedVal,
                        selector_metadata: {
                            uid,
                            id: el.id || '',
                            name: el.name || '',
                            autocomplete: '',
                            readonly: false,
                            disabled: Boolean(el.disabled),
                            is_combobox: false,
                            host_tag: '',
                            constraints: {},
                        },
                    });
                    continue;
                }

                if (rawType === 'checkbox') {
                    // Checkboxes/radios handled by visible check or label check
                    if (!isVis(el)) {
                        const lbl = findLabelByHtmlFor(el) || el.closest('label');
                        if (!lbl || !isVis(lbl)) continue;
                    }
                } else if (!isVis(el)) {
                    continue;
                }
                if (el.getAttribute('aria-hidden') === 'true' && rawType !== 'radio' && rawType !== 'checkbox') continue;

                const uid = `f${++n}`;
                el.setAttribute('data-sja-uid', uid);
                const host = findHost(el);
                if (host) host.setAttribute('data-sja-host-uid', uid);

                const lbl = extractLabel(el);
                const forLbl = findLabelByHtmlFor(el);
                const row = el.closest('.input-row, .form-group, .field-wrapper, .oj-form-control');
                const rowInputCount = row ? row.querySelectorAll("input:not([type='hidden']):not([type='button']), select, textarea").length : 1;
                const ownRowLbl = row && rowInputCount <= 1 ? row.querySelector('.input-row__label--required, .required') : null;
                const req = Boolean(
                    el.required ||
                    el.getAttribute('aria-required') === 'true' ||
                    lbl.includes('*') ||
                    (forLbl && forLbl.classList?.contains('input-row__label--required')) ||
                    ownRowLbl
                );
                const isCombobox = Boolean(
                    el.getAttribute('role') === 'combobox' ||
                    el.classList.contains('cx-select-input') ||
                    idLow.includes('country-codes') ||
                    el.closest('.input-row--has-picker')
                );
                let opts = [];
                if (tag === 'select') {
                    opts = Array.from(el.options).map(o => cleanText(o.text)).filter(t => t && !/^select/i.test(t));
                }
                const rawSelText = tag === 'select' ? cleanText(el.options[el.selectedIndex]?.text || '') : '';
                let curVal = '';
                if (tag === 'select') {
                    curVal = (!el.value || /^[-–\\s]*(select|choose|please select)/i.test(rawSelText)) ? '' : rawSelText;
                } else if (rawType === 'checkbox') {
                    curVal = (el.checked || el.getAttribute('aria-checked') === 'true') ? 'Yes' : '';
                } else if (tag === 'button' || (tag !== 'input' && tag !== 'textarea')) {
                    curVal = cleanText(el.innerText || el.getAttribute('title') || el.getAttribute('aria-label') || '');
                } else {
                    curVal = cleanText(el.value || '');
                    if (!curVal && isCombobox) {
                        const shell = el.closest('.select__control, .select-shell, .phone-row__prefix, .iti, [data-testid*="country"]');
                        const sv = shell ? shell.querySelector('.select__single-value, [class*="singleValue"], .iti__selected-dial-code') : null;
                        if (sv) curVal = cleanText(sv.innerText || '');
                    }
                }
                const ariaRole = (el.getAttribute('role') || '').toLowerCase();
                const isAriaCombobox = ariaRole === 'combobox' || (el.getAttribute('aria-haspopup') || '').toLowerCase() === 'listbox';
                const normType = tag === 'select' ? 'select' : ((isAriaCombobox || isCombobox) ? 'combobox' : (tag === 'textarea' ? 'textarea' : (rawType === 'checkbox' ? 'checkbox' : (rawType === 'radio' ? 'radio' : (rawType === 'number' ? 'number' : (rawType === 'date' ? 'date' : (rawType === 'tel' ? 'tel' : (rawType === 'email' ? 'email' : 'text'))))))));
                const placeholder = cleanText(el.getAttribute('placeholder') || '');
                const nearbyCtx = extractNearbyContext(el);
                const constraints = {};
                if (el.getAttribute('min') !== null) constraints.min = el.getAttribute('min');
                if (el.getAttribute('max') !== null) constraints.max = el.getAttribute('max');
                if (el.getAttribute('pattern')) constraints.pattern = el.getAttribute('pattern');
                if (el.maxLength && el.maxLength > 0 && el.maxLength < 100000) constraints.max_chars = el.maxLength;

                out.push({
                    uid,
                    question_id: el.id || el.name || uid,
                    question_text: lbl,
                    field_label: lbl,
                    placeholder,
                    nearby_context: nearbyCtx,
                    constraints,
                    field_type: normType,
                    available_options: opts,
                    required: req,
                    current_value: curVal,
                    selector_metadata: {
                        uid,
                        id: el.id || '',
                        name: el.name || '',
                        autocomplete: el.getAttribute('autocomplete') || '',
                        readonly: Boolean(el.readOnly),
                        disabled: Boolean(el.disabled),
                        is_combobox: isCombobox,
                        host_tag: host ? host.tagName.toLowerCase() : '',
                        constraints,
                    },
                });
            }
            return out;
        }""")

        fields: List[Dict[str, Any]] = []
        for item in raw_items:
            uid = item["uid"]
            loc = page.locator(f"[data-sja-uid='{uid}']").first
            fields.append({**item, "locator": loc})
        return fields

    async def extract_sections_and_records(self, page: Any) -> Dict[str, Any]:
        """
        Discover semantic form sections, repeating experience/education cards,
        Add/Remove record buttons, and CAPTCHA indicators dynamically from the live DOM.
        """
        fields = await self.extract_form_fields(page)
        fields_by_uid = {f["uid"]: f for f in fields if f.get("uid")}

        dom_structure = await page.evaluate("""() => {
            function cleanText(t) { return (t || '').replace(/\\s+/g, ' ').trim(); }
            function classifySection(heading) {
                const h = (heading || '').toLowerCase();
                if (/experience|employment|work history/.test(h)) return 'employment_history';
                if (/education|academic|degree|qualification/.test(h)) return 'education_details';
                if (/certif|credential|license/.test(h)) return 'certifications';
                if (/skill|competenc|technolog/.test(h)) return 'skills';
                if (/salary|compensation|ctc|pay/.test(h)) return 'compensation';
                if (/availab|notice|joining/.test(h)) return 'availability';
                if (/contact|phone|address|location/.test(h)) return 'contact_information';
                if (/personal|basic|identity|profile/.test(h)) return 'personal_information';
                if (/document|resume|cv|upload|verification/.test(h)) return 'additional_documents';
                if (/privacy|consent|declaration|terms/.test(h)) return 'privacy_and_consent';
                return 'general';
            }

            const sectionEls = Array.from(document.querySelectorAll('section, [role="region"], .form-section, .section-card'));
            const sections = [];
            const assignedUids = new Set();

            sectionEls.forEach((sec, sIdx) => {
                const headEl = sec.querySelector('h1, h2, h3, h4, legend, .section-title, .section-heading');
                const heading = cleanText(headEl ? headEl.innerText : (sec.getAttribute('aria-label') || ''));
                const semType = classifySection(heading);
                const secId = sec.id || sec.getAttribute('data-section-id') || `sec_${sIdx + 1}`;

                const cardEls = Array.from(sec.querySelectorAll('[data-record-id], .experience-card, .employment-card, .education-card, .record-card, fieldset.card'));
                const records = [];
                if (cardEls.length > 0) {
                    cardEls.forEach((card, rIdx) => {
                        const recId = card.getAttribute('data-record-id') || card.id || `${secId}_rec_${rIdx + 1}`;
                        const uids = Array.from(card.querySelectorAll('[data-sja-uid]')).map(n => n.getAttribute('data-sja-uid')).filter(Boolean);
                        uids.forEach(u => assignedUids.add(u));
                        records.push({ record_id: recId, uids });
                    });
                } else {
                    const uids = Array.from(sec.querySelectorAll('[data-sja-uid]')).map(n => n.getAttribute('data-sja-uid')).filter(Boolean);
                    if (uids.length > 0) {
                        uids.forEach(u => assignedUids.add(u));
                        records.push({ record_id: `${secId}_rec_1`, uids });
                    }
                }

                const actionButtons = Array.from(sec.querySelectorAll('button, a[role="button"]')).map(b => {
                    const txt = cleanText(b.innerText || b.getAttribute('aria-label') || '');
                    let kind = '';
                    if (/add\\s+(experience|employment)/i.test(txt)) kind = 'add_experience';
                    else if (/add\\s+education/i.test(txt)) kind = 'add_education';
                    else if (/remove|delete/i.test(txt)) kind = 'remove_record';
                    return kind ? { kind, text: txt } : null;
                }).filter(Boolean);

                if (records.length > 0 || actionButtons.length > 0) {
                    sections.push({
                        section_id: secId,
                        heading,
                        semantic_type: semType,
                        records,
                        action_buttons: actionButtons,
                    });
                }
            });

            const ungroupedUids = Array.from(document.querySelectorAll('[data-sja-uid]'))
                .map(n => n.getAttribute('data-sja-uid'))
                .filter(u => u && !assignedUids.has(u));
            if (ungroupedUids.length > 0) {
                sections.push({
                    section_id: 'sec_ungrouped',
                    heading: 'General',
                    semantic_type: 'general',
                    records: [{ record_id: 'sec_ungrouped_rec_1', uids: ungroupedUids }],
                    action_buttons: [],
                });
            }

            const captchaEl = document.querySelector('[class*="captcha"], [id*="captcha"], iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"]');
            return { sections, captcha_detected: Boolean(captchaEl) };
        }""")

        hydrated_sections = []
        for sec in dom_structure.get("sections", []):
            hydrated_records = []
            for rec in sec.get("records", []):
                rec_fields = [
                    {
                        "field_id": fields_by_uid[u]["question_id"],
                        "uid": u,
                        "label": fields_by_uid[u]["field_label"],
                        "control_type": fields_by_uid[u]["field_type"],
                        "current_value": fields_by_uid[u]["current_value"],
                        "required": fields_by_uid[u]["required"],
                        "available_options": fields_by_uid[u].get("available_options", []),
                    }
                    for u in rec.get("uids", [])
                    if u in fields_by_uid
                ]
                if rec_fields:
                    hydrated_records.append({"record_id": rec["record_id"], "fields": rec_fields})
            hydrated_sections.append({
                "section_id": sec["section_id"],
                "heading": sec["heading"],
                "semantic_type": sec["semantic_type"],
                "records": hydrated_records,
                "action_buttons": sec.get("action_buttons", []),
            })

        return {
            "sections": hydrated_sections,
            "fields": fields,
            "captcha_detected": bool(dom_structure.get("captcha_detected")),
        }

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
                placeholder=f.get("placeholder", ""),
                nearby_context=f.get("nearby_context", ""),
                constraints=f.get("constraints", {}),
                field_type=f["field_type"],
                available_options=f.get("available_options", []),
                required=f.get("required", False),
                current_value=f.get("current_value", ""),
                selector_metadata=f.get("selector_metadata", {}),
                target=f.get("selector_metadata", {}),
            )
            for f in raw_fields
        ]
