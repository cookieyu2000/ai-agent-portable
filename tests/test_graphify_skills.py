import contextlib
import io
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import graphify_skills
from install_optional import InstallError


# Excerpt of Step 1 from upstream graphify/skill.md at da1245e (Apache-2.0);
# skill-codex.md carries the same block.
BASH_STEP_1 = r'''### Step 1 - Ensure graphify is installed

```bash
# Detect the correct Python interpreter (handles uv tool, pipx, venv, system installs)
PYTHON=""
GRAPHIFY_BIN=$(which graphify 2>/dev/null)
# 1. uv tool installs — most reliable on modern Mac/Linux
if [ -z "$PYTHON" ] && command -v uv >/dev/null 2>&1; then
    _UV_PY=$(uv tool run --from graphifyy python -c "import sys; print(sys.executable)" 2>/dev/null)
    if [ -n "$_UV_PY" ]; then PYTHON="$_UV_PY"; fi
fi
# 2. Read shebang from graphify binary (pipx and direct pip installs)
if [ -z "$PYTHON" ] && [ -n "$GRAPHIFY_BIN" ]; then
    _SHEBANG=$(head -1 "$GRAPHIFY_BIN" | tr -d '#!')
    case "$_SHEBANG" in
        *[!a-zA-Z0-9/_.@-]*) ;;
        *) "$_SHEBANG" -c "import graphify" 2>/dev/null && PYTHON="$_SHEBANG" ;;
    esac
fi
# 3. Fall back to python3
if [ -z "$PYTHON" ]; then PYTHON="python3"; fi
if ! "$PYTHON" -c "import graphify" 2>/dev/null; then
    if command -v uv >/dev/null 2>&1; then
        uv tool install --upgrade graphifyy -q 2>&1 | tail -3
        _UV_PY=$(uv tool run --from graphifyy python -c "import sys; print(sys.executable)" 2>/dev/null)
        if [ -n "$_UV_PY" ]; then PYTHON="$_UV_PY"; fi
    else
        "$PYTHON" -m pip install graphifyy -q 2>/dev/null \
          || "$PYTHON" -m pip install graphifyy -q --break-system-packages 2>&1 | tail -3
    fi
fi
# Write interpreter path for all subsequent steps (persists across invocations)
mkdir -p graphify-out
"$PYTHON" -c "import sys; open('graphify-out/.graphify_python', 'w', encoding='utf-8').write(sys.executable)"
```

If the import succeeds, print nothing and move straight to Step 2.
'''

# Excerpt of Step 1 from upstream graphify/skill-windows.md at da1245e (Apache-2.0).
WINDOWS_STEP_1 = r'''### Step 1 - Ensure graphify is installed

```powershell
$GRAPHIFY_PYTHON = $null

# Try to find the right Python (uv → pipx → active env)
$GRAPHIFY_PYTHON = Find-GraphifyPython

# Not found — install then re-detect
if (-not $GRAPHIFY_PYTHON) {
    if (Get-Command uv -ErrorAction SilentlyContinue) {
        uv tool install --upgrade graphifyy -q 2>&1 | Select-Object -Last 3
    }
    $GRAPHIFY_PYTHON = Find-GraphifyPython
}
```
'''

# The installer marks the only lines it adds to an upstream skill.
PIN_BLOCK = re.compile(
    r"# >>> ai-agent-portable: pinned Graphify runtime >>>\n.*?# <<< ai-agent-portable <<<\n", re.S)


def without_pin(text):
    return PIN_BLOCK.sub("", text, count=1)


class GraphifySkillsTest(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.source = self.root / "checkout"
        self.homes = {agent: self.root / agent for agent in ("codex", "claude")}
        # A space and a quote check that the interpreter path stays a single shell word.
        self.pinned = self.root / "run time's" / "bin" / "python"
        self.package = {
            "version": "0.9.127", "commit": "a" * 40,
            "license_files": ["LICENSE", "LICENSE-MIT", "NOTICE"],
        }
        self.bodies = {}
        for bundle, file in (
            ("codex", "skill-codex.md"), ("claude", "skill.md"), ("windows", "skill-windows.md")
        ):
            references = self.source / "graphify" / "skills" / bundle / "references"
            references.mkdir(parents=True)
            (references / "extraction-spec.md").write_text(bundle, encoding="utf-8")
            step = WINDOWS_STEP_1 if bundle == "windows" else BASH_STEP_1
            self.bodies[bundle] = f"# Graphify skill for {bundle}\n\n{step}"
            (self.source / "graphify" / file).write_bytes(self.bodies[bundle].encode("utf-8"))
        for name in self.package["license_files"]:
            (self.source / name).write_text(name, encoding="utf-8")

    def install(self, *, apply=True, with_source=True, system="Linux"):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), mock.patch("platform.system", return_value=system):
            graphify_skills.ensure_skills(
                self.source if with_source else None, self.package, self.homes, apply,
                pinned_python=self.pinned)
        return output.getvalue()

    def installed(self, agent):
        return (self.homes[agent] / "skills" / "graphify" / "SKILL.md").read_bytes().decode("utf-8")

    def make_pinned_interpreter(self):
        """A stand-in for the venv interpreter that records each call and runs the real Python."""
        self.pinned.parent.mkdir(parents=True)
        log = shlex.quote(str(self.root / "pinned.log"))
        self.pinned.write_text(
            f'#!/bin/sh\necho "$*" >> {log}\nexec {shlex.quote(sys.executable)} "$@"\n', encoding="utf-8")
        self.pinned.chmod(0o755)

    def run_step_1(self, agent):
        """Run the installed Step 1 shell block with a uv that records every request."""
        work = self.root / f"work-{agent}"
        fake_bin = self.root / "fake-bin"
        library = self.root / "library"
        for directory in (work, fake_bin, library / "graphify"):
            directory.mkdir(parents=True, exist_ok=True)
        (library / "graphify" / "__init__.py").write_text("", encoding="utf-8")
        uv = fake_bin / "uv"
        uv.write_text(
            f'#!/bin/sh\necho "$*" >> {shlex.quote(str(self.root / "uv.log"))}\n'
            f"echo {shlex.quote(sys.executable)}\n", encoding="utf-8")
        uv.chmod(0o755)
        block = self.installed(agent).split("```bash\n", 1)[1].split("\n```", 1)[0]
        result = subprocess.run(
            ["bash", "-c", block], cwd=work, capture_output=True, text=True,
            env={"PATH": f"{fake_bin}:/usr/bin:/bin", "PYTHONPATH": str(library), "HOME": str(self.root)})
        self.assertEqual(0, result.returncode, result.stderr)
        self.assertTrue((work / "graphify-out" / ".graphify_python").is_file())
        return self.root / "uv.log", self.root / "pinned.log"

    def write_unpinned_install(self, agent):
        """What the installer wrote before it pinned skills: the upstream body, unchanged."""
        skill = self.homes[agent] / "skills" / "graphify"
        shutil.copytree(self.source / "graphify" / "skills" / agent / "references", skill / "references")
        (skill / "SKILL.md").write_bytes(self.bodies[agent].encode("utf-8"))
        (skill / ".graphify_version").write_bytes(b"0.9.127")
        return skill

    def test_platform_specific_content_licenses_stamp_and_rerun(self):
        self.install()
        for agent, home in self.homes.items():
            skill = home / "skills" / "graphify"
            self.assertEqual(self.bodies[agent], without_pin(self.installed(agent)))
            self.assertEqual(1, len(PIN_BLOCK.findall(self.installed(agent))))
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
            self.assertEqual(self.bodies[bundle], without_pin(self.installed(agent)))
            self.assertEqual((skill / "references" / "extraction-spec.md").read_text(), bundle)

    @unittest.skipIf(os.name == "nt", "runs the POSIX shell Step 1")
    def test_bash_step_1_uses_the_pinned_runtime_instead_of_uv(self):
        self.make_pinned_interpreter()
        self.install()
        for agent in ("claude", "codex"):
            with self.subTest(agent=agent):
                uv_log, pinned_log = self.run_step_1(agent)
                self.assertFalse(uv_log.exists(), "Step 1 asked uv for the latest graphifyy")
                self.assertIn("import graphify", pinned_log.read_text())
                pinned_log.unlink()

    @unittest.skipIf(os.name == "nt", "runs the POSIX shell Step 1")
    def test_bash_step_1_falls_back_to_upstream_lookup_without_the_runtime(self):
        self.install()
        uv_log, pinned_log = self.run_step_1("claude")
        # Exactly the upstream behaviour: one uv lookup, no install attempt.
        self.assertEqual(["tool run --from graphifyy python -c import sys; print(sys.executable)"],
                         uv_log.read_text().splitlines())
        self.assertFalse(pinned_log.exists())

    def test_windows_step_1_checks_the_pinned_runtime_before_installing(self):
        self.install(system="Windows")
        text = self.installed("claude")
        lookup = "# Try to find the right Python (uv → pipx → active env)\n$GRAPHIFY_PYTHON = Find-GraphifyPython\n"
        block = PIN_BLOCK.search(text)
        self.assertIsNotNone(block)
        self.assertEqual(text.index(lookup) + len(lookup), block.start())
        self.assertLess(block.end(), text.index("if (-not $GRAPHIFY_PYTHON)"))
        literal = "'" + str(self.pinned).replace("'", "''") + "'"
        self.assertIn(f"$PinnedGraphifyPython = {literal}\n", block.group(0))
        self.assertIn("$GRAPHIFY_PYTHON = $PinnedGraphifyPython", block.group(0))

    def test_windows_literal_doubles_every_powershell_quote_character(self):
        # PowerShell ends a single-quoted string at ' and at the typographic quotes ‘ ’ ‚ ‛ alike.
        self.pinned = self.root / "O’Brien‘s ‚x‛ 'y'" / "python"
        self.install(system="Windows")
        literal = "'" + str(self.root / "O’’Brien‘‘s ‚‚x‛‛ ''y''" / "python") + "'"
        self.assertIn(f"$PinnedGraphifyPython = {literal}\n", PIN_BLOCK.search(self.installed("claude")).group(0))

    def test_runtime_path_with_control_or_line_break_characters_is_refused(self):
        for name in ("bad\npath", "bad\x7fpath", "bad\x85path", "bad\N{LINE SEPARATOR}path",
                     "bad\N{PARAGRAPH SEPARATOR}path"):
            self.pinned = self.root / name / "python"
            with self.subTest(name=name):
                with self.assertRaisesRegex(InstallError, "unsafe Graphify runtime path"):
                    self.install()
                self.assertFalse(any(home.exists() for home in self.homes.values()))

    def test_crlf_checkout_gets_the_block_with_crlf_line_endings(self):
        # Git for Windows checks files out with CRLF when core.autocrlf is true.
        for bundle, file in (("codex", "skill-codex.md"), ("windows", "skill-windows.md")):
            crlf = self.bodies[bundle].replace("\n", "\r\n")
            (self.source / "graphify" / file).write_bytes(crlf.encode("utf-8"))
        self.install(system="Windows")
        for agent, bundle in (("codex", "codex"), ("claude", "windows")):
            text = self.installed(agent)
            self.assertNotIn("\n", text.replace("\r\n", ""), f"{agent}: a line ends without CR")
            self.assertEqual(self.bodies[bundle], without_pin(text.replace("\r\n", "\n")))

    def test_upgrade_refuses_to_replace_a_skill_changed_during_install(self):
        skill = self.write_unpinned_install("claude")
        copytree = shutil.copytree

        def copy_then_edit(source, destination, *args, **kwargs):
            copied = copytree(source, destination, *args, **kwargs)
            if self.homes["claude"] in Path(destination).parents:
                (skill / "SKILL.md").write_text("edited meanwhile", encoding="utf-8")
            return copied

        with mock.patch.object(graphify_skills.shutil, "copytree", side_effect=copy_then_edit), \
                self.assertRaisesRegex(InstallError, "different content"):
            self.install()
        self.assertEqual("edited meanwhile", (skill / "SKILL.md").read_text())
        self.assertEqual(["graphify"], [item.name for item in skill.parent.iterdir()])

    def test_upgrade_keeps_the_previous_skill_when_it_cannot_be_put_back(self):
        skill = self.write_unpinned_install("claude")
        (skill / "SKILL.md.bak").write_text("previous user edits", encoding="utf-8")
        copy2 = shutil.copy2

        def copy_then_occupy(source, destination, *args, **kwargs):
            copied = copy2(source, destination, *args, **kwargs)
            if Path(destination).name == "SKILL.md.bak":
                (skill / "created meanwhile").mkdir(parents=True)  # another program takes the path
            return copied

        with mock.patch.object(graphify_skills.shutil, "copy2", side_effect=copy_then_occupy), \
                self.assertRaisesRegex(InstallError, "previous skill is kept at") as raised:
            self.install()
        kept = Path(str(raised.exception).rsplit("kept at ", 1)[1])
        self.assertEqual(self.bodies["claude"], (kept / "SKILL.md").read_text())
        self.assertEqual("previous user edits", (kept / "SKILL.md.bak").read_text())
        self.assertEqual(["created meanwhile"], [item.name for item in skill.iterdir()])

    def test_skill_without_exactly_one_interpreter_lookup_is_refused_before_install(self):
        body = self.source / "graphify" / "skill.md"
        for text, found in (("# no lookup here\n", "found 0"), (self.bodies["claude"] * 2, "found 2")):
            body.write_text(text, encoding="utf-8")
            with self.subTest(found=found), self.assertRaisesRegex(InstallError, found):
                self.install()
            self.assertFalse(any(home.exists() for home in self.homes.values()))

    def test_unmodified_install_from_before_pinning_is_updated_in_place(self):
        skills = {agent: self.write_unpinned_install(agent) for agent in ("codex", "claude")}
        (skills["codex"] / "SKILL.md.bak").write_text("previous user edits", encoding="utf-8")
        preview = self.install(apply=False)
        self.assertEqual(2, preview.count("[dry-run] update Graphify"))
        self.assertEqual(self.bodies["claude"], self.installed("claude"))
        output = self.install()
        for agent, skill in skills.items():
            self.assertIn(f"updated: {skill}", output)
            self.assertEqual(1, len(PIN_BLOCK.findall(self.installed(agent))))
            self.assertEqual(self.bodies[agent], without_pin(self.installed(agent)))
            self.assertEqual((skill / "references" / "extraction-spec.md").read_text(), agent)
        self.assertEqual("previous user edits", (skills["codex"] / "SKILL.md.bak").read_text())
        self.assertIn("already installed", self.install())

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
