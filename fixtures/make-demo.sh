#!/bin/sh
# Build the deterministic exactcase demo repository.
# Usage: make-demo.sh TARGET_DIR
# TARGET_DIR must not exist, be empty, or be a previous demo made by this script.
# Prints only the absolute path of the demo repository.
set -eu

if [ "$#" -ne 1 ]; then
    echo "usage: make-demo.sh TARGET_DIR" >&2
    exit 2
fi

target=$1
mkdir -p "$target"
target=$(cd "$target" && pwd)

if [ -f "$target/.git/exactcase-demo" ]; then
    find "$target" -mindepth 1 -maxdepth 1 -exec rm -rf {} +
elif [ -n "$(ls -A "$target")" ]; then
    echo "make-demo.sh: refusing to use non-empty directory: $target" >&2
    exit 2
fi

export GIT_CONFIG_NOSYSTEM=1
export GIT_CONFIG_GLOBAL=/dev/null
export GIT_TERMINAL_PROMPT=0
export GIT_AUTHOR_NAME="Demo Author"
export GIT_AUTHOR_EMAIL="demo@example.com"
export GIT_COMMITTER_NAME="Demo Author"
export GIT_COMMITTER_EMAIL="demo@example.com"
export GIT_AUTHOR_DATE="2026-01-01T12:00:00 +0000"
export GIT_COMMITTER_DATE="2026-01-01T12:00:00 +0000"

cd "$target"
git -c init.defaultBranch=main init -q
: > .git/exactcase-demo

mkdir -p src assets model

printf 'export default function Header() {\n  return "header";\n}\n' > src/Header.js
printf 'import Header from "./header.js";\n\nconsole.log(Header());\n' > src/app.js
printf 'export const widget = 1;\n' > src/Widget.js
printf '\211PNG\r\n\032\n\000\000\000\rIHDR' > assets/Logo.png
printf '# Demo\n\n![Logo](./assets/logo.png)\n' > README.md
printf 'record Candidate\n  Real x;\nend Candidate;\n' > model/Candidate.mo
printf 'function candidate\n  output Real y;\nend candidate;\n' > model/candidate.mo

git add -A
git -c commit.gpgsign=false commit -q -m "Add demo files"

git branch Feature/login
git branch feature/login

# Case-only rename after the commit, so the index keeps the old spelling.
mv src/Widget.js src/widget.js

printf '%s\n' "$target"
