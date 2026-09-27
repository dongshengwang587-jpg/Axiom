"""任务修复树"""
from dataclasses import dataclass
import uuid
from typing import Any


@dataclass
class TreeNode:
    node_id: str
    depth: int
    task: str
    goal:str
    runtime_env:str
    executor_record: list[list[dict[str, Any]]]
    fix_replacement_count: int
    node_retry_count: int
    child_generation_count: int
    is_implemented: bool
    father_node_id: str | None
    child_node_id: list[str]
    is_root_node: bool


class TaskFixTree:
    def __init__(self, fix_replacement_count:int, node_retry_count:int, max_tree_depth:int, child_generation_count:int) -> None:
        self.tree: dict[str, TreeNode] = {}
        self.fix_replacement_count = fix_replacement_count
        self.node_retry_count = node_retry_count
        self.max_tree_depth = max_tree_depth
        self.child_generation_count = child_generation_count

    def init_fix_tree(self, task:str, goal:str, runtime_env:str) -> TreeNode:
        id_ =  self.generate_id()
        self.tree[id_] = TreeNode(
            node_id= id_,
            depth = 0,
            task = task,
            goal = goal,
            runtime_env = runtime_env,
            executor_record =[],
            fix_replacement_count = self.fix_replacement_count,
            node_retry_count = self.node_retry_count,
            child_generation_count=self.child_generation_count,
            is_implemented = False,
            father_node_id = None,
            child_node_id = list(),
            is_root_node = True
        )
        return self.tree[id_]

    def add_task(self, father_node_id:str, depth:int, task:str, goal:str, runtime_env:str) -> str:
        """向修复树中添加单个结点"""
        # 通过参数传入 父任务结点ID 结点深度 结点任务
        # 1.将此节点ID加入父结点
        father_node = self.tree[father_node_id]
        child_node_id = self.generate_id()
        father_node.child_node_id.append(child_node_id)
        # 2.将此结点加入修复树
        node = TreeNode(child_node_id, depth, task, goal, runtime_env, [], self.fix_replacement_count, self.node_retry_count, self.child_generation_count, False, father_node_id, list(), False)
        self.tree[child_node_id] = node
        return child_node_id

    def add_tasks(self,father_node_id:str, depth:int, tasks:list[dict[str, str]], runtime_env:str) -> list[str]:
        """向修复树中添加多个结点"""
        node_ids:list[str] = []
        for task in tasks:
            node_id = self.add_task(father_node_id, depth, task["fix_task"], task["fix_goal"], runtime_env)
            node_ids.append(node_id)
        return node_ids

    def update_task_status(self, node_id:str) -> None:
        """更新任务执行状态"""
        self.tree[node_id].is_implemented = True

    def update_replacement_task(self, node_id, flx_task:str, fix_goal:str):
        """更新任务"""
        self.tree[node_id].task = flx_task
        self.tree[node_id].goal = fix_goal
        self.tree[node_id].fix_replacement_count  = self.tree[node_id].fix_replacement_count - 1

    def update_child_generation_count(self,node_id:str):
        """更新结点可生成子节点次数"""
        self.tree[node_id].child_generation_count = self.tree[node_id].child_generation_count - 1

    def update_retry_task(self, node_id):
        """更新任务可重试次数"""
        self.tree[node_id].node_retry_count = self.tree[node_id].node_retry_count - 1

    def get_father_node(self, node_id:str) -> TreeNode | None:
        """获取指定结点的父任务结点"""
        father_node_id = self.tree[node_id].father_node_id
        if father_node_id is not None:
            return self.tree[father_node_id]
        else:
            return None

    def get_node(self, node_id:str) -> TreeNode:
        """获取指定id的结点"""
        return self.tree[node_id]

    def get_brother_node_ids(self,node_id:str, is_implemented:bool)->list[str] | None:
        """获取指定结点的所有兄弟结点"""
        father_node = self.get_father_node(node_id)
        node_ids:list[str] = []
        if father_node is not None:
            child_node_ids = father_node.child_node_id
            for child_node_id in child_node_ids:
                if self.tree[child_node_id].is_implemented == is_implemented:
                    node_ids.append(child_node_id)
                else:
                    continue
            return None
        else:
            return None

    def get_brother_node_id(self,node_id:str, is_implemented:bool) -> str | None:
        """获取当前结点指定状态的单个结点id"""
        father_node = self.get_father_node(node_id)
        if father_node is not None:
            child_node_ids = father_node.child_node_id
            for child_node_id in child_node_ids:
                if self.tree[child_node_id].is_implemented == is_implemented:
                    return child_node_id
            return None
        else:
            return None

    def update_executor_record(self, node_id:str, record: list[dict[str,Any]]) -> None:
        """跟新结点执行记录"""
        self.tree[node_id].executor_record.append(record)

    @staticmethod
    def generate_id() -> str:
        """产生结点id的工具函数"""
        return str(uuid.uuid4())