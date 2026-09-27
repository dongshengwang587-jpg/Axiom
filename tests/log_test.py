import logging

from app.log.logger import AgentLogger
from app.log.logconfig import setup_logging
from app.agent.config import get_settings


def test_log():
    setting = get_settings()

    setup_logging(setting.log_dir,force=True)

    for h in logging.getLogger().handlers:

        print(type(h))

    logger = AgentLogger("log_test")

    logger.info("agent start", task_id="123")


# pytest测试先获取tests文件夹下的所有py文件中的所有测试函数，然后再集中执行测试函数

"""
pytest 导入模块
      -> 只定义 test_setup_logging
      -> 不初始化日志
      -> 收集完成
      -> 正式运行测试函数
      -> 此时才执行 setup_logging
"""