"""Install Graphify's platform-specific skills from a verified source checkout."""

from __future__ import annotations

import hashlib
import platform
import shutil
import tempfile
from pathlib import Path

from install_optional import (
    InstallError, check_destination, check_outside_repository, check_path,
    file_digest, install_copy, inventory,
)


def _expected_skill(body: Path, references: Path, version: str) -> dict[str, str]:
    check_path(body)
    if not body.is_file():
        raise InstallError(f"missing Graphify skill: {body}")
    contents = inventory(references)
    if contents["."] != "directory" or not (references / "extraction-spec.md").is_file():
        raise InstallError(f"missing Graphify extraction reference: {references}")
    expected = {
        ".": "directory",
        "SKILL.md": file_digest(body),
        ".graphify_version": hashlib.sha256(version.encode("utf-8")).hexdigest(),
        "references": "directory",
    }
    expected.update({f"references/{key}": value for key, value in contents.items() if key != "."})
    return expected


def _check_skill(destination: Path, expected: dict[str, str] | None) -> bool:
    check_path(destination)
    if not destination.exists():
        return False
    if expected is None:
        raise InstallError(f"cannot compare existing destination without pinned source: {destination}")
    contents = inventory(destination)
    # Upstream preserves the user's previous skill body under this name.
    if (destination / "SKILL.md.bak").is_file():
        contents.pop("SKILL.md.bak")
    if contents != expected:
        raise InstallError(f"different content exists; refusing to overwrite: {destination}")
    return True


def ensure_skills(source: Path | None, package: dict, homes: dict[str, Path], apply: bool) -> None:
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
        body = source / "graphify" / filename if source else None
        references = source / "graphify" / "skills" / bundle / "references" if source else None
        expected = _expected_skill(body, references, version) if source else None
        _check_skill(destination, expected)
        skills[destination] = (body, references, expected)
        if not apply:
            print(f"[dry-run] install Graphify {version} {bundle} skill with references -> {destination}")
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
    for destination, (body, references, expected) in skills.items():
        if _check_skill(destination, expected):
            print(f"ok: already installed {destination}")
            continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".graphify-", dir=destination.parent) as staging:
            staged = Path(staging) / "skill"
            staged.mkdir()
            shutil.copy2(body, staged / "SKILL.md")
            shutil.copytree(references, staged / "references")
            (staged / ".graphify_version").write_bytes(version.encode("utf-8"))
            try:
                staged.rename(destination)
            except OSError:
                # A simultaneous install may have published the complete skill first.
                if not _check_skill(destination, expected):
                    raise
        print(f"installed: {destination}")
