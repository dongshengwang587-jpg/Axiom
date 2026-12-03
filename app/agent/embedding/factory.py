from __future__ import annotations

from app.agent.config import Settings, get_settings
from app.agent.embedding.base import EmbeddingClient
from app.agent.embedding.zhipu import ZhiPuEmbeddingClient


def create_client(settings: Settings | None = None) -> EmbeddingClient:
    cfg = settings if settings is not None else get_settings()
    if cfg.embedding_model_choice == "zhipu":
        return ZhiPuEmbeddingClient(
            cfg.dimension,
            cfg.zhipuai_api_key,
            cfg.zhipu_embedding_url,
            cfg.zhipu_embedding_model,
        )
    raise NotImplementedError(
        f"Unsupported embedding_model_choice: {cfg.embedding_model_choice!r}"
    )
