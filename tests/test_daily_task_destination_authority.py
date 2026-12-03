"""Official Daily create and retry cannot silently choose a scientific output folder."""

from hashlib import sha256
import json
from pathlib import Path
from subprocess import TimeoutExpired

import anyio
import pytest

from sciplot_core.mcp_server.server import Adapter
from test_frequency_interval_binding import instrument_source


_RULE = "rheology_frequency_sweep"
_FIGURES = {"storage_modulus_vs_frequency", "loss_modulus_vs_frequency",
            "loss_factor_vs_frequency", "complex_viscosity_vs_frequency"}


def _inventory(root):
    """Observe every scoped regular byte and directory, not only chosen formats."""
    return {
        path.relative_to(root).as_posix():
            ("link",str(path.readlink())) if path.is_symlink() else
            ("dir",) if path.is_dir() else ("file",sha256(path.read_bytes()).hexdigest())
        for path in root.rglob("*")
    }


def _call(adapter, action, **arguments):
    async def invoke():
        reply = await adapter.call(f"sciplot_{action}", arguments)
        return reply.is_error, json.loads(reply.content[0].text)
    return anyio.run(invoke)


def _original(root, name, temperature=170):
    directory = root / name
    directory.mkdir()
    instrument_source(directory/f"{name}.csv",temperatures=(temperature,))
    return directory


def _request(source, **scope):
    return {"version":1,"action":"create","source":str(source), **scope}


def _disposable_host(root, monkeypatch):
    home = root/"disposable-home"
    home.mkdir()
    monkeypatch.setenv("HOME",str(home))
    monkeypatch.setenv("XDG_CACHE_HOME",str(home/"cache"))
    monkeypatch.setenv("XDG_DATA_HOME",str(home/"data"))
    monkeypatch.setenv("XDG_CONFIG_HOME",str(home/"config"))
    monkeypatch.chdir(root)


def _error(result):
    failure, wire = result
    assert failure, wire
    return wire


def _checked(result):
    failure, wire = result
    assert not failure, wire
    return wire


@pytest.mark.focused
@pytest.mark.parametrize("variant", ["plain", "rule", "formats", "task-dir", "all"])
def test_daily_requires_an_explicit_scope_before_input_or_output_work(tmp_path, monkeypatch, variant):
    from sciplot_core import task_control

    _disposable_host(tmp_path,monkeypatch)
    original = _original(tmp_path,"Original input")
    adapter = Adapter("daily")
    destination = tmp_path/"Never a delivery authority"
    argv = {"request": _request(original)}
    if variant == "rule":
        argv["request"]["rule_id"] = _RULE
    if variant in {"formats","all"}:
        # Format selection lives in the closed semantic variant, not the
        # legacy source-only shape; reach the owner with genuinely valid wire.
        argv["request"] = {"version":1,"action":"create","sources":[str(next(original.glob("*.csv")))],
                           "intent":{"rule_id":_RULE,"x":{"quantity":"angular_frequency"},
                                     "y":{"quantity":"storage_modulus"}},"formats":["pdf"]}
    if variant in {"task-dir","all"}:
        argv["task_dir"] = str(destination)

    def forbidden(*args,**kwargs):
        pytest.fail("No unscoped Daily request may inspect or stage the scientific task.")

    monkeypatch.setattr(task_control,"normalize_task_paths",forbidden)
    monkeypatch.setattr(task_control,"resolve_user_output_layout",forbidden)
    monkeypatch.setattr(task_control,"external_project_session",forbidden)
    monkeypatch.setattr(task_control,"run_creation",forbidden)
    before = _inventory(tmp_path)
    refusal = _error(_call(adapter,"task_start",**argv))
    assert not refusal["ready_to_use"]
    assert refusal["error"]["code"] == "daily_create_destination_required"
    repair = refusal["repair"]
    assert repair["action"] == "choose_creation_destination"
    assert repair["request_template"] == argv["request"]
    assert repair["destination_fields"] == ["project_file","append_to","out"]
    assert _inventory(tmp_path) == before


@pytest.mark.focused
def test_daily_named_missing_rule_repair_keeps_source_and_archive_without_inspection(tmp_path, monkeypatch):
    from sciplot_core import task_control

    _disposable_host(tmp_path,monkeypatch)
    raw = _original(tmp_path,"Measured originals")
    archive = tmp_path/"Only this archive.sciplot"
    adapter = Adapter("daily")

    def forbidden(*args,**kwargs):
        pytest.fail("Missing-rule repair must not open or hash the source, lock a task, or derive a publication location.")

    monkeypatch.setattr(task_control,"normalize_task_paths",forbidden)
    monkeypatch.setattr(task_control,"resolve_user_output_layout",forbidden)
    monkeypatch.setattr(task_control,"external_project_session",forbidden)
    before = _inventory(tmp_path)
    response = _error(_call(adapter,"task_start",request=_request(raw,project_file=str(archive)),
                            task_dir=str(tmp_path/"task journal not yet authorized")))
    assert response["error"]["code"] == "project_file_coordinates_required"
    repair = response["repair"]
    assert repair["action"] == "select_xy_coordinates"
    archive_choice = repair["standard_archive"]
    assert archive_choice["request"] == _request(raw, project_file=str(archive))
    assert archive_choice["missing"] == "rule_id" and _RULE in archive_choice["allowed_rules"]
    assert repair["request_template"]["project_file"] == str(archive)
    assert repair["request_template"]["sources"] == [str(raw)]
    assert repair["request_template"]["intent"] == {"x":{},"y":{}}
    assert not response["ready_to_use"] and _inventory(tmp_path) == before
    assert "rule" in json.dumps(repair).casefold()
    assert "quantity" in json.dumps(repair).casefold()
    assert not archive.exists()
    retry = _error(_call(adapter,"task_start",request=_request(raw,rule_id=_RULE)))
    assert retry["error"]["code"] == "daily_create_destination_required"
    assert _inventory(tmp_path) == before


@pytest.mark.comprehensive
def test_daily_named_archive_replay_and_explicit_legacy_group_keep_chosen_scopes(tmp_path, monkeypatch):
    _disposable_host(tmp_path,monkeypatch)
    raw = _original(tmp_path,"Measured raw",170)
    alternate = _original(tmp_path,"Independent calibration raw",190)
    adapter = Adapter("daily")
    archive = tmp_path/"Only named study.sciplot"
    named_task = tmp_path/"Editable study journal"
    request = _request(raw,rule_id=_RULE,project_file=str(archive))
    before = _inventory(tmp_path)
    first = _checked(_call(adapter,"task_start",request=request,task_dir=str(named_task)))
    receipt = first["result"]
    assert first["status"] == "complete" and not first["ready_to_use"]
    assert receipt["status"] == "saved" and Path(receipt["project_file"]) == archive
    assert {item["figure_id"] for item in receipt["figures"]} == _FIGURES
    saved = _inventory(tmp_path)
    assert {key for key in saved.keys()-before.keys() if key.endswith(".sciplot")} == {archive.name}
    assert not any(path.suffix.casefold() in {".vsz",".tif",".tiff",".pdf",".png"} for path in tmp_path.rglob("*"))
    assert all(saved[key] == val for key,val in before.items())

    replay = _checked(_call(Adapter("daily"),"task_start",request=request,task_dir=str(named_task)))
    assert replay["result"] == receipt and _inventory(tmp_path) == saved
    destinations = [tmp_path/"Explicit delivery A",tmp_path/"Explicit delivery B"]
    group = {"version":1,"title":"Explicit directory receipts","items":[
        {"id":f"run{i}","label":f"Recorded {i}","request":_request(source,rule_id=_RULE,out=str(out))}
        for i,(source,out) in enumerate(zip((raw,alternate),destinations,strict=True))]}
    complete = _checked(_call(adapter,"group_start",request=group,group_dir=str(tmp_path/"Authorized scoped group")))
    assert complete["status"] == "complete" and complete["counts"]["complete"] == 2
    for out in destinations:
        assert out.is_dir()
        render = {file.stem for file in out.rglob("*.pdf")}
        assert len(render) == 4 and len(list(out.rglob("*.vsz"))) == 4
    after = _inventory(tmp_path)
    assert after[archive.name] == saved[archive.name]
    assert all(after[key] == val for key,val in before.items())


@pytest.mark.comprehensive
def test_daily_distinguishes_old_pending_authority_from_read_only_completed_receipts(tmp_path, monkeypatch):
    from sciplot_core import task_control

    _disposable_host(tmp_path,monkeypatch)
    implicit_source = _original(tmp_path,"Historical implicit source")
    explicit_source = _original(tmp_path,"Historical explicit source",190)
    completed_source = _original(tmp_path,"Historical completed source",210)
    implicit_task, explicit_task, completed_task = (tmp_path / label for label in
        ("Pending implicit journal","Pending explicit journal","Completed legitimate historical journal"))
    selected_out = tmp_path/"Previously selected output"
    expert, daily = Adapter("expert"), Adapter("daily")

    def pause(*_args,**_kwargs):
        # This is an actual Expert task persisted by its normal owner before
        # native work, not a hand-written or unsigned journal.
        raise TimeoutExpired(["test-paused-before-native-creation"], 1)

    with monkeypatch.context() as fixture:
        fixture.setattr(task_control,"run_creation",pause)
        for source,journal,scope in ((implicit_source,implicit_task,{}),
                                     (explicit_source,explicit_task,{"out":str(selected_out)})):
            error, pending = _call(expert,"task_start",request=_request(source,rule_id=_RULE,**scope),
                                  task_dir=str(journal))
            assert error and pending["status"] == "blocked" and (journal/"task.json").is_file()
    old_complete = _checked(_call(expert,"task_start",request=_request(completed_source,rule_id=_RULE),
                                 task_dir=str(completed_task)))
    assert old_complete["status"] == "complete" and old_complete["result"]["studio_run"]["ready_to_use"]
    assert not selected_out.exists()
    choice_task = tmp_path/"Historical collision question"
    occupied = _checked(_call(expert,"task_start",request=_request(completed_source,rule_id=_RULE),
                              task_dir=str(choice_task)))
    assert occupied["status"] == "needs_input" and occupied["question"]["field"] == "out"
    new_choice = tmp_path/"Explicitly selected after question"
    before = _inventory(tmp_path)
    inspected = _checked(_call(daily,"task_inspect",task=str(completed_task)))
    assert inspected["status"] == "complete" and _inventory(tmp_path) == before

    def forbidden(*_args,**_kwargs):
        pytest.fail("A missing-scope retry or read-only receipt replay cannot enter the creation owner.")

    with monkeypatch.context() as read_only:
        read_only.setattr(task_control,"run_creation",forbidden)
        read_only.setattr(task_control,"_resume",forbidden)
        blocked = _error(_call(daily,"task_resume",task=str(implicit_task),response={"retry":True}))
        assert blocked["error"]["code"] == "daily_create_destination_required"
        assert _inventory(tmp_path) == before
        recovered = _checked(_call(daily,"task_resume",task=str(completed_task),response={"retry":True}))
        assert recovered["status"] == "complete" and recovered["result"] == inspected["result"]
        assert _inventory(tmp_path) == before

    stale = _error(_call(daily,"task_resume",task=str(choice_task),
                         response={"expected_question_id":"0"*64,"out":str(new_choice)}))
    assert stale["error"]["code"] == "stale_task_question" and _inventory(tmp_path) == before
    choice = _checked(_call(daily,"task_resume",task=str(choice_task),
                            response={"expected_question_id":occupied["question"]["question_id"],"out":str(new_choice)}))
    assert choice["status"] == "complete" and new_choice.is_dir()
    assert len(list(new_choice.rglob("*.pdf"))) == 4

    saved = _checked(_call(Adapter("daily"),"task_resume",task=str(explicit_task),response={"retry":True}))
    assert saved["status"] == "complete" and saved["result"]["studio_run"]["ready_to_use"] and selected_out.is_dir()
    assert len(list(selected_out.rglob("*.pdf"))) == 4
    after = _inventory(tmp_path)
    assert {key:after[key] for key in before if key.startswith(implicit_task.name+"/")} == {
        key:value for key,value in before.items() if key.startswith(implicit_task.name+"/")}


@pytest.mark.comprehensive
def test_daily_explicit_append_and_selected_directory_are_distinct(tmp_path, monkeypatch):
    _disposable_host(tmp_path,monkeypatch)
    raw = tmp_path/"First measured curve.csv"
    new = tmp_path/"Second measured curve.csv"
    for path,scale in ((raw,1),(new,3)):
        path.write_text("Time,Stress\ns,Pa\nRun,Run\n"+
                        "".join(f"{i},{i*scale}\n" for i in range(1,6)))
    initial = _inventory(tmp_path)
    destination = tmp_path/"Continuing study.sciplot"
    adapter = Adapter("daily")

    def content(source):
        return {"version":1,"action":"create","sources":[str(source)],
                "intent":{"rule_id":"ordinary_xy","x":{"quantity":"time"},"y":{"quantity":"stress"}}}

    one = _checked(_call(adapter,"task_start",request={**content(raw),"project_file":str(destination)},
                         task_dir=str(tmp_path/"First task")))
    old = one["result"]
    two = _checked(_call(adapter,"task_start",request={**content(new),"append_to":str(destination),
                         "expected_generation":old["generation"]},task_dir=str(tmp_path/"Append task")))
    appended = two["result"]
    assert one["status"] == two["status"] == "complete"
    assert old["project_id"] == appended["project_id"]
    assert old["generation"] != appended["generation"] and old["plot_id"] != appended["plot_id"]
    catalog = _checked(_call(adapter,"project_file_catalog",target=str(destination)))
    assert {item["plot_id"] for item in catalog["items"]} == {old["plot_id"],appended["plot_id"]}
    saved = _inventory(tmp_path)
    assert not any(path.suffix.lower() in {".pdf",".tiff",".vsz",".png"} for path in tmp_path.rglob("*"))

    out = tmp_path/"Deliberate PDF-only delivery"
    delivered = _checked(_call(Adapter("daily"),"task_start",
                               request={**content(new),"out":str(out),"formats":["pdf"]},
                               task_dir=str(tmp_path/"Explicit delivery task")))
    assert delivered["status"] == "complete" and delivered["ready_to_use"]
    files = [path for path in out.rglob("*") if path.is_file()]
    assert len(files) == 1 and files[0].suffix.casefold() == ".pdf"
    after = _inventory(tmp_path)
    assert after[destination.name] == saved[destination.name]
    assert all(after[key] == val for key,val in initial.items())
