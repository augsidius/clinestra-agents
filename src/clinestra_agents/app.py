"""Run the agents on their own, or attach them to an app you already have."""
from __future__ import annotations

import os
from typing import Any, Dict, List, Optional

from clinestra import Actor, ClinestraError, Harness
from clinestra.settings import database_url, load_env
from clinestra.storage import store_from_url
from clinestra.tools import registry
from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ._version import __version__
from .auth import from_env as auth_from_env
from .routes import default_site, mount_ai
from .runtime import TenantLLM, current_site

__all__ = ["attach", "create_app"]


def attach(app: FastAPI, h: Harness, auth) -> None:
    """Add the AI routes to ``app``. ``auth`` is any callable that turns a request into an ``Actor``."""
    if h.llm is None:
        h.llm = TenantLLM(h.store, default_site=default_site(auth))  # the site's own model; falsy until one is configured

    @app.middleware("http")
    async def _site_context(request: Request, call_next):
        site = None
        if request.headers.get("authorization") or request.headers.get("x-api-key") or request.headers.get("x-actor-id"):
            try:
                site = auth(request).site
            except Exception:  # noqa: BLE001 - the route's own auth dependency reports the error
                site = None
        token = current_site.set(site)
        try:
            return await call_next(request)
        finally:
            current_site.reset(token)

    mount_ai(app, h, auth)


class ToolCallIn(BaseModel):
    name: str
    args: Dict[str, Any] = Field(default_factory=dict)
    scope: str = "patient"
    patient_id: Optional[str] = None
    encounter_id: Optional[str] = None


def _harness_from_env() -> Harness:
    from .providers.augsidius import from_env
    packs = [p for p in os.environ.get("CLINESTRA_PACKS", "core").split(",") if p]
    return Harness(store=store_from_url(database_url()), packs=packs, **from_env())


def create_app(harness: Optional[Harness] = None, auth=None) -> FastAPI:
    """A server with only the agents and their tools. It shares its database with whatever holds the records."""
    load_env()
    h = harness or _harness_from_env()
    auth = auth or auth_from_env()
    if auth is None:
        raise RuntimeError("No authentication configured. Pass auth=..., set CLINESTRA_API_KEYS=/path/keys.json, "
                           "or for local development set CLINESTRA_DEV_AUTH=1.")
    app = FastAPI(title="Clinestra Agents", version=__version__)
    app.state.harness = h

    @app.exception_handler(ClinestraError)
    async def _err(request: Request, exc: ClinestraError):
        return JSONResponse(status_code=exc.status_code, content={"error": type(exc).__name__, "detail": str(exc)})

    def me(request: Request) -> Actor:
        return auth(request)

    @app.get("/v1/health", tags=["system"])
    def health() -> dict:
        return {"status": "ok", "version": __version__, "packs": sorted(h.packs), "llm": bool(h.llm)}

    @app.get("/v1/tools", tags=["Tools"], summary="Tool definitions for a context")
    def tools(actor: Actor = Depends(me), scope: str = "patient", patient_id: Optional[str] = None,
              encounter_id: Optional[str] = None) -> List[dict]:
        return registry(h).definitions({"scope": scope, "patient_id": patient_id, "encounter_id": encounter_id}, actor)

    @app.post("/v1/tools/call", tags=["Tools"], summary="Call a tool as the signed-in user")
    def call(body: ToolCallIn, actor: Actor = Depends(me)) -> Any:
        return registry(h).call(actor, body.name, body.args, {"scope": body.scope, "patient_id": body.patient_id,
                                                              "encounter_id": body.encounter_id})

    attach(app, h, auth)
    return app
