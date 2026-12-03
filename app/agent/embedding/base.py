from __future__ import annotations

from abc import ABC, abstractmethod


class EmbeddingClient(ABC):
    @property
    def model_name(self) -> str:
        return ""

    @property
    def dimension(self) -> int:
        return 1024

    @abstractmethod
    async def embed(self, text: str) -> list[float]: ...

    @abstractmethod
    async def embed_batch(self, texts: list[str]) -> list[list[float]]: ...

    @abstractmethod
    async def close(self) -> None: ...
