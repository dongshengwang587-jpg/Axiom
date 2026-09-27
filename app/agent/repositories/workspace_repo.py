from typing import Protocol, runtime_checkable

from app.agent.domain.dto import WorkSpaceQuery


@runtime_checkable
class WorkSpaceRepo(Protocol):
    """工作区操作记录接口"""

    async def create_workspace(self, conversation_id:str, storage_path:str) -> None:
        pass

    async def delete_workspace(self, conversation_id: str) -> None:
        pass

    async def query_workspaces(self,conversation_id:str | None) -> list[WorkSpaceQuery] | WorkSpaceQuery | None:
        pass