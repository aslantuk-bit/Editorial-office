import unittest
from pathlib import Path

LIVE_SMOKE = {"browser-installed.cjs", "browser-projects-installed.cjs", "browser-live-result.cjs"}
GUARD_MARKER = "installLiveReadOnlyGuard("
# in-process unit tests that use 6420 only as a string (a Host header or an origin check), never as a network target
PY_ALLOWLIST = {"test_api.py", "test_security_regressions.py", "test_no_live_writes.py"}
LIVE_MARKERS = ("6420", "data/session.key")


class NoLiveWritesTests(unittest.TestCase):
    def test_only_guarded_smoke_tests_touch_the_live_app(self):
        offenders = []
        for path in sorted(Path(__file__).parent.glob("*.cjs")):
            text = path.read_text(encoding="utf-8")
            if "6420" not in text and "data/session.key" not in text:
                continue
            if path.name not in LIVE_SMOKE:
                offenders.append(path.name + ": uses the live app but is not an allowlisted smoke test")
            elif GUARD_MARKER not in text:
                offenders.append(path.name + ": live smoke test without " + GUARD_MARKER)
        self.assertEqual(offenders, [])

    def test_python_tests_do_not_reach_the_live_app(self):
        offenders = []
        for path in sorted(Path(__file__).parent.glob("*.py")):
            text = path.read_text(encoding="utf-8")
            if path.name not in PY_ALLOWLIST and any(marker in text for marker in LIVE_MARKERS):
                offenders.append(path.name + ": mentions the live app; keep manual live scripts in tools/")
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
