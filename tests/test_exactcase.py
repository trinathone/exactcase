#!/usr/bin/env python3
"""Tests for exactcase.py. Standard library only, real git repositories in temp
directories, no network. Run: python3 -m unittest discover -s tests
"""

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(os.path.dirname(HERE), "exactcase.py")

NFC_NAME = "café.txt"
NFD_NAME = "café.txt"


def clean_env(home):
    env = dict(os.environ)
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_CONFIG_GLOBAL"] = os.devnull
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["HOME"] = home
    env.pop("GIT_DIR", None)
    env.pop("GIT_WORK_TREE", None)
    return env


class RepoTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="exactcase-test-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = clean_env(self.tmp)
        self.env["GIT_CEILING_DIRECTORIES"] = self.tmp
        self.repo = os.path.join(self.tmp, "repo")

    # -- git and file helpers

    def git(self, *args, cwd=None):
        cmd = [
            "git",
            "-c", "user.email=test@example.com",
            "-c", "user.name=Test User",
            "-c", "init.defaultBranch=main",
            "-c", "commit.gpgsign=false",
        ] + list(args)
        proc = subprocess.run(
            cmd,
            cwd=cwd or self.repo,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        if proc.returncode != 0:
            self.fail("git %s failed: %s" % (" ".join(args), proc.stderr.decode("utf-8", "replace")))
        return proc.stdout.decode("utf-8", "replace")

    def write(self, rel, content):
        full = os.path.join(self.repo, rel)
        os.makedirs(os.path.dirname(full), exist_ok=True)
        data = content.encode("utf-8") if isinstance(content, str) else content
        with open(full, "wb") as fh:
            fh.write(data)

    def make_repo(self, files):
        os.makedirs(self.repo, exist_ok=True)
        self.git("init", "-q")
        for rel, content in files.items():
            self.write(rel, content)
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "init")
        return self.repo

    # -- CLI helpers

    def run_cli(self, *args, path=None):
        cmd = [sys.executable, SCRIPT, "check"]
        cmd += list(args)
        cmd.append(path if path is not None else self.repo)
        proc = subprocess.run(
            cmd,
            cwd=self.tmp,
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        return proc.returncode, proc.stdout.decode("utf-8"), proc.stderr.decode("utf-8")

    def report(self, *args):
        rc, out, err = self.run_cli("--json", *args)
        self.assertEqual(err, "")
        return rc, json.loads(out)

    def codes(self, doc):
        return [f["code"] for f in doc["findings"]]

    def assert_blocked_with(self, code, *args):
        rc, doc = self.report(*args)
        self.assertEqual(rc, 1)
        self.assertEqual(doc["verdict"], "block")
        self.assertIn(code, self.codes(doc))
        return doc

    def assert_clean(self, *args):
        rc, doc = self.report(*args)
        self.assertEqual(doc["findings"], [])
        self.assertEqual(doc["verdict"], "ok")
        self.assertEqual(rc, 0)
        return doc

    def finding(self, doc, code):
        return [f for f in doc["findings"] if f["code"] == code]


class TestCollisions(RepoTestCase):
    def test_clean_repo_ok_exit_zero(self):
        self.make_repo({"README.md": "# hello\n", "src/main.py": "print(1)\n"})
        rc, out, err = self.run_cli()
        self.assertEqual(rc, 0)
        self.assertIn("no findings", out)
        self.assertIn("verdict: ok (0 critical, 0 high)", out)
        self.assertEqual(err, "")

    def test_path_collision_pair(self):
        self.make_repo({"model/Candidate.mo": "record\n", "model/candidate.mo": "function\n"})
        doc = self.assert_blocked_with("PATH-COLLISION")
        f = self.finding(doc, "PATH-COLLISION")[0]
        self.assertEqual(f["severity"], "critical")
        self.assertEqual(f["paths"], ["model/Candidate.mo", "model/candidate.mo"])

    def test_dir_collision_src_vs_Src(self):
        self.make_repo({"Src/a.py": "a\n", "src/b.py": "b\n"})
        doc = self.assert_blocked_with("DIR-COLLISION")
        f = self.finding(doc, "DIR-COLLISION")[0]
        self.assertEqual(f["severity"], "critical")
        self.assertEqual(f["paths"], ["Src/", "src/"])

    def test_file_vs_dir_case_collision(self):
        self.make_repo({"docs": "plain file\n", "Docs/readme.md": "inside dir\n"})
        doc = self.assert_blocked_with("DIR-COLLISION")
        f = self.finding(doc, "DIR-COLLISION")[0]
        self.assertEqual(f["paths"], ["Docs/", "docs"])

    def test_normalization_collision_nfc_vs_nfd(self):
        self.make_repo({NFC_NAME: "one\n", NFD_NAME: "two\n"})
        doc = self.assert_blocked_with("NORMALIZATION-COLLISION")
        f = self.finding(doc, "NORMALIZATION-COLLISION")[0]
        self.assertEqual(f["severity"], "critical")
        self.assertEqual(sorted(f["paths"]), sorted([NFC_NAME, NFD_NAME]))
        self.assertNotIn("PATH-COLLISION", self.codes(doc))

    def test_branch_collision_feature_x(self):
        self.make_repo({"README.md": "hi\n"})
        self.git("branch", "Feature/x")
        self.git("branch", "feature/x")
        doc = self.assert_blocked_with("BRANCH-COLLISION")
        f = self.finding(doc, "BRANCH-COLLISION")[0]
        self.assertEqual(f["severity"], "high")
        self.assertEqual(
            f["paths"], ["refs/heads/Feature", "refs/heads/feature"]
        )
        self.assertEqual(len(self.finding(doc, "BRANCH-COLLISION")), 1)


class TestDiskDrift(RepoTestCase):
    def test_disk_drift_after_case_only_rename(self):
        self.make_repo({"src/Widget.js": "export const w = 1;\n"})
        os.rename(
            os.path.join(self.repo, "src", "Widget.js"),
            os.path.join(self.repo, "src", "widget.js"),
        )
        doc = self.assert_blocked_with("DISK-DRIFT")
        f = self.finding(doc, "DISK-DRIFT")[0]
        self.assertEqual(f["severity"], "high")
        self.assertEqual(f["tracked"], "src/Widget.js")
        self.assertEqual(f["paths"], ["src/Widget.js", "src/widget.js"])

    def test_no_drift_when_exact(self):
        self.make_repo({"src/Widget.js": "export const w = 1;\n"})
        doc = self.assert_clean()
        self.assertNotIn("DISK-DRIFT", self.codes(doc))


class TestReferences(RepoTestCase):
    def test_js_import_wrong_case(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        f = self.finding(doc, "REF-CASE")
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0]["file"], "src/app.js")
        self.assertEqual(f[0]["line"], 1)
        self.assertEqual(f[0]["reference"], "./header.js")
        self.assertEqual(f[0]["tracked"], "src/Header.js")
        self.assertEqual(f[0]["severity"], "high")

    def test_extensionless_import_wrong_case(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header';\n",
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        self.assertEqual(self.finding(doc, "REF-CASE")[0]["tracked"], "src/Header.js")

    def test_index_resolution_wrong_case(self):
        self.make_repo(
            {
                "lib/index.js": "module.exports = 1;\n",
                "app.js": "const lib = require('./Lib');\n",
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        f = self.finding(doc, "REF-CASE")[0]
        self.assertEqual(f["file"], "app.js")
        self.assertEqual(f["reference"], "./Lib")

    def test_markdown_image_wrong_case(self):
        self.make_repo(
            {
                "assets/Logo.png": b"\x89PNG\r\n\x1a\n\x00\x00",
                "README.md": "# Demo\n\n![logo](./assets/logo.png)\n",
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        f = self.finding(doc, "REF-CASE")[0]
        self.assertEqual(f["file"], "README.md")
        self.assertEqual(f["line"], 3)
        self.assertEqual(f["tracked"], "assets/Logo.png")

    def test_css_url_wrong_case(self):
        self.make_repo(
            {
                "img/Bg.png": b"\x89PNG\x00",
                "style.css": 'body { background: url("./img/bg.png"); }\n',
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        f = self.finding(doc, "REF-CASE")[0]
        self.assertEqual(f["file"], "style.css")
        self.assertEqual(f["tracked"], "img/Bg.png")

    def test_html_src_wrong_case(self):
        self.make_repo(
            {
                "images/Photo.jpg": b"\xff\xd8\xff\x00",
                "index.html": '<img src="images/photo.jpg">\n',
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        f = self.finding(doc, "REF-CASE")[0]
        self.assertEqual(f["file"], "index.html")
        self.assertEqual(f["tracked"], "images/Photo.jpg")

    def test_exact_case_reference_passes(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './Header.js';\nimport H2 from './Header';\n",
                "assets/Logo.png": b"\x89PNG\x00",
                "README.md": "![logo](./assets/Logo.png)\n",
                "index.html": '<img src="assets/Logo.png">\n',
            }
        )
        self.assert_clean()

    def test_external_and_fragment_refs_skipped(self):
        self.make_repo(
            {
                "docs/Guide.md": "# Guide\n",
                "README.md": (
                    "[a](https://example.com/DOCS/guide.md)\n"
                    "[b](#Guide)\n"
                    "[c](mailto:someone@example.com)\n"
                    "[d](//cdn.example.com/docs/guide.md)\n"
                ),
            }
        )
        self.assert_clean()

    def test_absolute_ref_skipped(self):
        self.make_repo(
            {
                "assets/Logo.png": b"\x89PNG\x00",
                "README.md": "![logo](/assets/logo.png)\n",
            }
        )
        self.assert_clean()

    def test_template_and_glob_refs_skipped(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": (
                    "const a = './header*.js';\n"
                    "const b = \"./head${name}.js\";\n"
                    "const c = './header[0-9].js';\n"
                ),
            }
        )
        self.assert_clean()

    def test_binary_file_skipped(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/blob.dat": b"\x00\x01\x02 import x from './header.js'\n",
                "ctrl.js": "import x from './src/header.js';\n",
            }
        )
        doc = self.assert_blocked_with("REF-CASE")
        files = {f["file"] for f in self.finding(doc, "REF-CASE")}
        self.assertEqual(files, {"ctrl.js"})

    def test_no_refs_skips_ref_case(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        doc = self.assert_clean("--no-refs")
        self.assertIsNone(doc["stats"]["text_files_scanned"])

    def test_no_refs_still_catches_collision(self):
        self.make_repo(
            {
                "model/Candidate.mo": "record\n",
                "model/candidate.mo": "function\n",
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        rc, doc = self.report("--no-refs")
        self.assertEqual(rc, 1)
        self.assertIn("PATH-COLLISION", self.codes(doc))
        self.assertNotIn("REF-CASE", self.codes(doc))


class TestOutputAndExit(RepoTestCase):
    def collision_repo(self):
        return self.make_repo({"model/Candidate.mo": "a\n", "model/candidate.mo": "b\n"})

    def test_json_structure_and_exit_code(self):
        self.collision_repo()
        rc, out, err = self.run_cli("--json")
        self.assertEqual(rc, 1)
        self.assertEqual(err, "")
        doc = json.loads(out)
        self.assertEqual(
            sorted(doc),
            ["counts", "findings", "info", "repo", "stats", "tool", "verdict", "version"],
        )
        self.assertEqual(doc["tool"], "exactcase")
        self.assertEqual(doc["verdict"], "block")
        self.assertEqual(doc["counts"]["critical"], 1)
        self.assertEqual(doc["counts"]["high"], 0)
        self.assertEqual(doc["counts"]["total"], 1)
        self.assertEqual(doc["counts"]["by_code"], {"PATH-COLLISION": 1})
        self.assertEqual(doc["stats"]["tracked_paths"], 2)
        f = doc["findings"][0]
        self.assertEqual(sorted(f), ["code", "message", "paths", "severity"])

    def test_quiet_prints_single_line(self):
        self.collision_repo()
        rc, out, _ = self.run_cli("--quiet")
        self.assertEqual(rc, 1)
        self.assertEqual(out, "verdict: block (1 critical, 0 high)\n")

    def test_quiet_clean_single_line(self):
        self.make_repo({"README.md": "hi\n"})
        rc, out, _ = self.run_cli("--quiet")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "verdict: ok (0 critical, 0 high)\n")

    def test_high_only_finding_blocks_by_default(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        rc, doc = self.report()
        self.assertEqual(rc, 1)
        self.assertEqual(doc["verdict"], "block")
        self.assertEqual(doc["counts"]["critical"], 0)
        self.assertEqual(doc["counts"]["high"], 1)

    def test_strict_accepted_and_equivalent(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        rc_default, out_default, _ = self.run_cli("--json")
        rc_strict, out_strict, _ = self.run_cli("--json", "--strict")
        self.assertEqual(rc_default, 1)
        self.assertEqual(rc_strict, 1)
        self.assertEqual(json.loads(out_default)["verdict"], "block")
        self.assertEqual(json.loads(out_strict)["verdict"], "block")

    def test_strict_on_clean_repo_ok(self):
        self.make_repo({"README.md": "hi\n"})
        rc, out, _ = self.run_cli("--strict", "--quiet")
        self.assertEqual(rc, 0)
        self.assertEqual(out, "verdict: ok (0 critical, 0 high)\n")

    def test_verdict_never_warn(self):
        self.make_repo(
            {
                "src/Header.js": "export default 1;\n",
                "src/app.js": "import Header from './header.js';\n",
            }
        )
        for args in ((), ("--strict",), ("--no-refs",)):
            rc, out, _ = self.run_cli("--json", *args)
            self.assertNotEqual(json.loads(out)["verdict"], "warn")

    def test_help_documents_strict_and_block(self):
        proc = subprocess.run(
            [sys.executable, SCRIPT, "check", "--help"],
            env=self.env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
        )
        text = proc.stdout.decode("utf-8")
        self.assertEqual(proc.returncode, 0)
        self.assertIn("--strict", text)
        self.assertIn("any finding", text)
        self.assertNotIn("warn (no blocking", text)

    def test_not_a_repo_exit_two(self):
        plain = os.path.join(self.tmp, "plain")
        os.makedirs(plain)
        rc, out, err = self.run_cli(path=plain)
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")
        self.assertIn("not a git repository", err)

    def test_missing_directory_exit_two(self):
        rc, out, err = self.run_cli(path=os.path.join(self.tmp, "nope"))
        self.assertEqual(rc, 2)
        self.assertIn("not a directory", err)

    def test_json_and_quiet_conflict_exit_two(self):
        self.make_repo({"README.md": "hi\n"})
        rc, out, err = self.run_cli("--json", "--quiet")
        self.assertEqual(rc, 2)
        self.assertEqual(out, "")

    def test_deterministic_output(self):
        self.make_repo(
            {
                "model/Candidate.mo": "a\n",
                "model/candidate.mo": "b\n",
                "Src/a.py": "a\n",
                "src/b.py": "b\n",
                "assets/Logo.png": b"\x89PNG\x00",
                "README.md": "![logo](./assets/logo.png)\n",
                NFC_NAME: "one\n",
                NFD_NAME: "two\n",
            }
        )
        self.git("branch", "Feature/x")
        self.git("branch", "feature/x")
        first = self.run_cli()
        second = self.run_cli()
        self.assertEqual(first, second)
        self.assertEqual(first[0], 1)
        json_first = self.run_cli("--json")
        json_second = self.run_cli("--json")
        self.assertEqual(json_first, json_second)

    def test_does_not_modify_repository(self):
        self.collision_repo()
        before = self.git("status", "--porcelain=v1") + self.git("rev-parse", "HEAD")
        self.run_cli()
        self.run_cli("--json")
        after = self.git("status", "--porcelain=v1") + self.git("rev-parse", "HEAD")
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
