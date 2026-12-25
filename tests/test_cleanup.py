"""Windows integration tests with a real open file. No live Codex profile."""
from pathlib import Path
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

if os.name=="nt":
    sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"app"))
    import version_gate as v


@unittest.skipUnless(os.name=="nt","Windows file sharing")
class Cleanup(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.data=Path(temp.name)
        self.keep=self.data/"receipt.jsonl"
        self.keep.write_text("original")

    def tearDown(self):
        self.assertEqual(self.keep.read_text(),"original")

    def hold(self,folder):
        file=folder/("probe-"+"c"*24)/".tmp"/"plugins-clone-test"/".git"/"objects"/"pack"/"test.pack"
        file.parent.mkdir(parents=True)
        handle=file.open("wb")
        self.addCleanup(handle.close)
        return handle

    def test_real_sharing_violation_and_next_tick(self):
        with v.probe_workspace(self.data) as scratch:
            f=self.hold(scratch)
            with self.assertRaises(PermissionError) as exc:
                Path(f.name).unlink()
            self.assertEqual(exc.exception.winerror,32)
        self.assertTrue(scratch.exists())
        self.assertEqual(len(list(self.data.glob("cleanup-*.json"))),1)
        f.close()
        v.reap_probes(self.data)
        self.assertFalse(scratch.exists())
        self.assertFalse(list(self.data.glob("cleanup-*.json")))

    def test_original_error_wins(self):
        with patch.object(v.time,"sleep"), self.assertRaisesRegex(ValueError,"schema changed"):
            with v.probe_workspace(self.data) as scratch:
                self.hold(scratch)
                raise ValueError("schema changed")

    def test_identity_and_untracked_directories(self):
        with patch.object(v.time,"sleep"), v.probe_workspace(self.data) as scratch:
            f=self.hold(scratch)
        f.close()
        moved=scratch.with_name("original")
        scratch.rename(moved)
        scratch.mkdir()
        v.reap_probes(self.data)
        self.assertTrue(scratch.exists())
        self.assertTrue(moved.exists())

    def test_active_pack_waits_and_readonly_is_reclaimed(self):
        with v.probe_workspace(self.data) as scratch:
            child=scratch/("smoke-"+"a"*32)
            child.mkdir()
            pack=child/"tmp_pack_example"
            pack.write_bytes(b"test")
        self.assertTrue(pack.exists())
        final=pack.rename(pack.with_name("finished.pack"))
        final.chmod(0o444)
        v.reap_probes(self.data)
        self.assertFalse(scratch.exists())

    def test_completed_tests_not_replayed_on_cleanup_error(self):
        from unittest.mock import Mock
        import validate_upgrade as trial
        section="sample"
        with patch.object(v,"installed",return_value={"directory":str(self.data)}), \
            patch.object(v,"Guard"),patch.object(v,"memory_settings"),patch.object(v,"sha"), \
            patch.object(v,"trusted"),patch.object(v.sp,"check_output",
                side_effect=[b"codex-cli 0.180.0",b"codex-app-server 0.180.0"]), \
            patch.object(trial,"regression") as regression,patch.object(v.time,"sleep"), \
            patch.object(trial,"pilot",return_value="waiting"):
            handles=[]
            regression.side_effect=lambda _,__,scratch: handles.append(self.hold(scratch))
            v.maintain(self.data,section,"hash")
            self.assertTrue(v.load(self.data/"pending-update.json")["tests"])
            self.assertTrue(list(self.data.glob("cleanup-*.json")))
            handles[0].close()
            v.reap_probes(self.data)
            v.maintain(self.data,section,"hash")
            regression.assert_called_once()
            self.assertFalse(list(self.data.glob("cleanup-*.json")))
