#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
errors=0

check_file() {
    if [[ -f "${BUNDLE_ROOT}/$1" ]]; then
        printf 'ok: %s\n' "$1"
    else
        printf 'missing: %s\n' "$1" >&2
        errors=$((errors + 1))
    fi
}

check_file README.md
check_file SKILLS.md
check_file .github/workflows/validate.yml
check_file list-skills.sh
check_file manifests/sources.tsv
check_file manifests/agent-skills.txt
check_file manifests/common-skills.txt
check_file manifests/nvidia-skills.txt
check_file manifests/nvidia-profiles/physical-ai.txt
check_file manifests/codex-plugins.txt
check_file manifests/claude-plugins.txt
check_file claude-marketplaces/portable-agent-skills/.claude-plugin/marketplace.json
check_file skills/karpathy-guidelines/SKILL.md
check_file skills/backend-api-contracts/SKILL.md
check_file scripts/bootstrap.sh
check_file scripts/codex_plugins.py
check_file scripts/skill_inventory.py
check_file tests/test_skill_inventory.py
check_file tests/test_codex_plugins.py
check_file install-nvidia.sh
check_file install-nvidia.ps1
check_file tests/test_nvidia_integration.sh
check_file tests/test_nvidia_powershell.ps1
check_file docs/nvidia-integration.md
check_file manifests/optional-sources.json
check_file scripts/install_optional.py
check_file scripts/graphify_runtime.py
check_file scripts/graphify_skills.py
check_file install-optional.sh
check_file install-optional.ps1
check_file tests/test_optional_installer.py
check_file tests/test_optional_powershell.ps1
check_file docs/optional-integrations.md
check_file docs/hallmark.md
check_file docs/codync.md
check_file .gitattributes

# Inspect the optional manifest without using this user's agent/source directories.
optional_preview_root="${TMPDIR:-/tmp}/ai-agent-portable-verify-$$"
for package in hallmark graphify; do
    if python3 -B "${BUNDLE_ROOT}/scripts/install_optional.py" \
        --package "${package}" --target both --dry-run \
        --source-root "${optional_preview_root}/sources" \
        --runtime-root "${optional_preview_root}/runtimes" \
        --bin-dir "${optional_preview_root}/bin" \
        --codex-home "${optional_preview_root}/codex" \
        --claude-home "${optional_preview_root}/claude" >/dev/null; then
        printf 'ok: optional %s manifest and preview\n' "${package}"
    else
        printf 'optional %s manifest or preview failed\n' "${package}" >&2
        errors=$((errors + 1))
    fi
done
if [[ -e "${optional_preview_root}" ]]; then
    printf 'optional dry-run unexpectedly wrote files: %s\n' "${optional_preview_root}" >&2
    errors=$((errors + 1))
fi

while IFS=$'\t' read -r name url commit destination; do
    [[ "${name}" == \#* || -z "${name}" ]] && continue
    [[ "${url}" == https://github.com/*.git ]] || {
        printf 'invalid source URL: %s\n' "${url}" >&2
        errors=$((errors + 1))
    }
    [[ "${commit}" =~ ^[0-9a-f]{40}$ ]] || {
        printf 'invalid commit for %s: %s\n' "${name}" "${commit}" >&2
        errors=$((errors + 1))
    }
    [[ -n "${destination}" ]] || {
        printf 'missing destination for %s\n' "${name}" >&2
        errors=$((errors + 1))
    }
done <"${BUNDLE_ROOT}/manifests/sources.tsv"

skill_count="$(grep -c '^[a-z]' "${BUNDLE_ROOT}/manifests/agent-skills.txt")"
if [[ "${skill_count}" -eq 24 ]]; then
    printf 'ok: agent skill inventory (%s)\n' "${skill_count}"
else
    printf 'unexpected agent skill count: %s\n' "${skill_count}" >&2
    errors=$((errors + 1))
fi

agent_skills_commit="$(
    awk -F '\t' '$1 == "agent-skills" { print $3 }' \
        "${BUNDLE_ROOT}/manifests/sources.tsv"
)"
agent_skills_version="${agent_skills_commit:0:12}"
if grep -F "\"version\": \"${agent_skills_version}\"" \
    "${BUNDLE_ROOT}/claude-marketplaces/portable-agent-skills/.claude-plugin/marketplace.json" \
    >/dev/null; then
    printf 'ok: portable Claude marketplace version (%s)\n' \
        "${agent_skills_version}"
else
    printf 'portable Claude marketplace version is not pinned to %s\n' \
        "${agent_skills_version}" >&2
    errors=$((errors + 1))
fi

if grep -F '"source": "./agent-skills"' \
    "${BUNDLE_ROOT}/claude-marketplaces/portable-agent-skills/.claude-plugin/marketplace.json" \
    >/dev/null; then
    printf 'ok: portable Claude marketplace uses local plugin source\n'
else
    printf 'portable Claude marketplace does not use its local checkout\n' >&2
    errors=$((errors + 1))
fi

common_skill_count="$(
    grep -c '^[a-z]' "${BUNDLE_ROOT}/manifests/common-skills.txt"
)"
if [[ "${common_skill_count}" -eq 28 ]]; then
    printf 'ok: common Codex/Claude baseline (%s)\n' "${common_skill_count}"
else
    printf 'unexpected common skill count: %s\n' "${common_skill_count}" >&2
    errors=$((errors + 1))
fi

nvidia_skill_count="$(grep -c '^[a-z]' "${BUNDLE_ROOT}/manifests/nvidia-skills.txt")"
nvidia_unique_count="$(grep '^[a-z]' "${BUNDLE_ROOT}/manifests/nvidia-skills.txt" | LC_ALL=C sort -u | wc -l | tr -d ' ')"
portable_skill_count="$(cat "${BUNDLE_ROOT}/manifests/common-skills.txt" "${BUNDLE_ROOT}/manifests/nvidia-skills.txt" | grep '^[a-z]' | LC_ALL=C sort -u | wc -l | tr -d ' ')"
if [[ "${nvidia_skill_count}" -eq 417 && "${nvidia_unique_count}" -eq 417 && "${portable_skill_count}" -eq 445 ]]; then
    printf 'ok: complete NVIDIA catalog (417); portable skills (445)\n'
else
    printf 'unexpected NVIDIA/unique/portable counts: %s/%s/%s\n' \
        "${nvidia_skill_count}" "${nvidia_unique_count}" "${portable_skill_count}" >&2
    errors=$((errors + 1))
fi

while IFS= read -r skill_name; do
    [[ -n "${skill_name}" ]] || continue
    if ! grep -Fx "${skill_name}" \
        "${BUNDLE_ROOT}/manifests/common-skills.txt" >/dev/null; then
        printf 'common baseline is missing agent skill: %s\n' "${skill_name}" >&2
        errors=$((errors + 1))
    fi
done <"${BUNDLE_ROOT}/manifests/agent-skills.txt"

for skill_name in karpathy-guidelines backend-api-contracts i-have-adhd hallmark; do
    if ! grep -Fx "${skill_name}" \
        "${BUNDLE_ROOT}/manifests/common-skills.txt" >/dev/null; then
        printf 'common baseline is missing portable skill: %s\n' \
            "${skill_name}" >&2
        errors=$((errors + 1))
    fi
done

if rg -n -i \
    '(api[_-]?key|access[_-]?token|refresh[_-]?token|password|private[_-]?key)[[:space:]]*[:=][[:space:]]*[^<${]' \
    "${BUNDLE_ROOT}" \
    --glob '!verify.sh' \
    --glob '!.git/**'; then
    printf 'possible secret assignment found\n' >&2
    errors=$((errors + 1))
else
    printf 'ok: no obvious secret assignments\n'
fi

if [[ "${errors}" -ne 0 ]]; then
    printf 'verification failed: %s issue(s)\n' "${errors}" >&2
    exit 1
fi

printf 'verification passed\n'
