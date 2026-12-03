import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


RELEASE_SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "release.py"


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "Release test")
        self.git("config", "user.email", "release@example.invalid")
        (self.repo / "pyproject.toml").write_text(
            '[project]\nname = "engraving-workbench"\nversion = "1.1.0"\n'
            '[tool.example]\nversion = "9.9.9"\n',
            encoding="utf-8",
        )
        (self.repo / "CHANGELOG.md").write_text(
            "# 更新日志\n\n## [1.1.0] - 2026-12-03\n\n- 首次公开发布\n",
            encoding="utf-8",
        )
        self.initial = self.commit("feat: 初始应用")

    def git(self, *args):
        return subprocess.run(
            ["git", "-C", self.repo, *args],
            capture_output=True,
            check=True,
            encoding="utf-8",
        ).stdout.strip()

    def commit(self, subject, body=""):
        self.git("add", ".")
        self.git("commit", "-q", "--allow-empty", "-m", subject, "-m", body)
        head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/main", head)
        return head

    def prepare(self, tested=None, check=True):
        self.notes = self.root / "notes.md"
        output = self.root / "github-output"
        output.write_text("", encoding="utf-8")
        result = subprocess.run(
            [
                sys.executable,
                RELEASE_SCRIPT,
                "prepare",
                "--expected-sha",
                tested or self.git("rev-parse", "HEAD"),
                "--notes-file",
                self.notes,
            ],
            cwd=self.repo,
            env={**os.environ, "GITHUB_OUTPUT": str(output), "PYTHONUTF8": "1"},
            capture_output=True,
            encoding="utf-8",
        )
        if not check:
            return result
        self.assertEqual(result.returncode, 0, result.stderr)
        return dict(line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines())

    def test_initial_release_uses_project_version_and_existing_notes(self):
        planned = self.prepare()

        self.assertEqual(planned, {"mode": "tag", "tag": "v1.1.0", "base_tag": ""})
        self.assertEqual(self.notes.read_text(encoding="utf-8").strip(), "- 首次公开发布")
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_fix_increments_patch_and_preserves_prior_notes_and_other_toml_fields(self):
        self.git("tag", "v1.1.0")
        self.commit("fix: 修复导入")

        planned = self.prepare()

        self.assertEqual(planned, {"mode": "bump", "tag": "v1.1.1", "base_tag": "v1.1.0"})
        changelog = (self.repo / "CHANGELOG.md").read_text(encoding="utf-8")
        self.assertRegex(changelog, r"(?s)## \[1\.1\.1\].*修复导入.*## \[1\.1\.0\].*首次公开发布")
        project = (self.repo / "pyproject.toml").read_text(encoding="utf-8")
        self.assertIn('version = "1.1.1"', project)
        self.assertIn('version = "9.9.9"', project)

    def test_feature_increments_minor_using_only_reachable_stable_tags(self):
        self.git("tag", "v1.1.0")
        self.git("switch", "-qc", "unmerged")
        self.commit("feat: experimental")
        self.git("tag", "v99.0.0")
        self.git("switch", "-q", "main")
        self.commit("feat(import): 支持导入")
        self.git("tag", "v8.1.0-rc.1")
        self.git("tag", "v01.1.0")
        self.commit("fix: settle imports")

        self.assertEqual(self.prepare()["tag"], "v1.2.0")

    def test_breaking_marker_in_header_increments_major(self):
        self.git("tag", "v1.1.0")
        self.commit("refactor(api)!: 更新导入接口")

        self.assertEqual(self.prepare()["tag"], "v2.0.0")

    def test_breaking_change_in_body_increments_major(self):
        self.git("tag", "v1.1.0")
        self.commit("fix: 更新导入接口", "BREAKING CHANGE: 更新导入数据字段")

        self.assertEqual(self.prepare()["tag"], "v2.0.0")
        self.assertIn("更新导入数据字段", self.notes.read_text(encoding="utf-8"))

    def test_outdated_test_run_does_not_release_new_unchecked_content(self):
        self.commit("fix: newer")
        self.git("checkout", "-q", "--detach", self.initial)

        self.assertEqual(self.prepare()["mode"], "skip")
        self.assertFalse(self.notes.exists())

    def test_retry_reuses_tag_pointing_to_the_tested_commit(self):
        self.git("tag", "-a", "v1.1.0", "-m", "v1.1.0")

        self.assertEqual(self.prepare(), {"mode": "tagged", "tag": "v1.1.0", "base_tag": ""})
        self.assertEqual(self.notes.read_text(encoding="utf-8").strip(), "- 首次公开发布")

    def test_retry_reuses_tag_on_the_generated_release_commit(self):
        self.git("tag", "v1.1.0")
        tested = self.commit("fix: 修复导入")
        self.prepare(tested)
        release_commit = self.commit("chore(release): v1.1.1")
        self.git("tag", "-a", "v1.1.1", "-m", "v1.1.1")
        self.git("checkout", "-q", "--detach", tested)

        self.assertEqual(self.prepare(tested), {"mode": "tagged", "tag": "v1.1.1", "base_tag": "v1.1.0"})
        self.assertEqual(self.git("rev-parse", "HEAD"), release_commit)
        self.assertIn("修复导入", self.notes.read_text(encoding="utf-8"))
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_conflicting_project_version_leaves_files_unchanged(self):
        self.git("tag", "v1.0.0")
        self.commit("fix: uncoordinated version")

        result = self.prepare(check=False)

        self.assertNotEqual(result.returncode, 0)
        self.assertIn("1.1.0", result.stderr)
        self.assertIn("v1.0.0", result.stderr)
        self.assertEqual(self.git("status", "--porcelain"), "")

    def test_pending_changelog_notes_are_published_and_cleared(self):
        self.git("tag", "v1.1.0")
        changelog = self.repo / "CHANGELOG.md"
        existing = changelog.read_text(encoding="utf-8")
        changelog.write_text(existing.replace(
            "## [1.1.0]", "## [Unreleased]\n\n- 精雕导入页增加说明\n\n## [1.1.0]",
        ), encoding="utf-8")
        self.commit("docs: clarify millimeter imports")

        self.assertEqual(self.prepare()["tag"], "v1.1.1")
        updated = changelog.read_text(encoding="utf-8")
        self.assertIn("精雕导入页增加说明", self.notes.read_text(encoding="utf-8"))
        self.assertIn("## [Unreleased]\n\n## [1.1.1]", updated)
        self.assertEqual(updated.count("精雕导入页增加说明"), 1)


if __name__ == "__main__":
    unittest.main()
