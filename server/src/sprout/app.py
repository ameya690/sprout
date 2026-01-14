from __future__ import annotations

import hmac
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request, WebSocket
from fastapi.websockets import WebSocketDisconnect, WebSocketState
from pydantic import BaseModel, Field
from redis.asyncio import Redis

from sprout.config import Settings, get_settings
from sprout.lessons.curriculum import Curriculum, default_curriculum
from sprout.memory.store import MemoryStore
from sprout.providers import Providers, build_providers
from sprout.session import Session

log = logging.getLogger("sprout")


class RatingIn(BaseModel):
    score: int = Field(ge=1, le=5)
    note: str = Field(default="", max_length=500)


def get_memory(request: Request) -> MemoryStore:
    store: MemoryStore = request.app.state.memory
    return store


def require_parent(request: Request, authorization: Annotated[str, Header()] = "") -> None:
    settings: Settings = request.app.state.settings
    expected = f"Bearer {settings.api_token.get_secret_value()}"
    if not hmac.compare_digest(authorization.encode(), expected.encode()):
        raise HTTPException(status_code=401, detail="unauthorized")


class WebSocketTransport:
    def __init__(self, ws: WebSocket) -> None:
        self.ws = ws

    async def send_text(self, data: str) -> None:
        await self.ws.send_text(data)

    async def send_bytes(self, data: bytes) -> None:
        await self.ws.send_bytes(data)

    async def receive(self) -> str | bytes | None:
        try:
            msg = await self.ws.receive()
        except (WebSocketDisconnect, RuntimeError):
            return None
        if msg["type"] == "websocket.disconnect":
            return None
        if msg.get("bytes") is not None:
            return bytes(msg["bytes"])
        text: str | None = msg.get("text")
        return text

    async def close(self, code: int = 1000) -> None:
        if self.ws.application_state != WebSocketState.DISCONNECTED:
            await self.ws.close(code)


def create_app(
    settings: Settings | None = None,
    providers: Providers | None = None,
    redis: Redis | None = None,
    curriculum: Curriculum | None = None,
) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        r = redis or Redis.from_url(settings.redis_url, decode_responses=True)
        app.state.memory = MemoryStore(r)
        app.state.providers = providers or build_providers(settings)
        app.state.curriculum = curriculum or default_curriculum()
        log.info("sprout up: providers=%s", settings.providers.value)
        yield
        if redis is None:
            await r.aclose()

    app = FastAPI(title="Sprout", version="0.1.0", lifespan=lifespan)
    app.state.settings = settings

    @app.get("/healthz")
    async def healthz(request: Request) -> dict[str, Any]:
        await request.app.state.memory.r.ping()
        return {"ok": True, "providers": settings.providers.value}

    @app.websocket("/v1/session")
    async def session(ws: WebSocket) -> None:
        await ws.accept()
        s = Session(
            WebSocketTransport(ws),
            ws.app.state.providers,
            ws.app.state.memory,
            settings,
            ws.app.state.curriculum,
        )
        try:
            await s.run()
        finally:
            await WebSocketTransport(ws).close()

    # Post-session rating, for when the session already closed (Sprout said goodbye).
    @app.post("/v1/sessions/{session_id}/rating", dependencies=[Depends(require_parent)])
    async def rate_session(
        session_id: str, body: RatingIn, store: Annotated[MemoryStore, Depends(get_memory)]
    ) -> dict[str, Any]:
        sess = await store.get_session(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="unknown or expired session")
        await store.record_rating(
            {
                "session": session_id,
                "child": sess["child_id"],
                "mouth_sync": sess.get("mouth_sync", "tuned"),
                "score": body.score,
                "note": body.note,
            }
        )
        return {"ok": True}

    # Parent controls. The same shared token as the app: this is a demo, not a
    # production auth model (see README, "What this isn't").
    @app.get("/v1/parent/children/{child_id}", dependencies=[Depends(require_parent)])
    async def export_child(
        child_id: str, store: Annotated[MemoryStore, Depends(get_memory)]
    ) -> dict[str, Any]:
        return await store.export_child(child_id)

    @app.delete("/v1/parent/children/{child_id}", dependencies=[Depends(require_parent)])
    async def forget_child(
        child_id: str, store: Annotated[MemoryStore, Depends(get_memory)]
    ) -> dict[str, Any]:
        deleted = await store.forget_child(child_id)
        return {"ok": True, "keys_deleted": deleted}

    return app


def main() -> None:
    import uvicorn

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    s = get_settings()
    uvicorn.run(create_app(s), host="0.0.0.0", port=8000, ws_ping_interval=20)


if __name__ == "__main__":
    main()
