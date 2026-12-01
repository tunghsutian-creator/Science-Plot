"""CLI semantic flags and MCP requests share one ordinary task contract."""
import pytest

from sciplot_core.cli.dispatch.tasks import _semantic_intent
from sciplot_core.cli.parsers.builder import build_parser


def test_semantic_flags_are_available_without_a_template_or_schema_round_trip():
    parser = build_parser()
    args = parser.parse_args(["task", "create", "--source", "/one.xlsx", "--source", "/two.xlsx",
                              "--x", "time", "--x-unit", "min", "--y", "mass", "--y-min", "95",
                              "--secondary-y", "temperature", "--stages", "concatenate",
                              "--marker-every", "120", "--interpolation", "pchip", "--json"])
    assert [str(path) for path in args.sources] == ["/one.xlsx", "/two.xlsx"]
    assert args.y_min == 95 and args.marker_every == 120
    assert args.interpolation == "pchip" and args.stages == "concatenate"
    assert _semantic_intent(args)["display"]["marker_every"] == 120
    base = ["task", "create", "--source", "/one.xlsx", "--x", "time", "--y", "mass"]
    assert "display" not in _semantic_intent(parser.parse_args(base))
    assert _semantic_intent(parser.parse_args([*base, "--line-only"]))["display"] == {"line_only": True}
    with pytest.raises(SystemExit):
        parser.parse_args([*base, "--line-only", "--marker-every", "120"])


def test_table_query_help_calls_out_json_file_path(capsys):
    parser = build_parser()
    with pytest.raises(SystemExit):
        parser.parse_args(["task", "table-region", "--help"])
    help_text = capsys.readouterr().out
    assert "JSON_FILE" in help_text and "inline" in help_text
