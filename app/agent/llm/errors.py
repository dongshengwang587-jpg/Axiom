# ---------------------------------------------------------------------------
# LLM Errors
# ---------------------------------------------------------------------------


class LLMError(Exception):
    """Base exception for failures while communicating with an LLM provider."""

class RetryableLLMError(LLMError):
    """A temporary LLM failure that can be retried safely."""


class LLMTimeoutError(RetryableLLMError):
    """The LLM request exceeded its timeout."""


class LLMConnectionError(RetryableLLMError):
    """The LLM provider could not be reached."""


class LLMRateLimitError(RetryableLLMError):
    """The LLM provider rejected the request because of rate limiting."""


class LLMServerError(RetryableLLMError):
    """The LLM provider encountered a temporary server-side failure."""


class NonRetryableLLMError(LLMError):
    """An LLM failure that cannot be fixed by repeating the same request."""


class LLMAuthenticationError(NonRetryableLLMError):
    """The configured LLM credentials are invalid or missing."""


class LLMPermissionError(NonRetryableLLMError):
    """The configured credentials cannot access the requested resource."""


class LLMRequestError(NonRetryableLLMError):
    """The LLM provider rejected the request as invalid."""


class LLMResponseError(NonRetryableLLMError):
    """The LLM response does not match the expected response structure."""



# ---------------------------------------------------------------------------
# Sandbox Errors
# ---------------------------------------------------------------------------

class SandboxError(LLMError):
    """Errors from sandbox operations."""


class SandboxStartupError(SandboxError):
    """Failed to create or start the sandbox container."""


class SandboxTimeoutError(SandboxError):
    """Sandbox container lifetime exceeded."""


# ---------------------------------------------------------------------------
# VectorStore Errors
# ---------------------------------------------------------------------------

class VectorStoreUnavailableError(RuntimeError):
    """向量存储服务暂时不可用。"""


# ---------------------------------------------------------------------------
# Tool_Execute Errors
# ---------------------------------------------------------------------------

class ToolError(Exception):
    pass


class RetryableError(ToolError):
    """可重试错误"""
    pass


class NonRetryableError(ToolError):
    """不可直接重试错误"""
    pass

class NetworkError(RetryableError):
    pass


class ServiceUnavailableError(RetryableError):
    pass


class InvalidParameterError(NonRetryableError):
    pass


class DependencyMissingError(NonRetryableError):
    pass


class PermissionDeniedError(NonRetryableError):
    pass
