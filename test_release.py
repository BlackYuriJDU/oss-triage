"""Offline checks for the public entry points and the packaged command contract."""

import json
from contextlib import redirect_stdout
from io import BytesIO, StringIO
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import build_release
import pr_checks as cli
from test_brief import REF, response
from test_checks import invoke, job


ROOT = Path(__file__).resolve().parent


class ReleaseTests(unittest.TestCase):
    def run_offline(self, *args, launcher=None, expected=0):
        cmd = ([str(ROOT / launcher)] if launcher else
               [sys.executable, "-IB", str(ROOT / "pr_checks.py")])
        env = dict(os.environ, GH_PROMPT_DISABLED="1")
        for token in ("GH_TOKEN", "GITHUB_TOKEN"):
            env.pop(token, None)
        proc = subprocess.run(cmd + list(args), cwd=ROOT.parent, env=env,
                              capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, expected, proc.stderr or proc.stdout)
        self.assertEqual(proc.stderr, "")
        return proc.stdout

    def test_release_version_matches_doctor_and_changelog(self):
        self.assertRegex(cli.VERSION, r"^\d+\.\d+\.\d+$")
        self.assertIn("## " + cli.VERSION, (ROOT / "CHANGELOG.md").read_text(encoding="utf-8"))
        self.assertTrue(self.run_offline("--version").strip().endswith(cli.VERSION))
        report = json.loads(self.run_offline("doctor", "--demo", "--json"))
        self.assertEqual((report["version"], report["auth"]), (cli.VERSION, "not_required"))

    @unittest.skipUnless(os.name == "posix", "Shell launchers require a POSIX shell.")
    def test_launchers_work_outside_checkout(self):
        for name in ("oss-triage", "oss-triage-checks"):
            with self.subTest(name=name):
                self.assertTrue((ROOT / name).is_file(), name)
                self.assertIn("brief", self.run_offline("--help", launcher=name))
                data = json.loads(self.run_offline("--json", "--demo", launcher=name, expected=2))
                self.assertEqual(data["actions"], ["RESOLVE_CONFLICT", "REVIEW_REQUESTED"])
                self.assertEqual(data["ci"], "PASS")

    def test_offline_summary_is_the_example_in_readme(self):
        result = self.run_offline("--demo", expected=2).strip()
        self.assertEqual(len(result.splitlines()), 1)
        self.assertIn(result, (ROOT / "README.md").read_text(encoding="utf-8"))

    def test_ci_demo_suggests_all_only_when_passing_checks_are_hidden(self):
        passing_check = "test (3.9, 1.10, 2)"
        default = self.run_offline("pr", "--demo", expected=2)
        self.assertEqual(default.count("--all"), 1)
        self.assertNotIn(passing_check, default)

        for flags in (("--all",), ("--require", passing_check)):
            with self.subTest(flags=flags):
                output = self.run_offline("pr", "--demo", *flags, expected=2)
                self.assertIn(passing_check, output)
                self.assertNotIn("--all", output)

    def test_ci_report_with_no_passing_checks_does_not_suggest_all(self):
        url, head, _, _ = cli.demo_snapshot()[0]
        source = (url, head, "FAILURE", [job("lint", "FAILURE")])
        output = StringIO()
        with patch.object(cli, "demo_snapshot", return_value=(source, None)), redirect_stdout(output):
            self.assertEqual(cli.main(["pr", "--demo"]), 2)
        self.assertIn("0 passed", output.getvalue())
        self.assertIn("lint", output.getvalue())
        self.assertNotIn("--all", output.getvalue())

    def test_offline_diff_matches_readme_and_both_launchers(self):
        summary = self.run_offline("diff", "--demo", expected=2).strip()
        self.assertIn(summary, (ROOT / "README.md").read_text(encoding="utf-8"))
        self.assertEqual(len(summary.splitlines()), 3)
        if os.name == "posix":
            for launcher in ("oss-triage", "oss-triage-checks"):
                with self.subTest(launcher=launcher):
                    result = self.run_offline("diff", "--demo", launcher=launcher, expected=2)
                    self.assertEqual(result.strip(), summary)
        with tempfile.TemporaryDirectory() as folder:
            missing = str(Path(folder) / "SECRET.json")
            error = self.run_offline("diff", "--json", missing, "-", expected=1)
        self.assertNotIn("SECRET", error)
        self.assertEqual(json.loads(error)["error"], "INVALID_REPORT")

    def test_queue_demo_is_standalone_and_actionable(self):
        result = self.run_offline("repo", "--demo", expected=2)
        self.assertIn("4/4 open", result)
        self.assertIn("Compare #10 #8", result)
        self.assertIn("Matching failure annotation", result)
        self.assertIn("main now 3333333", result)
        data = json.loads(self.run_offline("repo", "--demo", "--limit", "1", "--json", expected=2))
        self.assertTrue(data["truncated"])
        self.assertEqual(data["shared_failures"], [])

    def test_json_errors_from_a_process_have_no_diagnostics_on_stdout(self):
        line = self.run_offline("--json", "https://other.example/secret", expected=1)
        self.assertEqual(len(line.splitlines()), 1)
        self.assertNotIn("secret", line)
        self.assertEqual(json.loads(line)["error"], "INVALID_PR")

    def test_skipped_and_neutral_checks_explain_a_green_rollup(self):
        sample = response(job(), job("docs", "SKIPPED", "two"),
                          job("platform", "NEUTRAL", "three"))
        with patch.object(cli, "graphql", return_value=sample):
            code, data = invoke(REF)
        self.assertEqual((code, data["ci"], data["rollup"]), (2, "UNKNOWN", "SUCCESS"))
        self.assertEqual((data["skipped"], data["neutral"]), (1, 1))
        self.assertEqual(data["actions"], ["VERIFY_CI"])
        line = cli.brief_line(data)
        self.assertIn("1 skipped", line)
        self.assertIn("1 neutral", line)
        self.assertNotIn("incomplete", line)

    def test_missing_results_alongside_skips_remain_incomplete(self):
        sample = response(job(result=None), job("docs", "SKIPPED", "two"))
        with patch.object(cli, "graphql", return_value=sample):
            code, data = invoke(REF)
        self.assertEqual((code, data["ci"]), (2, "UNKNOWN"))
        self.assertIn("incomplete", cli.brief_line(data))
        self.assertIn("1 skipped", cli.brief_line(data))

    def test_source_archive_is_reproducible_and_runs_without_git(self):
        packed = build_release.archive_bytes()
        self.assertEqual(packed, build_release.archive_bytes())
        with ZipFile(BytesIO(packed)) as archive:
            self.assertIsNone(archive.testzip())
            files = archive.namelist()
            self.assertEqual(len(files), len(set(files)))
            prefix = f"oss-triage-{cli.VERSION}/"
            for path in archive.infolist():
                self.assertTrue(path.filename.startswith(prefix))
                relative = path.filename[len(prefix):]
                self.assertNotIn("..", Path(relative).parts)
                self.assertFalse(Path(relative).is_absolute())
                self.assertEqual(archive.read(path), (ROOT / relative).read_bytes())
                self.assertEqual(bool(path.external_attr >> 16 & 0o111),
                                 relative in {"oss-triage", "oss-triage-checks"})
            for name in ("LICENSE", "pr_checks.py", "README.md", "build_release.py", "test_queue.py",
                         "install.py", "test_install.py", "triage-queue.png", "CASES.md"):
                self.assertIn(prefix + name, files)
            with tempfile.TemporaryDirectory() as folder:
                archive.extractall(folder)
                result = subprocess.run([sys.executable, "-IB", "pr_checks.py", "--demo", "--json"],
                                        cwd=Path(folder) / build_release.NAME,
                                        capture_output=True, timeout=10)
                self.assertEqual(result.returncode, 2)
                self.assertIn("RESOLVE_CONFLICT", json.loads(result.stdout)["actions"])

    def test_build_preserves_existing_different_artifacts(self):
        with tempfile.TemporaryDirectory() as folder:
            target = Path(folder) / "existing.zip"
            build_release.write_once(target, b"first")
            build_release.write_once(target, b"first")
            with self.assertRaises(SystemExit):
                build_release.write_once(target, b"different")
            self.assertEqual(target.read_bytes(), b"first")


class ReleaseOutputTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name)
        self.dist = root / "dist"
        self.dist.mkdir()
        self.archive = self.dist / (build_release.NAME + ".zip")
        self.checksum = self.archive.with_suffix(".zip.sha256")
        for name, value in (("ROOT", root), ("FILES", ())):
            patcher = patch.object(build_release, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_conflict_in_either_output_leaves_the_other_absent(self):
        for conflict in (self.archive, self.checksum):
            with self.subTest(name=conflict.name):
                conflict.write_bytes(b"existing")
                with self.assertRaisesRegex(SystemExit, "Refusing to overwrite"):
                    build_release.main()
                self.assertEqual(list(self.dist.iterdir()), [conflict])
                self.assertEqual(conflict.read_bytes(), b"existing")
                conflict.unlink()

    @unittest.skipUnless(os.name == "posix", "Requires symlinks")
    def test_dangling_checksum_symlink_prevents_zip_creation(self):
        self.checksum.symlink_to(self.dist / "missing")
        with self.assertRaisesRegex(SystemExit, "Refusing to overwrite"):
            build_release.main()
        self.assertTrue(self.checksum.is_symlink())
        self.assertEqual(list(self.dist.iterdir()), [self.checksum])

    def test_checksum_directory_prevents_zip_creation(self):
        self.checksum.mkdir()
        with self.assertRaisesRegex(SystemExit, "Refusing to overwrite"):
            build_release.main()
        self.assertEqual(list(self.dist.iterdir()), [self.checksum])

    def test_matching_outputs_can_be_reused_or_completed(self):
        with patch("builtins.print"):
            build_release.main()
            expected = {path: path.read_bytes() for path in (self.archive, self.checksum)}
            for missing in (None, self.checksum, self.archive):
                with self.subTest(missing=missing):
                    if missing is not None:
                        missing.unlink()
                    build_release.main()
                    for path, content in expected.items():
                        self.assertEqual(path.read_bytes(), content)


class MissingInputTests(unittest.TestCase):
    """A source checkout missing one listed file fails with a short error."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        (self.root / "present.txt").write_text("kept\n", encoding="utf-8")
        self.files = ("present.txt", "docs/missing.md")

    def test_missing_input_is_named_before_any_output(self):
        with patch.object(build_release, "ROOT", self.root), \
                patch.object(build_release, "FILES", self.files), \
                self.assertRaises(SystemExit) as done:
            build_release.main()
        message = str(done.exception.code)
        self.assertIn("docs/missing.md", message)
        self.assertNotIn(str(self.root), message)
        self.assertFalse((self.root / "dist").exists())

    def test_command_line_reports_missing_input_without_traceback(self):
        script = ("import sys; from pathlib import Path; sys.path.insert(0, sys.argv[1]); "
                  "import build_release as b; b.ROOT = Path(sys.argv[2]); "
                  "b.FILES = tuple(sys.argv[3:]); b.main()")
        proc = subprocess.run([sys.executable, "-IB", "-c", script, str(ROOT), str(self.root),
                               *self.files], capture_output=True, text=True, timeout=10)
        self.assertEqual(proc.returncode, 1)
        self.assertEqual(proc.stdout, "")
        self.assertNotIn("Traceback", proc.stderr)
        self.assertIn("docs/missing.md", proc.stderr)
        self.assertNotIn(str(self.root), proc.stderr)
        self.assertLessEqual(len(proc.stderr.strip().splitlines()), 2)
        self.assertFalse((self.root / "dist").exists())

    @unittest.skipUnless(os.name == "posix", "Requires symlinks")
    def test_symlinked_input_is_still_refused(self):
        (self.root / "link.txt").symlink_to(self.root / "present.txt")
        with patch.object(build_release, "ROOT", self.root), \
                patch.object(build_release, "FILES", ("present.txt", "link.txt")), \
                self.assertRaises(SystemExit) as done:
            build_release.main()
        self.assertIn("link.txt", str(done.exception.code))
        self.assertNotIn("missing", str(done.exception.code).lower())
        self.assertFalse((self.root / "dist").exists())


if __name__ == "__main__":
    unittest.main()
