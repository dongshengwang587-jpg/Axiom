from typing import Protocol, runtime_checkable

from app.agent.domain.dto import AttachmentDTO


@runtime_checkable
class AttachmentRepo(Protocol):
    """上传附件的读写接口"""

    async def create_attachment(self,conversation_id:str,original_name: str, storage_path:str,upload_status: str,size_bytes:int)->str:
        """插入上传记录"""
        pass

    async def mark_ready(self, attach_id: str):
        """上传成功，更新状态"""
        pass

    async def mark_failed(self, attach_id: str):
        """上传失败，更新状态"""
        pass

    async def get_attachment(self,attach_id: str)->list[AttachmentDTO]:
        """根据附件ID查询单条记录"""
        pass

    async def list_by_conversation(self,conversation_id: str):
        """依据会话ID获取对应会话的附件，支持按状态查询"""
        pass

    async def list_by_message(self,message_id: str):
        """查询某条历史消息关联的附件，支持按状态查询"""
        pass

    async def bind_to_message(self,attach_id:str, message_id: str):
        """发送消息时，将附件关联到消息"""
        pass

    async def list_uploading(self):
        """启动恢复时，查询未上传完的记录"""
        pass
