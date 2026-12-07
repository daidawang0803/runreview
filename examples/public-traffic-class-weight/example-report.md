# CNN-LSTM 类别加权复盘

**Macro-F1 从 35.80% 降至 34.19%。** 在同一组 3,826 个加密流量样本上，MAIL 的召回升幅最大，P2P 的召回降幅最大。下面可以直接核对两次运行、单条预测和后续实验结果。

[查看错分证据](#错分证据) · [查看验证计划与结果](#验证计划与结果) · [数据来源](papers/README.md)

## 实验对照

- 基线 [`cnn-lstm-unweighted`](experiments/cnn-lstm-unweighted/run.json) 使用普通交叉熵。候选 [`cnn-lstm-balanced`](experiments/cnn-lstm-balanced/run.json) 启用平衡类别权重。
- 两侧使用相同的数据快照、测试样本、标签和评估协议。Macro-F1 是各类别 F1 的等权平均。
- 整体准确率从 1,824/3,826（47.67%）降至 1,571/3,826（41.06%）。
- MAIL 召回从 0/49（0%）升至 15/49（30.61%）。P2P 从 141/200（70.50%）降至 67/200（33.50%）。
- VOIP 召回从 538/565（95.22%）降至 452/565（80.00%）。VPN-CHAT 从 49/239（20.50%）降至 33/239（13.81%）。

## 错分证据

逐样本对齐后，83 条原本判对的 P2P 样本在加权后判错，另有 9 条原本判错的 P2P 样本被纠正，所以净少判对 74 条。83 条新增错分中，60 条被判成 VPN-P2P，23 条被判成 CHAT。

- 样本 **17858** 的真实标签为 P2P。基线预测为 P2P，候选预测为 VPN-P2P。[基线预测](experiments/cnn-lstm-unweighted/predictions.jsonl#L3650) · [候选预测](experiments/cnn-lstm-balanced/predictions.jsonl#L3650)
- 样本 **17914** 的真实标签为 P2P。基线预测为 P2P，候选预测为 CHAT。[基线预测](experiments/cnn-lstm-unweighted/predictions.jsonl#L3662) · [候选预测](experiments/cnn-lstm-balanced/predictions.jsonl#L3662)
- VPN-CHAT 有 27 条新增错分、11 条被纠正。27 条新增错分中有 22 条被判为 CHAT，例如样本 **5481**。[基线预测](experiments/cnn-lstm-unweighted/predictions.jsonl#L1095) · [候选预测](experiments/cnn-lstm-balanced/predictions.jsonl#L1095)

这些错分指出了值得复核的类别。论文调查未找到足以解释这些变化的原文依据。[历史模型调查](recorded-review.md)

## 验证计划与结果

接着验证一条实际建议。以完全加权为基线，将 `class_weight` 改成平衡权重的平方根，观察能否找回一部分 VPN-CHAT 召回。

- **固定条件** 沿用相同数据版本、固定分组划分、标签、CNN-LSTM 实现、随机种子 42、训练轮数、批大小与学习率。
- **开跑前的判读条件** VPN-CHAT 召回须提高，同时 MAIL 召回和整体 Macro-F1 至少维持基线。
- **实际结果** VPN-CHAT 从 33/239 升至 38/239，Macro-F1 从 34.19% 升至 34.79%，MAIL 从 15/49 降至 0/49。
- **判读** 本轮未支持假设。MAIL 未达到预设条件。这是已观察过的固定划分上的一次复跑。[复跑方式和记录](../../docs/RESEARCH.md)

本页是公开样例的只读报告。初始对照的两份预测文件随仓库提供；本地工作台可筛选完整错分清单和打开指标出处。
