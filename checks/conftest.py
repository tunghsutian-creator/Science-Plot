"""Keep the local user's recent papers independent from workbench fixtures."""

import pytest


@pytest.fixture
def study_home(tmp_path_factory, monkeypatch):
    monkeypatch.setenv("HOME", str(tmp_path_factory.mktemp("home")))


@pytest.fixture
def persistent_papers(study_home, monkeypatch):
    """Model non-temporary paper folders inside the test's isolated HOME."""
    from sciplot_core.study import recent

    monkeypatch.delenv("SCIPLOT_NO_RECENT", raising=False)
    monkeypatch.setattr(recent, "temporary", lambda path: False)
