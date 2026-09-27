from __future__ import annotations

import math
from typing import Sequence

class ZhiPuEmbeddingClient:
    """纯文本向量化封装，不感知工具或任何业务语义。"""

    def __init__(self,dimension: int, api_key:str| None, base_url: str | None, model: str | None) -> None:
        from openai import AsyncOpenAI

        self._client = AsyncOpenAI(api_key=api_key, base_url=base_url or None)
        self._model = model
        self._dimension = dimension

    async def embed(self, text: str) -> list[float]:
        response = await self._client.embeddings.create(model=self._model, input=text,dimensions=self._dimension)
        return response.data[0].embedding

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        response = await self._client.embeddings.create(model=self._model, input=texts, dimensions=self._dimension)
        return [item.embedding for item in response.data]

    @staticmethod
    def cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = math.sqrt(sum(x * x for x in a))
        norm_b = math.sqrt(sum(x * x for x in b))
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)

    async def close(self):
        await self._client.close()