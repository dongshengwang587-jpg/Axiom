import asyncio
import json
import os

from typing import Any

from pathlib import Path

import pytest

from app.agent.config import get_settings
from app.agent.context.prompts import PROMPT_DETECT
from app.agent.llm.provider import OpenAIProvider


async def _test_memory_decision_prompt(output_path: Path) -> None:
    def load_json_list(file_path: str | Path) -> list[Any]:
        """读取 JSON 文件，并返回其中的列表。"""
        with Path(file_path).open("r", encoding="utf-8-sig") as file:
            data = json.load(file)

        if not isinstance(data, list):
            raise ValueError("JSON 文件最外层必须是数组 [...]")

        return data

    input_path = Path(os.environ.get(
        "TRAINPILOT_MEMORY_EVAL_INPUT",
        str(Path(__file__).resolve().parents[1] / "eval" / "memory_decision_problems.json"),
    ))
    if output_path.resolve() == input_path.resolve():
        raise ValueError("评测结果不能写回输入数据文件")
    data = load_json_list(input_path)
    settings = get_settings()
    provider = OpenAIProvider(
        model=settings.model, api_key=settings.openai_api_key, base_url=settings.base_url,
    )
    try:
        with output_path.open("w", encoding="utf-8") as file:
            for d in data:
                response = await provider.chat(
                    messages=[
                        {"role": "system", "content": PROMPT_DETECT},
                        {"role": "user", "content": json.dumps({
                            "recent_messages": d.get("recent_messages", []),
                            "candidates": d.get("candidates", []),
                            "user_message": d["user_input"],
                            "assistant_response": d["assistant_response"],
                        }, ensure_ascii=False)},
                    ],
                    tools=[],
                    response_format={"type": "json_object"},
                )
                file.write(json.dumps({"id": d.get("id"), "response": response.content},
                                      ensure_ascii=False) + "\n")
    finally:
        await provider.close()


@pytest.mark.skipif(
    os.environ.get("TRAINPILOT_RUN_MEMORY_EVAL") != "1",
    reason="真实模型评测需显式设置 TRAINPILOT_RUN_MEMORY_EVAL=1；默认只运行离线测试",
)
def test_memory_decision_prompt(tmp_path: Path) -> None:
    asyncio.run(_test_memory_decision_prompt(tmp_path / "memory_decisions.jsonl"))

# def _insert_memory(
#     store: MemoryStore,
#     *,
#     memory_id: str,
#     conversation_id: str,
#     memory_type: str,
#     status: str,
#     vector_sync_status: str,
#     created_at: str,
# ) -> None:
#     with store._tx() as conn:
#         conn.execute(
#             "INSERT INTO memory_entries "
#             "(id, conversation_id, content, memory_type, metadata_json, status, "
#             "vector_sync_status, created_at, updated_at) "
#             "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
#             (
#                 memory_id,
#                 conversation_id,
#                 f"content-{memory_id}",
#                 memory_type,
#                 "{}",
#                 status,
#                 vector_sync_status,
#                 created_at,
#                 created_at,
#             ),
#         )
#
#
# def test_list_memories_by_status_returns_matches_from_all_conversations() -> None:
#     store = MemoryStore(":memory:")
#     store.init_db()
#     _insert_memory(
#         store,
#         memory_id="active-a",
#         conversation_id="conversation-a",
#         memory_type="fact",
#         status="active",
#         vector_sync_status="synced",
#         created_at="2026-01-01T00:00:00+00:00",
#     )
#     _insert_memory(
#         store,
#         memory_id="active-b",
#         conversation_id="conversation-b",
#         memory_type="preference",
#         status="active",
#         vector_sync_status="pending",
#         created_at="2026-01-02T00:00:00+00:00",
#     )
#     _insert_memory(
#         store,
#         memory_id="deleted",
#         conversation_id="conversation-a",
#         memory_type="fact",
#         status="deleted",
#         vector_sync_status="pending",
#         created_at="2026-01-03T00:00:00+00:00",
#     )
#
#     memories = store.list_memories_by_status("active")
#
#     assert [memory.id for memory in memories] == ["active-b", "active-a"]
#
#
# def test_list_memories_by_vector_sync_status_returns_matches_from_all_conversations(
# ) -> None:
#     store = MemoryStore(":memory:")
#     store.init_db()
#     _insert_memory(
#         store,
#         memory_id="pending-a",
#         conversation_id="conversation-a",
#         memory_type="fact",
#         status="active",
#         vector_sync_status="pending",
#         created_at="2026-01-01T00:00:00+00:00",
#     )
#     _insert_memory(
#         store,
#         memory_id="pending-b",
#         conversation_id="conversation-b",
#         memory_type="fact",
#         status="active",
#         vector_sync_status="pending",
#         created_at="2026-01-02T00:00:00+00:00",
#     )
#     _insert_memory(
#         store,
#         memory_id="synced",
#         conversation_id="conversation-b",
#         memory_type="fact",
#         status="active",
#         vector_sync_status="synced",
#         created_at="2026-01-03T00:00:00+00:00",
#     )
#
#     memories = store.list_memories_by_vector_sync_status("pending", "fact")
#
#     assert [memory.id for memory in memories] == ["pending-b", "pending-a"]
