"""Keep the local user's recent papers independent from workbench fixtures."""

import pytest


@pytest.fixture
def study_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))
