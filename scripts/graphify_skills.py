"""Install Graphify's platform-specific skills from a verified source checkout."""

from __future__ import annotations

import hashlib
import platform
import shlex
import shutil
import tempfile
import unicodedata
from pathlib import Path

from install_optional import (
    InstallError, check_destination, check_outside_repository, check_path,
    install_copy, inventory,
)

# Step 1 of every upstream skill looks for a Python that can import graphify. It
# asks `uv tool run --from graphifyy` first, which resolves the newest PyPI
# release, and installs one when nothing is found. The installer adds a single
# marked block right after these lines, so the skill runs the pinned runtime and
# only falls back to the upstream lookup when that runtime is gone.
_LOOKUPS = {
    "bash": 'PYTHON=""\nGRAPHIFY_BIN=$(which graphify 2>/dev/null)\n',
    "powershell": "# Try to find the right Python (uv → pipx → active env)\n$GRAPHIFY_PYTHON = Find-GraphifyPython\n",
}
_BEGIN = "# >>> ai-agent-portable: pinned Graphify runtime >>>\n"
_END = "# <<< ai-agent-portable <<<\n"
# PowerShell ends a single-quoted string at any of these (CharTraits.IsSingleQuote);
# doubling one keeps it literal.
_POWERSHELL_QUOTES = frozenset(
    "'\N{LEFT SINGLE QUOTATION MARK}\N{RIGHT SINGLE QUOTATION MARK}"
    "\N{SINGLE LOW-9 QUOTATION MARK}\N{SINGLE HIGH-REVERSED-9 QUOTATION MARK}")


def _pin_block(shell: str, interpreter: Path, version: str, commit: str) -> str:
    path = str(interpreter)
    # Control characters and Unicode line or paragraph separators would split the
    # path across lines of the skill an agent copies into a shell.
    if any(unicodedata.category(character) in ("Cc", "Zl", "Zp") for character in path):
        raise InstallError(f"unsafe Graphify runtime path: {path!r}")
    notice = (
        "# Added by ai-agent-portable install-optional; not part of upstream Graphify.\n"
        f"# Use the verified Graphify {version} runtime (commit {commit}) before any other Python.\n"
    )
    if shell == "powershell":
        literal = "'" + "".join(c * 2 if c in _POWERSHELL_QUOTES else c for c in path) + "'"
        code = (
            f"$PinnedGraphifyPython = {literal}\n"
            "if (Test-Path -LiteralPath $PinnedGraphifyPython -PathType Leaf) {\n"
            '    & $PinnedGraphifyPython -c "import graphify" 2>$null\n'
            "    if ($LASTEXITCODE -eq 0) { $GRAPHIFY_PYTHON = $PinnedGraphifyPython }\n"
            "}\n"
        )
    else:
        code = (
            f"_PINNED_PY={shlex.quote(interpreter.as_posix())}\n"
            'if [ -x "$_PINNED_PY" ] && "$_PINNED_PY" -c "import graphify" 2>/dev/null; then\n'
            '    PYTHON="$_PINNED_PY"\n'
            "fi\n"
        )
    return _BEGIN + notice + code + _END


def render_skill(text: str, bundle: str, interpreter: Path, version: str, commit: str) -> str:
    """Return the upstream skill with the pinned-runtime block after its interpreter lookup."""
    shell = "powershell" if bundle == "windows" else "bash"
    # A checkout made with core.autocrlf=true has CRLF lines; the block follows the file.
    lookups = {newline: _LOOKUPS[shell].replace("\n", newline) for newline in ("\n", "\r\n")}
    found = sum(text.count(lookup) for lookup in lookups.values())
    if found != 1:
        raise InstallError(
            f"cannot pin the Graphify {bundle} skill: expected its Step 1 interpreter lookup once, found {found}")
    newline, lookup = next((newline, lookup) for newline, lookup in lookups.items() if lookup in text)
    block = _pin_block(shell, interpreter, version, commit).replace("\n", newline)
    return text.replace(lookup, lookup + block, 1)


def _expected_skill(skill: bytes, references: Path, version: str) -> dict[str, str]:
    contents = inventory(references)
    if contents["."] != "directory" or not (references / "extraction-spec.md").is_file():
        raise InstallError(f"missing Graphify extraction reference: {references}")
    expected = {
        ".": "directory",
        "SKILL.md": hashlib.sha256(skill).hexdigest(),
        ".graphify_version": hashlib.sha256(version.encode("utf-8")).hexdigest(),
        "references": "directory",
    }
    expected.update({f"references/{key}": value for key, value in contents.items() if key != "."})
    return expected


def _skill_state(destination: Path, expected: dict[str, str] | None,
                 unpinned: dict[str, str] | None) -> str:
    """Return absent, current, or unpinned (an untouched install from before pinning)."""
    check_path(destination)
    if not destination.exists():
        return "absent"
    if expected is None:
        raise InstallError(f"cannot compare existing destination without pinned source: {destination}")
    contents = _installed_contents(destination)
    if contents == expected:
        return "current"
    if contents == unpinned:
        return "unpinned"
    raise InstallError(f"different content exists; refusing to overwrite: {destination}")


def _installed_contents(destination: Path) -> dict[str, str]:
    contents = inventory(destination)
    # Upstream preserves the user's previous skill body under this name.
    if (destination / "SKILL.md.bak").is_file():
        contents.pop("SKILL.md.bak")
    return contents


def _replace_unpinned(destination: Path, staged: Path, unpinned: dict[str, str]) -> None:
    """Swap an untouched pre-pinning install for the staged skill, keeping SKILL.md.bak.

    The old skill is moved aside and compared again there, so an edit made after
    the first check is put back rather than replaced.
    """
    holding = Path(tempfile.mkdtemp(prefix=".graphify-previous-", dir=destination.parent))
    previous = holding / "skill"
    try:
        destination.rename(previous)
    except BaseException:
        holding.rmdir()
        raise
    try:
        if _installed_contents(previous) != unpinned:
            raise InstallError(f"different content exists; refusing to overwrite: {destination}")
        backup = previous / "SKILL.md.bak"
        if backup.is_file():
            shutil.copy2(backup, staged / "SKILL.md.bak")
        staged.rename(destination)
    except BaseException as error:
        try:
            previous.rename(destination)
        except OSError:
            raise InstallError(
                f"could not restore {destination}; the previous skill is kept at {previous}") from error
        holding.rmdir()
        raise
    shutil.rmtree(holding)


def ensure_skills(source: Path | None, package: dict, homes: dict[str, Path], apply: bool,
                  *, pinned_python: Path) -> None:
    """Preflight every selected profile and license before publishing any skill."""
    if source is None and apply:
        raise InstallError("installing Graphify skills requires a verified source checkout")
    version = package["version"]
    skills = {}
    licenses = []
    for agent, home in homes.items():
        bundle = "windows" if agent == "claude" and platform.system() == "Windows" else agent
        filename = {"claude": "skill.md", "windows": "skill-windows.md", "codex": "skill-codex.md"}[bundle]
        destination = home / "skills" / "graphify"
        check_outside_repository(destination)
        if destination in skills:
            raise InstallError(f"Claude and Codex require separate Graphify skill directories: {destination}")
        skill = references = expected = unpinned = None
        if source:
            body = source / "graphify" / filename
            references = source / "graphify" / "skills" / bundle / "references"
            check_path(body)
            if not body.is_file():
                raise InstallError(f"missing Graphify skill: {body}")
            upstream = body.read_bytes()
            rendered = render_skill(upstream.decode("utf-8"), bundle, pinned_python, version, package["commit"])
            skill = rendered.encode("utf-8")
            expected = _expected_skill(skill, references, version)
            unpinned = _expected_skill(upstream, references, version)
        state = _skill_state(destination, expected, unpinned)
        skills[destination] = (skill, references, expected, unpinned)
        if not apply:
            action = {"absent": "install", "current": "keep", "unpinned": "update"}[state]
            print(f"[dry-run] {action} Graphify {version} {bundle} skill pinned to {pinned_python} -> {destination}")
        for name in package["license_files"]:
            license_path = home / "licenses" / "graphify" / package["commit"] / name
            check_outside_repository(license_path)
            origin = source / name if source else None
            if origin is not None:
                check_path(origin)
                if not origin.is_file():
                    raise InstallError(f"missing Graphify license or notice: {origin}")
            check_destination(origin, license_path)
            licenses.append((origin, license_path))
            if not apply:
                print(f"[dry-run] copy {name} -> {license_path}")
    if not apply:
        return

    for origin, destination in licenses:
        install_copy(origin, destination)
    for destination, (skill, references, expected, unpinned) in skills.items():
        state = _skill_state(destination, expected, unpinned)
        if state == "current":
            print(f"ok: already installed {destination}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".graphify-", dir=destination.parent) as staging:
            staged = Path(staging) / "skill"
            staged.mkdir()
            (staged / "SKILL.md").write_bytes(skill)
            shutil.copytree(references, staged / "references")
            (staged / ".graphify_version").write_bytes(version.encode("utf-8"))
            if state == "unpinned":
                _replace_unpinned(destination, staged, unpinned)
                print(f"updated: {destination}")
                continue
            try:
                staged.rename(destination)
            except OSError:
                # A simultaneous install may have published the complete skill first.
                if _skill_state(destination, expected, None) != "current":
                    raise
        print(f"installed: {destination}")
