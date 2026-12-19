import requests
from fastapi import APIRouter

import naukri_worker
from db import DB_PATH, get_dashboard_metrics, list_automation_runs, list_events
from event_bus import ws_hub
from workday_portal import PORTAL_STATE

router = APIRouter(tags=["dashboard"])


def get_cdp_endpoint() -> dict:
    """Probe 127.0.0.1:9222 and localhost:9222 for a real Chrome DevTools /json/version with webSocketDebuggerUrl."""
    errors: list[str] = []
    for base in ("http://127.0.0.1:9222", "http://localhost:9222"):
        try:
            ver = requests.get(f"{base}/json/version", timeout=1.2)
            if ver.status_code != 200:
                errors.append(f"{base}/json/version -> HTTP {ver.status_code}")
                continue
            ver_json = ver.json()
            ws_url = str(ver_json.get("webSocketDebuggerUrl") or "").strip()
            if not ws_url:
                errors.append(f"{base}/json/version missing webSocketDebuggerUrl")
                continue
            lst = requests.get(f"{base}/json/list", timeout=1.2)
            tabs = lst.json() if lst.status_code == 200 else []
            page_tabs = [
                {
                    "id": t.get("id", ""),
                    "title": t.get("title", ""),
                    "url": t.get("url", ""),
                }
                for t in tabs
                if t.get("type") == "page" and str(t.get("url", "")).startswith("http")
            ]
            ai_connected = any(
                "chatgpt.com" in t["url"].lower() or "gemini.google.com" in t["url"].lower()
                for t in page_tabs
            )
            return {
                "connected": True,
                "http_url": base,
                "ws_url": ws_url,
                "browser": ver_json.get("Browser", ""),
                "ai_tab_ready": ai_connected,
                "tabs": page_tabs,
                "tab_count": len(page_tabs),
            }
        except Exception as exc:
            errors.append(f"{base}: {exc}")
    return {
        "connected": False,
        "http_url": "",
        "ws_url": "",
        "ai_tab_ready": False,
        "tabs": [],
        "tab_count": 0,
        "error": "; ".join(errors) or "Port 9222 unreachable",
    }


def _probe_cdp_tabs() -> dict:
    return get_cdp_endpoint()


@router.get("/health")
def health_check():
    cdp = _probe_cdp_tabs()
    return {
        "status": "healthy",
        "db_exists": DB_PATH.exists(),
        "cdp_connected": cdp["connected"],
        "ai_tab_ready": cdp.get("ai_tab_ready", False),
        "ws_clients": ws_hub.client_count,
    }


@router.get("/browser/health")
def browser_health():
    cdp = _probe_cdp_tabs()
    return {
        **cdp,
        "extension_endpoint": "http://127.0.0.1:8765",
        "ws_clients": ws_hub.client_count,
    }


@router.get("/dashboard")
def dashboard_overview():
    data = get_dashboard_metrics()
    cdp = _probe_cdp_tabs()
    nk = naukri_worker.WORKER_STATE
    return {
        **data,
        "automation": {
            "running": nk.get("running", False) or PORTAL_STATE.get("active", False),
            "portal_state": PORTAL_STATE,
            "naukri_state": nk,
        },
        "health": {
            "backend": "online",
            "cdp_connected": cdp["connected"],
            "ai_tab_ready": cdp.get("ai_tab_ready", False),
            "active_tabs": cdp.get("tab_count", 0),
            "ws_clients": ws_hub.client_count,
        },
    }


@router.get("/events")
def get_events(limit: int = 80):
    return {"items": list_events(limit=limit)}


@router.get("/automation/runs")
def get_automation_runs(limit: int = 20):
    return {"items": list_automation_runs(limit=limit)}


@router.post("/automation/stop")
async def stop_all_automation():
    naukri_worker.STOP_FLAG = True
    naukri_worker.SKIP_NEXT_FLAG = True
    PORTAL_STATE["active"] = False
    PORTAL_STATE["step"] = "STOPPED"
    await ws_hub.broadcast("automation_stopped", {"message": "Automation stop requested from dashboard."})
    return {"status": "stopping"}
