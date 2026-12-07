"""Export reproducible RunReview bundles from public encrypted-traffic projects."""

from argparse import ArgumentParser
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from io import BytesIO
import json
from pathlib import Path
from shutil import copyfile
import sys
from types import SimpleNamespace
from zipfile import ZipFile

import numpy as np
from scipy.io import arff
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import accuracy_score, f1_score
from sklearn.model_selection import StratifiedGroupKFold
from sklearn.preprocessing import StandardScaler

from runreview.contracts import Prediction, Run, Slice, canonical_json, classification_measurements, read_package, split_fingerprint
from runreview.mlflow_bridge import publish_artifacts


SEED = 42
CONFIGURATIONS = {
    "simple": ("traffic-vpn-rf", "加密流量 · VPN 二分类", "iscx-a1-15s.arff", "iscx-paper.pdf",
               "比较随机森林容量时，VPN 和非 VPN 两个类别的召回有哪些变化？"),
    "medium": ("traffic-iscx-cnn-lstm", "加密流量 · 应用类型多分类", "iscx-b-14-15s.arff", "project-report.pdf",
               "CNN-LSTM 的类别加权能改善低频应用类别召回和 Macro-F1 吗？"),
    "advanced": ("traffic-etbert", "加密流量 · ET-BERT 包级分类", "iscx-vpn-service.zip", "et-bert.pdf",
                 "在同一小模型和同一包级测试集上，改变最大输入 Token 数会影响哪些服务类别？"),
}


def load_source(path: Path, name: str):
    # Only reviewed modules with class definitions or local data loading are imported.
    spec = spec_from_file_location(name, path)
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def load_flows(path: Path, load_dataset=None):
    normalized = path.with_suffix(".normalized.arff")
    lines = path.read_text(encoding="utf-8-sig").splitlines()
    normalized.write_text("\n".join(line.rstrip(",") if line.startswith("@") else line for line in lines) + "\n",
                          encoding="utf-8")
    if load_dataset:
        frame = load_dataset(str(normalized))
        raw_labels = frame["class1"].to_numpy()
        matrix = frame.drop(columns="class1").to_numpy(dtype=np.float64)
    else:
        rows, fields = arff.loadarff(normalized)
        raw_labels = rows["class1"].astype(str)
        matrix = np.column_stack([rows[name] for name in fields.names() if name != "class1"])
    valid = np.isfinite(matrix).all(axis=1)
    return matrix[valid], raw_labels[valid], np.flatnonzero(valid)


def fixed_holdout(matrix, labels):
    # Keep duplicate feature vectors on one side of the split.
    _, groups = np.unique(matrix, axis=0, return_inverse=True)
    folds = StratifiedGroupKFold(n_splits=5, shuffle=True, random_state=SEED)
    return next(folds.split(matrix, labels, groups))


def sample_author_packets(path):
    rng = np.random.default_rng(SEED)
    seen = set()
    splits = {}
    with ZipFile(path) as source:
        for partition, cap in (("train", 150), ("valid", 35), ("test", 60)):
            x = np.load(BytesIO(source.read(f"x_payload_{partition}.npy")), allow_pickle=False)
            y = np.load(BytesIO(source.read(f"y_{partition}.npy")), allow_pickle=False)
            counts = dict.fromkeys(map(int, np.unique(y)), 0)
            samples = []
            for index in rng.permutation(len(y)):
                label = int(y[index])
                if counts[label] >= cap:
                    continue
                normalized = " ".join(x[index].split())
                if normalized in seen:
                    continue
                seen.add(normalized)
                samples.append((f"{partition}-{index}", normalized.split(), label))
                counts[label] += 1
                if min(counts.values()) == cap:
                    break
            if min(counts.values()) != cap:
                raise ValueError(f"Not enough distinct examples per class for {partition}: {counts}")
            splits[partition] = samples
    return splits


def prepare_workspace(root, name, question, labels, paper, detail):
    for folder in ("project", "experiments", "papers"):
        (root / folder).mkdir(parents=True, exist_ok=True)
    path = root / "project/profile.toml"
    if not path.exists():
        label_map = "，".join(f"label_{i}={label}" for i, label in enumerate(labels))
        constraints = ["固定测试样本和评估口径，一次只改变一个变量", "训练集拟合，验证集选参，最后评估固定测试集",
                       "把解释写成待验证假设，考虑样本数和分布变化"]
        instructions = detail + " 类别映射为 " + label_map + "。"
        fields = {"name": name, "project_id": root.name, "task": "classification", "question": question,
                  "instructions": instructions, "primary_metric": "macro_f1", "constraints": constraints,
                  "allow_external_model": True}
        path.write_text("\n".join(f"{key} = {json.dumps(value, ensure_ascii=False)}" for key, value in fields.items()) + "\n",
                        encoding="utf-8")
    if paper and not (root / "papers" / paper.name).exists():
        copyfile(paper, root / "papers" / paper.name)


def architecture(model_nodes, input_name="ISCX 流统计特征"):
    definitions = [("input", input_name, "input", []), *model_nodes, ("output", "类别预测", "output", [])]
    return {"nodes": [{"id": key, "label": label, "kind": kind, "parameter_keys": params}
                      for key, label, kind, params in definitions],
            "edges": [{"source": previous[0], "target": current[0]} for previous, current in zip(definitions, definitions[1:])]}


def export(root, run_id, model, dataset_id, protocol, row_ids, labels, predicted, params, graph):
    rows = [Prediction(sample_id=str(key), y_true=int(known), y_pred=int(estimated))
            for key, known, estimated in zip(row_ids, labels, predicted, strict=True)]
    raw = b"".join(canonical_json(row.model_dump(mode="json")) + b"\n" for row in rows)
    measurements = classification_measurements(rows)
    labels_and_counts = {label: Slice(recall=item.value, support=item.support, true_positive=int(item.numerator)).model_dump(mode="json")
                         for (metric, label), item in measurements.items() if metric == "recall" and label}
    metrics = {metric: str(item.value) for (metric, label), item in measurements.items() if label is None}
    assert abs(float(metrics["accuracy"]) - accuracy_score(labels, predicted)) < 1e-9
    assert abs(float(metrics["macro_f1"]) - f1_score(labels, predicted, average="macro", zero_division=0)) < 1e-9
    bundle = Run.model_validate({
        "schema_version": 1, "task": "classification", "project_id": root.name, "run_id": run_id, "model": model,
        "code_version": "traffic-acceptance-v1", "dataset_snapshot_id": dataset_id,
        "eval_protocol_version": protocol, "metric_registry_version": "metrics-v1", "test_n": len(rows), "train_seed": SEED,
        "split_fingerprint": split_fingerprint(row.sample_id for row in rows), "params": params,
        "metrics": metrics, "slice_metrics": labels_and_counts, "architecture": graph,
        "artifacts": {"predictions": {"name": "predictions.jsonl", "sha256": sha256(raw).hexdigest()}},
    })
    manifest = canonical_json(bundle.model_dump(mode="json"))
    read_package(manifest, raw)
    publish_artifacts(root / "experiments" / run_id, manifest, raw)
    print(json.dumps({"run": run_id, "n": len(rows), "metrics": metrics, "split": bundle.split_fingerprint.digest,
                      "slices": labels_and_counts}, ensure_ascii=False), flush=True)


def train_cnn_lstm(features, labels, training, testing, path, *, weak_only=False):
    import torch

    torch.set_num_threads(2)
    module = load_source(path / "models.py", "upstream_traffic_models")
    scaler = StandardScaler().fit(features[training])
    x_train = torch.tensor(scaler.transform(features[training]), dtype=torch.float32).unsqueeze(1)
    x_test = torch.tensor(scaler.transform(features[testing]), dtype=torch.float32).unsqueeze(1)
    train_labels = torch.as_tensor(labels[training], dtype=torch.long)
    classes = len(np.unique(labels))
    counts = torch.bincount(train_labels, minlength=classes)
    weights = len(training) / (classes * counts)
    variants = (("cnn-lstm-unweighted", "uniform", None), ("cnn-lstm-balanced", "balanced", weights))
    if weak_only:
        variants = (("cnn-lstm-sqrt-balanced", "sqrt-balanced", weights.sqrt()),)
    for name, class_weight, criterion_weights in variants:
        torch.manual_seed(SEED)
        net = module.HybridCNNLSTM(features.shape[1], classes, config_path=str(path / "config.yaml"))
        optimizer = torch.optim.Adam(net.parameters(), lr=0.001)
        criterion = torch.nn.CrossEntropyLoss(weight=criterion_weights)
        for _ in range(7):
            net.train()
            for batch in torch.randperm(len(training)).split(256):
                optimizer.zero_grad()
                criterion(net(x_train[batch]), train_labels[batch]).backward()
                optimizer.step()
        net.eval()
        with torch.no_grad():
            predicted = torch.cat([net(batch).argmax(dim=1) for batch in x_test.split(256)]).numpy()
        yield name, "cnn-lstm", predicted, {"class_weight": class_weight, "loss": "cross-entropy", "epochs": 7, "batch_size": 256,
                                          "learning_rate": 0.001}, architecture([
            ("scale", "训练集标准化", "preprocessing", []), ("cnn", "1D-CNN", "model", []),
            ("lstm", "LSTM", "model", []), ("head", "分类头", "model", ["class_weight", "loss"]),
        ])


def train_forest(features, labels, training, testing):
    for size in (25, 100):
        model = RandomForestClassifier(n_estimators=size, min_samples_split=2, random_state=SEED, n_jobs=4)
        model.fit(features[training], labels[training])
        yield f"rf-{size}", "random-forest", model.predict(features[testing]), {
            "n_estimators": size, "min_samples_leaf": 1, "max_depth": None, "min_samples_split": 2,
        }, architecture([("forest", "随机森林", "model", ["n_estimators", "min_samples_leaf"])])


def train_etbert(source, packets):
    import torch

    torch.set_num_threads(3)
    sys.path.insert(0, str(source.resolve()))
    module = load_source(source / "run_classifier.py", "upstream_etbert")
    options = ArgumentParser(add_help=False)
    module.finetune_opts(options)
    options = options.parse_args(["--train_path", "local", "--dev_path", "local"])
    vars(options).update(json.loads((source / "models/bert/tiny_config.json").read_bytes()))
    vocabulary = {token: i for i, token in enumerate(("[PAD]", "[UNK]", "[CLS]", "[SEP]"))}
    for _, words, _ in packets["train"]:
        for word in words:
            vocabulary.setdefault(word, len(vocabulary))
    classes = len({entry[2] for entry in packets["train"]})
    vars(options).update(tokenizer=SimpleNamespace(vocab=vocabulary), labels_num=classes, pooling="first",
                         soft_targets=False, soft_alpha=0.5)

    def features(samples, width):
        tokens, masks, truths = [], [], []
        for _, words, label in samples:
            content = [2] + [vocabulary.get(word, 1) for word in words[:width - 2]] + [3]
            padding = width - len(content)
            tokens.append(content + [0] * padding)
            masks.append([1] * len(content) + [0] * padding)
            truths.append(label)
        return torch.tensor(tokens), torch.tensor(masks), torch.tensor(truths)

    for width in (32, 64):
        torch.manual_seed(SEED)
        model = module.Classifier(options)
        module.load_or_initialize_parameters(options, model)
        optimizer = torch.optim.AdamW(model.parameters(), lr=0.0008)
        x_train, m_train, y_train = features(packets["train"], width)
        x_dev, m_dev, y_dev = features(packets["valid"], width)
        x_test, m_test, _ = features(packets["test"], width)

        def inference(data, mask):
            model.eval()
            with torch.inference_mode():
                return torch.cat([model(x, None, m)[1].argmax(dim=1)
                                  for x, m in zip(data.split(64), mask.split(64), strict=True)]).numpy()

        best, best_score = None, -1.0
        for epoch in range(1, 7):
            model.train()
            for indices in torch.randperm(len(x_train)).split(64):
                optimizer.zero_grad()
                loss, _ = model(x_train[indices], y_train[indices], m_train[indices])
                loss.backward()
                optimizer.step()
            score = f1_score(y_dev.numpy(), inference(x_dev, m_dev), average="macro", zero_division=0)
            if score > best_score:
                best_score, best = score, {key: tensor.detach().clone() for key, tensor in model.state_dict().items()}
            print(f"etbert-{width} epoch {epoch} validation Macro-F1={score:.4f}", flush=True)
        model.load_state_dict(best)
        yield f"etbert-seq{width}", "etbert-tiny", inference(x_test, m_test), {
            "seq_length": width, "layers_num": options.layers_num, "hidden_size": options.hidden_size,
            "pretraining": "none", "learning_rate": 0.0008, "max_epochs": 6, "batch_size": 64,
        }, architecture([("limit", "Token 截断与填充", "preprocessing", ["seq_length"]),
                         ("encoder", "双层 Transformer 编码器", "model", ["layers_num", "hidden_size"]),
                         ("head", "分类头", "model", [])], input_name="作者发布的包级 Token")


def advanced(source, raw, root, name, question, paper):
    packets = sample_author_packets(raw)
    test = packets["test"]
    labels = [entry[2] for entry in test]
    prepare_workspace(root, name, question, [f"作者数据 ID {i}" for i in sorted(set(labels))], paper,
                      "沿用论文作者 ISCX-VPN-Service 的 train、valid、test 划分，从每类分别取 150/35/60 条。"
                      "本次使用 ET-BERT Tiny 分类器从头训练，仅改输入长度。公开包级数据未附会话 ID。")
    baseline_record = root / "papers/baselines.json"
    if not baseline_record.exists():
        baseline_record.write_bytes(canonical_json({"baselines": [{
            "id": "etbert-paper-service", "title": "ET-BERT: A Contextualized Datagram Representation with Pre-training Transformers for Encrypted Traffic Classification",
            "method": "论文 ET-BERT(packet)", "paper": paper.name, "page": 6, "table": "Table 2",
            "task": "classification", "dataset": "iscx-vpn-service-paper-full", "split": "包级 8/1/1，论文完整设置",
            "protocol": "etbert-www2022-paper", "metric": "macro_f1", "definition_version": "macro-f1-v1",
            "unit": "ratio", "value": "0.9890", "notes": "论文用预训练模型和完整数据划分。本地用 Tiny 分类器从头训练与固定子集。",
        }]}))
    snapshot = "etbert-service-subset-" + sha256(raw.read_bytes()).hexdigest()[:20]
    protocol = "etbert-author-splits-dedup-subset-v1"
    for run_id, model, predicted, params, graph in train_etbert(source, packets):
        export(root, run_id, model, snapshot, protocol, [entry[0] for entry in test], labels, predicted, params, graph)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("case", choices=tuple(CONFIGURATIONS))
    parser.add_argument("--sources", type=Path, default=Path("artifacts/traffic-acceptance/sources"))
    parser.add_argument("--workspaces", type=Path, default=Path("research-workspaces"))
    parser.add_argument("--weak-candidate", action="store_true", help="For medium: run only the square-root-weight validation candidate.")
    args = parser.parse_args()
    if args.weak_candidate and args.case != "medium":
        parser.error("--weak-candidate only applies to the CNN-LSTM medium case")
    project_id, name, dataset_name, paper_name, question = CONFIGURATIONS[args.case]
    source = args.sources / ("etbert" if args.case == "advanced" else args.case)
    raw = source / dataset_name
    root = args.workspaces / project_id
    if args.case == "advanced":
        advanced(source, raw, root, name, question, source / paper_name)
        return
    loader = load_source(source / "preprocessing.py", "upstream_vpn_preprocessing").load_dataset if args.case == "simple" else None
    features, labels, sample_ids = load_flows(raw, loader)
    class_names, labels = np.unique(labels, return_inverse=True)
    prepare_workspace(root, name, question, class_names, source / paper_name,
                      "公开 ISCXVPN2016 的 15s 特征，按完全相同的特征向量分组切分。源表缺少采集会话 ID。")
    training, testing = fixed_holdout(features, labels)
    dataset_id = "iscx2016-" + sha256(raw.read_bytes()).hexdigest()[:24]
    if args.case == "simple":
        outputs = train_forest(features, labels, training, testing)
    else:
        outputs = train_cnn_lstm(features, labels, training, testing, source, weak_only=args.weak_candidate)
    for run_id, model, predicted, params, graph in outputs:
        export(root, run_id, model, dataset_id, "iscx-feature-group-v1", sample_ids[testing], labels[testing], predicted, params, graph)


if __name__ == "__main__":
    main()
