import json
from hashlib import sha256
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit

import pymupdf
import pytest

from runreview import literature


def paper_work(pdf_url="https://arxiv.org/pdf/1911.12046", open_access=True):
    return {
        "id": "https://openalex.org/W123", "title": "Public research method", "doi": "https://doi.org/10.1234/paper",
        "publication_year": 2025, "authorships": [{"author": {"display_name": "Paper Author"}}],
        "best_oa_location": {"is_oa": open_access, "pdf_url": pdf_url},
    }


def test_online_search_keeps_unavailable_and_untrusted_full_text_as_candidates(monkeypatch):
    def read(url, _limit):
        assert parse_qs(urlsplit(url).query)["search"] == ["training balance & macro-F1"]
        return json.dumps({"results": [paper_work(), paper_work(open_access=False),
                                       paper_work("https://arxiv.org@example.com/pdf/1911.12046")]}).encode()

    monkeypatch.setattr(literature, "_read", read)
    valid, closed, untrusted = literature.search_papers("training balance & macro-F1")
    assert valid["pdf_url"] == "https://arxiv.org/pdf/1911.12046"
    assert closed["pdf_url"] is None and untrusted["pdf_url"] is None
    assert closed["url"] == "https://doi.org/10.1234/paper"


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
