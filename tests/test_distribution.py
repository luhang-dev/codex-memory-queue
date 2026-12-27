"""Exercise the real package assembly with dummy binaries and public documents."""
from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import posixpath
import re
import tempfile
import unittest
import zipfile

import package


# Review additions independently of the packager. In particular the source
# checkout's automation, signing tools and AGENTS.md must stay out of installs.
PUBLIC = {
    "VERSION", "README.md", "README.en.md", "LICENSE", "NOTICE", "THIRD_PARTY.md",
    "CONTRIBUTING.md", "SECURITY.md", "docs/demo.svg", "engine/README.md",
    "THIRD_PARTY_NOTICES.txt", "PYTHON_NOTICES.txt", "bin/codex-app-server.exe",
    "Install.cmd", "Pause.cmd", "Resume.cmd", "Rollback.cmd", "Status.cmd",
    "Uninstall.cmd", "Updates.cmd", "Upgrade.cmd",
    "app/main.py", "app/lifecycle.py", "app/wait_archive.py", "app/rollout_files.py",
    "app/version_gate.py", "app/validate_upgrade.py", "app/test_wait_archive.py",
    "app/fast_intake.py", "app/local_server.py", "app/updates.py",
}

REPO_DOCS = ("AGENTS.md", "MAINTAINING.md", "docs/decisions.md", "docs/dependencies.md")
REPO_BASE = "https://github.com/luhang-dev/codex-memory-queue/blob/main/"


class Distribution(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        bundle = root / "test-package"
        (bundle / "bin").mkdir(parents=True)
        engine = root / "engine.exe"
        engine.write_bytes(b"fixture")
        notices = b"Synthetic notices"
        (root / "THIRD_PARTY_NOTICES.txt").write_bytes(notices)
        (root / "notices-report.json").write_text(json.dumps({
            "missing_direct_text": [], "notices_sha256": hashlib.sha256(notices).hexdigest(),
        }), encoding="utf8")
        with redirect_stdout(io.StringIO()):
            package.assemble(bundle, engine, root)
        self.archive = zipfile.ZipFile(bundle.with_suffix(".zip"))
        self.addCleanup(self.archive.close)

    def test_only_reviewed_files_are_added_to_the_zip_and_manifest(self):
        paths = self.archive.namelist()
        self.assertCountEqual(paths, ["CodexMemoryQueue/" + f for f in PUBLIC | {"SHA256SUMS"}])
        manifest = self.archive.read("CodexMemoryQueue/SHA256SUMS").decode().splitlines()
        self.assertCountEqual(manifest, [
            hashlib.sha256(self.archive.read("CodexMemoryQueue/" + f)).hexdigest() + "  " + f
            for f in PUBLIC
        ])

    def test_document_links_work_in_their_delivery_location(self):
        # A link that works from GitHub may point outside the downloaded ZIP.
        for doc in [*REPO_DOCS, *sorted(f for f in PUBLIC if f.endswith(".md"))]:
            packaged = doc in PUBLIC
            content = (self.archive.read("CodexMemoryQueue/" + doc).decode("utf8") if packaged
                       else (package.ROOT / doc).read_text("utf8"))
            for href in re.findall(r"\]\(([^)]+)\)", content):
                target = href.partition("#")[0]
                if not target:
                    continue
                with self.subTest(document=doc, link=href):
                    if target.startswith(REPO_BASE):
                        self.assertTrue((package.ROOT / target[len(REPO_BASE):]).is_file())
                    elif "://" not in target:
                        rel = posixpath.normpath(posixpath.join(posixpath.dirname(doc), target))
                        if packaged:
                            self.assertIn("CodexMemoryQueue/" + rel, self.archive.namelist())
                        else:
                            self.assertTrue((package.ROOT / rel).is_file())
