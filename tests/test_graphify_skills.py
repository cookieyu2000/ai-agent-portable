import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import graphify_skills
from install_optional import InstallError


class GraphifySkillsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "checkout"
        self.homes = {agent: self.root / agent for agent in ("codex", "claude")}
        self.package = {
            "version": "0.9.127", "commit": "a" * 40,
            "license_files": ["LICENSE", "LICENSE-MIT", "NOTICE"],
        }
        for bundle, file in (
            ("codex", "skill-codex.md"), ("claude", "skill.md"), ("windows", "skill-windows.md")
        ):
            references = self.source / "graphify" / "skills" / bundle / "references"
            references.mkdir(parents=True)
            (references / "extraction-spec.md").write_text(bundle, encoding="utf-8")
            (self.source / "graphify" / file).write_text(f"skill for {bundle}", encoding="utf-8")
        for name in self.package["license_files"]:
            (self.source / name).write_text(name, encoding="utf-8")

    def install(self, *, apply=True, with_source=True, system="Linux"):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch("platform.system", return_value=system):
            graphify_skills.ensure_skills(self.source if with_source else None, self.package, self.homes, apply)
        return output.getvalue()

    def test_platform_specific_content_licenses_stamp_and_rerun(self):
        self.install()
        for agent, home in self.homes.items():
            skill = home / "skills" / "graphify"
            self.assertEqual((skill / "SKILL.md").read_text(), f"skill for {agent}")
            self.assertEqual((skill / "references" / "extraction-spec.md").read_text(), agent)
            self.assertEqual((skill / ".graphify_version").read_bytes(), b"0.9.127")
            for name in self.package["license_files"]:
                self.assertEqual((home / "licenses" / "graphify" / self.package["commit"] / name).read_text(), name)
        backup = self.homes["codex"] / "skills" / "graphify" / "SKILL.md.bak"
        backup.write_text("previous user edits", encoding="utf-8")
        with mock.patch.object(graphify_skills.shutil, "copytree", side_effect=AssertionError("recopy")):
            self.install()
        self.assertEqual(backup.read_text(), "previous user edits")

    def test_windows_uses_windows_body_and_references_only_for_claude(self):
        self.install(system="Windows")
        for agent, bundle in (("codex", "codex"), ("claude", "windows")):
            skill = self.homes[agent] / "skills" / "graphify"
            self.assertEqual((skill / "SKILL.md").read_text(), f"skill for {bundle}")
            self.assertEqual((skill / "references" / "extraction-spec.md").read_text(), bundle)

    def test_dry_run_both_with_and_without_source_never_writes(self):
        for with_source in (False, True):
            with self.subTest(with_source=with_source), mock.patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")):
                output = self.install(apply=False, with_source=with_source)
                self.assertIn(str(self.homes["claude"] / "skills" / "graphify"), output)
                self.assertIn(str(self.homes["codex"] / "skills" / "graphify"), output)
        with self.assertRaisesRegex(InstallError, "verified source"):
            self.install(with_source=False)
        self.assertFalse(any(home.exists() for home in self.homes.values()))

    def test_collision_in_last_agent_leaves_first_agent_untouched(self):
        skill = self.homes["claude"] / "skills" / "graphify"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("my skill", encoding="utf-8")
        for with_source, apply, reason in (
            (False, False, "without pinned source"), (True, False, "different content"), (True, True, "different content")
        ):
            with self.subTest(reason=reason, apply=apply), self.assertRaisesRegex(InstallError, reason):
                self.install(apply=apply, with_source=with_source)
            self.assertFalse(self.homes["codex"].exists())
            self.assertEqual((skill / "SKILL.md").read_text(), "my skill")

    def test_license_collision_and_malformed_source_are_caught_before_install(self):
        conflicting = self.homes["claude"] / "licenses" / "graphify" / self.package["commit"] / "NOTICE"
        conflicting.parent.mkdir(parents=True)
        conflicting.write_text("different", encoding="utf-8")
        with self.assertRaisesRegex(InstallError, "different content"):
            self.install()
        self.assertFalse(self.homes["codex"].exists())
        conflicting.unlink()
        (self.source / "graphify" / "skills" / "claude" / "references" / "extraction-spec.md").unlink()
        with self.assertRaisesRegex(InstallError, "missing Graphify extraction reference"):
            self.install()
        self.assertFalse(self.homes["codex"].exists())

    def test_same_home_cannot_silently_select_a_platform_variant(self):
        self.homes["claude"] = self.homes["codex"]
        with self.assertRaisesRegex(InstallError, "separate Graphify skill"):
            self.install()
        self.assertFalse(self.homes["codex"].exists())
