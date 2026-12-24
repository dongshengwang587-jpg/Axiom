"""记忆决策与索引任务的数据契约，不依赖总线或数据库实现。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Literal

MEMORY_TYPES = (
    "research_profile", "research_idea", "plan_constraint",
    "experiment_fact", "problem_resolution", "research_progress",
)


@dataclass(frozen=True)
class MemoryCandidateSnapshot:
    memory_id: str
    content: str
    memory_type: str
    revision: int


@dataclass(frozen=True)
class MemoryDecisionEvent:
    event_id: str
    conversation_id: str
    new_memory_id: str | None
    memory_content: str | None
    memory_type: str | None
    same_ids: tuple[str, ...]
    conflict_ids: tuple[str, ...]
    candidate_snapshots: tuple[MemoryCandidateSnapshot, ...]
    reason: str
    created_at: str

    def validate(self) -> None:
        for name in ("event_id", "conversation_id", "reason", "created_at"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value.strip():
                raise ValueError(f"{name} 必须是非空字符串")
        timestamp = datetime.fromisoformat(self.created_at)
        if timestamp.tzinfo is None:
            raise ValueError("created_at 必须包含时区")
        if any(not isinstance(group, tuple) for group in (
            self.same_ids, self.conflict_ids, self.candidate_snapshots,
        )):
            raise ValueError("事件中的候选和操作列表必须使用不可变 tuple")
        if self.memory_content is None:
            if self.new_memory_id is not None or self.memory_type is not None:
                raise ValueError("无新增记忆时，ID 和类别也必须为空")
        elif (
            not isinstance(self.memory_content, str) or not self.memory_content.strip()
            or not isinstance(self.new_memory_id, str) or not self.new_memory_id.strip()
            or self.memory_type not in MEMORY_TYPES
        ):
            raise ValueError("新增记忆的 ID、内容或类别不合法")
        for snapshot in self.candidate_snapshots:
            if not isinstance(snapshot, MemoryCandidateSnapshot):
                raise ValueError("候选必须为 MemoryCandidateSnapshot")
            for name in ("content", "memory_type"):
                value = getattr(snapshot, name)
                if not isinstance(value, str) or not value.strip():
                    raise ValueError(f"候选 {name} 必须是非空字符串")
        ids = [s.memory_id for s in self.candidate_snapshots]
        if any(not isinstance(i, str) or not i.strip() for i in ids):
            raise ValueError("候选 ID 不能为空")
        if len(ids) != len(set(ids)):
            raise ValueError("候选 ID 重复")
        for snapshot in self.candidate_snapshots:
            if type(snapshot.revision) is not int or snapshot.revision < 1:
                raise ValueError("候选 revision 必须为正整数")
        for group in (self.same_ids, self.conflict_ids):
            if any(not isinstance(i, str) or not i.strip() for i in group):
                raise ValueError("决策 ID 必须是非空字符串")
            if len(group) != len(set(group)) or not set(group) <= set(ids):
                raise ValueError("决策包含重复或未知的候选 ID")
        if set(self.same_ids) & set(self.conflict_ids):
            raise ValueError("Same 与 Conflict 不能操作同一条记忆")
        if self.new_memory_id in ids:
            raise ValueError("新增记忆不能复用候选 ID")

    def to_json(self) -> str:
        self.validate()
        return json.dumps(asdict(self), ensure_ascii=False, sort_keys=True,
                          separators=(",", ":"), allow_nan=False)

    @property
    def payload_hash(self) -> str:
        return hashlib.sha256(self.to_json().encode("utf-8")).hexdigest()

    @classmethod
    def from_json(cls, payload: str) -> MemoryDecisionEvent:
        data = json.loads(payload)
        if not isinstance(data, dict):
            raise ValueError("事件 JSON 必须为对象")
        for name in ("same_ids", "conflict_ids", "candidate_snapshots"):
            if not isinstance(data.get(name), list):
                raise ValueError(f"事件 {name} 必须为数组")
        data["same_ids"] = tuple(data["same_ids"])
        data["conflict_ids"] = tuple(data["conflict_ids"])
        data["candidate_snapshots"] = tuple(
            MemoryCandidateSnapshot(**s) for s in data["candidate_snapshots"]
        )
        event = cls(**data)
        event.validate()
        return event


@dataclass(frozen=True)
class MemoryApplyResult:
    status: Literal["applied", "already_applied", "rejected"]
    event_id: str
    new_memory_id: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class MemoryIndexJob:
    job_id: str
    memory_id: str
    memory_revision: int
    index_type: Literal["vector", "bm25"]
    operation: Literal["upsert", "remove"]
    attempt_count: int = 0
