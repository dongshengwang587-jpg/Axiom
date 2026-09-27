from typing import Any

from app.agent.context import Fix_Task_Generate_ContextRequest, Fix_Task_Executor_ContextRequest, \
    ReplacementFixContextRequest, RunContext
from app.agent.task.task import TaskFixTree
from app.agent.task.fix_generator import FixGenerator
from app.agent.context.prompts import FIX_TASK_GENERATE_PROMPT, FIX_TASK_EXECUTOR_PROMPT,REPLACE_TASK_PROMPT,FIX_TASK_RESPONSE_FORMAT,FIX_TASK_RESPONSE_SCHEMA,FIX_TASK_EXECUTOR_RESPONSE_SCHEMA,FIX_TASK_EXECUTOR_RESPONSE_FORMAT,REPLACE_TASK_RESPONSE_FORMAT,REPLACE_TASK_RESPONSE_SCHEMA
from app.agent.task.core import FixTaskExecutor


class RepairOrchestrator:
    """协调任务修复过程，包括执行、验证、重试和任务切换。"""
    def __init__(self, fix_tree:TaskFixTree, fix_generator: FixGenerator, executor:FixTaskExecutor):
        self.fix_tree  = fix_tree
        self.fix_generator = fix_generator
        self.executor = executor

    async def run(self,failed_task:str, failed_task_goal:str, executor_env:str, executor_record:list[list[dict[str, Any]]], conversation_id:str) -> dict[str,Any]:
        # 1.向修复树中插入根节点
        tree_node = self.fix_tree.init_fix_tree(failed_task,failed_task_goal,executor_env)
        # 2.生成修复任务
        fix_task_generate_result = await self.fix_generator.generate(prompt=FIX_TASK_GENERATE_PROMPT, request=Fix_Task_Generate_ContextRequest(
            failed_task=failed_task,
            failed_task_goal=failed_task_goal,
            executor_env=executor_env,
            executor_record=executor_record,
        ),response_format=FIX_TASK_RESPONSE_FORMAT,response_schema=FIX_TASK_RESPONSE_SCHEMA, conversation_id=conversation_id)
        if fix_task_generate_result["status"] == "retry":
            return {
            "status": "retry",
            "reason": fix_task_generate_result["reason"],
            "repair_result": None}
        elif fix_task_generate_result["status"] == "ready":
            # 3.将修复任务加入修复树中
            fix_tasks = fix_task_generate_result["fix_tasks"]
            node_ids = self.fix_tree.add_tasks(tree_node.node_id,tree_node.depth + 1,fix_tasks,executor_env)
            response = await self.execute(node_ids[0],conversation_id)
            return {
                "status": "ready",
                "reason": "修复流程已完成，原任务仍需恢复执行并验证目标。",
                "repair_result": response,
            }

        elif fix_task_generate_result["status"] == "blocked":
            return {
                "status": "blocked",
                "reason": fix_task_generate_result["reason"],
                "repair_result": None,
            }
        raise ValueError(f"未知的修复任务生成状态：{fix_task_generate_result['status']!r}")

    async def execute(self, node_id:str, conversation_id:str) -> dict[str, Any]:
        # 1.获取任务节点以及构建运行上下文
        node = self.fix_tree.get_node(node_id)
        run_context = RunContext(True,node_id)
        # 2.执行修复任务并分析修复任务是否正常执行以及目标是否实现
        try:
            executor_result = await self.executor.execute(FIX_TASK_EXECUTOR_PROMPT, run_context, Fix_Task_Executor_ContextRequest(
                fix_task=node.task,
                fix_goal=node.goal,
                runtime_env=node.runtime_env,
            ),FIX_TASK_EXECUTOR_RESPONSE_FORMAT,FIX_TASK_EXECUTOR_RESPONSE_SCHEMA,conversation_id=conversation_id)
        finally:
            self.fix_tree.update_executor_record(
                node_id,
                run_context.records,
            )
        if executor_result["executor_status"] == "executor_success":
            if executor_result["goal_status"] == "realized":
                self.fix_tree.update_task_status(node_id)
                brother_node_id = self.fix_tree.get_brother_node_id(node_id,False)
                if brother_node_id is not None:
                    return await self.execute(brother_node_id,conversation_id)
                else:
                    if node.father_node_id is not None:
                        father_node = self.fix_tree.get_node(node.father_node_id)
                        if father_node.is_root_node:
                            return executor_result
                        else:
                            return await self.execute(father_node.node_id,conversation_id)
            elif executor_result["goal_status"] == "not_realized":
                if node.fix_replacement_count > 0:
                    replace_task = await self.fix_generator.generate(REPLACE_TASK_PROMPT,ReplacementFixContextRequest(
                        original_task=node.task,
                        original_task_failed_record=node.executor_record,
                        runtime_env=node.runtime_env,
                    ), response_format=REPLACE_TASK_RESPONSE_FORMAT,
                        response_schema=REPLACE_TASK_RESPONSE_SCHEMA,conversation_id=conversation_id)
                    if replace_task["status"] == "ready":
                        self.fix_tree.update_replacement_task(node_id, replace_task["fix_task"],
                                                              replace_task["fix_goal"])
                        return await self.execute(node_id,conversation_id)
                    else:
                        if replace_task["status"] == "blocked":
                            raise ValueError(replace_task["reason"])
                else:
                    raise ValueError("该修父节点达到最大任务替代次数仍未修正错误")
            elif executor_result["goal_status"] is None:
                raise ValueError(executor_result["goal_reason"])
        elif executor_result["executor_status"] == "executor_failed":
            fix_task_generate_result = await self.fix_generator.generate(FIX_TASK_GENERATE_PROMPT,Fix_Task_Generate_ContextRequest(
                failed_task=node.task,
                failed_task_goal=node.goal,
                executor_env=node.runtime_env,
                executor_record=node.executor_record,
            ),FIX_TASK_RESPONSE_FORMAT,FIX_TASK_RESPONSE_SCHEMA,conversation_id)
            if fix_task_generate_result["status"] == "retry":
                if node.node_retry_count > 0:
                    self.fix_tree.update_retry_task(node_id)
                    result = await self.execute(node_id,conversation_id)
                    return result
                else:
                    raise ValueError("该修复任务结点到达最大重试次数仍未完成修复任务")
            elif fix_task_generate_result["status"] == "ready":
                # 3.将修复任务加入修复树中
                if node.child_generation_count > 0 and node.depth + 1  <= self.fix_tree.max_tree_depth:
                    fix_tasks = fix_task_generate_result["fix_tasks"]
                    node_ids = self.fix_tree.add_tasks(node.node_id, node.depth + 1, fix_tasks, node.runtime_env)
                    self.fix_tree.update_child_generation_count(node_id)
                    return await self.execute(node_ids[0],conversation_id)
                else:
                    raise ValueError("修复树到达最大修复深度或者修复节点达到最大生成子结点次数仍未能完成修复任务")
            elif fix_task_generate_result["status"] == "blocked":
                raise ValueError(fix_task_generate_result["reason"])

        raise RuntimeError(
            f"修复执行流程存在未处理的分支："
            f"node_id={node_id}, "
            f"executor_status={executor_result.get('executor_status')!r}, "
            f"goal_status={executor_result.get('goal_status')!r}"
        )


def build_repair_factory(fix_generator, fix_executor):
    def factory():
        return RepairOrchestrator(
            fix_tree=TaskFixTree(
                fix_replacement_count=2,
                node_retry_count=2,
                max_tree_depth=3,
                child_generation_count=2,
            ),
            fix_generator=fix_generator,
            executor=fix_executor,
        )

    return factory
