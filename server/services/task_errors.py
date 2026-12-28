"""Use only fixed messages in records, task results and public error fields."""

import re

UNAVAILABLE = "上游服务暂时不可用，请稍后重试。"
UNKNOWN = "任务未能完成，请稍后重试。若反复出现，请联系管理员查看任务记录。"
_FORMAT = "模型返回格式错误或结构不完整，请重试。若反复出现，请检查模型兼容性。"
_CATEGORIES = (
    (r"summary_language_mismatch", "摘要为空或与正文语言不符，未替换原摘要。请检查摘要模型后再重试。"),
    (r"malformed claims|invalid json|invalid payload|missing claims|schema|model response omitted|返回格式错误|维度.*缺少|模型没有返回|风格指纹", _FORMAT),
    (r"\b(401|403)\b|unauthorized|invalid api key", "模型服务拒绝访问，请管理员检查授权和模型权限。"),
    (r"\b429\b|rate limit", "模型服务请求过多，请稍后再试。"),
    (r"\b(408|504)\b|timed? ?out|timeout|time limit", "模型响应超时，请稍后重试。"),
    (r"\b50[023]\b|gateway down|overload|unavailable|connection error", UNAVAILABLE),
    (r"context length|context_length", "内容超出模型上下文，请缩短输入或选择更大上下文的模型。"),
    (r"stale_revision|stale revision", "正文版本已变更，请基于最新内容重新执行任务。"),
)
_MESSAGES = frozenset(message for _, message in _CATEGORIES) | {UNKNOWN}


def public_task_error(detail: str | None) -> str | None:
    """Legacy rows can contain upstream responses. Never echo even a substring."""
    if not detail:
        return None
    if detail in _MESSAGES:
        return detail
    text = detail[:4096].lower()
    return next((message for pattern, message in _CATEGORIES if re.search(pattern, text)), UNKNOWN)


def task_failure(error: Exception | str) -> str:
    """Convert before storage, including failures with empty exception text."""
    return public_task_error(str(error)) or UNKNOWN
