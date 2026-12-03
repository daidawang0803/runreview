"""User-confirmed preferences backed by Mem0 OSS, with no inferred memories."""

from __future__ import annotations

from hashlib import sha256
import os
from threading import Lock
from uuid import UUID

from openai import APIError
from sqlalchemy.engine import make_url

from .repository import Problem


COOKIE = "runreview_researcher"


class Preferences:
    def __init__(self, settings):
        self.settings = settings
        self._backend = None
        self._lock = Lock()

    @property
    def enabled(self):
        return bool(self.settings.model_provider == "openai" and self.settings.model_base_url
                    and os.getenv("RUNREVIEW_MODEL_API_KEY"))

    def backend(self):
        if not self.enabled:
            raise Problem(409, "MEMORY_UNAVAILABLE", "请先配置工作台的向量服务")
        with self._lock:
            if self._backend is not None:
                return self._backend
            os.environ.setdefault("MEM0_TELEMETRY", "false")
            from mem0 import Memory

            endpoint = self.settings.model_base_url
            key = os.environ["RUNREVIEW_MODEL_API_KEY"]
            url = make_url(self.settings.database_url).set(drivername="postgresql")
            version = sha256(f"{endpoint}|{self.settings.embedding_model}".encode()).hexdigest()[:10]
            self._backend = Memory.from_config({
                "history_db_path": ":memory:",
                "vector_store": {"provider": "pgvector", "config": {
                    "connection_string": url.render_as_string(hide_password=False),
                    "collection_name": "runreview_mem0_" + version,
                    "embedding_model_dims": 1024, "hnsw": False,
                }},
                "embedder": {"provider": "openai", "config": {
                    "model": self.settings.embedding_model, "api_key": key,
                    "openai_base_url": endpoint, "embedding_dims": 1024,
                }},
                "llm": {"provider": "openai", "config": {
                    "model": self.settings.model_name, "api_key": key, "openai_base_url": endpoint,
                }},
            })
            return self._backend

    @staticmethod
    def _items(result: dict, owner: UUID):
        return [{"id": item["id"], "text": item["memory"],
                 "prefer_saved_outputs": (item.get("metadata") or {}).get("prefer_saved_outputs") is True}
                for item in result["results"]
                if item.get("user_id") == str(owner) and item.get("memory")]

    def list(self, owner: UUID):
        return self._items(self.backend().get_all(filters={"user_id": str(owner)}, top_k=40), owner)

    def shortlist(self, owner: UUID, task: str, *, semantic: bool = True):
        saved = self.list(owner)
        if len(saved) <= 5:
            return saved
        pinned = next((item for item in saved if item["prefer_saved_outputs"]), None)
        hits = []
        if semantic:
            generic = ("文献借鉴、快速迭代、研究空白、发表目标、实验成本、指标保护、验证习惯。"
                       + {"classification": "分类与错分分析", "qa": "问答与证据检索"}.get(task, "研究工作流"))
            try:
                hits = self._items(self.backend().search(generic, filters={"user_id": str(owner)}, top_k=5), owner)
            except APIError:
                pass
        ordered = ([pinned] if pinned else []) + hits + saved
        return list({item["id"]: item for item in ordered}.values())[:5]

    def add(self, owner: UUID, text: str, prefer_saved_outputs: bool = False):
        saved = self.list(owner)
        present = next((item for item in saved if item["text"] == text), None)
        if present:
            if present["prefer_saved_outputs"] == prefer_saved_outputs:
                return saved
            return self.change(owner, UUID(present["id"]), text, prefer_saved_outputs)
        if len(saved) >= 40:
            raise Problem(409, "MEMORY_LIMIT", "已保存 40 条偏好，请先整理旧偏好")
        self.backend().add(text, user_id=str(owner), metadata={"confirmed": True, "prefer_saved_outputs": prefer_saved_outputs},
                           infer=False)
        return self.list(owner)

    def change(self, owner: UUID, memory_id: UUID, value: str | None, prefer_saved_outputs: bool | None = None):
        backend = self.backend()
        current = backend.get(str(memory_id))
        if not current or current.get("user_id") != str(owner):
            raise Problem(404, "PREFERENCE_NOT_FOUND", "找不到这条偏好")
        if value is None:
            backend.delete(str(memory_id))
        elif prefer_saved_outputs is None:
            backend.update(str(memory_id), text=value)
        else:
            backend.update(str(memory_id), text=value, metadata={"confirmed": True, "prefer_saved_outputs": prefer_saved_outputs})
        return self.list(owner)
