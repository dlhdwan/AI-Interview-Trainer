"""Kiểm tra `src.agent1_evaluator.prompts` tái xuất `wrap_untrusted` từ `src.core.prompt_safety`."""

from src.agent1_evaluator.prompts import wrap_untrusted as agent1_wrap_untrusted
from src.core.prompt_safety import wrap_untrusted as core_wrap_untrusted


def test_agent1_prompts_reexports_core_wrap_untrusted() -> None:
    """Tên `wrap_untrusted` ở prompt Agent 1 trỏ tới đúng hàm trong `src.core.prompt_safety`."""
    assert agent1_wrap_untrusted is core_wrap_untrusted
