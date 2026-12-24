from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.entrance.web.control.routes import approvals, auth, conversations
from app.agent.bootstrap import create_app
from app.log.logconfig import setup_logging
from app.agent.config import get_settings
from app.entrance.web.service.service_container import build_backend_services

settings = get_settings()

setup_logging(log_dir=settings.log_dir)

@asynccontextmanager
async def lifespan(app_: FastAPI):
    async with create_app() as runtime:
        app_.state.runtime = runtime
        app_.state.services = build_backend_services(runtime)
        await runtime.start()
        yield

app = FastAPI(lifespan=lifespan)

app.include_router(conversations.router)
app.include_router(approvals.router)
app.include_router(auth.router)
