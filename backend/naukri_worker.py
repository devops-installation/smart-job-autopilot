import asyncio
import json
import random
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import quote_plus
from playwright.async_api import async_playwright, Page
from ai_chat_bridge import ask_chatgpt_single_value
from adapters.naukri_adapter import NaukriAdapter
from chat_turn_engine import load_engine_config
from db import DB_PATH, compute_profile_version, finish_automation_run, get_saved_answer, log_job, record_event, save_qa, start_automation_run
from event_bus import ws_hub
from workday_handler import match_profile_field

PROFILE_PATH = Path(__file__).parent / "profile_data.json"
PROFILE = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
STOP_FLAG = False
SKIP_NEXT_FLAG = False

DEFAULT_BLOCKLIST = [
    "developer",
    "python lead",
    "database",
    "dba",
    "cyber security",
    "security",
    "support",
    "ai",
    "ml",
    "data scientist",
    "full stack",
    "fullstack",
    "frontend",
    "backend",
    "qa",
    "test",
]

DEFAULT_ALLOWLIST = [
    "cloud",
    "devops",
    "sre",
    "site reliability",
    "kubernetes",
    "terraform",
    "aws",
    "azure",
    "gcp",
    "platform",
    "infrastructure",
    "architect",
]

WORKER_STATE = {
    "running": False,
    "step": "IDLE",
    "scope": "Scope: page",
    "turn_number": 0,
    "current_job": "",
    "current_company": "",
    "current_location": "",
    "last_question": "",
    "last_ai_answer": "",
    "applied_count": 0,
    "skipped_count": 0,
    "logs": [],
}


def log_event(msg: str, step: str | None = None):
    if step:
        WORKER_STATE["step"] = step
    ts = datetime.now().strftime("%H:%M:%S")
    WORKER_STATE["logs"].append(f"[{ts}] {msg}")
    WORKER_STATE["logs"] = WORKER_STATE["logs"][-30:]
    ws_hub.publish_nowait("naukri_worker", {"step": WORKER_STATE["step"], "message": msg, "state": WORKER_STATE})
    print(f"[NaukriWorker] {msg}")


def is_already_processed(job_url: str) -> bool:
    if not job_url:
        return False
    base_url = job_url.split("?")[0]
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM applied_jobs WHERE job_url LIKE ? AND status = 'APPLIED'", (f"{base_url}%",))
    exists = cur.fetchone() is not None
    conn.close()
    return exists


async def safe_text(locator, default: str = "") -> str:
    try:
        if await locator.count() > 0:
            return (await locator.first.inner_text(timeout=2000)).strip()
    except Exception:
        pass
    return default


def is_customizable_question(question: str) -> bool:
    q = (question or "").strip().lower()
    if len(q) < 4:
        return False
    standard_yes_triggers = [
        "are you comfortable",
        "willing to relocate",
        "ok with",
        "okay with",
        "able to join",
        "immediate joiner",
    ]
    return not any(t in q for t in standard_yes_triggers)


def _matches_term(title_lower: str, term: str) -> bool:
    t = term.strip().lower()
    if not t:
        return False
    if len(t) <= 3:
        return re.search(rf"\b{re.escape(t)}\b", title_lower) is not None
    return t in title_lower


def is_role_eligible(job_title: str, allowlist: list[str], blocklist: list[str]) -> tuple[bool, str]:
    title_lower = (job_title or "").lower()
    for bad in blocklist:
        if _matches_term(title_lower, bad):
            return False, f"blocklisted ({bad})"
    if not any(_matches_term(title_lower, good) for good in allowlist):
        return False, "missing target role keyword"
    return True, ""


async def resolve_chatbot_answer(context, job_page: Page, question: str, job_title: str, profile: dict) -> tuple[str, str]:
    p = profile.get("personal", {})
    q_lower = (question or "").lower().strip()

    cached = get_saved_answer(question)
    if cached:
        return cached, "sqlite_db"

    if any(k in q_lower for k in ["last working day", "lwd", "last date"]):
        ans = p.get("last_working_day", "10 December 2025")
        save_qa(question, ans, "profile", answer_source="profile_verified", category="last_working_day")
        return ans, "profile"

    if any(k in q_lower for k in ["notice period", "how soon can you join", "join within"]):
        ans = "Immediate"
        save_qa(question, ans, "profile", answer_source="profile_verified", category="notice_period")
        return ans, "profile"

    if any(k in q_lower for k in ["how many year", "years of experience", "experience in", "exp in"]):
        ans = p.get("default_tool_experience_years", "5")
        save_qa(question, ans, "rule_5yr", answer_source="profile_verified", category="experience_years")
        return ans, "rule_5yr"

    prof_ans = match_profile_field(question, p)
    if prof_ans is not None:
        save_qa(question, str(prof_ans), "profile", answer_source="profile_verified", category="personal_profile")
        return str(prof_ans), "profile"

    if is_customizable_question(question):
        WORKER_STATE["last_question"] = question
        log_event(f"Asking ChatGPT: {question}", "AI_THINKING")
        profile_ctx = (
            "Shubham Phanse, 5 yrs Cloud & DevOps experience (AWS, Azure, GCP, Kubernetes, EKS, Terraform, "
            "CI/CD, Linux), immediate joiner, LWD 10 Dec 2025, Current CTC 16 LPA, Expected CTC 22 LPA, "
            "Thane/Mumbai/Navi Mumbai/Pune/Remote."
        )
        ans = await ask_chatgpt_single_value(
            context=context,
            question=question,
            job_title=job_title,
            profile_context=profile_ctx,
            return_tab=job_page,
            log_fn=lambda m: log_event(m),
        )
        if ans:
            save_qa(question, ans, "chatgpt_custom", answer_source="ai_generated", job_title=job_title)
            WORKER_STATE["last_ai_answer"] = ans
            log_event(f"ChatGPT replied: {ans}")
            return ans, "chatgpt_custom"
        return "", "unresolved"

    save_qa(question, "Yes", "rule_favorable", answer_source="profile_verified", category="boolean_yes_no")
    return "Yes", "rule_favorable"


async def handle_naukri_chatbot(context, job_page: Page, job_title: str, semi_auto: bool = True) -> list[dict]:
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    qa_pairs = []
    drawer_sel = "div.chatbot_Drawer, div[class*='chatbot_Drawer'], div[class*='chatbot']"

    try:
        await job_page.wait_for_selector(drawer_sel, timeout=4000)
    except Exception:
        return qa_pairs

    for _turn in range(8):
        if STOP_FLAG:
            break
        drawer = job_page.locator(drawer_sel).first
        if await drawer.count() == 0 or not await drawer.is_visible():
            break

        # Extract latest bot question text as fallback if input has no placeholder
        bot_q = ""
        try:
            bot_msgs = drawer.locator("div.botMsg, div[class*='botMsg'], li.botItem, p")
            if await bot_msgs.count() > 0:
                bot_q = (await bot_msgs.last.inner_text(timeout=1500)).strip()
        except Exception:
            pass

        answered_this_turn = False
        inputs = drawer.locator("input[type='text'], input[type='number'], textarea, div[contenteditable='true']")
        count = await inputs.count()
        for idx in range(count):
            if STOP_FLAG:
                break
            inp = inputs.nth(idx)
            if not await inp.is_visible():
                continue
            q_text = (await inp.get_attribute("placeholder") or "").strip() or bot_q or f"Question {len(qa_pairs) + 1}"
            ans, source = await resolve_chatbot_answer(context, job_page, q_text, job_title, profile)
            WORKER_STATE["last_question"] = q_text
            WORKER_STATE["last_ai_answer"] = str(ans)
            if STOP_FLAG:
                break
            await inp.click(timeout=2000)
            await inp.fill(str(ans))
            qa_pairs.append({"q": f"{q_text} ({source})", "a": str(ans)})
            answered_this_turn = True

        # Handle radio / chip options if no text input was visible
        if not answered_this_turn:
            radios = drawer.locator("label.ssrc__label, div.ssrc__radio-btn, input[type='radio'] + label")
            r_count = await radios.count()
            if r_count > 0:
                q_text = bot_q or f"Option {len(qa_pairs) + 1}"
                ans, source = await resolve_chatbot_answer(context, job_page, q_text, job_title, profile)
                WORKER_STATE["last_question"] = q_text
                WORKER_STATE["last_ai_answer"] = str(ans)
                chosen = None
                for r_idx in range(r_count):
                    r_el = radios.nth(r_idx)
                    r_txt = (await r_el.inner_text()).strip().lower()
                    if str(ans).lower() in r_txt or "yes" in r_txt:
                        chosen = r_el
                        break
                if chosen is None:
                    chosen = radios.first
                await chosen.click(timeout=2000)
                qa_pairs.append({"q": f"{q_text} ({source})", "a": (await chosen.inner_text()).strip()})
                answered_this_turn = True

        if not answered_this_turn or STOP_FLAG:
            break

        save_btn = drawer.locator("button:has-text('Save'), button:has-text('Submit'), div.sendMsg, button[type='submit']").first
        if semi_auto:
            # Semi-Auto Mode: highlight the Save/Submit button green and pause before submission
            try:
                if await save_btn.count() > 0 and await save_btn.is_visible():
                    await save_btn.evaluate(
                        "(el) => { el.style.outline = '3px solid #10b981'; el.style.boxShadow = '0 0 12px rgba(16,185,129,0.75)'; }"
                    )
            except Exception:
                pass
            break

        if await save_btn.count() > 0 and await save_btn.is_visible():
            await save_btn.click(timeout=3000)
            await asyncio.sleep(2.0)
        else:
            await job_page.keyboard.press("Enter")
            await asyncio.sleep(2.0)

    return qa_pairs


async def apply_naukri_filters(
    search_page: Page,
    experience: str,
    freshness: str,
    work_mode: str,
):
    """
    Enforces Experience, Freshness, and Work Mode via Naukri's sidebar filters
    and logs whether each filter control was found and clicked.
    """
    await asyncio.sleep(2.5)

    for section_name in ["Experience", "Freshness", "Work mode"]:
        header = search_page.locator(
            f"div[data-filter-id] >> text=/{section_name}/i, "
            f".styles_filter-head__ >> text=/{section_name}/i, "
            f"span:text-is('{section_name}'), div:text-is('{section_name}')"
        ).first
        try:
            if await header.count() > 0 and await header.is_visible():
                await header.scroll_into_view_if_needed(timeout=3000)
        except Exception:
            pass

    # 1. Experience filter (dropdown/input or '0 Yrs'/'Any' slider)
    exp_applied = False
    try:
        exp_input = search_page.locator(
            "#expereince-dd, #experience-dd, input[id*='exp'], "
            "div[class*='exp'] input, input[placeholder*='Experience']"
        ).first
        if await exp_input.count() > 0 and await exp_input.is_visible():
            await exp_input.click(timeout=3000)
            await asyncio.sleep(0.5)
            exp_option = search_page.locator(
                f"li:has-text('{experience} Yr'), li:has-text('{experience} Yrs'), "
                f"span:has-text('{experience} Yrs'), div[data-value='{experience}']"
            ).first
            if await exp_option.count() > 0:
                await exp_option.click(timeout=3000)
                exp_applied = True
                await asyncio.sleep(2.5)
    except Exception as exc:
        log_event(f"Experience dropdown note: {exc}")

    if not exp_applied and experience.isdigit():
        try:
            exp_num = max(0, min(30, int(experience)))
            coords = await search_page.evaluate("""() => {
                const els = Array.from(document.querySelectorAll('span, div'));
                const zeroEl = els.find(e => e.children.length === 0 && e.textContent.trim() === '0 Yrs');
                const anyEl = els.find(e => e.children.length === 0 && (e.textContent.trim() === 'Any' || e.textContent.trim() === '30 Yrs'));
                if (!zeroEl || !anyEl) return null;
                const zRect = zeroEl.getBoundingClientRect();
                const aRect = anyEl.getBoundingClientRect();
                return { leftX: zRect.left + 4, rightX: aRect.right - 4, y: zRect.top - 12 };
            }""")
            if coords and coords["rightX"] > coords["leftX"]:
                target_x = coords["leftX"] + (coords["rightX"] - coords["leftX"]) * (exp_num / 30.0)
                await search_page.mouse.move(coords["rightX"], coords["y"])
                await search_page.mouse.down()
                await search_page.mouse.move(target_x, coords["y"], steps=12)
                await search_page.mouse.up()
                exp_applied = True
                await asyncio.sleep(2.5)
        except Exception as exc:
            log_event(f"Experience slider note: {exc}")

    log_event(
        f"Experience filter ({experience} yrs): {'applied via UI' if exp_applied else 'via URL param fallback'}",
        "FILTERING",
    )

    # 2. Freshness filter (dropdown + options)
    freshness_map = {
        "1": ["Last 1 day", "1 day", "1d", "Today"],
        "3": ["Last 3 days", "3 days", "3d"],
        "7": ["Last 7 days", "7 days", "7d"],
        "15": ["Last 15 days", "15 days", "15d"],
        "30": ["Last 30 days", "30 days", "30d"],
    }
    candidates = freshness_map.get(str(freshness), [f"{freshness} day", f"{freshness}d"])
    freshness_applied = False

    try:
        fresh_dd = search_page.locator(
            "#filter-freshness, div:has(> span:text-is('Freshness')) button, "
            "div:has(> span:text-is('Freshness')) >> text=Select"
        ).first
        if await fresh_dd.count() > 0 and await fresh_dd.is_visible():
            await fresh_dd.scroll_into_view_if_needed(timeout=3000)
            await fresh_dd.click(timeout=3000, force=True)
            await asyncio.sleep(0.5)
    except Exception:
        pass

    for label_text in candidates:
        loc = search_page.locator(
            f"a:has-text('{label_text}'), label:has-text('{label_text}'), "
            f"span:text-is('{label_text}'), li:has-text('{label_text}')"
        ).first
        try:
            if await loc.count() > 0 and await loc.is_visible():
                await loc.scroll_into_view_if_needed(timeout=3000)
                await loc.click(timeout=3000, force=True)
                freshness_applied = True
                log_event(f"Freshness filter applied: '{label_text}'", "FILTERING")
                await asyncio.sleep(2.5)
                break
        except Exception:
            continue

    if not freshness_applied:
        log_event(
            f"Freshness sidebar option not matched directly for '{freshness}d'; relying on URL jobAge={freshness} + card age guard.",
            "FILTERING",
        )

    # 3. Work mode filter (applied last so it doesn't clobber Experience & Freshness)
    if work_mode and work_mode.lower() != "all":
        wf_loc = search_page.locator(
            f"div:has-text('Work mode') label:has-text('{work_mode}'), "
            f"label:has-text('{work_mode}'), span[title='{work_mode}'], a:has-text('{work_mode}')"
        ).first
        try:
            if await wf_loc.count() > 0 and await wf_loc.is_visible():
                await wf_loc.scroll_into_view_if_needed(timeout=3000)
                await wf_loc.click(timeout=5000, force=True)
                log_event(f"Work mode filter applied: '{work_mode}'", "FILTERING")
                await asyncio.sleep(2.5)
        except Exception as exc:
            log_event(f"Work mode filter note: {exc}")


def is_card_stale(posted_text: str, freshness_days: str) -> bool:
    """
    Guards against stale cards when Naukri ignores freshness filters.
    Returns True if the card's posted age clearly exceeds `freshness_days`.
    """
    if not posted_text:
        return False
    txt = posted_text.lower().strip()
    if any(recent in txt for recent in ["just now", "few hours", "hour ago", "hours ago", "today"]):
        return False

    try:
        max_days = int(freshness_days)
    except ValueError:
        return False

    match = re.search(r"(\d+)\s*(?:day|days|d)\b", txt)
    if match:
        days_ago = int(match.group(1))
        return days_ago > max_days

    if "week" in txt or "month" in txt:
        return True

    return False


async def run_batch(config: dict):
    global STOP_FLAG, SKIP_NEXT_FLAG
    if WORKER_STATE["running"]:
        return {"status": "already_running"}

    STOP_FLAG = False
    SKIP_NEXT_FLAG = False
    run_id = f"nk_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    profile = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
    start_automation_run(run_id, mode="naukri_batch", portal="naukri", total_jobs=int(config.get("max_jobs", 2)), metadata=config)
    record_event("BATCH_STARTED", f"Started Naukri batch {run_id}", portal="naukri")
    WORKER_STATE.update({
        "running": True,
        "step": "STARTING",
        "scope": "Scope: page",
        "turn_number": 0,
        "current_job": "",
        "current_company": "",
        "current_location": "",
        "last_question": "",
        "last_ai_answer": "",
        "applied_count": 0,
        "skipped_count": 0,
        "logs": [],
    })

    keywords = config.get("keywords", "Cloud Engineer, DevOps Engineer")
    experience = str(config.get("experience", "6") or "6")
    locations = config.get("locations", "Mumbai, Navi Mumbai, Thane, Pune")
    freshness = str(config.get("freshness", "1"))
    work_mode = config.get("work_mode", "Hybrid")
    semi_auto = bool(config.get("semi_auto", True))
    safe_test_limit = int(config.get("safe_test_limit", 2) or 2)
    enforce_safe = bool(config.get("enforce_safe_limit", semi_auto))
    requested_max = max(1, int(config.get("max_jobs", 2) or 2))
    max_jobs = min(requested_max, safe_test_limit) if enforce_safe else requested_max
    if enforce_safe and requested_max > safe_test_limit:
        log_event(f"Safe Test Limit enforced: requested max_jobs={requested_max} clamped to {max_jobs}", "SAFETY_CLAMP")

    custom_allow = [k.strip() for k in config.get("target_keywords", "").split(",") if k.strip()]
    allowlist = custom_allow if custom_allow else DEFAULT_ALLOWLIST

    custom_block = [k.strip() for k in config.get("excluded_keywords", "").split(",") if k.strip()]
    blocklist = custom_block if custom_block else list(set(DEFAULT_BLOCKLIST + profile.get("exclude_title_keywords", [])))

    allowed_cities = [c.strip().lower() for c in locations.split(",") if c.strip()]
    if work_mode.lower() == "remote":
        allowed_cities.append("remote")

    seen_keys: set[tuple[str, str, str]] = set()

    try:
        async with async_playwright() as p:
            from routers.dashboard import get_cdp_endpoint
            cdp_info = get_cdp_endpoint()
            if not cdp_info.get("connected") or not cdp_info.get("ws_url"):
                raise RuntimeError(f"Chrome CDP unavailable: {cdp_info.get('error', 'No DevTools endpoint on :9222')}")
            browser = await p.chromium.connect_over_cdp(cdp_info["ws_url"], timeout=10000)
            context = browser.contexts[0]

            search_page = None
            for pg in context.pages:
                if "naukri.com" in pg.url:
                    search_page = pg
                    break
            if search_page is None:
                search_page = await context.new_page()

            await search_page.bring_to_front()
            log_event(f"Opening Naukri search bar (exp={experience}, loc={locations})...", "SEARCHING")

            await search_page.goto("https://www.naukri.com/mnjuser/homepage", wait_until="domcontentloaded", timeout=30000)
            await asyncio.sleep(2.5)
            if STOP_FLAG:
                log_event("Stopped by user.", "STOPPED")
                return

            try:
                search_bar = search_page.locator(".nI-gNb-sb__main, input[placeholder*='Skills']").first
                if await search_bar.count() > 0:
                    await search_bar.click(timeout=5000)
                    await asyncio.sleep(0.5)

                kw_input = search_page.locator("input[placeholder*='Skills'], input[placeholder*='keyword']").first
                if await kw_input.count() > 0:
                    await kw_input.fill(keywords)

                exp_dropdown = search_page.locator("#experienceDD, input[placeholder*='experience']").first
                if await exp_dropdown.count() > 0:
                    await exp_dropdown.click(timeout=4000)
                    await asyncio.sleep(0.4)
                    exp_opt = search_page.locator(f"li:has-text('{experience} year'), span:has-text('{experience} year')").first
                    if await exp_opt.count() > 0:
                        await exp_opt.click(timeout=4000)

                loc_input = search_page.locator("input[placeholder*='location'], input[placeholder*='Location']").first
                if await loc_input.count() > 0:
                    await loc_input.fill(locations)

                search_btn = search_page.locator("button.nI-gNb-sb__icon-wrapper, button:has-text('Search')").first
                if await search_btn.count() > 0:
                    await search_btn.click(timeout=5000)
                    await asyncio.sleep(3.0)
            except Exception as sb_exc:
                log_event(f"Search bar fallback to URL: {sb_exc}")
                search_url = (
                    f"https://www.naukri.com/jobs-in-india"
                    f"?k={quote_plus(keywords)}&l={quote_plus(locations)}"
                    f"&experience={quote_plus(experience)}&jobAge={quote_plus(freshness)}"
                )
                await search_page.goto(search_url, wait_until="domcontentloaded", timeout=30000)
                await asyncio.sleep(3.0)

            if STOP_FLAG:
                log_event("Stopped by user.", "STOPPED")
                return

            await apply_naukri_filters(search_page, experience, freshness, work_mode)
            if STOP_FLAG:
                log_event("Stopped by user.", "STOPPED")
                return

            card_selector = "div.srp-jobtuple-wrapper, div.cust-job-tuple, article.jobTuple"
            try:
                await search_page.wait_for_selector(card_selector, timeout=15000)
            except Exception:
                log_event("No job cards rendered on page (check filters or login).", "FINISHED")
                return

            job_cards = search_page.locator(card_selector)
            found_count = await job_cards.count()
            total_to_scan = found_count
            log_event(f"Found {found_count} filtered jobs. Target max applied: {max_jobs}...", "SCANNING")

            for idx in range(total_to_scan):
                if STOP_FLAG:
                    log_event("Stopped by user.", "STOPPED")
                    break
                if WORKER_STATE["applied_count"] >= max_jobs:
                    log_event(f"Reached target limit ({max_jobs} applied).", "FINISHED")
                    break

                card = job_cards.nth(idx)
                try:
                    await card.scroll_into_view_if_needed(timeout=3000)
                except Exception:
                    pass

                title_link = card.locator("a.title, .row1 a").first
                if await title_link.count() == 0:
                    continue

                job_title = await safe_text(title_link, "Unknown Role")
                job_url = await title_link.get_attribute("href") or ""
                company = await safe_text(card.locator("a.comp-name, .row2 a, .comp-name"), "Confidential")
                location = await safe_text(card.locator(".locWdth, .loc-wrap span, .loc"), "")
                posted_age = await safe_text(card.locator(".job-post-day, .fleft.posted-date, span[class*='date'], span[class*='day']"), "")

                WORKER_STATE.update({
                    "current_job": job_title,
                    "current_company": company,
                    "current_location": location,
                })

                if is_card_stale(posted_age, freshness):
                    log_event(f"[{idx+1}/{total_to_scan}] Skipped stale job ({posted_age}): {job_title}")
                    WORKER_STATE["skipped_count"] += 1
                    continue

                dedup_key = (
                    re.sub(r"\W+", "", job_title.lower()),
                    company.lower().strip(),
                    job_url.split("?")[0],
                )
                if dedup_key in seen_keys:
                    log_event(f"[{idx+1}/{total_to_scan}] Duplicate skipped: {job_title} @ {company}")
                    WORKER_STATE["skipped_count"] += 1
                    continue
                seen_keys.add(dedup_key)

                if is_already_processed(job_url):
                    log_event(f"[{idx+1}/{total_to_scan}] Already processed: {job_title}")
                    WORKER_STATE["skipped_count"] += 1
                    continue

                eligible, reason = is_role_eligible(job_title, allowlist, blocklist)
                if not eligible:
                    log_event(f"[{idx+1}/{total_to_scan}] Skipped ({reason}): {job_title}")
                    log_job(job_title, company, location, job_url, "SKIPPED_ROLE_MISMATCH", [], sync_sheet=False)
                    WORKER_STATE["skipped_count"] += 1
                    continue

                if location and allowed_cities:
                    loc_lower = location.lower()
                    if not any(city in loc_lower for city in allowed_cities) and "remote" not in loc_lower:
                        log_event(f"[{idx+1}/{total_to_scan}] Skipped city ({location}): {job_title}")
                        log_job(job_title, company, location, job_url, "SKIPPED_LOCATION_MISMATCH", [], sync_sheet=False)
                        WORKER_STATE["skipped_count"] += 1
                        continue

                if STOP_FLAG:
                    break

                log_event(f"[{idx+1}/{total_to_scan}] Opening: {job_title} @ {company}", "OPENING_JOB")

                job_page = None
                try:
                    async with context.expect_page(timeout=8000) as new_page_info:
                        await title_link.click()
                    job_page = await new_page_info.value
                except Exception:
                    if job_url:
                        full_url = job_url if job_url.startswith("http") else f"https://www.naukri.com{job_url}"
                        job_page = await context.new_page()
                        await job_page.goto(full_url, wait_until="domcontentloaded", timeout=25000)

                if job_page is None:
                    log_event(f"Could not open tab for {job_title}")
                    continue

                confirmed = False
                keep_open_for_review = False
                try:
                    await job_page.wait_for_load_state("domcontentloaded", timeout=20000)
                    await job_page.bring_to_front()
                    await asyncio.sleep(random.uniform(2.0, 3.0))
                    if STOP_FLAG:
                        break

                    already_btn = job_page.locator("#already-applied, button:has-text('Applied')").first
                    if await already_btn.count() > 0 and await already_btn.is_visible():
                        log_event(f"Already applied on Naukri: {job_title}")
                        WORKER_STATE["skipped_count"] += 1
                        continue

                    apply_btn = job_page.locator("#apply-button, button:has-text('Apply')").first
                    if await apply_btn.count() == 0 or not await apply_btn.is_visible():
                        log_event(f"No Apply button found on {job_title}")
                        WORKER_STATE["skipped_count"] += 1
                        continue

                    btn_text = (await apply_btn.inner_text()).strip().lower()
                    if "company site" in btn_text:
                        log_event(f"Skipped external company site: {job_title}")
                        log_job(job_title, company, location, job_page.url, "SKIPPED_EXTERNAL_SITE", [], sync_sheet=False)
                        WORKER_STATE["skipped_count"] += 1
                        continue

                    log_event(f"Clicking Apply on: {job_title}", "APPLYING")
                    before_pages = list(context.pages)
                    await apply_btn.click()

                    def _on_turn_state(st: dict):
                        msg = st.pop("log", None)
                        WORKER_STATE.update({k: v for k, v in st.items() if v is not None})
                        if msg:
                            log_event(msg)

                    engine_cfg = load_engine_config(
                        {"pause_before_chat_save": False} if not config.get("pause_before_chat_save") else {"pause_before_chat_save": True}
                    )
                    naukri_adapter = NaukriAdapter()
                    turn_res = await naukri_adapter.apply_and_run_chat_turns(
                        context=context,
                        job_page=job_page,
                        before_pages=before_pages,
                        apply_locator=apply_btn,
                        job_title=job_title,
                        company=company,
                        location=location,
                        preferred_ai=config.get("preferred_ai", "chatgpt"),
                        on_state=_on_turn_state,
                        stop_check=lambda: STOP_FLAG,
                        cfg_overrides=engine_cfg,
                    )

                    status = turn_res.get("status", "FAILED")
                    qa_pairs = turn_res.get("qa_pairs", [])
                    reason = turn_res.get("reason", "")

                    if status == "PAUSED_FOR_REVIEW":
                        keep_open_for_review = True
                        SKIP_NEXT_FLAG = False
                        log_event(f"PAUSED_FOR_REVIEW on '{job_title}' (pause_before_chat_save).", "PAUSED_FOR_REVIEW")
                        while not STOP_FLAG and not SKIP_NEXT_FLAG and not job_page.is_closed():
                            try:
                                pt = await job_page.locator("body").inner_text()
                                if re.search(r"applied to|successfully applied|application submitted|you have applied", pt, re.I):
                                    status = "APPLIED"
                                    keep_open_for_review = False
                                    break
                            except Exception:
                                break
                            await asyncio.sleep(0.6)

                    if SKIP_NEXT_FLAG or status in ("SKIPPED_NO_MATCHING_OPTION", "SKIPPED_AI_HONESTY", "EXTERNAL_REDIRECT", "ALREADY_APPLIED"):
                        SKIP_NEXT_FLAG = False
                        keep_open_for_review = False
                        db_status = status if status != "APPLIED" else "SKIPPED_USER_REVIEW"
                        log_job(job_title, company, location, job_page.url if not job_page.is_closed() else job_url, db_status, qa_pairs, sync_sheet=False)
                        WORKER_STATE["skipped_count"] += 1
                        log_event(f"{db_status}: {job_title} ({reason})")
                    elif status == "NEEDS_LOGIN":
                        keep_open_for_review = True
                        log_event(f"Paused portal (login/captcha required): {reason}", "NEEDS_LOGIN")
                        break
                    elif status == "APPLIED":
                        keep_open_for_review = False
                        confirmed = True
                        log_job(job_title, company, location, job_page.url if not job_page.is_closed() else job_url, "APPLIED", qa_pairs, sync_sheet=True)
                        WORKER_STATE["applied_count"] += 1
                        log_event(f"SUCCESS (APPLIED): {job_title} @ {company}", "SUBMITTED")
                    else:
                        log_job(job_title, company, location, job_page.url if not job_page.is_closed() else job_url, status or "FAILED", qa_pairs, sync_sheet=False)
                        WORKER_STATE["skipped_count"] += 1
                        log_event(f"{status}: {job_title} @ {company} ({reason})")
                finally:
                    if job_page is not None and not job_page.is_closed() and not keep_open_for_review:
                        await job_page.close()
                    await search_page.bring_to_front()
                    await asyncio.sleep(random.uniform(2.0, 3.5))

        log_event("Batch completed.", "FINISHED")
        finish_automation_run(run_id, "finished", applied_count=WORKER_STATE["applied_count"], skipped_count=WORKER_STATE["skipped_count"])
    except Exception as exc:
        log_event(f"Batch error: {exc}", "ERROR")
        finish_automation_run(run_id, "error", applied_count=WORKER_STATE["applied_count"], skipped_count=WORKER_STATE["skipped_count"], failed_count=1)
    finally:
        WORKER_STATE["running"] = False
