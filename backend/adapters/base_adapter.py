import asyncio
import re
from abc import ABC, abstractmethod
from typing import Any, Dict, List
from db import get_portal_recipe, save_portal_recipe
from engine.models import AnswerDecision, NormalizedQuestion


def _norm_label(text: str) -> str:
    return " ".join((text or "").strip().lower().split())


class BasePlatformAdapter(ABC):
    platform_name: str = "generic"

    @classmethod
    @abstractmethod
    def detect_platform(cls, url: str = "", title: str = "", dom_html: str = "") -> float:
        """Return a confidence score 0.0-1.0 indicating how well this adapter matches the page."""

    @abstractmethod
    async def extract_job_details(self, page: Any) -> Dict[str, str]:
        """Return {'company': ..., 'job_title': ..., 'job_description': ..., 'location': ...}."""

    @abstractmethod
    async def extract_form_fields(self, page: Any) -> List[Dict[str, Any]]:
        """Return raw extracted field dicts from the active page."""

    @abstractmethod
    def normalize_questions(
        self, raw_fields: List[Dict[str, Any]], job_details: Dict[str, str]
    ) -> List[NormalizedQuestion]:
        """Convert raw platform fields into NormalizedQuestion objects."""

    async def resolve_verified_locator(self, page: Any, dec: AnswerDecision, raw: Dict[str, Any]):
        """
        Verify the target locator uniquely matches uid / question_id / target;
        always prefers fresh re-query by data-sja-uid when stamped.
        """
        uid = raw.get("uid") or (dec.target or {}).get("uid")
        if uid:
            by_uid = page.locator(f"[data-sja-uid='{uid}']").first
            try:
                if await by_uid.count() > 0:
                    return by_uid, ""
            except Exception:
                pass
            for fr in getattr(page, "frames", []):
                if fr.is_detached():
                    continue
                try:
                    floc = fr.locator(f"[data-sja-uid='{uid}']").first
                    if await floc.count() > 0:
                        return floc, ""
                except Exception:
                    continue

        el = raw.get("locator")
        expected_tag = (dec.target.get("tag") or raw.get("selector_metadata", {}).get("tag") or "").lower()
        ftype = raw.get("field_type", "text")

        if ftype in ("radio", "checkbox"):
            target_opt = dec.selected_option or dec.answer
            opt_loc = raw.get("option_locators", {}).get(target_opt)
            if opt_loc is not None:
                try:
                    if await opt_loc.count() > 0:
                        return opt_loc, ""
                except Exception:
                    pass
            return None, f"Option '{target_opt}' locator unavailable"

        if el is not None:
            try:
                if await el.count() > 0:
                    actual_tag = (await el.evaluate("(n) => n.tagName.toLowerCase()")).strip()
                    if not expected_tag or actual_tag == expected_tag:
                        return el, ""
            except Exception:
                pass

        qid = dec.question_id
        if qid:
            by_attr = page.locator(f"[data-autopilot-qid='{qid}']").first
            try:
                if await by_attr.count() > 0:
                    return by_attr, ""
            except Exception:
                pass

        return None, "Target element locator stale or missing"

    async def _find_radio_container(self, page: Any, question_id: str, raw: Dict[str, Any]):
        """Locate the unique question container for `question_id`."""
        container = raw.get("container_locator")
        if container is not None:
            try:
                if await container.count() > 0:
                    return container
            except Exception:
                pass
        if question_id:
            by_attr = page.locator(f"[data-autopilot-container-qid='{question_id}']").first
            try:
                if await by_attr.count() > 0:
                    return by_attr
            except Exception:
                pass
        return None

    async def _extract_options_from_container(self, page: Any, container: Any, raw: Dict[str, Any]) -> List[Dict[str, Any]]:
        """Extract all radio/ARIA-radio options scoped strictly inside the target question container."""
        if container is not None:
            try:
                controls = container.locator("input[type='radio'], [role='radio']")
                cnt = await controls.count()
                if cnt > 0:
                    items = []
                    for i in range(cnt):
                        ctrl = controls.nth(i)
                        info = await ctrl.evaluate("""(node) => {
                            const tag = node.tagName.toLowerCase();
                            const id = node.id || '';
                            const role = node.getAttribute('role') || '';
                            let labelText = '';
                            if (id) {
                                const forLbl = document.querySelector('label[for="' + CSS.escape(id) + '"]');
                                if (forLbl) labelText = (forLbl.innerText || '').trim();
                            }
                            if (!labelText) {
                                const wrapLbl = node.closest('label');
                                if (wrapLbl) labelText = (wrapLbl.innerText || '').trim();
                            }
                            if (!labelText && role === 'radio') {
                                labelText = (node.innerText || node.getAttribute('aria-label') || '').trim();
                            }
                            if (!labelText) {
                                labelText = (node.parentElement?.innerText || node.value || '').trim();
                            }
                            return { tag, id, role, name: node.name || '', labelText };
                        }""")
                        items.append({
                            "control": ctrl,
                            "tag": info["tag"],
                            "id": info["id"],
                            "role": info["role"],
                            "name": info["name"],
                            "label": info["labelText"],
                        })
                    if items:
                        return items
            except Exception:
                pass

        # Fallback to extracted option_locators bound to this specific raw field
        items = []
        for opt_label, opt_loc in raw.get("option_locators", {}).items():
            try:
                if await opt_loc.count() == 0:
                    continue
                info = await opt_loc.evaluate("""(node) => ({
                    tag: node.tagName.toLowerCase(),
                    id: node.id || '',
                    role: node.getAttribute('role') || '',
                    name: node.name || ''
                })""")
                items.append({
                    "control": opt_loc,
                    "tag": info["tag"],
                    "id": info["id"],
                    "role": info["role"],
                    "name": info["name"],
                    "label": opt_label,
                })
            except Exception:
                continue
        return items

    def _match_radio_option(self, expected_answer: str, options: List[Dict[str, Any]]) -> Dict[str, Any] | None:
        exp_norm = _norm_label(expected_answer)
        if not exp_norm:
            return None
        for opt in options:
            if _norm_label(opt["label"]) == exp_norm:
                return opt
        for opt in options:
            opt_norm = _norm_label(opt["label"])
            if exp_norm in opt_norm or opt_norm in exp_norm:
                return opt
        return None

    async def _is_option_selected(self, item: Dict[str, Any]) -> bool:
        ctrl = item["control"]
        try:
            if item["tag"] == "input":
                return bool(await ctrl.is_checked())
            aria = (await ctrl.get_attribute("aria-checked")) or ""
            return aria.lower() == "true"
        except Exception:
            return False

    async def _verify_radio_group_state(
        self, expected_answer: str, target_item: Dict[str, Any], all_items: List[Dict[str, Any]]
    ) -> tuple[bool, str]:
        if not await self._is_option_selected(target_item):
            return False, "Option not checked after click"

        exp_norm = _norm_label(expected_answer)
        lbl_norm = _norm_label(target_item["label"])
        if exp_norm not in lbl_norm and lbl_norm not in exp_norm:
            return False, f"Selected label '{target_item['label']}' does not match '{expected_answer}'"

        # Confirm no other option in the same group is selected
        for other in all_items:
            if other is target_item:
                continue
            if await self._is_option_selected(other):
                return False, f"Unexpected sibling option '{other['label']}' also selected"

        return True, target_item["label"]

    async def select_radio_option(
        self,
        page: Any,
        question_id: str,
        expected_answer: str,
        raw: Dict[str, Any] | None = None,
    ) -> tuple[bool, str]:
        """
        Intelligent, container-scoped radio selector supporting:
          A. Native visible <input type="radio"> via locator.check()
          B. Label-associated hidden/styled radio via <label for="..."> or ancestor <label> click
          C. Custom React radio controls
          D. ARIA role="radio" with aria-checked="true"
        Never mutates element.checked via JS and never clicks unverified coordinates.
        """
        raw = raw or {}
        container = await self._find_radio_container(page, question_id, raw)
        options = await self._extract_options_from_container(page, container, raw)
        if not options:
            return False, f"No radio options found for {question_id}"

        target_item = self._match_radio_option(expected_answer, options)
        if target_item is None:
            avail = [o["label"] for o in options]
            return False, f"Expected option '{expected_answer}' not in {avail}"

        # Already selected and valid?
        already_ok, _ = await self._verify_radio_group_state(expected_answer, target_item, options)
        if already_ok:
            return True, target_item["label"]

        ctrl = target_item["control"]
        input_id = target_item["id"]
        is_disabled = False
        try:
            is_disabled = await ctrl.is_disabled()
        except Exception:
            is_disabled = False
        if is_disabled:
            return False, f"Radio option '{target_item['label']}' is disabled"

        async def _get_label_locator():
            if input_id:
                scope = container if container is not None else page
                lbl = scope.locator(f"label[for='{input_id}']").first
                try:
                    if await lbl.count() > 0 and await lbl.is_visible():
                        return lbl
                except Exception:
                    pass
                lbl_global = page.locator(f"label[for='{input_id}']").first
                try:
                    if await lbl_global.count() > 0 and await lbl_global.is_visible():
                        return lbl_global
                except Exception:
                    pass
            anc_lbl = ctrl.locator("xpath=ancestor::label[1]").first
            try:
                if await anc_lbl.count() > 0 and await anc_lbl.is_visible():
                    return anc_lbl
            except Exception:
                pass
            return None

        # Attempt 1: Native check() if visible native input, else ARIA click or associated <label> click
        label_loc = await _get_label_locator()
        try:
            if target_item["tag"] == "input" and await ctrl.is_visible():
                await ctrl.scroll_into_view_if_needed(timeout=2000)
                await ctrl.check(timeout=3000)
            elif label_loc is not None:
                await label_loc.scroll_into_view_if_needed(timeout=2000)
                await label_loc.click(timeout=3000)
            elif target_item["role"] == "radio" or await ctrl.is_visible():
                await ctrl.scroll_into_view_if_needed(timeout=2000)
                await ctrl.click(timeout=3000)
            else:
                return False, "No visible native input, label, or ARIA radio control to click"
        except Exception as exc:
            first_err = str(exc)
        else:
            first_err = ""

        # Wait briefly for React/DOM state to commit
        for _ in range(5):
            await asyncio.sleep(0.15)
            ok, msg = await self._verify_radio_group_state(expected_answer, target_item, options)
            if ok:
                return True, msg

        # Attempt 2: Re-inspect container & retry via associated <label> (or visible control)
        container = await self._find_radio_container(page, question_id, raw)
        options = await self._extract_options_from_container(page, container, raw)
        target_item = self._match_radio_option(expected_answer, options)
        if target_item is None:
            return False, f"Option disappeared on retry ({first_err})"

        label_loc = await _get_label_locator()
        try:
            if label_loc is not None:
                await label_loc.scroll_into_view_if_needed(timeout=2000)
                await label_loc.click(timeout=3000)
            elif await target_item["control"].is_visible():
                await target_item["control"].click(timeout=3000)
        except Exception as exc:
            return False, f"Retry failed: {exc}"

        for _ in range(6):
            await asyncio.sleep(0.15)
            ok, msg = await self._verify_radio_group_state(expected_answer, target_item, options)
            if ok:
                return True, msg

        return False, first_err or "Option not checked after click"

    async def _attempt_fill_step(self, page: Any, el: Any, val: str, step: int, is_combobox: bool = False) -> None:
        if step == 1:
            await el.evaluate(
                """(n, v) => {
                    const wasRo = n.hasAttribute('readonly');
                    if (wasRo) n.removeAttribute('readonly');
                    try {
                        if (window.jQuery && n.classList && n.classList.contains('hasDatepicker')) {
                            try { window.jQuery(n).datepicker('setDate', v); } catch (_) {}
                        }
                        const proto = n.tagName === 'TEXTAREA'
                            ? window.HTMLTextAreaElement.prototype
                            : (n.tagName === 'SELECT' ? window.HTMLSelectElement.prototype : window.HTMLInputElement.prototype);
                        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                        if (setter) setter.call(n, v);
                        else n.value = v;
                        n.dispatchEvent(new Event('input', { bubbles: true }));
                        n.dispatchEvent(new Event('change', { bubbles: true }));
                        n.dispatchEvent(new Event('blur', { bubbles: true }));
                    } finally {
                        if (wasRo) n.setAttribute('readonly', '');
                    }
                }""",
                str(val),
            )
            return

        if step == 2:
            await el.evaluate(
                """(n, v) => {
                    try {
                        n.focus();
                        const proto = n.tagName === 'TEXTAREA'
                            ? window.HTMLTextAreaElement.prototype
                            : window.HTMLInputElement.prototype;
                        const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                        if (setter) setter.call(n, '');
                        else n.value = '';
                        if (n.select) n.select();
                        document.execCommand('insertText', false, String(v));
                        n.dispatchEvent(new Event('input', { bubbles: true }));
                        n.dispatchEvent(new Event('change', { bubbles: true }));
                        n.blur();
                    } catch (_) {}
                }""",
                str(val),
            )
            return

        # Step 3: Resilient user typing with visibility/enabled/overlay checks & timeout fallback
        try:
            await el.scroll_into_view_if_needed(timeout=2000)
        except Exception:
            pass
        try:
            if not await el.is_visible() or not await el.is_enabled():
                raise RuntimeError("Target element is hidden or disabled")
        except Exception:
            pass

        overlay_blocked = False
        try:
            overlay_blocked = await el.evaluate(
                """(n) => {
                    const r = n.getBoundingClientRect();
                    if (!r || r.width <= 0 || r.height <= 0) return false;
                    const topEl = document.elementFromPoint(r.left + r.width / 2, r.top + r.height / 2);
                    return Boolean(topEl && topEl !== n && !n.contains(topEl) && !topEl.contains(n));
                }"""
            )
        except Exception:
            overlay_blocked = False

        if not overlay_blocked:
            try:
                await el.click(timeout=1800)
                await el.press("Control+A")
                await el.press("Backspace")
                if val:
                    await el.press_sequentially(str(val), delay=20)
            except Exception:
                overlay_blocked = True

        if overlay_blocked:
            # Safe focus + native fill fallback when a floating overlay blocks pointer clicks
            try:
                await el.focus()
                await el.fill(str(val or ""))
            except Exception:
                await self._attempt_fill_step(page, el, val, 1, is_combobox=is_combobox)
        if is_combobox and val:
            await asyncio.sleep(0.25)
            clicked = False
            opts = page.locator("[role='option'], [id*='-option-']")
            cnt = await opts.count()
            vlow = str(val).strip().lower()
            for i in range(min(cnt, 20)):
                txt = ((await opts.nth(i).inner_text()) or "").strip().lower()
                if txt == vlow or vlow in txt:
                    await opts.nth(i).click(timeout=2000)
                    clicked = True
                    break
            if not clicked:
                await el.press("Tab")
        else:
            await el.press("Tab")

    @staticmethod
    def _is_country_code_field(dec: AnswerDecision, raw: Dict[str, Any]) -> bool:
        meta = raw.get("selector_metadata") or {}
        ac = str(meta.get("autocomplete") or "").lower()
        qid = str(raw.get("question_id") or dec.question_id or "").lower()
        lbl = str(raw.get("field_label") or raw.get("question_text") or dec.question_text or "").lower()
        if ac == "tel-country-code" or "country-codes" in qid or "country_code" in qid:
            return True
        if any(k in lbl for k in ("country code", "dial code", "phone prefix")):
            return True
        return False

    @staticmethod
    def _country_option_matches(text: str, value: str = "", expected_country: str = "India", expected_code: str = "+91") -> bool:
        combined = f"{text} {value}".lower().strip()
        if not combined:
            return False
        if "iceland" in combined or "+354" in combined:
            return False
        code_clean = (expected_code or "+91").strip()
        country_low = (expected_country or "India").strip().lower()
        code_ok = bool(re.search(rf"(?<!\d){re.escape(code_clean)}(?!\d)", combined))
        country_ok = bool(re.search(rf"\b{re.escape(country_low)}\b", combined))
        # Match when both country & code match, or when option is code-only (+91 / IN +91) or country-only when code isn't shown
        if country_ok and code_ok:
            return True
        if code_ok and not re.search(r"\b(?:british|indonesia|singapore|china|usa|iceland)\b", combined):
            # Allow "+91" or "IN (+91)" if no conflicting country name
            return country_ok or len(re.sub(r"[^a-z]", "", text.lower())) <= 3
        return False

    @staticmethod
    async def _read_country_selector_value(el: Any) -> str:
        try:
            return (await el.evaluate(
                """(n) => {
                    const tag = (n.tagName || '').toLowerCase();
                    if (tag === 'select') {
                        const opt = n.options[n.selectedIndex];
                        return ((opt ? (opt.text || opt.value) : '') || n.value || '').trim();
                    }
                    if (tag === 'input') {
                        const v = (n.value || '').trim();
                        if (v) return v;
                        const shell = n.closest('.select__control, .select-shell, .phone-row__prefix, .iti, [data-testid*="country"]');
                        const sv = shell ? shell.querySelector('.select__single-value, [class*="singleValue"], .iti__selected-dial-code, .iti__selected-country') : null;
                        return sv ? (sv.innerText || sv.getAttribute('title') || '').trim() : '';
                    }
                    const dial = n.querySelector ? n.querySelector('.iti__selected-dial-code, .select__single-value') : null;
                    const txt = (n.innerText || '').trim();
                    const title = (n.getAttribute('title') || n.getAttribute('aria-label') || '').trim();
                    if (dial && txt) return `${title} ${txt}`.trim();
                    return txt || title;
                }"""
            )).strip()
        except Exception:
            return ""

    async def _select_country_code_field(
        self,
        page: Any,
        dec: AnswerDecision,
        raw: Dict[str, Any],
        expected_country: str = "India",
        expected_code: str = "+91",
    ) -> tuple[bool, str]:
        ftype = raw.get("field_type", "text")
        for attempt in range(2):
            el, loc_err = await self.resolve_verified_locator(page, dec, raw)
            if el is None:
                return False, loc_err

            # Step 1: Check currently selected country & calling code
            cur = await self._read_country_selector_value(el)
            if self._country_option_matches(cur, "", expected_country, expected_code):
                return True, ""

            try:
                tag = (await el.evaluate("(n) => (n.tagName || '').toLowerCase()")).strip()
            except Exception:
                tag = ftype

            # Step 2: Native HTML <select>
            if tag == "select" or ftype == "select":
                matched_val = await el.evaluate(
                    """(s, args) => {
                        const cLow = args.country.toLowerCase();
                        const code = args.code;
                        const codeRe = new RegExp('(?<!\\\\d)' + code.replace('+', '\\\\+') + '(?!\\\\d)');
                        const cRe = new RegExp('\\\\b' + cLow + '\\\\b', 'i');
                        let fallbackVal = null;
                        if (!s || !s.options) return null;
                        for (const o of Array.from(s.options)) {
                            const txt = (o.text || '').trim();
                            const val = (o.value || '').trim();
                            const comb = `${txt} ${val}`;
                            if (/iceland|\\+354/i.test(comb)) continue;
                            if (cRe.test(comb) && codeRe.test(comb)) return o.value;
                            if (codeRe.test(comb) && txt.replace(/[^a-z]/gi, '').length <= 3) fallbackVal = o.value;
                        }
                        return fallbackVal;
                    }""",
                    {"country": expected_country, "code": expected_code},
                )
                if matched_val is None:
                    return False, f"REVIEW: {expected_country} ({expected_code}) option not available in country selector"
                await el.select_option(value=matched_val)
                await el.evaluate("(n) => n.dispatchEvent(new Event('change', {bubbles:true}))")
                await asyncio.sleep(0.2)
                ok_v, ver_msg = await self.verify_single_field(page, dec, raw)
                if ok_v:
                    return True, ""
                if attempt == 0:
                    continue
                return False, ver_msg

            # Step 3: Custom dropdown / ARIA combobox / Searchable dropdown / Button popover
            try:
                await el.click(timeout=3000)
                await asyncio.sleep(0.25)

                # If searchable input is available, type country name to filter large lists
                search_el = None
                if tag == "input":
                    search_el = el
                else:
                    cand_search = page.locator(
                        "input[type='search']:visible, input[role='combobox']:visible, "
                        ".iti__search-input:visible, [role='listbox'] input:visible"
                    ).first
                    if await cand_search.count() > 0:
                        search_el = cand_search
                if search_el is not None:
                    try:
                        await search_el.fill("")
                        await search_el.type(expected_country, delay=25)
                        await asyncio.sleep(0.25)
                    except Exception:
                        pass

                opt_loc = page.locator(
                    "[role='option']:visible, li[role='option']:visible, "
                    ".iti__country:visible, ul[role='listbox'] li:visible, "
                    "[class*='menu'] [class*='option']:visible"
                )
                opt_cnt = await opt_loc.count()
                if opt_cnt == 0:
                    aria_role = (await el.get_attribute("role") or "").lower()
                    if tag == "input" and aria_role != "combobox":
                        await el.fill(expected_code)
                        await el.evaluate("(n) => { n.dispatchEvent(new Event('input', {bubbles:true})); n.dispatchEvent(new Event('change', {bubbles:true})); }")
                        ok_v, ver_msg = await self.verify_single_field(page, dec, raw)
                        if ok_v:
                            return True, ""
                        if attempt == 0:
                            continue
                        return False, ver_msg
                    if attempt == 0:
                        continue
                    return False, f"REVIEW: Country dropdown opened with no visible options for {expected_country} ({expected_code})"

                best_idx = None
                fallback_idx = None
                for idx in range(opt_cnt):
                    try:
                        opt_item = opt_loc.nth(idx)
                        txt = (await opt_item.inner_text()).strip()
                        if not txt:
                            continue
                        low = txt.lower()
                        if "iceland" in low or "+354" in low:
                            continue
                        code_ok = bool(re.search(rf"(?<!\d){re.escape(expected_code)}(?!\d)", low))
                        country_ok = bool(re.search(rf"\b{re.escape(expected_country.lower())}\b", low))
                        if country_ok and code_ok:
                            best_idx = idx
                            break
                        if code_ok and len(re.sub(r"[^a-z]", "", low)) <= 3 and fallback_idx is None:
                            fallback_idx = idx
                    except Exception:
                        continue

                chosen_idx = best_idx if best_idx is not None else fallback_idx
                if chosen_idx is None:
                    try:
                        await page.keyboard.press("Escape")
                    except Exception:
                        pass
                    return False, f"REVIEW: {expected_country} ({expected_code}) not found among {opt_cnt} country options"

                chosen_opt = opt_loc.nth(chosen_idx)
                try:
                    await chosen_opt.scroll_into_view_if_needed(timeout=2000)
                except Exception:
                    pass
                await chosen_opt.click(timeout=3000)
                await asyncio.sleep(0.25)
                ok_v, ver_msg = await self.verify_single_field(page, dec, raw)
                if ok_v:
                    return True, ""
            except Exception as exc:
                if attempt == 0:
                    continue
                return False, f"Country selection failed: {exc}"

        return False, f"Verification failed: Country code did not persist as {expected_country} ({expected_code})"

    @classmethod
    def validate_question_control_mapping(cls, dec: AnswerDecision, raw: Dict[str, Any]) -> tuple[bool, str]:
        """Ensure extracted question/decision is compatible with its target browser control."""
        ftype = str(raw.get("field_type") or "text").lower()
        q_id = str(raw.get("question_id") or getattr(dec, "question_id", "") or "").lower()
        q_text = str(raw.get("question_text") or getattr(dec, "question_text", "") or "").lower()
        cat = str(getattr(dec, "category", "") or "").lower()
        exp_type = str(getattr(dec, "expected_answer_type", "") or "").lower()
        ans = str(getattr(dec, "answer", "") or "").strip()

        expects_numeric_or_text = (
            exp_type in ("number", "integer", "decimal", "date", "currency")
            or cat in ("number", "experience", "compensation", "notice_period", "date", "salary")
            or bool(re.search(r"\b(?:how\s+many\s+years|years\s+of\s+experience|notice\s+period|in\s+days|ctc|salary|enter\s+your\s+current\s+company)\b", q_text))
        )
        if ftype == "checkbox" and (expects_numeric_or_text or "consent" in q_id and not re.search(r"\b(?:consent|agree|privacy|terms|declaration|acknowledge)\b", q_text)):
            return False, f"FIELD_MAPPING_ERROR: numeric/text question '{q_text[:60]}' cannot map to checkbox '{q_id}'"
        if ftype == "number" and ans.lower() in ("true", "false"):
            return False, f"FIELD_MAPPING_ERROR: boolean '{ans}' cannot map to numeric field '{q_id}'"
        return True, ""

    async def fill_single_field(self, page: Any, dec: AnswerDecision, raw: Dict[str, Any]) -> tuple[bool, str]:
        """Safely populate one verified target field via 3-step ladder & portal recipe memory."""
        dec_source = getattr(dec, "source", "")
        if dec_source in ("prefilled", "review", "skipped_optional"):
            return True, ""
        if getattr(dec, "unresolved", False) or not getattr(dec, "answer", ""):
            return False, getattr(dec, "error_message", "") or getattr(dec, "validation_note", "") or "Unresolved"

        map_ok, map_err = self.validate_question_control_mapping(dec, raw)
        if not map_ok:
            return False, map_err

        # Idempotent rescan guard: fast read-back without sleep/blur; preserve already-correct values
        try:
            ftype_chk = str(raw.get("field_type") or "text").lower()
            exp_chk = str(dec.selected_option or dec.answer or "").strip()
            if exp_chk and ftype_chk in ("text", "email", "tel", "number", "date", "textarea"):
                el_chk, _ = await self.resolve_verified_locator(page, dec, raw)
                if el_chk is not None:
                    cur_val = (await el_chk.input_value()).strip()
                    if cur_val:
                        cur_digits = re.sub(r"\D", "", cur_val)
                        exp_digits = re.sub(r"\D", "", exp_chk)
                        if cur_val.lower() == exp_chk.lower() or (len(exp_digits) >= 6 and cur_digits == exp_digits):
                            return True, "ALREADY_VERIFIED_IDEMPOTENT"
        except Exception:
            pass

        if self._is_country_code_field(dec, raw):
            target_meta = dec.target or {}
            exp_country = str(target_meta.get("expected_country") or "India")
            exp_code = str(target_meta.get("expected_code") or dec.selected_option or dec.answer or "+91")
            if not exp_code.startswith("+"):
                exp_code = "+91"
            return await self._select_country_code_field(page, dec, raw, expected_country=exp_country, expected_code=exp_code)

        ftype = raw.get("field_type", "text")
        if ftype == "radio":
            return await self.select_radio_option(
                page,
                question_id=dec.question_id,
                expected_answer=dec.selected_option or dec.answer,
                raw=raw,
            )

        el, loc_err = await self.resolve_verified_locator(page, dec, raw)
        if el is None:
            return False, loc_err

        try:
            if ftype == "checkbox":
                already = False
                try:
                    already = await el.is_checked()
                except Exception:
                    already = False
                if not already:
                    el_id = await el.get_attribute("id")
                    lbl = None
                    if el_id:
                        # Avoid #id selector failure on IDs with spaces/commas via JS htmlFor lookup
                        lbl_exists = await page.evaluate(
                            "(id) => Array.from(document.querySelectorAll('label')).some(l => l.htmlFor === id)",
                            el_id,
                        )
                        if lbl_exists:
                            await page.evaluate(
                                "(id) => { const l = Array.from(document.querySelectorAll('label')).find(x => x.htmlFor === id); if (l) l.click(); }",
                                el_id,
                            )
                            return True, ""
                    if await el.is_visible():
                        await el.check(timeout=3000)
                    else:
                        await el.locator("xpath=ancestor::label[1]").first.click(timeout=3000)
                return True, ""

            if ftype == "date":
                await el.fill(str(dec.answer))
                await el.evaluate(
                    "(n) => { n.dispatchEvent(new Event('input', {bubbles:true})); n.dispatchEvent(new Event('change', {bubbles:true})); }"
                )
                return True, ""

            if ftype == "select":
                target_opt = (dec.selected_option or dec.answer).strip()
                # Exact label or value match first
                matched_val = await el.evaluate(
                    """(s, tgt) => {
                        const t = tgt.toLowerCase();
                        if (!s || !s.options) return null;
                        for (const o of Array.from(s.options)) {
                            const txt = (o.text || '').trim().toLowerCase();
                            const val = (o.value || '').trim().toLowerCase();
                            if (txt === t || val === t) return o.value;
                        }
                        return null;
                    }""",
                    target_opt,
                )
                if matched_val is not None:
                    await el.select_option(value=matched_val)
                    return True, ""
                try:
                    has_native_options = await el.evaluate("(s) => Boolean(s && s.options && s.options.length)")
                except Exception:
                    has_native_options = False
                if has_native_options:
                    await el.select_option(label=target_opt)
                    return True, ""
                # Fall through to combobox / custom_dropdown handling when element is not a native <select>

            is_combobox = bool((raw.get("selector_metadata") or {}).get("is_combobox")) or ftype == "combobox"
            if is_combobox or ftype == "custom_dropdown":
                target_opt = str(dec.selected_option or dec.answer).strip()
                try:
                    await el.click(timeout=2500)
                    await asyncio.sleep(0.2)
                    opt_loc = page.locator("[role='option']:visible, li[role='option']:visible")
                    opt_cnt = await opt_loc.count()
                    if opt_cnt > 30:
                        try:
                            tag = (await el.evaluate("(n) => (n.tagName || '').toLowerCase()")).strip()
                            if tag == "input":
                                await el.fill("")
                                await el.type(target_opt, delay=20)
                                await asyncio.sleep(0.25)
                                opt_cnt = await opt_loc.count()
                        except Exception:
                            pass
                    if opt_cnt > 0:
                        target_low = target_opt.lower()
                        wb_pat = re.compile(rf"(?<![a-z0-9]){re.escape(target_low)}(?![a-z0-9])", re.I)
                        opts_text = []
                        for idx in range(opt_cnt):
                            txt = (await opt_loc.nth(idx).inner_text()).strip()
                            opts_text.append((idx, txt))
                        # Exact match first so 'Employed' never beats 'Not employed'
                        for idx, txt in opts_text:
                            if txt and txt.lower() == target_low:
                                await opt_loc.nth(idx).scroll_into_view_if_needed(timeout=2000)
                                await opt_loc.nth(idx).click(timeout=2500)
                                return True, ""
                        for idx, txt in opts_text:
                            if txt and wb_pat.search(txt):
                                await opt_loc.nth(idx).scroll_into_view_if_needed(timeout=2000)
                                await opt_loc.nth(idx).click(timeout=2500)
                                return True, ""
                except Exception:
                    pass

            start_step = get_portal_recipe(self.platform_name, ftype) or 1
            last_err = ""
            steps_attempted = []

            for step in range(start_step, 4):
                steps_attempted.append(step)
                fresh_el, f_err = await self.resolve_verified_locator(page, dec, raw)
                if fresh_el is None:
                    return False, f_err
                await self._attempt_fill_step(page, fresh_el, str(dec.answer), step, is_combobox=is_combobox)
                ok_ver, ver_msg = await self.verify_single_field(page, dec, raw)
                if ok_ver:
                    save_portal_recipe(self.platform_name, ftype, step)
                    raw["_winning_step"] = step
                    raw["_steps_attempted"] = steps_attempted
                    return True, ""
                last_err = ver_msg

            raw["_winning_step"] = 0
            raw["_steps_attempted"] = steps_attempted
            return False, last_err or "Fill failed all ladder steps"
        except Exception as exc:
            return False, str(exc)

    async def fill_multiselect_skills(
        self,
        page: Any,
        el: Any,
        skills: List[str],
        *,
        max_items: int = 8,
        chip_selector: str = ".skill-chip, .tag-chip, [data-skill-tag], .chip",
    ) -> tuple[bool, List[str]]:
        """Enter one supported skill at a time into a tokenized multi-select/tag input and verify chips."""
        added: List[str] = []
        seen = set()
        for raw_sk in skills:
            sk = str(raw_sk or "").strip()
            if not sk or sk.lower() in seen:
                continue
            if len(added) >= max_items:
                break
            seen.add(sk.lower())
            try:
                await el.click(timeout=2000)
                await el.fill(sk)
                await asyncio.sleep(0.15)
                opt = page.locator("[role='option']:visible").filter(has_text=re.compile(rf"^{re.escape(sk)}$", re.I)).first
                if await opt.count() > 0:
                    await opt.click(timeout=1500)
                else:
                    await el.press("Enter")
                await asyncio.sleep(0.1)
                chips = await page.locator(chip_selector).all_inner_texts()
                if any(sk.lower() in c.lower() for c in chips):
                    added.append(sk)
            except Exception:
                continue
        return len(added) > 0, added

    async def verify_single_field(self, page: Any, dec: AnswerDecision, raw: Dict[str, Any]) -> tuple[bool, str]:
        """
        Honest verification: wait 400ms, Tab/blur, wait 200ms, re-query fresh by UID/locator,
        confirm DOM value, outer custom host .value (if any), no aria-invalid, and no nearby visible error.
        """
        dec_source = getattr(dec, "source", "")
        if dec_source == "prefilled":
            return True, dec.answer
        if dec_source == "review":
            return False, getattr(dec, "validation_note", "") or "Prefilled mismatch requires review"
        if dec_source == "skipped_optional":
            return True, ""
        if getattr(dec, "unresolved", False) or not getattr(dec, "answer", ""):
            return False, "Skipped verification for unresolved field"

        map_ok, map_err = self.validate_question_control_mapping(dec, raw)
        if not map_ok:
            return False, map_err

        ftype = raw.get("field_type", "text")
        if ftype == "radio":
            container = await self._find_radio_container(page, dec.question_id, raw)
            options = await self._extract_options_from_container(page, container, raw)
            expected = dec.selected_option or dec.answer
            target_item = self._match_radio_option(expected, options)
            if target_item is None:
                return False, f"Option '{expected}' not found in radio group"
            return await self._verify_radio_group_state(expected, target_item, options)

        if ftype == "checkbox":
            el, loc_err = await self.resolve_verified_locator(page, dec, raw)
            if el is None:
                return False, loc_err
            target_opt = str(dec.selected_option or dec.answer or "").strip()
            exp_bool = target_opt.lower() in ("yes", "true", "1", "checked")
            if target_opt.lower() not in ("yes", "no", "true", "false", "1", "0", "checked", "unchecked") and not raw.get("available_options"):
                return False, f"FIELD_MAPPING_ERROR: expected '{target_opt}' is incompatible with checkbox boolean read-back"
            checked = False
            try:
                checked = await el.is_checked()
            except Exception:
                checked = False
            if not checked:
                aria = (await el.get_attribute("aria-checked")) or ""
                checked = aria.lower() == "true"
            actual_bool_str = "true" if checked else "false"
            if checked == exp_bool:
                return True, actual_bool_str
            return False, f"Expected checkbox={exp_bool}, got '{actual_bool_str}'"

        await asyncio.sleep(0.4)
        pre_el, pre_err = await self.resolve_verified_locator(page, dec, raw)
        if pre_el is None:
            return False, pre_err
        try:
            await pre_el.evaluate("(n) => { n.dispatchEvent(new Event('blur', {bubbles:true})); }")
        except Exception:
            pass
        await asyncio.sleep(0.2)

        el, loc_err = await self.resolve_verified_locator(page, dec, raw)
        if el is None:
            return False, loc_err

        try:
            if self._is_country_code_field(dec, raw):
                target_meta = dec.target or {}
                exp_country = str(target_meta.get("expected_country") or "India")
                exp_code = str(target_meta.get("expected_code") or dec.selected_option or dec.answer or "+91")
                if not exp_code.startswith("+"):
                    exp_code = "+91"
                actual_cc = await self._read_country_selector_value(el)
                if self._country_option_matches(actual_cc, "", exp_country, exp_code):
                    return True, actual_cc
                return False, f"Country code verification failed: expected {exp_country} ({exp_code}), got '{actual_cc or '(empty)'}'"

            if ftype == "select":
                actual = (await el.evaluate(
                    "(s) => (s.options[s.selectedIndex]?.text || s.value || '').trim()"
                )).strip()
                expected_low = (dec.selected_option or dec.answer).strip().lower()
                if actual and not re.match(r"^(?:select|--\s*select|choose|please select)", actual, re.I):
                    if expected_low == actual.lower() or expected_low in actual.lower() or actual.lower() in expected_low:
                        return True, actual
                return False, f"Expected '{dec.answer}', got '{actual}'"

            # Highlighted-but-not-committed combobox option must fail verification
            is_combobox = bool((raw.get("selector_metadata") or {}).get("is_combobox")) or ftype == "combobox"
            if is_combobox:
                open_active = await page.evaluate(
                    "() => Boolean(document.querySelector('[role=\"option\"][aria-selected=\"false\"].highlighted, [role=\"option\"].focused'))"
                )
                cur_comb_val = await self._read_country_selector_value(el)
                if open_active and not cur_comb_val:
                    return False, "Dropdown option highlighted but not committed to field value"
                if cur_comb_val:
                    exp_norm = re.sub(r"\s+", " ", str(dec.selected_option or dec.answer or "").strip().lower())
                    act_norm = re.sub(r"\s+", " ", cur_comb_val.strip().lower())
                    if act_norm == exp_norm or exp_norm in act_norm or act_norm in exp_norm:
                        return True, cur_comb_val
                    return False, f"Expected '{dec.answer}', got '{cur_comb_val}'"

            uid = raw.get("uid") or (dec.target or {}).get("uid") or ""
            check = await el.evaluate(
                """(n, args) => {
                    const expected = String(args.expected || '').trim();
                    const uid = args.uid || '';
                    const actual = String(n.value || '').trim();
                    const expNorm = expected.toLowerCase().replace(/\\s+/g, ' ');
                    const actNorm = actual.toLowerCase().replace(/\\s+/g, ' ');
                    const expDigits = expected.replace(/\\D/g, '');
                    const actDigits = actual.replace(/\\D/g, '');
                    const digitsMatch = /^[\\d/\\-.]+$/.test(expected) && expDigits.length >= 6 && expDigits === actDigits;
                    const phoneDigitsMatch = /^[+\\d\\s()-]{7,}$/.test(expected) && expDigits.length >= 10 && (
                        actDigits === expDigits || actDigits.endsWith(expDigits) || expDigits.endsWith(actDigits)
                    );
                    if (!actNorm || (!digitsMatch && !phoneDigitsMatch && actNorm !== expNorm && !actNorm.includes(expNorm) && !expNorm.includes(actNorm))) {
                        return { ok: false, actual, reason: `Expected '${expected}', got '${actual || "(empty)"}'` };
                    }
                    if (uid) {
                        const host = document.querySelector(`[data-sja-host-uid="${uid}"]`);
                        if (host && 'value' in host && host.value !== undefined) {
                            const hv = String(host.value || '').trim().toLowerCase().replace(/\\s+/g, ' ');
                            if (!hv || (hv !== expNorm && !hv.includes(expNorm) && !expNorm.includes(hv))) {
                                return { ok: false, actual: hv, reason: `Custom host value '${hv}' does not match '${expected}'` };
                            }
                        }
                    }
                    if ((n.getAttribute('aria-invalid') || '').toLowerCase() === 'true') {
                        return { ok: false, actual, reason: 'aria-invalid=true after settle' };
                    }
                    const container = n.closest('.input-row, .form-group, .oj-form-control, .field-wrapper') || n.parentElement;
                    if (container) {
                        if (container.classList?.contains('input-row--invalid') || container.classList?.contains('oj-invalid')) {
                            return { ok: false, actual, reason: 'Container has invalid CSS state' };
                        }
                        for (const msgEl of container.querySelectorAll("[role='alert'], .input-row__validation, .oj-message-summary, .error, .err-msg, p, span")) {
                            const r = msgEl.getBoundingClientRect();
                            const cs = getComputedStyle(msgEl);
                            if (r.width === 0 || r.height === 0 || cs.display === 'none' || cs.visibility === 'hidden') continue;
                            if (msgEl.children.length > 1) continue;
                            const txt = (msgEl.innerText || '').replace(/\\s+/g, ' ').trim();
                            if (txt && /\\b(required|is required|invalid|enter a valid)\\b/i.test(txt) && !/^fields marked with/i.test(txt)) {
                                return { ok: false, actual, reason: `Visible validation error: ${txt}` };
                            }
                        }
                    }
                    return { ok: true, actual, reason: '' };
                }""",
                {"expected": dec.answer, "uid": uid},
            )
            if check and check.get("ok"):
                return True, check.get("actual", "")
            return False, (check or {}).get("reason") or "Honest verification failed"
        except Exception as exc:
            return False, str(exc)

    async def fill_multiselect_skills(
        self,
        page: Any,
        el: Any,
        skills: List[str],
        *,
        max_items: int = 8,
        chip_selector: str = ".skill-chip, .tag-chip, [data-skill-tag], .chip",
    ) -> tuple[bool, List[str]]:
        """Enter one supported skill at a time into a tokenized multi-select/tag input and verify chips."""
        added: List[str] = []
        seen = set()
        for raw_sk in skills:
            sk = str(raw_sk or "").strip()
            if not sk or sk.lower() in seen:
                continue
            if len(added) >= max_items:
                break
            seen.add(sk.lower())
            try:
                await el.click(timeout=2000)
                await el.fill(sk)
                await asyncio.sleep(0.15)
                opt = page.locator("[role='option']:visible").filter(has_text=re.compile(rf"^{re.escape(sk)}$", re.I)).first
                if await opt.count() > 0:
                    await opt.click(timeout=1500)
                else:
                    await el.press("Enter")
                await asyncio.sleep(0.1)
                chips = await page.locator(chip_selector).all_inner_texts()
                if any(sk.lower() in c.lower() for c in chips):
                    added.append(sk)
            except Exception:
                continue
        return len(added) > 0, added

    async def execute_fill(self, page: Any, decisions: List[AnswerDecision], raw_fields: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Batch fill helper built on top of fill_single_field."""
        filled = []
        unsupported = []
        raw_by_id = {f["question_id"]: f for f in raw_fields}

        for dec in decisions:
            raw = raw_by_id.get(dec.question_id, {})
            ok, err = await self.fill_single_field(page, dec, raw)
            if ok:
                filled.append({"question_id": dec.question_id, "value": dec.answer})
            else:
                unsupported.append({"question_id": dec.question_id, "question": dec.question_text, "reason": err})

        return {"filled": filled, "unsupported": unsupported}

    async def upload_resume(self, page: Any, resume_path: str) -> Dict[str, Any]:
        """Attach resume PDF/DOCX via <input type='file'> and verify selected filename."""
        from pathlib import Path
        rp = Path(resume_path)
        if not rp.exists() or not rp.is_file():
            return {"uploaded": False, "reason": f"Resume file not found: {resume_path}"}
        try:
            file_inputs = page.locator("input[type='file']")
            if await file_inputs.count() > 0:
                target_input = file_inputs.first
                await target_input.set_input_files(str(rp))
                selected_name = await target_input.evaluate(
                    "(el) => (el.files && el.files[0] ? el.files[0].name : '')"
                )
                if selected_name and rp.name.lower() in selected_name.lower():
                    return {"uploaded": True, "file": str(rp), "verified_filename": selected_name}
                return {"uploaded": False, "reason": f"Upload read-back mismatch: got '{selected_name}'"}
        except Exception as exc:
            return {"uploaded": False, "reason": str(exc)}
        return {"uploaded": False, "reason": "No file input on current step"}

    async def verify_form(self, page: Any, decisions: List[AnswerDecision], raw_fields: List[Dict[str, Any]]) -> Dict[str, Any]:
        """Verify all populated fields without clicking Submit."""
        verified = []
        mismatched = []
        raw_by_id = {f["question_id"]: f for f in raw_fields}
        for dec in decisions:
            if dec.unresolved or not dec.answer:
                continue
            raw = raw_by_id.get(dec.question_id, {})
            ok, info = await self.verify_single_field(page, dec, raw)
            if ok:
                verified.append({"question_id": dec.question_id, "actual": info})
            else:
                mismatched.append({"question_id": dec.question_id, "expected": dec.answer, "reason": info})
        return {"verified_count": len(verified), "mismatched": mismatched}
