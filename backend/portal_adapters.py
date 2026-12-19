import asyncio
import re
from typing import Any, Dict, List
from playwright.async_api import Page, async_playwright

DEFAULT_EXCLUDED_ROLE_TERMS = [
    "developer",
    "software engineer",
    "ai engineer",
    "ml engineer",
    "data scientist",
    "full stack",
    "fullstack",
    "frontend",
    "front-end",
    "backend",
    "back-end",
    "qa",
    "test",
]

DEFAULT_ALLOW_ROLE_TERMS = [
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


def is_blocked_button_text(text: str) -> bool:
    return bool(re.search(r"\b(cancel|back|close|sign\s*in|log\s*in|discard|delete|remove|submit)\b", text or "", re.I))


def _matches_keyword(title_lower: str, term: str) -> bool:
    t = (term or "").strip().lower()
    if not t:
        return False
    if len(t) <= 3:
        return re.search(rf"\b{re.escape(t)}\b", title_lower) is not None
    return t in title_lower


def is_preferred_role(
    job_title: str,
    allow_terms: List[str] | None = None,
    excluded_terms: List[str] | None = None,
) -> tuple[bool, str]:
    title_lower = (job_title or "").lower()
    for bad in (excluded_terms if excluded_terms is not None else DEFAULT_EXCLUDED_ROLE_TERMS):
        if _matches_keyword(title_lower, bad):
            return False, f"excluded ({bad})"
    allow = allow_terms if allow_terms is not None else DEFAULT_ALLOW_ROLE_TERMS
    if allow and not any(_matches_keyword(title_lower, good) for good in allow):
        return False, "missing target keyword"
    return True, ""


def normalize_preferences(prefs: Dict[str, Any] | None) -> Dict[str, Any]:
    raw = prefs or {}
    return {
        "keywords": (raw.get("keywords") or "Cloud Engineer, DevOps Engineer, AWS, Azure, GCP, Kubernetes, SRE").strip(),
        "locations": (raw.get("locations") or "Mumbai, Navi Mumbai, Thane, Pune, Remote").strip(),
        "experience": str(raw.get("experience") or "6").strip(),
        "freshness": str(raw.get("freshness") or "1").strip(),
        "work_mode": (raw.get("work_mode") or "Hybrid").strip(),
        "max_jobs": max(1, int(raw.get("max_jobs") or 2)),
        "semi_auto": bool(raw.get("semi_auto", True)),
        "target_keywords": [k.strip() for k in (raw.get("target_keywords") or "").split(",") if k.strip()],
        "excluded_keywords": [k.strip() for k in (raw.get("excluded_keywords") or "").split(",") if k.strip()],
    }


class BasePortalFilterAdapter:
    portal_name = "generic"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "status": "ready",
            "portal": self.portal_name,
            "message": f"[{self.portal_name}] Shared preferences loaded ({prefs['keywords']} | {prefs['locations']}).",
        }


class NaukriPortalFilterAdapter(BasePortalFilterAdapter):
    portal_name = "naukri"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        from naukri_worker import apply_naukri_filters

        kw = page.get_by_placeholder(re.compile(r"skills|designation|companies|keyword", re.I)).first
        if await kw.count() > 0 and await kw.is_visible():
            await kw.fill(prefs["keywords"])
        loc = page.get_by_placeholder(re.compile(r"location", re.I)).first
        if await loc.count() > 0 and await loc.is_visible():
            await loc.fill(prefs["locations"])
        search_btn = page.get_by_role("button", name=re.compile(r"search", re.I)).first
        if await search_btn.count() > 0 and await search_btn.is_visible():
            await search_btn.click(timeout=4000)
            await asyncio.sleep(2.0)

        await apply_naukri_filters(page, prefs["experience"], prefs["freshness"], prefs["work_mode"])
        return {
            "status": "applied",
            "portal": self.portal_name,
            "message": f"[naukri] Applied exp={prefs['experience']}, freshness={prefs['freshness']}d, mode={prefs['work_mode']}.",
        }


class LinkedInPortalFilterAdapter(BasePortalFilterAdapter):
    portal_name = "linkedin"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        actions = []
        kw_box = page.get_by_role("combobox", name=re.compile(r"search by title|skill|company", re.I)).first
        if await kw_box.count() == 0:
            kw_box = page.get_by_placeholder(re.compile(r"title.*skill|search", re.I)).first
        if await kw_box.count() > 0 and await kw_box.is_visible():
            await kw_box.fill(prefs["keywords"].split(",")[0].strip())
            actions.append("keywords")

        loc_box = page.get_by_role("combobox", name=re.compile(r"city|state|location|zip", re.I)).first
        if await loc_box.count() == 0:
            loc_box = page.get_by_placeholder(re.compile(r"city|location", re.I)).first
        if await loc_box.count() > 0 and await loc_box.is_visible():
            await loc_box.fill(prefs["locations"].split(",")[0].strip())
            await loc_box.press("Enter")
            actions.append("location")

        if prefs["freshness"] == "1":
            date_btn = page.get_by_role("button", name=re.compile(r"date posted", re.I)).first
            if await date_btn.count() > 0 and await date_btn.is_visible():
                await date_btn.click(timeout=3000)
                past24 = page.get_by_text(re.compile(r"past 24 hours", re.I)).first
                if await past24.count() > 0:
                    await past24.click(timeout=3000)
                    actions.append("past_24h")

        easy_btn = page.get_by_role("button", name=re.compile(r"easy apply filter", re.I)).first
        if await easy_btn.count() == 0:
            easy_btn = page.get_by_text(re.compile(r"^easy apply$", re.I)).first
        if await easy_btn.count() > 0 and await easy_btn.is_visible():
            pressed = await easy_btn.get_attribute("aria-pressed")
            if pressed != "true":
                await easy_btn.click(timeout=3000)
                actions.append("easy_apply_filter")

        apply_modal_btn = page.get_by_role("button", name=re.compile(r"easy apply", re.I)).first
        if await apply_modal_btn.count() > 0 and await apply_modal_btn.is_visible():
            aria_p = await apply_modal_btn.get_attribute("aria-pressed")
            if aria_p is None:
                await apply_modal_btn.click(timeout=3000)
                actions.append("opened_easy_apply_modal")

        return {
            "status": "applied" if actions else "ready",
            "portal": self.portal_name,
            "actions": actions,
            "message": f"[linkedin] Semantic filter actions: {', '.join(actions) or 'no filter controls on current view'}.",
        }


class IndeedPortalFilterAdapter(BasePortalFilterAdapter):
    portal_name = "indeed"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        actions = []
        what_box = page.get_by_label(re.compile(r"what|job title|keywords", re.I)).first
        if await what_box.count() == 0:
            what_box = page.get_by_placeholder(re.compile(r"job title|keywords|company", re.I)).first
        if await what_box.count() > 0 and await what_box.is_visible():
            await what_box.fill(prefs["keywords"].split(",")[0].strip())
            actions.append("what")

        where_box = page.get_by_label(re.compile(r"where|city|location", re.I)).first
        if await where_box.count() == 0:
            where_box = page.get_by_placeholder(re.compile(r"city|state|remote|location", re.I)).first
        if await where_box.count() > 0 and await where_box.is_visible():
            await where_box.fill(prefs["locations"].split(",")[0].strip())
            actions.append("where")

        find_btn = page.get_by_role("button", name=re.compile(r"find jobs|search", re.I)).first
        if actions and await find_btn.count() > 0 and await find_btn.is_visible():
            await find_btn.click(timeout=3000)
            actions.append("search")

        return {
            "status": "applied" if actions else "ready",
            "portal": self.portal_name,
            "actions": actions,
            "message": f"[indeed] Applied: {', '.join(actions) or 'screening form active'}.",
        }


class HiristPortalFilterAdapter(BasePortalFilterAdapter):
    portal_name = "hirist"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        actions = []
        kw_box = page.get_by_placeholder(re.compile(r"search.*jobs|skills|role|designation", re.I)).first
        if await kw_box.count() > 0 and await kw_box.is_visible():
            await kw_box.fill(prefs["keywords"].split(",")[0].strip())
            await kw_box.press("Enter")
            actions.append("keywords")
        return {
            "status": "applied" if actions else "ready",
            "portal": self.portal_name,
            "actions": actions,
            "message": f"[hirist] Applied: {', '.join(actions) or 'screening page ready for Auto-Fill'}.",
        }


class InstahirePortalFilterAdapter(BasePortalFilterAdapter):
    portal_name = "instahire"

    async def apply_filters(self, page: Page, prefs: Dict[str, Any]) -> Dict[str, Any]:
        actions = []
        kw_box = page.get_by_placeholder(re.compile(r"skill|role|search", re.I)).first
        if await kw_box.count() > 0 and await kw_box.is_visible():
            await kw_box.fill(prefs["keywords"].split(",")[0].strip())
            actions.append("keywords")
        loc_box = page.get_by_placeholder(re.compile(r"location|city", re.I)).first
        if await loc_box.count() > 0 and await loc_box.is_visible():
            await loc_box.fill(prefs["locations"].split(",")[0].strip())
            actions.append("locations")
        return {
            "status": "applied" if actions else "ready",
            "portal": self.portal_name,
            "actions": actions,
            "message": f"[instahire] Applied: {', '.join(actions) or 'opportunities page ready'}.",
        }


class WorkdayPortalNavigationAdapter(BasePortalFilterAdapter):
    portal_name = "workday"

    async def click_save_and_continue(self, page: Page) -> bool:
        next_btn = page.locator(
            "button[data-automation-id='bottom-navigation-next-button'], "
            "button:has-text('Save and Continue')"
        ).first
        if await next_btn.count() > 0 and await next_btn.is_visible():
            txt = (await next_btn.inner_text()).strip()
            if not is_blocked_button_text(txt):
                await next_btn.click(timeout=4000)
                return True
        return False


def get_portal_filter_adapter(portal_or_url: str = "") -> BasePortalFilterAdapter:
    key = (portal_or_url or "").lower()
    if "naukri" in key:
        return NaukriPortalFilterAdapter()
    if "linkedin" in key:
        return LinkedInPortalFilterAdapter()
    if "indeed" in key:
        return IndeedPortalFilterAdapter()
    if "hirist" in key:
        return HiristPortalFilterAdapter()
    if "instahire" in key or "instahyre" in key:
        return InstahirePortalFilterAdapter()
    if "workday" in key or "myworkdayjobs" in key:
        return WorkdayPortalNavigationAdapter()
    return BasePortalFilterAdapter()


async def run_portal_filters_over_cdp(url: str = "", portal: str = "", prefs: Dict[str, Any] | None = None) -> Dict[str, Any]:
    norm_prefs = normalize_preferences(prefs)
    try:
        async with async_playwright() as p:
            browser = await p.chromium.connect_over_cdp("http://localhost:9222")
            context = browser.contexts[0]
            target_page = None
            clean_target = (url or "").split("#")[0]
            for pg in context.pages:
                if pg.is_closed():
                    continue
                if clean_target and pg.url.startswith("http") and clean_target in pg.url:
                    target_page = pg
                    break
            if target_page is None:
                for pg in context.pages:
                    if not pg.is_closed() and pg.url.startswith("http") and "chatgpt.com" not in pg.url and "gemini.google.com" not in pg.url:
                        target_page = pg
                        break
            if target_page is None:
                return {"status": "error", "portal": portal or "generic", "message": "No active HTTP portal tab found."}

            await target_page.bring_to_front()
            adapter = get_portal_filter_adapter(f"{portal} {target_page.url}")
            return await adapter.apply_filters(target_page, norm_prefs)
    except Exception as exc:
        return {"status": "error", "portal": portal or "generic", "message": str(exc)}
