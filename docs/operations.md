# 人工切换与恢复

## 冻结点与信任边界

见 [迁移核对](migration.md) 的 v1-backup 完整提交及文件摘要。可用
`git branch v1-backup 490ef57381699df00cc30f200f785c0acec78adc`
在其他检出重建本地引用。原始工作流、入口和页面均可通过该提交只读提取。
原版曾直接配置账户，禁止把旧配置或原始邮件复制到公开日志、PR 或新提交。
公开仓库中的 data 也是公开内容，独立人工审核必须覆盖完整 JSON，包括链接与历史文本。
不得将真实账户、交易或未获公开批准的数据发送给工作流。关键词拦截不能替代人工审核。

v1 每小时第 23 分钟在 main 查收 HTML。v2 延用同一时段、并发组和 Pages Actions。
[GitHub 的触发限制](https://docs.github.com/en/actions/how-tos/write-workflows/choose-when-workflows-run/trigger-a-workflow)
意味着不能依赖 GITHUB_TOKEN 推送触发另一个 push 工作流。当前运行直接上传、部署并写回执。
只允许 main 单写者部署，禁止强推、外部部署器和绕过审查直接改 data、脚本、工作流或证据映射。
需要完整 Git 历史和允许受控 Actions 快进提交的分支规则。

## 合并之前

1. 保持 READER_VERSION 未设置或 v1。先在 GitHub Secrets 核实 GMAIL_USER 和 GMAIL_APP_PASSWORD，包括 github-pages 环境的覆盖项。新工作流把旧版明文账号改为 Secret，**未配置前不要合并**。
2. 复核增量协议、公开内容、冻结后 v1 新增资料和源链接。切换前把冻结点之后需要保留的新资料通过审核过的增量补齐；不能用历史资料回填前瞻预测。核准合并与核准上线是两个独立操作。
3. v2 另需 REPORT_SENDER（精确单一地址）。PUBLIC_REVIEW_KEY 为可选项（至少 32 字符的高熵独立密钥）。仅受信审核人和接收端持有密钥，AI 不能持有。先在隔离环境核对App Password、Git 写权限和 Pages 环境规则。

## 邮件与上线

使用 [增量协议](contract.md)。主题精确为 `[Jarvis-Reader-v2.1]`，唯一附件 jarvis_update.json，
application/json，最多 128000 字节，整封最多 240000 字节。
默认不需要自定义邮件头。未配置密钥或密钥为空时，依靠 From、主题、附件、大小和封闭契约过滤；From 可被伪造，无法证明发件人身份。仅在发送端支持签名时设置密钥。配置后每封邮件必须有唯一且有效的签名，缺失或不匹配都会拒收。签名头 X-Jarvis-Signature 的值为
`hmac.digest(key.encode(), sender.encode() + b"\n" + original_bytes, "sha256").hex()`。
不要改变签名后的 UTF-8 字节。From 仅做名单匹配，认证依赖 MAC。未通过的邮件保留未读，由管理员隔离。
相同内容重放不会重复入库。检查数据提交后才置已读，部署失败不必重发邮件。

获批后等待进行中任务结束、清空待跑旧任务，核对 main，准备好带真实 as_of 的首批审核数据，
将仓库变量 READER_VERSION 设为 v2，手动运行 main 的 Update daily report（replay 关闭）。
未收到首个快照不部署。新路径不写根 index.html，仅向独立空目录写 index.html。
无论切换还是回滚，禁止重跑历史版本的 Actions，始终从当前 main 新建运行。

## 重发、证据与回滚

- received 表示收件、契约与已启用的签名检查通过。data committed 表示批次哈希、接受时间、记录及评价一次快进成功。
  每次提交前刷新远端，竞争失败从赢家版本重读重验，三次冲突或代码变更则停止。
- 上传后再次确认候选仍为 main。部署成功才记录 receipts，包括运行 ID、页面 SHA256、源版本、实际展示的预测及其批次首次入库提交。首次成功以确认时间为保守上界。回执写入冲突时不可推定发布资格。
- 页面显示构建时最后一次已确认的成功时间；静态页面无法预知自身部署完成时间。当前部署以 Actions 和回执为准。部署或写回失败时从 main 手动运行 replay=true，跳过 Gmail；无新批次但缺失回执也会在后续正常运行重试。若已有更新，则重建最新版本，禁止部署过期制品。
- 回滚时等待运行结束，将变量改为 v1，手动 main + replay=true，原样重发 main 根目录保留的最新 v1 页面。后续恢复 HTML 收件。保留全部 JSON 和回执，不回退 Git 历史。再次开启 v2 若无新数据，用 replay=true 重发。
- 线下验证使用临时裸仓库和两份独立克隆，模拟 Gmail 和部署成败；不接触生产邮件、Pages 或真实密钥。生产端到端演练需要另行获批。
