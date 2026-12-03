from __future__ import annotations

import logging

from app.agent.store.sqlstore.conversation_store import ConversationStore
from app.agent.store.sqlstore.experiment_store import ExperimentStore
from app.agent.store.sqlstore.memory_store import MemoryStore
from app.agent.repositories.conversation_repo import ConversationRepo
from app.agent.repositories.experiment import ExperimentRepo
from app.agent.repositories.memory import MemoryRepo
from app.agent.store.sqlstore.workspace_store import WorkspaceStore
from app.agent.repositories.workspace_repo import WorkSpaceRepo
from app.agent.store.sqlstore.attachment_store import AttachmentStore
from app.agent.repositories.attachment import AttachmentRepo
from app.agent.store.sqlstore.approval_store import ApprovalStore
from app.agent.store.sqlstore.tool_call_store import ToolCallStore
from app.agent.store.vectorstore.base import VectorStore
from app.agent.store.vectorstore.sqlite_store import SqliteVectorStore

logger = logging.getLogger(__name__)

class StoreRuntime:
    """按业务域聚合各 Store，对外只暴露 Repo 接口。

    每个 Store 子类持有自己的 sqlite3 连接，共享同一个 db_path。
    init_db() 按依赖顺序依次初始化各子存储。
    """

    def __init__(self, db_path: str | None, *, vector_dimension: int = 1024):
        self.db_path = f"{db_path}training_agent.db"
        self._conversations = ConversationStore(self.db_path)
        self._experiments = ExperimentStore(self.db_path)
        self._memory_store = MemoryStore(self.db_path)
        self._vector_store = SqliteVectorStore(self.db_path, dimension=vector_dimension)
        self._workspace_store = WorkspaceStore(self.db_path)
        self.attachment_store = AttachmentStore(self.db_path)
        self.approvals = ApprovalStore(self.db_path)
        self.tool_calls = ToolCallStore(self.db_path)

    async def init_db(self) -> None:
        await self._conversations.init_db()
        await self._experiments.init_db()
        await self._memory_store.init_db()
        await self._vector_store.init_store()
        await self._workspace_store.init_db()
        await self.attachment_store.init_db()
        await self.approvals.init_db()
        await self.tool_calls.init_db()
    @property
    def experiment(self) -> ExperimentRepo:
        return self._experiments

    @property
    def memory(self) -> MemoryRepo:
        return self._memory_store

    @property
    def vector_store(self) -> VectorStore:
        return self._vector_store

    @property
    def conversations(self) -> ConversationRepo:
        return self._conversations

    @property
    def workspace(self) -> WorkSpaceRepo:
        return self._workspace_store

    @property
    def attachment(self)-> AttachmentRepo:
        return self.attachment_store

    async def close(self) -> None:
        errors = []

        for store in (
                self._vector_store,
                self._conversations,
                self._experiments,
                self._memory_store,
                self._workspace_store,
                self.attachment_store,
                self.approvals,
                self.tool_calls,
        ):
            try:
                await store.close()
            except Exception as exc:
                errors.append(exc)
                logger.exception("Failed to close store: %s", type(store).__name__)

        if errors:
            raise ExceptionGroup("Store close failed", errors)
