# 复盘评测记录

## 本地模拟对照

用 `cases-v1` 跑了 24 个场景，其中 8 个开发场景和 16 个保留场景。三组共享实验输入、版本化规则、证据工具和事实断言。下面是本地 `fake-v1` 的实测摘要。

- **纯规则。** 24/24 个场景通过，55/55 条引用有效。新增调查发现 0，工具查询 0，模型请求 0，Token 为 0。总流程中位耗时 0.136 毫秒。
- **固定清单。** 24/24 个场景通过，62/62 条引用有效。新增调查发现 4，工具查询 22，无效查询 0，模型请求 0，Token 为 0。总流程中位耗时 0.188 毫秒。
- **模拟 Agent。** 24/24 个场景通过，62/62 条引用有效。新增调查发现 4，工具查询 18，无效查询 0，模拟模型请求 20。总流程中位耗时 0.136 毫秒。模拟提供方无 Token 用量，结果以空值记录。

固定清单与模拟 Agent 都命中了 4 个预先标注的有价值发现。模拟策略在这批夹具上少用了 4 次工具；耗时只描述本地模拟，真实网络延迟和生产收益需要实际运行数据。引用统计覆盖进入报告的引用，错误提案与查询由测试另行检查。

在干净 Compose 环境单独运行 16 个保留场景，三组均为 16/16。固定清单和模拟 Agent 分别进行了 16 次与 12 次工具查询，两组都发现 3 条有效补充。在该次运行中，三个模式的总流程中位耗时分别为 0.165、0.193 和 0.179 毫秒。详细输出位于 `artifacts/eval-holdout-fake.json`。

## 复现

```text
python evals/run.py --provider fake --output artifacts/eval-fake.json
python evals/run.py --provider fake --split holdout --output artifacts/eval-holdout-fake.json
```

## 真实模型保留集

阿里云百炼 `qwen-plus`，`cases-v1` 的 16 个保留场景，三组复用相同输入、规则和工具。首跑 `investigation-v2` 存于 `artifacts/eval-real-v2.json`。工具预算收尾修正后的 `investigation-v3` 存于 `artifacts/eval-real.json`。两次结果都可从工作台的「Agent 评测」查看。

- 纯规则的规则与引用检查为 16/16，新增有效发现 0，36/36 条报告引用有效。
- 固定清单为 16/16，命中 3/3 项预标注的有效补充，41/41 条报告引用有效，16 次工具查询，0 次无效查询。
- 首跑真实 Agent 为 16/16，命中 1/3 项预标注的有效补充，38/38 条最终报告引用有效，28 次工具查询，0 次无效查询。19 次模型请求合计 34,587 Token。7 个实际发起模型请求的场景中位耗时约 7.79 秒。5 个场景因调查输出未通过校验降级，1 个场景因工具预算用尽降级。
- 修正后真实 Agent 为 16/16，命中 1/3 项预标注的有效补充，37/37 条最终报告引用有效，19 次工具查询，其中 5 次无效。23 次模型请求合计 31,519 Token。有模型请求的 7 个场景中位耗时约 6.47 秒，1 个场景因调查输出未通过校验降级。

这组场景的固定清单查到了更多有效线索。三组通过率都为 16/16，主要反映规则检查和最终报告引用的正确性。Agent 降级后仍能通过这些检查，因此需要单独看补充发现和降级次数。

## 科研工作台 · v2 对照

`research-cases-v2` 使用和工作台一致的目录导入与全类别比较，保留 `research-cases-v1` 及其历史结果。开发集用 Digits，保留集用同一组加密流量实验的两种论文条件和一组陈述级问答。流量的两个场景共享样本，问答仅有三个受控问题。这批结果适用于检查行为和发现失败模式。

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

### 本次实测

- 无密钥开发集三个场景的回归门禁全部通过。不同测试划分下各组都调用模型 0 次。只有无关论文的场景交付本地证据与待验证问题。
- 真实 `qwen-plus` 保留集共三例，三组均通过 3/3 项门禁。纯规则捕获 4/11 个预期诊断证据项，固定清单与 Agent 均为 10/11。两种调查都没将 VOIP 的召回项选入诊断上下文，完整指标报告仍保留了该类别。
- 固定清单和 Agent 分别发起 4 次和 6 次模型请求，生成用量分别是 21,978 和 27,855 Token，中位耗时约 12.7 秒和 12.4 秒。两组在带论文的流量场景均未通过语义支持核验，在无论文场景均保留了待验证问题，在问答场景均因建议结构或引用校验降级。发布的论文建议均为零，因此没有可计算的引文支持率。

[保留集公开快照](../evals/evidence/research-eval-v2-holdout.json)和[无密钥开发集快照](../evals/evidence/research-eval-v2-dev-local.json)随仓库分发，工作台可直接读取。公开快照保留计数与关键指标，逐条判读使用本地完整结果。
