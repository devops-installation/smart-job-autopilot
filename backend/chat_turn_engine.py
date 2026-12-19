import asyncio
import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlparse
from playwright.async_api import BrowserContext, Frame, Page

from ai_chat_bridge import validate_response_for_request
from db import compute_profile_version, get_relevant_cached_answer, log_job, record_event, record_pending_question, save_qa
from engine.ai_engine import build_chat_turn_prompt, query_shared_ai
from engine.answer_engine import SharedAnswerEngine
from engine.answer_validator import validate_answer
from engine.models import NormalizedQuestion
from engine.question_analyzer import is_location_choice_question, match_preferred_location_option
from event_bus import ws_hub

BACKEND_DIR = Path(__file__).resolve().parent
REPO_DIR = BACKEND_DIR.parent
CHAT_TURN_JS_PATH = REPO_DIR / "chrome-extension" / "chat_turn.js"
CONFIG_PATH = BACKEND_DIR / "config.json"
PORTALS_PATH = BACKEND_DIR / "portals.json"
PROFILE_PATH = BACKEND_DIR / "profile_data.json"
DEBUG_LOGS_DIR = REPO_DIR / "logs" / "debug"


def load_engine_config(overrides: Dict[str, Any] | None = None) -> Dict[str, Any]:
    base = {
        "on_no_matching_location": "skip",
        "pause_before_chat_save": False,
        "max_turns_per_job": 15,
        "ai_timeout_sec": 90,
        "turn_reaction_timeout_sec": 15,
        "overlay_watch_timeout_sec": 10,
        "focus_ai_tab": False,
    }
    if CONFIG_PATH.exists():
        try:
            base.update(json.loads(CONFIG_PATH.read_text(encoding="utf-8")))
        except Exception:
            pass
    if overrides:
        base.update(overrides)
    return base


def load_portals_config() -> Dict[str, Any]:
    if PORTALS_PATH.exists():
        try:
            return json.loads(PORTALS_PATH.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {"default_outcomes": {}, "portals": {}}


def _outcome_terms(portals_cfg: Dict[str, Any], portal_name: str, key: str) -> List[str]:
    defaults = (portals_cfg.get("default_outcomes") or {}).get(key, [])
    specific = ((portals_cfg.get("portals") or {}).get(portal_name, {}) or {}).get(key, [])
    return list(dict.fromkeys([str(x).lower() for x in (specific + defaults) if x]))


def _matches_any_phrase(text_lower: str, phrases: List[str]) -> bool:
    return any(p in text_lower for p in phrases)


async def inject_chat_turn_script(target: Page | Frame) -> None:
    if not CHAT_TURN_JS_PATH.exists():
        return
    try:
        already = await target.evaluate("() => Boolean(window.__AUTOPILOT_CHAT_TURN__)")
    except Exception:
        already = False
    if not already:
        script_src = CHAT_TURN_JS_PATH.read_text(encoding="utf-8")
        await target.evaluate(script_src)


async def find_overlay_across_frames(page: Page) -> Tuple[Optional[Frame | Page], Optional[Dict[str, Any]]]:
    """Scan main page, open shadow roots (via chat_turn.js), and child iframes for an active overlay."""
    targets: List[Any] = [page]
    for fr in page.frames:
        if fr != page.main_frame and not fr.is_detached():
            targets.append(fr)

    for tgt in targets:
        try:
            await inject_chat_turn_script(tgt)
            turn = await tgt.evaluate("() => window.__AUTOPILOT_CHAT_TURN__?.readCurrentChatTurn?.()")
            if turn and isinstance(turn, dict):
                return tgt, turn
        except Exception:
            continue
    return None, None


async def has_active_overlay(page: Page) -> bool:
    tgt, turn = await find_overlay_across_frames(page)
    return tgt is not None and turn is not None


async def _collect_all_frames_text(job_page: Page) -> str:
    """Collect visible text across main document, child iframes, and open shadow roots."""
    chunks: List[str] = []
    for fr in job_page.frames:
        if fr.is_detached():
            continue
        try:
            chunks.append(await fr.locator("body").inner_text(timeout=1000))
        except Exception:
            pass
    try:
        shadow_txt = await job_page.evaluate("""() => {
            const out = [];
            const walk = (root) => {
                for (const el of root.querySelectorAll('*')) {
                    if (el.shadowRoot) {
                        out.push(el.shadowRoot.textContent || '');
                        walk(el.shadowRoot);
                    }
                }
            };
            walk(document);
            return out.join(' ');
        }""")
        if shadow_txt:
            chunks.append(shadow_txt)
    except Exception:
        pass
    return "\n".join(chunks).lower()


async def save_debug_capture(
    page: Page,
    target_frame: Frame | Page | None = None,
    turn_snap: Dict[str, Any] | None = None,
    reason: str = "debug",
    extension_capture: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    DEBUG_LOGS_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    base = re.sub(r"[^a-zA-Z0-9_-]+", "_", reason)[:32] or "popup"
    json_path = DEBUG_LOGS_DIR / f"{base}_{ts}.json"
    png_path = DEBUG_LOGS_DIR / f"{base}_{ts}.png"

    capture_data = (
        extension_capture
        if (extension_capture and (extension_capture.get("found") or extension_capture.get("page_found")))
        else None
    )
    if capture_data is None:
        tgt = target_frame or page
        try:
            await inject_chat_turn_script(tgt)
            capture_data = await tgt.evaluate("() => window.__AUTOPILOT_CHAT_TURN__?.captureOverlayDebug?.()")
        except Exception:
            capture_data = None
    if not capture_data or not capture_data.get("found"):
        _, found_turn = await find_overlay_across_frames(page)
        if found_turn and turn_snap is None:
            turn_snap = found_turn

    page_html = (capture_data or {}).get("page_html", "")
    page_snapshot = (capture_data or {}).get("page_snapshot")
    if not (capture_data and capture_data.get("found")) and not page_html:
        try:
            page_html = await page.evaluate("""() => {
                const origFields = document.querySelectorAll('input, textarea, select');
                const clone = document.documentElement.cloneNode(true);
                const cloneFields = clone.querySelectorAll('input, textarea, select');
                for (let i = 0; i < Math.min(origFields.length, cloneFields.length); i++) {
                    const orig = origFields[i];
                    const cl = cloneFields[i];
                    const t = (orig.type || '').toLowerCase();
                    if (t === 'checkbox' || t === 'radio') {
                        if (orig.checked) cl.setAttribute('checked', '');
                        else cl.removeAttribute('checked');
                    } else if (orig.tagName === 'TEXTAREA') {
                        cl.textContent = orig.value || '';
                    } else if (orig.tagName === 'SELECT') {
                        Array.from(cl.options || []).forEach((o, oi) => {
                            if (orig.options[oi]?.selected) o.setAttribute('selected', '');
                            else o.removeAttribute('selected');
                        });
                    } else if (t !== 'file' && t !== 'password') {
                        if (orig.value) cl.setAttribute('value', orig.value);
                    }
                }
                clone.querySelectorAll('script, noscript, iframe').forEach(el => el.remove());
                clone.querySelectorAll('svg').forEach(svg => {
                    if ((svg.outerHTML || '').length > 2000) svg.innerHTML = '';
                });
                let html = clone.outerHTML || '';
                if (html.length > 600 * 1024) {
                    const body = document.body ? document.body.cloneNode(true) : clone;
                    body.querySelectorAll('script, noscript, iframe').forEach(el => el.remove());
                    html = body.outerHTML.slice(0, 600 * 1024);
                }
                return html;
            }""")
        except Exception:
            page_html = ""

    screenshot_saved = False
    try:
        tgt_shot = target_frame or page
        overlay_loc = tgt_shot.locator("[data-autopilot-active-overlay='true']").first
        if await overlay_loc.count() > 0:
            await overlay_loc.screenshot(path=str(png_path), timeout=4000)
            screenshot_saved = True
    except Exception:
        pass

    if not screenshot_saved:
        try:
            await page.screenshot(path=str(png_path), timeout=5000)
            screenshot_saved = True
        except Exception:
            screenshot_saved = False

    turn_obj = (capture_data or {}).get("turn") or turn_snap
    overlay_found = bool((capture_data or {}).get("found") or turn_obj)
    payload = {
        "captured_at": datetime.now().isoformat(),
        "url": page.url,
        "reason": reason,
        "mode": "overlay" if overlay_found else "page_form",
        "screenshot": str(png_path) if screenshot_saved else "",
        "overlay_found": overlay_found,
        "page_captured": bool(page_html),
        "turn_snapshot": turn_obj,
        "page_snapshot": page_snapshot,
        "stamped_fields": (capture_data or {}).get("stamped_fields", []),
        "failed_fields_html": (capture_data or {}).get("failed_fields_html", []),
        "ladder_outcomes": (capture_data or {}).get("ladder_outcomes", []),
        "errors": (capture_data or {}).get("errors", []),
        "overlay_html": (capture_data or {}).get("html", ""),
        "page_html": page_html,
    }
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {
        "status": "ok",
        "file": str(json_path),
        "screenshot": payload["screenshot"],
        "overlay_found": payload["overlay_found"],
        "page_captured": payload["page_captured"],
        "mode": payload["mode"],
    }


async def watch_apply_outcome(
    context: BrowserContext,
    job_page: Page,
    before_pages: List[Page],
    apply_locator: Any = None,
    portal_name: str = "naukri",
    cfg_overrides: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """
    Watch up to 10s after clicking Apply for:
    - active overlay/drawer (across document, iframes, open shadow roots)
    - applied confirmation text
    - already applied notice
    - external redirect tab/domain (closes extra tab)
    - login/captcha wall
    Retries Apply click once on 10s timeout, then captures debug screenshot & returns failed.
    """
    cfg = load_engine_config(cfg_overrides)
    portals_cfg = load_portals_config()
    timeout_sec = float(cfg.get("overlay_watch_timeout_sec", 10))
    origin_host = urlparse(job_page.url).netloc.lower()

    applied_terms = _outcome_terms(portals_cfg, portal_name, "applied_texts")
    already_terms = _outcome_terms(portals_cfg, portal_name, "already_applied_texts")
    login_terms = _outcome_terms(portals_cfg, portal_name, "login_wall_texts")

    async def _poll_once(max_sec: float) -> Dict[str, Any] | None:
        deadline = asyncio.get_event_loop().time() + max_sec
        before_set = {id(p) for p in before_pages}

        while asyncio.get_event_loop().time() < deadline:
            # 1. External new tab check
            for pg in list(context.pages):
                if id(pg) not in before_set and not pg.is_closed():
                    new_host = urlparse(pg.url).netloc.lower()
                    if new_host and origin_host and new_host != origin_host and not any(
                        dom in new_host for dom in ((portals_cfg.get("portals") or {}).get(portal_name, {}).get("domains") or [])
                    ):
                        ext_url = pg.url
                        try:
                            await pg.close()
                        except Exception:
                            pass
                        return {"outcome": "external_redirect", "reason": f"External redirect to {ext_url}"}

            if job_page.is_closed():
                return {"outcome": "failed", "reason": "Job tab closed unexpectedly"}

            # 2. Same-tab external redirect
            cur_host = urlparse(job_page.url).netloc.lower()
            if origin_host and cur_host and cur_host != origin_host:
                return {"outcome": "external_redirect", "reason": f"Navigated away to external host {cur_host}"}

            # 3. Check page & frames for overlay pop-up first
            tgt_frame, turn = await find_overlay_across_frames(job_page)
            if tgt_frame is not None and turn is not None:
                if turn.get("fields"):
                    return {"outcome": "overlay", "target": tgt_frame, "turn": turn}
                ov_low = (turn.get("overlay_text") or "").lower()
                if _matches_any_phrase(ov_low, login_terms):
                    return {"outcome": "needs_login", "reason": "Login/captcha wall inside overlay"}
                if _matches_any_phrase(ov_low, applied_terms):
                    return {"outcome": "applied", "reason": "Success text displayed in overlay"}

            # 4. Page & iframe & shadow DOM status checks
            body_low = await _collect_all_frames_text(job_page)
            if _matches_any_phrase(body_low, login_terms):
                return {"outcome": "needs_login", "reason": "Login/captcha wall detected"}
            if _matches_any_phrase(body_low, already_terms):
                return {"outcome": "already_applied", "reason": "Already applied"}
            if _matches_any_phrase(body_low, applied_terms):
                return {"outcome": "applied", "reason": "Success confirmation shown on page"}

            await asyncio.sleep(0.35)
        return None

    hit = await _poll_once(timeout_sec)
    if hit:
        return hit

    # Nothing appeared after timeout -> click Apply once more as specified
    if apply_locator is not None:
        try:
            if await apply_locator.count() > 0 and await apply_locator.is_visible():
                await apply_locator.click(timeout=3000)
                hit2 = await _poll_once(min(4.0, timeout_sec))
                if hit2:
                    return hit2
        except Exception:
            pass

    dbg = await save_debug_capture(job_page, reason=f"apply_timeout_{portal_name}")
    return {"outcome": "failed", "reason": "No overlay or confirmation within timeout", "debug": dbg}


def _match_text_to_option_ids(answer_text: str, options: List[Dict[str, Any]], pick: str = "exactly_one") -> List[Dict[str, Any]]:
    raw = (answer_text or "").strip()
    if not raw or not options:
        return []

    by_id = {str(o.get("id") or o.get("option_id")).lower(): o for o in options}
    # Check explicit option IDs like 'o1' or 'o1, o3'
    tokens = [t.strip().lower() for t in re.split(r"[,;\s]+", raw) if t.strip()]
    id_matches = [by_id[t] for t in tokens if t in by_id]
    if id_matches:
        return id_matches if pick == "multiple" else id_matches[:1]

    # Otherwise loose text match against option labels
    ans_low = raw.lower()
    exact = [o for o in options if (o.get("text") or "").strip().lower() == ans_low]
    if exact:
        return exact[:1] if pick != "multiple" else exact

    partial = [o for o in options if ans_low in (o.get("text") or "").lower() or (o.get("text") or "").lower() in ans_low]
    if partial:
        return partial[:1] if pick != "multiple" else partial
    return []


async def decide_turn_answer(
    turn_field: Dict[str, Any],
    profile_data: Dict[str, Any],
    job_summary: Dict[str, Any],
    context: Optional[BrowserContext],
    request_id: str,
    preferred_ai: str = "chatgpt",
    cfg: Dict[str, Any] | None = None,
    error_feedback: str = "",
) -> Dict[str, Any]:
    """
    Step C single-turn decision resolver:
      1. Location matching via preferred_locations (skip if no match & policy=skip)
      2. Profile/rules/SQLite qa_bank lookup via SharedAnswerEngine(use_ai=False)
      3. Isolated single-turn AI prompt (1 retry on bad/mismatched reply)
    """
    cfg = cfg or load_engine_config()
    personal = profile_data.get("personal", {})
    q_text = (turn_field.get("question") or turn_field.get("question_text") or "").strip()
    ftype = turn_field.get("type") or turn_field.get("field_type") or "short_text"
    options = turn_field.get("options") or []
    constraints = turn_field.get("constraints") or {}
    pick_mode = constraints.get("pick") or "exactly_one"

    # 1. Location / relocation choice matching BEFORE any AI call
    if options and is_location_choice_question(q_text):
        pref_locs = [str(x).strip() for x in personal.get("preferred_locations", []) if str(x).strip()]
        matched_loc = match_preferred_location_option(options, pref_locs)
        if matched_loc:
            return {
                "action": "fill",
                "answer_text": matched_loc["text"],
                "option_ids": [matched_loc["id"]],
                "source": "profile_location",
                "used_ai": False,
                "request_id": request_id,
            }
        policy = (cfg.get("on_no_matching_location") or "skip").lower()
        if policy == "skip":
            return {
                "action": "skip",
                "status": "SKIPPED_NO_MATCHING_OPTION",
                "reason": f"No matching preferred_locations option for: {q_text}",
                "used_ai": False,
                "request_id": request_id,
            }

    # Map normalized turn field to SharedAnswerEngine type for profile/SQLite checks
    engine_ftype = (
        "radio"
        if ftype == "single_choice"
        else ("checkbox" if ftype == "multi_choice" else ("textarea" if ftype == "long_text" else ftype))
    )
    opt_labels = [o["text"] for o in options if o.get("text")]

    norm_q = NormalizedQuestion(
        platform=job_summary.get("platform", "generic"),
        company=job_summary.get("company", ""),
        job_title=job_summary.get("job_title", ""),
        job_description=job_summary.get("job_description", ""),
        question_id=turn_field.get("field_id", "t1"),
        question_text=q_text,
        field_label=q_text,
        field_type=engine_ftype,
        available_options=opt_labels,
        required=True,
        question_number=int(job_summary.get("turn_number", 1)),
        request_id=request_id,
        selector_metadata={"constraints": constraints},
    )

    # First check Profile/Rules + SQLite (ONLY if no prior validation error_feedback forced AI retry)
    engine = SharedAnswerEngine(PROFILE_PATH)
    if not error_feedback:
        profile_ver = compute_profile_version(PROFILE_PATH)
        cached_hit = get_relevant_cached_answer(
            q_text,
            profile_version=profile_ver,
            available_options=opt_labels or None,
        )
        if cached_hit and cached_hit.get("answer"):
            cached_val = cached_hit["answer"]
            if options:
                matched = _match_text_to_option_ids(cached_val, options, pick=pick_mode)
                if matched:
                    return {
                        "action": "fill",
                        "answer_text": ", ".join(o["text"] for o in matched),
                        "option_ids": [o["id"] for o in matched],
                        "source": "sqlite_db",
                        "used_ai": False,
                        "request_id": request_id,
                    }
            else:
                ok_c, clean_c, _ = validate_answer(norm_q, cached_val)
                if ok_c and clean_c:
                    return {
                        "action": "fill",
                        "answer_text": clean_c,
                        "option_ids": [],
                        "source": "sqlite_db",
                        "used_ai": False,
                        "request_id": request_id,
                    }

        local_dec = await engine.decide(norm_q, context=None, use_ai=False, preferred_ai=preferred_ai)
        if not local_dec.unresolved and local_dec.answer:
            if options:
                matched = _match_text_to_option_ids(local_dec.answer, options, pick=pick_mode)
                if matched:
                    choice_txt = ", ".join(o["text"] for o in matched)
                    save_qa(q_text, choice_txt, source=local_dec.source, answer_source="profile_verified", profile_version=profile_ver)
                    return {
                        "action": "fill",
                        "answer_text": choice_txt,
                        "option_ids": [o["id"] for o in matched],
                        "source": local_dec.source,
                        "used_ai": False,
                        "request_id": request_id,
                    }
            else:
                save_qa(q_text, local_dec.answer, source=local_dec.source, answer_source="profile_verified", profile_version=profile_ver)
                return {
                    "action": "fill",
                    "answer_text": local_dec.answer,
                    "option_ids": [],
                    "source": local_dec.source,
                    "used_ai": False,
                    "request_id": request_id,
                }

    # 3. Single-turn AI tab call (max 1 retry on mismatched request ID or invalid output)
    if context is None:
        return {
            "action": "error",
            "reason": "AI browser context unavailable for unresolved turn",
            "used_ai": False,
            "request_id": request_id,
        }

    feedback = error_feedback
    profile_ver = compute_profile_version(PROFILE_PATH)
    last_err = ""
    for attempt in range(2):
        prompt = build_chat_turn_prompt(
            turn_field=turn_field,
            profile_data=profile_data,
            job_summary=job_summary,
            request_id=request_id,
            error_feedback=feedback,
        )
        res = await query_shared_ai(
            context=context,
            prompt=prompt,
            request_id=request_id,
            single_line=(ftype != "long_text"),
            preferred=preferred_ai,
            timeout_sec=int(cfg.get("ai_timeout_sec", 90)),
            retries=0,
            focus_ai_tab=bool(cfg.get("focus_ai_tab", False)),
        )
        if res.request_id and res.request_id != request_id:
            last_err = f"Mismatched request ID {res.request_id} (expected {request_id})"
            feedback = last_err
            continue
        id_ok, id_err = validate_response_for_request(res.text or "", request_id)
        if not id_ok:
            last_err = id_err
            feedback = last_err
            continue
        if not res.ok or not res.text:
            last_err = res.error or "Empty AI reply"
            feedback = last_err
            continue

        reply_raw = res.text.strip()
        if reply_raw.lower() == "skip":
            return {
                "action": "skip",
                "status": "SKIPPED_AI_HONESTY",
                "reason": f"AI replied 'skip' for: {q_text}",
                "used_ai": True,
                "request_id": request_id,
            }

        if options:
            matched = _match_text_to_option_ids(reply_raw, options, pick=pick_mode)
            if not matched:
                last_err = f"AI option '{reply_raw}' did not match any valid option ID or label"
                feedback = last_err
                continue
            choice_txt = ", ".join(o["text"] for o in matched)
            save_qa(
                q_text,
                choice_txt,
                source=res.provider or "chatgpt",
                answer_source="ai_generated",
                company=job_summary.get("company", ""),
                job_title=job_summary.get("job_title", ""),
                profile_version=profile_ver,
                verification_status="verified",
            )
            return {
                "action": "fill",
                "answer_text": choice_txt,
                "option_ids": [o["id"] for o in matched],
                "source": res.provider or "chatgpt",
                "used_ai": True,
                "request_id": request_id,
            }

        ok_v, clean_v, note_v = validate_answer(norm_q, reply_raw)
        if not ok_v:
            last_err = note_v or f"Invalid answer '{reply_raw}'"
            feedback = last_err
            continue

        save_qa(
            q_text,
            clean_v,
            source=res.provider or "chatgpt",
            answer_source="ai_generated",
            company=job_summary.get("company", ""),
            job_title=job_summary.get("job_title", ""),
            profile_version=profile_ver,
            verification_status="verified",
        )
        return {
            "action": "fill",
            "answer_text": clean_v,
            "option_ids": [],
            "source": res.provider or "chatgpt",
            "used_ai": True,
            "request_id": request_id,
        }

    return {
        "action": "error",
        "reason": last_err or "AI turn resolution failed after retry",
        "used_ai": True,
        "request_id": request_id,
    }


async def fill_and_verify_turn(target: Page | Frame, turn_snap: Dict[str, Any], decision: Dict[str, Any]) -> Tuple[bool, str]:
    await inject_chat_turn_script(target)
    field = (turn_snap.get("fields") or [None])[0]
    if not field:
        return False, "No active field in turn"

    opt_ids = decision.get("option_ids") or []
    if opt_ids:
        for oid in opt_ids:
            ok = False
            for _attempt in range(2):
                loc = target.locator(f"[data-autopilot-turn-opt='{oid}']").first
                try:
                    if await loc.count() > 0:
                        await loc.scroll_into_view_if_needed(timeout=2000)
                        await loc.click(timeout=3000)
                    else:
                        await target.evaluate("(id) => window.__AUTOPILOT_CHAT_TURN__.clickTurnOption(id)", oid)
                except Exception:
                    await target.evaluate("(id) => window.__AUTOPILOT_CHAT_TURN__.clickTurnOption(id)", oid)
                await asyncio.sleep(0.2)
                if await target.evaluate("(id) => window.__AUTOPILOT_CHAT_TURN__.verifyTurnOption(id)", oid):
                    ok = True
                    break
            if not ok:
                return False, f"Option {oid} verification failed after retry"
        return True, decision.get("answer_text", "")

    val = decision.get("answer_text", "")
    for _attempt in range(2):
        ctrl = target.locator("[data-autopilot-turn-ctrl='t1']").first
        try:
            tag = await ctrl.evaluate("(n) => n.tagName.toLowerCase()") if await ctrl.count() > 0 else ""
            if tag == "select":
                try:
                    await ctrl.select_option(label=val)
                except Exception:
                    await target.evaluate("(v) => window.__AUTOPILOT_CHAT_TURN__.setTurnTextValue(v)", val)
            elif tag in ("input", "textarea"):
                await ctrl.click(timeout=2000)
                await ctrl.fill(str(val))
                await ctrl.evaluate("(n) => { n.dispatchEvent(new Event('input', {bubbles:true})); n.dispatchEvent(new Event('change', {bubbles:true})); }")
            else:
                await target.evaluate("(v) => window.__AUTOPILOT_CHAT_TURN__.setTurnTextValue(v)", val)
        except Exception:
            await target.evaluate("(v) => window.__AUTOPILOT_CHAT_TURN__.setTurnTextValue(v)", val)
        await asyncio.sleep(0.2)
        ver = await target.evaluate("(v) => window.__AUTOPILOT_CHAT_TURN__.verifyTurnTextValue(v)", val)
        if ver and ver.get("ok"):
            return True, ver.get("actual", val)
    return False, f"Text verification failed for '{val}'"


async def wait_and_click_step_save(
    target: Page | Frame,
    turn_snap: Dict[str, Any],
    pause_before_chat_save: bool = False,
) -> Tuple[str, str]:
    """
    Find lowest wide Save/Send/Next/Continue/Submit/Done button inside overlay (even if disabled at scan time),
    wait up to 3s until enabled (or color/opacity changes), then click it (or pause if configured).
    Returns (status, button_text) where status in {'clicked', 'paused', 'disabled', 'missing'}.
    """
    buttons = [b for b in (turn_snap.get("buttons") or []) if b.get("intent") == "step_save"]
    if not buttons:
        return "missing", ""
    btn_meta = buttons[0]
    bid = btn_meta["id"]
    initial_bg = btn_meta.get("bgColor", "")
    initial_op = btn_meta.get("opacity", "1")
    btn_loc = target.locator(f"[data-autopilot-turn-btn='{bid}']").first
    exists_check = await target.evaluate(
        "(args) => window.__AUTOPILOT_CHAT_TURN__.getSaveButtonState(args.bid, args.initBg, args.initOp)",
        {"bid": bid, "initBg": initial_bg, "initOp": initial_op},
    )
    if not exists_check or not exists_check.get("exists"):
        return "missing", btn_meta.get("text", "")

    enabled_ready = False
    for _ in range(15):  # up to 3.0s
        st = await target.evaluate(
            "(args) => window.__AUTOPILOT_CHAT_TURN__.getSaveButtonState(args.bid, args.initBg, args.initOp)",
            {"bid": bid, "initBg": initial_bg, "initOp": initial_op},
        )
        if not st or not st.get("exists"):
            return "missing", btn_meta.get("text", "")
        if st.get("enabled"):
            enabled_ready = True
            break
        await asyncio.sleep(0.2)

    if not enabled_ready:
        return "disabled", btn_meta.get("text", "")

    if pause_before_chat_save:
        try:
            await target.evaluate(
                "(bid) => { const el = window.__AUTOPILOT_CHAT_TURN__.queryAllDeep(document, `[data-autopilot-turn-btn=\"${bid}\"]`)[0]; if (el) { el.style.outline = '3px solid #10b981'; el.style.boxShadow = '0 0 12px rgba(16,185,129,0.75)'; } }",
                bid,
            )
        except Exception:
            pass
        return "paused", btn_meta.get("text", "")

    try:
        if await btn_loc.count() > 0:
            await btn_loc.scroll_into_view_if_needed(timeout=2000)
            await btn_loc.click(timeout=3000)
        else:
            await target.evaluate("(bid) => window.__AUTOPILOT_CHAT_TURN__.clickTurnButton(bid)", bid)
    except Exception:
        await target.evaluate("(bid) => window.__AUTOPILOT_CHAT_TURN__.clickTurnButton(bid)", bid)
    return "clicked", btn_meta.get("text", "")


async def run_chat_turn_loop(
    context: Optional[BrowserContext],
    job_page: Page,
    initial_target: Frame | Page | None = None,
    initial_turn: Dict[str, Any] | None = None,
    *,
    portal_name: str = "naukri",
    job_title: str = "",
    company: str = "",
    location: str = "",
    preferred_ai: str = "chatgpt",
    on_state: Optional[Callable[[Dict[str, Any]], None]] = None,
    stop_check: Optional[Callable[[], bool]] = None,
    cfg_overrides: Dict[str, Any] | None = None,
) -> Dict[str, Any]:
    """
    Universal Chat Turn Engine loop shared by Naukri, LinkedIn Easy Apply, Indeed, Instahyre, etc.
    """
    cfg = load_engine_config(cfg_overrides)
    portals_cfg = load_portals_config()
    profile_data = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))

    max_turns = int(cfg.get("max_turns_per_job", 15))
    react_timeout = float(cfg.get("turn_reaction_timeout_sec", 15))
    pause_chat = bool(cfg.get("pause_before_chat_save", False))

    applied_terms = _outcome_terms(portals_cfg, portal_name, "applied_texts")
    login_terms = _outcome_terms(portals_cfg, portal_name, "login_wall_texts")

    qa_pairs: List[Dict[str, str]] = []
    stuck_same_sig = 0
    retry_sig: str = ""
    retry_error_text: str = ""

    def _emit(payload: Dict[str, Any]):
        if on_state:
            on_state(payload)
        ws_hub.publish_nowait(
            "chat_turn",
            {
                "portal": portal_name,
                "company": company,
                "job_title": job_title,
                **{k: v for k, v in payload.items() if k != "log"},
                "message": payload.get("log", ""),
            },
        )

    async def _close_overlay(tgt: Page | Frame | None):
        if tgt is None:
            return
        try:
            await tgt.evaluate("""() => {
                const ov = window.__AUTOPILOT_CHAT_TURN__?.findActiveOverlay?.();
                if (!ov) return;
                const closeBtn = Array.from(ov.querySelectorAll('button, [role="button"]')).find(b => /close|dismiss|cancel/i.test((b.innerText || b.getAttribute('aria-label') || '').trim()));
                if (closeBtn) closeBtn.click();
            }""")
        except Exception:
            pass

    target = initial_target
    turn = initial_turn

    for turn_idx in range(1, max_turns + 1):
        if stop_check and stop_check():
            return {"status": "STOPPED", "qa_pairs": qa_pairs, "reason": "Stopped by user"}

        if target is None or turn is None:
            target, turn = await find_overlay_across_frames(job_page)

        if target is None or turn is None:
            body_low = await _collect_all_frames_text(job_page)
            if _matches_any_phrase(body_low, applied_terms):
                return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied confirmation detected"}
            return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": "Overlay closed without applied confirmation"}

        ov_low = (turn.get("overlay_text") or "").lower()
        if _matches_any_phrase(ov_low, login_terms):
            return {"status": "NEEDS_LOGIN", "qa_pairs": qa_pairs, "reason": "Login/captcha wall inside overlay"}

        if not turn.get("fields"):
            if _matches_any_phrase(ov_low, applied_terms):
                return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied confirmation inside overlay"}
            body_low = await _collect_all_frames_text(job_page)
            if _matches_any_phrase(body_low, applied_terms):
                return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied confirmation on page"}

        field = (turn.get("fields") or [None])[0]
        if field is None:
            dbg = await save_debug_capture(job_page, target, turn, reason="no_controls_turn")
            await _close_overlay(target)
            return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": "No controls detected in active overlay", "debug": dbg}

        turn_sig = turn.get("turn_signature", "")
        request_id = f"R_{turn_idx:03d}_{turn_sig[:6]}"
        scope_txt = turn.get("scope_summary", "Scope: overlay")
        q_text = field.get("question", "")
        ftype = field.get("type", "short_text")

        _emit({
            "step": "CHAT_TURN",
            "scope": scope_txt,
            "turn_number": turn_idx,
            "request_id": request_id,
            "current_question": q_text,
            "question_category": ftype,
            "log": f'Turn {turn_idx}: "{q_text[:60]}" | {ftype} ({len(field.get("options", []))} options) | {scope_txt}',
        })

        err_hint = retry_error_text if retry_sig == turn_sig else ""
        decision = await decide_turn_answer(
            turn_field=field,
            profile_data=profile_data,
            job_summary={"platform": portal_name, "company": company, "job_title": job_title, "location": location, "turn_number": turn_idx},
            context=context,
            request_id=request_id,
            preferred_ai=preferred_ai,
            cfg=cfg,
            error_feedback=err_hint,
        )

        if decision["action"] == "skip":
            await _close_overlay(target)
            return {
                "status": decision.get("status", "SKIPPED_NO_MATCHING_OPTION"),
                "qa_pairs": qa_pairs,
                "reason": decision.get("reason", "Skipped by turn rule"),
            }

        if decision["action"] != "fill":
            record_pending_question(
                q_text,
                field_type=ftype,
                available_options=[o.get("text", "") for o in field.get("options", []) if o.get("text")],
                portal=portal_name,
                company=company,
                job_title=job_title,
                job_url=job_page.url,
                suggested_answer="",
                reason=decision.get("reason", "Decision failed"),
            )
            record_event(
                "TURN_FAILED",
                f"Turn {turn_idx} unresolved: {q_text}",
                portal=portal_name,
                company=company,
                job_title=job_title,
                request_id=request_id,
            )
            dbg = await save_debug_capture(job_page, target, turn, reason="turn_decide_error")
            await _close_overlay(target)
            return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": decision.get("reason", "Decision failed"), "debug": dbg}

        ans_text = decision["answer_text"]
        src_lbl = decision.get("source", "profile")
        _emit({
            "last_question": q_text,
            "last_ai_answer": ans_text,
            "generated_answer": ans_text,
            "log": f'Turn {turn_idx}: Answer: {ans_text} ({src_lbl})',
        })

        fill_ok, fill_msg = await fill_and_verify_turn(target, turn, decision)
        if not fill_ok:
            dbg = await save_debug_capture(job_page, target, turn, reason="turn_fill_failed")
            await _close_overlay(target)
            return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": fill_msg, "debug": dbg}

        qa_pairs.append({"q": f"{q_text} ({src_lbl})", "a": ans_text})

        save_status, save_btn_txt = await wait_and_click_step_save(
            target, turn, pause_before_chat_save=pause_chat
        )
        if save_status == "paused":
            _emit({"step": "PAUSED_FOR_REVIEW", "log": f"Paused before chat Save button '{save_btn_txt}' for review."})
            return {"status": "PAUSED_FOR_REVIEW", "qa_pairs": qa_pairs, "reason": "pause_before_chat_save enabled"}

        if save_status in ("disabled", "missing"):
            errs = await target.evaluate("() => window.__AUTOPILOT_CHAT_TURN__?.readOverlayErrors?.() || []")
            err_str = "; ".join(errs) if errs else f"Save button '{save_btn_txt}' remained {save_status}"
            if retry_sig != turn_sig:
                retry_sig = turn_sig
                retry_error_text = err_str
                _emit({"log": f"Turn {turn_idx}: Save not enabled ({err_str}) -> retrying turn once."})
                target, turn = await find_overlay_across_frames(job_page)
                continue
            dbg = await save_debug_capture(job_page, target, turn, reason="save_disabled")
            await _close_overlay(target)
            return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": err_str, "debug": dbg}

        _emit({
            "log": f'Turn {turn_idx}: "{q_text[:45]}" | {ftype} | Answer: {ans_text} ({src_lbl}) | {save_btn_txt} clicked | waiting for next turn'
        })

        # Poll every 300ms up to 15s for next turn signature or applied confirmation
        deadline = asyncio.get_event_loop().time() + react_timeout
        reacted = False
        closed_ticks = 0
        while asyncio.get_event_loop().time() < deadline:
            if stop_check and stop_check():
                return {"status": "STOPPED", "qa_pairs": qa_pairs, "reason": "Stopped by user"}

            new_tgt, new_turn = await find_overlay_across_frames(job_page)
            body_low = await _collect_all_frames_text(job_page)

            if _matches_any_phrase(body_low, login_terms):
                return {"status": "NEEDS_LOGIN", "qa_pairs": qa_pairs, "reason": "Login/captcha wall detected"}

            if new_turn is None:
                if _matches_any_phrase(body_low, applied_terms):
                    return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied text appeared after overlay closed"}
                closed_ticks += 1
                if closed_ticks >= 7:
                    break
                await asyncio.sleep(0.35)
                continue
            closed_ticks = 0

            new_ov_low = (new_turn.get("overlay_text") or "").lower()
            if _matches_any_phrase(new_ov_low, login_terms) or _matches_any_phrase(body_low, login_terms):
                return {"status": "NEEDS_LOGIN", "qa_pairs": qa_pairs, "reason": "Login/captcha wall detected"}

            if _matches_any_phrase(new_ov_low, applied_terms):
                return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied text appeared in overlay"}

            if not new_turn.get("fields") and _matches_any_phrase(body_low, applied_terms):
                return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied text appeared on page"}

            new_sig = new_turn.get("turn_signature", "")
            if new_sig and new_sig != turn_sig and new_turn.get("fields"):
                stuck_same_sig = 0
                retry_sig = ""
                retry_error_text = ""
                target, turn = new_tgt, new_turn
                reacted = True
                break

            # Same signature -> check for red validation error inside overlay
            errs = await new_tgt.evaluate("() => window.__AUTOPILOT_CHAT_TURN__?.readOverlayErrors?.() || []")
            if errs and retry_sig != turn_sig:
                retry_sig = turn_sig
                retry_error_text = "; ".join(errs)
                target, turn = new_tgt, new_turn
                reacted = True
                _emit({"log": f"Turn {turn_idx}: Validation error '{retry_error_text}' -> retrying turn once."})
                break

            await asyncio.sleep(0.3)

        if not reacted:
            stuck_same_sig += 1
            if stuck_same_sig >= 2:
                dbg = await save_debug_capture(job_page, target, turn, reason="stuck_same_turn")
                await _close_overlay(target)
                return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": "Stuck on same turn twice", "debug": dbg}
            # Final check if overlay disappeared cleanly
            target, turn = await find_overlay_across_frames(job_page)
            if target is None:
                body_low = await _collect_all_frames_text(job_page)
                if _matches_any_phrase(body_low, applied_terms):
                    return {"status": "APPLIED", "qa_pairs": qa_pairs, "reason": "Applied text detected"}
                dbg = await save_debug_capture(job_page, None, turn, reason="overlay_vanished_no_confirm")
                return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": "Overlay closed without applied text", "debug": dbg}

    dbg = await save_debug_capture(job_page, target, turn, reason="max_turns_exceeded")
    await _close_overlay(target)
    return {"status": "FAILED", "qa_pairs": qa_pairs, "reason": f"Exceeded max turns ({max_turns})", "debug": dbg}
