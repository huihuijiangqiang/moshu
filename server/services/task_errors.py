"""Translate internal failures without returning provider responses or manuscript text."""

import re


def public_task_error(detail: str | None) -> str | None:
    if not detail:
        return None
    text = detail.lower()
    if any(key in text for key in ("malformed claims", "invalid json", "missing claims", "schema")):
        return "模型返回的结构不完整，请重试本章。若反复出现，请检查模型兼容性。"
    if re.search(r"\b(401|403)\b|unauthorized|invalid api key", text):
        return "模型服务拒绝访问，请管理员检查授权和模型权限。"
    if re.search(r"\b429\b|rate limit", text):
        return "模型服务请求过多，请稍后再试。"
    if re.search(r"\b(408|504)\b|timed? ?out|timeout", text):
        return "模型响应超时，请稍后重试。"
    if re.search(r"\b50[023]\b|gateway down|overload|unavailable|connection error", text):
        return "上游服务暂时不可用，请稍后重试。"
    if "context length" in text or "context_length" in text:
        return "内容超出模型上下文，请缩短输入或选择更大上下文的模型。"
    return "任务未能完成，请稍后重试。若反复出现，请联系管理员查看任务记录。"
