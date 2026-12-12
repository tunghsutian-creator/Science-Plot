"""Local plotting has no embedded model or model-authored setting commands."""
from pathlib import Path

import pytest


@pytest.mark.parametrize("name", ["assistant_provider", "openai_provider", "openai_provider_probe.py",
                                  "assistant_operations.py", "assistant_selection.py"])
def test_embedded_model_execution_is_absent(name):
    path = Path(__file__).parents[1] / "src" / "sciplot_core" / name
    assert not path.is_file() and not any(path.rglob("*.py"))
