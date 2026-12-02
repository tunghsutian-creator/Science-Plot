# Exact FigureSpec text edits

`plot.intent` is a narrow convenience for two existing ManagedPlot FigureSpec v2
patch capabilities: `axis.label` and `annotation.text`. It does not interpret a
free-form request, infer a scientific unit, change data or choose between duplicate
display labels. LegacyPlot and managed v1 use their existing routes.

For a **known ManagedPlot**, first use `plot open TARGET --scope summary --json`
(or `plot describe PLOT --scope summary --json` when the saved `plot` path is
already known). MCP uses `sciplot_project_open` with
`{"target":"/absolute/target","description":{"scope":"summary"}}`. Reuse a
current full ManagedPlot description if already returned; do not read it again
solely to get the summary. For unknown authority, use the full open and inspect
`plot_type` and `coverage` before choosing this route.

Check `status`, `changed_inputs`, `artifact_status`, `pending` and `next_step`
before a new edit. A stale source or native artifact, dirty export, or pending
transaction needs its returned continuation first. Choose one advertised
`axis.label` or `annotation.text` stable target ID. Then send a closed request
with the literal replacement text, current plot identity and revision, exactly
one stable target ID **or** one exact current label, and a stable idempotency key:

```json
{"mode":"plan","plot_id":"returned-id","base_revision":0,"idempotency_key":"axis-label-1","property":"axis.label","target_id":"axis:xb","value":"Frequency, Hz"}
```

The CLI is `skill/scripts/sciplot plot intent PLOT --request REQUEST.json --json`;
JSON-RPC is `plot.intent` with `{"plot":"/absolute/plot","request":{...}}`,
and MCP is `sciplot_plot_intent` with the same arguments. `mode: "plan"` only reads the
current saved document and input fingerprints. It returns the stable target,
before/after text, advertised presentation risk, relevant axis unit/quantity or
annotation anchor, and the exact `patch_request` it would submit. `no_change`
means the value already matches. No native preview or scientific transform runs
in planning.

After deciding to make the edit, submit the same fields and idempotency key,
changing only `mode` to `"apply"`. Apply compiles to the existing `plot.patch` transaction,
including its revision, currentness, review, native audit, export and recovery
checks. Reuse the same request and idempotency key after an uncertain reply.
Apply may return `needs_review`; inspect that preview and use its bound decision
before treating the edit as complete.

A `target_label` matches exactly and only within the requested object kind.
If it matches zero or multiple objects, the call fails without editing and
returns typed stable-ID candidates with view/scale/side/unit or annotation
anchor context. Choose `target_id` explicitly and retry; do not guess among
duplicates. A stale `base_revision`, changed source/native input or pending
transaction blocks a new edit. Plans are informational snapshots; apply always
rechecks the current state. The text itself is literal. For an axis label,
verify that any unit you write agrees with the returned scale unit; SciPlot
will not invent or convert it. For other properties, use the summary's chosen
target/property with `plot describe --scope edit`, then the existing `plot.patch`.

## A single saved project file

For a regular `.sciplot` file, use `plot open FILE.sciplot --scope summary`
to get the saved plot ID, revision and axis-label `edit_targets`. Use that
file as `plot` and an advertised axis ID as `target_id` in the same
`plot.intent` request above. Use only the advertised properties. A plan stays
read-only. The native editor, CLI and MCP use its returned `apply_request`
unchanged. It binds the original project through `expected_project_id` and
the selected figure through `expected_revision`, including science and
presentation hashes. A path that now holds a different project, or a figure
with different contents at the same revision number, is rejected. Saving a
different figure in the same project does not invalidate this edit.
Older direct apply requests continue to accept their original guards.
Apply uses the existing typed patch and native audit in a private workspace;
it reports `saved` only after the same archive is replaced. It does not place
an export or an editable workspace beside the file.

A stale revision is rejected. If the file replacement failed, reopen the
unchanged file before retrying. If acknowledgment was uncertain, follow the
returned `plot.resume` request, keeping the project identity, original revision
and idempotency key. This only checks for a receipt. An already published
command returns `already_saved` from the archive journal without rendering or
replacing the file again. Its `revision` is the saved edit's revision;
`current_revision` may be later.
