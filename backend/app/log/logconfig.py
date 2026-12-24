import logging
import os
from logging.handlers import RotatingFileHandler


def setup_logging(log_dir: str, *, force: bool = False):
    os.makedirs(log_dir, exist_ok=True)
    logger = logging.getLogger()
    logger.setLevel(logging.INFO)

    if force and logger.handlers:
        logger.handlers.clear()

    if logger.handlers:
        return

    # 文件输出
    file_handler = RotatingFileHandler(
        filename=os.path.join(log_dir, "agent.log"),
        maxBytes=10 * 1024 * 1024,  # 10MB
        backupCount=5,
        encoding="utf-8",
    )

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] [%(name)s] %(message)s"
    )

    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)