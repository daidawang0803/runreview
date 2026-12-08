"""Versioned PDF extraction and hybrid paper retrieval."""

from __future__ import annotations

from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
import re
import unicodedata

from openai import APIError
from sqlalchemy import and_, case, func, literal_column, or_, select
from sqlalchemy.dialects.postgresql import insert

from .contracts import digest
from .schema import paper_chunks, paper_lexical_index
from .workspaces import inside, read_bounded

INDEX_VERSION = "pymupdf-blocks-v1"
DIMENSIONS = 1024
MAX_BYTES = 40 * 1024 * 1024
ALLOWED_STOP = {"the", "and", "for", "with", "from", "what", "which", "this", "that", "have", "how", "are", "when", "into"}


def tokens(text: str) -> list[str]:
    return list(dict.fromkeys(word for word in re.findall(r"[a-z][a-z0-9]{2,}|[\u3400-\u9fff]{2,}", text.lower())
                              if word not in ALLOWED_STOP))


def normalize_text(text: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", text).split())


def extract_pdf(raw: bytes, path: str, expected_hash: str) -> list[dict]:
    import pymupdf

    if sha256(raw).hexdigest() != expected_hash:
        raise ValueError("PDF 已改变，请重新同步项目后发起诊断")
    rows = []
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        if doc.needs_pass:
            raise ValueError("PDF 需要密码")
        title = normalize_text((doc.metadata or {}).get("title") or "") or Path(path).stem
        heading = ""
        for index, page in enumerate(doc):
            if index >= 80:
                raise ValueError("PDF 超过 80 页，请把相关章节作为单独文件导入")
            for paragraph in page.get_text("blocks", sort=True):
                if len(paragraph) < 7 or paragraph[6] != 0:
                    continue
                text = normalize_text(paragraph[4])
                if len(text) < 100 and re.match(r"^(?:\d+(?:\.\d+)*[.)]?\s+|abstract$)", text, re.I):
                    heading = text
                words = text.split()
                start = 0
                while start < len(words):
                    end = min(start + 135, len(words))
                    excerpt = " ".join(words[start:end])
                    if len(excerpt) >= 65:
                        rows.append({
                            "id": digest([INDEX_VERSION, path, expected_hash, index + 1, len(rows)]),
                            "path": path, "file_hash": expected_hash, "title": title[:250],
                            "page": index + 1, "section": heading[:200], "body": excerpt[:1800],
                        })
                    if end == len(words):
                        break
                    start = end - 15
    if not rows:
        raise ValueError("PDF 未提取到可检索正文")
    if len(rows) > 400:
        raise ValueError("PDF 分段超过 400 个，请缩小导入范围")
    return rows


@dataclass
class PaperIndex:
    engine: object
    project_id: str
    documents: list[dict]
    embedding_model: str
    client: object | None = None
    notes: list[str] = field(default_factory=list)
    embedding_requests: int = 0
    embedding_tokens: int = 0
    method: str = "lexical"
    _records: list[dict] = field(default_factory=list)

    @property
    def corpus_version(self) -> str:
        return digest([INDEX_VERSION, self.documents, self.embedding_model])

    def _scope(self):
        return and_(paper_chunks.c.project_id == self.project_id, or_(*[
            and_(paper_chunks.c.path == doc["path"], paper_chunks.c.file_hash == doc["sha256"])
            for doc in self._records
        ]))

    def _embed(self, strings: list[str]) -> list[list[float]]:
        self.embedding_requests += 1
        response = self.client.embeddings.create(model=self.embedding_model, input=strings, dimensions=DIMENSIONS)
        self.embedding_tokens += response.usage.total_tokens if response.usage else 0
        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != len(strings) or any(len(item.embedding) != DIMENSIONS for item in data):
            raise ValueError("向量接口返回了意外的维度或记录数")
        return [item.embedding for item in data]

    def prepare(self, root: Path) -> None:
        if len(self.documents) > 12:
            self.notes.append("本次诊断最多索引 12 份 PDF")
        for doc in self.documents[:12]:
            scope = and_(paper_chunks.c.project_id == self.project_id, paper_chunks.c.path == doc["path"],
                         paper_chunks.c.file_hash == doc["sha256"])
            try:
                with self.engine.connect() as conn:
                    stored = conn.scalar(select(paper_chunks.c.id).where(scope).limit(1))
                if stored is None:
                    papers = inside(root, root / "papers")
                    raw = read_bounded(inside(papers, root / doc["path"]), MAX_BYTES)
                    rows = extract_pdf(raw, doc["path"], doc["sha256"])
                    with self.engine.begin() as conn:
                        stmt = insert(paper_chunks)
                        conn.execute(stmt.on_conflict_do_nothing(), [entry | {"project_id": self.project_id} for entry in rows])
                self._records.append(doc)
            except (OSError, ValueError, RuntimeError) as error:
                self.notes.append(f"{doc['name']} · {error if isinstance(error, ValueError) else 'PDF 无法解析'}")
        if self.client is None or not self._records:
            return
        wrong_model = or_(paper_chunks.c.embedding_model.is_(None), paper_chunks.c.embedding_model != self.embedding_model)
        with self.engine.connect() as conn:
            pending = conn.execute(select(paper_chunks.c.id, paper_chunks.c.body)
                                   .where(self._scope(), wrong_model).order_by(paper_chunks.c.id).limit(240)).all()
        if len(pending) == 240:
            self.notes.append("本次向量化最多补齐 240 个片段，其他片段仍可全文检索")
        for first in range(0, len(pending), 8):
            batch = pending[first:first + 8]
            try:
                vectors = self._embed([item.body for item in batch])
            except (APIError, ValueError):
                self.notes.append("向量接口暂不可用，保留全文检索")
                break
            with self.engine.begin() as conn:
                for item, vector in zip(batch, vectors):
                    conn.execute(paper_chunks.update().where(
                        paper_chunks.c.project_id == self.project_id, paper_chunks.c.id == item.id
                    ).values(embedding=vector, embedding_model=self.embedding_model))

    def search(self, query: str, limit: int = 5, *, method_phrases: tuple[str, ...] = ()) -> list[dict]:
        if not self._records:
            return []
        words = tokens(query)[:18]
        columns = [paper_chunks.c.id, paper_chunks.c.path, paper_chunks.c.file_hash, paper_chunks.c.title,
                   paper_chunks.c.page, paper_chunks.c.section, paper_chunks.c.body]
        if method_phrases:
            body = func.lower(paper_chunks.c.body)
            matches = [body.contains(phrase, autoescape=True) for phrase in method_phrases]
            score = sum(case((match, 2 ** (len(matches) - order - 1)), else_=0) for order, match in enumerate(matches))
            with self.engine.connect() as conn:
                rows = conn.execute(select(*columns).where(self._scope(), or_(*matches)).order_by(
                    score.desc(), paper_chunks.c.path, paper_chunks.c.page, paper_chunks.c.id).limit(24)).mappings().all()
            seen = set()
            chosen = []
            for row in rows:
                position = (row["path"], row["page"])
                if position not in seen:
                    chosen.append(dict(row))
                    seen.add(position)
                if len(chosen) >= limit:
                    break
            return chosen
        vector = None
        if self.client is not None and query.strip():
            try:
                vector = self._embed([query[:1800]])[0]
            except (APIError, ValueError):
                self.notes.append("查询向量暂不可用，已使用全文检索")
        with self.engine.connect() as conn:
            lexical = []
            if words:
                tsquery = func.to_tsquery(literal_column("'simple'::regconfig"), " | ".join(words))
                score = func.ts_rank_cd(paper_lexical_index, tsquery)
                query_rows = select(*columns, score.label("score")).where(
                    self._scope(), paper_lexical_index.op("@@")(tsquery)).order_by(score.desc(), paper_chunks.c.id).limit(16)
                lexical = conn.execute(query_rows).mappings().all()
            dense = []
            if vector is not None:
                distance = paper_chunks.c.embedding.cosine_distance(vector)
                query_rows = select(*columns, distance.label("score")).where(
                    self._scope(), paper_chunks.c.embedding_model == self.embedding_model,
                    paper_chunks.c.embedding.is_not(None), distance < 0.53).order_by(distance, paper_chunks.c.id).limit(16)
                dense = conn.execute(query_rows).mappings().all()
                if dense:
                    self.method = "hybrid"
        ranks: dict[str, float] = {}
        entries = {}
        for hits in (lexical, dense):
            for rank, row in enumerate(hits, 1):
                key = row["id"]
                ranks[key] = ranks.get(key, 0) + 1 / (60 + rank)
                entries[key] = {name: value for name, value in row.items() if name != "score"}
        seen = set()
        results = []
        for key in sorted(ranks, key=lambda item: (-ranks[item], item)):
            row = entries[key]
            position = (row["path"], row["page"], row["body"][:80])
            if position in seen:
                continue
            seen.add(position)
            results.append(row)
            if len(results) >= limit:
                break
        return results
