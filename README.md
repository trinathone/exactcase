# exactcase

A read-only audit of exact-case agreement in a git repository.

Your project works on macOS and Windows, then breaks on Linux CI. The cause is case: macOS and Windows file systems usually ignore it, Linux does not. Git can track two files whose names differ only by case, and a Mac cannot check both of them out. A case-only rename can also slip past git entirely under `core.ignorecase`, so the index keeps the old spelling while the disk shows the new one. Nothing fails on the machine where the mistake is made. It fails later, somewhere else.

## Evidence

These are public reports of the same class of failure.

- **CogniPilot/rumoca, issue 1062** (published Dec 19 2026). Three tracked pairs: `Candidate.mo`/`candidate.mo`, `SegmentType.mo`/`segmentType.mo`, `StateDerivative.mo`/`stateDerivative.mo`. A macOS clone keeps one file per pair, and `git status` shows modified files right after the clone. A mistaken commit would replace records with functions. https://github.com/CogniPilot/rumoca/issues/1062
- **thomasfosterau/effect-codegen, issue 110** (published Dec 17 2026). An exact-string duplicate check lets `Model.kt` and `model.kt` silently overwrite each other on macOS and Windows, and Linux CI does not catch it. https://github.com/thomasfosterau/effect-codegen/issues/110
- **TypeScript `forceConsistentCasingInFileNames`**. The docs example is `./FileManager.ts` versus `fileManager.ts`. https://www.typescriptlang.org/tsconfig/forceConsistentCasingInFileNames.html

## Why existing tools miss it

- `casecrash`, `cross-os-lint` and `pathcase-audit` check path collisions only. `pathcase-audit` states that it does not check import casing.
- TypeScript and `eslint-plugin-import` check the module imports they resolve. They do not look at markdown images, CSS `url()`, HTML `src`/`href`, quoted relative paths in other languages, drift between disk and index, or branch names.

exactcase covers those gaps in one file with no dependencies beyond Python and git.

## Demo

```sh
sh fixtures/make-demo.sh /tmp/exactcase-demo
python3 exactcase.py check /tmp/exactcase-demo
```

```
exactcase check /tmp/exactcase-demo
info: core.ignorecase=unset
tracked paths: 7
branch refs: 3
text files scanned: 5

[critical] PATH-COLLISION  2 tracked paths differ only by case
    model/Candidate.mo
    model/candidate.mo
[high] BRANCH-COLLISION  2 ref names differ only by case
    refs/heads/Feature
    refs/heads/feature
[high] DISK-DRIFT  tracked file "src/Widget.js" is spelled "src/widget.js" on disk
[high] REF-CASE  README.md:3 references "./assets/logo.png" but the tracked path is "assets/Logo.png"
[high] REF-CASE  src/app.js:1 references "./header.js" but the tracked path is "src/Header.js"

verdict: block (1 critical, 4 high)
```

## What it checks

| Code | Severity | Meaning |
| --- | --- | --- |
| `PATH-COLLISION` | critical | tracked paths equal after casefold, distinct exact |
| `DIR-COLLISION` | critical | directory names differ only by case |
| `NORMALIZATION-COLLISION` | critical | tracked paths equal after NFC, byte-distinct |
| `DISK-DRIFT` | high | tracked spelling differs from the name on disk |
| `REF-CASE` | high | reference resolves only case-insensitively |
| `BRANCH-COLLISION` | high | local or remote-tracking refs differ only by case |

## Usage

```sh
python3 exactcase.py check [path] [--json | --quiet] [--strict] [--no-refs]
```

- `path`: repository path, default `.`. A path inside a repository checks the whole repository.
- `--json`: print findings as JSON.
- `--quiet`: print only the verdict line. Cannot be combined with `--json`.
- `--no-refs`: skip the text reference scan (`REF-CASE`) only.
- `--strict`: accepted, currently equivalent to the default. Reserved for future warning-level findings.
- `--version`: print the version.

### Exit codes

| Code | Meaning |
| --- | --- |
| 0 | ok, no findings |
| 1 | block: any finding, critical or high |
| 2 | usage error, not a git repository, or git unavailable |

## CI and pre-commit

GitHub Actions:

```yaml
- uses: actions/checkout@v4
- run: python3 exactcase.py check .
```

Pre-commit as a git hook (`.git/hooks/pre-commit`, mark it executable):

```sh
#!/bin/sh
python3 exactcase.py check --quiet .
```

Any finding makes the command exit 1, which fails the job or blocks the commit.

## Honest limits

- Only relative references are checked. Absolute and root-relative references are skipped.
- Dynamically built paths are not seen.
- Alias paths such as `@/` are not resolved.
- The reference scan is textual, not a parser, so comments and strings can match.
- Files over 1MB and binary files are skipped.
- Untracked files are not audited.
- It reports but never renames. Fixing a case-only rename needs `git mv`, possibly via a temporary name for directories.

## Tests

34 tests in `tests/test_exactcase.py`.

## Install

Single file: copy `exactcase.py` into your repository or onto your `PATH`.

## License

MIT, copyright 2026 Thrinath Reddy. See `LICENSE`.
