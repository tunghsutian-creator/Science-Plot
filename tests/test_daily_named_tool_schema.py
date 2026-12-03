"""Advertise closed Daily request envelopes and retrieve one owner contract on demand."""

from jsonschema import Draft202012Validator
import pytest

from sciplot_core.mcp_server.daily_schema_projection import named_tool_contract
from sciplot_core.mcp_server.server import Adapter
from sciplot_core.task_contract import TaskControlError


def _contract(name):
    return named_tool_contract(f"tool.{name}", expected_contract_sha256=None, full=False)


def test_named_physical_window_is_the_closed_selected_version_not_other_transfer_variants():
    reply = _contract("project_file_transfer_review.request.6")
    wire = reply["schema"]
    assert wire["properties"]["version"]["const"] == 6
    validator = Draft202012Validator(wire)
    Draft202012Validator.check_schema(wire)
    physical = {"quantity":"temperature","dimension":"x","unit":"C",
                "domain":[0,100],"ticks":[0,25,100],"out_of_range":"refuse"}
    token = {"plot_id":"plot:a","authority":"managed","revision":2,
             "scientific_hash":"3"*64,"presentation_hash":"4"*64}
    request = {"version":6,"recipient":"/saved/a.sciplot","expected_project_id":"a"*32,
               "expected_generation":"generation","transfer_key":"move","page_rebinds":[],"window":physical,
               "figures":[{"expected_revision":{**token,"plot_id":f"plot:{label}"},"label":label,"scale_id":"scale:x"}
                          for label in ("A","B")]}
    assert validator.is_valid(request)
    assert not validator.is_valid({**request,"window":{**physical,"inferred":True}})
    verified = named_tool_contract(reply["name"], expected_contract_sha256=reply["contract_sha256"], full=False)
    assert verified == reply
    with pytest.raises(TaskControlError):
        named_tool_contract(reply["name"], expected_contract_sha256="0"*64, full=False)


def test_group_spine_keeps_named_members_and_canonical_owner_refuses_wrong_answer():
    adapter = Adapter("daily")
    for tool in adapter.tools.values():
        Draft202012Validator.check_schema(tool.input_schema)
    start = adapter.tools["sciplot_group_start"].input_schema
    group = {"group_dir":"/saved/group","request":{"version":1,"title":"Study","items":[
        {"id":"XY","label":"Observed","request":{"version":1,"action":"create","source":"/input/curve.csv"}}
    ]}}
    discovered = Draft202012Validator(start)
    assert discovered.is_valid(group)
    assert not discovered.is_valid({**group,"inferred_project":True})
    assert not discovered.is_valid({**group,"request":{**group["request"],"invented_scope":True}})
    item = {"item_id":"XY","task_dir":"/saved/group/XY","response":{"accept_preview":True,"guessed_adoption":True}}
    answer = _contract("group_resume.responses")["schema"]
    assert not Draft202012Validator(answer).is_valid([item])
    assert not adapter.validators["sciplot_group_resume"].is_valid({"group":"/saved/group","responses":[item]})
    layout = _contract("compose.request.archive-apply")["schema"]
    assert not Draft202012Validator(layout).is_valid({
        "action":"archive-apply","project_file":"/saved/a.sciplot","operations":[{"op":"new_guessed_operation"}]})
    with pytest.raises(TaskControlError):
        _contract("group_resume.responses.invalid")


def test_daily_guarded_edit_exposes_exact_continuation_witness_from_the_same_owner():
    day, expert = (Adapter(profile) for profile in ("daily", "expert"))
    name = "sciplot_task_edit"
    daily = day.tools[name]
    witness = daily.input_schema["properties"]["expected_saved_figure"]
    assert set(witness["required"]) == {"project_id", "revision_token"}
    assert witness["additionalProperties"] is False
    assert daily.input_schema == expert.tools[name].input_schema
    assert "Preserve expected_saved_figure" in daily.description


def test_named_correction_returns_canonical_operations_and_preserves_recovery():
    complete = _contract("project_file_replace_series_source.request")["schema"]
    operations = _contract("project_file_replace_series_source.request.operations")["schema"]
    Draft202012Validator.check_schema(operations)
    choose = Draft202012Validator(operations)
    raw = {"source":"/data/measurement.xlsx", "plot_id":"plot:current", "base_revision":2}
    workbook = {"kind":"workbook_correction", "source":raw["source"],
                "shared_source":{"source_id":"c"*32,"sha256":"d"*64}}
    retest = {"kind":"scoped_retest", **raw, "layers":["layer:curve"]}
    addition = {"kind":"new_runs", **raw, "figure_id":"new-observation",
                "mapping":{"A":{"sample":"A","result":"Strength"}}}
    assert choose.is_valid([workbook,retest,addition])
    assert not choose.is_valid([{**retest,"guessed_layers":True}])
    validate = Draft202012Validator(complete)
    lookup = _contract("project_file_replace_series_source.request.lookup")["schema"]
    assert Draft202012Validator(lookup).is_valid({"mode":"lookup","expected_project_id":"a"*32,"review_id":"b"*64})
    assert validate.is_valid({"mode":"lookup","expected_project_id":"a"*32,"review_id":"b"*64})
    assert not validate.is_valid({"mode":"lookup","expected_project_id":"a"*32,"review_id":"b"*64,
                                  "guessed_source":"irrelevant"})


def test_daily_transfer_and_add_series_do_not_degenerate_to_open_objects():
    daily = Adapter("daily").tools
    for name, discriminant, values in (
        ("project_file_transfer_review", "version", [1,2,3,4,5,6]),
        ("project_file_add_series", "mode", ["apply","approve","cancel","lookup","plan","review_preview"]),
    ):
        schema = daily["sciplot_" + name].input_schema["properties"]["request"]
        assert schema["type"] == "object" and schema["additionalProperties"] is False
        assert discriminant in schema["required"]
        member = Draft202012Validator(schema["properties"][discriminant])
        assert all(member.is_valid(value) for value in values)
        assert not Draft202012Validator(schema).is_valid({discriminant: values[0], "guessed_destination":True})


def test_daily_continue_advertises_closed_old_source_or_scoped_exact_saved_witness():
    from sciplot_core.mcp_server.schemas import tool_definitions

    tools = {tool.name: tool for tool in tool_definitions("daily")}
    validator = Draft202012Validator(tools["sciplot_task_continue"].input_schema)
    witness = {"project_id": "saved-project", "revision_token": {"plot_id": "plot:test", "authority": "managed",
               "revision": 0, "scientific_hash": "a"*64, "presentation_hash": "b"*64},
               "original": {"source_id": "source:0", "recorded_source": "/authorized/data.csv", "sha256": "c"*64}}
    assert validator.is_valid({"source": "/authorized/data.csv"})
    assert validator.is_valid({"saved_witness": witness, "search_roots": ["/authorized"]})
    assert not validator.is_valid({"saved_witness": witness})
    assert not validator.is_valid({"search_roots": ["/authorized"]})
    assert not validator.is_valid({"saved_witness": {**witness, "extra": True}, "search_roots": ["/authorized"]})
