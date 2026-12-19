# 同一工程的多项返修

同时需要出图时，按[可搬动的交付](portable.md)在 revise 预演时指定 --publish-to，此时只生成核验后的新目录。以下示例为直接保存独立工程。

先定位目标。只用一项操作也可以沿用原来的 intent、bind、revise 或 remember。

```sh
sciplot open Study.sciplot --scope index --json
sciplot open Study.sciplot --plot-id PLOT_ID --scope summary --json
```

从 index 取 generation 和 plot_id，从单图摘要取实际 target_id。在同一工作目录准备 plan.json。下面示例假设具名表为 osc，样品 A 已登记，用户指定改色和单图线宽。替换示例字段，删掉不需要的步骤。

```json
{
  "mode": "plan",
  "expected_generation": "GEN",
  "steps": [
    {"op":"revise","refresh":[{"table":"osc","source":"updated.csv"}]},
    {"op":"bind","profiles":[{"sample_id":"A","color":"#365F8A"}]},
    {"op":"intent","plot_id":"PLOT_ID","target_id":"layer:response:0","property":"style.line.width_pt","value":0.91}
  ]
}
```

每一步为原请求的业务字段加 op。步骤按顺序作用于同一工程。所有表放在一个 refresh 中，同组工作簿按[关联论文工程](linked-paper.md)替换。外部统计必须实际复核后才可设置 review。用户明确要求以后复用某些字段时才加 remember。单图修改不会自动改变默认值。

```sh
sciplot revise Study.sciplot --request plan.json --json > preview.json
```

检查退出码和 ok。核对 steps、plots、untouched_count 及 statistics_pending。要同时预报相对上次交付的累计变化，可在请求顶层提供 `"baseline":{"directory":"First","manifest_sha256":"FIRST_DIGEST"}`，核对返回的 delivery。预演不保存工程。确认后仅提取 preview.json 的 apply_request 对象，原样写到 apply.json。

```sh
sciplot revise Study.sciplot --request apply.json --json
```

检查返回的 generation 等于预演的 proposed_generation。一组只保存一次，受影响的图各递增一次修订号。改过请求、输入、目标路径或使用旧版预演时须重新预演。待复核的外部统计允许保存在工程中，涉及它的交付仍会被阻止。保存和交付分两次完成。按[论文交付](manuscript.md)用保存回执中的 generation 固定版本。

## 异常处理

- 失败先读 reason_code、message、issues 和可能的 step 或 panel。步骤从 1 开始。修正输入后重新预演整组。
- project_conflict 且 state 为 already_current 仍返回非零。工程已等于计划结果，重开核对即可。state 为 stale 时重新取当前版本并检查差异。
- project_sync_failed 且 state 为 installed_not_synced 表示文件已替换，目录同步未确认。先重开核对摘要和存储状态。取消、超时或丢失回复后也先查看工程或已有交付，勿盲目重提。
- 保存成功后交付失败，保留工程，修正问题后用同一 generation 另选空闲输出路径。若工程已更新，先重新核对。
