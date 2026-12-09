import json
from hashlib import sha256
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pymupdf
import pytest

from runreview import literature
from runreview import literature_brief
from runreview.settings import Settings


def paper_work(pdf_url="https://arxiv.org/pdf/1911.12046", open_access=True):
    return {
        "id": "https://openalex.org/W123", "title": "Public research method", "doi": "https://doi.org/10.1234/paper",
        "publication_year": 2025, "authorships": [{"author": {"display_name": "Paper Author"}}],
        "best_oa_location": {"is_oa": open_access, "pdf_url": pdf_url},
    }


def test_online_search_keeps_unavailable_and_untrusted_full_text_as_candidates(monkeypatch):
    def read(url, _limit):
        query = parse_qs(urlsplit(url).query)
        assert query["search"] == ["training balance & macro-F1"]
        assert "abstract_inverted_index" in query["select"][0].split(",")
        open_work = paper_work() | {"abstract_inverted_index": {"samples.": [3], "We": [0], "minority": [2], "resample": [1]}}
        return json.dumps({"results": [open_work, paper_work(open_access=False),
                                       paper_work("https://arxiv.org@example.com/pdf/1911.12046")]}).encode()

    monkeypatch.setattr(literature, "_read", read)
    valid, closed, untrusted = literature.search_papers("training balance & macro-F1")
    assert valid["pdf_url"] == "https://arxiv.org/pdf/1911.12046"
    assert valid["abstract"] == "We resample minority samples." and not closed["abstract"]
    assert closed["pdf_url"] is None and untrusted["pdf_url"] is None
    assert closed["url"] == "https://doi.org/10.1234/paper"


def test_paper_briefs_keep_only_excerpts_attributed_to_the_matching_work(monkeypatch):
    papers = [{"id": "W123", "title": "Resampling", "abstract": "We resample minority samples."},
              {"id": "W456", "title": "Embeddings", "abstract": "We evaluate learned embeddings."},
              {"id": "W789", "title": "Unindexed abstract", "abstract": ""}]
    results = {"items": [
        {"id": "W123", "method": {"text": "对少数类重采样", "sentence": 1},
         "contribution": {"text": "提出嵌入学习", "sentence": 2}},
        {"id": "W789", "method": {"text": "对少数类重采样", "sentence": 1}},
    ]}
    class Client:
        def __init__(self, **_):
            self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def create(self, **kwargs):
            content = json.loads(kwargs["messages"][1]["content"])
            assert content == [{"id": paper["id"], "title": paper["title"], "sentences": {"1": paper["abstract"]}}
                               for paper in papers[:2]]
            return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=json.dumps(results)))])

    monkeypatch.setenv("RUNREVIEW_MODEL_API_KEY", "test-key")
    monkeypatch.setenv("RUNREVIEW_MODEL_PROVIDER", "openai")
    monkeypatch.setenv("RUNREVIEW_MODEL_BASE_URL", "https://example.com/v1")
    monkeypatch.setattr(literature_brief, "OpenAI", Client)
    assert literature_brief.summarize_papers(papers, Settings.from_env()) == {"W123": {
        "method": {"text": "对少数类重采样", "excerpt": "We resample minority samples."},
    }}


def test_abstract_excerpts_use_explicit_text_and_leave_missing_fields_blank():
    abstract = ("Class imbalance remains a challenge for traffic classification. "
                "We use a conditional generative model to augment training data.")
    excerpts = literature_brief.abstract_excerpts(abstract)
    assert set(excerpts) == {"problem", "method"}
    assert all(note["extractive"] and note["text"] in abstract for note in excerpts.values())


def test_pdf_download_rechecks_redirects(monkeypatch):
    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append(request.full_url)
            raise HTTPError(request.full_url, 302, "redirect", {"Location": "http://127.0.0.1/paper.pdf"}, None)

    monkeypatch.setattr(literature, "build_opener", lambda *_: Opener())
    with pytest.raises(literature.LiteratureError, match="手动获取"):
        literature._read("https://arxiv.org/pdf/1911.12046", 100, pdf=True)
    assert calls == ["https://arxiv.org/pdf/1911.12046"]


def test_import_requires_readable_pdf_and_binds_source_to_its_hash(monkeypatch, tmp_path):
    with pymupdf.open() as doc:
        doc.new_page().insert_text((40, 40), "A training-only resampling method was evaluated in a controlled classification experiment.")
        raw = doc.tobytes()

    def read(url, _limit, *, pdf=False):
        assert pdf or urlsplit(url).path == "/works/W123"
        return raw if pdf else json.dumps(paper_work()).encode()

    monkeypatch.setattr(literature, "_read", read)
    source, content = literature.fetch_paper("W123")
    assert content == raw and source["sha256"] == sha256(raw).hexdigest()
    local = tmp_path / f"openalex-W123-{source['sha256'][:16]}.pdf"
    literature.source_path(local).write_text(json.dumps(source), encoding="utf-8")
    assert literature.paper_source(local, source["sha256"])["provider"] == "OpenAlex"
    assert literature.paper_source(local, "changed") is None
    raw = b"<html>Article abstract</html>"
    with pytest.raises(literature.LiteratureError, match="未返回 PDF"):
        literature.fetch_paper("W123")
