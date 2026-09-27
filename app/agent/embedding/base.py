from abc import abstractmethod, ABC


class EmbeddingClient(ABC):

    @abstractmethod
    async def embed(self,text: str):...

    @abstractmethod
    async def embed_batch(self,texts: list[str]):...

    @abstractmethod
    async def close(self):...
