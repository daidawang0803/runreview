"""Check Git-tracked Markdown links to files, directories, and headings."""

from functools import cache
from html import unescape
from pathlib import Path
import re
from subprocess import check_output
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
FENCE = re.compile(r"`{3,}|~{3,}")
PLACEHOLDER = re.compile(r"\(\s*(id=\d+)\s*\)", re.I)
INLINE = re.compile(r"\]\(\s*(?:<([^>]+)>|([^\s)]+))")
REFERENCE = re.compile(r"^ {0,3}\[[^\]]+\]:\s*(?:<([^>]+)>|(\S+))")
HEADING = re.compile(r"^ {0,3}#{1,6}\s+(.*?)(?:\s+#+)?\s*$")
EXPLICIT_ANCHOR = re.compile(r"""\b(?:id|name)=["']([^"']+)["']""")
LINE_LINK = re.compile(r"L(\d+)(?:-L(\d+))?")


@cache
def markdown_lines(path):
    fence = ""
    lines = []
    for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
        marker = FENCE.match(line.lstrip())
        if marker and (not fence or marker[0].startswith(fence)):
            fence = "" if fence else marker[0]
            continue
        if not fence:
            lines.append((number, line))
    return lines


@cache
def anchors(path):
    found = set()
    used_slugs = set()
    for _, line in markdown_lines(path):
        found.update(EXPLICIT_ANCHOR.findall(line))
        heading = HEADING.match(line)
        if heading:
            label = re.sub(r"!?\[([^\]]+)\]\([^)]*\)", r"\1", heading[1])
            label = re.sub(r"<[^>]+>", "", label)
            slug = re.sub(r"[^\w\- ]", "", unescape(label).lower()).replace(" ", "-")
            anchor = slug
            suffix = 1
            while anchor in used_slugs:
                anchor = f"{slug}-{suffix}"
                suffix += 1
            used_slugs.add(anchor)
            found.add(anchor)
    return found


def error_for(document, destination):
    try:
        spec = urlsplit(destination)
    except ValueError:
        return "invalid URL"
    if spec.scheme or spec.netloc:
        return None
    target = (document.parent / unquote(spec.path)).resolve() if spec.path else document.resolve()
    if not target.is_relative_to(ROOT) or not target.exists():
        return "target missing or outside the repository"
    fragment = unquote(spec.fragment)
    if fragment and target.suffix.lower() == ".md" and fragment not in anchors(target):
        return "heading or anchor missing"
    if fragment and target.is_file() and (match := LINE_LINK.fullmatch(fragment)):
        first, last = int(match[1]), int(match[2] or match[1])
        if not 1 <= first <= last <= len(target.read_bytes().splitlines()):
            return "line range outside target file"
    return None


def main():
    names = check_output(["git", "ls-files", "-z", "--", "*.md"], cwd=ROOT).decode().split("\0")
    documents = [ROOT / name for name in names if name]
    errors = []
    checked = 0
    for document in documents:
        for number, line in markdown_lines(document):
            placeholders = {item.lower() for item in PLACEHOLDER.findall(line)}
            for target in sorted(placeholders):
                errors.append((document, number, target, "unresolved id link"))
            for pattern in (INLINE, REFERENCE):
                for item in pattern.finditer(line):
                    target = item[1] or item[2]
                    checked += 1
                    if target.lower() in placeholders:
                        continue
                    if reason := error_for(document, target):
                        errors.append((document, number, target, reason))
    for document, number, target, reason in errors:
        print(f"{document.relative_to(ROOT)}:{number}: {reason}: {target}")
    print(f"Checked {checked} links in {len(documents)} Markdown files ({len(errors)} failures).")
    return bool(errors)


if __name__ == "__main__":
    raise SystemExit(main())
