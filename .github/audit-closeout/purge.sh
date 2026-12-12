set -euo pipefail
export MO_USE_FIND="${MO_USE_FIND:-1}"
mkdir -p "$HOME/.config/mole" "$XDG_CACHE_HOME/mole" "$HOME/projects/app/"{tagged/build,build,dist}
printf '%s\n' "$HOME/projects" "$HOME/projects/" "$HOME/projects//" > "$HOME/.config/mole/purge_paths"
printf 'CACHEDIR.TAG fixture\n'
printf '%s\n' 'Signature: 8a477f597d28d172789f06886806bc55' '# This file is created by cargo.' > "$HOME/projects/app/tagged/CACHEDIR.TAG"
touch "$HOME/projects/app/package.json"
mkdir -p "$HOME/projects/app/build/nested/node_modules"
ln -s "$HOME/projects" "$HOME/alias"
printf '%s\n' "$HOME/alias//" >> "$HOME/.config/mole/purge_paths"
source lib/clean/project.sh
[[ ${#PURGE_SEARCH_PATHS[@]} -eq 1 && "${PURGE_SEARCH_PATHS[0]}" == "$HOME/projects" ]]
printf 'configured roots=%s\n' "${PURGE_SEARCH_PATHS[*]#$HOME/}"
purge_artifact_in_use() { return 1; }
purge_artifact_launch_agent_protected() { return 1; }
purge_node_modules_is_protected() { return 1; }
purge_artifact_has_authored_content() { return 1; }
eval "$(declare -f filter_nested_artifacts | sed '1s/^filter_nested_artifacts /audit_original_filter /')"
filter_nested_artifacts() {
    cat > "$HOME/filter-input"
    audit_original_filter "$@" < "$HOME/filter-input"
}
scan_purge_targets "${PURGE_SEARCH_PATHS[0]}" "$HOME/output"
printf 'actual finder input:\n'
LC_ALL=C sort "$HOME/filter-input" | sed "s|$HOME/||"
printf 'actual scanner output:\n'
LC_ALL=C sort "$HOME/output" | sed "s|$HOME/||"
[[ "$(sed "s|$HOME/||" "$HOME/filter-input" | LC_ALL=C sort)" == $'projects/app/build\nprojects/app/dist\nprojects/app/tagged\nprojects/app/tagged/build' ]]
[[ "$(sed "s|$HOME/||" "$HOME/output" | LC_ALL=C sort)" == $'projects/app/build\nprojects/app/dist\nprojects/app/tagged' ]]
printf 'synthetic double trailing slash parent:\n'
printf '/sample/build//\n/sample/build/child\n/sample/build-2\n' | audit_original_filter
