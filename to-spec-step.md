<!-- local-spec-tracker:start -->
5. **本机 Spec 管理台登记**（适用于本机所有项目，独立于第 4 步的 Skill 需求索引，既有回执流程原样保留）。本机 `to-spec` 完成已获授权的 GitHub 主规格 Issue 发布后，在返回前实际调用下方本地入口。无需先启动页面。分别报告远端发布、原有索引和本地清单的结果。
   - 只登记经创建或按原身份回查核实的真实发布。草稿、普通 Issue、子工单、PR、结果不明或非 GitHub 目标均不登记。身份不明先查实，不能按标题推断或重复建单。
   - 优先用本次已核实的发布结果在内存中构造精简 JSON。顶层含 `issue`（字段 `id, number, html_url, title, state, created_at, updated_at, summary`）。使用 GitHub 返回的真实 ID、编号、原链接、标题、open/closed 和 ISO 时间。summary 仅从本次规格的问题和方案提炼一两句，不传完整正文、备注、鉴权信息或原始响应。首次发布取 created_at。已确认的重新发布另传顶层 `published_at`，取当次远端实际更新时间，不要用重试或查询时间。普通回查不算重新发布。
   - 在 PowerShell 将本次真实对象置于 `$receipt` 后执行，避免把凭据或整份响应写入磁盘。

```powershell
$priorEncoding = $OutputEncoding
try {
    $OutputEncoding = [System.Text.UTF8Encoding]::new($false)
    $receipt | ConvertTo-Json -Compress -Depth 4 | & '@PY@' -B '@ENTRY@' publish -
} finally {
    $OutputEncoding = $priorEncoding
}
```

   - 若只有已核实的主规格原链接且允许只读查询，可改用 `& '@PY@' -B '@ENTRY@' publish --url $issueUrl`，仅在确认重发时加 `--published-at $actualTime`。不要混用两次发布身份。仅使用受信任的原链接。
   - 输出 registered 表示已登记或已存在。pending 表示已发布，待下次打开或手动同步补记。manual 表示无法保存恢复信息，交付原链接以便手工补录。退出码 2、入口不可用、权限不足等都须明确报告本地未核实并保留原链接。只重试本地登记，绝不为登记重发、关闭或修改远端 Issue。
<!-- local-spec-tracker:end -->