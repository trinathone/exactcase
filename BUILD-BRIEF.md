# exactcase build brief, Dec 22 2026, credit-burn wave 2

Pick log: exactcase was a Dec 20-21 runner-up with no definition saved.
Held builds finished today, tipcheck published today, othermanifest built in
parallel by another worker, tonight evening run picks something else.
This run takes exactcase. No rename: name fits the mechanism exactly.

Evidence verified live Dec 22, 2026 (primary sources read directly):
- CogniPilot/rumoca issue 1062, published Dec 19, 2026: three tracked pairs
  differ only by case (Candidate.mo/candidate.mo, SegmentType.mo/
  segmentType.mo, StateDerivative.mo/stateDerivative.mo). macOS clone keeps
  one file per pair, git status shows the capitalized files modified right
  after clone, and a mistaken commit replaces records with functions.
  https://github.com/CogniPilot/rumoca/issues/1062
- thomasfosterau/effect-codegen issue 110, published Dec 17, 2026: emitter
  duplicate check compares exact strings, so Model.kt/model.kt silently
  overwrite on macOS/Windows, Linux CI does not catch it.
  https://github.com/thomasfosterau/effect-codegen/issues/110
- TypeScript docs, forceConsistentCasingInFileNames: importing
  ./FileManager.ts when the file is fileManager.ts works on case-insensitive
  filesystems and fails on case-sensitive ones. The option only covers
  files TypeScript includes.
  https://www.typescriptlang.org/tsconfig/forceConsistentCasingInFileNames.html

Incumbents checked live Dec 22, 2026, and the gap:
- casecrash (PyPI, Oct 2026) and cross-os-lint (PyPI, Dec 21, 2026) and
  pathcase-audit (npm): tracked/proposed path collisions only.
  pathcase-audit states it does not check import statement casing.
- TypeScript forceConsistentCasingInFileNames and eslint-plugin-import
  no-unresolved: module imports the tool resolves only. Neither looks at
  markdown image paths, CSS url(), HTML src/href, quoted relative paths in
  other languages, disk-vs-index case drift from a rename git missed under
  core.ignorecase, or branch names differing only by case.
Gap: one read-only, git-aware, language-agnostic audit of exact-case
agreement across four surfaces: tracked paths, disk spelling vs index
spelling, textual references vs tracked spelling, and ref names.

Tool: single-file stdlib Python CLI exactcase.py, read-only, no network,
never modifies. Command: check [path] [--json] [--quiet] [--strict]
[--no-refs]. Exit 0 ok, 1 block, 2 usage/not-a-repo.
Findings:
- PATH-COLLISION (critical): tracked paths equal after casefold, distinct exact.
- DIR-COLLISION (critical): directory components differ only by case
  (Src/a.py vs src/b.py), so one directory wins on macOS/Windows.
- NORMALIZATION-COLLISION (critical): tracked paths equal after NFC
  normalization but byte-distinct (macOS folds these too).
- DISK-DRIFT (high): tracked spelling differs from the exact name in the
  directory listing on disk. The case-only rename git missed under
  core.ignorecase=true. Compare listdir exact names, never exists().
- REF-CASE (high): a relative reference in a tracked text file (JS/TS
  import/export/require/import(), CSS url()/@import, HTML src/href,
  markdown links/images, generic quoted ./ or ../ paths) resolves
  case-insensitively to a tracked file but not with exact case, including
  extensionless and /index resolution. Works on macOS/Windows, breaks on
  Linux CI. Report file, line, reference, tracked spelling.
- BRANCH-COLLISION (high): local or remote-tracking ref names differ only
  by case (Feature/x vs feature/x), which a case-insensitive filesystem
  cannot store as loose refs.
Deterministic sorted output, no hashes or dates in output, so the README
demo is byte-identical. Zero em dashes anywhere.
