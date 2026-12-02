# Portable stress relaxation

Create or append one editable measurement figure from a selected original CSV
or TSV. Supply a raw SHA-256, a time display, and ordered zero-based physical
series indices with their exact labels. `include_original: true` explicitly
accepts storing the complete original byte-for-byte, including unselected
columns. Selections control the plot, metrics and row-only Source Data, not
which bytes are in the shared raw member.

```json
{
  "expected_source_sha256": "<exact 64-character SHA-256>",
  "include_original": true,
  "xscale": "log",
  "series": [{"index": 1, "sample": "Beta"}, {"index": 0, "sample": "Alpha"}]
}
```

For instrument logs with an explicitly selected common interval, add
`"normalization":{"mode":"first_reaches_strain","target":1,"unit":"%","interval":1}`
to the selection. The baseline is the stress measured on the first observed
row reaching the signed target. A compact exported `sample|t_s` /
`sample|sigma_over_sigma0` pair is already normalized and cannot take a new
baseline. The archive refuses unverified original formats rather than
interpreting them as generic XY. The validated archive workflow does not
create a new figure from arbitrary offline source formats or revise an
existing scientific normalization in place.

```sh
sciplot task create original.csv --relaxation selection.json --project-file Study.sciplot
sciplot task create another.csv --relaxation other-selection.json \
  --append-to Study.sciplot --expected-project-id "$project_id" \
  --expected-generation "$generation"
```

The same request is available through `task start` and the task-start MCP
tool. See `task capabilities --section request --name create` for the closed
request. Save does not publish. The receipt includes the first measured
or interpolated 1/e result, or its censoring status and supported bound. Read
the saved layer report for the original baseline and threshold witnesses.
The project Source Workbench reads the exact source ID/SHA from the same
generation, even after the host file is gone. Use the curve-trace scope for
bounded original row windows, including valid pre-display observations.

A logarithmic view excludes nonpositive times from plotting but not from the
saved observation record or metrics. Report elapsed time relative to the
recorded origin separately from instrument-clock time. Export exact approved
figure revisions with `plot export --tiff --source-data` and the existing
project identity and revision-token options. Source Data includes only
rendered layers' measured data and separately labels their pre-display points;
it does not reveal unselected curves. It records measured strain, raw
response, mapped response, the 1/e status and evidence, and the exported PDF
digest. It does not copy the original into the export.
