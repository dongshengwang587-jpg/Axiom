from __future__ import annotations

import logging

from app.agent.plugin.base import Plugin
from importlib.metadata import entry_points

logger = logging.getLogger(__name__)

GROUP = "training_agent.plugins"


def load_plugins() -> list[Plugin]:
    """通过 entry points 加载所有已注册的插件。

    每个插件组条目应指向一个可调用对象，返回 Plugin 实例。
    加载失败时只打印警告，不中断其他插件。
    """
    eps = entry_points(group=GROUP)
    plugins: list[Plugin] = []
    for ep in eps:
        try:
            factory = ep.load()
            plugin = factory()
            if not isinstance(plugin, Plugin):
                logger.warning("插件 %s 未继承 Plugin，已跳过", ep.name)
                continue
            plugins.append(plugin)
        except Exception:
            logger.exception("加载插件 %s 失败，已跳过", ep.name)
    return plugins