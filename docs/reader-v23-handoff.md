# Jarvis-Task-Grok-20261218-ReaderV23DecisionLoop

本地分支：`feat/reader-v23-decision-loop`。未推送、未合并、未发布；v3.html 不变。按本次环境说明，由外部独立复核、截图、推送并创建 Draft PR；本次不发邮件。

## 实现

- companies.decision 为唯一生效决策；首页、观察池、相关核心投研共享读取。收盘价只读取 prices 缓存，A/H 分别显示；紫金只为 A 股设 24 元门槛，H 股不套用。
- 七组冲突/占位已整改；旧投研保留历史文本并标记 2026-12-18 替代日期。
- 固定四类审批单；卡片先显示空仓/持仓动作、距离、检查事项，再显示买入与退出条件，底色和历史折叠。
- 明确门槛显示静态距离条。没有价格型红线则写“无明确价格”，不从经营指标编造价格。48h 开关按浏览器当前时间计算，关闭恢复原展开状态。
- 财务字段以工单所给 Gemini 口径整改，结构化数值跨 observations / companies / research 检查，精度不足、冲突、依据超过 90 天都阻止价格买入审批。
- 新增三只 ETF 及京沪高铁的自动抓取对象，修复 5 开头 ETF 误识别为深市问题。
- 生产 receive 强制验签；缺少密钥、签名失败、格式或体积异常中止，工作流不生成部署产物。旧版未验签收信入口明确拒绝执行。

## 必须如实保留的限制

1. 当前网络环境四个新增行情请求均返回 URLError（两个行情源都失败），已写入 prices.errors。页面显示“行情暂缺”，ETF 显示“净值待补”。未伪造收盘价、净值、日期或溢折价。外部需在可联网环境运行 `python3 -m scripts.fetch_prices` 后核验四项行情再验收。当前没有可靠净值源，因此尚无溢折价数值。
2. 工单未附 Gemini 查到的具体官方公告 URL。本地未重新核验官方原文；新增财务记录明确标注工单来源与具体公告链接待补，不可把巨潮首页当作已定位原文的证明。
3. 尚未执行 390×844 浏览器交互验收与截图；由外部执行如下验收：首屏四类审批单、招商银行展开后前三行/距离条、开关前后无变化卡片折叠、三个 ETF 与京沪高铁行情。检查无横向溢出、控制台错误，记录浏览器与时间。
4. 页面约 426 KB，在既有 500 KB 硬上限内，触发 350 KB 体积告警；保留完整财务事实与历史所致。

## PUBLIC_REVIEW_KEY 配置与切换

当前实现是 HMAC-SHA256 共享密钥；键名虽为 PUBLIC_REVIEW_KEY，它并非可公开的非对称公钥。绝不可写入仓库、截图或回执。

1. 在安全环境生成至少 32 字符的高强度随机共享密钥。
2. GitHub 仓库 Settings → Secrets and variables → Actions → New repository secret，名称 `PUBLIC_REVIEW_KEY`。同时检查 `REPORT_SENDER`、`GMAIL_USER`、`GMAIL_APP_PASSWORD`。
3. 在发件端通过独立安全配置使用同一密钥。签名为 `HMAC-SHA256(key UTF-8, REPORT_SENDER UTF-8 + LF + 原始 JSON 附件字节)` 的十六进制字符串，邮件头为 `X-Jarvis-Signature`；主题 `[Jarvis-Reader-v2.1]`，附件 `jarvis_update.json`、MIME `application/json`。
4. 配置 Actions variable `READER_VERSION=v2`。合并与发布必须等待宪睿当次确认；本次不操作。
5. 配置完成前：保留既有 Pages 部署，暂停接收/发布新内容。不要回退到无签名模式。配置后先验证缺少密钥/错误签名都会失败且上一版页面保留，再用正确签名测试。
6. 若需要重新发布已提交页面，可在配置密钥并获得发布确认后使用 workflow_dispatch 的 replay；v2 replay 也经过工作流密钥门禁。

本地无法查询 GitHub Secrets 是否已配置，不作已配置的断言。

## 后续 Draft PR / 回执

PR 应列明行情联网补齐、官方公告精确链接与手机截图的实际验收状态。回执只能**新建邮件**，主题 `[Jarvis-Feedback] Jarvis-Task-Grok-20261218-ReaderV23DecisionLoop`，不得回复任务线程，不带 In-Reply-To / References。附真实 Draft PR 链接、测试结果、本配置说明与四类手机截图；未完成项如实列出。严禁直接合并 main 或推线上。

## 本地验证结果

- `python3 -m unittest discover -s tests -v`：56 项全部通过（34.385 秒），日志见 `docs/evidence/reader-v23-unittest.txt`。
- `python3 -m scripts.build`：通过，生成 `dist/index.html`，426,382 字节。
- `python3 -m compileall -q scripts tests`、`git diff --check`：通过。
- 当前内容禁词/公开信息检查、所有结构化财务一致性检查、已提交历史审计：通过。
- `v3.html` 与 HEAD 逐字节一致。
- 当前数据尚未提交，完整 `scripts.validate` 的末尾“uncommitted data”检查需待外部提交后执行；已为本次精确数据迁移加入与既有机制一致的快照白名单，未放宽其他历史不可变规则。
