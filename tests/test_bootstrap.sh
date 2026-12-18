#!/usr/bin/env bash
set -euo pipefail

BUNDLE_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEST_ROOT="$(mktemp -d)"
trap 'rm -rf "${TEST_ROOT}"' EXIT

mkdir -p "${TEST_ROOT}/bin"
cat >"${TEST_ROOT}/bin/codex" <<'EOF'
#!/usr/bin/env bash
case "$*" in
    'plugin list --available --json')
        printf '%s\n' '{"installed":[],"available":[{"pluginId":"github@openai-curated","installed":false},{"pluginId":"hugging-face@openai-curated","installed":false}]}' ;;
    'plugin marketplace list --json')
        printf '%s\n' '{"marketplaces":[{"name":"openai-curated"}]}' ;;
    *) printf 'unexpected fake Codex invocation: %s\n' "$*" >&2; exit 1 ;;
esac
EOF
printf '#!/usr/bin/env bash\nexit 0\n' >"${TEST_ROOT}/bin/claude"
chmod +x "${TEST_ROOT}/bin/codex" "${TEST_ROOT}/bin/claude"

bash -n \
    "${BUNDLE_ROOT}/install-all.sh" \
    "${BUNDLE_ROOT}/install-codex.sh" \
    "${BUNDLE_ROOT}/install-claude.sh" \
    "${BUNDLE_ROOT}/install-optional.sh" \
    "${BUNDLE_ROOT}/list-skills.sh" \
    "${BUNDLE_ROOT}/scripts/bootstrap.sh" \
    "${BUNDLE_ROOT}/verify.sh"

codex_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-codex.sh" --dry-run
)"
grep -Fq '[dry-run]' <<<"${codex_output}"
grep -Fq 'github@openai-curated' <<<"${codex_output}"
grep -Fq 'i-have-adhd@i-have-adhd' <<<"${codex_output}"
grep -Fq '.codex/skills/backend-api-contracts' <<<"${codex_output}"
grep -Fq 'complete: NVIDIA 417-skill catalog for codex (dry-run)' <<<"${codex_output}"
grep -Fq '.codex/skills/hallmark' <<<"${codex_output}"
grep -Fq 'complete: optional hallmark (dry-run)' <<<"${codex_output}"
grep -Fq '.codex/skills/graphify' <<<"${codex_output}"
grep -Fq 'complete: optional graphify (dry-run)' <<<"${codex_output}"
# Graphify runs first: an unusable Python stops the bootstrap before anything else changes.
awk '
    /complete: optional graphify/ { graphify = NR }
    /complete: optional hallmark/ { if (!graphify) exit 1; found = 1 }
    END { if (!found) exit 1 }
' <<<"${codex_output}"
awk '
    /complete: NVIDIA/ { nvidia = NR }
    /plugin add github@/ { if (!nvidia || NR <= nvidia) exit 1; found = 1 }
    END { if (!found) exit 1 }
' <<<"${codex_output}"

claude_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-claude.sh" --dry-run
)"
grep -Fq '[dry-run]' <<<"${claude_output}"
grep -Fq 'agent-skills@portable-agent-skills' <<<"${claude_output}"
grep -Fq \
    "${TEST_ROOT}/sources/claude-marketplaces/portable-agent-skills" \
    <<<"${claude_output}"
grep -Fq 'i-have-adhd@i-have-adhd' <<<"${claude_output}"
grep -Fq '.claude/skills/karpathy-guidelines' <<<"${claude_output}"
grep -Fq '.claude/skills/backend-api-contracts' <<<"${claude_output}"
grep -Fq 'complete: NVIDIA 417-skill catalog for claude (dry-run)' <<<"${claude_output}"
grep -Fq '.claude/skills/hallmark' <<<"${claude_output}"
grep -Fq 'complete: optional hallmark (dry-run)' <<<"${claude_output}"
grep -Fq '.claude/skills/graphify' <<<"${claude_output}"
grep -Fq 'complete: optional graphify (dry-run)' <<<"${claude_output}"
if grep -Fq -- '--scope' <<<"${claude_output}"; then
    printf 'Claude dry-run uses unsupported --scope compatibility flag\n' >&2
    exit 1
fi

all_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-all.sh" --dry-run
)"
grep -Fq 'complete: codex bootstrap (dry-run)' <<<"${all_output}"
grep -Fq 'complete: claude bootstrap (dry-run)' <<<"${all_output}"
[[ "$(grep -c 'complete: NVIDIA 417-skill catalog' <<<"${all_output}")" -eq 2 ]]
[[ "$(grep -c 'complete: optional hallmark (dry-run)' <<<"${all_output}")" -eq 2 ]]
[[ "$(grep -c 'complete: optional graphify (dry-run)' <<<"${all_output}")" -eq 2 ]]

profile_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-all.sh" --nvidia-profile physical-ai --dry-run
)"
[[ "$(grep -c 'complete: NVIDIA 183-skill profile physical-ai' <<<"${profile_output}")" -eq 2 ]]
if grep -Fq 'complete: NVIDIA 417-skill catalog' <<<"${profile_output}"; then
    printf 'profile run still planned the complete NVIDIA catalog\n' >&2
    exit 1
fi
# The profile narrows NVIDIA skills only; Graphify stays in the full install.
[[ "$(grep -c 'complete: optional graphify (dry-run)' <<<"${profile_output}")" -eq 2 ]]

without_graphify_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-all.sh" --nvidia-profile physical-ai --without-graphify --dry-run
)"
[[ "$(grep -c 'complete: claude bootstrap (dry-run)' <<<"${without_graphify_output}")" -eq 1 ]]
[[ "$(grep -c 'complete: optional hallmark (dry-run)' <<<"${without_graphify_output}")" -eq 2 ]]
if grep -Fiq 'graphify' <<<"${without_graphify_output}"; then
    printf '%s\n' '--without-graphify still planned Graphify' >&2
    exit 1
fi

python_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-claude.sh" --graphify-python 'python3.13 test' --dry-run
)"
grep -Fq '[dry-run] create venv with python3.13 test' <<<"${python_output}"
for invalid in '' '--apply' 'missing'; do
    arguments=(--graphify-python "${invalid}")
    [[ "${invalid}" != missing ]] || arguments=(--graphify-python)
    if env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
        HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
        PATH="${TEST_ROOT}/bin:${PATH}" \
        "${BUNDLE_ROOT}/install-claude.sh" "${arguments[@]}" --dry-run >/dev/null 2>&1; then
        printf 'accepted an invalid --graphify-python value: %s\n' "${invalid}" >&2
        exit 1
    fi
done

for output in "${codex_output}" "${claude_output}" "${all_output}"; do
    if grep -Fiq 'codync' <<<"${output}"; then
        printf 'default bootstrap unexpectedly includes Codync\n' >&2
        exit 1
    fi
done

baseline_output="$(
    env -u CODEX_HOME -u CLAUDE_CONFIG_DIR \
    HOME="${TEST_ROOT}/home" AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-codex.sh" --without-nvidia
)"
grep -Fq 'complete: codex bootstrap (dry-run)' <<<"${baseline_output}"
grep -Fq '.codex/skills/hallmark' <<<"${baseline_output}"
grep -Fq 'complete: optional graphify (dry-run)' <<<"${baseline_output}"
if grep -Fq 'NVIDIA' <<<"${baseline_output}"; then
    printf '%s\n' '--without-nvidia did not keep the original baseline' >&2
    exit 1
fi

custom_output="$(
    HOME="${TEST_ROOT}/home with spaces" \
    CODEX_HOME="${TEST_ROOT}/custom codex" \
    CLAUDE_CONFIG_DIR="${TEST_ROOT}/custom claude" \
    AI_AGENT_SOURCE_ROOT="${TEST_ROOT}/custom sources" \
    PATH="${TEST_ROOT}/bin:${PATH}" \
    "${BUNDLE_ROOT}/install-all.sh" --dry-run
)"
grep -Fq "${TEST_ROOT}/custom codex/skills/hallmark" <<<"${custom_output}"
grep -Fq "${TEST_ROOT}/custom claude/skills/hallmark" <<<"${custom_output}"
grep -Fq "${TEST_ROOT}/custom sources/hallmark-" <<<"${custom_output}"
grep -Fq "${TEST_ROOT}/custom codex/skills/graphify" <<<"${custom_output}"
grep -Fq "${TEST_ROOT}/custom claude/skills/graphify" <<<"${custom_output}"
for directory in 'home with spaces' 'custom codex' 'custom claude' 'custom sources'; do
    [[ ! -e "${TEST_ROOT}/${directory}" ]] || {
        printf 'dry-run created custom environment files\n' >&2
        exit 1
    }
done

if [[ -e "${TEST_ROOT}/home" || -e "${TEST_ROOT}/sources" ]]; then
    printf 'dry-run created external files\n' >&2
    exit 1
fi

printf 'bootstrap tests passed\n'
