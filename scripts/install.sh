#!/bin/bash
# Install a trusted local Apple Silicon build. No network or administrator required.
set -euo pipefail
export PATH=/usr/bin:/bin:/usr/sbin:/sbin
[[ "$(uname -s)-$(uname -m)" == Darwin-arm64 ]] || { echo 'Use an Apple Silicon Mac.' >&2; exit 1; }
if (( $# < 1 || $# > 2 )); then
    echo 'Usage: bash scripts/install.sh ARCHIVE [SHA256]' >&2
    exit 1
fi
archive=$1
[[ -f "$archive" ]] || { echo "Archive not found: $archive" >&2; exit 1; }
if (( $# == 2 )); then
    digest=$(printf '%s' "$2" | tr 'A-F' 'a-f')
    [[ "$digest" =~ ^[0-9a-f]{64}$ && "$(shasum -a 256 < "$archive" | cut -d ' ' -f1)" == "$digest" ]] || { echo 'Archive checksum mismatch.' >&2; exit 1; }
fi
base="$HOME/Library/Application Support/SciPlot"
version=14.1.2
target="$base/$version"
skill="$HOME/.agents/skills/sciplot-materials-analysis"
bin="$HOME/.local/bin"
mkdir -p "$base" "$bin" "$skill"
work=$(mktemp -d "$base/.stage.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
verify() {
    receipt=$("$1/skill/scripts/sciplot" doctor --json)
    [[ "$(plutil -extract status raw -o - - <<< "$receipt")" == ready ]]
    [[ "$(plutil -extract version raw -o - - <<< "$receipt")" == "$version" ]]
}
check_link() {
    if [[ -L "$1" ]]; then
        [[ "$(readlink "$1")" == "$2" ]] || { echo "Different link at $1" >&2; exit 1; }
    elif [[ -e "$1" ]]; then
        echo "Preserving existing file at $1" >&2
        exit 1
    fi
}
if [[ -e "$base/current" && ! -L "$base/current" ]]; then
    echo 'Existing current is not a symbolic link.' >&2
    exit 1
fi
check_link "$bin/sciplot" "$base/current/skill/scripts/sciplot"
for entry in SKILL.md agents references scripts; do
    check_link "$skill/$entry" "$base/current/skill/$entry"
done
if [[ -d "$target" ]]; then
    if ! cmp -s "$target/INSTALL.json" <(unzip -p "$archive" SciPlot/INSTALL.json); then
        echo "SciPlot $version is already installed with a different build. Existing files preserved." >&2
        exit 1
    fi
    verify "$target"
    echo "SciPlot $version is already installed. Verified and reused the existing build." >&2
else
    unzip -q "$archive" -d "$work"
    verify "$work/SciPlot"
    mv "$work/SciPlot" "$target"
    receipt=
fi
if [[ ! -L "$bin/sciplot" ]]; then
    ln -s "$base/current/skill/scripts/sciplot" "$bin/sciplot"
fi
for entry in SKILL.md agents references scripts; do
    if [[ ! -L "$skill/$entry" ]]; then
        ln -s "$base/current/skill/$entry" "$skill/$entry"
    fi
done
if [[ ! -L "$base/current" || "$(readlink "$base/current")" != "$target" ]]; then
    ln -s "$target" "$work/current"
    mv -fh "$work/current" "$base/current"
fi
if [[ -n "$receipt" ]]; then
    printf '%s\n' "$receipt"
else
    "$bin/sciplot" doctor --json
fi
