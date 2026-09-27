from app.domain.dto import MemoryDTO
from app.memory.keyword_index import KeywordIndex


class _MemoryStoreStub:
    def list_all_memories(self) -> list[MemoryDTO]:
        return [
            MemoryDTO(
                id="memory-1",
                conversation_id="conversation-1",
                content="training loss is decreasing",
                memory_type="fact",
            )
        ]


def test_build_reads_memory_dto_fields() -> None:
    index = KeywordIndex(_MemoryStoreStub())  # type: ignore[arg-type]

    index.build()

    assert index._ids == ["memory-1"]
    assert index._corpus
