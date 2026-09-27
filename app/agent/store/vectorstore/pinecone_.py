import logging
import time
from collections.abc import Sequence, Mapping

from pinecone import Pinecone, ServerlessSpec, exceptions, ScoredVector
from typing import Any

from app.agent.store.vectorstore.base import VectorStore
from app.agent.llm.errors import VectorStoreUnavailableError

logger = logging.getLogger(__name__)

class PineconeVectorStore(VectorStore):


    def __init__(self, api_key: str | None, cloud: str, region: str, metric: str, dimension: int | None, index_name: str, namespace: str):
        self.pinecone = Pinecone(api_key=api_key)
        self.max_integrations = 2
        self.index_hosts: dict[str, str] = {}
        self.namespace = namespace
        if dimension is None:
            self.dimension = VectorStore.dimension
        else:
            self.dimension = dimension
        self.index_name = index_name
        self.cloud = cloud
        self.region = region
        self.metric = metric

    def build_index(self) -> str:
        retries = self.max_integrations
        last_error = ""
        while retries > 0:
            retries -= 1
            try:
                if not self.pinecone.has_index(self.index_name):
                    self.pinecone.create_index(
                        name=self.index_name,
                        dimension=self.dimension,
                        metric=self.metric,
                        spec=ServerlessSpec(
                            cloud=self.cloud,
                            region=self.region,
                        ),
                    )
                    return "building is True"
                else:
                    return "index is already exist, please again input index"
            except exceptions.PineconeException as e:
                last_error = str(e)
        return f"building is False, the reason is {last_error}"

    def _get_index_host(self, index_name: str | None) -> str | None:
        if index_name is None:
            return None
        retries = self.max_integrations
        while retries > 0:
            retries -= 1
            try:
                index_info = self.pinecone.describe_index(index_name)
                return index_info.host
            except (exceptions.PineconeException, TimeoutError) as e:
                logger.error(
                    "get_index_host failed: %s",
                    e,
                    exc_info=True,
                )

        return None

    def insert_embedding(
        self,
        vectors: Sequence[tuple[str, Sequence[float], Mapping[str, Any]]],
    )->bool:
        host = self._get_index_host(self.index_name)
        if host is not None:
            index = self.pinecone.Index(host=host)
            try:
                index.upsert(vectors=vectors, namespace=self.namespace)
                return True
            except (exceptions.PineconeException, TimeoutError) as e:
                return False
        return False

    def similarity_search(
        self,
        query_embedding: list[float],
        _filter: dict | None,
        k: int,
    ) -> list[ScoredVector] | str:
        host = self._get_index_host(self.index_name)
        if host is not None:
            index = self.pinecone.Index(host=host)
            for attempt in range(3):
                try:
                    filtered_results = index.query(
                        namespace=self.namespace,
                        vector=query_embedding,
                        top_k=k,
                        filter=_filter,
                        include_metadata=True,
                        include_values=False,
                    )
                    return filtered_results.matches
                except (exceptions.PineconeException, TimeoutError) as exc:
                    if attempt == 2:
                        raise VectorStoreUnavailableError(
                            f"Pinecone similarity search failed after 3 attempts: {exc}"
                        ) from exc
                    time.sleep(2 ** attempt)
        return "数据查询失败，index不存在"

    def delete_embedding(self, ids: Sequence[str]):
        host = self._get_index_host(index_name=self.index_name)
        if host is not None:
            try:
                index = self.pinecone.Index(host=host)
                index.delete(ids=ids,namespace=self.namespace)
            except exceptions.PineconeException as e:
                error = str(e)
                logger.error("memory delete",error)

    async def close(self):
        self.pinecone.close()

