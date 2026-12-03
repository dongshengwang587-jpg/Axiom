from __future__ import annotations

import asyncio

from app.agent.domain.dto import MemoryDTO
from app.agent.memory.keyword_index import KeywordIndex


class _MemoryStoreStub:
    async def list_all_memories(self) -> list[MemoryDTO]:
        return [
            MemoryDTO(
                id="memory-1",
                conversation_id="conversation-1",
                content="training loss is decreasing steadily",
                memory_type="fact",
            ),
            MemoryDTO(
                id="memory-2",
                conversation_id="conversation-2",
                content="training loss spiked after lr change",
                memory_type="fact",
            ),
        ]


def test_build_and_filter_by_conversation_id() -> None:
    index = KeywordIndex(_MemoryStoreStub())  # type: ignore[arg-type]

    asyncio.run(index.build())

    assert index._ids == ["memory-1", "memory-2"]
    assert index._corpus

    conv1_hits = index.search("training loss", conversation_id="conversation-1")
    assert [mid for mid, _ in conv1_hits] == ["memory-1"]

    conv2_hits = index.search("training loss", conversation_id="conversation-2")
    assert [mid for mid, _ in conv2_hits] == ["memory-2"]

    all_hits = index.search("training loss")
    assert {mid for mid, _ in all_hits} == {"memory-1", "memory-2"}

    index.add("memory-3", "gradient clipping enabled", conversation_id="conversation-1")
    assert [mid for mid, _ in index.search("gradient clipping", conversation_id="conversation-1")] == [
        "memory-3"
    ]

    index.remove("memory-3")
    assert index.search("gradient clipping", conversation_id="conversation-1") == []
