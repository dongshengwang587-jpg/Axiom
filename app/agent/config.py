from __future__ import annotations

import os
from functools import lru_cache

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

from pathlib import Path


def _find_env_file() -> Path | None:
    # 1. 环境变量显式指定（最高优先级）
    env = os.getenv("AGENT_ENV_FILE")
    if env:
        p = Path(env)
        if p.exists():
            return p

    # 2. 从 config.py 位置推断项目根（适用于开发环境）
    project_root = Path(__file__).resolve().parents[2]
    candidate = project_root / ".env"
    if candidate.exists():
        return candidate

    # 3. 当前工作目录（最后的 fallback）
    cwd_candidate = Path.cwd() / ".env"
    if cwd_candidate.exists():
        return cwd_candidate

    # 4. .env 是可选配置源；不存在时继续读取系统环境变量和字段默认值
    return None


class Settings(BaseSettings):
    app_name: str = "Training Agent MVP"
    api_prefix: str = "/control/v1"

    # LLM 通用配置 — 更换提供商只需改 .env 中的 BASE_URL / MODEL / OPENAI_API_KEY
    openai_api_key: str | None = None
    zhipuai_api_key: str | None= None
    zhipu_embedding_url:str |None = None
    light_model: str | None = None
    max_iterations: int = 8
    approval_timeout_seconds: float = Field(default=300.0, gt=0)
    agent_max_concurrent_runs: int = Field(default=8, ge=1, le=64)
    max_tokens: int = 8192
    # 单次 LLM 请求的最大等待时间
    llm_timeout_seconds: float = Field(default=120.0, gt=0)
    # 首次请求失败后，最多额外重试的次数
    llm_max_retries: int = Field(default=2, ge=0)
    # 第一次重试的基础等待时间
    llm_retry_base_delay_seconds: float = Field(default=1.0, ge=0)
    # 指数退避的最大基础等待时间
    llm_retry_max_delay_seconds: float = Field(default=8.0, ge=0)
    env_file_encoding: str = "utf-8"
    model: str = "gpt-4o"
    zhipu_embedding_model: str | None = None
    embedding_model_choice: str | None = None
    base_url: str | None = None  # None 时走 OpenAI 默认地址；DeepSeek 等填 https://api.deepseek.com/v1
    enable_web_search: bool = False
    # 未配置时关闭 MCP；JSON 文件只由管理员提供，不接受模型生成配置。
    mcp_config_file: Path | None = None

    # 异常监控配置
    monitor_interval_seconds:int = 5
    monitor_cooldown_seconds:int = 15
    monitor_severity: str = "critical"
    monitor_last_n: int = 30
    monitor_channel: str = "monitor"

    max_recent_messages: int = 12
    log_dir: str = "logs"

    # Pinecone 向量数据库配置
    dimension: int = 1024
    pinecone_api_key: str | None = None
    cloud: str | None = None
    region: str | None = None
    index_name:str | None = None
    namespace: str | None = None

    # sqlite3数据库配置
    sql_dir:str = ""

    # 工作区路径
    workspace_dir: str = "./workspace"

    # 用户总工作空间地址
    total_workspace:str = "/total_workspace"

    # 沙箱配置
    backend: str = "docker"
    image: str = "agent-forge-sandbox:latest"
    cpu_limit:float = 1.0
    memory_limit:str = "512m"
    network_enabled:bool = False
    writable_cache_mounts:bool = False

    model_config = SettingsConfigDict(
        env_file=_find_env_file(),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,
        file_secret_settings: PydanticBaseSettingsSource,
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        # .env 文件优先级高于系统环境变量
        return init_settings, dotenv_settings, env_settings, file_secret_settings

    @property
    def is_openai_provider(self) -> bool:
        """base_url 为空或指向 OpenAI 域名时返回 True，用于判断是否启用 web_search 等专属功能。"""
        if not self.base_url:
            return True
        return "openai.com" in self.base_url.lower() or "control.openai" in self.base_url.lower()

    @model_validator(mode="after")
    def validate_llm_retry_config(self) -> "Settings":
        if self.llm_retry_max_delay_seconds < self.llm_retry_base_delay_seconds:
            raise ValueError(
                "llm_retry_max_delay_seconds must be greater than or equal to "
                "llm_retry_base_delay_seconds"
            )
        return self

@lru_cache
def get_settings() -> Settings:
    return Settings()


def clear_settings_cache() -> None:
    """清除 get_settings 缓存，使下次调用重新读取 .env 文件。"""
    get_settings.cache_clear()
