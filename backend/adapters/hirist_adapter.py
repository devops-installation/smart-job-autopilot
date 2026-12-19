import re
from typing import Any, Dict, List
from adapters.base_adapter import BasePlatformAdapter
from engine.models import NormalizedQuestion


class HiristAdapter(BasePlatformAdapter):
    platform_name = "hirist"

    @classmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        u = (url or "").lower()
        t = (title or "").lower()
        d = (dom_html or "").lower()
        if "hirist.com" in u or "hirist.tech" in u:
            return 0.98
        if "hirist" in t or ("before you submit your application" in d and "characters left" in d):
            return 0.88
        return 0.0

    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        title = await page.title()
        body = (await page.locator("body").inner_text())[:4500]
        company = "Hirist Employer"
        job_title = title
        location = ""

        m = re.search(r"You are Applying to:\s*(.+?)\s*-\s*(.+)", body)
        if m:
            company = m.group(1).strip()
            job_title = m.group(2).strip().splitlines()[0].strip()

        loc_m = re.search(r"\d+-\d+\s*Yrs\s*[•·]\s*([^\n•]+)", body)
        if loc_m:
            location = loc_m.group(1).strip()

        return {
            "company": company,
            "job_title": job_title,
            "job_description": body,
            "location": location,
        }

    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        fields: List[Dict[str, Any]] = []
        controls = page.locator(
            "input[type='text']:visible, input[type='number']:visible, textarea:visible, "
            "select:visible, input[type='radio'], input[type='checkbox'], [role='radio']"
        )
        total = await controls.count()
        radio_groups: Dict[str, Dict[str, Any]] = {}

        for i in range(total):
            el = controls.nth(i)
            meta = await el.evaluate("""(node) => {
                const isNoise = (t) => {
                    if (!t) return true;
                    const s = t.trim();
                    if (!s || s.length > 300) return true;
                    if (/^\\d+\\s*characters?\\s*left$/i.test(s)) return true;
                    if (/^write your answer here$/i.test(s)) return true;
                    if (/^all questions marked with/i.test(s)) return true;
                    return false;
                };
                const tag = node.tagName.toLowerCase();
                const role = node.getAttribute('role') || '';
                const type = role === 'radio' ? 'radio' : (tag === 'select' ? 'select' : (tag === 'textarea' ? 'textarea' : (node.type || 'text').toLowerCase()));

                if (type === 'radio' || type === 'checkbox') {
                    let opt = '';
                    if (node.id) {
                        const forLbl = document.querySelector('label[for="' + CSS.escape(node.id) + '"]');
                        if (forLbl) opt = (forLbl.innerText || '').trim();
                    }
                    if (!opt) opt = (node.closest('label')?.innerText || '').trim();
                    if (!opt && role === 'radio') opt = (node.innerText || node.getAttribute('aria-label') || '').trim();
                    if (!opt) opt = (node.parentElement?.innerText || node.value || '').trim();

                    const qContainer = node.closest('.single-answer-question-container, .question-container, [role="radiogroup"], fieldset');
                    let q = '';
                    if (qContainer) {
                        const qTxtEl = qContainer.querySelector('.question-text, legend');
                        if (qTxtEl && !isNoise(qTxtEl.innerText)) q = qTxtEl.innerText.trim();
                    }
                    if (!q) {
                        let cur = node.closest('.answer-options, ul, fieldset, [role="radiogroup"]') || node.parentElement?.parentElement;
                        for (let d = 0; d < 5 && cur; d++) {
                            let prev = cur.previousElementSibling;
                            while (prev) {
                                const txt = (prev.innerText || '').trim();
                                if (!isNoise(txt)) { q = txt; break; }
                                prev = prev.previousElementSibling;
                            }
                            if (q) break;
                            const firstTxt = (cur.querySelector('p, h3, h4, span, div')?.innerText || '').trim();
                            if (!isNoise(firstTxt) && firstTxt !== opt) { q = firstTxt; break; }
                            cur = cur.parentElement;
                        }
                    }
                    const gKey = node.name || qContainer?.id || q || 'default_group';
                    return { tag, type, q, opt, gKey, val: '', opts: [], containerId: qContainer?.id || '' };
                }

                let q = '';
                let cur = node;
                for (let d = 0; d < 5 && cur; d++) {
                    let prev = cur.previousElementSibling;
                    while (prev) {
                        const txt = (prev.innerText || '').trim();
                        if (!isNoise(txt)) { q = txt; break; }
                        prev = prev.previousElementSibling;
                    }
                    if (q) break;
                    const lbl = cur.querySelector('label, legend, h3, h4');
                    if (lbl && !isNoise((lbl.innerText || '').trim())) { q = lbl.innerText.trim(); break; }
                    cur = cur.parentElement;
                }
                const opts = tag === 'select'
                    ? Array.from(node.options).map(o => (o.text || '').trim()).filter(t => t && !/^select/i.test(t))
                    : [];
                return { tag, type, q, opt: '', gKey: '', val: (node.value || '').trim(), opts, containerId: '' };
            }""")

            ftype = meta["type"]
            if ftype in ("radio", "checkbox"):
                if not meta["opt"]:
                    continue
                g_key = meta["gKey"]
                if g_key not in radio_groups:
                    q_num_m = re.match(r"^\s*(\d+)\.", meta["q"] or "")
                    q_num = int(q_num_m.group(1)) if q_num_m else len(fields) + 1
                    qid = f"hirist_group_{len(fields)}"
                    # Stamp unique container attribute so select_radio_option stays strictly scoped
                    container_loc = None
                    try:
                        await el.evaluate("""(node, qidVal) => {
                            const c = node.closest('.single-answer-question-container, .question-container, [role="radiogroup"], fieldset, .answer-options, ul') || node.parentElement?.parentElement;
                            if (c) c.setAttribute('data-autopilot-container-qid', qidVal);
                        }""", qid)
                        c_loc = page.locator(f"[data-autopilot-container-qid='{qid}']").first
                        if await c_loc.count() > 0:
                            container_loc = c_loc
                    except Exception:
                        container_loc = None

                    grp = {
                        "question_id": qid,
                        "question_number": q_num,
                        "question_text": meta["q"],
                        "field_label": meta["q"],
                        "field_type": ftype,
                        "available_options": [],
                        "required": "*" in (meta["q"] or ""),
                        "current_value": "",
                        "locator": el,
                        "container_locator": container_loc,
                        "option_locators": {},
                        "selector_metadata": {"group": g_key, "tag": meta["tag"], "type": ftype},
                    }
                    radio_groups[g_key] = grp
                    fields.append(grp)
                radio_groups[g_key]["available_options"].append(meta["opt"])
                radio_groups[g_key]["option_locators"][meta["opt"]] = el
                continue

            q_text = meta["q"] or f"Question {len(fields) + 1}"
            q_num_m = re.match(r"^\s*(\d+)\.", q_text)
            q_num = int(q_num_m.group(1)) if q_num_m else len(fields) + 1
            qid = f"hirist_field_{len(fields)}"
            try:
                await el.evaluate("(n, idVal) => n.setAttribute('data-autopilot-qid', idVal)", qid)
            except Exception:
                pass
            fields.append({
                "question_id": qid,
                "question_number": q_num,
                "question_text": q_text,
                "field_label": q_text,
                "field_type": ftype,
                "available_options": meta["opts"],
                "required": "*" in q_text,
                "current_value": meta["val"],
                "locator": el,
                "selector_metadata": {"index": i, "tag": meta["tag"], "type": ftype},
            })

        return fields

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
                selector_metadata=f.get("selector_metadata", {}),
                question_number=f.get("question_number", idx + 1),
                request_id=f"REQ-{f.get('question_number', idx + 1):03d}",
                target={
                    "tag": f.get("selector_metadata", {}).get("tag", f["field_type"]),
                    "type": f["field_type"],
                    "field_id": f["question_id"],
                    "label": f["field_label"],
                },
            )
            for idx, f in enumerate(raw_fields)
        ]
