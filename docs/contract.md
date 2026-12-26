# 增量协议

仅接受 UTF-8 JSON 对象。示例为一次明确报告没有重要变化的快照。

```json
{"batch_id":"daily-001","as_of":"2026-01-02T10:00:00Z","highlights":[],"partial":false,"market_date":"2026-01-02","session":"交易日"}
```

时间使用 UTC 秒，日期用 YYYY-MM-DD。必填 batch_id、as_of；其余可选。
highlights 至多三个观察池或研究、AI 条目 ID。较新快照替换置顶，缺 partial 时状态未知。
可选对象 `sync_coverage` 用于汇报近窗口 `[Jarvis-Sync]` 源转包覆盖度：必填非负整数 `expected_sources`、`packaged_sources`（`0 <= packaged_sources <= expected_sources`），可选 `window_hours`（默认 24，范围 1–168）、`as_of`（UTC 秒且不晚于批次 `as_of`）、`missing_sources`（公开短标识数组，长度不超过缺口数）。旧批次省略该字段时兼容通过，页面显式标出近 24 小时源转包覆盖度未提供、无法确认，不得误报无缺失。
行情日期单调不退，session 只收交易日、周末休市、节假日休市。规范 JSON 排序键、紧凑分隔符、ASCII 转义后计算 SHA256。
记录数组字段如下，除注明外全必填，ID 全局唯一。个人账户等非公开内容不得输入。

- research 使用 id date title fact meaning condition source companies（观察池 ID 数组）。
- ai_feed 使用 id date title category summary source。分类见页面。
- predictions 使用 prediction_id company original metric unit period operator threshold tolerance falsify_operator falsify_threshold deadline。更正另加 supersedes_id；撤销仅 prediction_id、supersedes_id、withdrawal（理由）。
- observations 使用 id company metric unit period value stage（interim / final）disclosed_at source。可加 comment，须与证据一起显示为未独立核验。source 是公开网址。
- 数值为 JSON 数字。运算符支持 >、>=、<、<=、==，绝对容差只放宽预期边界。证伪条件优先且不放宽。相同公司、指标、单位、期间下取最终优先，再取披露时间和 ID 最大者。缺事实或阶段性事实不判成功，到期仍不足则无法验证。更正和撤销均终止旧记录。评价是追加事件，不是投资建议。
- 提交人不能提供时间证明。系统记录 accepted_at；部署成功回执关联首次可见预测、数据提交与 Pages 运行。事实必须有合法 HTTP(S) 来源，且不同批次并满足 accepted_at ≤ 首次发布 < 公开披露 ≤ 验证期限。脚本检查链接格式，不请求网页或独立核对披露时间。可选复核文件 scripts/disclosures.json 将 digest(完整已入库 observation) 映射到 disclosed_at。没有对应条目时按上述条件裁定；有条目但时间不符则无法验证。复核不能绕过时间或来源检查。
- 通过 Git 编辑 data/companies.json，按数组顺序展示。每家公司使用唯一 id、name 与 metrics（2–3 个不同的指标名称，与 observations.metric 精确匹配）。active 默认为 true；设为 false 可移出观察池并保留历史。v1 原字段锁定。删除或停用前请同步清理引用该公司的 highlights。邮件不可修改公司配置。
