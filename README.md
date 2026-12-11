# RunReview

RunReview 是一个本地科研工作台。连接现有项目目录后，它会发现新实验，复算指标、核对论文基线的口径，并把可验证的下一步实验链接到本项目证据和论文页码。后台 Worker 负责执行和恢复，研究者可以在网页里复查每一条建议。

**[打开示例报告](examples/public-traffic-class-weight/example-report.md)**　直接查看 Macro-F1 下滑、错分去向和后续单变量复跑结果。

![加密流量复盘首屏的指标变化、错分和验证入口](examples/public-traffic-class-weight/report-preview.png)

## 用公开案例亲手跑一次

只想看报告时，可直接打开上面的示例。要从全新克隆生成一份，准备 Git、Python 和已运行的 Docker Compose，进入克隆目录后执行以下命令。示例使用已经跑完的加密流量实验，无需重新训练或配置 API Key。首次构建需要下载镜像与依赖，耗时取决于本机和网络。

```text
python scripts/prepare_public_demo.py
docker compose up --build --wait --wait-timeout 120
```

1. 打开 [科研工作台](http://127.0.0.1:8787/#workspace)，点「连接项目目录」，选择 `public-traffic-class-weight`。
2. 选 `cnn-lstm-unweighted` 为「参照运行」，`cnn-lstm-balanced` 为「本次运行」。看到「可以比较」后点「生成实验复盘」。
3. 点「查看 P2P 错分摘要」，看召回变化和新增错分去向。用「真实类别」切换其他类别，再到「下一步验证」看复跑计划。

公开实验的实测结果中，Macro-F1 从 35.80% 降至 34.19%，MAIL 召回从 0/49 增至 15/49。分子、分母和逐样本预测可从[示例报告](examples/public-traffic-class-weight/example-report.md)追溯。另有一次使用真实模型的[历史调查](examples/public-traffic-class-weight/recorded-review.md)。运行准备脚本时加上 `--with-paper` 可取回原 PDF。改用了自定义挂载父目录时，用 `--root` 指向同一个目录。

仅运行本地规则并查看 JSON 报告时，可以在已激活的 Python 虚拟环境中用下面的命令。报告含指标和证据，不需要 Docker 或模型密钥。计时及条件见[首份报告复测](docs/ENGINEERING.md#1618-链接提交ci-和首次运行)。

```text
python -m pip install .
python -m runreview.cli compare examples/public-traffic-class-weight/experiments/cnn-lstm-unweighted examples/public-traffic-class-weight/experiments/cnn-lstm-balanced --format json
```

## 本地启动

在项目目录执行，首次启动会下载依赖和镜像。

```text
docker compose up --build --wait --wait-timeout 120
```

打开 [本地工作台](http://127.0.0.1:8787)。数据库使用 Compose 内部网络。默认模型是可复现的模拟提供方。可在 `.env` 设置 `RUNREVIEW_PORT`，参见[示例配置](.env.example)。

## 连接自己的科研项目

在 `.env` 把 `RUNREVIEW_PROJECTS_DIRECTORY` 指向容纳科研项目的本机父目录，例如 `D:/Research`。启动后点「科研工作台 → 连接项目目录」，选择已有项目。Compose 默认挂载本仓库的 `research-workspaces`。

```text
研究项目/
  project/profile.toml        研究问题、项目指令、主要指标、约束和已保存的基线 ID
  project/context.md          研究背景和已有尝试
  project/revisions/          自动保留的设定和笔记版本
  project/wiki/               已确认的方法卡与实验状态
  papers/*.pdf                参考论文
  papers/baselines.json       需要对照的原文指标、页码和评估口径
  experiments/<run>/          训练或评估流水线输出
```

首连补齐缺失的三个主目录，已有文件保留。上传一次 PDF 到 `papers/` 就能在项目里看到它。实验只要写入一个独立子目录，支持 `run.json`、`result.json`、`result.csv`，以及从完成的 MLflow run 导出。把结果清单放在预测文件之后写入，工作台会自动同步。`result.csv` 使用一行结果，指标列用 `metric_` 前缀；缺少划分、数据快照或评估协议时，报告列出待核实项。完整目录契约和复现命令见[科研工作台演示](docs/RESEARCH.md)。

连接目录后，直接选「参照运行」和「本次运行」。工作台先核对比较条件。测试样本不同时，如两侧均有预测文件，会列出各自独有的样本数和部分 ID。口径可核实但缺逐样本预测时，可以先看汇总指标。常用参照可以在「比较选项」保存，以后进入工作台自动选中。在「项目资料与设置」里可以编辑研究问题、主指标和模型分析权限。

也可以用 `runreview validate <参照运行目录> <本次运行目录>` 从命令行检查两个包含 `run.json` 的实验包。输出同一套比较状态、原因和样本差异。

在已发布的科研报告中，可以针对某条建议或待验证问题「反馈并复查」。复查沿用原实验对与规则，并生成一份可回到来源的新报告。选「先用已有结果检查」会让程序用现有预测生成复核步骤。文字默认留在这次复查，只有点击「保存为跨项目偏好」才会交给 Mem0。报告会区分程序已应用的偏好和作为上下文交给模型的文字。

如果要检验一条建议，点「创建验证计划」，保存假设、基线、唯一变量、固定条件、目标与守护指标。跑完下一轮后，在原报告的计划里「关联新实验」。RunReview 用原规则复核评估口径和配置差异，再把指标和证据报告挂回计划。选择「支持假设」「未支持假设」或「证据不足」，写下判读。已经在计划前导入的运行会标为回顾性结果。

Worker 将复盘状态写入 PostgreSQL。PyMuPDF 保留 PDF 页码，PostgreSQL 全文索引和 pgvector 共同检索。项目授权后才发送诊断片段到已配置的模型服务。论文建议要核对引文位置和内容支持。证据不足时，报告会保留出处明确的待验证草案或已有实验线索。按「个人偏好」确认保存的文字由 Mem0 OSS 按当前浏览器档案隔离，并可跨当前浏览器连接的项目复用。

论文报告值优先展示原值。有已核实的同数据集和同指标定义时，工作台可给参考差值，并保留论文协议。只有同划分、同评估口径的本地运行可生成正式差值。分类指标可逐样本复算，问答任务按已判读的陈述分别计算上下文忠实度与无依据断言率。

## 查看模型结构与多项目样例

在已有 Compose 栈中运行 `docker compose exec -T api python scripts/seed_demos.py`。它在本机训练公共 Digits、Wine 和 Diabetes 样例，并导入实验和排队生成规则报告。启动后从「当前项目」切换项目，再打开「复盘记录」。配置真实模型后，可以用 `--live-report` 给 Digits 样例生成真实调查报告。

报告的「模型结构图」读取 `run.json` 中可选的 `architecture`（`nodes`、`edges`）。节点包含 `id`、`label`、`kind` 和可选的 `parameter_keys`，有向边包含 `source`、`target`。组件须先声明，参数差异需通过双侧证据校验，才能在图上标成待复核。导出未提供结构的实验也可以正常导入。指标总结可由模型编排经核验的要点，后端负责生成带证据出处的陈述。

分类报告的「错分摘要」将两侧的 `predictions.jsonl` 按样本 ID 和真实标签对齐，再汇总召回变化、原先判对但本轮判错的数量及其主要去向。可以用「真实类别」切换类别。打开历史报告时也会用原来的预测文件计算这段摘要。

打开「下一步验证 → 搜索公开论文」，确认检索词后查询 OpenAlex。可读取的公开 PDF 能加入项目并用于重新复盘，引用会标明联网来源和 PDF 页码。只有题录的候选可打开来源页查找原文。

在验证草案或已保存的计划中，点「生成 Agent 提示词」可预览并复制 Goal。在科研训练代码仓里把它交给编码 Agent，跑完后把两组运行关联回这条计划。

在报告中点运行名，或到科研工作台的「已同步运行」打开运行记录。可以核对代码版本、参数和已有复盘，再点「回到这次实验继续」将该运行设为默认参照。导出时可用 `checkpoint_ref` 记录原检查点位置，恢复代码和模型仍在训练仓库完成。

验证草案明确候选取值后，会按完整配置和评估口径查已有运行。查到相同配置时先看历史指标，确需复跑则记录目的再保存计划或导出 Goal。相同配置的不同种子会在已有运行列表中注明。

在「科研工作台 → 项目资料与设置 → 编辑研究设定」开启「仅复核已有结果」，可暂停新训练方案及其 Goal 导出。新复盘的「复盘轨迹」按阶段展示采用的设定、处理结果、证据和实际模型用量。

## 跑通第一份报告

先创建项目下的 `artifacts` 目录，再生成公开 Digits 样例并复制到项目目录。这些实验使用固定划分下的真实训练结果。[scikit-learn Digits 数据](https://scikit-learn.org/stable/modules/generated/sklearn.datasets.load_digits.html)

```text
docker compose exec -T api python scripts/generate_digits.py --output /tmp/digits
docker compose cp api:/tmp/digits ./artifacts/digits
```

1. 在 **Digits 分类复盘** 项目导入 `forest-leaf5` 和 `forest-full`。每次选择该目录下的 `run.json` 和 `predictions.jsonl`。
2. 以 `forest-leaf5` 为基线，`forest-full` 为候选，选择「按需调查」并生成复盘。[已验收的样例](docs/PROGRESS.md)中准确率上升，类别 1 和 5 的召回触发提醒。
3. 点击指标查看分子、分母、来源字段和预测文件哈希。在执行时间线查看工具调用，最后标记已审核。
4. 用相同实验对选择「仅规则」可生成另一份报告。用 `forest-other-split` 作为候选可看到划分不匹配报告。不同划分下零模型调用是[评测门禁](docs/EVALUATION.md)的一部分。

导入其他项目时，清单的 `project_id` 应与项目选择一致。只导入聚合值也可以生成报告，证据会显示数值来自运行清单。

## 命令行和测试

使用 Python 3.12 和 Node 24。测试库使用一个独立的 Compose 项目。下面的 DSN 只指向该项目的临时数据库。

```text
python -m pip install -e ".[server,research,dev]"
python -m pytest -q -m "not postgres"
python scripts/generate_digits.py
runreview compare artifacts/digits/forest-leaf5 artifacts/digits/forest-full --format text
docker compose -p runreview-tests up -d db migrate
docker compose -p runreview-tests run --rm -e RUNREVIEW_TEST_DATABASE_URL=postgresql+psycopg://runreview:runreview@db:5432/runreview api python -m pytest -q
docker compose -p runreview-tests down
```

浏览器端到端验收从 `web` 目录运行。默认连接 8787，`RUNREVIEW_WEB_URL` 可指定其他地址。

```text
npm ci
npx playwright install chromium
npm run build
npm run test:e2e
```

验证模拟超时时设置 `RUNREVIEW_MODEL=fake-timeout`，运行 `docker compose up -d --force-recreate api worker web`。浏览器测试加上 `RUNREVIEW_EXPECT_FALLBACK=1` 并选取 `--grep "import runs"`。

## Agent 评测

默认打开科研诊断评测。该页读取本地 `artifacts/research-eval-*.json` 和仓库里的公开快照，展示数据集、Prompt 版本与评测结果。[评测记录](docs/EVALUATION.md)标明每组数据的分母、产物和适用版本。[原版 24 个合成场景](evals/cases-v1.json)在同页的「原版复盘评测」里，包含开发集与保留集。

```text
python evals/run.py --provider fake --output artifacts/eval-fake.json
python evals/run.py --provider fake --split holdout --output artifacts/eval-holdout-fake.json
```

评测复用同一组实验、规则和工具，比较纯规则、固定清单和按需 Agent。上面的命令将结果写入工作台读取的文件。要保留本机已有结果，可用[评测记录](docs/EVALUATION.md)里的另存命令。
工作台的「Agent 评测」列出每个合成场景、预期发现和输出约束。Compose 从 `artifacts` 读取已生成的对照结果，打开网页本身不会触发评测调用。

真实模型使用 OpenAI 兼容的 Chat Completions 接口。获得授权后，通过本地环境配置 `RUNREVIEW_MODEL_PROVIDER=openai`、`RUNREVIEW_MODEL`、`RUNREVIEW_MODEL_API_KEY` 以及供应商要求的 `RUNREVIEW_MODEL_BASE_URL`。运行 `python evals/run.py --provider openai --split holdout --output artifacts/eval-real.json` 会发起真实模型调用，并写入原版评测页读取的文件。留存本机历史结果时可指定新的输出文件名。服务端持久化复盘调查预算，单次最多 4 次生成请求和 4 次调查工具调用。向量检索的请求与 Token 另行记录。[预算实现](backend/runreview/worker.py)

## 开发记录

这是个人项目，采用与编码 Agent 结对、按里程碑提交的方式开发。我负责定义科研工作流、审查交互和验收结果，编码 Agent 协助实现与回归验证。仓库最早的公开提交已经包含一套可运行实现。[实施进度](docs/PROGRESS.md)列出里程碑和验收证据。

详细的状态所有权、取证、评测与设计取舍见[工程复盘](docs/ENGINEERING.md)。了解适用范围可看[能力边界](docs/LIMITS.md)，现场讲解可使用[演示路径](docs/INTERVIEW.md)。

## 许可证

RunReview 自有代码和文档采用 [MIT 许可证](LICENSE)，便于复用和修改，发布副本时保留版权和许可声明。外部论文、数据和上游项目仍适用各来源的条件。 [示例素材来源](examples/public-traffic-class-weight/papers/README.md)

## 恢复演示和实现边界

[演示说明](docs/DEMO.md)包含恢复命令、定时演示和规则版本对照。

浏览器关闭后，后台服务在线时照常工作。主机停机期间调度暂停，服务启动后从 PostgreSQL 里的检查点恢复。复盘的最终报告只有一份，崩溃时尚未提交的模型响应可能触发再次请求。低样本和阈值是提示，稳定性仍需复核。
