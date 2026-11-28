#!/usr/bin/env python3
"""Manage this workspace's optional per-user macOS LaunchAgent."""

import argparse
import fcntl
import json
import os
import plistlib
import stat
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path


from studio.local_identity import local_identity

LABEL = local_identity()["service_label"]
LAUNCHCTL = "/bin/launchctl"


class StartupError(ValueError):
    pass


class LaunchAgent:
    def __init__(self, root, home, interpreter):
        self.root = Path(root).resolve()
        self.data = self.root / "data"
        # Keep the interpreter path as invoked so virtual environments keep their identity.
        self.interpreter = str(Path(interpreter).absolute())
        self.directory = Path(home) / "Library" / "LaunchAgents"
        self.plist = self.directory / f"{LABEL}.plist"
        self.uid = os.getuid()
        self.domain = f"gui/{self.uid}"
        self.service = f"{self.domain}/{LABEL}"

    def configuration(self, interpreter=None):
        return {
            "Label": LABEL,
            "ProgramArguments": [
                interpreter or self.interpreter,
                str(self.root / "run.py"),
                "--data",
                str(self.data),
            ],
            "WorkingDirectory": str(self.root),
            "RunAtLoad": True,
            "KeepAlive": {"SuccessfulExit": False},
            "ThrottleInterval": 60,
            "Umask": 0o077,
            "StandardOutPath": str(self.data / "launchd.stdout.log"),
            "StandardErrorPath": str(self.data / "launchd.stderr.log"),
        }

    def _require_secure_path(self, path, info, directory=False):
        correct_type = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)
        if not correct_type or info.st_uid != self.uid or info.st_mode & 0o022:
            raise StartupError(f"Небезопасный тип, владелец или права доступа: {path}")

    @contextmanager
    def _lock(self, create):
        if create:
            parent = self.directory.parent
            self._require_secure_path(parent, parent.lstat(), directory=True)
            self.directory.mkdir(mode=0o700, exist_ok=True)
        try:
            fd = os.open(self.directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except FileNotFoundError:
            yield
            return
        try:
            self._require_secure_path(self.directory, os.fstat(fd), directory=True)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise StartupError("Другая команда меняет настройки автозапуска.") from exc
            yield
        finally:
            os.close(fd)

    def _existing(self):
        try:
            fd = os.open(self.plist, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise StartupError(f"Не удалось безопасно открыть {self.plist}.") from exc
        with os.fdopen(fd, "rb") as stream:
            self._require_secure_path(self.plist, os.fstat(stream.fileno()))
            contents = stream.read(65_537)
        try:
            config = plistlib.loads(contents) if len(contents) <= 65_536 else None
            interpreter = config["ProgramArguments"][0]
            if Path(interpreter).is_absolute() and contents == plistlib.dumps(
                self.configuration(interpreter)
            ):
                return contents
        except Exception as exc:
            raise StartupError(f"Автозапуск использует неизвестный или повреждённый файл: {self.plist}") from exc
        raise StartupError(f"Автозапуск использует неизвестный или повреждённый файл: {self.plist}")

    def _write_new(self, contents):
        with tempfile.NamedTemporaryFile(dir=self.directory, prefix=f".{LABEL}.", delete=False) as stream:
            temporary = Path(stream.name)
            try:
                os.fchmod(stream.fileno(), 0o600)
                stream.write(contents)
                stream.flush()
                os.fsync(stream.fileno())
                os.link(temporary, self.plist)
            finally:
                temporary.unlink()

    @staticmethod
    def _launchctl(*arguments):
        return subprocess.run(
            [LAUNCHCTL, *arguments],
            capture_output=True,
            text=True,
            timeout=15,
        )

    def _loaded(self, existing):
        result = self._launchctl("print", self.service)
        if result.returncode:
            if "Could not find service" in result.stderr:
                return False
            raise StartupError(
                f"Не удалось проверить службу в сеансе macOS (launchctl: {result.returncode})."
            )
        for line in result.stdout.splitlines():
            key, _, value = line.partition("=")
            if key.strip() == "path":
                if existing and Path(value.strip()).resolve() == self.plist.resolve():
                    return True
                break
        raise StartupError(f"Служба {self.service} загружена из другого или неизвестного файла.")

    def status(self, dry_run=False):
        existing = self._existing()
        return {
            "label": LABEL,
            "plist": str(self.plist),
            "installed": existing is not None,
            "loaded": None if dry_run else self._loaded(existing),
            "logs": [
                str(self.data / "launchd.stdout.log"),
                str(self.data / "launchd.stderr.log"),
            ],
        }

    def install(self):
        contents = plistlib.dumps(self.configuration())
        with self._lock(create=True):
            existing = self._existing()
            if existing is not None and existing != contents:
                raise StartupError("Служба использует другой Python. Сначала выполните uninstall.")
            if self._loaded(existing):
                return
            if not (self.root / "run.py").is_file():
                raise StartupError(f"Не найден файл запуска: {self.root / 'run.py'}")
            self.data.mkdir(mode=0o700, exist_ok=True)
            self._require_secure_path(self.data, self.data.lstat(), directory=True)
            for name in ("launchd.stdout.log", "launchd.stderr.log"):
                path = self.data / name
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                self._require_secure_path(path, info)
                if info.st_nlink != 1:
                    raise StartupError(f"Журнал должен принадлежать только этой службе: {path}")
            if existing is None:
                self._write_new(contents)
            result = self._launchctl("bootstrap", self.domain, str(self.plist))
            if result.returncode:
                if existing is None and self._existing() == contents and not self._loaded(contents):
                    self.plist.unlink()
                raise StartupError(f"Не удалось загрузить службу (launchctl: {result.returncode}).")

    def uninstall(self):
        with self._lock(create=False):
            existing = self._existing()
            if self._loaded(existing):
                result = self._launchctl("bootout", self.service)
                if result.returncode:
                    raise StartupError(f"Не удалось выгрузить службу (launchctl: {result.returncode}).")
            if existing is not None and self._existing() == existing:
                self.plist.unlink()


def main(argv=None):
    parser = argparse.ArgumentParser(description="Автозапуск редакции после входа в macOS.")
    parser.add_argument("command", choices=("install", "uninstall", "status"))
    parser.add_argument("--dry-run", action="store_true", help="показать настройки без изменений")
    args = parser.parse_args(argv)
    agent = LaunchAgent(Path(__file__).parent, Path.home(), sys.executable)
    try:
        if args.dry_run and args.command == "install":
            print(plistlib.dumps(agent.configuration()).decode(), end="")
            return 0
        if not args.dry_run:
            if sys.platform != "darwin" or os.geteuid() != os.getuid() or os.getuid() == 0:
                raise StartupError("Выполните команду от обычного пользователя в сеансе macOS.")
            if args.command == "install":
                agent.install()
            elif args.command == "uninstall":
                agent.uninstall()
        print(json.dumps(agent.status(dry_run=args.dry_run), ensure_ascii=False, indent=2))
    except (StartupError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"Автозапуск: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
