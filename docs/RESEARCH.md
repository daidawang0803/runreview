# 科研工作台演示与接口

## 准备两个公开项目

以下命令在 `runreview` 目录运行。PowerShell 示例使用 Python 3.12，先执行 `python -m pip install -e ".[server,research,dev]"`。若改用了其他挂载父目录，把示例中的 `research-workspaces` 换成对应路径。

```powershell
python scripts/generate_digits.py
python scripts/prepare_research_demo.py research-workspaces/digits-study setup
python scripts/prepare_research_demo.py research-workspaces/digits-study baseline
```

启动 `docker compose up --build --wait --wait-timeout 180`。在 [本地工作台](http://127.0.0.1:8787) 连接 `digits-study`，确认 `forest-leaf5` 出现。保持网页打开，然后在命令行发布 `forest-full`。

```powershell
python scripts/prepare_research_demo.py research-workspaces/digits-study candidate
```

正常训练时，把清单和附件写到已有项目的 `experiments/` 即可。下面把随机森林的实验直接记录到 MLflow，然后导出。用相同 `run_id` 和完全一样的内容再次导出，工作台仍显示同一条运行。已使用过的 ID 要换模型或评估协议时，请分配新的 ID。

```powershell
python scripts/generate_digits.py --only forest-full --tracking-uri sqlite:///tracking.db --output research-workspaces/digits-study/experiments
```

在首页选 `forest-leaf5` 并点「保存为项目基线」，再选 `forest-full` 为本次候选。「仅对比指标」会显示两个同划分 run 的正式差值。参考论文第 5 页 Table 2 的 97.30% 是另一套划分与随机种子下的平均值，单列参考差值。尝试 `--only forest-paper-rf --output research-workspaces/digits-study/experiments` 可生成按公开描述使用 300 棵树、`sqrt` 特征、完整长成树的本地复现。它保留本项目的测试划分，可选为正式对比的基线。

配置受授权的百炼 Chat Completions 和嵌入接口后，公开演示配置允许模型读取相关片段。选择候选并点击「生成 Agent 复盘」。在「逐样本错分复核」点一个召回变化类别，可跳到相应的新增错分或已纠正样本。在「下一步验证」查看通过核验的论文线索，或者打开证据不足时列出的待验证问题。打开引用可跳到原 PDF 的物理页。「记录到项目 Wiki」会写出 Markdown 方法卡，状态可记录计划验证、已试和放弃，并链接回论文与实验报告。

问答演示和仅含无关论文的保护用例使用同样的目录结构。

```powershell
foreach ($phase in @('setup', 'baseline', 'candidate')) {
  python scripts/prepare_research_demo.py research-workspaces/qa-study $phase --qa
  python scripts/prepare_research_demo.py research-workspaces/digits-unrelated $phase --unrelated-only
}
```

`qa-study` 含根据 RAGAS 方法编写、人工标注的 3 道受控问答案例。这些文件用于测试数据契约和指标分母。报告可按问题点开陈述并对照上下文判断和事实判断。旧版样例是 3/5 的上下文支持率与 2/5 的无依据断言率，候选样例是 2/3 和 0/3。另有一条未标注的陈述，两项分母均不包含它。

## 加密流量验收复跑

三组运行保存在 `research-workspaces/traffic-vpn-rf`、`traffic-iscx-cnn-lstm` 和 `traffic-etbert`。已下载的源文件位于 `artifacts/traffic-acceptance/sources/`，按 `simple`、`medium` 和 `etbert` 分目录。复跑使用 Python 3.12、当前 RunReview 的开发依赖，以及 PyTorch CPU、PyYAML、tqdm 和 six。

- 简单组使用 `adriapuga/Clasificador-Trafico-Encriptado` 的 `1beffdf`，保留作者的 ARFF 加载器与随机森林设定。用脚本规范化 ARFF 表头，按完全相同的流特征分组切分，固定测试行，只改 25/100 棵树。 [源码](https://github.com/adriapuga/Clasificador-Trafico-Encriptado/tree/1beffdf3fb0f32b105b72e40b678e8a8208dd31e)
- 中等组使用 `Jaifin-aloor/Encrypted-Traffic-Classification-Using-Deep-Learning` 的 `f46490b`。用仓库里的 `HybridCNNLSTM` 和 14 类 ARFF，标准化只在训练集拟合，两边各训练 7 轮。控制项是交叉熵的类别权重。 [源码](https://github.com/Jaifin-aloor/Encrypted-Traffic-Classification-Using-Deep-Learning/tree/f46490be44bf8dfc73f598fb8b53ef7e020b6e64)
- 复杂组使用 `linwhitehat/ET-BERT` 的 `d594706`、作者公开的 ISCX-VPN-Service 包级样本以及作者的 Tiny 分类器。从原 train、valid、test 每类分别取 150、35、60 条，跨选中集合排除完全重复序列，训练集建词表，验证集选模型。两边从头训练，只改输入长度。文献原值用第 6 页 Table 2，工作台把本地子集和论文完整预训练设置并列显示。 [源码](https://github.com/linwhitehat/ET-BERT/tree/d59470624acd11405f9e88da650cf3bf65521e9a) · [作者数据](https://github.com/linwhitehat/ET-BERT/blob/d59470624acd11405f9e88da650cf3bf65521e9a/datasets/README.md) · [原文](https://arxiv.org/pdf/2202.06335#page=6)

```powershell
$env:PYTHONPATH = 'backend'
python scripts/traffic_acceptance.py simple
python scripts/traffic_acceptance.py medium
python scripts/traffic_acceptance.py advanced
.\scripts\verify_traffic.ps1
```

`verify_traffic.ps1` 从三个项目读取已自动发现的运行，配置对应类别规则，等待真实模型报告发布并导出逐样本复核到 `artifacts/traffic-acceptance`。两组 ARFF 和包级样本均缺少采集会话标识，实验检验导入、复算和诊断路径，适用范围以这些固定子集为准。

### 一次实际验证 · 弱类别加权

从加密流量报告中针对 VPN-CHAT 的待验证问题创建计划，验证基线选 `cnn-lstm-balanced`。先记录判读条件，要求 VPN-CHAT 召回提高，MAIL 召回与总体 Macro-F1 至少维持。保持同一 CNN-LSTM、数据划分、种子 42、7 个 epoch、批大小和学习率，只把平衡权重 `w` 换成 `sqrt(w)`。

```powershell
$env:PYTHONPATH = 'backend'
python scripts/traffic_acceptance.py medium --workspaces artifacts/validation-runs --weak-candidate
```

把生成的 `cnn-lstm-sqrt-balanced` 运行包放入项目的 `experiments/`。工作台同步后在原报告的验证计划里选择「关联新实验」。实测 VPN-CHAT 从 **33/239** 提升至 **38/239**，Macro-F1 从 **34.19%** 提升至 **34.79%**，MAIL 从 **15/49** 降至 **0/49**。工作台确认记录中只有 `class_weight` 变化，评估口径可比。由于 MAIL 守护指标下降，判读为「未支持假设」。这是在已观察过的固定测试集上的单次探索性验证。

## 接入训练方的结果

在分类项目的评估脚本中接一次导出。为相同测试集合沿用样本 ID、数据快照和指标口径版本。为每次训练传入独立的 `run_id`，并沿用项目定义的整数类别编码。

```python
from runreview.export import write_classification_run

write_classification_run(
    project_root,
    run_id,
    sample_ids=test_ids,
    y_true=y_test,
    y_pred=y_pred,
    model="etbert-base",
    code_version=git_commit,
    dataset_snapshot_id=dataset_version,
    eval_protocol_version="fixed-holdout-v1",
    train_seed=42,
    params={"class_weight": "balanced"},
    label_names={0: "Mail", 1: "VoIP"},
)
```

导出器在连接目录内原子写出运行包并计算指标。已使用的运行 ID 可以重试同内容，内容有变化时须用新 ID。项目首页选择可复用的基线，工作台把运行名保存到 `project/profile.toml` 的 `baseline_run_id`。这个设置随项目目录移动保留，在新工作台重新同步对应运行后即可使用。

- `run.json` 使用实验契约，通常由训练/评估代码生成。`predictions.jsonl` 的文件名、校验和与清单声明一致。目录导入自动绑定连接的项目。手动上传仍按清单的项目 ID 检查。
- `result.json` 可使用相同字段，目录导入补齐 `project_id` 和常用版本字段。`result.csv` 恰好一行，字段至少包含 `run_id,model,code_version,test_n,metric_accuracy` 或同任务其他指标。能核对时写清 `dataset_snapshot_id`、`eval_protocol_version`、`split_fingerprint_algo`、`split_fingerprint_digest`。
- 分类 JSONL 每行包含 `sample_id`、整数 `y_true`、整数 `y_pred`。问答要求清单 `task="qa"`，每行包含 `sample_id`、`question` 和 `claims`。每个陈述包含 `text`、`context_supported`（`true`、`false` 或 `null`）、`adjudication`（`supported`、`unsupported`、`contradicted` 或 `null`）及可选 `context_ref`。
- `papers/baselines.json` 是 `{"baselines":[...]}`。每条记录填写 `id`、`title`、`method`、`paper`（相对 `papers/`）、`page`、`table`、`task`、`dataset`（核实后的数据快照 ID）、`split`、`protocol`、`metric`、`definition_version`、`unit`、`value` 和 `notes`。可参考演示生成的数据。数据集或指标口径不同的条目只显示双方值和差异原因。
- 训练记录可用 `mlflow.sklearn.autolog`。项目适配器 `record_package` 上传含来源的清单和预测，`runreview mlflow-export <tracking-uri> <mlflow-run-id> <experiments-directory>` 在 MLflow 运行完成后发布。

## 评测复现与判读

将 `forest-shallow` 和 `forest-other-split` 的完整运行目录从 `artifacts/digits` 复制到 `digits-study/experiments/` 后，分别运行下列命令。生成文件放在宿主 `artifacts`，网页会自动列出版本。已配置 qwen-plus 的 Worker 会使用公开场景发起模型请求。

```powershell
docker compose exec -T worker python evals/research.py --cases evals/research-cases-v1.json --allow-model --split development --output /tmp/research-eval-development.json
docker compose cp worker:/tmp/research-eval-development.json ./artifacts/research-eval-development.json
docker compose exec -T worker python evals/research.py --cases evals/research-cases-v1.json --allow-model --split holdout --output /tmp/research-eval-holdout.json
docker compose cp worker:/tmp/research-eval-holdout.json ./artifacts/research-eval-holdout.json
```

固定清单和 LangGraph 使用相同的生成逻辑、语料和上限。固定清单按配置、失败样本、论文原文固定查找。Agent 可以选择进一步查阅的证据和论文搜索词。评测记录的证据召回是命中的预期证据项数除以预期总数，可与建议质量独立复核。

- **引文存在率**由程序核验，分母为发布建议的引文数。原句可在索引后的文段中找到才算通过。
- **引文支持率**用人工逐条判读，引文需要支持建议采用的研究思路，分母只含已判读引文。
- **无依据断言率**以已判读的可核实陈述为分母，缺证或矛盾才计入分子。明确标为待验证的假设可按理由记录，不当作已发生事实。
- **建议可验证率**以已判读的建议为分母。确认变量、对照和指标能否一起满足该案例的约束。
- **耗时和 Token**用该次执行的真实计数。首次建索引时包括向量化开销。无分母的指标显示为无可计数项。

`--result` 与 `--annotations` 可对已有生成文件合并判读，无需重跑模型。`output_hash` 绑定原始建议，防止把一次评测的判读贴到另一次模型输出。固定保留集由 `evals/research-cases-v1.json` 定义。网页可以切换评测版本和展开漏项或未通过的案例。

新版约定、独立判读流程和成本口径见[复盘评测记录](EVALUATION.md)。在报告顶部点「导出 Markdown」，可下载本次已发布结果。把文件放到项目根目录后，文件中的实验产物路径和论文页码能对应本机材料。导出包含当前观察、下一轮控制条件和证据编号。

浏览器复现从 `web` 目录运行。将 `RUNREVIEW_E2E_WORKSPACE_PARENT` 指向挂载到 Compose 的本机父目录，`RUNREVIEW_WEB_URL` 指向被测实例。自动发现用 `npm run test:e2e -- tests/research-workspace.spec.ts`。准备 `digits-study`、`qa-study`、实测评测文件和公开论文后，设 `RUNREVIEW_LIVE_RESEARCH=1`，再运行 `npm run test:e2e -- tests/research-live.spec.ts --retries=1`。真实模型输出失败时，报告会保留指标、检索片段和校验降级说明，可在时间线确认。

## 持久化与外部服务

Docker 宿主在线时，API 与 Worker 在后台运行，挂载的目录可长期保留。Worker 按「比较 → 调查 → 发布」记录检查点，租约代次拒绝迟到的写入。LangGraph 管理调查步骤，Worker 重启可重做尚未提交的调查，已发出的模型调用可能计费两次。

未启用外部模型时，项目可以使用本地指标对照和全文检索。启用时，后端将该项目的诊断片段送至已配置供应商。跨项目偏好与浏览器 Cookie 绑定，使用不同浏览器档案可分别存储。偏好向量和正文保存在本机 PostgreSQL 的 Mem0 集合。已生成报告包含提交当时采用的偏好快照，工作台只向对应浏览器显示该快照。Wiki 和项目研究设定是项目本地文件。
