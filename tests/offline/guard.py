"""Process-local audit boundary. No system configuration or firewall changes."""
import os
import socket
import sys
from pathlib import Path


class OfflineGuard:
    def __init__(self, root):
        self.root = root.resolve()
        self.events = []
        self.active = False
        self.workspace = None
        self.runtime = {Path(sys.prefix).resolve(), Path(sys.base_prefix).resolve()}

    def enable(self):
        self.active = True
        sys.addaudithook(self.audit)

    def reject(self, event):
        # Keep arguments, credentials and paths out of diagnostics.
        self.events.append(event)
        raise PermissionError(f"Blocked offline: {event}")

    def forbid(self, name):
        def denied(*args, **kwargs):
            self.reject(name)
        return denied

    def check_path(self, value, writing):
        if not isinstance(value, (str, bytes, os.PathLike)):
            return
        lexical = Path(os.path.abspath(os.fsdecode(value)))
        path = lexical.resolve()
        if self.workspace is not None and path.is_relative_to(self.workspace):
            return
        if not (lexical.is_relative_to(self.root) or path.is_relative_to(self.root)):
            if self.workspace is not None:
                if writing or not any(path.is_relative_to(base) for base in self.runtime):
                    self.reject("outside sandbox")
            return
        rel = (lexical if lexical.is_relative_to(self.root) else path).relative_to(self.root)
        if writing:
            self.reject("repository write")
        if not rel.parts:
            return
        name = rel.as_posix().lower()
        private = rel.parts[0].lower() in {"logs", "output", "state", "dist"}
        if name.startswith("data/") and name not in {"data/page_rules.yaml", "data/.gitkeep"}:
            private = True
        if (private or name.startswith(("config.yaml", "config.yml", ".env", "mobile/shots/"))
                or name in {"data", "mobile/shots"}):
            self.reject("private data")

    def audit(self, event, args):
        if not self.active:
            return
        if event.startswith(("subprocess.", "os.startfile", "os.system", "os.exec",
                             "os.spawn", "os.posix_spawn", "webbrowser.open",
                             "_winapi.CreateProcess", "socket.connect", "socket.bind",
                             "socket.send", "socket.getaddr", "socket.gethost",
                             "socket.getnameinfo", "urllib.Request")):
            self.reject(event)
        if event == "socket.__new__" and args[1] in (socket.AF_INET, socket.AF_INET6):
            self.reject(event)
        if event == "open":
            flags = args[2]
            self.check_path(args[0], flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT |
                                              os.O_APPEND | os.O_TRUNC))
        elif event in ("os.listdir", "os.scandir"):
            self.check_path(args[0], False)
        elif event in ("os.rename", "os.link", "os.symlink"):
            for path in args[:2]:
                self.check_path(path, True)
        elif event in ("os.remove", "os.rmdir", "os.mkdir", "os.chmod", "os.utime",
                       "os.truncate", "shutil.rmtree"):
            self.check_path(args[0], True)
