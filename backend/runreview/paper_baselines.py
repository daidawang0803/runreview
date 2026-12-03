"""Versioned annotations for scores reported in research papers."""

from pathlib import PurePosixPath

from pydantic import Field, field_validator, model_validator

from .contracts import Contract, Key, Number, Registry, Run
from .comparison import Check


class PaperBaseline(Contract):
    id: Key
    title: str = Field(min_length=1, max_length=250)
    method: str = Field(min_length=1, max_length=150)
    paper: str = Field(min_length=1, max_length=800)
    page: int = Field(ge=1)
    table: str = Field(default="", max_length=120)
    task: Key
    dataset: Key
    split: str = Field(min_length=1, max_length=200)
    protocol: Key | None = None
    metric: Key
    definition_version: Key
    unit: str = Field(min_length=1, max_length=80)
    value: Number
    notes: str = Field(default="", max_length=500)
    file_hash: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")

    @field_validator("paper")
    @classmethod
    def path_is_relative(cls, value: str) -> str:
        path = PurePosixPath(value)
        if path.is_absolute() or ".." in path.parts or "\\" in value or path.suffix.lower() != ".pdf":
            raise ValueError("论文路径应为 papers/ 内的 PDF")
        return value

    @model_validator(mode="after")
    def validate_ratio(self):
        if self.unit == "ratio" and not 0 <= self.value <= 1:
            raise ValueError("ratio 数值应在 0 和 1 之间")
        return self


class PaperBaselines(Contract):
    baselines: list[PaperBaseline] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def unique_ids(self):
        if len({item.id for item in self.baselines}) != len(self.baselines):
            raise ValueError("论文基线 ID 必须唯一")
        return self


def reference_gaps(candidate: Run, paper_baselines: list[dict], registry: Registry, checks: list[Check]) -> list[dict]:
    catalog = {item.key: item for item in registry.metrics}
    measured = {item.metric: item.candidate for item in checks if item.slice_key is None and item.candidate is not None}
    results = []
    for source in paper_baselines:
        baseline = PaperBaseline.model_validate(source)
        spec = catalog.get(baseline.metric)
        value = measured.get(baseline.metric, candidate.metrics.get(baseline.metric))
        version = (candidate.metric_definition_versions or {}).get(baseline.metric, spec.definition_version if spec else None)
        task = candidate.task or (spec.task if spec else None)
        mismatches = []
        if not spec or version != baseline.definition_version or spec.unit != baseline.unit:
            mismatches.append("指标定义版本或单位不同")
        if candidate.dataset_snapshot_id != baseline.dataset or baseline.task != task:
            mismatches.append("数据快照或任务未对齐")
        if candidate.metric_registry_version != registry.registry_version:
            mismatches.append("候选指标注册表版本待核实")
        if value is None:
            mismatches.append("候选缺少该指标")
        delta = None if mismatches else (value - baseline.value) * (100 if spec.unit == "ratio" else 1)
        results.append({
            **baseline.model_dump(mode="json"), "candidate_value": str(value) if value is not None else None,
            "reference_delta": str(delta) if delta is not None else None,
            "candidate_unit": spec.unit if spec else None,
            "candidate_definition": version,
            "delta_unit": spec.delta_unit if delta is not None else None,
            "status": "reference_gap" if delta is not None else "side_by_side",
            "reason": "；".join(mismatches) if mismatches else (
                "论文报告值，训练和评估过程未经本项目复现"
                if candidate.eval_protocol_version == baseline.protocol else "论文划分或评估协议与候选未对齐"
            ),
        })
    return results
