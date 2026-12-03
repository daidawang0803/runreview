"""Copy the published example into the mounted workspace without touching existing projects."""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
import tomllib
from urllib.parse import quote
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "examples/public-traffic-class-weight"
PDF_URL = (
    "https://raw.githubusercontent.com/Jaifin-aloor/Encrypted-Traffic-Classification-Using-Deep-Learning/"
    "f46490be44bf8dfc73f598fb8b53ef7e020b6e64/" + quote("Encrypted Traffic Classification Using Deep Learning.pdf")
)
PDF_SHA = "7c526d571ddc18138c6aeb7dfca2d2c5c54ea458bbfaf732b4159d2f41030b27"


def prepare(parent: Path, with_paper: bool = False) -> Path:
    parent.mkdir(parents=True, exist_ok=True)
    destination = parent / SOURCE.name
    if not destination.exists():
        with TemporaryDirectory(prefix=".runreview-demo-", dir=parent) as temp:
            draft = Path(temp) / SOURCE.name
            copytree(SOURCE, draft)
            draft.rename(destination)
    if with_paper:
        profile = tomllib.loads((destination / "project/profile.toml").read_text(encoding="utf-8"))
        if profile.get("project_id") != SOURCE.name:
            raise ValueError("目标目录已有其他项目，请选择另一处工作区。")
        target = destination / "papers/project-report.pdf"
        if not target.exists():
            with urlopen(PDF_URL, timeout=20) as response:
                data = response.read(8 * 1024 * 1024)
            if sha256(data).hexdigest() != PDF_SHA:
                raise ValueError("下载的 PDF 与示例记录不一致。")
            with TemporaryDirectory(dir=target.parent) as temp:
                draft = Path(temp) / target.name
                draft.write_bytes(data)
                draft.rename(target)
    return destination


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT / "research-workspaces")
    parser.add_argument("--with-paper", action="store_true")
    args = parser.parse_args()
    print(prepare(args.root, args.with_paper))
