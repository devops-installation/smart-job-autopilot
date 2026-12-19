import asyncio
import uuid
from pathlib import Path
from playwright.async_api import async_playwright
from adapters import detect_best_adapter
from chat_turn_engine import find_overlay_across_frames, run_chat_turn_loop
from db import (
    compute_profile_version,
    log_job,
    record_application_field_result,
    record_diagnostic_event,
    record_event,
    record_pending_question,
    save_qa,
)
from engine.answer_engine import SharedAnswerEngine
from event_bus import ws_hub
from resume_selector import select_resume_for_jd

PROFILE_PATH = Path(__file__).parent / "profile_data.json"

PORTAL_STATE = {
    "active": False,
    "step": "IDLE",
    "scope": "Scope: page",
    "turn_number": 0,
    "current_job": "",
    "company": "",
    "location": "",
    "current_question_number": 0,
    "current_question": "",
    "request_id": "",
    "question_category": "",
    "chatgpt_request_status": "IDLE",
    "chatgpt_response_status": "IDLE",
    "chatgpt_status": "IDLE",
    "generated_answer": "",
    "target_field": "",
    "injection_status": "IDLE",
    "verification_status": "IDLE",
    "execution_status": "IDLE",
    "questions_detected": 0,
    "ai_requests_sent": 0,
    "ai_responses_received": 0,
    "fields_filled": 0,
    "fields_verified": 0,
    "fields_completed": 0,
    "answers_resolved": 0,
    "application_run_id": "",
    "application_submitted": False,
    "application_completed": False,
    "fields_failed": 0,
    "fields_requiring_review": 0,
    "skipped_required_fields": 0,
    "page_errors": [],
    "last_error": "",
}


def _set_portal_state(**kwargs) -> None:
    PORTAL_STATE.update(kwargs)


def _recompute_portal_counters(field_executions: dict[str, dict]) -> None:
    """Compute unique-field counters strictly from field_executions keyed by field_id."""
    unique_recs = list((field_executions or {}).values())
    PORTAL_STATE["fields_filled"] = sum(
        1 for r in unique_recs
        if r.get("final_state") in {"FILLED", "VERIFIED"}
        or r.get("fill_status") in {"FILLED", "PREFILLED"}
        or r.get("verification_status") in {"VERIFIED", "PREFILLED_MATCH"}
    )
    PORTAL_STATE["fields_verified"] = sum(
        1 for r in unique_recs
        if r.get("final_state") == "VERIFIED"
        or r.get("verification_status") in {"VERIFIED", "PREFILLED_MATCH"}
    )
    PORTAL_STATE["fields_completed"] = PORTAL_STATE["fields_verified"]
    PORTAL_STATE["fields_failed"] = sum(
        1 for r in unique_recs
        if r.get("final_state") == "FAILED"
        or r.get("verification_status") == "FAILED"
        or r.get("state") == "FAILED"
    )
    PORTAL_STATE["fields_requiring_review"] = sum(
        1 for r in unique_recs
        if r.get("final_state") == "NEEDS_REVIEW"
        or r.get("state") == "NEEDS_REVIEW"
    )


async def _scan_page_errors(page) -> list[dict]:
    """Inspect visible DOM & open shadow roots for field validation errors."""
    try:
        return await page.evaluate("""() => {
            const errors = [];
            const seen = new Set();
            function isVis(el) {
                if (!el || !el.getBoundingClientRect) return false;
                const st = getComputedStyle(el);
                if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity || '1') === 0) return false;
                const r = el.getBoundingClientRect();
                return r.width > 0 && r.height > 0;
            }
            for (const el of document.querySelectorAll("[data-sja-uid], input, textarea, select")) {
                if (!isVis(el)) continue;
                const ariaInv = (el.getAttribute('aria-invalid') || '').toLowerCase() === 'true';
                const rowInvalid = Boolean(el.closest('.input-row--invalid, .oj-invalid, .has-error'));
                if (ariaInv || rowInvalid) {
                    const uid = el.getAttribute('data-sja-uid') || '';
                    const row = el.closest('.input-row, .form-group, .oj-form-control, .field-wrapper') || el.parentElement;
                    let msg = '';
                    if (row) {
                        for (const m of row.querySelectorAll("[role='alert'], .input-row__validation, .oj-message-summary, .error, .err-msg, p, span")) {
                            if (!isVis(m) || m.children.length > 1) continue;
                            const t = (m.innerText || '').replace(/\\s+/g, ' ').trim();
                            if (t && /\\b(required|is required|invalid|enter a valid)\\b/i.test(t) && !/^fields marked with/i.test(t)) {
                                msg = t;
                                break;
                            }
                        }
                    }
                    if (!msg) msg = (el.getAttribute('aria-label') || el.name || el.id || uid || 'Field') + ' is invalid/required';
                    if (!seen.has(msg)) {
                        seen.add(msg);
                        errors.push({ uid, message: msg });
                    }
                }
            }
            for (const n of document.querySelectorAll("[role='alert'], .input-row__validation, .oj-message-summary, .error, .err-msg, .validation-message, p, span, div")) {
                if (!isVis(n) || n.children.length > 1) continue;
                const t = (n.innerText || '').replace(/\\s+/g, ' ').trim();
                if (!t || t.length < 4 || t.length > 220) continue;
                if (/^(fields marked with an asterisk|all questions marked with|\\* required)/i.test(t)) continue;
                const cls = (typeof n.className === 'string' ? n.className : '').toLowerCase();
                const col = getComputedStyle(n).color || '';
                const isRed = /^rgba?\\(\\s*(1[6-9]\\d|2\\d\\d)\\s*,\\s*\\d{1,2}\\s*,\\s*\\d{1,2}/.test(col);
                const isErrNode = n.getAttribute('role') === 'alert' || /\\b(validation|error|err-msg|invalid|message-summary)\\b/.test(cls) || isRed;
                if (!isErrNode) continue;
                if (!/\\b(required|is required|invalid|enter a valid|must be|cannot be blank)\\b/i.test(t)) continue;
                if (seen.has(t)) continue;
                seen.add(t);
                const row = n.closest('.input-row, .form-group, .oj-form-control, .field-wrapper');
                const nearCtrl = row ? row.querySelector('[data-sja-uid]') : null;
                errors.push({ uid: nearCtrl ? (nearCtrl.getAttribute('data-sja-uid') || '') : '', message: t });
            }
            return errors;
        }""")
    except Exception:
        return []


async def _outline_failed_uids(page, failed_uids: list[str]) -> None:
    if not failed_uids:
        return
    try:
        await page.evaluate(
            """(uids) => {
                for (const u of uids) {
                    const el = document.querySelector(`[data-sja-uid="${u}"]`);
                    if (el) {
                        el.setAttribute('data-sja-failed', 'true');
                        el.style.outline = '2px solid #f97316';
                    }
                }
            }""",
            failed_uids,
        )
    except Exception:
        pass


async def _highlight_semi_auto_button(page, has_errors: bool = False) -> dict:
    """Classify buttons as final vs step; never highlight green when errors exist."""
    if has_errors:
        try:
            await page.evaluate("""() => {
                for (const b of document.querySelectorAll('[data-autopilot-highlighted]')) {
                    b.style.outline = '';
                    b.style.boxShadow = '';
                    b.removeAttribute('data-autopilot-highlighted');
                }
            }""")
        except Exception:
            pass
        return {"submit_highlighted": False, "step_highlighted": False, "kind": "none", "text": "", "reason": "Blocked by visible page errors"}
    try:
        return await page.evaluate("""() => {
            const blockedRe = /\\b(cancel|back|close|sign\\s*in|log\\s*in|discard|delete|remove|previous|dismiss)\\b/i;
            const btns = Array.from(document.querySelectorAll("button, input[type='submit'], [role='button']"))
                .filter(b => {
                    const r = b.getBoundingClientRect();
                    const cs = getComputedStyle(b);
                    return r.width > 0 && r.height > 0 && cs.display !== 'none' && cs.visibility !== 'hidden';
                });
            let stepBtn = null;
            for (const b of btns) {
                const txt = (b.innerText || b.value || b.getAttribute('aria-label') || '').replace(/\\s+/g, ' ').trim();
                if (!txt || blockedRe.test(txt)) continue;
                if (/\\bsubmit\\b|submit\\s*application/i.test(txt)) {
                    b.style.outline = "3px solid #10b981";
                    b.style.boxShadow = "0 0 12px rgba(16, 185, 129, 0.75)";
                    b.setAttribute("data-autopilot-highlighted", "submit");
                    return { submit_highlighted: true, step_highlighted: false, kind: "final", text: txt, reason: `Final button '${txt}' highlighted green (0 errors)` };
                }
                if (!stepBtn && /save\\s*and\\s*continue|\\bcontinue\\b|\\bnext\\b|\\bproceed\\b/i.test(txt)) {
                    stepBtn = { el: b, text: txt };
                }
            }
            if (stepBtn) {
                stepBtn.el.style.outline = "3px solid #2563eb";
                stepBtn.el.style.boxShadow = "0 0 12px rgba(37, 99, 235, 0.55)";
                stepBtn.el.setAttribute("data-autopilot-highlighted", "step");
                return { submit_highlighted: false, step_highlighted: true, kind: "step", text: stepBtn.text, reason: `Step button '${stepBtn.text}' highlighted (not final Submit)` };
            }
            return { submit_highlighted: false, step_highlighted: false, kind: "none", text: "", reason: "No submit or step button visible" };
        }""")
    except Exception:
        return {"submit_highlighted": False, "step_highlighted": False, "kind": "none", "text": "", "reason": ""}


async def _highlight_semi_auto_submit(page) -> bool:
    """Backward-compatible wrapper highlighting final Submit button when present."""
    res = await _highlight_semi_auto_button(page, has_errors=False)
    return bool(res.get("submit_highlighted"))


def _is_internal_url(url: str) -> bool:
    u = (url or "").lower()
    return any(u.startswith(p) for p in ("chrome://", "chrome-extension://", "devtools://", "edge://"))


def _reconcile_extension_snapshot(extension_fields: list[dict] | None, raw_fields: list[dict]) -> dict:
    """Reconcile extension-supplied fields against live backend DOM snapshot."""
    ext = extension_fields or []
    ext_ids = [str(f.get("question_id") or f.get("uid") or f.get("id") or "") for f in ext if isinstance(f, dict)]
    ext_set = {x for x in ext_ids if x}
    back_set = {str(f.get("question_id") or "") for f in raw_fields if f.get("question_id")}
    matched = sorted(ext_set & back_set)
    return {
        "extension_count": len(ext),
        "backend_count": len(raw_fields),
        "matched_count": len(matched),
        "unmatched_extension_ids": sorted(ext_set - back_set),
        "unmatched_backend_ids": sorted(back_set - ext_set) if ext else [],
    }


_PORTAL_RUN_LOCK = asyncio.Lock()


async def run_portal_autofill(
    target_url: str = "",
    auto_click_next: bool = False,
    use_chatgpt_fallback: bool = True,
    preferred_ai: str = "chatgpt",
    semi_auto: bool = True,
    portal_hint: str = "",
    completed_field_ids: set[str] | None = None,
    extension_fields: list[dict] | None = None,
) -> dict:
    if _PORTAL_RUN_LOCK.locked():
        return {
            "status": "already_running",
            "message": "Another portal auto-fill run is already in progress.",
            "state": dict(PORTAL_STATE),
        }
    async with _PORTAL_RUN_LOCK:
        return await _run_portal_autofill_locked(
            target_url=target_url,
            auto_click_next=auto_click_next,
            use_chatgpt_fallback=use_chatgpt_fallback,
            preferred_ai=preferred_ai,
            semi_auto=semi_auto,
            portal_hint=portal_hint,
            completed_field_ids=completed_field_ids,
            extension_fields=extension_fields,
        )


async def _run_portal_autofill_locked(
    target_url: str = "",
    auto_click_next: bool = False,
    use_chatgpt_fallback: bool = True,
    preferred_ai: str = "chatgpt",
    semi_auto: bool = True,
    portal_hint: str = "",
    extension_fields: list[dict] | None = None,
    completed_field_ids: set[str] | None = None,
) -> dict:
    """
    Unified sequential multi-platform autofill pipeline with unique request_id,
    strict locator verification, retry handling, and post-verification counters.
    Never clicks Submit, Cancel, Close, or Discard.
    """
    run_id = f"run_{uuid.uuid4().hex[:10]}"
    _set_portal_state(
        active=True,
        application_run_id=run_id,
        answers_resolved=0,
        application_submitted=False,
        application_completed=False,
        step="ANALYZING",
        scope="Scope: page",
        turn_number=0,
        current_job="",
        company="",
        location="",
        current_question_number=0,
        current_question="",
        request_id="",
        question_category="",
        chatgpt_request_status="READY" if use_chatgpt_fallback else "DISABLED",
        chatgpt_response_status="IDLE",
        chatgpt_status="READY" if use_chatgpt_fallback else "DISABLED",
        generated_answer="",
        target_field="",
        injection_status="IDLE",
        verification_status="IDLE",
        execution_status="ANALYZING_PAGE",
        questions_detected=0,
        ai_requests_sent=0,
        ai_responses_received=0,
        fields_filled=0,
        fields_verified=0,
        fields_completed=0,
        fields_failed=0,
        fields_requiring_review=0,
        skipped_required_fields=0,
        last_error="",
    )

    filled_log = []
    failed_log = []
    review_log = []

    try:
        async with async_playwright() as p:
            from routers.dashboard import get_cdp_endpoint
            cdp_info = get_cdp_endpoint()
            if not cdp_info.get("connected") or not cdp_info.get("ws_url"):
                raise RuntimeError(f"Chrome CDP unavailable: {cdp_info.get('error', 'No DevTools endpoint on :9222')}")
            browser = await p.chromium.connect_over_cdp(cdp_info["ws_url"], timeout=10000)
            context = browser.contexts[0]

            portal_page = None
            clean_target = (target_url or "").split("#")[0]
            for pg in context.pages:
                if pg.is_closed() or _is_internal_url(pg.url):
                    continue
                if clean_target and clean_target in pg.url:
                    portal_page = pg
                    break
            if portal_page is None:
                for pg in context.pages:
                    if not pg.is_closed() and not _is_internal_url(pg.url) and (
                        "myworkdayjobs.com" in pg.url
                        or ("naukri.com" not in pg.url and "chatgpt.com" not in pg.url and "gemini.google.com" not in pg.url)
                    ):
                        portal_page = pg
                        break
            if portal_page is None and clean_target:
                for pg in context.pages:
                    if not pg.is_closed() and clean_target in pg.url:
                        portal_page = pg
                        break
            if portal_page is None:
                _set_portal_state(step="ERROR", execution_status="NO_PORTAL_TAB", last_error="No active portal tab found.")
                return {"status": "error", "message": "No active portal tab found."}

            await portal_page.bring_to_front()
            url = portal_page.url
            title = await portal_page.title()
            dom_sample = (await portal_page.content())[:8000]

            adapter = detect_best_adapter(url=url, title=title, dom_html=dom_sample)
            job_details = await adapter.extract_job_details(portal_page)

            _set_portal_state(
                current_job=job_details.get("job_title", title),
                company=job_details.get("company", ""),
                location=job_details.get("location", ""),
            )
            diag_tab_evt = record_diagnostic_event(
                "TAB_DETECTED",
                f"{adapter.platform_name.title()} application identified by backend.",
                application_run_id=run_id,
                level="SUCCESS",
                component="backend",
                feature="autofill",
                portal=adapter.platform_name,
                company=job_details.get("company", ""),
                job_title=job_details.get("job_title", title),
                tab_url=url,
                step="TAB_DETECTION",
                status="PASSED",
            )
            ws_hub.publish_nowait("diagnostic_event", {"event_item": diag_tab_evt})

            # Delegate cleanly to Chat Turn Engine when a pop-up / drawer overlay is active
            overlay_tgt, overlay_turn = await find_overlay_across_frames(portal_page)
            if overlay_tgt is not None and overlay_turn is not None and overlay_turn.get("fields"):
                def _on_overlay_state(st: dict):
                    st.pop("log", None)
                    PORTAL_STATE.update({k: v for k, v in st.items() if v is not None})

                turn_res = await run_chat_turn_loop(
                    context=context,
                    job_page=portal_page,
                    initial_target=overlay_tgt,
                    initial_turn=overlay_turn,
                    portal_name=adapter.platform_name,
                    job_title=job_details.get("job_title", title),
                    company=job_details.get("company", ""),
                    location=job_details.get("location", ""),
                    preferred_ai=preferred_ai,
                    on_state=_on_overlay_state,
                )
                turn_status = turn_res.get("status", "FAILED")
                qa_list = turn_res.get("qa_pairs", [])
                if turn_status == "APPLIED":
                    log_job(job_details.get("job_title", title), job_details.get("company", ""), job_details.get("location", ""), portal_page.url, "APPLIED", qa_list, sync_sheet=True)
                _set_portal_state(
                    step="COMPLETED" if turn_status == "APPLIED" else turn_status,
                    fields_filled=len(qa_list),
                    fields_verified=len(qa_list) if turn_status == "APPLIED" else 0,
                    fields_completed=len(qa_list) if turn_status == "APPLIED" else 0,
                    execution_status=f"CHAT_TURN_{turn_status}: {len(qa_list)} turns",
                    last_error=turn_res.get("reason", "") if turn_status not in ("APPLIED", "PAUSED_FOR_REVIEW") else "",
                )
                return {
                    "status": "filled" if turn_status in ("APPLIED", "PAUSED_FOR_REVIEW") else "error",
                    "mode": "chat_turn",
                    "turn_status": turn_status,
                    "message": turn_res.get("reason", ""),
                    "platform": adapter.platform_name,
                    "page_title": job_details.get("job_title", title),
                    "company": job_details.get("company", ""),
                    "url": portal_page.url,
                    "resume_selected": select_resume_for_jd(job_details["job_title"], job_details["job_description"])["filename"],
                    "resume_uploaded": False,
                    "questions_detected": len(qa_list),
                    "filled_count": len(qa_list),
                    "fields_completed": len(qa_list) if turn_status == "APPLIED" else 0,
                    "failed_count": 0 if turn_status in ("APPLIED", "PAUSED_FOR_REVIEW") else 1,
                    "review_count": 1 if turn_status == "PAUSED_FOR_REVIEW" else 0,
                    "details": qa_list,
                    "state": dict(PORTAL_STATE),
                }

            resume_info = select_resume_for_jd(job_details["job_title"], job_details["job_description"])
            upload_res = (
                await adapter.upload_resume(portal_page, resume_info["file_path"])
                if resume_info["exists"]
                else {"uploaded": False, "reason": "Resume file missing"}
            )

            import time as _time
            _t_ext0 = _time.perf_counter()
            raw_fields = await adapter.extract_form_fields(portal_page)
            extraction_ms = round((_time.perf_counter() - _t_ext0) * 1000.0, 2)
            reconciliation = _reconcile_extension_snapshot(extension_fields, raw_fields)
            questions = adapter.normalize_questions(raw_fields, job_details)
            raw_by_id = {f["question_id"]: f for f in raw_fields}

            _set_portal_state(questions_detected=len(questions))

            engine = SharedAnswerEngine(PROFILE_PATH)
            profile_ver = compute_profile_version(PROFILE_PATH)
            completed_ids = set(completed_field_ids or set())
            pending_qs = []
            for idx, q in enumerate(questions, start=1):
                if q.question_id in completed_ids:
                    continue
                if not q.question_number:
                    q.question_number = idx
                if not q.request_id:
                    q.request_id = f"REQ-{q.question_number:03d}"
                pending_qs.append(q)

            _set_portal_state(step="ANALYZING", execution_status="RESOLVING_LOCAL_AND_BATCH_AI")
            batch_decisions = await engine.decide_batch(
                pending_qs,
                context=context,
                return_tab=portal_page,
                use_ai=use_chatgpt_fallback,
                preferred_ai=preferred_ai,
            )
            decisions_by_qid = {q.question_id: d for q, d in zip(pending_qs, batch_decisions)}
            _t_fill0 = _time.perf_counter()

            diag_counts = {
                "detected": len(questions),
                "total_detected": len(questions),
                "classified": 0,
                "profile": 0,
                "answered_from_profile": 0,
                "sqlite": 0,
                "answered_from_sqlite": 0,
                "chatgpt": 0,
                "sent_to_chatgpt": 0,
                "review": 0,
                "requiring_manual_review": 0,
                "filled_ok": 0,
                "verified_ok": 0,
                "failed": 0,
                "skipped": 0,
            }
            _set_portal_state(diagnostics=dict(diag_counts))
            failed_details = []
            actions_log: list[dict] = []
            action_results_log: list[dict] = []
            field_executions: dict[str, dict] = {}
            record_diagnostic_event(
                "PAGE_DISCOVERED",
                f"Discovered {len(questions)} form field(s) on {adapter.platform_name}.",
                application_run_id=run_id,
                level="INFO",
                component="adapter",
                feature="autofill",
                portal=adapter.platform_name,
                company=job_details.get("company", ""),
                job_title=job_details.get("job_title", title),
                tab_url=portal_page.url,
                step="FIELD_DISCOVERY",
                status="PASSED",
            )

            for idx, q in enumerate(questions, start=1):
                if q.question_id in completed_ids:
                    diag_counts["skipped"] += 1
                    continue

                raw = raw_by_id.get(q.question_id, {})
                target_desc = f"{q.field_type}:{q.question_id}"

                _set_portal_state(
                    step="ANALYZING",
                    current_question_number=q.question_number,
                    current_question=q.question_text or q.field_label,
                    request_id=q.request_id,
                    question_category="",
                    chatgpt_request_status="NONE",
                    chatgpt_response_status="NONE",
                    generated_answer="",
                    target_field=target_desc,
                    injection_status="PENDING",
                    verification_status="PENDING",
                    execution_status=f"ANALYZING_{q.request_id}",
                )

                decision = decisions_by_qid[q.question_id]
                diag_counts["classified"] += 1
                _ev_list = list(getattr(decision, "evidence", None) or ([f"fact:{decision.canonical_fact_key}"] if getattr(decision, "canonical_fact_key", "") else []))
                _action_status = (
                    "PREFILLED" if decision.source == "prefilled"
                    else ("SKIPPED" if decision.source == "skipped_optional"
                    else ("REVIEW_REQUIRED" if (decision.source == "review" or decision.unresolved or not decision.answer)
                    else "READY"))
                )
                actions_log.append({
                    "run_id": run_id,
                    "page_url": portal_page.url,
                    "field_id": q.question_id,
                    "detected_label": q.question_text or q.field_label,
                    "semantic_type": decision.category,
                    "control_type": q.field_type,
                    "locator_info": {"uid": raw.get("uid", ""), "target": q.selector_metadata},
                    "value": decision.answer,
                    "answer_source": decision.answer_source,
                    "evidence": _ev_list,
                    "confidence": decision.confidence,
                    "status": _action_status,
                    "verification_required": _action_status == "READY",
                    "review_reason": decision.validation_note or decision.error_message if _action_status == "REVIEW_REQUIRED" else "",
                })
                if decision.ai_requested:
                    PORTAL_STATE["ai_requests_sent"] += 1
                    diag_counts["sent_to_chatgpt"] += 1
                    diag_counts["chatgpt"] += 1
                if decision.ai_responded:
                    PORTAL_STATE["ai_responses_received"] += 1
                if decision.source in ("sqlite_db", "sqlite_qa") or "sqlite" in str(decision.answer_source):
                    diag_counts["answered_from_sqlite"] += 1
                    diag_counts["sqlite"] += 1
                elif "profile" in str(decision.answer_source) or "fact" in str(decision.source) or "preference" in str(decision.source) or "skill" in str(decision.source) or "canonical" in str(decision.source):
                    diag_counts["answered_from_profile"] += 1
                    diag_counts["profile"] += 1
                if decision.unresolved or decision.source in ("review", "unresolved", "NEEDS_CANDIDATE_INPUT"):
                    diag_counts["requiring_manual_review"] += 1
                    diag_counts["review"] += 1
                _q_hash = str(hash((q.question_text or q.field_label or "").strip().lower()))
                field_executions[q.question_id] = {
                    "session_id": run_id,
                    "request_id": q.request_id,
                    "field_id": q.question_id,
                    "question_hash": _q_hash,
                    "locator_uid": raw.get("uid", ""),
                    "state": "READY_TO_FILL" if not decision.unresolved and decision.answer else "NEEDS_REVIEW",
                    "expected_value": str(decision.answer or ""),
                    "actual_value": "",
                    "fill_status": "PENDING",
                    "verification_status": "PENDING",
                    "failure_stage": "",
                    "failure_reason": "",
                }
                _set_portal_state(diagnostics={**diag_counts, "verified_ok": PORTAL_STATE["fields_verified"]})

                _set_portal_state(
                    question_category=decision.category,
                    generated_answer=decision.answer,
                    chatgpt_request_status=f"SENT:{q.request_id}" if decision.ai_requested else "LOCAL_CACHE",
                    chatgpt_response_status=(
                        f"RECEIVED:{q.request_id}"
                        if decision.ai_responded
                        else ("ERROR" if decision.error_message else "NOT_NEEDED")
                    ),
                    chatgpt_status="OK" if decision.ai_responded else ("ERROR" if decision.error_message else "LOCAL"),
                )

                if decision.source == "prefilled":
                    field_executions[q.question_id].update({
                        "state": "VERIFIED",
                        "fill_status": "PREFILLED",
                        "verification_status": "PREFILLED_MATCH",
                        "actual_value": str(decision.answer or ""),
                    })
                    PORTAL_STATE["fields_filled"] += 1
                    PORTAL_STATE["fields_verified"] += 1
                    PORTAL_STATE["fields_completed"] += 1
                    action_results_log.append({"field_id": q.question_id, "attempted": False, "filled": True, "verified": True, "actual_value": decision.answer, "status": "VERIFIED", "reason": "Prefilled value matches profile"})
                    _set_portal_state(step="VERIFIED", injection_status="PRE_FILLED", verification_status="PREFILLED_MATCH")
                    filled_log.append({
                        "request_id": q.request_id,
                        "field": q.question_text or q.field_label,
                        "value": decision.answer,
                        "source": "prefilled",
                        "verified": True,
                    })
                    continue

                if decision.source == "review":
                    PORTAL_STATE["fields_requiring_review"] += 1
                    _set_portal_state(
                        step="REVIEW_REQUIRED",
                        injection_status="PRESERVED_MISMATCH",
                        verification_status="REVIEW_REQUIRED",
                        last_error=decision.validation_note,
                    )
                    err_evt = record_diagnostic_event(
                        "FIELD_VALUE_MISMATCH",
                        decision.validation_note or "Prefilled value differs from profile",
                        application_run_id=run_id,
                        request_id=q.request_id,
                        level="WARNING",
                        component="answer_engine",
                        feature="field_mapping",
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        tab_url=portal_page.url,
                        question_id=q.question_id,
                        field_id=q.question_id,
                        step="FIELD_VERIFICATION",
                        status="REVIEW_REQUIRED",
                        error_code="FIELD_VALUE_MISMATCH",
                        technical_details=f"category={decision.category}; control_type={q.field_type}; uid={raw.get('uid', '')}",
                        expected_value_safe=decision.canonical_fact_key or decision.category,
                        actual_value_safe=str(decision.answer or ""),
                        recovery_action="Preserved existing DOM value and flagged field for manual review",
                        recovery_result="REVIEW_REQUIRED",
                        user_action_required="Inspect field-to-fact association and confirm the correct value before submitting.",
                    )
                    ws_hub.publish_nowait("diagnostic_event", {"event_item": err_evt})
                    action_results_log.append({"field_id": q.question_id, "attempted": False, "filled": False, "verified": False, "actual_value": decision.answer, "status": "REVIEW_REQUIRED", "reason": decision.validation_note or "Prefilled mismatch"})
                    review_log.append({
                        "request_id": q.request_id,
                        "question_id": q.question_id,
                        "question": q.question_text,
                        "reason": decision.validation_note or "Prefilled value differs from profile",
                    })
                    continue

                if decision.source == "skipped_optional":
                    _set_portal_state(step="SKIPPED_OPTIONAL", injection_status="SKIPPED", verification_status="OPTIONAL_EMPTY")
                    continue

                if decision.unresolved or not decision.answer:
                    PORTAL_STATE["fields_requiring_review"] += 1
                    if q.required:
                        PORTAL_STATE["skipped_required_fields"] += 1
                    _set_portal_state(
                        step="REVIEW_REQUIRED",
                        injection_status="SKIPPED",
                        verification_status="UNRESOLVED",
                        execution_status=f"REVIEW_REQUIRED:{q.request_id}",
                        last_error=decision.error_message or decision.validation_note,
                    )
                    reason_txt = decision.error_message or decision.validation_note or "Unresolved"
                    record_application_field_result(
                        original_question=q.question_text or q.field_label or q.placeholder,
                        answer_value="",
                        dom_readback_value="",
                        canonical_fact_key=getattr(decision, "canonical_fact_key", ""),
                        field_type=q.field_type,
                        applied_format=getattr(decision, "applied_format", ""),
                        answer_source="NEEDS_CANDIDATE_INPUT",
                        verification_status="NEEDS_CANDIDATE_INPUT",
                        confidence=decision.confidence,
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        job_url=portal_page.url,
                        question_id=q.question_id,
                        request_id=q.request_id,
                    )
                    record_pending_question(
                        q.question_text or q.field_label,
                        field_type=q.field_type,
                        available_options=q.available_options,
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        job_url=portal_page.url,
                        suggested_answer="",
                        reason=reason_txt,
                    )
                    record_event(
                        "FIELD_UNRESOLVED",
                        f"Pending question queued: {q.question_text}",
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        question_id=q.question_id,
                        request_id=q.request_id,
                    )
                    ws_hub.publish_nowait(
                        "pending_question_added",
                        {
                            "company": job_details.get("company", ""),
                            "question_id": q.question_id,
                            "question": q.question_text,
                        },
                    )
                    review_log.append({
                        "request_id": q.request_id,
                        "question_id": q.question_id,
                        "question": q.question_text,
                        "reason": reason_txt,
                    })
                    action_results_log.append({"field_id": q.question_id, "attempted": False, "filled": False, "verified": False, "actual_value": "", "status": "REVIEW_REQUIRED", "reason": reason_txt})
                    continue

                _set_portal_state(step="ANSWER_READY", execution_status=f"ANSWER_READY:{q.request_id}")
                _set_portal_state(step="TARGET_RESOLVING", execution_status=f"TARGET_RESOLVING:{q.request_id}")

                # Fill + honest verify via BasePlatformAdapter ladder (which tries Step 1..3 + saves winning portal recipe)
                _set_portal_state(step="FILLING", injection_status="LADDER", execution_status=f"FILLING:{q.request_id}")
                fill_ok, fill_err = await adapter.fill_single_field(portal_page, decision, raw)
                if fill_ok:
                    PORTAL_STATE["fields_filled"] += 1
                    _set_portal_state(step="VERIFYING", injection_status="FILLED", verification_status="CHECKING", execution_status=f"VERIFYING:{q.request_id}")
                    ver_ok, ver_info = await adapter.verify_single_field(portal_page, decision, raw)
                else:
                    ver_ok, ver_info = False, fill_err

                if ver_ok:
                    field_executions[q.question_id].update({
                        "state": "VERIFIED",
                        "fill_status": "FILLED",
                        "verification_status": "VERIFIED",
                        "actual_value": str(ver_info or decision.answer or ""),
                    })
                    PORTAL_STATE["fields_verified"] += 1
                    PORTAL_STATE["fields_completed"] += 1
                    _set_portal_state(
                        step="VERIFIED",
                        injection_status="SUCCESS",
                        verification_status="VERIFIED",
                        execution_status=f"VERIFIED:{q.request_id}",
                    )
                    if decision.answer_source == "ai_generated":
                        save_qa(
                            q.question_text or q.field_label,
                            decision.answer,
                            source=decision.source,
                            category=decision.category,
                            company=job_details.get("company", ""),
                            job_title=job_details.get("job_title", ""),
                            answer_source="ai_generated",
                            execution_status="filled_and_verified",
                            profile_version=profile_ver,
                            verification_status="verified",
                        )
                    record_application_field_result(
                        original_question=q.question_text or q.field_label or q.placeholder,
                        answer_value=decision.answer,
                        dom_readback_value=ver_info,
                        canonical_fact_key=getattr(decision, "canonical_fact_key", ""),
                        field_type=q.field_type,
                        applied_format=getattr(decision, "applied_format", ""),
                        answer_source=decision.answer_source,
                        verification_status="verified",
                        confidence=decision.confidence,
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        job_url=portal_page.url,
                        question_id=q.question_id,
                        request_id=q.request_id,
                    )
                    ws_hub.publish_nowait(
                        "field_verified",
                        {
                            "portal": adapter.platform_name,
                            "company": job_details.get("company", ""),
                            "question_id": q.question_id,
                            "request_id": q.request_id,
                            "verified": True,
                            "fields_verified": PORTAL_STATE["fields_verified"],
                            "questions_detected": PORTAL_STATE["questions_detected"],
                        },
                    )
                    filled_log.append({
                        "request_id": q.request_id,
                        "field": q.question_text or q.field_label,
                        "value": decision.answer,
                        "source": decision.source,
                        "answer_source": decision.answer_source,
                        "verified": True,
                        "actual": ver_info,
                    })
                    action_results_log.append({"field_id": q.question_id, "attempted": True, "filled": True, "verified": True, "actual_value": ver_info, "status": "VERIFIED", "reason": ""})
                    if q.question_id in field_executions:
                        field_executions[q.question_id].update({
                            "state": "READBACK_VERIFIED",
                            "actual_value": str(ver_info or ""),
                            "fill_status": "FILLED",
                            "verification_status": "VERIFIED",
                        })
                    record_diagnostic_event(
                        "FIELD_VERIFIED",
                        f"Verified {q.question_text or q.field_label} = '{ver_info}'",
                        application_run_id=run_id,
                        request_id=q.request_id,
                        level="SUCCESS",
                        component="adapter",
                        feature="autofill",
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        tab_url=portal_page.url,
                        question_id=q.question_id,
                        field_id=q.question_id,
                        step="DOM_READBACK",
                        status="VERIFIED",
                        expected_value_safe=str(decision.answer or ""),
                        actual_value_safe=str(ver_info or ""),
                    )
                else:
                    PORTAL_STATE["fields_failed"] += 1
                    if q.required:
                        PORTAL_STATE["skipped_required_fields"] += 1
                    reason = fill_err or f"Verification failed: {ver_info}"
                    record_application_field_result(
                        original_question=q.question_text or q.field_label or q.placeholder,
                        answer_value=decision.answer,
                        dom_readback_value=ver_info,
                        canonical_fact_key=getattr(decision, "canonical_fact_key", ""),
                        field_type=q.field_type,
                        applied_format=getattr(decision, "applied_format", ""),
                        answer_source=decision.answer_source,
                        verification_status="failed",
                        confidence=decision.confidence,
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        job_url=portal_page.url,
                        question_id=q.question_id,
                        request_id=q.request_id,
                    )
                    _set_portal_state(
                        step="FAILED",
                        injection_status="FAILED" if not fill_ok else "FILLED_UNVERIFIED",
                        verification_status="FAILED",
                        execution_status=f"FAILED:{q.request_id}",
                        last_error=reason,
                    )
                    fail_evt = record_diagnostic_event(
                        "FIELD_FAILED",
                        reason,
                        application_run_id=run_id,
                        request_id=q.request_id,
                        level="ERROR",
                        component="adapter",
                        feature="field_fill",
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        tab_url=portal_page.url,
                        question_id=q.question_id,
                        field_id=q.question_id,
                        step="BROWSER_INTERACTION" if not fill_ok else "DOM_READBACK",
                        status="FAILED",
                        error_code="STALE_LOCATOR" if "stale" in reason.lower() or "missing" in reason.lower() else "FIELD_VERIFICATION_FAILED",
                        technical_details=f"control_type={q.field_type}; uid={raw.get('uid', '')}; fill_ok={fill_ok}",
                        expected_value_safe=str(decision.answer or ""),
                        actual_value_safe=str(ver_info or ""),
                        recovery_action="Queued question in pending_questions for retry or manual review",
                        recovery_result="QUEUED",
                        user_action_required="Re-scan the form or complete this field manually before submitting.",
                    )
                    ws_hub.publish_nowait("diagnostic_event", {"event_item": fail_evt})
                    action_results_log.append({"field_id": q.question_id, "attempted": True, "filled": bool(fill_ok), "verified": False, "actual_value": str(ver_info or ""), "status": "FAILED", "reason": reason})
                    if q.question_id in field_executions:
                        field_executions[q.question_id].update({
                            "state": "FAILED",
                            "actual_value": str(ver_info or ""),
                            "fill_status": "FILLED" if fill_ok else "FAILED",
                            "verification_status": "FAILED",
                            "failure_stage": "DOM_READBACK" if fill_ok else "BROWSER_FILL",
                            "failure_reason": reason,
                        })
                    record_pending_question(
                        q.question_text or q.field_label,
                        field_type=q.field_type,
                        available_options=q.available_options,
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        job_url=portal_page.url,
                        suggested_answer=decision.answer,
                        reason=reason,
                    )
                    record_event(
                        "FIELD_FAILED",
                        f"{q.request_id} verification failed: {reason}",
                        portal=adapter.platform_name,
                        company=job_details.get("company", ""),
                        job_title=job_details.get("job_title", title),
                        question_id=q.question_id,
                        request_id=q.request_id,
                    )
                    failed_log.append({
                        "request_id": q.request_id,
                        "question_id": q.question_id,
                        "question": q.question_text,
                        "reason": reason,
                    })
                    diag_counts["failed"] += 1
                    failed_details.append({
                        "original_question": q.question_text or q.field_label,
                        "detected_field_type": q.field_type,
                        "semantic_category": decision.category,
                        "evidence_used": getattr(decision, "canonical_fact_key", ""),
                        "proposed_answer": decision.answer,
                        "actual_dom_value": ver_info,
                        "failure_reason": reason,
                        "retry_count": len(raw.get("_steps_attempted") or []),
                    })

            page_errors = await _scan_page_errors(portal_page)
            failed_uids = [
                raw_by_id.get(f["question_id"], {}).get("uid", "")
                for f in failed_log
                if raw_by_id.get(f["question_id"], {}).get("uid")
            ]
            for pe in page_errors:
                if pe.get("uid") and pe["uid"] not in failed_uids:
                    failed_uids.append(pe["uid"])
            await _outline_failed_uids(portal_page, failed_uids)

            has_any_errors = bool(PORTAL_STATE["fields_failed"] > 0 or len(page_errors) > 0 or PORTAL_STATE["skipped_required_fields"] > 0)

            if auto_click_next and not has_any_errors:
                next_btn = portal_page.locator(
                    "button[data-automation-id='bottom-navigation-next-button'], "
                    "button:has-text('Save and Continue'), button:has-text('NEXT'), button:has-text('Next')"
                ).first
                if await next_btn.count() > 0 and await next_btn.is_visible() and not await next_btn.is_disabled():
                    btn_label = (await next_btn.inner_text()).strip().lower()
                    if "submit" not in btn_label and "cancel" not in btn_label and "back" not in btn_label:
                        await next_btn.click()
                        await asyncio.sleep(2.0)

            btn_hl = await _highlight_semi_auto_button(portal_page, has_errors=has_any_errors) if semi_auto else {
                "submit_highlighted": False,
                "step_highlighted": False,
                "kind": "none",
                "text": "",
                "reason": "",
            }
            submit_highlighted = bool(btn_hl.get("submit_highlighted"))
            step_highlighted = bool(btn_hl.get("step_highlighted"))
            _recompute_portal_counters(field_executions)

            if has_any_errors:
                final_step = "NEEDS_ATTENTION"
                exec_status = (
                    f"NEEDS ATTENTION: {PORTAL_STATE['fields_failed']} failed, {len(page_errors)} error(s)"
                )
            elif PORTAL_STATE["fields_requiring_review"] > 0:
                final_step = "REVIEW_REQUIRED"
                exec_status = f"REVIEW_REQUIRED: {PORTAL_STATE['fields_verified']}/{PORTAL_STATE['questions_detected']} verified"
            else:
                final_step = "COMPLETED"
                exec_prefix = "READY FOR SUBMIT" if (semi_auto and submit_highlighted) else final_step
                exec_status = f"{exec_prefix}: {PORTAL_STATE['fields_verified']}/{PORTAL_STATE['questions_detected']} verified"

            err_messages = [pe["message"] for pe in page_errors]
            failed_reasons = [f["reason"] for f in failed_log]
            diag_counts["filled_ok"] = PORTAL_STATE["fields_filled"]
            diag_counts["verified_ok"] = PORTAL_STATE["fields_verified"]

            # Independent phone & country-code verification status
            cc_items = [x for x in filled_log if "country code" in (x.get("field") or "").lower()]
            cc_fails = [x for x in failed_log if "country code" in (x.get("question") or "").lower() or "country code" in (x.get("reason") or "").lower()]
            ph_items = [x for x in filled_log if (x.get("field") or "").lower() in ("phone", "phone number", "mobile", "mobile number")]
            ph_fails = [x for x in failed_log if (x.get("question") or "").lower() in ("phone", "phone number", "mobile", "mobile number")]
            cc_verified = True if cc_items and not cc_fails else (False if cc_fails else None)
            ph_verified = True if ph_items and not ph_fails else (False if ph_fails else None)
            phone_summary = []
            if cc_verified is True:
                phone_summary.append(f"Country code: {cc_items[0].get('actual') or 'India (+91)'} — VERIFIED")
            elif cc_verified is False:
                phone_summary.append(f"Country code: NEEDS ATTENTION ({cc_fails[0].get('reason', 'mismatch')})")
            if ph_verified is True:
                phone_summary.append(f"Phone number: {ph_items[0].get('actual') or ph_items[0].get('value')} — VERIFIED")
            elif ph_verified is False:
                phone_summary.append(f"Phone number: NEEDS ATTENTION ({ph_fails[0].get('reason', 'mismatch')})")

            browser_fill_ms = round((_time.perf_counter() - _t_fill0) * 1000.0, 2)
            batch_stats = getattr(engine, "last_batch_stats", {}) or {}
            diagnostics = {
                **diag_counts,
                "failed_details": failed_details,
                "country_code_verified": cc_verified,
                "phone_number_verified": ph_verified,
                "phone_summary": phone_summary,
                "ai_batch_requests": batch_stats.get("ai_batch_requests", 0),
                "locally_resolved": batch_stats.get("locally_resolved", 0),
                "sent_to_ai": batch_stats.get("sent_to_ai", 0),
                "ai_answered": batch_stats.get("ai_answered", 0),
                "timing_ms": {
                    "extraction_ms": extraction_ms,
                    "local_resolution_ms": batch_stats.get("local_resolution_ms", 0.0),
                    "ai_batch_ms": batch_stats.get("ai_batch_ms", 0.0),
                    "validation_ms": batch_stats.get("validation_ms", 0.0),
                    "browser_fill_ms": browser_fill_ms,
                },
                "field_registry": {
                    q.question_id: {
                        "question": q.question_text or q.field_label,
                        "semantic_category": decisions_by_qid[q.question_id].category if q.question_id in decisions_by_qid else "",
                        "control_type": q.field_type,
                        "locator_uid": (raw_by_id.get(q.question_id) or {}).get("uid", ""),
                        "answer": decisions_by_qid[q.question_id].answer if q.question_id in decisions_by_qid else "",
                        "status": decisions_by_qid[q.question_id].verification_status if q.question_id in decisions_by_qid else "SKIPPED",
                    }
                    for q in questions
                },
            }
            _set_portal_state(
                step=final_step,
                execution_status=exec_status,
                page_errors=err_messages,
                diagnostics=diagnostics,
            )

            return {
                "status": "filled",
                "run_id": run_id,
                "actions": actions_log,
                "action_results": action_results_log,
                "field_executions": list(field_executions.values()),
                "platform": adapter.platform_name,
                "portal_hint": portal_hint or adapter.platform_name,
                "snapshot_reconciliation": reconciliation,
                "diagnostics": diagnostics,
                "semi_auto_paused": bool(semi_auto and submit_highlighted and not has_any_errors),
                "submit_highlighted": submit_highlighted,
                "step_highlighted": step_highlighted,
                "highlighted_button_kind": btn_hl.get("kind", "none"),
                "highlighted_button_text": btn_hl.get("text", ""),
                "highlighted_button_reason": btn_hl.get("reason", ""),
                "has_errors": has_any_errors,
                "page_errors": err_messages,
                "failed_uids": failed_uids,
                "failed_reasons": failed_reasons,
                "page_title": job_details.get("job_title", title),
                "company": job_details.get("company", ""),
                "url": portal_page.url,
                "resume_selected": resume_info["filename"],
                "resume_uploaded": bool(upload_res.get("uploaded")),
                "questions_detected": PORTAL_STATE["questions_detected"],
                "filled_count": PORTAL_STATE["fields_verified"],
                "fields_completed": PORTAL_STATE["fields_completed"],
                "failed_count": PORTAL_STATE["fields_failed"],
                "review_count": PORTAL_STATE["fields_requiring_review"],
                "details": filled_log,
                "failed": failed_log,
                "review_required": review_log,
                "state": dict(PORTAL_STATE),
            }
    except Exception as exc:
        _set_portal_state(step="ERROR", execution_status="EXCEPTION", last_error=str(exc))
        return {"status": "error", "message": str(exc), "state": dict(PORTAL_STATE)}


async def fill_workday_or_portal_page(
    target_url: str = "",
    auto_click_next: bool = False,
    use_chatgpt_fallback: bool = True,
    semi_auto: bool = True,
) -> dict:
    return await run_portal_autofill(
        target_url=target_url,
        auto_click_next=auto_click_next,
        use_chatgpt_fallback=use_chatgpt_fallback,
        semi_auto=semi_auto,
    )


def log_workday_submission(
    company: str,
    job_title: str,
    location: str,
    job_url: str,
    resume_used: str,
):
    """Logs a completed Workday/company portal application to SQLite + Google Sheet."""
    log_job(
        title=job_title,
        company=company,
        location=location or "Remote / Hybrid",
        url=job_url,
        status="APPLIED",
        qa_pairs=[{"q": "Platform", "a": f"Workday / Company Portal ({resume_used})"}],
        sync_sheet=True,
    )
