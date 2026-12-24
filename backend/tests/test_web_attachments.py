"""浏览器附件接入测试，不启动真实 Agent 或外部模型服务。"""

import asyncio
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
from fastapi import FastAPI, UploadFile

from app.agent.bus.queue import MessageBus
from app.agent.services.attachments import AttachmentError, AttachmentService
from app.agent.services.conversation import ConversationService
from app.agent.services.workspace import WorkSpaceService
from app.agent.store.sqlstore.attachment_store import AttachmentStore
from app.agent.store.sqlstore.conversation_store import ConversationStore
from app.agent.store.sqlstore.workspace_store import WorkspaceStore
from app.backend.web.control.routes.conversations import router
from app.backend.web.service.conversations import WebChatService
from app.backend.web.service.service_container import BackendServices


class WebAttachmentTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix="trainpilot-upload-tests-")
        self.root = Path(self.temp.name) / "workspaces"
        database = str(Path(self.temp.name) / "test.db")
        self.history_store = ConversationStore(database)
        self.workspace_store = WorkspaceStore(database)
        self.attachment_store = AttachmentStore(database)
        for store in (self.history_store, self.workspace_store, self.attachment_store):
            await store.init_db()
        self.history = ConversationService(self.history_store)
        self.workspaces = WorkSpaceService(self.workspace_store)
        self.service = AttachmentService(
            self.attachment_store, self.workspaces, self.history, self.root, max_bytes=1024,
        )
        self.bus = MessageBus()
        self.web = WebChatService(self.bus, self.history, self.service)
        self.conversation = await self.history.get_or_create(None, "上传测试")
        self.other = await self.history.get_or_create(None, "另一个会话")
        app = FastAPI()
        app.state.services = BackendServices(self.web, None)
        app.include_router(router)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.url = f"/conversations/v1/conversations/{self.conversation.id}"

    async def asyncTearDown(self):
        await self.client.aclose()
        for store in (self.history_store, self.workspace_store, self.attachment_store):
            await store.close()
        self.temp.cleanup()

    async def upload(self, filename="论文.pdf", content=b"%PDF-test\n"):
        return await self.client.post(self.url + "/attachments", files={"file": (filename, content)})

    async def test_upload_persists_actual_bytes_and_never_overwrites(self):
        first = await self.upload()
        second = await self.upload(content=b"second")
        self.assertEqual(first.status_code, 201, first.text)
        self.assertEqual(second.status_code, 201, second.text)
        one, two = first.json(), second.json()
        self.assertNotEqual(one["storage_path"], two["storage_path"])
        self.assertEqual(Path(one["storage_path"]).read_bytes(), b"%PDF-test\n")
        self.assertEqual(Path(two["storage_path"]).read_bytes(), b"second")
        row = (await self.attachment_store.get_attachment(one["id"]))[0]
        self.assertEqual(row.size_bytes, len(b"%PDF-test\n"))
        workspace = await self.workspaces.query_workspace(self.conversation.id)
        self.assertTrue(Path(one["storage_path"]).is_relative_to(workspace["workspace_path"]))

    async def test_file_only_message_reaches_agent_and_history(self):
        attachment = (await self.upload()).json()
        response = await self.client.post(self.url + "/messages", json={"attachment_ids": [attachment["id"]]})
        self.assertEqual(response.status_code, 202, response.text)
        inbound = await self.bus.consume_inbound()
        self.assertEqual(inbound.conversation_id, self.conversation.id)
        self.assertIn(attachment["original_name"], inbound.content)
        self.assertIn("无需再次调用 Upload_file", inbound.content)
        messages = (await self.client.get(self.url + "/messages")).json()
        self.assertEqual(messages[0]["metadata"]["attachments"][0], attachment)
        records = await self.attachment_store.list_by_message(messages[0]["id"])
        self.assertEqual(records[0].id, attachment["id"])

    async def test_wrong_conversation_and_missing_files_never_dispatch(self):
        attachment = (await self.upload()).json()
        other_url = f"/conversations/v1/conversations/{self.other.id}"
        response = await self.client.post(other_url + "/messages", json={"question": "读取", "attachment_ids": [attachment["id"]]})
        self.assertIn(response.status_code, (404, 409))
        self.assertEqual(await self.history.list_messages(self.other.id), [])
        self.assertEqual(self.bus.inbound_size, 0)
        Path(attachment["storage_path"]).unlink()
        response = await self.client.post(self.url + "/messages", json={"attachment_ids": [attachment["id"]]})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.bus.inbound_size, 0)

    async def test_invalid_names_unknown_conversation_and_limits(self):
        for filename in ("../secret.txt", "a/b.txt", "C:\\secret.txt", "NUL.txt", "CON .txt", "file."):
            with self.subTest(filename=filename), self.assertRaises(AttachmentError):
                self.service.validate_filename(filename)
        response = await self.client.post("/conversations/v1/conversations/missing/attachments", files={"file": ("a.txt", b"a")})
        self.assertEqual(response.status_code, 404)
        self.assertEqual((await self.upload(content=b"a" * 1025)).status_code, 413)
        self.assertEqual((await self.client.post(self.url + "/messages", json={"question": "  "})).status_code, 422)
        self.assertEqual((await self.client.post(self.url + "/messages", json={"attachment_ids": [str(i) for i in range(11)]})).status_code, 422)

    async def test_stream_size_checked_without_content_length(self):
        upload = UploadFile(io.BytesIO(b"x" * 1025), filename="large.txt")
        with self.assertRaises(AttachmentError) as raised:
            await self.service.upload(self.conversation.id, upload)
        self.assertEqual(raised.exception.status_code, 413)
        self.assertEqual([path for path in self.root.rglob("*") if path.is_file()], [])
        await upload.close()

    async def test_database_failure_cleans_file(self):
        upload = UploadFile(io.BytesIO(b"print('not executed')"), filename="demo.py")
        with patch.object(self.attachment_store, "create_attachment", AsyncMock(side_effect=RuntimeError("db failure"))):
            with self.assertRaisesRegex(RuntimeError, "db failure"):
                await self.service.upload(self.conversation.id, upload)
        self.assertEqual([path for path in self.root.rglob("*") if path.is_file()], [])
        self.assertEqual(await self.attachment_store.list_by_conversation(self.conversation.id), [])
        await upload.close()

    async def test_cancel_read_removes_partial_upload(self):
        reading = asyncio.Event()

        class SlowUpload:
            filename = "partial.txt"
            size = None
            count = 0

            async def read(self, size):
                self.count += 1
                if self.count == 1:
                    return b"partial"
                reading.set()
                await asyncio.Future()

        task = asyncio.create_task(self.service.upload(self.conversation.id, SlowUpload()))
        await asyncio.wait_for(reading.wait(), 2)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual([path for path in self.root.rglob("*") if path.is_file()], [])

    async def test_cancel_during_commit_does_not_delete_committed_file(self):
        committing, finish = asyncio.Event(), asyncio.Event()
        original = self.attachment_store.create_attachment

        async def delayed(*args):
            committing.set()
            await finish.wait()
            return await original(*args)

        upload = UploadFile(io.BytesIO(b"saved"), filename="save.txt")
        with patch.object(self.attachment_store, "create_attachment", delayed):
            task = asyncio.create_task(self.service.upload(self.conversation.id, upload))
            await asyncio.wait_for(committing.wait(), 2)
            task.cancel()
            finish.set()
            with self.assertRaises(asyncio.CancelledError):
                await task
        records = await self.attachment_store.list_by_conversation(self.conversation.id)
        self.assertEqual(len(records), 1)
        self.assertEqual(Path(records[0].storage_path).read_bytes(), b"saved")
        await upload.close()

    async def test_duplicate_binding_rolls_back_entire_message(self):
        attachment = (await self.upload()).json()
        await self.web.send_message("第一次", self.conversation.id, [attachment["id"]])
        with self.assertRaises(ValueError):
            await self.history.add_message(self.conversation.id, "user", "不应留下这条消息", metadata={"attachments": [attachment]})
        messages = await self.history.list_messages(self.conversation.id)
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0].content, "第一次")

    async def test_existing_workspace_and_text_messages_remain_supported(self):
        workspace = self.root / "existing"
        workspace.mkdir(parents=True)
        await self.workspaces.create_workspace(self.conversation.id, str(workspace))
        attachment = (await self.upload(filename=".upload.part", content=b"existing workspace" )).json()
        self.assertTrue(Path(attachment["storage_path"]).is_relative_to(workspace))
        self.assertTrue(Path(attachment["storage_path"]).is_file())
        response = await self.client.post(self.url + "/messages", json={"question": "你好"})
        self.assertEqual(response.status_code, 202)
        self.assertEqual((await self.bus.consume_inbound()).content, "你好")


if __name__ == "__main__":
    unittest.main()
