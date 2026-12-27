"""Lifecycle integration with fake task registration and fake releases."""
import hashlib
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

if os.name == "nt":
    import msvcrt
    from app import lifecycle as lc


@unittest.skipUnless(os.name == "nt", "Windows release manager")
class LifecycleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "模拟 用户"
        self.data = self.root / "data"
        self.settings = self.data / "settings.json"
        self.pointer = self.root / "current.json"
        self.configure = Mock(return_value={"hello": "你好"})
        self.registration = None
        self.task_failed = False
        task = patch.object(lc, "_task", self.task)
        task.start()
        self.addCleanup(task.stop)
        self.bundle = self.make("1.0.0")

    def task(self, op, root, owner, previous, target=None):
        self.assertEqual(root, self.root)
        if self.registration and self.registration != (owner, previous):
            raise RuntimeError("conflict")
        if op == "check":
            return "enabled" if self.registration else "missing"
        if op == "set":
            if self.task_failed:
                raise RuntimeError("failed")
            self.registration = (owner, target)
        elif op == "remove":
            self.registration = None
        else:
            self.fail("unknown operation")

    def make(self, version):
        package = self.base / version
        lines = []
        for rel in ("VERSION", "app/main.py", "app/lifecycle.py", "runtime/python.exe",
                    "runtime/pythonw.exe", "bin/codex-app-server.exe", "说明.txt"):
            path = package / rel
            path.parent.mkdir(exist_ok=True, parents=True)
            content = version.encode() if rel == "VERSION" else (rel + version).encode()
            path.write_bytes(content)
            lines.append(f"{hashlib.sha256(content).hexdigest()}  {rel}\n")
        (package / "SHA256SUMS").write_text("".join(lines), encoding="utf8")
        return package

    def action(self, op):
        return lc.manage(op, self.bundle, self.root, self.configure)

    def version(self):
        return json.loads(self.pointer.read_text("utf8"))["version"]

    def test_lifecycle(self):
        self.assertIn("未安装", self.action("status"))
        self.assertFalse(self.root.exists())
        self.action("install")
        self.configure.assert_called_once_with(self.data)
        self.assertEqual(json.loads(self.settings.read_text("utf8")), {"hello": "你好"})
        self.settings.write_bytes(b'{"manual":true}')
        (self.data / "queue").write_bytes(b"pending")
        self.bundle = self.make("1.1.0")
        self.action("upgrade")
        self.action("upgrade")
        self.assertEqual(self.version(), "1.1.0")
        self.assertIn("enabled", self.action("status"))
        self.action("rollback")
        self.assertEqual(self.version(), "1.0.0")
        self.assertEqual(self.registration[1], "1.0.0")
        self.action("uninstall")
        self.assertIsNone(self.registration)
        self.assertFalse(self.pointer.exists())
        self.assertEqual(list((self.root / "releases").iterdir()), [])
        self.assertEqual((self.data / "queue").read_bytes(), b"pending")
        self.action("install")
        self.assertEqual(self.settings.read_bytes(), b'{"manual":true}')
        self.assertEqual(self.configure.call_count, 1)

    def test_version_switch_and_uninstall_preserve_binding_and_new_receipts(self):
        self.action("install")
        records = {
            "settings.json": b'{"section":"original"}',
            "receipt.jsonl": b'{"key":"one/1","action":"prefix-ready"}\n',
            "intake.jsonl": b'{"id":"two","result":"trigger"}\n',
        }
        for name, payload in records.items():
            (self.data / name).write_bytes(payload)
        self.bundle = self.make("1.1.0")
        for operation in ("upgrade", "rollback", "uninstall", "install"):
            with self.subTest(operation=operation):
                self.action(operation)
                for name, payload in records.items():
                    self.assertEqual((self.data / name).read_bytes(), payload)
                if operation == "upgrade":
                    # A rollback must retain work recorded by the newer version.
                    records["intake.jsonl"] += b'{"id":"two","result":"confirmed"}\n'
                    records["receipt.jsonl"] += b'{"key":"two/2","action":"prefix-ready"}\n'
                    for name in ("intake.jsonl", "receipt.jsonl"):
                        (self.data / name).write_bytes(records[name])
        self.configure.assert_called_once()

    def test_tampering_and_extra_files_preserved(self):
        self.action("install")
        app = self.root / "releases/1.0.0/app"
        (app / "main.py").write_bytes(b"modified")
        (app / "extra").write_bytes(b"personal")
        with self.assertRaises(ValueError):
            self.action("status")
        self.assertIn("改动", self.action("uninstall"))
        self.assertEqual((app / "main.py").read_bytes(), b"modified")
        self.assertEqual((app / "extra").read_bytes(), b"personal")
        self.assertFalse((app / "lifecycle.py").exists())

    def test_tampered_manifest(self):
        self.action("install")
        folder = self.root / "releases/1.0.0"
        (folder / "SHA256SUMS").write_bytes(b"")
        self.action("uninstall")
        self.assertTrue((folder / "app/main.py").exists())

    def test_bad_manifest(self):
        manifest = self.bundle / "SHA256SUMS"
        original = manifest.read_bytes()
        for bad in ["../target", "/abs", "a:stream", "nul.txt", "a\\b", "vErSiOn"]:
            with self.subTest(bad=bad):
                manifest.write_bytes(original + b"0" * 64 + b"  " + bad.encode())
                with self.assertRaises(ValueError):
                    self.action("install")
        manifest.write_bytes(original)
        (self.bundle / "app/main.py").write_bytes(b"modified")
        with self.assertRaises(ValueError):
            self.action("install")
        self.assertIsNone(self.registration)
        self.assertFalse(self.pointer.exists())

    def test_worker_busy(self):
        self.action("install")
        with (self.data / "worker.lock").open("r+b") as handle:
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            with self.assertRaisesRegex(RuntimeError, "稍后"):
                self.action("uninstall")
        self.assertEqual(self.version(), "1.0.0")

    def test_task_conflict(self):
        self.action("install")
        self.registration = ("other", "1.0.0")
        with self.assertRaisesRegex(RuntimeError, "conflict"):
            self.action("uninstall")
        self.assertEqual(self.registration, ("other", "1.0.0"))
        self.assertEqual(self.version(), "1.0.0")

    def test_failed_upgrade(self):
        self.action("install")
        self.bundle = self.make("1.2.0")
        self.task_failed = True
        with self.assertRaisesRegex(RuntimeError, "failed"):
            self.action("upgrade")
        self.assertEqual(self.version(), "1.0.0")
        self.assertEqual(self.registration[1], "1.0.0")
        self.assertFalse((self.root / "releases/1.2.0").exists())
        self.task_failed = False
        self.action("upgrade")
        self.assertEqual(self.version(), "1.2.0")

    def test_configuration_cancelled(self):
        self.configure.side_effect = ValueError("cancelled")
        with self.assertRaisesRegex(ValueError, "cancelled"):
            self.action("install")
        self.assertFalse((self.root / "releases/1.0.0").exists())
        self.assertFalse(self.pointer.exists())
        self.assertIsNone(self.registration)

    def test_extra_module_blocks_rollback(self):
        self.action("install")
        self.bundle = self.make("1.2.0")
        self.action("upgrade")
        (self.root / "releases/1.0.0/app/extra.py").write_bytes(b"x")
        with self.assertRaises(ValueError):
            self.action("rollback")
        self.assertEqual(self.version(), "1.2.0")
        self.assertEqual(self.registration[1], "1.2.0")

    def test_invalid_current(self):
        self.action("install")
        state = json.loads(self.pointer.read_bytes())
        state["version"] = "../data"
        self.pointer.write_text(json.dumps(state), encoding="utf8")
        with self.assertRaises(ValueError):
            self.action("uninstall")
        self.assertTrue(self.settings.exists())
