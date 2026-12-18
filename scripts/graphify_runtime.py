"""Install Graphify from a pinned local Git revision into a private Python environment."""

from __future__ import annotations

import filecmp
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from install_optional import PIP_MINIMUM_PATTERN, check_path, file_digest


def _check_command(command: Path, launcher: Path) -> bool:
    if not os.path.lexists(command):
        return False
    if os.name == "nt":
        if not command.is_symlink() and command.is_file() and launcher.is_file():
            if filecmp.cmp(command, launcher, shallow=False):
                return True
    elif command.is_symlink():
        target = os.path.abspath(command.parent / command.readlink())
        if target == str(launcher) and launcher.is_file():
            return True
    raise ValueError(f"different command exists; refusing to overwrite: {command}")


def _verify_runtime(runtime: Path, launcher: Path, commit: str, version: str) -> None:
    if not (runtime / "pyvenv.cfg").is_file() or not launcher.is_file() or not os.access(launcher, os.X_OK):
        raise ValueError(f"incomplete Graphify environment; refusing to modify: {runtime}")
    lib = "Lib" if os.name == "nt" else "lib/python*"
    records = list(runtime.glob(f"{lib}/site-packages/graphifyy-{version}.dist-info/direct_url.json"))
    if len(records) == 1:
        provenance = json.loads(records[0].read_text(encoding="utf-8"))
        vcs = provenance.get("vcs_info", {})
        if vcs.get("vcs") == "git" and vcs.get("commit_id") == commit:
            return
        receipt = runtime / "graphify-source.json"
        digest = provenance.get("archive_info", {}).get("hashes", {}).get("sha256", "")
        if receipt.is_file() and re.fullmatch(r"[a-f0-9]{64}", digest):
            if json.loads(receipt.read_text(encoding="utf-8")) == {"commit": commit, "sha256": digest}:
                return
    raise ValueError(f"Graphify {version} at {commit} is not installed in {runtime}")


def _run(arguments: list[str]) -> str:
    result = subprocess.run(arguments, check=False, text=True, stdout=subprocess.PIPE)
    if result.returncode:
        raise ValueError(f"command failed ({result.returncode}): {arguments[0]}")
    return result.stdout.strip()


def _check_python(python: str) -> None:
    version = _run([python, "-I", "-B", "-c", "import sys; print('.'.join(map(str, sys.version_info[:3])))"])
    if not (3, 11, 5) <= tuple(map(int, version.split("."))) < (3, 15):
        raise ValueError(f"Graphify requires Python >=3.11.5,<3.15, found {version} at {python}; use --graphify-python")
    try:
        # Debian and Ubuntu split ensurepip into python3-venv; without it venv cannot install pip.
        _run([python, "-I", "-B", "-c", "import importlib.util as u, sys; "
              "sys.exit(not all(u.find_spec(m) for m in ('venv', 'ensurepip')))"])
    except ValueError:
        raise ValueError(f"Graphify needs Python with venv and ensurepip, missing at {python}; "
                         "use --graphify-python or install the venv package") from None


def _install_package(source: Path, runtime: Path, interpreter: Path, commit: str, version: str) -> None:
    # A portable checkout is shallow. Install the committed tree directly so pip
    # never needs to clone or fetch from a shallow remote.
    with tempfile.TemporaryDirectory() as temporary:
        archive = Path(temporary) / f"graphifyy-{version}.tar.gz"
        _run(["git", "-C", str(source), "archive", "--format=tar.gz",
              f"--prefix=graphifyy-{version}/", "-o", str(archive), commit])
        digest = file_digest(archive)
        requirement = f"graphifyy @ {archive.as_uri()}#sha256={digest}"
        _run([str(interpreter), "-I", "-m", "pip", "--disable-pip-version-check",
              "--no-input", "install", requirement])
        (runtime / "graphify-source.json").write_text(
            json.dumps({"commit": commit, "sha256": digest}) + "\n", encoding="utf-8")


def _ensure_pip(interpreter: Path, minimum: str) -> None:
    # This pip resolves Graphify's dependencies from PyPI, so it must carry the
    # fixes for known pip advisories. A pip that already meets the minimum is kept.
    _run([str(interpreter), "-I", "-m", "pip", "--disable-pip-version-check",
          "--no-input", "install", f"pip>={minimum}"])


def _publish(command: Path, launcher: Path) -> None:
    command.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "nt":
        # pip's native launcher embeds the absolute venv interpreter path. Copying
        # it also works when the user's commands and runtimes are on separate drives.
        with tempfile.TemporaryDirectory(dir=command.parent) as staging:
            candidate = Path(staging) / command.name
            shutil.copy2(launcher, candidate)
            candidate.rename(command)  # Windows refuses to replace an existing file.
    else:
        command.symlink_to(launcher)


def interpreter_path(runtime_root: Path, commit: str) -> Path:
    """The pinned runtime's interpreter; the installed skills run Graphify through it."""
    runtime = runtime_root.absolute() / "graphify" / commit
    return runtime / "Scripts" / "python.exe" if os.name == "nt" else runtime / "bin" / "python"


def ensure_runtime(source: Path | None, commit: str, version: str, runtime_root: Path,
                   bin_dir: Path, python: str, apply: bool, *, pip_minimum: str) -> None:
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", version):
        raise ValueError("invalid Graphify source pin or version")
    if not isinstance(pip_minimum, str) or not re.fullmatch(PIP_MINIMUM_PATTERN, pip_minimum):
        raise ValueError(f"invalid pip minimum for Graphify: {pip_minimum!r}")
    runtime = runtime_root.absolute() / "graphify" / commit
    scripts = runtime / ("Scripts" if os.name == "nt" else "bin")
    launcher = scripts / ("graphify.exe" if os.name == "nt" else "graphify")
    interpreter = interpreter_path(runtime_root, commit)
    command = bin_dir.absolute() / launcher.name
    check_path(runtime)
    check_path(command.parent)
    if command.parent.exists() and not command.parent.is_dir():
        raise ValueError(f"expected a directory for the Graphify command: {command.parent}")
    published = _check_command(command, launcher)
    existing = runtime.exists()
    if existing:
        _verify_runtime(runtime, launcher, commit, version)
    if not apply:
        print(f"[dry-run] {'reuse' if existing else 'install'} Graphify {version} at {commit} -> {runtime}")
        if not existing:
            print(f"[dry-run] create venv with {python}")
        print(f"[dry-run] ensure pip>={pip_minimum} in {runtime}")
        print(f"[dry-run] {'reuse' if published else 'publish'} command -> {command}")
        return

    _check_python(str(interpreter) if existing else python)
    if not existing:
        if source is None or not source.is_dir():
            raise ValueError("a pinned local Graphify checkout is required")
        runtime.parent.mkdir(parents=True, exist_ok=True)
        runtime.mkdir()  # Reserve the final path exclusively. venv launchers embed this path.
    try:
        if not existing:
            _run([python, "-I", "-m", "venv", str(runtime)])
        _ensure_pip(interpreter, pip_minimum)
        if not existing:
            _install_package(source, runtime, interpreter, commit, version)
            _verify_runtime(runtime, launcher, commit, version)
        if _run([str(launcher), "--version"]) != f"graphify {version}":
            raise ValueError(f"unexpected Graphify CLI version: {launcher}")
        if not published:
            try:
                _publish(command, launcher)
            except FileExistsError:
                # Another install can finish publishing the same command first.
                if not _check_command(command, launcher):
                    raise
    except BaseException:
        if not existing:
            shutil.rmtree(runtime)
        raise
    print(f"ok: Graphify {version} at {commit} -> {command}")
