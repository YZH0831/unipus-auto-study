"""同目录临时文件，写完并关闭后替换目标。调用方负责并发读改写。"""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


def replace_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    f = NamedTemporaryFile(dir=path.parent, prefix=".write-", suffix=".tmp", delete=False)
    tmp = Path(f.name)
    try:
        with f:
            f.write(data)
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
