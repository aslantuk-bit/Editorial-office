import io
import os
import plistlib
import stat
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

import manage_startup
from manage_startup import LaunchAgent, StartupError, main


class StartupTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.root = base / "workspace with spaces"
        self.root.mkdir()
        (self.root / "run.py").touch()
        self.home = base / "home"
        (self.home / "Library").mkdir(parents=True)
        self.interpreter = Path("/opt/editorial python/bin/python3")
        self.agent = LaunchAgent(self.root, self.home, self.interpreter)
        self.agent_dir = self.home / "Library" / "LaunchAgents"
        self.plist = self.agent_dir / f"{manage_startup.LABEL}.plist"
        self.domain = f"gui/{os.getuid()}"
        self.service = f"{self.domain}/{manage_startup.LABEL}"
        self.loaded = False
        self.loaded_path = self.plist
        self.bootstrap_rc = 0
        self.bootout_rc = 0
        self.commands = []
        mocked = patch("manage_startup.subprocess.run", side_effect=self.launchctl)
        mocked.start()
        self.addCleanup(mocked.stop)

    def launchctl(self, argv, **kwargs):
        self.assertEqual(argv[0], "/bin/launchctl")
        self.assertFalse(kwargs.get("shell", False))
        self.commands.append(argv)
        if argv[1:] == ["print", self.service]:
            if self.loaded:
                return subprocess.CompletedProcess(
                    argv, 0, f"{self.service} = {{\n\tpath = {self.loaded_path}\n}}", ""
                )
            return subprocess.CompletedProcess(
                argv, 113, "", f'Could not find service "{manage_startup.LABEL}"'
            )
        if argv[1:] == ["bootstrap", self.domain, str(self.plist)]:
            self.assertTrue(self.plist.is_file())
            self.loaded = self.bootstrap_rc == 0
            return subprocess.CompletedProcess(argv, self.bootstrap_rc, "", "")
        if argv[1:] == ["bootout", self.service]:
            self.assertTrue(self.plist.is_file())
            self.loaded = self.bootout_rc != 0
            return subprocess.CompletedProcess(argv, self.bootout_rc, "", "")
        self.fail(f"Unexpected launchctl arguments: {argv}")

    def test_dry_run_outputs_plist_without_writing_or_loading(self):
        out = io.StringIO()
        with patch("manage_startup.LaunchAgent", return_value=self.agent):
            with redirect_stdout(out):
                self.assertEqual(main(["install", "--dry-run"]), 0)
        config = plistlib.loads(out.getvalue().encode())
        self.assertEqual(config["Label"], manage_startup.LABEL)
        self.assertEqual(
            config["ProgramArguments"],
            [
                str(self.interpreter),
                str(self.root / "run.py"),
                "--data",
                str(self.root / "data"),
            ],
        )
        self.assertTrue(config["RunAtLoad"])
        self.assertEqual(config["KeepAlive"], {"SuccessfulExit": False})
        self.assertGreaterEqual(config["ThrottleInterval"], 30)
        self.assertEqual(config["Umask"], 0o077)
        self.assertEqual(config["WorkingDirectory"], str(self.root))
        self.assertEqual(Path(config["StandardOutPath"]).parent, self.root / "data")
        self.assertEqual(Path(config["StandardErrorPath"]).parent, self.root / "data")
        self.assertNotIn("EnvironmentVariables", config)
        self.assertFalse(self.agent_dir.exists())
        self.assertFalse((self.root / "data").exists())
        self.assertEqual(self.commands, [])

    def test_install_is_private_and_idempotent_then_uninstall_removes_own_plist(self):
        self.agent.install()
        self.assertTrue(self.loaded)
        self.assertTrue(self.agent.status()["loaded"])
        self.assertEqual(stat.S_IMODE(self.plist.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE((self.root / "data").stat().st_mode), 0o700)
        self.agent.install()
        self.assertEqual([cmd[1] for cmd in self.commands].count("bootstrap"), 1)
        previous_data = self.root / "data" / "studio.sqlite"
        previous_data.write_bytes(b"existing database")
        self.agent.uninstall()
        self.assertFalse(self.loaded)
        self.assertFalse(self.plist.exists())
        self.assertEqual(previous_data.read_bytes(), b"existing database")
        self.agent.uninstall()
        self.assertEqual([cmd[1] for cmd in self.commands].count("bootout"), 1)

    def test_foreign_or_malformed_plist_is_neither_overwritten_nor_removed(self):
        self.agent_dir.mkdir()
        foreign = self.agent.configuration()
        foreign["ProgramArguments"][1] = "/some/other/run.py"
        injected = self.agent.configuration()
        injected["EnvironmentVariables"] = {"UNTRUSTED": "1"}
        for content in (b"broken", plistlib.dumps(foreign), plistlib.dumps(injected)):
            with self.subTest(content=content[:20]):
                self.plist.write_bytes(content)
                for operation in (self.agent.install, self.agent.uninstall):
                    with self.assertRaises(StartupError):
                        operation()
                    self.assertEqual(self.plist.read_bytes(), content)
        self.assertEqual(self.commands, [])

    def test_symlink_plist_is_refused(self):
        self.agent_dir.mkdir()
        target = self.root / "unexpected plist"
        target.write_bytes(plistlib.dumps(self.agent.configuration()))
        self.plist.symlink_to(target)
        with self.assertRaises(StartupError):
            self.agent.uninstall()
        with self.assertRaises(StartupError):
            self.agent.install()
        self.assertTrue(self.plist.is_symlink())
        self.assertEqual(self.commands, [])

    def test_failure_leaves_existing_plist_but_rolls_back_new_plist(self):
        self.bootstrap_rc = 5
        with self.assertRaises(StartupError):
            self.agent.install()
        self.assertFalse(self.plist.exists())
        self.plist.write_bytes(plistlib.dumps(self.agent.configuration()))
        with self.assertRaises(StartupError):
            self.agent.install()
        self.assertTrue(self.plist.exists())

    def test_failed_bootout_preserves_configuration(self):
        self.agent.install()
        self.bootout_rc = 5
        with self.assertRaises(StartupError):
            self.agent.uninstall()
        self.assertTrue(self.loaded)
        self.assertTrue(self.plist.exists())

    def test_loaded_service_from_other_plist_is_neither_replaced_nor_stopped(self):
        self.agent.install()
        self.loaded_path = self.home / "foreign.plist"
        for operation in (self.agent.install, self.agent.uninstall):
            with self.assertRaises(StartupError):
                operation()
        self.assertTrue(self.plist.exists())
        self.assertTrue(self.loaded)
        self.assertNotIn("bootout", [cmd[1] for cmd in self.commands])
