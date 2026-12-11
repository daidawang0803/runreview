# RunReview 工程复盘

以 2026-12-11 核验的实现为准。评测的历史口径、当天复跑和判读分别见[评测记录](EVALUATION.md)。

## 1. 从预测落盘到发布

```mermaid
flowchart TD
  export["训练端写临时文件并原子替换<br/>先 predictions.jsonl，后 run.json"]
  sync["Watchdog 唤醒扫描 / 周期重扫<br/>检查文件稳定、哈希、样本和指标"]
  runs["PostgreSQL runs + artifacts<br/>相同内容复用，已占用 ID 的不同内容拒绝"]
  submit["手动提交 / 定时扫描<br/>冻结两次运行、规则、项目设定与模型配置"]
  claim["Queue.claim<br/>行锁 SKIP LOCKED，租约代次 +1"]
  compare["compare<br/>比较范围、逐样本复算、确定性证据"]
  checkpoint1["事务一 · compare 检查点<br/>写步骤、证据、事件，再转 investigate"]
  subgraph lg["科研模式的 LangGraph · 单次调查内"]
    scope["scope · 检查可比性、选指标上下文"]
    choose["choose · 固定清单或模型规划"]
    collect["collect · 错分 / 陈述 / 配置"]
    literature["literature · PDF 全文及向量检索"]
    draft["draft · 草案、引文定位与语义核验"]
    blocked["范围不合格 · 提前结束"]
    scope -->|可继续| choose --> collect --> literature --> draft
    scope -->|应停| blocked
  end
  legacy["原版路径 · agent.py 工具循环 / 规则"]
  checkpoint2["事务二 · investigate 检查点<br/>写调查产物和轨迹，再转 publish"]
  render["build_report · 从快照和已提交证据渲染"]
  publish["事务三 · publish 检查点 + 唯一报告<br/>标记 finished，释放租约，写发布事件"]
  view["网页轮询 / Markdown 导出"]
  export --> sync --> runs --> submit --> claim --> compare --> checkpoint1
  checkpoint1 -->|科研模式| scope
  checkpoint1 -->|原版模式| legacy
  blocked --> checkpoint2
  draft --> checkpoint2
  legacy --> checkpoint2
  checkpoint2 --> render --> publish --> view
```

- **导入与提交。** 导出器先提交预测文件，再提交清单。扫描器的签名稳定窗口及读取后的二次检查避免导入半写文件，数据库按项目和外部运行 ID 去重。入队按实验对及快照算出唯一键，重复提交复用复盘。 [导出器](../backend/runreview/mlflow_bridge.py) · [扫描器](../backend/runreview/workspaces.py) · [入队](../backend/runreview/repository.py)
- **租约边界。** Worker 从领任务到发布有心跳，默认 60 秒租约，心跳间隔取 15 秒和租期三分之一中的较小值。每次续租、预算预扣、步骤提交、失败状态变更和发布都校验当前持有人、代次和到期时间，续租允许同代次跨步骤。LLM 返回后即使旧进程继续工作，迟到的报告写入也会被数据库拒绝。 [Worker](../backend/runreview/worker.py) · [Queue](../backend/runreview/queue.py)
- **哪些操作可以重做。** 相同快照的指标比较、范围判断、本地样本分析和程序渲染可以重算。PDF 分块按项目、文件哈希和分块 ID 去重，已缓存向量可复用。论文搜索的向量请求、模型规划、生成和语义核验可以重发并产生新费用或不同输出。数据库通过步骤和报告唯一键加上事务，让提交效果只生效一次；调用供应商没有相同保证。 [数据库约束](../backend/runreview/schema.py) · [论文索引](../backend/runreview/papers.py)

## 2. LangGraph 与 Worker 的所有权

LangGraph 在科研模式的 `investigate` 步骤运行，管理临时 `State`、五个节点和 `scope` 的提前退出。它产出阶段轨迹、证据和建议；固定清单和 Agent 也在同一张图内运行，区别主要在 `choose`。

恢复的真相源是 PostgreSQL 的 `reviews.step`、`review_steps` 和报告表。当前图是 `.compile()` 加 `.invoke({"trace": []})`，没有传入 LangGraph checkpointer 和 thread ID。图已算出结果、Worker 还没提交时，接手者从调查开头重做，已预扣的预算仍在。调查检查点已提交时，接手 Worker 从 `publish` 读取已保存调查结果。内存图状态和数据库表现冲突时，以后者为准；若数据库本身被破坏，例如步骤指向 publish 但调查记录不存在，读取失败会进入 Worker 的失败处理。 [调查图](../backend/runreview/research_agent.py) · [持久化边界](../backend/runreview/queue.py) · [LangGraph 持久化文档](https://docs.langchain.com/oss/python/langgraph/persistence)

## 3. 五个核心文件

1. **`worker.py`。** `Worker` 驱动 compare、investigate 和 publish。它依赖 `Lease` 及 PostgreSQL 检查点保存阶段结果和预算，心跳覆盖整个任务。恢复、旧代次被拒与报告唯一性的实现落在 `Queue`。 [Worker](../backend/runreview/worker.py) · [Queue](../backend/runreview/queue.py)
2. **`comparison.py`。** `ComparisonResult` 汇总可比状态、原因、`Check` 和 `Evidence`。每个 `Check` 保存基线值、候选值、差值、方向和支持数，`Evidence` 保存两侧来源。输入固定时，它给调查与渲染提供同一份可解释事实。 [比较引擎](../backend/runreview/comparison.py)
3. **`research_agent.py`。** `State` 在图节点之间传递事实、论文片段、计划和状态。Pydantic 的 `Plan`、`Draft`、`ClaimReview` 分别约束查找、生成和核验。调查只读实验依据，输出能点回原文和本地事实的报告内容。 [科研调查图](../backend/runreview/research_agent.py)
4. **`agent.py`。** `Toolbox` 提供原版只读实验工具，`ToolCall`、`Reply` 和 `Provider` 构成模型和工具的接口。`Investigation` 汇总查得的证据、发现、预算使用和降级原因。原版的 fake、固定清单和真实模型对照运行这条路径。 [原版调查](../backend/runreview/agent.py)
5. **`papers.py`。** `PaperIndex` 管文档版本、分块、全文索引、向量及用量。片段字段包含分块 ID、文件哈希、物理页和正文，结合全文与向量排序返回出处。 `evaluations.py` 是读取评测目录并按案例版本展示的适配层，实际实验入口在 `evals/run.py` 和 `evals/research.py`。 [论文索引](../backend/runreview/papers.py) · [评测目录](../backend/runreview/evaluations.py)

## 4. 引文定位与主张支持

程序用已验哈希的 PDF 建索引，从实际片段生成候选句编号。模型选编号，程序回填原句、页码、哈希和指标证据，评测表分别数 `citations_valid / citations`。原句可定位后，单独的模型核验判断引文是否直接支持提出的干预、迁移条件是否具体，以及对照协议是否合格。审阅者再从盲表逐条给 `citation_support` 和 `testable`，分别报 `citation_supported / citation_reviewed` 与 `testable / suggestions_reviewed`，`null` 不计分母。问答复跑里，两条都能定位，关于降低 `top_k` 的引文支持为 0/2，说明两层不能合成一个引用准确率。 [引文与核验](../backend/runreview/research_agent.py) · [分母计算](../evals/research.py) · [判读依据](../evals/evidence/holdout-v2-codex-adjudication-2026-12-11.json)

## 5. 三组共享与索引隔离

三组共享案例、原始运行、规则和评分项。规则组在 `scope` 结束，无论文索引或生成调用。固定清单和 Agent 共用后续取证代码、语料、生成与纠错提示、语义核验器和 4 次工具、4 次生成请求上限；固定组用固定查询和取证项，Agent 有一轮模型规划，可选证据和查询词，并从同一生成预算扣费。向量请求单列。评测命名空间由案例、组别和批次派生，即便相同 PDF 也独立冷索引；否则先执行的组会承担分块/向量化，后执行的组会借用缓存。生产环境可以共享项目缓存，暖索引成本应用两组同等预热后做另一批对照。 [评测实现](../evals/research.py) · [诊断实现](../backend/runreview/research_agent.py)

## 6–7. 数字出处和复跑

逐项出处、复现命令、历史和当前口径在[数字出处与复跑](EVALUATION.md#数字出处与复跑)。模拟的计数复现，耗时保留两次各自测量。当前真实科研评测保留集是另一套任务，不能用它替代原版真实调查的历史数据。

## 8. VOIP 是怎么漏出的

VOIP 为 538/565 → 452/565，已进入完整 `ComparisonResult.checks`。按历史 v4 的排序键复算，它在第 14 位，截取前 12 条时被截掉；未预设规则的切片状态为 `observed`，旧逻辑优先保留触发固定规则的项。这发生于共享的 `scope` 组装，早于固定查询或论文检索，单改词或向量排名无效。

当前 v14 在截取前优先纳入显式聚焦项和高影响切片，并按净少识别样本数等信号配额；本次优先项为 VPN-BROWSING 和 VOIP，真实和本地重跑都命中 VOIP。后续继续用此保留用例防倒退，同时覆盖低样本、小幅逆向变化和用户指定切片，避免单纯增大上下文。 [切片排序](../backend/runreview/followup.py) · [原始轨迹](../evals/evidence/audit-2026-12-11.json)

## 9. 两条旧错误为什么通过

- **「召回率显著提升」。** v2 确实测得正差值，评测没有显著性检验。历史输出的 `observation` 是模型自由文本，引用存在和 Pydantic 字段类型正确都无法证明统计显著性。现版观察值由程序回填；如果自由文本仍能提显著性，建议要求统计声明带检验产物 ID，缺失时禁止作为已证实结果。
- **`min_samples_leaf` 方向写反。** 增大最小叶样本数收紧分裂约束。旧建议在 `hypothesis` 自由文本写出相反机制，确定性校验未建立参数语义和方向表。当前结构化字段约束参数和候选值，并有独立模型核验，但核验没有接入独立的参数语义真值，仍可能误判。建议固定可验证参数的方向和定义，再对不明机制输出可证伪问题。 [旧版逐条判读](../evals/research-review-holdout-v2.json) · [当前句型与校验](../backend/runreview/research_agent.py) · [scikit-learn 参数定义](https://scikit-learn.org/stable/modules/generated/sklearn.ensemble.RandomForestClassifier.html)

## 10. 判读情况

已按两条真实发布建议的盲评 ID 填写实际 reviewer，并用 `--result` 与 `--annotations` 合并。固定清单和 Agent 的定位各 1/1、干预支持各 0/1、在现有夹具上可执行各 0/1。v4 的正式建议为零，历史分母仍是 0。此处是 Codex 逐条判读，独立人类评审尚未发生。 [可合并判读记录](../evals/evidence/holdout-v2-codex-adjudication-2026-12-11.json)

## 11. 十项决策

以下是当前实现和交付记录能支撑的事后取舍；初次可见提交已包含多项能力，仓库无法重建更早的逐提交因果。

1. 考虑手工上传、挂载项目目录、扫描整个磁盘，选挂载目录，用一次连接接多轮训练；需维护导出契约和读写边界。
2. 考虑只信总分、复算逐样本、自动跑训练，选复算逐样本，可回到分子分母和错分；训练方需保存预测及稳定 ID。
3. 考虑模型评估可比、确定性规则、完全人工，选确定性规则和可追溯事实；未知口径会停止给正式差值。
4. 考虑内存队列、PostgreSQL 检查点、引入额外工作流服务，选 PostgreSQL 事务和租约代次；要处理慢调用、租约和重试，外部请求可能重复。
5. 考虑继续手写所有节点、在调查内引入 LangGraph、让 LangGraph 接管整个后台，选调查内用图，将范围、取证、检索、核验明确成可替换节点，共享两组执行路径；多引一个依赖，五节点的图本身还不能证明有性能或质量收益。保留 Worker 处理后台恢复符合边界，这个图若长期保持线性仍可简化。
6. 考虑全文、混合检索、把全文送进模型，选全文加授权后的向量；可找到术语与语义匹配但冷索引更加耗时，且仍须做主张核验。
7. 考虑可疑引用照发、程序定位叠加核验、所有稿件先等人审，选程序和模型双层核验并保留待确认草案；核验有成本，漏放与误放都存在。
8. 考虑项目 TOML 偏好、显式确认后由 Mem0 跨项目复用、自动挖掘全量对话，选显式确认后的 Mem0；浏览器档案隔离、可删，`infer=False`，只有已确认文字入库。和早期“项目口径存文件即可”的取舍相比，用户提出跨项目偏好后功能需求变了；对少量偏好，轻量数据库足够，Mem0 的语义短名单收益尚未做消融。
9. 考虑直接让模型改训练、导出验证计划、只提阅读建议，选验证计划并关联用户真实复跑；可保留科研意图、条件和结果，要等待执行者和新实验产物。
10. 考虑只晒 Agent 通过率、三组对照、只写人工案例，选三组对照与人工可读证据；要维护盲评和判据，小保留集无法外推。 [开发里程碑](PROGRESS.md) · [偏好实现](../backend/runreview/preferences.py) · [评测](EVALUATION.md)

## 12. 清单与 Agent 的故事线

原版真实调查同一保留集，清单命中 3/3 预标注补充，Agent 1/3。三组都能过规则门禁，降级保护了报告，却没有补足查漏。之后科研 v2 将同一类诊断做成共享管道，用 11 个预期证据项衡量取到什么，v4 清单和 Agent 均 10/11，v14 均 11/11。两套数据集的命中单位不同，这几项是对照结果，不能当作同一指标的进步曲线。Agent 的存在理由应由复杂或陌生任务上**可验证、可执行且清单遗漏的新增发现**支撑，再报告追加成本和重跑稳定性。现有保留集未证明这项增益。 [评测记录](EVALUATION.md)

## 13. 发布数为零怎么解释

带论文的历史 v4 流量案例核验拒绝，没论文的流量案例预期应暂缓，问答案例发生校验降级。零发布包含不同原因。核验具体要求引文直接支撑拟议方法，有明确迁移条件并满足训练、验证和冻结测试的分工。区分保守正确和功能失效需要预标注的正例与难负例、逐级计数（可检索、有草案、引文定位、核验、发布、人工支持、执行结果），以及独立双人盲评。最新输出还发现反向风险，v14 将指标定义误当干预依据而误放，程序定位通过和模型核验通过均不能代替该层评估。 [语义核验](../backend/runreview/research_agent.py) · [复跑与判读](EVALUATION.md)

## 14. 砍哪一层会少什么

规则加固定清单保留范围判定、指标复算、错分、配置差异、固定论文搜索；保留生成器时还能产出论文草案。去掉主动规划损失根据任务选择调查源和查询词的能力，就当前保留集而言尚未看到对应的命中增益。去掉规则层则丢掉可比性硬门、指标口径、可复算数值、证据 ID 和安全降级，Agent 会失去可靠的输入和事实校验基础。

## 15. 单次用量与降本

单独实测同一公开流量场景的 v14 Agent。规划为 5,144 输入和 33 输出，生成 7,852 输入和 255 输出，核验 7,585 输入和 21 输出；共 20,890 生成 Token，另有 4 次向量请求、293 Token。分项最大是建议生成的 8,107 Token，核验的 7,606 也接近。科研报告的指标总结是程序渲染，原版 `summary_focus` 随调查响应返回，两条路径都没有单独总结请求可砍。 [单次调用轨迹](../evals/evidence/audit-2026-12-11.json)

先在常见场景走固定清单，并将草案和核验各自只需的诊断事实及候选句传进去，保留人工可核对的出处和护栏。只省规划约节省本次生成 Token 的 25%，要降一半，还需减掉约 5,300 个生成 Token。当天全保留集固定清单与 Agent 生成用量分别为 12,933 和 27,002，固定清单少约 52%，计入各自向量后少约 40%。代价是查询多样性和上下文可能下降，当前两组的论文建议都未过此次逐条判读，压缩前后仍须盲测支持率。 [当天评测](EVALUATION.md#数字出处与复跑)

## 16–18. 链接、提交、CI 和首次运行

- **链接。** 审计起点的 README 与 docs 未发现数字 ID 占位链接，已有内容均使用实际目标。CI 新增标准库脚本，校验当前版本的 Markdown 本地目标、标题锚点和数字 ID 占位链接。仓库外部 URL 延续单独核对。 [检查脚本](../scripts/check_doc_links.py)
- **提交。** `3c03fc8` 有 25 条可见提交。采用 README 说明与编码 Agent 结对、按里程碑批量提交，并公开各里程碑的证据。现有历史能准确说明的内容在开发记录中。 [README](../README.md#开发记录) · [里程碑](PROGRESS.md)
- **许可与 CI。** 采用 MIT，方便读者运行、阅读、修改自有代码和文档。实际 GitHub Actions 检查使用 Python 3.12、Node 24 和 PostgreSQL/pgvector，执行迁移、Python 测试、fake 评测、生成 Digits、构建前端和无密钥 Playwright。真实模型、人工判读和到供应商的网络表现不由 CI 担保。 [许可证](../LICENSE) · [工作流](../.github/workflows/checks.yml) · [基线运行](https://github.com/daidawang0803/runreview/actions/runs/48722036565)
- **首份报告。** 从 GitHub 浅克隆 `3c03fc8`，用新 Python 虚拟环境安装最小包并生成 CLI JSON，历时 34.82 秒。另一次全新克隆、新数据库卷、已有 Docker 镜像的无密钥网页实测历时 34.24 秒，其中克隆 5.74 秒、Compose 在累计 17.48 秒就绪。同一机器冷构建在 10 分钟时仍在下载和安装依赖。这次仅验证了有镜像的网页路径和无 Docker 的 CLI 路径可在 10 分钟内得到报告。 [公开样例](../examples/public-traffic-class-weight/example-report.md) · [启动命令](../README.md#用公开案例亲手跑一次) · [计时摘要](../evals/evidence/audit-2026-12-11.json)

## 19–20. 面试与能力边界

三分钟 STAR 陈述、三十秒演示和现场取舍见[面试讲稿](INTERVIEW.md)。五项已知边界与各自下一步见[能力边界](LIMITS.md)。
