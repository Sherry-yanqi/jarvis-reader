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

- research 使用必填字段 `id` `date` `title` `fact` `meaning` `condition` `source` `companies`（观察池 ID 数组），并支持下方「卡片可选字段（P0 与复合卡预留）」。
- ai_feed 使用必填字段 `id` `date` `title` `category` `summary` `source`（分类见页面），并支持下方「卡片可选字段（P0 与复合卡预留）」。
- predictions 使用 `prediction_id` `company` `original` `metric` `unit` `period` `operator` `threshold` `tolerance` `falsify_operator` `falsify_threshold` `deadline`。更正另加 `supersedes_id`；撤销仅 `prediction_id`、`supersedes_id`、`withdrawal`（理由）。为防止伪造时间证明，`predictions` 继续禁止输入 `published_at`、`accepted_at`、`created_at`。
- observations 使用必填字段 `id` `company` `metric` `unit` `period` `value` `stage`（`interim` / `final`）`disclosed_at` `source`。可加 `comment`（须与证据一起显示为未独立核验）及下方来源/变化/去重可选字段。`source` 是公开网址。

## 卡片可选字段（P0 与复合卡预留）

以下字段全部为**可选字段**；不携带这些字段的历史批次与历史测试样例 100% 向后兼容通过。携带时执行严格封闭 schema 校验（未知键一律拒绝，所有文本字段均通过禁用词、邮箱、个人持仓/隐私词与 Gmail 跳转链接检查）。

### 1. 适用位置

- `research`、`ai_feed`：支持全部 10 项复合卡可选字段及 4 项同主题/同指标去重合并可选字段（含 `original_date` 别名）。
- `observations`：支持 `source_tier`、`published_at`、`original_date`、`verified`、`change_type`、`topic_key`、`metric_key`、`superseded_by`、`footnotes`（以及既有 `comment`）。
- `predictions`：不新增上述可选字段，保持原判验真协议封闭。

### 2. 复合卡核心可选字段（10 项）

| 键名 | 含义 | 类型与允许值 | 校验规则与渲染语义 |
| --- | --- | --- | --- |
| `source_tier` | 来源等级 | 字符串枚举：`一手公告`/`first_hand`、`机构研报`/`institutional`、`二手转述`/`second_hand`、`未核实`/`unverified` | 中英文严格映射到四类规范等级，按四类分开计数与排序；二手转述默认折叠进线索池，不占核心研报前五（除非 `verified=true` 或 `change_type` 为 `结论变更`）。 |
| `published_at` | 原发日期 | 字符串 `YYYY-MM-DD`（兼容同义别名 `original_date`） | 须为合法日历日期且 `<= batch.as_of[:10]`；若同时传入 `published_at` 与 `original_date`，两者必须一致。省略时按卡片 `date` 或正文明确披露日推断，并在卡片首行显式标注。 |
| `verified` | 是否已核 | 布尔值 `true` / `false` | 严格布尔类型。当 `source_tier` 为 `未核实`/`unverified` 时禁止为 `true`。每卡首行显式标注「已核 / 未核」。 |
| `change_type` | 变化类别 | 字符串枚举或 `null`：`新事实`/`new_fact`、`结论变更`/`conclusion_change`、`价格触发`/`price_trigger`、`红线临近`/`redline_near`、`无变化`/`none`、`null` | 仅四类有效变化（新事实、结论变更、价格触发、红线临近）进入日报首屏决策单；标为 `无变化`/`none`/`null` 或四类皆无的卡片不进日报首屏，自动沉入资料库/归档区。 |
| `active_conclusion` | 生效结论 | 公开文本字符串（≤ 1200 字） | 通过公开语言与禁用词校验；显式填写时作为卡片唯一生效结论与首屏决策单结论行。 |
| `conflict_resolution` | 冲突裁决 | 公开文本字符串（≤ 1200 字） | 记录同指标/多口径冲突时的裁决依据，在卡片决策框展示。 |
| `trigger_price` | 触发价 | 公开文本字符串（≤ 1200 字）或有限 JSON 数字（`abs <= 1e15`，非布尔） | 记录价格触发门槛（如 `42.5` 或 `"40–43 元"`）。 |
| `invalidation_line` | 失效线 | 公开文本字符串（≤ 1200 字） | 记录观点失效或撤退红线，在首屏决策单与卡片决策框展示。 |
| `next_check_date` | 下次检查日 | 字符串 `YYYY-MM-DD` | 合法日历日期；落在未来 7 天窗口内的卡片自动纳入首屏「未来 7 天催化剂」块。 |
| `conclusion_history` | 结论变更记录 | 对象数组（至多 50 条） | 每项必填 `date`（`YYYY-MM-DD` 且 `<= batch.as_of[:10]`）与 `conclusion`（公开文本）；可选 `previous`（旧结论文本）、`reason`（变更原因文本）、`source`（合法 HTTP(S) URL）。 |

### 3. 同日同指标 / 同主题合并去重可选字段（P0-4）

| 键名 | 含义 | 类型与允许值 | 校验规则与合并语义 |
| --- | --- | --- | --- |
| `metric_key` | 同指标去重键 | 标识符 `[a-zA-Z0-9_-]{1,80}` | 同日（同 `accepted_at[:10]` 或 `date`）相同 `metric_key` 仅保留唯一一张生效卡（官方净值/高来源等级优先），其余旧口径降级为脚注并标「已被取代」，保证同日同指标重复卡数为 0。 |
| `topic_key` | 同主题证据链聚合键 | 标识符 `[a-zA-Z0-9_-]{1,80}` | 同日相同 `topic_key` 合并为单条证据链生效卡（展示叙事、订单、降温公告、结论是否变更等维度），其余关联条目转为脚注与锚点别名。 |
| `superseded_by` | 已被取代标识 | 公开文本字符串（通常为取代卡 ID 或日期） | 不得指向自身 ID；若指向同窗口内另一张卡 ID，渲染时自动折叠为该生效卡下的「已被取代」历史脚注。 |
| `footnotes` | 脚注与旧口径列表 | 数组（至多 20 条） | 每项可为公开文本字符串，或对象（必填 `note` 公开文本；可选 `id` 标识符、`date` 合法日期且 `<= batch.as_of[:10]`、`label` 文本、`source` 合法 HTTP(S) URL、`status` 仅收 `已被取代`/`superseded`/`历史脚注`/`证据补充`）。 |

### 4. 向后兼容说明

- 历史批次省略上述全部字段时，`scripts/validate.py`、`scripts/merge_update.py` 与既有批次摘要计算（SHA256）保持完全一致，不改写任何 `data/*.json` 历史记录。
- 渲染阶段（`scripts/build.py`）对未显式填报新字段的历史与当日真实卡片按来源域名、正文日期、口述标记及核心主题/指标规则做只读推断，确保现有数据无需回写即可呈现 P0-1 首屏决策单、P0-2 归档沉降、P0-3 二手隔离与 P0-4 同日去重合并效果。
- 数值为 JSON 数字。运算符支持 >、>=、<、<=、==，绝对容差只放宽预期边界。证伪条件优先且不放宽。相同公司、指标、单位、期间下取最终优先，再取披露时间和 ID 最大者。缺事实或阶段性事实不判成功，到期仍不足则无法验证。更正和撤销均终止旧记录。评价是追加事件，不是投资建议。
- 提交人不能提供时间证明。系统记录 accepted_at；部署成功回执关联首次可见预测、数据提交与 Pages 运行。事实必须有合法 HTTP(S) 来源，且不同批次并满足 accepted_at ≤ 首次发布 < 公开披露 ≤ 验证期限。脚本检查链接格式，不请求网页或独立核对披露时间。可选复核文件 scripts/disclosures.json 将 digest(完整已入库 observation) 映射到 disclosed_at。没有对应条目时按上述条件裁定；有条目但时间不符则无法验证。复核不能绕过时间或来源检查。
- 通过 Git 编辑 data/companies.json，按数组顺序展示。每家公司使用唯一 id、name 与 metrics（2–3 个不同的指标名称，与 observations.metric 精确匹配）。active 默认为 true；设为 false 可移出观察池并保留历史。v1 原字段锁定。删除或停用前请同步清理引用该公司的 highlights。邮件不可修改公司配置。
