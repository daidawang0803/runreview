# 复盘评测记录

本文的结果来自保留的实测产物或从其中复算的计数与中位数。每段标明数据集、分组和版本。原版调查与科研工作台使用不同的案例集，两者的通过率各有自己的分母。

## 本地模拟对照

用 [`cases-v1`](../evals/cases-v1.json) 的 24 个场景运行三组对照，其中 8 个开发场景和 16 个保留场景。三组共享实验输入、规则、证据工具和事实断言。下列数值来自 `artifacts/eval-fake.json`，已从逐场景记录复算并收入[原版评测公开摘要](../evals/evidence/review-eval-v1-history.json)。这是 `fake-v1` 的历史模拟实测，原文件未记录运行时间和 Prompt 版本。

- **纯规则。** 24/24 个场景通过，55/55 条引用有效。新增调查发现 0，工具查询 0，模型请求 0，Token 为 0。总流程中位耗时 0.136 毫秒。
- **固定清单。** 24/24 个场景通过，62/62 条引用有效。新增调查发现 4，工具查询 22，无效查询 0，模型请求 0，Token 为 0。总流程中位耗时 0.188 毫秒。
- **模拟 Agent。** 24/24 个场景通过，62/62 条引用有效。新增调查发现 4，工具查询 18，无效查询 0，模拟模型请求 20。总流程中位耗时 0.136 毫秒。模拟提供方无 Token 用量，结果以空值记录。

固定清单与模拟 Agent 都命中了 4 个预先标注的有价值发现。模拟策略在这批夹具上少用了 4 次工具；耗时只描述本地模拟，真实网络延迟和生产收益需要实际运行数据。引用统计覆盖进入报告的引用，错误提案与查询由测试另行检查。

另一次历史模拟实测只跑 16 个保留场景，三组均为 16/16。固定清单和模拟 Agent 分别进行了 16 次与 12 次工具查询，两组都发现 3 条有效补充。按纯规则、固定清单、模拟 Agent 的顺序，总流程中位耗时为 0.165、0.193 和 0.179 毫秒。原文件为 `artifacts/eval-holdout-fake.json`，计数和耗时同样收入[公开摘要](../evals/evidence/review-eval-v1-history.json)。

两批模拟耗时均对该批次的全部场景取中位数。纯规则和固定清单的 0 Token 来自零生成请求。模拟 Agent 的用量字段是 `null`，表示模拟提供方未返回用量。

## 复现

```text
python evals/run.py --provider fake --output artifacts/eval-fake-rerun.json
python evals/run.py --provider fake --split holdout --output artifacts/eval-holdout-fake-rerun.json
```

## 真实模型保留集

阿里云百炼 `qwen-plus` 的两次历史实测，使用 [`cases-v1`](../evals/cases-v1.json) 的 16 个保留场景。首跑 `investigation-v2` 来自 `artifacts/eval-real-v2.json`，工具预算收尾修正后的 `investigation-v3` 来自 `artifacts/eval-real.json`。以下结果与[公开摘要](../evals/evidence/review-eval-v1-history.json)的对应运行一致。原文件未记录运行时间，完整文件在本地存在时可从工作台查看。两批实测适用于原版调查的对应版本。

- 纯规则的规则与引用检查为 16/16，新增有效发现 0，36/36 条报告引用有效。
- 固定清单为 16/16，命中 3/3 项预标注的有效补充，41/41 条报告引用有效，16 次工具查询，0 次无效查询。
- 首跑真实 Agent 为 16/16，命中 1/3 项预标注的有效补充，38/38 条最终报告引用有效，28 次工具查询，0 次无效查询。19 次模型请求合计 34,587 Token。7 个实际发起模型请求的场景中位耗时约 7.79 秒。5 个场景因调查输出未通过校验降级，1 个场景因工具预算用尽降级。
- 修正后真实 Agent 为 16/16，命中 1/3 项预标注的有效补充，37/37 条最终报告引用有效，19 次工具查询，其中 5 次无效。23 次模型请求合计 31,519 Token。有模型请求的 7 个场景中位耗时约 6.47 秒，1 个场景因调查输出未通过校验降级。

这组场景的固定清单查到了更多有效线索。三组通过率都为 16/16，主要反映规则检查和最终报告引用的正确性。Agent 降级后仍能通过这些检查，因此需要单独看补充发现和降级次数。

真实模型的秒级中位耗时取实际调用过模型的场景，由逐场景的 `elapsed_ms` 复算。Token 统计已报告的输入加输出，样本覆盖对应批次的全部生成请求。公开摘要同时保留全场景中位耗时和实际调用模型的场景中位耗时。

## 科研工作台 · v2 对照

[`research-cases-v2`](../evals/research-cases-v2.json) 使用目录导入与全类别比较，并保留 [`research-cases-v1`](../evals/research-cases-v1.json) 及其历史结果。开发集用 Digits。保留集用同一组加密流量实验的两种论文条件和一组陈述级问答。流量场景共享样本，问答包含[三道受控问题](RESEARCH.md)。这批结果适用于检查行为和发现失败模式。

- **回归门禁**检查预期可比性、不可比时零模型调用和无正式差值，以及发布引文能在候选片段定位。证据召回按预先列出的证据项计数，召回和使用质量分别记录。
- **预标注场景决策**统计明确应该暂缓建议的场景。服务故障有独立降级原因。语义支持、禁报项和方案可执行性依赖判读，页面会显示有效分母。
- **成本**记录模型请求、已报告用量的请求数、生成与向量 Token 以及中位耗时。固定清单与 Agent 共享生成提示、语义核验、预算上限；各组单独建索引，使冷启动成本可比较。
- **版本**在结果中记录数据集哈希、原始运行内容版本、Prompt 指纹、模型和语料。不要原地扩写旧版案例。

先按[科研工作台接入说明](RESEARCH.md)准备公用问答样例，再运行 `python scripts/prepare_public_demo.py --with-paper`。保留集运行如下。加入 `--allow-model` 才会使用已配置的外部 API，请只对获授权的公开评测语料启用它。

```text
docker compose exec -T worker python evals/research.py --split holdout --output /tmp/research-eval-v2.json --review-sheet /tmp/research-review-v2.json
docker compose cp worker:/tmp/research-eval-v2.json ./artifacts/research-eval-v2.json
docker compose cp worker:/tmp/research-review-v2.json ./artifacts/research-review-v2.json
```

独立判读者阅读打乱顺序、隐藏分组的 `--review-sheet`。逐条核对原文、主张与对照方案，把实际判读者填入 `reviewer`，并记录每条建议的 `citation_support`、`testable`，支持与可验证性分别用 true、false 或 null。另记录 `claims`（每项包含 `text`、`label` 和 `reason`）以及触发的 `forbidden_violations`。以每行 `review_key` 与原始输出关联。将记录放入 `{"version":"…","records":[…]}` 后，可用 `--result` 和 `--annotations` 合并已有评测。v2 尚待独立人工判读。

### 历史实测

两份快照记录于 **2026-12-03**，使用 `research-prompt-v4` 及同一案例集哈希。截至 **2026-12-10**，实现已使用 [`research-prompt-v14`](../backend/runreview/research_agent.py)。下列数值保留为旧版本实测参考，当前版本的表现需要用同口径复测。

- **无密钥开发集。** 三组各有 3/3 个场景通过回归门禁，其中不同测试划分的场景各调用模型 0 次。项目仅有无关论文时，两组调查都交付本地证据与待验证问题。来自 `artifacts/research-eval-v2-dev-local.json` 的 `summary` 和 `rows`。[开发集公开快照](../evals/evidence/research-eval-v2-dev-local.json)
- **真实 `qwen-plus` 保留集。** 三组各有 3/3 个场景通过回归门禁。纯规则捕获 4/11 个预期诊断证据项，固定清单与 Agent 均为 10/11。两种调查都没将 VOIP 的召回项选入诊断上下文，完整指标报告仍保留该类别。来自 `artifacts/research-eval-v2-holdout.json` 的 `summary` 与 `rows`。[保留集公开快照](../evals/evidence/research-eval-v2-holdout.json)
- **同一次保留集的成本与降级。** 固定清单和 Agent 分别发起 4 次和 6 次生成请求，生成用量分别为 21,978 和 27,855 Token，全部生成请求均报告用量。该字段只计算输入和输出 Token，向量用量单列。约 12.7 秒和 12.4 秒是各组对全部场景取的中位数。两组在带论文的流量场景均未通过语义支持核验，在无论文场景均保留了待验证问题，在问答场景均因建议结构或引用校验降级。公开快照中的最终引文及已判读引文分母均为 0，引文支持率记为无数据。[保留集公开快照](../evals/evidence/research-eval-v2-holdout.json)

完整快照供本地逐条判读。两份公开快照保留计数、判读状态和关键指标，并可由工作台读取。

## README 数字出处

- **加密流量案例。** Macro-F1 35.80% → 34.19%，MAIL 召回 0/49 → 15/49，均从公开逐样本预测复算，并与两份原始运行清单一致。这些数字描述已上传的这对固定运行。[示例报告与预测链接](../examples/public-traffic-class-weight/example-report.md)
- **Digits 案例。** 类别 1、5 是两条触发提醒的切片，由 `artifacts/digits/forest-leaf5` 和 `forest-full` 的预测及默认规则核验。不同划分的零调用是回归门禁，历史开发集快照记录了实测情况。复跑数值随运行环境和输入而定。[生成脚本](../scripts/generate_digits.py) · [默认规则](../config/default-rules.json) · [开发集公开快照](../evals/evidence/research-eval-v2-dev-local.json)
- **原版 24 个场景。** 这是 `cases-v1` 的案例清单数。模拟全量与保留集实测和对应分母见本页上方。单次复盘的 4 次生成请求和 4 次调查工具调用是 Worker 配置上限，向量请求另计。[案例清单](../evals/cases-v1.json) · [预算常量](../backend/runreview/agent.py) · [Worker](../backend/runreview/worker.py)
- **操作数值。** README 的编号是操作顺序。`127.0.0.1:8787` 是工作台和浏览器测试的默认地址，`5432` 是 Compose 测试数据库端口，`--wait-timeout 120` 是示例与 CI 的等待参数，`RUNREVIEW_EXPECT_FALLBACK=1` 是测试开关。Python 3.12 和 Node 24 来自 CI 配置。连接目录时补齐的三个目录由工作台定义。这些是入口、配置或版本值。[Compose](../compose.yaml) · [CI](../.github/workflows/checks.yml) · [浏览器配置](../web/playwright.config.ts) · [回退用例](../web/tests/workbench.spec.ts) · [目录契约](../backend/runreview/workspaces.py)
- **运行和发布约束。** `result.csv` 的一行记录由导入器校验。复盘报告按复盘 ID 唯一保存，这是数据库约束。运行名中的数字和 `Mem0` 名称里的数字是标识。[导入器](../backend/runreview/workspaces.py) · [报告表约束](../backend/runreview/schema.py)
