# 实施进度

## 开发方式与提交里程碑

这是个人项目，按里程碑与编码 Agent 结对开发。作者提出实际科研场景，决定界面取舍并审查验收结果。编码 Agent 参与实现、评测和回归验证。最早可见的提交 `8f0dec8` 已包含一套通过本地验收的工作流，因此在这条提交之前的具体修改顺序只能参考下方记录。

- **先跑通公开案例。** `9315500` 打包已有实验与无密钥入口，读者可以先检查实际报告。[公开样例](../examples/public-traffic-class-weight/example-report.md)
- **留下对照结果。** `e80cf81` 收录当时的科研诊断评测。后续审计标明了数据集、模型版本和实测分母。[评测记录](EVALUATION.md)
- **把建议连回真实实验。** `b09e405` 关联验证计划、复跑和判读。`20c5c67` 用工具记录回放 Goal，并加入可展开的复盘轨迹。
- **复用已有实验。** `cdffa31` 加入运行历史、设回参照和重复配置检查，使同配置实验能回溯到已有结果。

## 科研工作台改造

### M1 · 项目目录和自动导入

- 用默认 PostgreSQL 镜像在独立项目 runreview-research-acceptance 上启动 Compose，迁移通过。Edge 用 `RUNREVIEW_WEB_URL=http://127.0.0.1:8794`、`RUNREVIEW_BROWSER_CHANNEL=msedge` 和 `RUNREVIEW_E2E_WORKSPACE_PARENT` 指向该栈挂载目录，执行 `npm run test:e2e -- tests/research-workspace.spec.ts`，1 项通过。用例在浏览器连接已有目录、初始化三个子目录，分别等待第一次与第二次实验自动发现，再生成对照报告。
- 用公开 Digits 实际训练并执行 `python scripts/generate_digits.py --output experiments --only forest-leaf5 --tracking-uri sqlite:///tracking.db`。MLflow autolog 写入 SQLite，训练结束后从完成的 MLflow run 导出 run.json 和 predictions.jsonl。输出为 450 样本，准确率 95.1111%。
- Python 单测验证初始化不会覆盖现有项目说明，JSON/CSV 能映射到同一运行契约。导入器以宿主授权的父目录为入口，目录内实验使用 Watchdog 信号和周期重扫。已导入的运行保持原有幂等规则。

### M2 · 指标与论文对照

- Python 非 PostgreSQL 测试已通过 29 项，包括宏平均和支持数加权的区别、分子分母、低样本、缺失预测、指标定义冲突与论文口径校验。
- 隔离栈使用 Digits 逐样本预测，比较相同划分的 `forest-leaf5` 与 `forest-full`。准确率 428/450 → 433/450，+1.11 pp。论文第 5 页 Table 2 报告 97.30%，本项目为 96.22%，报告给出 -1.08 pp 的参考差值，说明论文是 70/30 划分五种子、项目是 75/25 单次划分。

### M3 · 引用论文的真实诊断

- 在 8794 独立栈用 `scripts/prepare_research_demo.py` 准备 `digits-study` 和 `digits-unrelated`，运行 `scripts/smoke_research.ps1`。对应报告 ID 为 `3ee9ef29-55d1-4a0e-b5b5-5b98ac1b4747` 和 `8a1f39e9-e73e-4a8d-8438-ea16c592aa99`。
- `qwen-plus` 运行 2 次生成请求，记录 10,004 输入和 457 输出 Token。`text-embedding-v4` 冷索引和查询累计 21 次、13,239 Token。诊断使用混合检索，从带页码的论文正文生成 1 条单变量验证方案，引用第 11 页。只有几何论文时，返回证据不足，建议数为 0。
- 人工复核发现第一版建议将论文关于标签噪声的讨论迁移到当前错分，实验没有标记数据噪声。后续用评测分别统计程序确认的原文引用和人工判读的主张支持程度。LangGraph 负责调查图控制流，Worker 按检查点与租约恢复整个调查阶段。

### M4 · 项目上下文、Mem0 与 Wiki

- 研究设定与 Markdown 笔记从项目目录读取，网页保存写回文件。版本按内容保存，提交时快照随报告冻结，旧版本能在项目目录 `project/revisions/` 找到。并发编辑旧版本返回 409。
- 在新 Compose 卷上的真实 Mem0 OSS 接口实测确认、读取、独立档案隔离和删除。已配置 `text-embedding-v4`，测试内容使用公开示例。Edge 流程验证同一偏好在分类和问答项目可复用，第二个浏览器档案无法读取或改写，Wiki 方法卡写在所属项目的 `project/wiki/`。

### M5 · 科研诊断评测实测

- 运行 `python evals/research.py --split development` 和 `--split holdout`，在 `qwen-plus` 和 `research-prompt-v2` 上各跑纯规则、固定清单和 LangGraph。已生成开发集 2 场景、保留集 3 场景的 15 份结果，版本 `research-cases-v1`。`artifacts/research-eval-development.json` 与 `artifacts/research-eval-holdout.json` 保存结果和对应判读。
- 保留集证据召回为纯规则 5/10，固定清单与 LangGraph 均 10/10。后两组生成 Token 13,207 和 17,864，均发生 1 次结构或引文校验降级。公开问答样例的忠实度从 3/5 到 2/3，无依据断言从 2/5 到 0/3，含一条未标注的候选陈述。
- 保留集各有 1 条建议的引文能在原文定位，逐条判读认为均不足以支撑特定参数机制。可验证性分别为 0/1 和 1/1。固定清单的待核实断言为 0/2，LangGraph 为 2/3，后者误用显著性描述并写反叶节点最小样本数的约束方向。判读由 Codex 对照公开论文和预测文件完成，尚无独立人工复核。
- 在隔离的 PostgreSQL 17 和 pgvector 环境运行全部 Python 测试，37 项通过，覆盖 Worker 恢复、迟到写入、重复导入、旧报告和规则版本、分类及问答复算。

### 最终验收与部署

- 8795 从新 PostgreSQL 卷启动并执行全量迁移。Edge 通过两个科研用例，覆盖首次连接、第二次实验自动出现、论文报告值和参考差值、PDF 页码定位、Wiki 保存、独立浏览器档案、跨项目偏好、逐陈述问答与评测页。一次真实诊断结构校验降级，另一次运行生成合格引用并完成全链路；成功回放保存在 `artifacts/research-browser-final/`。旧版浏览器验收另有 3 项通过。
- 在原 8787 入口升级成功，备份位于 `artifacts/research-backup/runreview-before-research.dump`。原报告 `7f372be5-b61d-4645-ae40-2fbf1dfe15c3` 的 JSON 内容和升级前一致。再次连接 Digits 演示目录后，5 个实验的运行 ID 完全一致。
- 8787 的真实 Digits 诊断 `34305f19-2317-4722-9305-d902e3bdb7e0` 使用 qwen-plus 与混合检索，建议引到原文第 7 页，PDF 返回 HTTP 200。复现方法对照 `a89cad58-c864-4e31-8433-5c316dcd4c53` 的测试划分可比较。问答报告 `e809a3f8-d4ea-40fa-8cf4-f633fd121eb6` 可逐条查看陈述。开发集和保留集实测均已出现在 8787 的评测页。

## M1 · 实验导出、比较与规则报告

T01–T07 已验收。六次公开 digits 训练导出实验快照、划分指纹和逐样本预测。导入时核对文件校验和、样本 ID、预测行数和指标复算。比较与报告共享证据模型。

已运行 `python -m pytest -q`，13 项通过。也运行了以下命令，其中 `python` 指已安装本项目与开发依赖的解释器。

```text
python scripts/generate_digits.py
python -m runreview.cli compare artifacts/digits/forest-leaf5 artifacts/digits/forest-full --format text
python -m runreview.cli compare artifacts/digits/forest-full artifacts/digits/forest-other-split --format text
```

同划分的两个随机森林准确率从 95.1111% 到 96.2222%，类别 1 和 5 的召回触发阈值。不同划分只显示冲突及来源。

## M2 · PostgreSQL 可恢复复盘

T08–T14 已验收。对本机独立 PostgreSQL 17 容器运行 `python -m alembic upgrade head`，然后设置 `RUNREVIEW_TEST_DATABASE_URL` 指向已迁移的测试库，执行 `python -m pytest -q`，16 项通过。

- 同内容的重复导入复用运行 ID，变更同 ID 的内容返回 409。两个并发提交分别返回 202 和 200，复用同一个复盘 ID。
- 在独立 Worker 进程完成比较检查点后结束该进程。新进程在租约过期后接手，比较证据仍一致，报告发布事件只有一个。
- 单独让旧 Worker 迟到，租约代次检查拒绝写入。数据库检查同一个复盘 ID 下恰有一份报告。

## M3 · 工作台与证据调查

T15–T21 的本地验收已通过。工作台完成了项目创建、实验导入、范围判定、证据详情、审核和轮询。生产构建已通过。实际 Edge 中运行 `npm run test:e2e`，普通调查与不可比路径通过。使用 `fake-timeout` 配置又单独运行了导入、查看规则降级报告和审核用例。

Python 测试分别覆盖有效工具结果、越权或错误证据、修正一次和超时降级。
通过模拟 HTTP 传输调用实际 OpenAI SDK，另行验证了工具结果回传、用量解析和超时降级。两项测试均未发出供应商请求。

## M4 · 定时、规则版本与三组评测

- 原生 PostgreSQL 和独立容器均实跑完整测试，各通过 **25 项**。容器测试包含进程终止与租约接管、旧 Worker 被拒、规则版本切换、历史报告读取、定时去重和零新增零调用。
- 加入两项 SDK 传输测试后，对 PostgreSQL 17 的新 schema 执行 `python -m alembic upgrade head` 和 `python -m pytest -q`，最终 **27 项**通过。
- 从新数据库用 `docker compose up --build --wait --wait-timeout 120` 启动。DB 和 API 健康，迁移成功退出，Worker 与 Web 已启动。实际 Edge 对容器工作台运行 **3 项**浏览器验收，覆盖导入、证据、审核、不可比、规则保存和自动入队。
- `python evals/run.py --provider fake` 跑完 **24 个场景 × 3 个模式**。容器保留集也独立跑通 16 个场景。实测数字及复现命令见 [评测记录](EVALUATION.md)。
- 浏览器录制轨迹位于 `artifacts/verification/browser-demo.zip`。可用 `npx playwright show-trace` 回放。报告截图位于 `artifacts/verification/report.png`。
- 在默认 Compose 项目的公开 Digits 演示中，专用 Worker 写入比较检查点后被终止。正常 Worker 接手并生成唯一报告，重启前后的比较证据逐字段相同，网页时间线包含「新 Worker 接管」。本机演示地址与验收数据在 `artifacts/verification/recovery.json`。
- 当时未配置真实模型，真实模型评测随后在下节完成。

## 报告结构和真实模型接入

- 已在 PostgreSQL 隔离测试库通过 30 项测试，并部署生产工作台。模型结构使用实验清单的有向图，旧运行的内容哈希及旧报告仍可读取。新的指标总结可从复盘报告打开证据。
- `docker compose exec -T api python scripts/seed_demos.py --live-report` 已训练和导入 Digits、Wine、Diabetes 样例。真实 Digits `7f372be5-b61d-4645-ae40-2fbf1dfe15c3` 发布了调查报告。浏览器核对了 `qwen-plus` 编排、分类树集成组件的待验证标记和配置证据。
- 使用 `qwen-plus` 实跑保留集，分别保存 v2 首跑与 v3 的工具预算修正结果。浏览器已打开「Agent 评测」，确认两次实测和 24 个合成场景可查看。详细结果见 [评测记录](EVALUATION.md)。
