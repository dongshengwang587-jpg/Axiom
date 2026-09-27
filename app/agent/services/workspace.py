from dataclasses import dataclass
from pathlib import Path
from typing import TypedDict

from app.agent.repositories.workspace_repo import WorkSpaceRepo
from app.agent.domain.dto import WorkSpaceQuery

@dataclass
class WorkSpace_QueryResult(TypedDict):
    conversation_id: str
    workspace_name:str
    workspace_path:str

class WorkSpaceService:

    def __init__(self,workspace_repo:WorkSpaceRepo) -> None:
        self.workspace_repo = workspace_repo

    async def create_workspace(self,conversation_id:str, storage_path:str) -> None:
        await self.workspace_repo.create_workspace(conversation_id,storage_path)

    async def delete_workspace(self,conversation_id:str) -> None:
        await self.workspace_repo.delete_workspace(conversation_id)

    async def query_workspace(self,conversation_id:str | None) -> list[WorkSpace_QueryResult] | WorkSpace_QueryResult | None:
        if conversation_id:
            result = await self.workspace_repo.query_workspaces(conversation_id)
        else:
            result = await self.workspace_repo.query_workspaces(None)
        if result is not None:
            if isinstance(result, list):
                return [self.convert(row) for row in result]
            return self.convert(result)
        return None

    @staticmethod
    def convert(row:WorkSpaceQuery) -> WorkSpace_QueryResult:
        return WorkSpace_QueryResult(
            conversation_id=row.conversation_id,
            workspace_name=Path(row.file_path).name,
            workspace_path=row.file_path
        )


