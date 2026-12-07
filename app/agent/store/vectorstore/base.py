from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class VectorMatch:
    """向量相似度检索的单条匹配结果。"""

    id: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)


class VectorStore(ABC):
    """向量存储抽象接口，隔离底层 SQLite / pgvector 等具体实现。"""

    dimension: int = 1024

    @abstractmethod
    async def init_store(self) -> None:
        """初始化向量存储表结构或索引。"""

    @abstractmethod
    async def upsert_embedding(
        self,
        *,
        memory_id: str,
        conversation_id: str,
        embedding: Sequence[float],
        embedding_model: str = "",
        expected_revision: int | None = None,
    ) -> bool:
        """写入或更新单条记忆的向量。"""

    @abstractmethod
    async def similarity_search(
        self,
        query_embedding: Sequence[float],
        *,
        k: int,
        conversation_id: str | None = None,
        memory_type: str | None = None,
        embedding_model: str | None = None,
    ) -> list[VectorMatch]:
        """按余弦相似度返回前 k 条匹配记忆。"""

    @abstractmethod
    async def delete_embeddings(self, ids: Sequence[str]) -> bool:
        """按 memory_id 批量删除向量。"""

    @abstractmethod
    async def close(self) -> None:
        """关闭底层资源连接。"""
