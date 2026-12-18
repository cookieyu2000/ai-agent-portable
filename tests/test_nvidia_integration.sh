#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
TEMP="$(mktemp -d)"
trap 'rm -rf -- "${TEMP}"' EXIT

fail() { printf '%s\n' "$*" >&2; exit 1; }
expect_failure() {
    local expected="$1" output
    shift
    if output="$("$@" 2>&1)"; then
        fail "command unexpectedly succeeded: $*"
    fi
    grep -Fq -- "${expected}" <<<"${output}" || fail "expected ${expected}; got ${output}"
}

bash -n "${ROOT}/install-nvidia.sh" "${ROOT}/scripts/bootstrap.sh"
mapfile -t skills < <(grep -E '^[a-z0-9][a-z0-9-]*$' "${ROOT}/manifests/nvidia-skills.txt")
[[ "${#skills[@]}" -eq 417 ]] || fail "unexpected NVIDIA skill count: ${#skills[@]}"
first="${skills[0]}"
last="${skills[${#skills[@]}-1]}"
commit="$(awk -F '\t' '$1 == "nvidia-skills" { print $3 }' "${ROOT}/manifests/sources.tsv")"

mkdir -p "${TEMP}/bin" "${TEMP}/bundle/scripts"
cp "${ROOT}/install-nvidia.sh" "${ROOT}/install-optional.sh" "${TEMP}/bundle/"
cp "${ROOT}/scripts/bootstrap.sh" "${TEMP}/bundle/scripts/"
cp "${ROOT}/scripts/codex_plugins.py" "${TEMP}/bundle/scripts/"
cp "${ROOT}/scripts/install_optional.py" "${TEMP}/bundle/scripts/"
cp "${ROOT}/scripts/graphify_runtime.py" "${ROOT}/scripts/graphify_skills.py" "${TEMP}/bundle/scripts/"
cp -R "${ROOT}/manifests" "${ROOT}/skills" "${ROOT}/claude-marketplaces" "${TEMP}/bundle/"
cat >"${TEMP}/bin/codex" <<'EOF'
#!/usr/bin/env bash
case "$*" in
    'plugin list --available --json')
        installed=''
        if [[ "${FAKE_ADHD_PLUGIN:-false}" == true ]]; then
            installed='{"pluginId":"i-have-adhd@i-have-adhd","installed":true}'
        fi
        printf '{"installed":[%s],"available":[{"pluginId":"github@openai-curated","installed":false},{"pluginId":"hugging-face@openai-curated","installed":false}]}\n' "${installed}" ;;
    'plugin marketplace list --json')
        printf '%s\n' '{"marketplaces":[{"name":"openai-curated"}]}' ;;
    *) printf 'unexpected fake Codex invocation: %s\n' "$*" >&2; exit 1 ;;
esac
EOF
cat >"${TEMP}/bin/claude" <<'EOF'
#!/usr/bin/env bash
if [[ "${FAKE_CLAUDE_AGENT_PLUGIN:-false}" == true && "$*" == 'plugin list' ]]; then
    echo 'agent-skills@portable-agent-skills'
fi
if [[ "${FAKE_ADHD_PLUGIN:-false}" == true && "$*" == 'plugin list' ]]; then
    echo 'i-have-adhd@i-have-adhd'
fi
EOF
cat >"${TEMP}/bin/git" <<'EOF'
#!/usr/bin/env bash
set -euo pipefail
case "$*" in
    '-C '*\ 'rev-parse HEAD') printf '%s\n' "${FAKE_GIT_COMMIT}" ;;
    '-C '*\ 'checkout --detach '*) exit 0 ;;
    '-C '*\ 'diff --quiet HEAD -- skills LICENSE-APACHE LICENSE-CC-BY-4.0') [[ "${FAKE_GIT_DIRTY:-false}" != true ]] ;;
    'clone https://github.com/NVIDIA/skills.git '*) cp -R "${FAKE_NVIDIA_REPO}/." "$3/" ;;
    *) printf 'unexpected fake git invocation: %s\n' "$*" >&2; exit 1 ;;
esac
EOF
chmod +x "${TEMP}/bin/"* "${TEMP}/bundle/install-nvidia.sh" "${TEMP}/bundle/scripts/bootstrap.sh"
export PATH="${TEMP}/bin:${PATH}"
export HOME="${TEMP}/home"
export CODEX_HOME="${TEMP}/codex"
export CLAUDE_CONFIG_DIR="${TEMP}/claude"
export AI_AGENT_SOURCE_ROOT="${TEMP}/sources"
export FAKE_GIT_COMMIT="${commit}"
export FAKE_NVIDIA_REPO="${TEMP}/fixture-source"
installer="${TEMP}/bundle/install-nvidia.sh"
bootstrap="${TEMP}/bundle/scripts/bootstrap.sh"

# Default and explicit NVIDIA runs plan the complete catalog without touching the user environment.
output="$("${installer}" --target both)"
[[ "$(grep -c '^\[dry-run\] link ' <<<"${output}")" -eq 834 ]] || fail 'dry-run did not plan all 417 skills for both agents'
grep -Fq 'git clone https://github.com/NVIDIA/skills.git' <<<"${output}"
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}")"
    grep -Fq 'complete: NVIDIA 417-skill catalog' <<<"${output}"
    output="$("${bootstrap}" --target "${target}" --with-nvidia)"
    grep -Fq 'complete: NVIDIA 417-skill catalog' <<<"${output}"
    output="$("${bootstrap}" --target "${target}" --without-nvidia)"
    if grep -Fq 'complete: NVIDIA' <<<"${output}"; then
        fail '--without-nvidia still installed NVIDIA skills'
    fi
done

# A named profile plans only its listed skills; without one the complete catalog stays the default.
profile_file="${ROOT}/manifests/nvidia-profiles/physical-ai.txt"
mapfile -t profile_skills < <(grep -E '^[a-z0-9][a-z0-9-]*$' "${profile_file}")
[[ "${#profile_skills[@]}" -eq 183 ]] || fail "unexpected physical-ai profile count: ${#profile_skills[@]}"
if grep -Fxq -- "${first}" "${profile_file}"; then
    fail "test assumes ${first} is outside the physical-ai profile"
fi
output="$("${installer}" --target both --nvidia-profile physical-ai)"
[[ "$(grep -c '^\[dry-run\] link ' <<<"${output}")" -eq 366 ]] || fail 'profile dry-run did not plan 183 skills for both agents'
grep -q -- "/skills/${profile_skills[0]}\$" <<<"${output}" || fail 'profile dry-run did not plan a profile skill'
if grep -q -- "/skills/${first}\$" <<<"${output}"; then
    fail 'profile dry-run planned a skill outside the profile'
fi
grep -Fq 'complete: NVIDIA 183-skill profile physical-ai for both (dry-run)' <<<"${output}" || fail 'profile dry-run summary missing'
profiles="${TEMP}/bundle/manifests/nvidia-profiles"
printf '# smallest valid profile\n%s\n' "${first}" >"${profiles}/single.txt"
output="$("${installer}" --target claude --nvidia-profile single)"
[[ "$(grep -c '^\[dry-run\] link ' <<<"${output}")" -eq 1 ]] || fail 'single-entry profile did not plan exactly one skill'
grep -Fq 'complete: NVIDIA 1-skill profile single for claude (dry-run)' <<<"${output}" || fail 'single-entry profile summary missing'
expect_failure '--nvidia-profile requires a profile name' "${installer}" --nvidia-profile
expect_failure '--nvidia-profile requires a profile name' "${installer}" --nvidia-profile --apply
expect_failure 'invalid NVIDIA profile name: ../nvidia-skills' "${installer}" --nvidia-profile ../nvidia-skills
expect_failure 'NVIDIA profile not found: missing-profile' "${installer}" --nvidia-profile missing-profile
printf '# comments only\n\n' >"${profiles}/empty.txt"
expect_failure 'NVIDIA profile is empty: empty' "${installer}" --nvidia-profile empty
printf '%s\n' not-in-catalog >"${profiles}/unknown-entry.txt"
expect_failure 'NVIDIA profile entry is not in the manifest: not-in-catalog' "${installer}" --nvidia-profile unknown-entry
printf '%s\n%s\n' "${first}" "${first}" >"${profiles}/duplicate.txt"
expect_failure "duplicate NVIDIA profile entry: ${first}" "${installer}" --nvidia-profile duplicate
printf '%s\n' 'Bad_Name' >"${profiles}/bad-format.txt"
expect_failure 'invalid NVIDIA profile entry: Bad_Name' "${installer}" --nvidia-profile bad-format
# A profile link could make the installer read and echo an arbitrary file, so links are refused.
ln -s "${profile_file}" "${profiles}/linked.txt"
expect_failure 'NVIDIA profile must not be a symbolic link: linked' "${installer}" --nvidia-profile linked
expect_failure 'NVIDIA profile must not be a symbolic link: linked' "${bootstrap}" --target claude --nvidia-profile linked
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}" --nvidia-profile physical-ai)"
    grep -Fq "complete: NVIDIA 183-skill profile physical-ai for ${target} (dry-run)" <<<"${output}" ||
        fail "bootstrap did not pass the NVIDIA profile for ${target}"
done
expect_failure 'cannot be combined with --without-nvidia' "${bootstrap}" --target claude --without-nvidia --nvidia-profile physical-ai
expect_failure 'cannot be combined with --without-nvidia' "${bootstrap}" --target claude --nvidia-profile physical-ai --without-nvidia
expect_failure '--nvidia-profile requires a profile name' "${bootstrap}" --target claude --nvidia-profile
expect_failure 'invalid NVIDIA profile name: Physical AI' "${bootstrap}" --target claude --nvidia-profile 'Physical AI'
expect_failure 'NVIDIA profile not found: missing-profile' "${bootstrap}" --target claude --nvidia-profile missing-profile
rm -f -- "${profiles}/"{single,empty,unknown-entry,duplicate,bad-format,linked}.txt
for path in "${HOME}" "${CODEX_HOME}" "${CLAUDE_CONFIG_DIR}" "${AI_AGENT_SOURCE_ROOT}"; do
    [[ ! -e "${path}" ]] || fail "dry-run created external files: ${path}"
done

# Simulate a future same-name entry without editing the project's real manifests.
printf '%s\n' "${first}" >>"${TEMP}/bundle/manifests/agent-skills.txt"
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}")"
    grep -Fq "prefer NVIDIA: skip baseline skill ${first}" <<<"${output}"
    if grep -Fq "/agent-skills/skills/${first}" <<<"${output}"; then
        fail 'same-name baseline skill was still installed'
    fi
    if [[ "${target}" == claude ]]; then
        grep -Fq 'plugin commands are not included' <<<"${output}"
        if grep -Fq 'plugin install agent-skills@' <<<"${output}"; then
            fail 'Claude installed the complete conflicting agent-skills plugin'
        fi
    fi
done
# A profile that leaves out the same-name NVIDIA skill keeps the baseline skill and plugin.
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}" --nvidia-profile physical-ai)"
    if grep -Fq "prefer NVIDIA: skip baseline skill ${first}" <<<"${output}"; then
        fail 'profile skipped a baseline skill whose NVIDIA version it does not install'
    fi
    if [[ "${target}" == claude ]]; then
        grep -Fq 'plugin install agent-skills@portable-agent-skills' <<<"${output}" ||
            fail 'profile dropped the agent-skills plugin although no profile skill overlaps it'
    else
        grep -Fq "/agent-skills/skills/${first}" <<<"${output}" ||
            fail 'profile did not link the baseline skill outside the profile'
    fi
done
expect_failure 'existing Claude plugin' env FAKE_CLAUDE_AGENT_PLUGIN=true "${bootstrap}" --target claude --apply
[[ ! -e "${AI_AGENT_SOURCE_ROOT}" && ! -e "${CLAUDE_CONFIG_DIR}" ]] || fail 'Claude plugin conflict was detected after installing NVIDIA'
printf '%s\n' "${first}" >"${TEMP}/bundle/manifests/nvidia-skills.txt"
printf '%s\n' karpathy-guidelines >>"${TEMP}/bundle/manifests/nvidia-skills.txt"
output="$("${bootstrap}" --target codex)"
grep -Fq 'prefer NVIDIA: skip baseline skill karpathy-guidelines' <<<"${output}"
printf '%s\n' i-have-adhd >>"${TEMP}/bundle/manifests/nvidia-skills.txt"
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}")"
    grep -Fq 'prefer NVIDIA: skip baseline skill i-have-adhd' <<<"${output}"
    if grep -Fq 'i-have-adhd@i-have-adhd' <<<"${output}"; then
        fail 'same-name i-have-adhd plugin was still installed'
    fi
    expect_failure "existing ${target} plugin i-have-adhd" env FAKE_ADHD_PLUGIN=true "${bootstrap}" --target "${target}" --apply
done
printf '%s\n' hallmark >>"${TEMP}/bundle/manifests/nvidia-skills.txt"
for target in codex claude; do
    output="$("${bootstrap}" --target "${target}")"
    grep -Fq 'prefer NVIDIA: skip baseline skill hallmark' <<<"${output}"
    if grep -Fq 'complete: optional hallmark' <<<"${output}"; then
        fail 'same-name Hallmark skill was still installed from the baseline source'
    fi
done
cp "${ROOT}/manifests/nvidia-skills.txt" "${TEMP}/bundle/manifests/nvidia-skills.txt"

# A pinned local source and fake git keep all apply tests offline and outside real HOME.
directories=("${FAKE_NVIDIA_REPO}/.git")
for name in "${skills[@]}"; do directories+=("${FAKE_NVIDIA_REPO}/skills/${name}"); done
mkdir -p "${directories[@]}"
for name in "${skills[@]}"; do printf '# %s\n' "${name}" >"${FAKE_NVIDIA_REPO}/skills/${name}/SKILL.md"; done
printf 'Apache license fixture\n' >"${FAKE_NVIDIA_REPO}/LICENSE-APACHE"
printf 'CC BY license fixture\n' >"${FAKE_NVIDIA_REPO}/LICENSE-CC-BY-4.0"
mkdir -p "${AI_AGENT_SOURCE_ROOT}"
cp -R "${FAKE_NVIDIA_REPO}" "${AI_AGENT_SOURCE_ROOT}/nvidia-skills"

expect_failure 'manifest expects' env FAKE_GIT_COMMIT=0000000000000000000000000000000000000000 "${installer}" --apply
[[ ! -e "${CODEX_HOME}" ]] || fail 'wrong source pin installed skills'
expect_failure 'modified tracked skill or license files' env FAKE_GIT_DIRTY=true "${installer}" --dry-run
[[ ! -e "${CODEX_HOME}" ]] || fail 'modified source installed skills'
mv "${AI_AGENT_SOURCE_ROOT}/nvidia-skills/skills/${last}/SKILL.md" "${TEMP}/saved-skill"
expect_failure 'missing NVIDIA skill' "${installer}" --apply
[[ ! -e "${CODEX_HOME}" ]] || fail 'missing late source skill allowed partial installation'
mv "${TEMP}/saved-skill" "${AI_AGENT_SOURCE_ROOT}/nvidia-skills/skills/${last}/SKILL.md"

# A conflict at the end of the second target must prevent changes to the first target.
mkdir -p "${CLAUDE_CONFIG_DIR}/skills/${last}"
printf 'existing different skill\n' >"${CLAUDE_CONFIG_DIR}/skills/${last}/SKILL.md"
expect_failure 'refusing to overwrite' "${installer}" --target both --apply
expect_failure 'refusing to overwrite' "${installer}" --target both --dry-run
[[ ! -e "${CODEX_HOME}" && ! -e "${CLAUDE_CONFIG_DIR}/skills/${first}" ]] || fail 'late conflict allowed partial installation'
grep -Fxq 'existing different skill' "${CLAUDE_CONFIG_DIR}/skills/${last}/SKILL.md"

output="$("${installer}" --target codex --apply)"
grep -Fq 'complete: NVIDIA 417-skill catalog for codex (apply)' <<<"${output}"
for name in "${skills[@]}"; do
    [[ -f "${CODEX_HOME}/skills/${name}/SKILL.md" ]] || fail "catalog skill was not installed: ${name}"
done
"${installer}" --target codex --apply >/dev/null

# Applying a profile links only its skills and never removes an existing link outside it.
profile_home="${TEMP}/profile-claude"
mkdir -p "${profile_home}/skills"
ln -s "${AI_AGENT_SOURCE_ROOT}/nvidia-skills/skills/${first}" "${profile_home}/skills/${first}"
output="$(CLAUDE_CONFIG_DIR="${profile_home}" "${installer}" --target claude --nvidia-profile physical-ai --apply)"
grep -Fq 'complete: NVIDIA 183-skill profile physical-ai for claude (apply)' <<<"${output}" || fail 'profile apply summary missing'
for name in "${profile_skills[@]}"; do
    [[ -L "${profile_home}/skills/${name}" ]] || fail "profile skill was not linked: ${name}"
done
[[ "$(find "${profile_home}/skills" -mindepth 1 -maxdepth 1 | wc -l)" -eq 184 ]] || fail 'profile apply linked skills outside the profile'
[[ -L "${profile_home}/skills/${first}" ]] || fail 'profile apply removed an existing link outside the profile'
output="$(CLAUDE_CONFIG_DIR="${profile_home}" "${installer}" --target claude --nvidia-profile physical-ai --apply)"
grep -Fq 'complete: NVIDIA 183-skill profile physical-ai for claude (apply)' <<<"${output}" || fail 'profile apply is not repeatable'

# Exercise cloning into a temporary path, then verify the successful checkout retains licenses.
AI_AGENT_SOURCE_ROOT="${TEMP}/cloned-sources" CODEX_HOME="${TEMP}/cloned-codex" \
    "${installer}" --apply >/dev/null
[[ -f "${TEMP}/cloned-sources/nvidia-skills/LICENSE-APACHE" && \
   -f "${TEMP}/cloned-sources/nvidia-skills/LICENSE-CC-BY-4.0" ]] || fail 'source checkout did not retain licenses'
printf 'NVIDIA integration tests passed\n'
