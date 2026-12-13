"""同目录临时文件，写完并关闭后替换目标。调用方负责并发读改写。"""
from contextlib import contextmanager
import os
from pathlib import Path
from tempfile import NamedTemporaryFile


@contextmanager
def locked_file(path: Path):
    """同一路径的协作写入者锁定独立文件，避免 replace 后锁住旧文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.with_name(path.name + ".lock").open("a+b") as lock:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_LOCK, 1)
        else:
            import fcntl
            fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            yield
        finally:
            if os.name == "nt":
                lock.seek(0)
                msvcrt.locking(lock.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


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
