import asyncio
from datetime import datetime, timezone
import re
from dataclasses import dataclass
from typing import Callable, Optional
from playwright.async_api import BrowserContext, Page

DEDICATED_CHATGPT_URL = ""
_BRIDGE_LOCK = asyncio.Lock()

BRIDGE_STATE: dict[str, str] = {
    "status": "Disconnected",  # Connected | Disconnected | Busy | Authentication Required | Error
    "provider": "chatgpt",
    "active_url": "",
    "last_request_id": "",
    "last_error": "",
    "updated_at": "",
}


def _set_bridge_state(
    status: str,
    *,
    provider: str = "",
    active_url: str = "",
    last_request_id: str = "",
    last_error: str = "",
) -> None:
    BRIDGE_STATE["status"] = status
    if provider:
        BRIDGE_STATE["provider"] = provider
    if active_url is not None:
        BRIDGE_STATE["active_url"] = active_url
    if last_request_id:
        BRIDGE_STATE["last_request_id"] = last_request_id
    BRIDGE_STATE["last_error"] = last_error
    BRIDGE_STATE["updated_at"] = datetime.now(timezone.utc).isoformat()

CONVERSATIONAL_PREFIXES = (
    r"^(?:chatgpt said|sure|certainly|of course|here(?:'s| is)(?: your| the)? answer|answer|response)\s*[:\-–—,]?\s*",
    r"^\[?(?:request\s*id\s*:\s*)?(?:REQ-\d+|R_[A-Za-z0-9_-]+)\]?\s*[:\-–—|]*\s*",
)


@dataclass
class BridgeResult:
    ok: bool
    text: str
    provider: str = ""
    error: str = ""
    request_id: str = ""
    turn_id: str = ""
    raw_text: str = ""
    state: str = ""
    run_id: str = ""
    application_id: str = ""
    session_id: str = ""
    field_id: str = ""
    correlation: dict = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.correlation is None:
            self.correlation = {
                "run_id": self.run_id,
                "application_id": self.application_id,
                "session_id": self.session_id,
                "request_id": self.request_id,
                "field_id": self.field_id,
            }


def validate_response_for_request(text: str, request_id: str) -> tuple[bool, str]:
    """
    Verify an extracted AI response does not accidentally belong to a different request_id.
    Supports both REQ-xxx and <<<R_xxx ... R_xxx>>> markers.
    """
    if not request_id or not text:
        return True, ""
    found_tags = re.findall(r"\b(?:REQ-\d+|R_[A-Za-z0-9_-]+)\b", text)
    for tag in found_tags:
        if tag != request_id:
            return False, f"Response contained mismatched request ID {tag} (expected {request_id})"
    return True, ""


def clean_ai_response(raw_text: str, single_line: bool = True, request_id: str = "") -> str:
    text = (raw_text or "").strip()
    if not text:
        return ""
    if request_id:
        wrapped = re.search(
            rf"<<<\s*{re.escape(request_id)}\s*(.*?)\s*{re.escape(request_id)}\s*>>>",
            text,
            flags=re.DOTALL | re.IGNORECASE,
        )
        if wrapped:
            text = wrapped.group(1).strip()
        text = re.sub(rf"<<<\s*{re.escape(request_id)}|\b{re.escape(request_id)}\s*>>>", "", text, flags=re.IGNORECASE).strip()
    while True:
        prev = text
        for pat in CONVERSATIONAL_PREFIXES:
            text = re.sub(pat, "", text, flags=re.IGNORECASE).strip()
        if text == prev:
            break
    if request_id:
        text = re.sub(rf"^{re.escape(request_id)}\s*[:\-–—|]*\s*", "", text, flags=re.IGNORECASE).strip()
    text = text.strip().strip('"').strip("'").strip("`").strip()
    if single_line:
        lines = [ln.strip().strip('"').strip("'") for ln in text.splitlines() if ln.strip()]
        return lines[0] if lines else ""
    return text


async def find_ai_tab(
    context: BrowserContext,
    preferred: str = "chatgpt",
    allow_fallback: bool = False,
) -> tuple[Optional[Page], str]:
    """
    Locate the configured AI browser tab by URL (never by tab index).
    When preferred == 'chatgpt', never silently fall back to Gemini unless allow_fallback=True.
    When DEDICATED_CHATGPT_URL is set, prefer the tab already at that dedicated conversation.
    """
    pref = (preferred or "chatgpt").strip().lower()
    if pref == "chatgpt":
        if DEDICATED_CHATGPT_URL:
            for pg in context.pages:
                if not pg.is_closed() and DEDICATED_CHATGPT_URL.lower() in (pg.url or "").lower():
                    return pg, "chatgpt"
        order = [("chatgpt.com", "chatgpt"), ("chat.openai.com", "chatgpt")]
        if allow_fallback:
            order.append(("gemini.google.com", "gemini"))
    elif pref == "gemini":
        order = [("gemini.google.com", "gemini")]
        if allow_fallback:
            order.extend([("chatgpt.com", "chatgpt"), ("chat.openai.com", "chatgpt")])
    else:
        order = [(pref, pref)]

    for domain, provider in order:
        for pg in context.pages:
            if not pg.is_closed() and domain in (pg.url or "").lower():
                if provider == "chatgpt" and DEDICATED_CHATGPT_URL and DEDICATED_CHATGPT_URL.lower() not in (pg.url or "").lower():
                    await pg.goto(DEDICATED_CHATGPT_URL, wait_until="domcontentloaded", timeout=25000)
                return pg, provider
    return None, ""


async def get_existing_chatgpt_tab(context: BrowserContext) -> Optional[Page]:
    pg, provider = await find_ai_tab(context, preferred="chatgpt")
    return pg if provider == "chatgpt" else None


async def get_chatgpt_bridge_status(context: Optional[BrowserContext]) -> dict[str, str]:
    """Inspect live ChatGPT tab state without storing cookies or auth tokens."""
    if _BRIDGE_LOCK.locked():
        return {**BRIDGE_STATE, "status": "Busy"}
    if context is None:
        _set_bridge_state("Disconnected", last_error="Browser CDP context is not available.")
        return dict(BRIDGE_STATE)
    try:
        ai_page, provider = await find_ai_tab(context, preferred="chatgpt")
    except Exception as exc:
        _set_bridge_state("Disconnected", last_error=f"Browser disconnect: {exc}")
        return dict(BRIDGE_STATE)
    if ai_page is None or ai_page.is_closed():
        _set_bridge_state("Disconnected", active_url="", last_error="No open ChatGPT tab found.")
        return dict(BRIDGE_STATE)
    try:
        editor, auth_err = await _check_authenticated_and_find_editor(ai_page, provider)
        if auth_err or editor is None:
            _set_bridge_state(
                "Authentication Required",
                provider=provider,
                active_url=ai_page.url or "",
                last_error=auth_err or "ChatGPT login required.",
            )
        else:
            _set_bridge_state(
                "Connected",
                provider=provider,
                active_url=ai_page.url or "",
                last_error="",
            )
    except Exception as exc:
        msg = str(exc)
        st = "Disconnected" if ("closed" in msg.lower() or "target" in msg.lower()) else "Error"
        _set_bridge_state(st, provider=provider, active_url="", last_error=msg)
    return dict(BRIDGE_STATE)


async def _check_authenticated_and_find_editor(page: Page, provider: str):
    if provider == "chatgpt":
        login_gate = page.locator(
            "button:has-text('Log in'), a:has-text('Log in'), button:has-text('Sign up for free')"
        ).first
        editor = page.locator(
            "[role='textbox'][aria-label*='ChatGPT'], div.ProseMirror[contenteditable='true'], "
            "#prompt-textarea, div#prompt-textarea[contenteditable='true'], textarea[placeholder*='Ask']"
        ).last
        editor_visible = False
        try:
            editor_visible = await editor.is_visible()
        except Exception:
            editor_visible = False

        if not editor_visible:
            try:
                if await login_gate.count() > 0 and await login_gate.is_visible():
                    return None, "ChatGPT tab is not authenticated (Log in / Sign up screen detected)."
            except Exception:
                pass
            await editor.wait_for(state="visible", timeout=12000)
        return editor, ""

    editor = page.locator(
        "div.ql-editor[contenteditable='true'], rich-textarea div[contenteditable='true']"
    ).last
    sign_in = page.locator("a:has-text('Sign in'), button:has-text('Sign in')").first
    editor_visible = False
    try:
        editor_visible = await editor.is_visible()
    except Exception:
        editor_visible = False
    if not editor_visible:
        try:
            if await sign_in.count() > 0 and await sign_in.is_visible():
                return None, "Gemini tab is not authenticated (Sign in required)."
        except Exception:
            pass
        await editor.wait_for(state="visible", timeout=12000)
    return editor, ""


async def _get_turn_uid(turn, fallback_idx: int) -> str:
    for attr in ("data-chatgpt-search-message-ids", "data-content-search-unit-key", "data-message-id", "id"):
        try:
            val = await turn.get_attribute(attr)
            if val:
                return val.strip()
        except Exception:
            pass
    return f"idx_{fallback_idx}"


async def _snapshot_turn_boundaries(page: Page, turns_sel: str) -> tuple[int, list[str], str]:
    turns = page.locator(turns_sel)
    count = await turns.count()
    turn_ids: list[str] = []
    last_text = ""
    for idx in range(count):
        turn_ids.append(await _get_turn_uid(turns.nth(idx), idx))
    if count > 0:
        try:
            last_text = (await turns.nth(count - 1).inner_text(timeout=1000)).strip()
        except Exception:
            pass
    return count, turn_ids, last_text


async def _wait_for_completed_dom_reply(
    page: Page,
    provider: str,
    before_count: int,
    before_turn_ids: list[str],
    request_id: str = "",
    timeout_sec: int = 45,
) -> tuple[str, str, str]:
    """
    Strictly waits for a NEW assistant turn that:
      1. Appears AFTER the newly submitted user message (matching `request_id`) in DOM order, AND
      2. Has a turn UID not in `before_turn_ids`.
    Never returns a pre-existing or scrolled-in earlier assistant turn.
    Returns (reply_text, new_turn_id, error_msg).
    """
    if provider == "chatgpt":
        turns_sel = "[data-chatgpt-assistant-response], [data-message-author-role='assistant']"
        stop_sel = "button[data-testid='stop-button'], button[aria-label*='Stop generating'], button[aria-label*='Stop streaming'], button[aria-label='Stop']"
        done_sel = "button[data-testid='copy-turn-action-button'], button[aria-label*='Copy']"
        md_sel = "[data-markdown-text-style='assistant-message'], [data-response-body], .markdown, [class*='markdown']"
    else:
        turns_sel = "message-content, model-response .response-content"
        stop_sel = "button[aria-label*='Stop']"
        done_sel = "button[aria-label*='Copy']"
        md_sel = ".markdown"

    turns = page.locator(turns_sel)
    stop_btn = page.locator(stop_sel).first
    before_set = set(before_turn_ids)

    target_turn_idx = -1
    target_turn_id = ""
    max_wait_ticks = int(timeout_sec * 2)

    for _ in range(max_wait_ticks):
        if provider == "chatgpt" and request_id:
            # Locate the assistant turn strictly following the LAST user message containing request_id
            found = await page.evaluate("""({ turnsSel, reqId, beforeIds }) => {
                const beforeSet = new Set(beforeIds);
                const mainEl = document.querySelector('main') || document.body;
                const userEls = Array.from(mainEl.querySelectorAll('[data-conversation-role="user"], [data-message-author-role="user"], h4'));
                let anchor = null;
                for (let i = userEls.length - 1; i >= 0; i--) {
                    const container = userEls[i].closest('div') || userEls[i];
                    const block = container.parentElement || container;
                    if ((block.innerText || '').includes(reqId)) {
                        anchor = block;
                        break;
                    }
                }
                const allTurns = Array.from(document.querySelectorAll(turnsSel));
                for (let idx = allTurns.length - 1; idx >= 0; idx--) {
                    const t = allTurns[idx];
                    const uid = t.getAttribute('data-chatgpt-search-message-ids')
                        || t.getAttribute('data-content-search-unit-key')
                        || t.getAttribute('data-message-id')
                        || t.getAttribute('id')
                        || ('idx_' + idx);
                    if (beforeSet.has(uid)) continue;
                    if (anchor) {
                        const pos = anchor.compareDocumentPosition(t);
                        if (!(pos & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
                    }
                    return { idx, uid };
                }
                return null;
            }""", {"turnsSel": turns_sel, "reqId": request_id, "beforeIds": before_turn_ids})
            if found:
                target_turn_idx = found["idx"]
                target_turn_id = found["uid"]
                break
        else:
            cnt = await turns.count()
            for idx in range(cnt - 1, -1, -1):
                uid = await _get_turn_uid(turns.nth(idx), idx)
                if uid not in before_set:
                    target_turn_idx = idx
                    target_turn_id = uid
                    break
            if target_turn_idx >= 0:
                break
        await asyncio.sleep(0.35)

    if target_turn_idx < 0:
        return "", "", f"{provider} did not produce a new assistant turn for {request_id or 'request'} within {timeout_sec}s."

    prev_text = ""
    stable_ticks = 0
    for _ in range(max_wait_ticks * 2):
        # Re-resolve target turn robustly so DOM virtualization index shifts never shift us to an older turn
        if provider == "chatgpt" and request_id:
            curr_idx = await page.evaluate("""({ turnsSel, reqId, beforeIds }) => {
                const beforeSet = new Set(beforeIds);
                const mainEl = document.querySelector('main') || document.body;
                const userEls = Array.from(mainEl.querySelectorAll('[data-conversation-role="user"], [data-message-author-role="user"], h4'));
                let anchor = null;
                for (let i = userEls.length - 1; i >= 0; i--) {
                    const container = userEls[i].closest('div') || userEls[i];
                    const block = container.parentElement || container;
                    if ((block.innerText || '').includes(reqId)) {
                        anchor = block;
                        break;
                    }
                }
                if (!anchor) return -1;
                const allTurns = Array.from(document.querySelectorAll(turnsSel));
                for (let idx = allTurns.length - 1; idx >= 0; idx--) {
                    const t = allTurns[idx];
                    const pos = anchor.compareDocumentPosition(t);
                    if (!(pos & Node.DOCUMENT_POSITION_FOLLOWING)) continue;
                    const uid = t.getAttribute('data-chatgpt-search-message-ids')
                        || t.getAttribute('data-content-search-unit-key')
                        || t.getAttribute('data-message-id')
                        || t.getAttribute('id')
                        || ('idx_' + idx);
                    if (!beforeSet.has(uid)) return idx;
                }
                return -1;
            }""", {"turnsSel": turns_sel, "reqId": request_id, "beforeIds": before_turn_ids})
            if curr_idx >= 0:
                target_turn_idx = curr_idx

        cnt = await turns.count()
        if target_turn_idx < 0 or target_turn_idx >= cnt:
            await asyncio.sleep(0.3)
            continue
        target_turn = turns.nth(target_turn_idx)

        streaming = False
        try:
            streaming = await stop_btn.is_visible()
        except Exception:
            streaming = False
        try:
            if (await target_turn.get_attribute("aria-busy")) == "true":
                streaming = True
        except Exception:
            pass

        has_final_attr = False
        try:
            has_final_attr = (await target_turn.get_attribute("data-final-response")) is not None
        except Exception:
            pass

        curr_text = ""
        try:
            md = target_turn.locator(md_sel).first
            if await md.count() > 0:
                curr_text = (await md.inner_text(timeout=1500)).strip()
            else:
                curr_text = (await target_turn.inner_text(timeout=1500)).strip()
        except Exception:
            curr_text = ""

        turn_actions_ready = has_final_attr
        if not turn_actions_ready:
            try:
                if await target_turn.locator("..").locator(done_sel).count() > 0:
                    turn_actions_ready = True
            except Exception:
                pass

        if curr_text and not streaming and curr_text == prev_text:
            stable_ticks += 1
            if stable_ticks >= 2 and (turn_actions_ready or stable_ticks >= 4):
                return curr_text, target_turn_id, ""
        else:
            stable_ticks = 0
            if curr_text:
                prev_text = curr_text

        await asyncio.sleep(0.35)

    # Never return unconfirmed/partial streaming text as a completed response on timeout.
    if prev_text:
        return "", target_turn_id, f"{provider} response generation timed out after {timeout_sec}s before completion (partial_len={len(prev_text)})."
    return "", target_turn_id, f"{provider} new turn remained empty after {timeout_sec}s timeout."


class AIChatBridge:
    """Thread-safe Playwright CDP bridge for ChatGPT (with Gemini support) and request_id verification."""

    async def generate(
        self,
        context: BrowserContext,
        prompt: str,
        *,
        request_id: str = "",
        preferred: str = "chatgpt",
        single_line: bool = True,
        preserve_raw: bool = False,
        return_tab: Optional[Page] = None,
        timeout_sec: int = 45,
        retries: int = 1,
        focus_ai_tab: bool = False,
        on_stage: Optional[Callable[[str], None]] = None,
    ) -> BridgeResult:
        async with _BRIDGE_LOCK:
            _set_bridge_state("Busy", last_request_id=request_id, last_error="")
            last_error = ""
            for attempt in range(retries + 1):
                try:
                    ai_page, provider = await find_ai_tab(context, preferred=preferred)
                except Exception as exc:
                    err = f"Browser CDP disconnected: {exc}"
                    _set_bridge_state("Disconnected", last_request_id=request_id, last_error=err)
                    return BridgeResult(ok=False, text="", request_id=request_id, error=err, state="Disconnected")

                if ai_page is None or ai_page.is_closed():
                    pref_label = "ChatGPT" if (preferred or "chatgpt").lower() == "chatgpt" else preferred
                    err = f"No open {pref_label} browser tab found."
                    _set_bridge_state("Disconnected", last_request_id=request_id, last_error=err)
                    return BridgeResult(
                        ok=False,
                        text="",
                        request_id=request_id,
                        error=err,
                        state="Disconnected",
                    )

                did_bring_front = False
                submitted = False
                try:
                    if focus_ai_tab or attempt > 0:
                        await ai_page.bring_to_front()
                        did_bring_front = True
                    editor, auth_err = await _check_authenticated_and_find_editor(ai_page, provider)
                    if auth_err or editor is None:
                        err = auth_err or "Editor unavailable"
                        _set_bridge_state(
                            "Authentication Required",
                            provider=provider,
                            active_url=ai_page.url or "",
                            last_request_id=request_id,
                            last_error=err,
                        )
                        return BridgeResult(
                            ok=False,
                            text="",
                            provider=provider,
                            request_id=request_id,
                            error=err,
                            state="Authentication Required",
                        )

                    turns_sel = (
                        "[data-chatgpt-assistant-response], [data-message-author-role='assistant']"
                        if provider == "chatgpt"
                        else "message-content, model-response .response-content"
                    )
                    stop_sel = (
                        "button[data-testid='stop-button'], button[aria-label*='Stop']"
                        if provider == "chatgpt"
                        else "button[aria-label*='Stop']"
                    )
                    stop_btn = ai_page.locator(stop_sel).first
                    for _ in range(25):
                        try:
                            if not await stop_btn.is_visible():
                                break
                        except Exception:
                            break
                        await asyncio.sleep(0.3)

                    before_count, before_turn_ids, _ = await _snapshot_turn_boundaries(ai_page, turns_sel)

                    await editor.click(timeout=5000)
                    await ai_page.keyboard.press("Control+A")
                    await ai_page.keyboard.press("Backspace")
                    await ai_page.keyboard.insert_text(prompt)

                    send_sel = (
                        "button[data-testid='send-button'], button[aria-label*='Send']"
                        if provider == "chatgpt"
                        else "button[aria-label*='Send']"
                    )
                    send_btn = ai_page.locator(send_sel).last
                    sent_via_btn = False
                    if await send_btn.count() > 0 and await send_btn.is_visible():
                        if not await send_btn.is_enabled():
                            try:
                                await editor.evaluate("(n) => n.dispatchEvent(new InputEvent('input', {bubbles:true, data:' '}))")
                                await asyncio.sleep(0.15)
                            except Exception:
                                pass
                        if await send_btn.is_enabled():
                            await send_btn.click(timeout=3000)
                            sent_via_btn = True
                    if not sent_via_btn:
                        await ai_page.keyboard.press("Enter")
                    submitted = True

                    if on_stage:
                        on_stage("EXTRACTING_RESPONSE")

                    raw_reply, turn_id, wait_err = await _wait_for_completed_dom_reply(
                        ai_page,
                        provider=provider,
                        before_count=before_count,
                        before_turn_ids=before_turn_ids,
                        request_id=request_id,
                        timeout_sec=timeout_sec,
                    )
                    if wait_err:
                        # Never blindly resend a request if it was already submitted (timeout or no turn appeared)
                        last_error = f"[{request_id}] {wait_err}" if request_id else wait_err
                        if submitted:
                            _set_bridge_state(
                                "Error",
                                provider=provider,
                                active_url=ai_page.url or "",
                                last_request_id=request_id,
                                last_error=last_error,
                            )
                            return BridgeResult(
                                ok=False,
                                text="",
                                provider=provider,
                                request_id=request_id,
                                turn_id=turn_id,
                                error=last_error,
                                state="Error",
                            )
                        if attempt < retries:
                            continue
                        _set_bridge_state("Error", provider=provider, active_url=ai_page.url or "", last_request_id=request_id, last_error=last_error)
                        return BridgeResult(
                            ok=False, text="", provider=provider, request_id=request_id, turn_id=turn_id, error=last_error, state="Error"
                        )

                    id_ok, id_err = validate_response_for_request(raw_reply, request_id)
                    if not id_ok:
                        last_error = id_err
                        if attempt < retries:
                            continue
                        _set_bridge_state("Error", provider=provider, active_url=ai_page.url or "", last_request_id=request_id, last_error=last_error)
                        return BridgeResult(
                            ok=False, text="", provider=provider, request_id=request_id, turn_id=turn_id, error=last_error, state="Error"
                        )

                    cleaned = raw_reply.strip() if preserve_raw else clean_ai_response(raw_reply, single_line=single_line, request_id=request_id)
                    if not cleaned:
                        last_error = f"[{request_id}] Extracted response was empty after cleaning."
                        if attempt < retries:
                            continue
                        _set_bridge_state("Error", provider=provider, active_url=ai_page.url or "", last_request_id=request_id, last_error=last_error)
                        return BridgeResult(
                            ok=False, text="", provider=provider, request_id=request_id, turn_id=turn_id, error=last_error, state="Error"
                        )

                    _set_bridge_state("Connected", provider=provider, active_url=ai_page.url or "", last_request_id=request_id, last_error="")
                    return BridgeResult(
                        ok=True,
                        text=cleaned,
                        raw_text=raw_reply,
                        provider=provider,
                        request_id=request_id,
                        turn_id=turn_id,
                        state="Connected",
                    )
                except Exception as exc:
                    last_error = f"[{request_id}] {provider} bridge error: {exc}"
                    is_disc = "closed" in str(exc).lower() or "disconnected" in str(exc).lower() or "target" in str(exc).lower()
                    st = "Disconnected" if is_disc else "Error"
                    _set_bridge_state(st, provider=provider, last_request_id=request_id, last_error=last_error)
                    if submitted or is_disc or attempt >= retries:
                        return BridgeResult(
                            ok=False, text="", provider=provider, request_id=request_id, error=last_error, state=st
                        )
                finally:
                    if did_bring_front and return_tab is not None and not return_tab.is_closed():
                        try:
                            await return_tab.bring_to_front()
                        except Exception:
                            pass

            return BridgeResult(ok=False, text="", request_id=request_id, error=last_error or "Unknown bridge error", state="Error")


chatgpt_bridge = AIChatBridge()


async def ask_chatgpt_in_open_tab(
    context: BrowserContext,
    prompt: str,
    single_line: bool = True,
    return_tab: Page | None = None,
    log_fn: Optional[Callable[[str], None]] = None,
    preferred: str = "chatgpt",
    request_id: str = "",
) -> str:
    res = await chatgpt_bridge.generate(
        context=context,
        prompt=prompt,
        request_id=request_id,
        preferred=preferred,
        single_line=single_line,
        return_tab=return_tab,
    )
    if not res.ok and log_fn:
        log_fn(res.error)
    return res.text if res.ok else ""


async def ask_single_chatgpt_thread(
    context: BrowserContext,
    prompt: str,
    single_line: bool = True,
    return_tab: Page | None = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> str:
    return await ask_chatgpt_in_open_tab(
        context=context,
        prompt=prompt,
        single_line=single_line,
        return_tab=return_tab,
        log_fn=log_fn,
    )


async def ask_chatgpt_single_value(
    context: BrowserContext,
    question: str,
    job_title: str,
    profile_context: str,
    return_tab: Page | None = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> str:
    strict_prompt = (
        f"Candidate context: {profile_context}\n"
        f"Target role: {job_title}\n"
        f"Question: {question}\n\n"
        "Output ONLY the exact single answer or value to paste into the form field. "
        "Do NOT include explanations, bullet points, quotes, labels, or extra sentences."
    )
    return await ask_chatgpt_in_open_tab(
        context=context,
        prompt=strict_prompt,
        single_line=True,
        return_tab=return_tab,
        log_fn=log_fn,
    )


async def send_prompt_to_ai_tab(
    context: BrowserContext,
    prompt: str,
    preferred: str = "chatgpt",
    return_tab: Page | None = None,
    log_fn: Optional[Callable[[str], None]] = None,
) -> str:
    return await ask_chatgpt_in_open_tab(
        context=context,
        prompt=prompt,
        single_line=False,
        return_tab=return_tab,
        log_fn=log_fn,
        preferred=preferred,
    )


async def generate_cover_letter_via_tab(
    context: BrowserContext,
    job_title: str,
    company: str,
    jd_text: str,
    profile: dict,
    word_limit: int = 190,
    preferred: str = "chatgpt",
    return_tab: Page | None = None,
) -> str:
    p = profile["personal"]
    prompt = (
        f"Write a clean, ATS-safe cover letter in plain text (NO markdown, NO subject line, NO placeholders) "
        f"for {p['full_name']} ({p['email']}, {p['phone_with_code']}) applying for '{job_title}' at '{company}'. "
        f"Candidate background: {p['total_experience_years']} years experience as Cloud & DevOps Engineer "
        f"(ex-WhiteOak Capital Asset Management, CityLab International; AWS Certified Solutions Architect - Associate; "
        f"Skills: {p['skills_summary']}; Immediate joiner). "
        f"Strictly keep it under {word_limit} words. Tailor it directly to this Job Description:\n\n{jd_text[:3000]}"
    )
    return await ask_chatgpt_in_open_tab(
        context=context,
        prompt=prompt,
        single_line=False,
        return_tab=return_tab,
        preferred=preferred,
    )
