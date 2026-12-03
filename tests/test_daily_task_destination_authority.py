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
    repaired = stale["repair"]
    assert repaired["action"] == "correct_response"
    assert repaired["question"] == occupied["question"] and not repaired["question_unchanged"]
    assert repaired["next_step"]["response_template"] == occupied["next_step"]["response_template"]
    assert repaired["task"] == str(choice_task)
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


def _laboratory_group(children):
    return {"version":1,"title":"Laboratory acquisition group","items":[
        {"id":f"run{i}","label":f"Acquisition {i}","request":request}
        for i,request in enumerate(children)]}


@pytest.mark.focused
@pytest.mark.parametrize("children",[2,8])
@pytest.mark.parametrize("mixed",[False,True],ids=["all-unscoped","first-scoped"])
@pytest.mark.parametrize("semantic_blank",[False,True],ids=["missing","blank-semantic-out"])
def test_daily_group_admits_every_child_scope_before_group_or_plot_writes(
    tmp_path, monkeypatch, children, mixed, semantic_blank,
):
    from sciplot_core import task_groups

    _disposable_host(tmp_path,monkeypatch)
    originals = [_original(tmp_path,f"Measured child {i}",150+5*i) for i in range(children)]
    if semantic_blank:
        items = [{"version":1,"action":"create","sources":[str(next(path.glob("*.csv")))],
                  "intent":{"rule_id":_RULE,"x":{"quantity":"angular_frequency"},
                            "y":{"quantity":"storage_modulus"}},"out":"   "}
                 for path in originals]
    else:
        items = [_request(path,rule_id=_RULE) for path in originals]
    declared = tmp_path/"Explicitly authorized first child"
    if mixed:
        items[0]["out"] = str(declared)
    group = tmp_path/"Unapproved group journal"

    def forbidden(*_args,**_kwargs):
        pytest.fail("Batch authority must be checked before the first child and before any durable group allocation.")

    for name in ("normalize_group_request","validate_group_location","external_project_session","save_group","_run"):
        monkeypatch.setattr(task_groups,name,forbidden)
    before = _inventory(tmp_path)
    blocked = _error(_call(Adapter("daily"),"group_start",request=_laboratory_group(items),group_dir=str(group)))
    assert blocked["error"]["code"] == "daily_create_destination_required"
    assert blocked["repair"]["action"] == "choose_creation_destination"
    refused = items[1 if mixed else 0]
    assert blocked["repair"]["request_template"] == refused
    assert _inventory(tmp_path) == before and not group.exists() and not declared.exists()


@pytest.mark.comprehensive
def test_daily_group_cannot_resume_pending_implicit_children_and_can_read_completed_legacy_group(tmp_path, monkeypatch):
    from sciplot_core import task_control, task_groups

    _disposable_host(tmp_path,monkeypatch)
    daily, expert = Adapter("daily"), Adapter("expert")
    first = _original(tmp_path,"Old named-output original",150)
    second = _original(tmp_path,"Old implicit-output original",170)
    pending_dir = tmp_path/"Pending inherited group"
    declared = tmp_path/"Initial explicit choice"

    def pause(*_args,**_kwargs):
        raise TimeoutExpired(["old-group-pause-before-native-create"],1)

    with monkeypatch.context() as fixture:
        fixture.setattr(task_control,"run_creation",pause)
        _call(expert,"group_start",
              request=_laboratory_group([_request(first,rule_id=_RULE,out=str(declared)),_request(second,rule_id=_RULE)]),
              group_dir=str(pending_dir))
    pending = task_groups.load_group(pending_dir)
    responses = []
    for item in pending["items"]:
        step, child = task_groups.active_step(item)
        assert child["request"]["action"] == "create" and child["status"] == "blocked"
        responses.append({"item_id":item["id"],"task_dir":step["task_dir"],"response":{"retry":True}})
    before = _inventory(tmp_path)

    def forbidden(*_args,**_kwargs):
        pytest.fail("Retry must not run or advance the first valid child ahead of a later unscoped child.")

    with monkeypatch.context() as probe:
        for name in ("save_group","_run","resume_task"):
            probe.setattr(task_groups,name,forbidden)
        for answer in ({}, {"responses":responses}):
            stopped = _error(_call(daily,"group_resume",group=str(pending_dir),**answer))
            assert stopped["error"]["code"] == "daily_create_destination_required"
            assert _inventory(tmp_path) == before and not declared.exists()

    legacy = [_original(tmp_path,f"Already completed legacy input {i}",180+10*i) for i in range(2)]
    historic = tmp_path/"Completed inherited experiment group"
    completed = _checked(_call(expert,"group_start",request=_laboratory_group([
        _request(source,rule_id=_RULE) for source in legacy]),group_dir=str(historic)))
    assert completed["status"] == "complete" and completed["counts"]["complete"] == 2
    old_outputs = [Path(item["project"]) for item in completed["items"]]
    assert all(path.is_dir() for path in old_outputs)
    # Overview is a disposable presentation of the same receipt with the
    # current query time. The authoritative group and all figure bytes stay exact.
    overview = historic / "overview.html"
    overview_key = str(overview.relative_to(tmp_path))
    original_overview = overview.read_text().replace(completed["queried_at"].replace("T", " "), "{query time}")
    before = _inventory(tmp_path)
    before.pop(overview_key)
    with monkeypatch.context() as probe:
        for name in ("save_group","_run","resume_task"):
            probe.setattr(task_groups,name,forbidden)
        recovered = _checked(_call(daily,"group_resume",group=str(historic)))
        assert recovered["status"] == "complete" and recovered["counts"] == completed["counts"]
        observed = _inventory(tmp_path)
        observed.pop(overview_key)
        assert observed == before
        assert overview.read_text().replace(recovered["queried_at"].replace("T", " "), "{query time}") == original_overview

    existing = tmp_path/"Legacy child waiting for a distinct output"
    _checked(_call(expert,"group_start",request=_laboratory_group([_request(legacy[0],rule_id=_RULE)]),
                   group_dir=str(existing)))
    child_item, = task_groups.load_group(existing)["items"]
    step, child = task_groups.active_step(child_item)
    assert child["status"] == "needs_input" and child["question"]["field"] == "out"
    current = _checked(_call(daily,"task_inspect",task=step["task_dir"]))
    stale_retry = [{"item_id":child_item["id"],"task_dir":step["task_dir"],"response":{
        "expected_question_id":"0"*64,"out":str(tmp_path/"Do not create from stale choice")}}]
    before = _inventory(tmp_path)
    stale = _error(_call(daily,"group_resume",group=str(existing),responses=stale_retry))
    assert stale["error"]["code"] == "stale_task_question" and _inventory(tmp_path) == before
    assert stale["repair"]["question"] == current["question"]
    assert stale["repair"]["next_step"]["response_template"] == current["next_step"]["response_template"]
    explicitly_chosen = tmp_path/"Exact current child delivery"
    requested = [{"item_id":child_item["id"],"task_dir":step["task_dir"],"response":{
        "expected_question_id":current["question"]["question_id"],"out":str(explicitly_chosen)}}]
    accepted = _checked(_call(Adapter("daily"),"group_resume",group=str(existing),responses=requested))
    assert accepted["status"] == "complete" and accepted["counts"]["complete"] == 1
    assert len(list(explicitly_chosen.rglob("*.pdf"))) == 4
    after = _inventory(tmp_path)
    assert all(after[key] == value for key,value in before.items() if key.startswith(historic.name+"/"))


@pytest.mark.comprehensive
def test_daily_named_reviewed_group_inherits_only_its_exact_portable_archive_scope(tmp_path, monkeypatch):
    _disposable_host(tmp_path,monkeypatch)
    children = []
    for i in range(2):
        source = tmp_path/f"Observed sample {i}.csv"
        source.write_text("Time,Stress\ns,Pa\nRun,Run\n"+
                          "".join(f"{x},{(i+1)*x}\n" for x in range(1,8)))
        children.append({"version":1,"action":"create","sources":[str(source)],
                         "intent":{"rule_id":"ordinary_xy","x":{"quantity":"time"},"y":{"quantity":"stress"}}})
    archive = tmp_path/"One selected laboratory project.sciplot"
    group = tmp_path/"One existing native archive review"
    wire = {**_laboratory_group(children),"archive_review":{"project_file":str(archive),"pages":[
        {"id":"selected","name":"Two exact original samples","rows":1,"columns":2,"width_mm":175,"height_mm":95,
         "panels":[{"item_id":f"run{i}","row":0,"column":i} for i in range(2)]}]}}
    adapter = Adapter("daily")
    before = _inventory(tmp_path)
    staged = _checked(_call(adapter,"group_start",request=wire,group_dir=str(group)))
    assert staged["status"] == "needs_review" and not archive.exists()
    pending = _inventory(tmp_path)
    assert all(pending[key] == value for key,value in before.items())
    completed = _checked(_call(adapter,"group_resume",group=str(group),
                               review={"action":"approve","review_id":staged["review_id"]}))
    assert completed["status"] == "complete" and archive.is_file()
    assert len(completed["result"]["figures"]) == 2
    assert [page["page_token"]["page_id"] for page in completed["result"]["pages"]] == ["selected"]
    assert {path.name for path in tmp_path.iterdir()} - {Path(k).name for k in before} == {
        archive.name,group.name,".sciplot_session_locks"}
    after = _inventory(tmp_path)
    assert all(after[key] == value for key,value in before.items())
