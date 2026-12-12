"""Regression coverage for the former embedded provider boundary."""
from pathlib import Path
import subprocess


def test_hidden_provider_probe_cannot_load_a_client_or_create_output(tmp_path):
    cli = Path(__file__).parents[1] / "skill/scripts/sciplot"
    destination = tmp_path / "probe"
    result = subprocess.run([str(cli), "openai-provider-probe", "--out", str(destination)],
                            capture_output=True, text=True, check=False, timeout=30)
    assert result.returncode == 2 and "invalid choice" in result.stderr
    assert not destination.exists()
