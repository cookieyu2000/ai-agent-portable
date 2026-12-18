import contextlib
import hashlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import urlsplit
from urllib.request import url2pathname


REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY_ROOT / "scripts"))
import graphify_runtime
SPEC = importlib.util.spec_from_file_location("install_optional", REPOSITORY_ROOT / "scripts" / "install_optional.py")
installer = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(installer)


class OptionalInstallerTest(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name).resolve()
        self.source_root = self.root / "sources"
        self.runtime_root = self.root / "runtimes"
        self.codex_home = self.root / "codex"
        self.claude_home = self.root / "claude"
        self.manifest_path = self.root / "optional-sources.json"
        self.manifest = {
            "schema_version": 1,
            "packages": {
                "hallmark": {
                    "kind": "skill", "repository": "https://github.com/Nutlope/hallmark.git",
                    "commit": "a" * 40, "skill_path": "skills/hallmark", "skill_name": "hallmark",
                    "license_files": ["LICENSE"],
                },
                "codync": {
                    "kind": "runtime", "repository": "https://github.com/leepokai/Codync.git",
                    "commit": "b" * 40, "version": "2.43.1", "license": "Apache-2.0",
                    "license_files": ["LICENSE"],
                    "assets": {"linux-x86_64": {
                        "url": "https://github.com/leepokai/Codync/releases/download/v2.43.1/codync-host.tar.gz",
                        "sha256": "c" * 64, "executable": "codync-host",
                        "archive_member": "codync-host", "format": "tar.gz",
                    }},
                },
            },
        }
        self.platform = mock.patch.object(installer, "platform_key", return_value="linux-x86_64")
        self.platform.start()
        self.addCleanup(self.platform.stop)

    def arguments(self, *extra):
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        return installer.parse_arguments([
            "--manifest", str(self.manifest_path), "--source-root", str(self.source_root),
            "--runtime-root", str(self.runtime_root), "--codex-home", str(self.codex_home),
            "--claude-home", str(self.claude_home), *extra,
        ])

    def run_installer(self, *extra):
        arguments = self.arguments(*extra)
        with contextlib.redirect_stdout(io.StringIO()):
            installer.run(arguments)

    def git(self, directory, *arguments):
        return subprocess.run(["git", "-C", str(directory), *arguments], check=True, text=True, capture_output=True).stdout.strip()

    def source(self, name):
        package = self.manifest["packages"][name]
        origin = self.root / f"fixture-{name}"
        origin.mkdir()
        self.git(origin, "init")
        (origin / "LICENSE").write_text(f"License for {name}\n", encoding="utf-8")
        if name == "hallmark":
            skill = origin / "skills" / "hallmark"
            skill.mkdir(parents=True)
            (skill / "SKILL.md").write_text("---\nname: hallmark\ndescription: Test skill\n---\n", encoding="utf-8")
            (skill / "themes").mkdir()
            (skill / "themes" / "example.md").write_text("Theme fixture\n", encoding="utf-8")
        self.git(origin, "add", ".")
        self.git(origin, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        package["commit"] = self.git(origin, "rev-parse", "HEAD")
        self.source_root.mkdir(exist_ok=True)
        checkout = self.source_root / f"{name}-{package['commit']}"
        origin.rename(checkout)
        return checkout

    def archive(self, members=None):
        archive = self.root / "fixture.tar.gz"
        with tarfile.open(archive, "w:gz") as bundle:
            for name, content, kind in members or [("./codync-host", b"fixture executable", tarfile.REGTYPE)]:
                member = tarfile.TarInfo(name)
                member.type = kind
                member.size = len(content) if kind == tarfile.REGTYPE else 0
                member.linkname = "codync-host" if kind == tarfile.SYMTYPE else ""
                bundle.addfile(member, io.BytesIO(content) if member.isfile() else None)
        asset = self.manifest["packages"]["codync"]["assets"]["linux-x86_64"]
        asset["sha256"] = hashlib.sha256(archive.read_bytes()).hexdigest()
        return archive

    def download_fixture(self, archive):
        def copy(_url, destination):
            with destination.open("xb") as output:
                output.write(archive.read_bytes())
        return mock.patch.object(installer, "download", side_effect=copy)

    def graphify_source(self):
        """A pinned Graphify checkout with the three skill bodies, their references and licenses."""
        origin = self.root / "fixture-graphify"
        bash_lookup = 'PYTHON=""\nGRAPHIFY_BIN=$(which graphify 2>/dev/null)\n'
        lookups = {
            "skill.md": bash_lookup, "skill-codex.md": bash_lookup,
            "skill-windows.md": "# Try to find the right Python (uv → pipx → active env)\n$GRAPHIFY_PYTHON = Find-GraphifyPython\n",
        }
        for name, lookup in lookups.items():
            body = origin / "graphify" / name
            body.parent.mkdir(parents=True, exist_ok=True)
            body.write_bytes(f"```\n{lookup}```\n".encode("utf-8"))
        for bundle in ("claude", "codex", "windows"):
            references = origin / "graphify" / "skills" / bundle / "references"
            references.mkdir(parents=True)
            (references / "extraction-spec.md").write_text(bundle, encoding="utf-8")
        for name in ("LICENSE", "LICENSE-MIT", "NOTICE"):
            (origin / name).write_text(name, encoding="utf-8")
        self.git(origin, "init")
        self.git(origin, "add", ".")
        self.git(origin, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "fixture")
        self.manifest["packages"]["graphify"] = {
            "kind": "cli-and-skill", "repository": "https://github.com/Graphify-Labs/graphify.git",
            "commit": self.git(origin, "rev-parse", "HEAD"), "version": "1.0.0", "pip_minimum": "26.2",
            "license_files": ["LICENSE", "LICENSE-MIT", "NOTICE"],
        }
        return origin

    def fake_graphify_toolchain(self, commands, version="1.0.0"):
        """Stand in for Python, venv and pip; the git archive step stays real."""
        real_run = graphify_runtime._run

        def fake(command):
            commands.append(list(command))
            if command[0] == "git":
                return real_run(command)
            if command[1:4] == ["-I", "-B", "-c"]:
                return "3.12.14"
            if command[1:4] == ["-I", "-m", "venv"]:
                scripts = Path(command[4]) / "bin"
                scripts.mkdir(parents=True)
                (scripts.parent / "pyvenv.cfg").write_text("home = /usr/bin\n", encoding="utf-8")
                for name in ("python", "graphify"):
                    (scripts / name).write_text("#!/bin/sh\n", encoding="utf-8")
                    (scripts / name).chmod(0o755)
            elif command[-1].startswith("graphifyy @ "):
                record = (Path(command[0]).parents[1] / "lib" / "python3.12" / "site-packages"
                          / f"graphifyy-{version}.dist-info" / "direct_url.json")
                record.parent.mkdir(parents=True)
                digest = command[-1].rsplit("#sha256=", 1)[1]
                record.write_text(json.dumps({"archive_info": {"hashes": {"sha256": digest}}}), encoding="utf-8")
            elif command[-1] == "--version":
                return f"graphify {version}"
            return ""

        return mock.patch.object(graphify_runtime, "_run", side_effect=fake)

    def test_default_dry_run_has_no_network_writes_or_directories(self):
        arguments = self.arguments()
        before = sorted(path.relative_to(self.root) for path in self.root.rglob("*"))
        with mock.patch.object(installer, "download", side_effect=AssertionError("network")), \
             mock.patch.object(installer, "git", side_effect=AssertionError("git")), \
             mock.patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")), \
             mock.patch.object(Path, "write_text", side_effect=AssertionError("write")), \
             contextlib.redirect_stdout(io.StringIO()):
            installer.run(arguments)
        self.assertEqual(before, sorted(path.relative_to(self.root) for path in self.root.rglob("*")))

    def test_repository_destinations_are_refused_before_any_side_effect(self):
        portable = self.root / "portable"
        portable.mkdir()
        cases = [
            ("--source-root", portable, "--package", "hallmark"),
            ("--runtime-root", portable / "runtimes", "--package", "codync"),
            ("--codex-home", portable / "profile", "--package", "hallmark"),
            ("--claude-home", portable / "profile", "--target", "both", "--package", "hallmark"),
        ]
        for case in cases:
            for mode in ("--dry-run", "--apply"):
                with self.subTest(case=case, mode=mode):
                    arguments = self.arguments(*(str(value) for value in case), mode)
                    before = sorted(path.relative_to(self.root) for path in self.root.rglob("*"))
                    with mock.patch.object(installer, "REPOSITORY_ROOT", portable), \
                         mock.patch.object(installer, "download", side_effect=AssertionError("network")), \
                         mock.patch.object(installer, "git", side_effect=AssertionError("git")), \
                         mock.patch.object(Path, "mkdir", side_effect=AssertionError("mkdir")), \
                         self.assertRaisesRegex(installer.InstallError, "outside the portable repository"):
                        installer.run(arguments)
                    self.assertEqual(before, sorted(path.relative_to(self.root) for path in self.root.rglob("*")))

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink unavailable")
    def test_repository_destination_through_link_is_refused_before_source_fetch(self):
        portable = self.root / "portable"
        portable.mkdir()
        alias = self.root / "outside-alias"
        try:
            alias.symlink_to(portable, target_is_directory=True)
        except OSError:
            self.skipTest("symlink permission unavailable")
        arguments = self.arguments("--package", "codync", "--runtime-root", str(alias / "runtimes"), "--apply")
        with mock.patch.object(installer, "REPOSITORY_ROOT", portable), \
             mock.patch.object(installer, "git", side_effect=AssertionError("git")), \
             mock.patch.object(installer, "download", side_effect=AssertionError("network")), \
             self.assertRaisesRegex(installer.InstallError, "outside the portable repository"):
            installer.run(arguments)
        self.assertEqual([], list(portable.iterdir()))
        self.assertFalse(self.source_root.exists())

    def test_unused_agent_or_runtime_path_does_not_block_other_package(self):
        portable = self.root / "portable"
        portable.mkdir()
        with mock.patch.object(installer, "REPOSITORY_ROOT", portable):
            self.run_installer("--package", "codync", "--codex-home", str(portable), "--claude-home", str(portable))
            self.run_installer("--package", "hallmark", "--runtime-root", str(portable), "--claude-home", str(portable))

    def test_hallmark_both_copies_entire_skill_and_license_idempotently(self):
        source = self.source("hallmark")
        self.run_installer("--package", "hallmark", "--target", "both", "--apply")
        installed = self.codex_home / "skills" / "hallmark" / "SKILL.md"
        timestamp = installed.stat().st_mtime_ns
        self.run_installer("--package", "hallmark", "--target", "both", "--apply")
        self.assertEqual(timestamp, installed.stat().st_mtime_ns)
        for home in (self.codex_home, self.claude_home):
            self.assertEqual(installer.inventory(source / "skills" / "hallmark"), installer.inventory(home / "skills" / "hallmark"))
            self.assertEqual((source / "LICENSE").read_bytes(), (home / "licenses" / "hallmark" / self.manifest["packages"]["hallmark"]["commit"] / "LICENSE").read_bytes())
            self.assertFalse((home / "settings.json").exists())

    def test_second_target_conflict_does_not_install_first(self):
        self.source("hallmark")
        conflict = self.claude_home / "skills" / "hallmark"
        conflict.mkdir(parents=True)
        (conflict / "SKILL.md").write_text("user content", encoding="utf-8")
        with self.assertRaisesRegex(installer.InstallError, "refusing to overwrite"):
            self.run_installer("--package", "hallmark", "--target", "both", "--apply")
        self.assertFalse(self.codex_home.exists())
        self.assertEqual("user content", (conflict / "SKILL.md").read_text())

    @unittest.skipUnless(hasattr(os, "symlink"), "symlink unavailable")
    def test_existing_symlink_is_refused(self):
        source = self.source("hallmark")
        destination = self.codex_home / "skills" / "hallmark"
        destination.parent.mkdir(parents=True)
        try:
            destination.symlink_to(source / "skills" / "hallmark", target_is_directory=True)
        except OSError:
            self.skipTest("symlink permission unavailable")
        with self.assertRaisesRegex(installer.InstallError, "refusing symlink"):
            self.run_installer("--package", "hallmark", "--apply")

    def test_dirty_source_refused_even_for_untracked_files(self):
        source = self.source("hallmark")
        (source / "skills" / "hallmark" / "extra.txt").write_text("untracked", encoding="utf-8")
        with self.assertRaisesRegex(installer.InstallError, "dirty"):
            self.run_installer("--package", "hallmark", "--apply")
        self.assertFalse(self.codex_home.exists())

    def test_wrong_head_refused_without_modifying_source(self):
        source = self.source("hallmark")
        (source / "LICENSE").write_text("new license", encoding="utf-8")
        self.git(source, "add", ".")
        self.git(source, "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid", "commit", "-m", "new commit")
        current_head = self.git(source, "rev-parse", "HEAD")
        with self.assertRaisesRegex(installer.InstallError, "source pin mismatch"):
            self.run_installer("--package", "hallmark", "--apply")
        self.assertEqual(current_head, self.git(source, "rev-parse", "HEAD"))
        self.assertFalse(self.codex_home.exists())

    def test_sha_mismatch_does_not_install_runtime_or_skill(self):
        self.source("hallmark")
        self.source("codync")
        archive = self.archive()
        self.manifest["packages"]["codync"]["assets"]["linux-x86_64"]["sha256"] = "0" * 64
        with self.download_fixture(archive), self.assertRaisesRegex(installer.InstallError, "SHA256 mismatch"):
            self.run_installer("--apply")
        self.assertFalse(self.codex_home.exists())
        self.assertFalse((self.runtime_root / "codync").exists())
        self.assertEqual([], list(self.runtime_root.iterdir()))

    def test_runtime_installs_verified_binary_license_and_provenance_without_running(self):
        self.source("codync")
        archive = self.archive([
            ("./codync-host", b"fixture executable", tarfile.REGTYPE),
            ("unneeded.txt", b"ignored content", tarfile.REGTYPE),
        ])
        with self.download_fixture(archive):
            self.run_installer("--package", "codync", "--apply")
            executable = self.runtime_root / "codync" / "2.43.1" / "codync-host"
            timestamp = executable.stat().st_mtime_ns
            self.run_installer("--package", "codync", "--apply")
        self.assertEqual(timestamp, executable.stat().st_mtime_ns)
        self.assertEqual(b"fixture executable", executable.read_bytes())
        self.assertEqual({"codync-host", "LICENSE", "source.json"}, {p.name for p in executable.parent.iterdir()})
        provenance = json.loads((executable.parent / "source.json").read_text())
        self.assertEqual(self.manifest["packages"]["codync"]["commit"], provenance["commit"])
        self.assertEqual(installer.file_digest(executable), provenance["executable_sha256"])
        self.assertFalse(self.codex_home.exists())

    def test_runtime_modified_content_is_not_overwritten(self):
        self.source("codync")
        archive = self.archive()
        with self.download_fixture(archive):
            self.run_installer("--package", "codync", "--apply")
            executable = self.runtime_root / "codync" / "2.43.1" / "codync-host"
            executable.write_bytes(b"locally edited")
            with self.assertRaisesRegex(installer.InstallError, "refusing to overwrite"):
                self.run_installer("--package", "codync", "--apply")
        self.assertEqual(b"locally edited", executable.read_bytes())

    @unittest.skipIf(os.name == "nt", "POSIX executable permissions")
    def test_runtime_missing_execute_permission_is_refused(self):
        self.source("codync")
        archive = self.archive()
        with self.download_fixture(archive):
            self.run_installer("--package", "codync", "--apply")
            executable = self.runtime_root / "codync" / "2.43.1" / "codync-host"
            executable.chmod(0o644)
            with self.assertRaisesRegex(installer.InstallError, "owner execute bit missing"):
                self.run_installer("--package", "codync", "--apply")
        self.assertEqual(0o644, executable.stat().st_mode & 0o777)

    def test_tar_traversal_is_rejected(self):
        self.source("codync")
        archive = self.archive([
            ("codync-host", b"fixture", tarfile.REGTYPE),
            ("../../outside", b"escape", tarfile.REGTYPE),
        ])
        with self.download_fixture(archive), self.assertRaisesRegex(installer.InstallError, "unsafe manifest path"):
            self.run_installer("--package", "codync", "--apply")
        self.assertFalse((self.root / "outside").exists())
        self.assertFalse((self.runtime_root / "codync").exists())

    def test_tar_symlink_is_rejected(self):
        self.source("codync")
        archive = self.archive([("codync-host", b"", tarfile.SYMTYPE)])
        with self.download_fixture(archive), self.assertRaisesRegex(installer.InstallError, "unsafe archive member"):
            self.run_installer("--package", "codync", "--apply")
        self.assertFalse((self.runtime_root / "codync").exists())

    def test_unsupported_platform_stops_all_before_writing(self):
        with mock.patch.object(installer, "platform_key", return_value="windows-x86_64"):
            for mode in ("--dry-run", "--apply"):
                with self.subTest(mode=mode), self.assertRaisesRegex(installer.InstallError, "no pinned host asset.*WSL"):
                    self.run_installer(mode)
        self.assertFalse(self.source_root.exists())
        self.assertFalse(self.codex_home.exists())
        self.assertFalse(self.runtime_root.exists())

    def test_source_fetch_is_pinned_and_shallow(self):
        source = self.source("hallmark")
        fixture = self.root / "origin"
        source.rename(fixture)
        real_git = installer.git
        commands = []
        def local_git(*arguments):
            commands.append(arguments)
            args = list(arguments)
            if "fetch" in args:
                args[args.index("--") + 1] = str(fixture)
            return real_git(*args)
        with mock.patch.object(installer, "git", side_effect=local_git):
            self.run_installer("--package", "hallmark", "--apply")
        fetch = next(command for command in commands if "fetch" in command)
        self.assertEqual(("--depth", "1", "--"), fetch[3:6])
        self.assertEqual(self.manifest["packages"]["hallmark"]["commit"], fetch[-1])
        self.assertEqual(self.manifest["packages"]["hallmark"]["commit"], self.git(source, "rev-parse", "HEAD"))

    def test_graphify_builds_the_committed_tree_from_a_shallow_source(self):
        origin = self.source("hallmark")
        shallow = self.root / "shallow"
        subprocess.run(["git", "clone", "-q", "--depth=1", origin.as_uri(), str(shallow)], check=True)
        self.assertEqual("true", self.git(shallow, "rev-parse", "--is-shallow-repository"))
        commit = self.git(shallow, "rev-parse", "HEAD")
        (shallow / "untracked.txt").touch()
        run = graphify_runtime._run

        def inspect_install(command):
            if command[0] == "git":
                return run(command)
            self.assertIn("install", command)
            url = urlsplit(command[-1].removeprefix("graphifyy @ "))
            self.assertEqual("file", url.scheme)
            archive = Path(url2pathname(url.path))
            self.assertEqual("sha256=" + installer.file_digest(archive), url.fragment)
            with tarfile.open(archive) as bundle:
                self.assertIn("graphifyy-1.0.0/LICENSE", bundle.getnames())
                self.assertNotIn("graphifyy-1.0.0/untracked.txt", bundle.getnames())

        self.runtime_root.mkdir()
        with mock.patch.object(graphify_runtime, "_run", side_effect=inspect_install):
            graphify_runtime._install_package(shallow, self.runtime_root, Path(sys.executable), commit, "1.0.0")
        receipt = json.loads((self.runtime_root / "graphify-source.json").read_text())
        self.assertEqual(commit, receipt["commit"])

    def test_graphify_refuses_unrelated_existing_command_before_creating_venv(self):
        bindir = self.root / "bin"
        bindir.mkdir()
        command = bindir / ("graphify.exe" if os.name == "nt" else "graphify")
        command.write_bytes(b"user command")
        with self.assertRaisesRegex(ValueError, "refusing to overwrite"):
            graphify_runtime.ensure_runtime(
                None, "a" * 40, "1.0.0", self.runtime_root, bindir, sys.executable, True, pip_minimum="26.2")
        self.assertEqual(b"user command", command.read_bytes())
        self.assertFalse(self.runtime_root.exists())

    @unittest.skipIf(os.name == "nt", "the fake venv uses the POSIX layout")
    def test_graphify_raises_pip_to_the_minimum_before_installing_and_on_reuse(self):
        source = self.source("hallmark")
        commit = self.git(source, "rev-parse", "HEAD")
        bindir = self.root / "bin"
        interpreter = self.runtime_root / "graphify" / commit / "bin" / "python"
        floor = [str(interpreter), "-I", "-m", "pip", "--disable-pip-version-check", "--no-input",
                 "install", "pip>=26.2"]
        commands = []
        with self.fake_graphify_toolchain(commands), contextlib.redirect_stdout(io.StringIO()):
            graphify_runtime.ensure_runtime(
                source, commit, "1.0.0", self.runtime_root, bindir, "python3.12", True, pip_minimum="26.2")
        self.assertIn(floor, commands)
        venv = next(i for i, command in enumerate(commands) if command[1:4] == ["-I", "-m", "venv"])
        package = next(i for i, command in enumerate(commands) if command[-1].startswith("graphifyy @ "))
        self.assertLess(venv, commands.index(floor))
        self.assertLess(commands.index(floor), package)
        commands.clear()
        with self.fake_graphify_toolchain(commands), contextlib.redirect_stdout(io.StringIO()):
            graphify_runtime.ensure_runtime(
                source, commit, "1.0.0", self.runtime_root, bindir, "python3.12", True, pip_minimum="26.2")
        self.assertIn(floor, commands)
        self.assertFalse(any(command[1:4] == ["-I", "-m", "venv"] or command[-1].startswith("graphifyy @ ")
                             for command in commands))

    def test_graphify_preview_reports_the_pip_minimum_without_running_commands(self):
        output = io.StringIO()
        with mock.patch.object(graphify_runtime, "_run", side_effect=AssertionError("ran a command")), \
                contextlib.redirect_stdout(output):
            graphify_runtime.ensure_runtime(
                None, "a" * 40, "1.0.0", self.runtime_root, self.root / "bin", "python3.12", False, pip_minimum="26.2")
        self.assertIn(f"ensure pip>=26.2 in {self.runtime_root / 'graphify' / ('a' * 40)}", output.getvalue())
        self.assertIn("[dry-run] create venv with python3.12\n", output.getvalue())
        self.assertFalse(self.runtime_root.exists())

    @unittest.skipIf(os.name == "nt", "uses a POSIX shell stand-in for Python")
    def test_graphify_refuses_a_python_without_venv_support_before_creating_anything(self):
        # Debian and Ubuntu ship python3 without ensurepip unless python3-venv is installed.
        python = self.root / "python-without-ensurepip"
        python.write_text('#!/bin/sh\ncase "$*" in *ensurepip*) exit 1 ;; *) echo 3.12.3 ;; esac\n', encoding="utf-8")
        python.chmod(0o755)
        bindir = self.root / "bin"
        with self.assertRaisesRegex(ValueError, "venv and ensurepip.*--graphify-python"):
            graphify_runtime.ensure_runtime(
                None, "a" * 40, "1.0.0", self.runtime_root, bindir, str(python), True, pip_minimum="26.2")
        self.assertFalse(self.runtime_root.exists())
        self.assertFalse(bindir.exists())

    def test_graphify_refuses_a_malformed_pip_minimum(self):
        for value in ("", "latest", "26.2,<0", "26.2 ; rm -rf ~"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "pip minimum"):
                graphify_runtime.ensure_runtime(
                    None, "a" * 40, "1.0.0", self.runtime_root, self.root / "bin", "python3.12", False, pip_minimum=value)

    def test_graphify_manifest_requires_a_numeric_pip_minimum(self):
        graphify = {
            "kind": "cli-and-skill", "repository": "https://github.com/Graphify-Labs/graphify.git",
            "commit": "d" * 40, "version": "1.0.0", "license_files": ["LICENSE"],
        }
        for value in (None, "latest", "26.2,<0"):
            self.manifest["packages"]["graphify"] = graphify if value is None else dict(graphify, pip_minimum=value)
            self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
            with self.subTest(value=value), self.assertRaisesRegex(installer.InstallError, "pip_minimum"):
                installer.load_packages(self.manifest_path, "graphify")
        self.manifest["packages"]["graphify"] = dict(graphify, pip_minimum="26.2")
        self.manifest_path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertIn("graphify", installer.load_packages(self.manifest_path, "graphify"))

    def test_graphify_preview_pins_both_skills_to_the_runtime_interpreter(self):
        checkout = self.graphify_source()
        commit = self.manifest["packages"]["graphify"]["commit"]
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            installer.run(self.arguments(
                "--package", "graphify", "--target", "both", "--graphify-source", str(checkout),
                "--bin-dir", str(self.root / "bin")))
        runtime = self.runtime_root / "graphify" / commit
        interpreter = runtime / ("Scripts" if os.name == "nt" else "bin") / ("python.exe" if os.name == "nt" else "python")
        for home in (self.codex_home, self.claude_home):
            self.assertIn(f"skill pinned to {interpreter} -> {home / 'skills' / 'graphify'}", output.getvalue())
        self.assertIn(f"ensure pip>=26.2 in {runtime}", output.getvalue())
        for path in (self.codex_home, self.claude_home, self.runtime_root, self.root / "bin"):
            self.assertFalse(path.exists(), path)

    def test_repository_manifest_validates_all_published_platforms(self):
        manifest_path = REPOSITORY_ROOT / "manifests" / "optional-sources.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        published = {"hallmark", "codync", "graphify"}
        self.assertEqual(published, set(manifest["packages"]))
        for key, asset in manifest["packages"]["codync"]["assets"].items():
            with self.subTest(platform=key), mock.patch.object(installer, "platform_key", return_value=key):
                self.assertEqual(published, set(installer.load_packages(manifest_path, "all")))
                self.assertRegex(asset["sha256"], r"^[0-9a-f]{64}$")

    def test_old_python_reports_clear_requirement(self):
        output = io.StringIO()
        with mock.patch.object(installer.sys, "version_info", (3, 9)), contextlib.redirect_stderr(output):
            self.assertEqual(1, installer.main([]))
        self.assertIn("Python 3.10+ is required", output.getvalue())


if __name__ == "__main__":
    unittest.main()
