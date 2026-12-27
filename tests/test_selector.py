"""Exercise the SQL added by queue.patch against an in-memory database."""
import json
from pathlib import Path
import re
import sqlite3
import unittest


PATCH = Path(__file__).resolve().parents[1] / "engine/queue.patch"
ADDED = "\n".join(line[1:] for line in PATCH.read_text("utf8").splitlines()[3:]
                  if line.startswith("+"))


class SelectorTest(unittest.TestCase):
    def setUp(self):
        db = self.db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE thread_sections(id TEXT PRIMARY KEY, name TEXT);
            INSERT INTO thread_sections VALUES ('a','待归档'), ('b','待归档'), ('c','其他'), ('','待归档');
            CREATE TABLE threads(id TEXT PRIMARY KEY, updated_at_ms INTEGER,
                section_entered_at_ms INTEGER, rollout_path TEXT, thread_section_id TEXT,
                attached_thread_parent_id TEXT, is_pinned INTEGER, source TEXT, thread_source TEXT);
            INSERT INTO threads VALUES ('one',20,10,'file','a',NULL,0,'vscode','user'),
                                       ('two',20,10,'file','a',NULL,0,'cli',NULL);
        """)
        self.request = ["one", 20, 10, "file", "a"]
        parts = []
        for line in ADDED.splitlines():
            if "builder." in line:
                match = re.fullmatch(r'builder\.push\((".*")\);', line.strip())
                if match:
                    parts.append(json.loads(match[1]))
                else:
                    self.assertEqual(line.strip(), "builder.push_bind(request);")
                    parts.append("?")
        self.sql = "SELECT id FROM threads WHERE 1" + "".join(parts)

    def selected(self, request):
        return [r[0] for r in self.db.execute(self.sql, (json.dumps(request),))]

    def test_section_follows_fifth_field_even_with_duplicate_names(self):
        self.assertEqual(self.selected(self.request), ["one"])
        self.assertEqual(self.selected(["two", *self.request[1:]]), ["two"])
        self.db.execute("UPDATE threads SET thread_section_id='b' WHERE id='one'")
        self.assertEqual(self.selected(self.request), [])
        self.request[4] = "b"
        self.assertEqual(self.selected(self.request), ["one"])
        self.db.execute("UPDATE thread_sections SET name='其他' WHERE id='b'")
        self.assertEqual(self.selected(self.request), [])

    def test_stale_or_incomplete_request(self):
        for index, value in enumerate(["absent", 21, 11, "changed", "b"]):
            with self.subTest(field=index):
                request = self.request.copy()
                request[index] = value
                self.assertEqual(self.selected(request), [])
        for request in (None, {}, [], self.request[:4]):
            self.assertEqual(self.selected(request), [])
        with self.assertRaises(sqlite3.OperationalError):
            self.db.execute(self.sql, ("{",)).fetchall()

    def test_wrong_section(self):
        for section in ["c", "", "absent", None]:
            self.db.execute("UPDATE threads SET thread_section_id=?", (section,))
            self.assertEqual(self.selected([*self.request[:4], section]), [])

    def test_restricted_sources_and_status(self):
        for key, value in [("attached_thread_parent_id", "parent"), ("is_pinned", 1),
                           ("source", "exec"), ("thread_source", "agent_created_thread"),
                           ("thread_source", "subagent"), ("thread_source", "voice_chat"),
                           ("thread_source", "chatgpt_handoff"), ("thread_source", "unknown")]:
            with self.subTest(key=key):
                self.db.execute(f"UPDATE threads SET {key}=?", (value,))
                self.assertEqual(self.selected(self.request), [])
                self.db.rollback()

    def test_patch_guard_and_early_cutoff(self):
        self.assertIn('std::env::var("CODEX_WAIT_ARCHIVE_ONE") else {', ADDED)
        self.assertIn("return Ok(Vec::new());", ADDED)
        self.assertIn("idle_cutoff.max(Utc::now().timestamp_millis())", ADDED)


if __name__ == "__main__":
    unittest.main()
