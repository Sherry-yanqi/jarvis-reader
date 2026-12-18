# 工单回执草稿

任务编号：Jarvis-Task-Grok-20261218-ReaderV22Upgrade

已完成代码与内容修改，待提交 Draft PR 和人工验收；未推送 main、未合并、未发送邮件。

## ChatGPT 审核意见与问题清单

已单独列在 [完整审核报告](reader-v22-audit.md) 与 [Draft PR 正文](reader-v22-pr.md)。主要问题是节点正文丢失、历史买入意见与当前等待判断冲突、重复及截断、缩写和灯号断句，以及无行情刷新链路。另保留财务数值口径冲突待原始公告核实，不声称已认证所有数据真实准确。

## 改动文件

- data/companies.json、research.json、observations.json、ai_feed.json：189 处字段清洗；新增 3 个观察对象。
- data/prices.json：独立行情缓存，本机网络失败，当前无实盘报价。
- scripts/build.py、templates/index.html.tmpl：全文节点、历史标识、三色语义、报价及 SVG。
- scripts/fetch_prices.py：标准库双源、完整收盘过滤、30 日序列、失败回退及原子写入。
- scripts/publish.py、.github/workflows/daily-report.yml：价格参与发布判定与定时刷新。
- scripts/validate.py：新增语言门禁与精确内容哈希过渡。
- tests/test_reader_v22.py、tests/test_v21.py：新增回归验证，观察池数量断言动态化。
- .github/workflows/reader-checks.yml：准备 PR 上的 pytest、validate、构建及行情抓取证据。
- docs/reader-v22-*、docs/evidence/*：审核、改写对照、PR 正文及实际渲染片段证据。

## 测试与效果

unittest 49 项通过；静态页面 269,748 bytes；全量内容检查通过。完整历史校验在临时提交上执行，结果见 evidence/validate-local.txt。pytest 未运行成功：未安装且包安装网络被拒绝，不以 unittest 冒充 pytest。

宁德卡片“每季紧盯”仅出现 1 次；历史节点按日期显示，展开可见完整事实与结论；旧买入说法有历史警示。紫金旧的新增跟踪与反方排雷研究均可从新卡片访问。板块组合报价逐证券独立显示。见 [实际构建片段](evidence/reader-v22-cards.html) 和 [检查结果](evidence/render-checks.json)。

## 尚未完成的验收条件

1. GitHub 写操作因审批策略 never 被拒绝，无法创建远程分支和 Draft PR；无 PR 链接。
2. pytest、CI 与真实在线行情尚未验证；当前 21 个证券均网络失败，生产缓存无模拟价格。
3. 浏览器启动被 socket 权限限制，无截图，改附实际 HTML 片段。
4. 本回执为可转发草稿，未调用邮件发送工具。

全量 `scripts/validate.py` 已在可写临时检出的已提交状态通过（exit 0）；共享工作区因 `.git` 只读无法提交，直接执行会按原门禁报告 `uncommitted data`。交付补丁应用并提交后即可运行相同校验。
