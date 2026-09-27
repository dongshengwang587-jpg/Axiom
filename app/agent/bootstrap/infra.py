"""Layer 1 — 基础设施层：连接配置、数据库、消息总线、LLM 客户端。"""

from __future__ import annotations

import logging

from app.agent.store.vectorstore.pinecone_ import PineconeVectorStore
from app.agent.store.vectorstore.base import VectorStore
from app.agent.embedding.base import EmbeddingClient
from app.agent.embedding.factory import create_client
from app.agent.config import Settings, get_settings
from app.agent.llm.provider import MessageBuilder, build_provider
from app.agent.store.store_runtime import StoreRuntime
from app.agent.utils.utils import ctrate_workspace

logger = logging.getLogger(__name__)

class InfraRuntime:
    """基础设施层产物。仅暴露下游层需要的对象。"""
    __slots__ = ("settings", "store", "provider","embedding","vector_store")

    def __init__(
        self,
        settings: Settings,
        store: StoreRuntime,
        provider: MessageBuilder,
        embedding: EmbeddingClient,
        vector_store: VectorStore,

    ):
        self.settings = settings
        self.store = store
        self.provider = provider
        self.embedding = embedding
        self.vector_store = vector_store


    async def close(self):
        # 1.关闭 sql 数据库连接
        try:
            await self.store.close()
        except Exception as e:
            logger.info(e)
        # 2.关闭 llm 连接
        try:
            await self.provider.close()
        except Exception as e:
            logger.info(e)
        # 3.关闭文本嵌入模型连接
        try:
            await self.embedding.close()
        except Exception as e:
            logger.info(e)
        # 4.关闭向量数据库连接
        try:
            await self.vector_store.close()
        except Exception as e:
            logger.info(e)


async def build_infra() -> InfraRuntime:
    settings = get_settings()
    store = None
    provider = None
    embedding = None
    vector_store = None

    try:
        ctrate_workspace(settings.workspace_dir, settings.sql_dir)

        store = StoreRuntime(settings.sql_dir)
        await store.init_db()

        provider = build_provider(settings)

        embedding = create_client()

        vector_store = PineconeVectorStore(
            api_key=settings.pinecone_api_key,
            cloud=settings.cloud or "aws",
            region=settings.region or "us-east-1",
            metric="cosine",
            dimension=settings.dimension or 1024,
            index_name=settings.index_name or "memo",
            namespace=settings.namespace or "memory",
        )

        return InfraRuntime(
            settings=settings,
            store=store,
            provider=provider,
            embedding=embedding,
            vector_store=vector_store,
        )

    except BaseException:
        if provider is not None:
            try:
                await provider.close()
            except Exception:
                logger.exception("Failed to close provider")

        if store is not None:
            try:
                await store.close()
            except Exception:
                logger.exception("Failed to close store")

        if embedding is not None:
            try:
                await embedding.close()
            except Exception:
                logger.exception("Failed to close embedding")
        if vector_store is not None:
            try:
                await vector_store.close()
            except Exception:
                logger.exception("Failed to close vector store")

        raise
