"""Only the exact old producer's completed origin can enter portable migration."""

import json
from pathlib import Path

import pytest

from managed_plot_helpers import patch
from test_legacy_conversion import _original
from test_legacy_saved_plot import _tree

from sciplot_core.cli import main
from sciplot_core.foundation.file_hashing import file_sha256
from sciplot_core.project_lifecycle.errors import EngineError
from sciplot_core.project_lifecycle.legacy_conversion_lineage import (
    is_legacy_conversion_candidate, read_completed_legacy_conversion,
)


@pytest.mark.comprehensive
def test_exact_standalone_conversion_lineage_keeps_saved_r0_r1_without_original(tmp_path, capsys):
    old, native = _original(tmp_path)
    origin_sha = file_sha256(native)
    dst = tmp_path / "Converted result"
    assert main(["project", "legacy-convert", str(native), "--out", str(dst), "--json"]) == 0
    converted = json.loads(capsys.readouterr().out)
    root = Path(converted["plot"])
    assert main(["plot", "open", str(root), "--direct", "--json"]) == 0
    opened = json.loads(capsys.readouterr().out)
    alteration = tmp_path / "Style request.json"
    alteration.write_text(json.dumps(patch(opened, "style-r1", "axis.label", "Elapsed time (s)", "axis:x")))
    assert main(["plot", "patch", str(root), "--request", str(alteration), "--direct", "--json"]) == 0
    updated = json.loads(capsys.readouterr().out)
    assert updated["revision"] == 1
    old.rename(tmp_path / "Offline original")
    assert not native.exists()

    before = _tree(dst)
    assert is_legacy_conversion_candidate(dst)
    assert is_legacy_conversion_candidate(root)
    assert not is_legacy_conversion_candidate(dst / "rendered")
    visible = read_completed_legacy_conversion(dst)
    assert visible == read_completed_legacy_conversion(root, expected_request=visible.request)
    assert visible.original_vsz == {"document": str(native), "sha256": origin_sha,
                                   "data_authority": "embedded_saved_vsz"}
    assert visible.initial["document"]["revision"] == 0 and visible.head["document"]["revision"] == 1
    assert visible.head["document"]["plot_id"] == visible.initial["document"]["plot_id"] == visible.plot_id
    assert visible.coordinate_bytes == (dst / "saved-coordinates.csv").read_bytes()
    assert _tree(dst) == before

    with pytest.raises(EngineError) as wrong:
        read_completed_legacy_conversion(dst, expected_request={**visible.request, "rule_id": "dsc_curve"})
    assert wrong.value.reason_code == "legacy_conversion_retry_conflict"
    checkpoint = dst / "legacy-conversion.json"
    content = checkpoint.read_bytes()
    impostor = json.loads(content)
    impostor["plot"] = str(root.with_name("0"*64))
    checkpoint.write_text(json.dumps(impostor))
    with pytest.raises(EngineError, match="does not own"):
        read_completed_legacy_conversion(dst)
    checkpoint.write_bytes(content)
    raw = dst / "saved-coordinates.csv"
    genuine = raw.read_bytes()
    raw.write_bytes(genuine + b"8,9\n")
    with pytest.raises(EngineError) as changed:
        read_completed_legacy_conversion(dst)
    assert changed.value.reason_code == "legacy_conversion_lineage_unverified"
    raw.write_bytes(genuine)
    restored = _tree(dst)  # Fixture writes changed mtime; the reader must not.
    assert read_completed_legacy_conversion(root).head == visible.head
    assert _tree(dst) == restored
    assert {path: row[2] for path, row in restored.items()} == {path: row[2] for path, row in before.items()}
