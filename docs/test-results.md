# v2.1 离线验收

在隔离环境中运行 Python 标准库、Git 和现有 v1 Node 检查。01–17 对应需求编号。
最后的超大邮件告警由用例 14 主动触发。真实 Git 推送目标为用例隔离的本地裸仓库。
Gmail 为 mock，Pages 使用本地制品、注入故障与模拟成功回执。未在生产演练。

```text
$ python3 -m scripts.validate
$ python3 -m scripts.build
77324 bytes
$ sha256sum dist/index.html
6ea048b74036768d65a54ced0cbe6a451d914d3033bb593a9b14314048a7e250  dist/index.html
$ python3 -m unittest discover -v
test_all_invalid_acknowledged_without_publishing (tests.test_update_daily_report.PublishTests.test_all_invalid_acknowledged_without_publishing) ... ok
test_checker_failure_leaves_mail_unread (tests.test_update_daily_report.PublishTests.test_checker_failure_leaves_mail_unread) ... ok
test_ignore_unrelated_messages_without_marking_seen (tests.test_update_daily_report.PublishTests.test_ignore_unrelated_messages_without_marking_seen) ... ok
test_invalid_newest_falls_back_to_older_valid_report (tests.test_update_daily_report.PublishTests.test_invalid_newest_falls_back_to_older_valid_report) ... ok
test_publish_only_newest_then_acknowledge_older_reports_first (tests.test_update_daily_report.PublishTests.test_publish_only_newest_then_acknowledge_older_reports_first) ... ok
test_push_failure_leaves_valid_reports_unread (tests.test_update_daily_report.PublishTests.test_push_failure_leaves_valid_reports_unread) ... ok
test_check_whole_script_only_at_end_even_without_path (tests.test_update_daily_report.ReportParserTests.test_check_whole_script_only_at_end_even_without_path) ... ok
test_extra_doctype_whitespace (tests.test_update_daily_report.ReportParserTests.test_extra_doctype_whitespace) ... ok
test_truncated_html_above_size_threshold (tests.test_update_daily_report.ReportParserTests.test_truncated_html_above_size_threshold) ... ok
test_04_parallel_runners (tests.test_v21.Delivery.test_04_parallel_runners) ... ok
test_05_non_fast_forward (tests.test_v21.Delivery.test_05_non_fast_forward) ... ok
test_06_failed_deployment_retry (tests.test_v21.Delivery.test_06_failed_deployment_retry) ... ok
test_07_stale_after_new_deploy (tests.test_v21.Delivery.test_07_stale_after_new_deploy) ... ok
test_17_switch_and_rollback (tests.test_v21.Delivery.test_17_switch_and_rollback) ... ok
test_01_duplicate_mail (tests.test_v21.Rules.test_01_duplicate_mail) ... ok
test_02_batch_conflict (tests.test_v21.Rules.test_02_batch_conflict) ... ok
test_03_late_fact (tests.test_v21.Rules.test_03_late_fact) ... ok
test_08_history (tests.test_v21.Rules.test_08_history) ... ok
test_09_forged_clock (tests.test_v21.Rules.test_09_forged_clock) ... ok
test_10_period_unit (tests.test_v21.Rules.test_10_period_unit) ... ok
test_11_missing_fact (tests.test_v21.Rules.test_11_missing_fact) ... ok
test_12_authority_and_verdicts (tests.test_v21.Rules.test_12_authority_and_verdicts) ... ok
test_13_markup_url_and_limits (tests.test_v21.Rules.test_13_markup_url_and_limits) ... ok
test_14_mail_boundaries (tests.test_v21.Rules.test_14_mail_boundaries) ... ok
test_15_migrate_twice (tests.test_v21.Rules.test_15_migrate_twice) ... ok
test_16_year (tests.test_v21.Rules.test_16_year) ... ok

----------------------------------------------------------------------
Ran 26 tests in 8.819s

OK
::warning::oversize or unknown mail size
365 days, peak bytes 34892 retained 1114 1126
```

冻结数据尚无 v2 快照，离线构建时间随运行变化。此份页面含 11 个观察池条目、19 条投研和 15 条 AI 卡片。
365 天模拟每日各加 3 条短投研和 AI 记录；峰值仅代表该输入场景，非任意长度的保证。
