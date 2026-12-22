#!/usr/bin/env python3
"""exactcase: read-only audit of exact-case agreement in a git repository.

Four surfaces are compared: tracked paths, disk spelling versus index
spelling, textual references versus tracked spelling, and ref names.
Python standard library only. No network. Never modifies anything.
"""

import argparse
import json
import os
import posixpath
import re
import stat
import subprocess
import sys
import unicodedata
from urllib.parse import unquote

VERSION = "0.1.0"
MAX_SCAN_BYTES = 1024 * 1024
MAX_LINE_CHARS = 10000

SEVERITY_RANK = {"critical": 0, "high": 1}

COLLISION_CODES = ("PATH-COLLISION", "DIR-COLLISION", "NORMALIZATION-COLLISION", "BRANCH-COLLISION")

EPILOG = """\
findings:
  PATH-COLLISION           critical  tracked paths equal after casefold, distinct exact
  DIR-COLLISION            critical  directory names differ only by case
  NORMALIZATION-COLLISION  critical  tracked paths equal after NFC, byte-distinct
  DISK-DRIFT               high      tracked spelling differs from the name on disk
  REF-CASE                 high      reference resolves only case-insensitively
  BRANCH-COLLISION         high      local or remote-tracking refs differ only by case

verdict and exit codes:
  0  ok (no findings)
  1  block: any finding, critical or high
  2  usage error, not a git repository, or git unavailable

notes:
  --strict is accepted and currently equivalent to the default; it is
  reserved for future warning-level findings.
  A path inside a repository checks the whole repository.
  --no-refs skips the text reference scan (REF-CASE) only.
  --json and --quiet cannot be combined.
"""


# ---------------------------------------------------------------------------
# helpers


def nfc(s):
    return unicodedata.normalize("NFC", s)


def fold(s):
    return nfc(nfc(s).casefold())


def ancestors(path):
    """Directory prefixes of a posix path, shortest first, excluding the path."""
    parts = path.split("/")
    return ["/".join(parts[:i]) for i in range(1, len(parts))]


def git(root, args):
    env = dict(os.environ)
    env["GIT_OPTIONAL_LOCKS"] = "0"
    proc = subprocess.run(
        ["git", "-C", root] + args,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env,
    )
    return proc.returncode, proc.stdout, proc.stderr


def make_finding(code, severity, message, paths, **extra):
    f = {"code": code, "severity": severity, "message": message, "paths": list(paths)}
    for key in ("file", "line", "reference", "tracked"):
        if key in extra:
            f[key] = extra[key]
    return f


def sort_key(f):
    return (
        SEVERITY_RANK[f["severity"]],
        f["code"],
        f.get("file", ""),
        f.get("line", 0),
        f.get("reference", ""),
        tuple(f["paths"]),
        f["message"],
    )


# ---------------------------------------------------------------------------
# repository data


def load_repo(root):
    rc, out, _ = git(root, ["ls-files", "-z", "-s"])
    if rc != 0:
        return None
    entries = {}
    for rec in out.split(b"\0"):
        if not rec:
            continue
        meta, _, path = rec.partition(b"\t")
        fields = meta.split()
        mode = fields[0].decode("ascii", "replace") if fields else ""
        entries[os.fsdecode(path)] = mode
    return entries


def load_refs(root):
    rc, out, _ = git(
        root, ["for-each-ref", "--format=%(refname)", "refs/heads", "refs/remotes"]
    )
    if rc != 0:
        return []
    return sorted({os.fsdecode(line) for line in out.split(b"\n") if line})


def read_ignorecase(root):
    rc, out, _ = git(root, ["config", "--get", "core.ignorecase"])
    if rc != 0:
        return None
    return out.decode("utf-8", "replace").strip().lower() or None


# ---------------------------------------------------------------------------
# collision checks


def group_by_fold(names):
    groups = {}
    for n in names:
        groups.setdefault(fold(n), set()).add(n)
    return groups


def distinct_nfc(members):
    return len({nfc(m) for m in members}) > 1


def check_path_collisions(files):
    findings = []
    for members in group_by_fold(files).values():
        if distinct_nfc(members):
            paths = sorted(members)
            findings.append(
                make_finding(
                    "PATH-COLLISION",
                    "critical",
                    "%d tracked paths differ only by case" % len(paths),
                    paths,
                )
            )
    return findings


def check_normalization_collisions(files):
    groups = {}
    for p in files:
        groups.setdefault(nfc(p), set()).add(p)
    findings = []
    for members in groups.values():
        if len(members) > 1:
            paths = sorted(members)
            findings.append(
                make_finding(
                    "NORMALIZATION-COLLISION",
                    "critical",
                    "%d tracked paths are equal after NFC normalization but differ in bytes"
                    % len(paths),
                    paths,
                )
            )
    return findings


def topmost_groups(groups, qualifies):
    """Yield (key, members) for qualifying groups whose parent is not itself colliding."""
    colliding = {k for k, m in groups.items() if qualifies(m)}
    for key in sorted(colliding):
        members = groups[key]
        first = sorted(members)[0]
        parent = posixpath.dirname(first)
        if parent and fold(parent) in colliding:
            continue
        yield key, members


def check_dir_collisions(files, dirs):
    names = set(files) | set(dirs)
    groups = group_by_fold(names)

    def qualifies(members):
        return distinct_nfc(members) and any(m in dirs for m in members)

    findings = []
    for _, members in topmost_groups(groups, qualifies):
        shown = sorted(m + "/" if m in dirs else m for m in members)
        findings.append(
            make_finding(
                "DIR-COLLISION",
                "critical",
                "%d names differ only by case and one is a directory" % len(shown),
                shown,
            )
        )
    return findings


def check_branch_collisions(refs):
    names = set()
    for ref in refs:
        parts = ref.split("/")
        if parts[:2] == ["refs", "heads"]:
            depth = 3
        elif parts[:2] == ["refs", "remotes"]:
            depth = 4
        else:
            continue
        for i in range(depth, len(parts) + 1):
            names.add("/".join(parts[:i]))
    groups = group_by_fold(names)
    findings = []
    for _, members in topmost_groups(groups, distinct_nfc):
        paths = sorted(members)
        findings.append(
            make_finding(
                "BRANCH-COLLISION",
                "high",
                "%d ref names differ only by case" % len(paths),
                paths,
            )
        )
    return findings


# ---------------------------------------------------------------------------
# disk drift


class DirCache:
    def __init__(self, root):
        self.root = root
        self.cache = {}

    def listing(self, rel):
        if rel not in self.cache:
            full = os.path.join(self.root, rel) if rel else self.root
            try:
                names = os.listdir(full)
            except OSError:
                self.cache[rel] = None
            else:
                folded = {}
                for n in names:
                    folded.setdefault(fold(n), []).append(n)
                self.cache[rel] = (set(names), folded)
        return self.cache[rel]


def check_disk_drift(root, files):
    cache = DirCache(root)
    found = {}
    for path in sorted(files):
        parts = path.split("/")
        for i, comp in enumerate(parts):
            parent = "/".join(parts[:i])
            listing = cache.listing(parent)
            if listing is None:
                break
            names, folded = listing
            if comp in names:
                continue
            others = sorted(folded.get(fold(comp), []))
            if others:
                tracked_prefix = "/".join(parts[: i + 1])
                disk_prefix = (parent + "/" if parent else "") + others[0]
                kind = "file" if i == len(parts) - 1 else "directory"
                found[tracked_prefix] = (kind, disk_prefix)
            break
    findings = []
    for tracked_prefix in sorted(found):
        kind, disk_prefix = found[tracked_prefix]
        findings.append(
            make_finding(
                "DISK-DRIFT",
                "high",
                'tracked %s "%s" is spelled "%s" on disk'
                % (kind, tracked_prefix, disk_prefix),
                [tracked_prefix, disk_prefix],
                tracked=tracked_prefix,
            )
        )
    return findings


# ---------------------------------------------------------------------------
# reference scanning

JS_EXTS = frozenset()  # js-style patterns apply to every text file
CSS_EXTS = frozenset(
    ".css .scss .sass .less .styl .pcss .html .htm .xhtml .vue .svelte".split()
)
HTML_EXTS = frozenset(
    ".html .htm .xhtml .vue .svelte .svg .xml .jsx .tsx .php .erb .ejs .hbs "
    ".njk .jinja .j2 .liquid .md .markdown .mdx .mkd".split()
)
MD_EXTS = frozenset(".md .markdown .mdx .mkd".split())

RESOLVE_EXTS = (
    ".js .jsx .ts .tsx .mjs .cjs .mts .cts .json .css .scss .sass .less "
    ".html .htm .md .vue .svelte"
).split()

TEMPLATE_CHARS = frozenset("*?[]{}$<>`")
SCHEME_RE = re.compile(r"^[A-Za-z][A-Za-z0-9+.\-]*:")

# (compiled regex, applicable extensions or None for all, plain relative ok)
SCANNERS = [
    (re.compile(r"""\bfrom\s*(?P<q>['"])(?P<ref>[^'"\n]+)(?P=q)"""), None, False),
    (re.compile(r"""\bimport\s*(?P<q>['"])(?P<ref>[^'"\n]+)(?P=q)"""), None, False),
    (re.compile(r"""\brequire\s*\(\s*(?P<q>['"])(?P<ref>[^'"\n]+)(?P=q)"""), None, False),
    (re.compile(r"""\bimport\s*\(\s*(?P<q>['"])(?P<ref>[^'"\n]+)(?P=q)"""), None, False),
    (re.compile(r"""(?P<q>['"])(?P<ref>\.{1,2}/[^'"\n]*)(?P=q)"""), None, False),
    (re.compile(r"""\burl\(\s*(?P<q>['"]?)(?P<ref>[^'")\s]+)(?P=q)\s*\)"""), None, True),
    (
        re.compile(r"""@import\s+(?:url\()?\s*(?P<q>['"])(?P<ref>[^'"\n]+)(?P=q)"""),
        CSS_EXTS,
        True,
    ),
    (
        re.compile(
            r"""\b(?:src|href|poster|data-src|action)\s*=\s*(?P<q>['"])(?P<ref>[^'"\n]*)(?P=q)""",
            re.IGNORECASE,
        ),
        HTML_EXTS,
        True,
    ),
    (
        re.compile(
            r"""!?\[[^\]\n]*\]\(\s*<?(?P<ref>[^)\s>]+)>?(?:\s+(?:"[^"]*"|'[^']*'))?\s*\)"""
        ),
        MD_EXTS,
        True,
    ),
    (re.compile(r"""^\s{0,3}\[[^\]\n]+\]:\s*<?(?P<ref>[^\s>]+)"""), MD_EXTS, True),
]
SRCSET_RE = re.compile(r"""\bsrcset\s*=\s*(?P<q>['"])(?P<ref>[^'"]*)(?P=q)""", re.IGNORECASE)


def extract_refs(ext, line):
    """Yield (raw reference, plain relative ok) for one line of text."""
    for rx, exts, plain in SCANNERS:
        if exts is not None and ext not in exts:
            continue
        for m in rx.finditer(line):
            yield m.group("ref"), plain
    if ext in HTML_EXTS:
        for m in SRCSET_RE.finditer(line):
            for item in m.group("ref").split(","):
                tokens = item.split()
                if tokens:
                    yield tokens[0], True


def candidates_for(target):
    cands = [target]
    cands.extend(target + e for e in RESOLVE_EXTS)
    cands.extend(target + "/index" + e for e in RESOLVE_EXTS)
    base = posixpath.basename(target)
    parent = posixpath.dirname(target)
    for e in (".scss", ".sass"):
        cands.append(posixpath.join(parent, "_" + base + e))
    return cands


class Resolver:
    def __init__(self, files, dirs):
        self.files = files
        self.dirs = dirs
        self.fold_files = {}
        for p in files:
            self.fold_files.setdefault(fold(p), []).append(p)
        self.fold_dirs = {}
        for p in dirs:
            self.fold_dirs.setdefault(fold(p), []).append(p)

    def check(self, source, raw, plain_ok):
        """Return the tracked spelling if the reference only resolves case-insensitively."""
        r = raw.strip()
        if not r or any(c in TEMPLATE_CHARS for c in r):
            return None
        if r.startswith(("#", "/", "@", "~")) or SCHEME_RE.match(r) or "\\" in r:
            return None
        r = r.split("#", 1)[0].split("?", 1)[0]
        if not r:
            return None
        r = unquote(r)
        relative = r.startswith(("./", "../")) or r in (".", "..")
        if not relative and not plain_ok:
            return None
        target = posixpath.normpath(posixpath.join(posixpath.dirname(source), r))
        if target in (".", "..") or target.startswith("../"):
            return None
        if target in self.files or target in self.dirs:
            return None
        cands = candidates_for(target)
        if any(c in self.files for c in cands[1:]):
            return None
        for i, c in enumerate(cands):
            key = fold(c)
            hits = list(self.fold_files.get(key, []))
            if i == 0:
                hits += self.fold_dirs.get(key, [])
            if hits:
                return sorted(hits)[0]
        return None


def read_text(root, rel):
    full = os.path.join(root, rel)
    try:
        st = os.lstat(full)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_SCAN_BYTES:
            return None
        with open(full, "rb") as fh:
            data = fh.read(MAX_SCAN_BYTES + 1)
    except OSError:
        return None
    if len(data) > MAX_SCAN_BYTES or b"\0" in data:
        return None
    return data.decode("utf-8", "replace")


def check_refs(root, entries, files, dirs):
    resolver = Resolver(files, dirs)
    seen = set()
    findings = []
    scanned = 0
    for path in sorted(entries):
        if entries[path] in ("120000", "160000"):
            continue
        if ".git" in path.split("/"):
            continue
        text = read_text(root, path)
        if text is None:
            continue
        scanned += 1
        ext = posixpath.splitext(path)[1].lower()
        for lineno, line in enumerate(text.split("\n"), 1):
            if len(line) > MAX_LINE_CHARS:
                continue
            for raw, plain in extract_refs(ext, line):
                tracked = resolver.check(path, raw, plain)
                if tracked is None:
                    continue
                ref = raw.strip()
                key = (path, lineno, ref)
                if key in seen:
                    continue
                seen.add(key)
                findings.append(
                    make_finding(
                        "REF-CASE",
                        "high",
                        '%s:%d references "%s" but the tracked path is "%s"'
                        % (path, lineno, ref, tracked),
                        [tracked],
                        file=path,
                        line=lineno,
                        reference=ref,
                        tracked=tracked,
                    )
                )
    return findings, scanned


# ---------------------------------------------------------------------------
# reporting


def verdict_for(counts, strict):
    # Every finding blocks. strict is reserved for future warning-level findings.
    if counts["critical"] or counts["high"]:
        return "block"
    return "ok"


def verdict_line(verdict, counts):
    return "verdict: %s (%d critical, %d high)" % (verdict, counts["critical"], counts["high"])


def escape(s):
    return s.encode("unicode_escape", "backslashreplace").decode("ascii")


def render_text(path_arg, info, stats, findings, verdict, counts):
    lines = ["exactcase check %s" % path_arg]
    lines.append("info: core.ignorecase=%s" % (info["core.ignorecase"] or "unset"))
    lines.append("tracked paths: %d" % stats["tracked_paths"])
    lines.append("branch refs: %d" % stats["branch_refs"])
    if stats["text_files_scanned"] is None:
        lines.append("text files scanned: skipped (--no-refs)")
    else:
        lines.append("text files scanned: %d" % stats["text_files_scanned"])
    lines.append("")
    if not findings:
        lines.append("no findings")
    for f in findings:
        lines.append("[%s] %s  %s" % (f["severity"], f["code"], f["message"]))
        if f["code"] in COLLISION_CODES:
            for p in f["paths"]:
                lines.append("    " + (escape(p) if f["code"] == "NORMALIZATION-COLLISION" else p))
    lines.append("")
    lines.append(verdict_line(verdict, counts))
    return "\n".join(lines)


def cmd_check(args):
    path_arg = args.path
    if not os.path.isdir(path_arg):
        sys.stderr.write("exactcase: not a directory: %s\n" % path_arg)
        return 2
    try:
        rc, out, err = git(path_arg, ["rev-parse", "--show-toplevel"])
    except OSError as exc:
        sys.stderr.write("exactcase: cannot run git: %s\n" % exc)
        return 2
    if rc != 0:
        sys.stderr.write("exactcase: not a git repository: %s\n" % path_arg)
        return 2
    root = os.fsdecode(out).strip()

    entries = load_repo(root)
    if entries is None:
        sys.stderr.write("exactcase: git ls-files failed in: %s\n" % path_arg)
        return 2
    refs = load_refs(root)
    files = set(entries)
    dirs = set()
    for p in files:
        dirs.update(ancestors(p))

    findings = []
    findings += check_path_collisions(files)
    findings += check_dir_collisions(files, dirs)
    findings += check_normalization_collisions(files)
    findings += check_disk_drift(root, files)
    scanned = None
    if not args.no_refs:
        ref_findings, scanned = check_refs(root, entries, files, dirs)
        findings += ref_findings
    findings += check_branch_collisions(refs)
    findings.sort(key=sort_key)

    counts = {"critical": 0, "high": 0}
    by_code = {}
    for f in findings:
        counts[f["severity"]] += 1
        by_code[f["code"]] = by_code.get(f["code"], 0) + 1
    verdict = verdict_for(counts, args.strict)
    info = {"core.ignorecase": read_ignorecase(root)}
    stats = {
        "tracked_paths": len(files),
        "branch_refs": len(refs),
        "text_files_scanned": scanned,
    }

    if args.quiet:
        print(verdict_line(verdict, counts))
    elif args.json:
        doc = {
            "tool": "exactcase",
            "version": VERSION,
            "repo": path_arg,
            "info": info,
            "stats": stats,
            "findings": findings,
            "verdict": verdict,
            "counts": {
                "critical": counts["critical"],
                "high": counts["high"],
                "total": len(findings),
                "by_code": {k: by_code[k] for k in sorted(by_code)},
            },
        }
        print(json.dumps(doc, indent=2))
    else:
        print(render_text(path_arg, info, stats, findings, verdict, counts))
    return 1 if verdict == "block" else 0


def build_parser():
    parser = argparse.ArgumentParser(
        prog="exactcase.py",
        description=(
            "Read-only audit of exact-case agreement in a git repository: "
            "tracked paths, disk spelling, textual references, and ref names."
        ),
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version="exactcase " + VERSION)
    sub = parser.add_subparsers(dest="command", metavar="command")
    check = sub.add_parser(
        "check",
        help="audit a repository",
        description="Audit a git repository for case-sensitivity hazards.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    check.add_argument("path", nargs="?", default=".", help="repository path (default: .)")
    mode = check.add_mutually_exclusive_group()
    mode.add_argument("--json", action="store_true", help="print findings as JSON")
    mode.add_argument("--quiet", action="store_true", help="print only the verdict line")
    check.add_argument(
        "--strict",
        action="store_true",
        help="accepted; currently equivalent to the default (any finding blocks), "
        "reserved for future warning-level findings",
    )
    check.add_argument(
        "--no-refs", action="store_true", help="skip the text reference scan (REF-CASE)"
    )
    return parser


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="backslashreplace")
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.command != "check":
        parser.print_help(sys.stderr)
        return 2
    return cmd_check(args)


if __name__ == "__main__":
    sys.exit(main())
