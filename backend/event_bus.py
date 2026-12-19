import asyncio
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Set
from fastapi import WebSocket

IST = timezone(timedelta(hours=5, minutes=30))


class DashboardWebSocketHub:
    """Broadcasts live automation, verification, and CRM events to connected dashboard clients."""

    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        self._loop = asyncio.get_running_loop()
        self._clients.add(ws)

    def disconnect(self, ws: WebSocket) -> None:
        self._clients.discard(ws)

    @property
    def client_count(self) -> int:
        return len(self._clients)

    async def broadcast(self, event_type: str, payload: Dict[str, Any] | None = None) -> None:
        if not self._clients:
            return
        msg = {
            "event": event_type,
            "timestamp": datetime.now(IST).isoformat(),
            **(payload or {}),
        }
        stale: list[WebSocket] = []
        for ws in list(self._clients):
            try:
                await ws.send_json(msg)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._clients.discard(ws)

    def publish_nowait(self, event_type: str, payload: Dict[str, Any] | None = None) -> None:
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(self.broadcast(event_type, payload))
        except RuntimeError:
            if self._loop and self._loop.is_running():
                asyncio.run_coroutine_threadsafe(self.broadcast(event_type, payload), self._loop)


ws_hub = DashboardWebSocketHub()
