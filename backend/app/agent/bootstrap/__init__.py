from __future__ import annotations

import logging
from contextlib import AsyncExitStack, asynccontextmanager

from app.agent.bootstrap.app import build_app
from app.agent.bootstrap.domain import build_domain
from app.agent.bootstrap.infra import build_infra

logger = logging.getLogger(__name__)


@asynccontextmanager
async def create_app():
    async with AsyncExitStack() as stack:
        infra = await build_infra()
        stack.push_async_callback(infra.close)

        domain = await build_domain(infra)
        stack.push_async_callback(domain.close)

        app_runtime = build_app(infra=infra, domain=domain)
        stack.push_async_callback(app_runtime.close)
        yield app_runtime




    # infra = await build_infra()
    #
    # try:
    #     domain = await build_domain(infra)
    #     return build_app(infra, domain)
    # except BaseException:
    #     try:
    #         await infra.close()
    #     except Exception:
    #         logger.exception("Failed to close infra after application build failure")
    #     raise


__all__ = ["create_app"]