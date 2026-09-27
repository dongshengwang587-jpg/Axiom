from abc import ABC, abstractmethod
from collections.abc import Sequence, Mapping
from typing import Any


class VectorStore(ABC):

    dimension: int = 1024

    @abstractmethod
    def build_index(self) -> str:
        pass

    @abstractmethod
    def insert_embedding(self, vectors: Sequence[tuple[str, Sequence[float], Mapping[str, Any]]])->bool:
        pass

    @abstractmethod
    def similarity_search(self, query_embedding: list[float], _filter: dict | None, k: int):
        pass
    @abstractmethod
    def delete_embedding(self,ids: Sequence[str]) -> bool:
        pass

    @abstractmethod
    async def close(self):...