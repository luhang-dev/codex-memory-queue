"""Run the complete offline Windows test suite from a source checkout."""
import os
from pathlib import Path
import subprocess
import sys
import sysconfig
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]


def signature_check(executable, command, cwd, env):
    # The public-key verification test uses the Windows CNG implementation.
    updates = sys.modules.get("updates")
    if updates is None:
        return False
    ps = str(Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe")
    expected = [ps, "-NoProfile", "-NonInteractive", "-Command", updates.VERIFY]
    return (executable in (None, ps) and command == subprocess.list2cmdline(expected)
            and env is not None and env.get("CMQ_PUBLIC") == updates.PUBLIC)


def main():
    if sysconfig.get_platform() != "win-amd64" or sys.version_info[:2] != (3, 14):
        raise SystemExit("Use Windows x64 and Python 3.14 for the full suite (including compression.zstd).")

    # Catch accidental live calls even if the worker catches and retries the error.
    # Run untrusted code only on an isolated machine.
    attempted = set()

    def offline(event, args):
        if event == "subprocess.Popen" and signature_check(*args):
            return
        if event in {"socket.connect", "socket.getaddrinfo", "subprocess.Popen", "os.system", "os.startfile"}:
            attempted.add(event)
            raise RuntimeError(f"Unexpected live operation during tests: {event}")

    sys.addaudithook(offline)
    sys.path.insert(0, str(ROOT))
    with tempfile.TemporaryDirectory(prefix="cmq-home-") as home:
        os.environ["CODEX_HOME"] = home
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
    if attempted:
        raise SystemExit(f"Unexpected live operations: {sorted(attempted)}")
    if not result.testsRun or result.skipped:
        raise SystemExit("The complete suite must run without skipped tests.")
    return 0 if result.wasSuccessful() else 1


if __name__ == "__main__":
    sys.exit(main())
