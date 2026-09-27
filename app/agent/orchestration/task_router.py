from __future__ import annotations

import json
import logging
from dataclasses import asdict, dataclass

from app.agent.context import ContextBuilder
from app.agent.llm.provider import MessageBuilder
from app.agent.llm.types import LLMResponse

logger = logging.getLogger(__name__)

@dataclass(slots=True)
class RouteResult:
    intent: str
    requires_tools: bool
    risk_level: str = "read_only"

    def to_dict(self) -> dict:
        return asdict(self)


class LLMTaskRouter:
    def __init__(self, provider: MessageBuilder, context: ContextBuilder):
        self.provider = provider
        self.context = context

    async def router(self, question: str, conversation_id:str) -> LLMResponse:
        recent_messages = await self.context.recent_messages(conversation_id)
        user_content = {
            "question": question,
            "recent_data": recent_messages
        }
        system_content = """
        你的任务是依据最近的会话拆解用户问题
        
        输出方式：以如下格式返回
        {
        "1":"查询实验",
        "2":"分析实验结果",
        "3":"汇总分析报告"
        }
        
        注意：在启动实验前，要将此次实验的试验记录持久化
        """
        context_ = self.provider.build_initial_messages(system_content, str(user_content))
        response = await self.provider.chat(context_,[])
        return response

class TaskRouter:
    """第一版轻量任务路由器；复杂语义仍交给大模型结合工具判断。"""
    def __init__(self, provider: MessageBuilder, context: ContextBuilder):
        self.provider = provider
        self.context = context
        self.llm_router = LLMTaskRouter(self.provider, self.context)

    async def route(self, question: str,conversation_id:str) -> list[RouteResult]:
        text = question.lower()

        # if any(word in text for word in["创建","查询","删除","工作区"]):
        #     return RouteResult("workspace_operation", True)
        # if any(word in text for word in["脚本","训练代码","上传实验文件","上传文件材料","脚本文件上传"]):
        #     return RouteResult("upload_file", True)
        # if any(word in text for word in["获取显卡资源","查询显卡资源","显卡资源查询","查询可用显卡资源","给出显卡可用资源","显卡"]):
        #     return RouteResult("query_gpu_source", True)
        # if any(word in text for word in["查询实验运行环境","实验运行环境","实验环境","conda实验环境"]):
        #     return RouteResult("query_conda_source", True)
        # if any(word in text for word in["读取实验脚本","获取启动指令","读取实验项目","实验项目读取","读取","写入"]):
        #     return RouteResult("file_WR", True)
        # if any(word in question for word in ["开启实验", "终止实验", "重启实验","暂停实验","开启","终止","重启","暂停"]):
        #     return RouteResult("control_training", True,risk_level="requires_approval")
        # if any(word in question for word in ["为什么", "异常", "过拟合", "下降", "故障", "nan", "梯度"]):
        #     return RouteResult("diagnose_training", True)
        # if any(word in question for word in ["loss", "accuracy", "准确率", "趋势", "指标"]):
        #     return RouteResult("query_metrics", True)
        # if any(word in question for word in ["状态", "进行到", "第几轮", "是否运行", "还在训练"]):
        #     return RouteResult("query_status", True)
        # if any(word in question for word in ["有哪些实验", "实验列表", "列出实验"]):
        #     return RouteResult("list_experiments", True)
        # if any(word in text for word in ["最新文档", "官方文档", "网上", "网络搜索", "search web"]):
        #     return RouteResult("external_research", True)
        # if any(word in text for word in ["学习率", "调整学习率", "learning rate"]):
        #     return RouteResult("control_training", True, risk_level="requires_approval")
        # if any(word in text for word in ["新建实验","新实验"]):
        #     return RouteResult("create_new_experiment", True)
        response = await self.llm_router.router(text, conversation_id)
        logger.info(response)
        content = json.loads(response.content)

        all_problems = [
            RouteResult(
                intent=content[intent],
                requires_tools=True,
                risk_level="read_only",
            )
            for intent in content
        ]
        all_problems.append(RouteResult(
            intent="将前面的结果汇总一下，给用户一个最终的结果",
            requires_tools=False,
            risk_level="read_only",
        ))
        return all_problems