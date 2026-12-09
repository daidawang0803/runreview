"""Explicit public literature searches and downloads from known open repositories."""

import json
import re
from hashlib import sha256
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

OPENALEX = "https://api.openalex.org/works"
WORK_ID = re.compile(r"W[0-9]{1,20}")
FIELDS = "id,doi,title,publication_year,authorships,best_oa_location,locations"
PDF_PATHS = {
    "arxiv.org": r"/pdf/(?:[a-z.-]+/)?[0-9.]+(?:v[0-9]+)?(?:\.pdf)?",
    "openreview.net": r"/pdf",
    "aclanthology.org": r"/[^/]+\.pdf",
    "proceedings.mlr.press": r"/.+\.pdf",
    "openaccess.thecvf.com": r"/content[^?]+\.pdf",
    "mdpi-res.com": r"/d_attachment/[^?]+\.pdf",
    "pub.mdpi-res.com": r"/[^?]+\.pdf",
}


class LiteratureError(ValueError):
    pass


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def allowed_pdf(value: str) -> bool:
    try:
        parsed = urlsplit(value)
        pattern = PDF_PATHS.get(parsed.hostname or "")
        if not (parsed.scheme == "https" and pattern and parsed.netloc.lower() == parsed.hostname
                and re.fullmatch(pattern, parsed.path)):
            return False
        if parsed.hostname == "openreview.net":
            return bool(re.fullmatch(r"id=[a-zA-Z0-9_-]+", parsed.query))
        return not parsed.query and not parsed.fragment
    except ValueError:
        return False


def work_url(value: str) -> bool:
    return bool(re.fullmatch(r"https://(?:openalex\.org/W[0-9]{1,20}|doi\.org/10\.[0-9]{4,9}/[^\s]+)", value))


def _read(url: str, limit: int, *, pdf: bool = False) -> bytes:
    opener = build_opener(NoRedirect())
    try:
        for _ in range(3):
            if pdf and not allowed_pdf(url):
                raise LiteratureError("该 PDF 地址需要在来源页手动获取")
            try:
                request = Request(url, headers={"User-Agent": "RunReview/1.0", "Accept": "application/pdf" if pdf else "application/json"})
                with opener.open(request, timeout=12) as response:
                    raw = response.read(limit + 1)
                if len(raw) > limit:
                    raise LiteratureError("公开来源返回的文件超过大小限制")
                return raw
            except HTTPError as error:
                if pdf and error.code in {301, 302, 303, 307, 308} and error.headers.get("Location"):
                    url = urljoin(url, error.headers["Location"])
                    error.close()
                    continue
                error.close()
                if not pdf and error.code == 429:
                    raise LiteratureError("OpenAlex 查询暂时限流，可稍后重试") from None
                raise LiteratureError("公开 PDF 暂时无法获取" if pdf else "OpenAlex 暂时无法查询") from None
    except (URLError, OSError) as error:
        raise LiteratureError("公开 PDF 连接失败" if pdf else "无法连接公开论文索引，可稍后重试") from error
    raise LiteratureError("公开 PDF 跳转过多，请从来源页获取")


def _record(work: dict) -> dict | None:
    identifier = str(work.get("id", "")).removeprefix("https://openalex.org/")
    title = work.get("title")
    if not WORK_ID.fullmatch(identifier) or not isinstance(title, str) or not title.strip():
        return None
    doi = str(work.get("doi") or "")
    url = doi if work_url(doi) else "https://openalex.org/" + identifier
    locations = [work.get("best_oa_location"), *(work.get("locations") or [])]
    pdf = next((location["pdf_url"] for location in locations if isinstance(location, dict)
                and location.get("is_oa") is True and isinstance(location.get("pdf_url"), str)
                and allowed_pdf(location["pdf_url"])), None)
    authors = [str((item.get("author") or {}).get("display_name") or "")[:100]
               for item in (work.get("authorships") or [])[:3]]
    return {"id": identifier, "title": " ".join(title.split())[:280], "year": work.get("publication_year"),
            "authors": [name for name in authors if name], "url": url, "pdf_url": pdf}


def _abstract(index: object) -> str:
    if not isinstance(index, dict):
        return ""
    positions = {}
    for word, offsets in index.items():
        if not isinstance(word, str) or not isinstance(offsets, list):
            continue
        for position in offsets:
            if type(position) is int and 0 <= position < 700:
                if position in positions:
                    return ""
                positions[position] = word
    words = []
    for position in range(len(positions)):
        if position not in positions:
            break
        words.append(positions[position])
    return " ".join(" ".join(words).split())[:4600]


def search_papers(query: str) -> list[dict]:
    params = urlencode({"search": query, "per_page": 6, "select": FIELDS + ",abstract_inverted_index"})
    try:
        results = json.loads(_read(f"{OPENALEX}?{params}", 2 * 1024 * 1024))["results"]
        return [paper | {"abstract": _abstract(item.get("abstract_inverted_index"))}
                for item in results[:6] if (paper := _record(item))]
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LiteratureError("公开论文索引返回了无法读取的结果") from error


def fetch_paper(work_id: str) -> tuple[dict, bytes]:
    from .papers import MAX_BYTES, extract_pdf

    if not WORK_ID.fullmatch(work_id):
        raise LiteratureError("公开论文编号无效")
    try:
        paper = _record(json.loads(_read(f"{OPENALEX}/{work_id}?select={FIELDS}", 2 * 1024 * 1024)))
    except (KeyError, TypeError, AttributeError, json.JSONDecodeError, UnicodeDecodeError) as error:
        raise LiteratureError("公开论文索引返回了无法读取的题录") from error
    if not paper or paper["id"] != work_id or not paper["pdf_url"]:
        raise LiteratureError("暂时没有可自动读取的公开 PDF，可从论文来源页获取正文")
    raw = _read(paper["pdf_url"], MAX_BYTES, pdf=True)
    if not raw.startswith(b"%PDF-"):
        raise LiteratureError("公开链接未返回 PDF，请从论文来源页确认全文")
    content_hash = sha256(raw).hexdigest()
    try:
        extract_pdf(raw, f"papers/openalex-{work_id}.pdf", content_hash)
    except (RuntimeError, ValueError) as error:
        raise LiteratureError("这份 PDF 暂时无法提取可检索正文") from error
    return {"provider": "OpenAlex", "id": work_id, "title": paper["title"], "url": paper["url"],
            "pdf_url": paper["pdf_url"], "sha256": content_hash}, raw


def source_path(paper: Path) -> Path:
    return paper.with_name(f".{paper.stem}.source.json")


def paper_source(paper: Path, sha256: str) -> dict | None:
    if not paper.name.startswith("openalex-"):
        return None
    sidecar = source_path(paper)
    try:
        if sidecar.is_symlink() or not sidecar.is_file():
            return None
        with sidecar.open("rb") as stream:
            raw = stream.read(4097)
        if len(raw) > 4096:
            return None
        entry = json.loads(raw)
        source = {key: entry[key] for key in ("provider", "id", "title", "url", "pdf_url")}
        if (source["provider"] == "OpenAlex" and all(isinstance(value, str) for value in source.values())
                and WORK_ID.fullmatch(source["id"]) and entry["sha256"] == sha256
                and paper.name == f"openalex-{source['id']}-{sha256[:16]}.pdf"
                and work_url(source["url"]) and allowed_pdf(source["pdf_url"])):
            return source
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None
