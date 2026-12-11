from sciplot_core.mapping_contract.source_identity import source_view_id
from sciplot_core.plot_engine.categorical_replicates import revise_replicate_binding
from sciplot_core.project_lifecycle.project_file_correction_inputs import proven_source_revision_changes


def test_one_change_covers_two_regions_without_touching_old_bindings(tmp_path):
    old, new = tmp_path / "old.xlsx", tmp_path / "new.xlsx"
    sources = [{"source_id": k, "path": str(old), "sha256": "0"*64} for k in ["A", "B"]]
    document = {"scientific": {"data_sources": sources, "provenance": {"binding": {}}}}
    change, = proven_source_revision_changes(document, root=tmp_path, literal=old,
                                        replacement_literal=new, replacement_sha256="1"*64)
    assert change["value"]["replacement_path"] == str(new)
    assert set(change["value"]["bindings"]) == {"A", "B"}
    assert all(s["sha256"] == "0"*64 for s in sources)


def test_relocated_grouped_style_keeps_exact_specimen_and_condition(tmp_path):
    old, new = (str((tmp_path / name).resolve()) for name in ["old.xlsx", "new.xlsx"])
    selection = {"sheet":"Replicates", "data_start_row":1, "data_end_row":5, "header_rows":[0]}
    def group(namespace):
        return source_view_id(namespace, selection, [0,1,2], selector={"sample":"A", "condition":"dry"})
    binding = {"source_identity_version":1,"source_namespace":old,"source_sha256":"0"*64,
               "sample_column":0,"condition_column":1,"value_columns":[{"column_index":2}],
               "table_selection":selection,"series_styles":[{"series_id":group(old),"color":"#113355"}]}
    document = {"scientific":{"provenance":{"replicate_evidence":{"groups":[{"sample":"A","condition":"dry"}]}}}}
    revise_replicate_binding(binding, {"sha256":"1"*64,"path":new}, document, root=tmp_path)
    assert binding["series_styles"] == [{"series_id":group(new),"color":"#113355"}]
    assert binding["source_namespace"] == new and binding["source_sha256"] == "1"*64
