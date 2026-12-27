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

- `research`：支持全部 10 项复合卡可选字段、4 项同主题/同指标去重合并可选字段、11 项正确性优先证实可选字段以及 `early_signal` 三道门早期信号对象（含 `original_date` 别名）。
- `ai_feed`：支持全部 10 项复合卡可选字段、4 项去重合并可选字段与 11 项正确性优先证实可选字段。
- `observations`：支持 `source_tier`、`published_at`、`original_date`、`verified`、`change_type`、`topic_key`、`metric_key`、`superseded_by`、`footnotes`、11 项正确性优先证实可选字段（以及既有 `comment`）。
- `predictions`：不新增上述可选字段，保持原判验真协议封闭。

### 2. 正确性优先证实字段（核心准入唯一判定依据，未证实为零）

废止旧的「核心区二手占比不超过 30%」口径，核心前五准入 100% 由五档证实状态与条件必填证据链判定；**证实状态缺失时默认按「未证实」处理，禁止进入核心前五**。

| 键名 | 含义 | 类型与允许值 | 条件必填与降级/路由规则 |
| --- | --- | --- | --- |
| `verification_status` | 五档证实状态 | 字符串枚举：`已证实`/`verified`、`部分证实`/`partially_verified`、`待验证`/`pending_verification`、`不可验证`/`unverifiable`、`已证伪`/`falsified` | 缺失默认按未证实处理禁入核心前五。仅「已证实」或「部分证实」（均须满足下方条件必填）可进入核心前五；「待验证」入催化剂/待验收栏；「不可验证」入线索池折叠；「已证伪」标红并回链修正旧结论。 |
| `evidence_links` | 独立证据链接 | 数组（至多 20 条），项为合法 HTTP(S) URL 字符串或 `{url, label?}` 对象 | 标为「已证实」或「部分证实」时均**条件必填**（至少 1 条独立证据链接，且任一条均不得与卡片自身的 `source` 相同，防自述或自引洗白；规范化比对时忽略 `http`/`https` 差异、剥离 `www.` 前缀及 query/fragment，同 host 同 path 一律按 fail-closed 判自引）；缺失或自引均自动降级，禁入核心前五。 |
| `verified_items` | 已证实项 | 公开文本字符串或字符串数组（至多 20 条） | 标为「已证实」或「部分证实」时**条件必填**；缺失时自动降级，禁入核心前五。「部分证实」卡片的动作建议仅基于已证实项。 |
| `unverified_items` | 未证实项 | 公开文本字符串或字符串数组（至多 20 条） | 标为「部分证实」时**条件必填**（与 `verified_items` 同时齐备并分段展示，明确标注不参与动作建议）；缺失时自动降级，禁入核心前五。 |
| `verification_metric` | 验证指标 | 公开文本字符串（≤ 1200 字） | 标为「待验证」时与 `verification_date`、`falsification_line` 三件**条件必填**；三件不全自动降入线索池。 |
| `verification_date` | 验证日期 | 字符串 `YYYY-MM-DD` | 合法日历日期；页面端内联 JS 按北京时间当日动态判定 `verification_date <= 当日`，无新批次次日打开时自动标注「到期需验收」。 |
| `falsification_line` | 证伪线 | 公开文本字符串（≤ 1200 字） | 记录触发证伪或推翻原判断的硬条件；「待验证」三件之一。 |
| `falsifies_id` | 回链修正目标 ID | 标识符 `[a-zA-Z0-9_-]{1,80}`（不得指向自身） | 「已证伪」卡片用于回链修正被证伪的旧研报或观察池条目。 |
| `source_accuracy` | 源历史正确率（预留） | 公开文本、0–100 有限数字或 `{rate, correct?, total?, note?}` | **仅展示，不参与准入判定**；跨批次自动记账引擎压后至二期。 |
| `verified_at` | 证实日期 | 字符串 `YYYY-MM-DD`（`<= batch.as_of[:10]`） | 记录核实完成日期。 |
| `valid_until` | 证实有效期 | 字符串 `YYYY-MM-DD` | 超过有效期（页面端按北京时间动态比对）自动标注「证实已过期 · 待复核」。 |

### 3. 三道门早期信号字段（`early_signal`，与核心前五物理隔离）

`research` 卡片可携带闭合对象 `early_signal`，用于承载转述一手调研的早期低位观察信号；该分区与核心前五物理隔离，**绝不进入核心前五、绝不修改正式观察结论**。

| 键名 | 含义 | 类型与规则 |
| --- | --- | --- |
| `source_research_type` | 来源与调研类型 | 公开文本；**第一道入池四件之一**。 |
| `core_claim` | 核心说法 | 公开文本；**第一道入池四件之一**。 |
| `price_valuation_position` | 当前价格与估值位置 | 公开文本；**第一道入池四件之一**。 |
| `independent_corroboration` | 独立侧证 | 公开文本（缺失时展示「待补独立侧证」；选 `可以小仓试` 时**必填硬校验**，缺失自动降档为 `只观察`）。 |
| `verification_metric` | 验证指标 | 公开文本；与验证日期、证伪条件共同构成**第一道入池四件之一**（可回退读取卡片顶层 `verification_metric`）。 |
| `verification_date` | 验证日期 | `YYYY-MM-DD`；**第一道入池四件必填项之一**（可回退读取卡片顶层 `verification_date`），缺失直接降入线索池；同时参与前端北京时间动态到期判定。 |
| `falsification_condition` | 证伪条件 | 公开文本；**第一道入池四件之一**（可回退读取卡片顶层 `falsification_line`）。四件不全自动降入线索池。 |
| `action_tier` | 行动三档 | 严格枚举：`只观察`/`observe_only`、`可以小仓试`/`small_trial`、`等证实再加`/`wait_for_verification`。 |
| `trial_cap` / `trial_deadline` / `trial_falsification_line` | 试仓三件（上限 / 期限 / 证伪线） | `trial_cap` 与 `trial_falsification_line` 为公开文本，`trial_deadline` 为 `YYYY-MM-DD`。选 `可以小仓试` 时须同时满足 `fundamental_floor`、`independent_corroboration` 与试仓三件（低位量化、基本面有底、独立侧证不冲突），任缺一项自动降档为 `只观察` 并写明降档原因。 |
| `fundamental_floor` | 基本面有底说明 | 公开文本（选 `可以小仓试` 时**必填硬校验**，缺失自动降档为 `只观察`）。 |
| `source_accuracy` | 源历史正确率（预留） | 仅展示，不参与准入判定。 |

### 4. 复合卡核心可选字段（10 项）

| 键名 | 含义 | 类型与允许值 | 校验规则与渲染语义 |
| --- | --- | --- | --- |
| `source_tier` | 来源等级 | 字符串枚举：`一手公告`/`first_hand`、`机构研报`/`institutional`、`二手转述`/`second_hand`、`未核实`/`unverified` | 仅作为来源元数据展示，不授予核心准入资格；未知域名与转载站默认归类为「未核实」或「二手转述」，绝不兜底判机构研报。 |
| `published_at` | 原发日期 | 字符串 `YYYY-MM-DD`（兼容同义别名 `original_date`） | 须为合法日历日期且 `<= batch.as_of[:10]`；若同时传入 `published_at` 与 `original_date`，两者必须一致。省略时按卡片 `date` 或正文明确披露日推断，并在卡片首行显式标注。 |
| `verified` | 是否已核（旧兼容布尔） | 布尔值 `true` / `false` | 严格布尔类型。当 `source_tier` 为 `未核实`/`unverified` 时禁止为 `true`。仅作旧协议向后兼容，不得绕过五档 `verification_status` 进入核心前五，且绝不由「有链接」推导。 |
| `change_type` | 变化类别 | 字符串枚举或 `null`：`新事实`/`new_fact`、`结论变更`/`conclusion_change`、`价格触发`/`price_trigger`、`红线临近`/`redline_near`、`无变化`/`none`、`null` | 仅四类有效变化进入日报首屏（且研报须通过正确性证实门）；标为 `无变化`/`none`/`null` 的卡片自动沉入资料库/归档区。 |
| `active_conclusion` | 生效结论 | 公开文本字符串（≤ 1200 字） | 通过公开语言与禁用词校验；显式填写时作为卡片唯一生效结论与首屏决策单结论行。 |
| `conflict_resolution` | 冲突裁决 | 公开文本字符串（≤ 1200 字） | 记录同指标/多口径冲突时的裁决依据；缺失时仅由当批卡片字段动态拼装，代码严禁写死历史数字常量。 |
| `trigger_price` | 触发价 | 公开文本字符串（≤ 1200 字）或有限 JSON 数字（`abs <= 1e15`，非布尔） | 记录价格触发门槛（如 `42.5` 或 `"40–43 元"`）。 |
| `invalidation_line` | 失效线 | 公开文本字符串（≤ 1200 字） | 记录观点失效或撤退红线；缺失时展示「失效线待补」，不套模板套话。 |
| `next_check_date` | 下次检查日 | 字符串 `YYYY-MM-DD` | 合法日历日期；落在未来 7 天窗口内的卡片自动纳入首屏「未来 7 天催化剂 / 到期需验收」块。 |
| `conclusion_history` | 结论变更记录 | 对象数组（至多 50 条） | 每项必填 `date`（`YYYY-MM-DD` 且 `<= batch.as_of[:10]`）与 `conclusion`（公开文本）；可选 `previous`（旧结论文本）、`reason`（变更原因文本）、`source`（合法 HTTP(S) URL）。 |

### 5. 同日同指标 / 同主题合并去重可选字段（P0-4）

| 键名 | 含义 | 类型与允许值 | 校验规则与合并语义 |
| --- | --- | --- | --- |
| `metric_key` | 同指标去重键 | 标识符 `[a-zA-Z0-9_-]{1,80}` | 同日（同 `accepted_at[:10]` 或 `date`）相同 `metric_key` 仅保留唯一一张生效卡（官方净值/高来源等级优先），其余旧口径降级为脚注并标「已被取代」，裁决文案由当批数据动态提取拼装。 |
| `topic_key` | 同主题证据链聚合键 | 标识符 `[a-zA-Z0-9_-]{1,80}` | 同日相同 `topic_key` 合并为单条证据链生效卡（分段标明各自来源等级与核验状态，合并卡整体来源等级取组内最低可信等级，仅全部段证实才为已证实，严禁整链洗白）。 |
| `superseded_by` | 已被取代标识 | 公开文本字符串（通常为取代卡 ID 或日期） | 不得指向自身 ID；若指向同窗口内另一张卡 ID，渲染时自动折叠为该生效卡下的「已被取代」历史脚注。 |
| `footnotes` | 脚注与旧口径列表 | 数组（至多 20 条） | 每项可为公开文本字符串，或对象（必填 `note` 公开文本；可选 `id` 标识符、`date` 合法日期且 `<= batch.as_of[:10]`、`label` 文本、`source` 合法 HTTP(S) URL、`status` 仅收 `已被取代`/`superseded`/`历史脚注`/`证据补充`）。 |

### 6. 向后兼容说明

- 历史批次省略上述全部字段时，`scripts/validate.py`、`scripts/merge_update.py` 与既有批次摘要计算（SHA256）保持完全一致，不改写任何 `data/*.json` 历史记录。
- 历史 45 批（及后续省略证实字段的批次）统一按未证实处理，不混入今日核心前五；个股观察池长期生效结论（观察状态、触发价、失效线）保留展示，并统一标注「历史结论待复核」及复核日期。
- 海外 AI（`ai_feed`）近 7 天渲染窗口在去重与优先排序之后执行 `[:60]` 截断；当去重后条目数超过 60 条时，页面显式展示「近 7 天共 N 条，已展示 60 条，截断 M 条」，杜绝静默丢条（接受 350 KB warning，严守 600 KB 硬门限）。
- 数值为 JSON 数字。运算符支持 >、>=、<、<=、==，绝对容差只放宽预期边界。证伪条件优先且不放宽。相同公司、指标、单位、期间下取最终优先，再取披露时间和 ID 最大者。缺事实或阶段性事实不判成功，到期仍不足则无法验证。更正和撤销均终止旧记录。评价是追加事件，不是投资建议。
- 提交人不能提供时间证明。系统记录 accepted_at；部署成功回执关联首次可见预测、数据提交与 Pages 运行。事实必须有合法 HTTP(S) 来源，且不同批次并满足 accepted_at ≤ 首次发布 < 公开披露 ≤ 验证期限。脚本检查链接格式，不请求网页或独立核对披露时间。可选复核文件 scripts/disclosures.json 将 digest(完整已入库 observation) 映射到 disclosed_at。没有对应条目时按上述条件裁定；有条目但时间不符则无法验证。复核不能绕过时间或来源检查。
- 通过 Git 编辑 data/companies.json，按数组顺序展示。每家公司使用唯一 id、name 与 metrics（2–3 个不同的指标名称，与 observations.metric 精确匹配）。active 默认为 true；设为 false 可移出观察池并保留历史。v1 原字段锁定。删除或停用前请同步清理引用该公司的 highlights。邮件不可修改公司配置。
