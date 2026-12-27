"""Synthetic, account-free rollout resolution tests. Run with the release Python."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import uuid

try:
    from compression import zstd
except ImportError:
    zstd = None

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "app"))
import rollout_files as rollouts


class Rollouts(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name).resolve()
        self.tid = str(uuid.uuid4())
        folder = self.home / "sessions/2026/12/26"
        folder.mkdir(parents=True)
        self.plain = folder / f"rollout-2026-12-26T15-11-02-{self.tid}.jsonl"
        self.zst = self.plain.with_name(self.plain.name + ".zst")
        self.archive = self.home / "archived_sessions"
        self.archive.mkdir()

    def resolve(self, declared=None, end=None):
        return rollouts.resolve_rollout(self.home, declared or self.plain, self.tid, end)

    def test_plain_is_stat_only_and_declared_zst_also_resolves(self):
        self.plain.write_bytes(b"fixture")
        with patch.object(Path, "open", side_effect=AssertionError("ordinary rollout opened")):
            for path in (self.plain, self.zst):
                self.assertEqual(self.resolve(path, 7), (self.plain, 7))
            for bad in (0, -2, 6, 8, True, "7"):
                with self.assertRaises(ValueError):
                    self.resolve(end=bad)

    def test_unrelated_file_cannot_substitute_for_declared_path(self):
        other = self.plain.with_name(self.tid + ".jsonl")
        other.write_bytes(b"fixture")
        with self.assertRaises(ValueError):
            self.resolve()
        self.assertEqual(self.resolve(other), (other, 7))
        for name in ("prefix" + self.tid + ".jsonl", self.tid + ".jsonl.tmp",
                     self.tid + "-wrong.jsonl", str(uuid.uuid4()) + ".jsonl"):
            path = self.plain.with_name(name)
            path.write_bytes(b"fixture")
            with self.assertRaises(ValueError):
                self.resolve(path)

    def test_sibling_conflicts_and_publication_in_progress(self):
        self.plain.write_bytes(b"fixture")
        for path in (self.zst, self.archive / self.plain.name, self.archive / self.zst.name,
                     self.plain.with_name(self.plain.name + ".tmp"),
                     self.zst.with_name(self.zst.name + ".tmp"),
                     self.plain.with_name("rollout-compress-locked-test.tmp"),
                     self.plain.with_name(".rollout-materialize-test")):
            with self.subTest(name=path.name):
                path.touch()
                with self.assertRaises(ValueError):
                    self.resolve()
                path.unlink()
        self.plain.with_name("other.tmp").touch()
        self.assertEqual(self.resolve(), (self.plain, 7))

    def test_reject_outside_relative_traversal_and_hard_link(self):
        outside = self.home / "sessions-other" / self.plain.name
        outside.parent.mkdir()
        outside.write_bytes(b"fixture")
        for path in (outside, self.home / "sessions" / ".." / "sessions-other" / outside.name,
                     outside.relative_to(self.home)):
            with self.assertRaises(ValueError):
                self.resolve(path)
        self.plain.hardlink_to(outside)
        with self.assertRaises(ValueError):
            self.resolve()

    @unittest.skipUnless(os.name == "nt", "Windows extended paths")
    def test_long_and_mixed_windows_prefixes(self):
        path = self.plain.parent / ("路径" * 64) / ("b" * 95) / self.plain.name
        path.parent.mkdir(parents=True)
        path.write_bytes(b"fixture")
        self.assertGreater(len(str(path)), 260)
        extended = Path("\\\\?\\" + str(path))
        for declared in (path, extended):
            for home in (self.home, Path("\\\\?\\" + str(self.home))):
                self.assertEqual(rollouts.resolve_rollout(home, declared, self.tid), (declared, 7))

    @unittest.skipUnless(os.name == "nt", "Windows junction")
    def test_directory_junction_cannot_escape_sessions(self):
        import _winapi
        outside = self.home / "other"
        outside.mkdir()
        (outside / self.plain.name).write_bytes(b"fixture")
        alias = self.plain.parent / "redirect"
        _winapi.CreateJunction(str(outside), str(alias))
        with self.assertRaises(ValueError):
            self.resolve(alias / self.plain.name)

    def header(self, **extra):
        meta = {"type": "session_meta", "payload": {"id": self.tid, **extra}}
        return json.dumps(meta, ensure_ascii=False).encode() + b"\r\n"

    @unittest.skipUnless(zstd, "release Python 3.14")
    def test_normal_and_subagent_compressed_no_materialization(self):
        for source in ("user", "subagent"):
            data = self.header(thread_source=source, note="中文" * 50000) + b"{}\n" * 500000
            compressed = zstd.compress(data)
            self.zst.write_bytes(compressed)
            for declared in (self.plain, self.zst):
                self.assertEqual(self.resolve(declared, len(data)), (self.zst, len(data)))
                self.assertEqual(self.resolve(declared), (self.zst, len(data)))
            for bad in (len(data) + 1, len(data) - 1, len(compressed)):
                with self.assertRaises(ValueError):
                    self.resolve(end=bad)
            self.assertEqual(list(self.zst.parent.iterdir()), [self.zst])
            self.assertEqual(self.zst.read_bytes(), compressed)

    @unittest.skipUnless(zstd, "release Python 3.14")
    def test_bad_or_overlong_header_no_content_in_error(self):
        for data in (b"private-text\n", self.header(id=str(uuid.uuid4())),
                     self.header().replace(b"session_meta", b"other"), b"{}\n",
                     self.header(note="x" * (1024 * 1024))):
            self.zst.write_bytes(zstd.compress(data))
            with self.assertRaises(ValueError) as result:
                self.resolve()
            self.assertNotIn("private-text", str(result.exception))

    @unittest.skipUnless(zstd, "release Python 3.14")
    def test_native_compressor_preserves_old_mtime(self):
        data = self.header() + b"{}\n"
        self.zst.write_bytes(zstd.compress(data))
        os.utime(self.zst, (1700000000, 1700000000))
        self.assertEqual(self.resolve(self.zst, len(data)), (self.zst, len(data)))

    @unittest.skipUnless(zstd, "release Python 3.14")
    def test_full_frame_verification_including_trailing_data(self):
        data = self.header() + os.urandom(400000)
        frame = zstd.compress(data, options={zstd.CompressionParameter.checksum_flag: 1})
        self.zst.write_bytes(frame)
        self.assertEqual(self.resolve(), (self.zst, len(data)))
        for bad in (b"", b"not a frame", frame[:-1], frame + b"tail", frame + frame,
                    frame[:-1] + bytes([frame[-1] ^ 1])):
            self.zst.write_bytes(bad)
            with self.assertRaises(ValueError):
                self.resolve()

    @unittest.skipUnless(zstd, "release Python 3.14")
    def test_publication_during_read_is_detected(self):
        self.zst.write_bytes(zstd.compress(self.header()))
        check = rollouts._check_header

        def publish(header, tid):
            check(header, tid)
            self.plain.write_bytes(header)

        with patch.object(rollouts, "_check_header", publish), self.assertRaises(ValueError):
            self.resolve()


if __name__ == "__main__":
    unittest.main()
