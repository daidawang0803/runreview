# 本地演示

## 导入、调查与审核

按 [README](../README.md) 生成数据并启动服务。导入 `forest-leaf5` 和 `forest-full`，提交复盘，点开类别 1 的召回率查看原始运行字段。查看 Agent 补充的 `min_samples_leaf` 变化，再标记已审核。重新加载浏览器能读到同一版本的报告和审核状态。

## 恢复与旧 Worker

在隔离测试栈运行真正的 Worker 进程测试。测试在数据库确认了比较检查点后结束进程，等租约过期再重启 Worker。断言报告发布一次、比较证据保持一致，并测试迟到进程的写入被拒。

```text
docker compose -p runreview-tests up -d db migrate
docker compose -p runreview-tests run --rm -e RUNREVIEW_TEST_DATABASE_URL=postgresql+psycopg://runreview:runreview@db:5432/runreview api python -m pytest -q tests/test_postgres.py -k "process_restart or old_worker or interruption"
docker compose -p runreview-tests down
```

## 定时与版本对照

1. 为演示开一个新项目，修改两份清单里的 `project_id`，保留预测文件和校验和。
2. 先导入基线，在「规则与调度」把检查间隔设成 5 秒。刷新后可见上次创建数为零。随后导入候选，无需提交复盘，任务会出现在「复盘记录」。
3. 打开报告，确认对应的规则版本。把感兴趣的切片阈值从 0.02 调到 0.06 保存为新版，再手动复跑同一实验对。旧报告仍能查看旧规则。

浏览器演示可以运行 `npm run test:e2e -- --trace on` 录制。使用 `npx playwright show-trace <trace.zip>` 查看实际页面、点击路径和网络响应。测试轨迹生成在 `web/test-results/`。
