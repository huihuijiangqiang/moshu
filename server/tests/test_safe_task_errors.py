import pytest

from services.task_errors import public_task_error, task_failure


@pytest.mark.parametrize("failure", [
    "HTTP 503", "rate limit", "401", "timeout", "context_length",
    "invalid JSON", "unknown exception", "stale_revision", "风格指纹",
])
def test_failure_categories_survive_storage_and_hide_upstream_and_private_text(failure):
    raw = f"{failure} https://provider.invalid/ 私有段落\n花名册"
    stored = task_failure(RuntimeError(raw))
    assert stored == public_task_error(raw) == public_task_error(stored)
    assert "花名册" not in stored and "私有段落" not in stored and "provider" not in stored
    assert public_task_error(stored + " 私有段落") != stored + " 私有段落"


def test_success_has_no_message_but_a_blank_error_still_has_a_safe_failure():
    assert public_task_error(None) is None
    assert public_task_error("") is None
    assert task_failure(RuntimeError()).startswith("任务未能完成")
