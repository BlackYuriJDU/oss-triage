"""All tests run offline. GitHub responses are synthetic."""
import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest.mock import Mock, patch

import pr_checks as cli


SHA = "a" * 40
URL = "https://github.com/example/widgets/pull/7"
JOB_URL = "https://github.com/example/widgets/actions/runs/23/job/45"


def job(name="test_success", result="SUCCESS", uid="check-1", status="COMPLETED"):
    return dict(__typename="CheckRun", id=uid, name=name, status=status,
                conclusion=result, detailsUrl=JOB_URL)


def page(*nodes, head=SHA, state="SUCCESS", total=None, after=None, commit=None):
    contexts = dict(totalCount=len(nodes) if total is None else total,
                    pageInfo=dict(hasNextPage=after is not None, endCursor=after),
                    nodes=list(nodes))
    rollup = None if state is None else dict(state=state, contexts=contexts)
    node = dict(commit=dict(oid=commit or head, statusCheckRollup=rollup))
    pr = dict(url=URL, headRefOid=head, commits=dict(nodes=[node]))
    return {"repository": {"pullRequest": pr}}


def invoke(*args):
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        status = cli.main(["--json", *args])
    return status, json.loads(stdout.getvalue())


class SnapshotTests(unittest.TestCase):
    def check(self, *pages, args=()):
        with patch.object(cli, "graphql", side_effect=pages) as api:
            code, report = invoke("pr", "example/widgets#7", *args)
        self.calls = api.call_args_list
        return code, report

    def test_green_with_matrix_and_classic_status_on_next_page(self):
        classic = dict(__typename="StatusContext", id="s1", context="coverage",
                       state="SUCCESS", targetUrl="https://external.test/?key=secret")
        first = page(job("test (3.9)"), total=2, after="next")
        last = page(classic, total=2)
        code, r = self.check(first, last, args=("--sha", "AAAAAAA", "--require",
                                               "coverage", "--require", "test (3.9)"))
        self.assertEqual((code, r["decision"], r["head"]), (0, "PASS", SHA))
        self.assertEqual(len(r["jobs"]), 2)
        self.assertIn(JOB_URL, [j["url"] for j in r["jobs"]])
        self.assertNotIn("secret", json.dumps(r))
        self.assertEqual(self.calls[1].args[1]["cursor"], "next")

    def test_moved_head_stops_before_next_page(self):
        code, r = self.check(page(job(), total=2, after="next"), args=("--sha", "b" * 7))
        self.assertEqual((code, r["error"], r["head"]), (3, "HEAD_MOVED", SHA))
        self.assertNotIn("jobs", r)
        self.assertEqual(len(self.calls), 1)

    def test_cannot_mix_commits_or_pages(self):
        start = page(job(), total=2, after="1")
        second = job("lint", uid="check-2")
        for pages in [(page(job(), commit="b" * 40),),
                      (start, page(second, head="b" * 40, total=2)),
                      (start, page(second, total=2, state="PENDING")),
                      (start, page(job(), total=2)),  # repeated ID
                      (start, page(second, total=2, after="1")),
                      (start, page(second, total=3)),
                      (page(job(), total=2),)]:
            with self.subTest(pages=pages):
                code, r = self.check(*pages)
                self.assertEqual(code, 1)
                self.assertNotIn("jobs", r)

    def test_empty_is_unknown(self):
        for p in (page(), page(state=None)):
            code, r = self.check(p)
            self.assertEqual((code, r["decision"]), (2, "UNKNOWN"))

    def test_exact_names_do_not_match_substrings(self):
        code, r = self.check(page(job("test_success_alt")), args=("--require", "test_success"))
        self.assertEqual((code, r["missing"]), (2, ["test_success"]))

    def test_matrix_can_be_checked_without_retyping_full_labels(self):
        group = [job(f"test (3.9, {i})", uid=str(i)) for i in range(3)]
        args = ("--expect-prefix", "test (3.9,", "3", "--require", "test_success")
        code, r = self.check(page(*group, job(), job("test (3.10, 1)", uid="other")),
                             args=args)
        self.assertEqual(code, 0)
        self.assertEqual(sum(j["required"] for j in r["jobs"]), 4)
        self.assertEqual(r["groups"], [
            {"prefix": "test (3.9,", "expected": 3, "matched": 3, "distinct": 3}
        ])
        for jobs in (group[:2], group + [job("test (3.9, 4)", uid="4")],
                     group[:2] + [job(group[0]["name"], uid="repeat")]):
            with self.subTest(jobs=jobs):
                code, r = self.check(page(*jobs, job()), args=args)
                self.assertEqual((code, r["decision"]), (2, "UNKNOWN"))

    def test_text_marks_each_mismatched_prefix_group(self):
        group = [job(f"test (3.9, {i})", uid=str(i)) for i in range(3)]
        args = ("--expect-prefix", "test (3.9,", "3")
        cases = [
            (group, "3 matched, 3 distinct, 3 expected"),
            (group + [job("test (3.9, 4)", uid="4")],
             "4 matched, 4 distinct, 3 expected  MISMATCH: 1 more than expected"),
            (group[:2], "2 matched, 2 distinct, 3 expected  MISMATCH: 1 fewer than expected"),
            (group + [job(group[0]["name"], uid="repeat")],
             "4 matched, 3 distinct, 3 expected  MISMATCH: 1 duplicate"),
            (group[:2] + [job(group[0]["name"], uid="repeat")],
             "3 matched, 2 distinct, 3 expected  MISMATCH: 1 duplicate, 1 fewer than expected"),
        ]
        for jobs, expected in cases:
            with self.subTest(expected=expected):
                out = io.StringIO()
                with patch.object(cli, "graphql", side_effect=[page(*jobs)]), \
                        contextlib.redirect_stdout(out):
                    code = cli.main(["pr", "example/widgets#7", *args])
                line = next(l for l in out.getvalue().splitlines() if "matched," in l)
                self.assertEqual(line, "  'test (3.9,'  " + expected)
                self.assertEqual(code, 0 if expected.endswith("3 expected") else 2)
                self.assertEqual("MISMATCH" in line, code == 2)

    def test_invalid_matrix_count_is_rejected_before_network(self):
        for prefix, value in [("", "0"), (" ", "1"), ("test", "-1"), ("test", "3.0")]:
            code, r = self.check(args=("--expect-prefix", prefix, value))
            self.assertEqual((code, r["error"], self.calls), (1, "USAGE", []))

    def test_no_terminal_escape_or_untrusted_detail_link(self):
        bad = job("test\x1b[2J")
        code, r = self.check(page(bad))
        self.assertEqual(code, 1)
        self.assertNotIn("\x1b", str(r))
        for url in [JOB_URL + "?secret=1", JOB_URL.replace("github.com", "github.com.example"),
                    "javascript:alert(2)", "https://github.com/user/../actions/runs/1"]:
            record = job()
            record["detailsUrl"] = url
            code, r = self.check(page(record))
            self.assertEqual(code, 0)
            self.assertIsNone(r["jobs"][0]["url"])

    def test_same_name_different_runs_do_not_hide_failure(self):
        code, r = self.check(page(job(), job(result="CANCELLED", uid="two")),
                             args=("--require", "test_success"))
        self.assertEqual((code, r["decision"], len(r["jobs"])), (2, "FAIL", 2))
        self.assertEqual(r["jobs"][0]["result"], "CANCELLED")

    def test_failure_outside_selection_is_still_visible(self):
        code, r = self.check(page(job(), job("lint", "FAILURE", "two")),
                             args=("--require", "test_success"))
        self.assertEqual((code, r["decision"]), (2, "FAIL"))

    def test_incomplete_and_nonpassing_jobs(self):
        for status, result, expected in [
            ("QUEUED", None, "WAIT"), ("IN_PROGRESS", None, "WAIT"),
            ("WAITING", None, "WAIT"), ("COMPLETED", None, "UNKNOWN"),
            ("COMPLETED", "SKIPPED", "UNKNOWN"), ("COMPLETED", "NEUTRAL", "UNKNOWN"),
            ("COMPLETED", "TIMED_OUT", "FAIL"), ("COMPLETED", "ACTION_REQUIRED", "FAIL"),
            ("NEW_STATE", "SUCCESS", "UNKNOWN"), ("COMPLETED", "NEW_VALUE", "UNKNOWN")
        ]:
            with self.subTest(status=status, result=result):
                code, r = self.check(page(job(result=result, status=status)))
                self.assertEqual((code, r["decision"]), (2, expected))

    def test_rollup_can_block_success(self):
        for state, decision in [("FAILURE", "FAIL"), ("PENDING", "WAIT"),
                                ("UNRECOGNIZED", "UNKNOWN")]:
            code, r = self.check(page(job(), state=state))
            self.assertEqual((code, r["decision"]), (2, decision))

    def test_classic_status_error(self):
        ctx = dict(__typename="StatusContext", id="old", context="build",
                   state="ERROR", targetUrl=None)
        code, r = self.check(page(ctx))
        self.assertEqual((code, r["decision"]), (2, "FAIL"))

    def test_null_contexts_cannot_turn_green(self):
        for p in [page(None), page({"id": "x", "__typename": "Other"}),
                  {"repository": None}, page(job(name=""))]:
            code, r = self.check(p)
            self.assertEqual(code, 1)
            self.assertNotIn("jobs", r)


class InterfaceTests(unittest.TestCase):
    def test_demo_and_query_are_offline(self):
        with patch.object(cli, "graphql", side_effect=AssertionError):
            self.assertEqual(invoke("doctor", "--demo")[1]["auth"], "not_required")
            code, r = invoke("--demo", "pr", "--require", "test_success")
            self.assertEqual((code, r["demo"]), (2, True))
            code, r = invoke("query", URL)
            self.assertEqual((code, r["variables"]["number"]), (0, 7))
            self.assertTrue(r["query"].startswith("query "))
            self.assertNotIn("mutation", r["query"])

    def test_query_help_does_not_offer_demo(self):
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit) as done:
            cli.parse(["query", "--help"])
        self.assertEqual(done.exception.code, 0)
        self.assertIn("usage: oss-triage query [-h] [--json] target", stdout.getvalue())
        self.assertNotIn("--demo", stdout.getvalue())
        with patch.object(cli, "graphql", side_effect=AssertionError):
            for args in [("query", "--demo", "example/widgets#7"),
                         ("--demo", "query", "example/widgets#7")]:
                with self.subTest(args=args):
                    code, r = invoke(*args)
                    self.assertEqual((code, r["error"]), (1, "USAGE"))
                    self.assertEqual(r["message"], "Check command arguments with oss-triage query --help.")
            code, r = invoke("query", "example/widgets#7")
            self.assertEqual((code, r["variables"]["number"]), (0, 7))
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), self.assertRaises(SystemExit):
            cli.parse(["brief", "--help"])
        self.assertIn("--demo", stdout.getvalue())

    def test_conversation_comment_link_resolves_to_the_pr(self):
        for target in [URL + "#issuecomment-123", URL + "/#issuecomment-123"]:
            with self.subTest(target=target):
                self.assertEqual(cli.resolve(target), dict(owner="example", repo="widgets", number=7))
        with patch.object(cli, "graphql", side_effect=AssertionError):
            code, r = invoke("query", URL + "#issuecomment-123")
        self.assertEqual((code, r["variables"]), (0, dict(owner="example", repo="widgets", number=7)))
        self.assertNotIn("issuecomment", json.dumps(r))
        for target in [URL + "#issuecomment-", URL + "#issuecomment-42x", URL + "#discussion_r1",
                       URL + "#issuecomment-0", URL + "/files#issuecomment-1",
                       URL + "?x=1#issuecomment-1", URL + "#issuecomment-1#issuecomment-2",
                       URL.replace("github.com", "github.com.evil") + "#issuecomment-1",
                       "example/widgets#7#issuecomment-1"]:
            with self.subTest(target=target), self.assertRaises(cli.Problem) as bad:
                cli.resolve(target)
            self.assertEqual(bad.exception.report["error"], "INVALID_PR")

    def test_invalid_arguments_do_not_access_network_or_echo_tokens(self):
        with patch.object(cli, "graphql", side_effect=AssertionError):
            for args in [("pr", URL.replace("github.com", "github.com.evil")),
                         ("pr", "https://github.com/user/../pull/7"),
                         ("pr", "secret", "--sha", SHA), ("pr", URL, "--sha", "123"),
                         ("pr", URL, "--require", "  "), ("pr", "--api-key", "secret"),
                         ("pr", URL, "--demo"), ("pr",)]:
                with self.subTest(args=args):
                    code, r = invoke(*args)
                    self.assertEqual(code, 1)
                    self.assertNotIn("secret", json.dumps(r))

    def test_invalid_subcommand_argument_points_to_its_help(self):
        with patch.object(cli, "graphql", side_effect=AssertionError):
            for args, hint in [(("inbox", "--demo", "--limit", "many"), "oss-triage inbox"),
                               (("inbox", "--demo", "--limit"), "oss-triage inbox"),
                               (("repo", "--demo", "--limit", "secret"), "oss-triage repo"),
                               (("pr", URL, "--sha"), "oss-triage pr"),
                               (("brief", URL, "--sha"), "oss-triage brief"),
                               ((URL, "--sha"), "oss-triage"),
                               (("--limit", "secret"), "oss-triage")]:
                with self.subTest(args=args):
                    code, r = invoke(*args)
                    self.assertEqual((code, set(r)), (1, {"error", "message"}))
                    self.assertEqual(r["error"], "USAGE")
                    self.assertEqual(r["message"], f"Check command arguments with {hint} --help.")
                    self.assertNotIn("secret", r["message"])
                    self.assertNotIn("many", r["message"])
            with patch.object(cli, "PROGRAM", "oss-triage-checks"):
                code, r = invoke("inbox", "--demo", "--limit", "many")
            self.assertEqual(r["message"],
                             "Check command arguments with oss-triage-checks inbox --help.")

    def test_requests_have_fixed_host_and_graphql_variables(self):
        answer = Mock(returncode=0, stdout=json.dumps({"data": page(job())}))
        with patch.object(cli.subprocess, "run", return_value=answer) as run:
            self.assertEqual(invoke("pr", URL)[0], 0)
        cmd = run.call_args.args[0]
        self.assertEqual(cmd[:5], ["gh", "api", "graphql", "--hostname", "github.com"])
        self.assertIn("number=7", cmd)
        self.assertIn("owner=example", cmd)
        self.assertNotIn("mutation", " ".join(cmd))
        self.assertFalse(run.call_args.kwargs.get("shell"))
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_partial_data_or_cli_failure_stays_private(self):
        for answer in [Mock(returncode=1, stderr="secret"),
                       Mock(returncode=0, stdout="secret"),
                       Mock(returncode=0, stdout=json.dumps({"errors": [{"message": "secret"}],
                                                             "data": page(job())}))]:
            with patch.object(cli.subprocess, "run", return_value=answer):
                code, r = invoke("pr", URL)
                self.assertEqual(code, 1)
                self.assertNotIn("secret", json.dumps(r))

    def test_doctor_preserves_diagnostics_without_exposing_viewer_response(self):
        cases = [({"viewer": None}, 1), ({}, 1), ({"viewer": {}}, 1),
                 ({"viewer": "invalid"}, 1), ({"viewer": {"login": "alice"}}, 0)]
        for data, expected_code in cases:
            with self.subTest(data=data), patch.dict(os.environ, {"GH_TOKEN": "fake-token"}, clear=True), \
                    patch.object(cli, "graphql", return_value=dict(data, private="raw-marker")), \
                    contextlib.redirect_stderr(io.StringIO()) as stderr:
                code, report = invoke("doctor")
                self.assertEqual(code, expected_code)
                self.assertEqual(report["version"], cli.VERSION)
                self.assertEqual(report["python"], sys.version.split()[0])
                self.assertEqual(report["auth"], "env")
                self.assertNotIn("fake-token", json.dumps(report))
                self.assertNotIn("raw-marker", json.dumps(report))
                self.assertEqual(stderr.getvalue(), "")
                if expected_code == 0:
                    self.assertEqual(report["login"], "alice")
                    self.assertIs(report["authenticated"], True)
                else:
                    self.assertEqual(report["error"], "NO_VIEWER")
                    self.assertIsNone(report["authenticated"])

    def test_doctor_missing_or_timed_out(self):
        for err in [FileNotFoundError(), subprocess.TimeoutExpired("secret", 5)]:
            with patch.dict(os.environ, {"GH_TOKEN": "secret"}), \
                    patch.object(cli.subprocess, "run", side_effect=err):
                code, r = invoke("doctor")
                self.assertEqual(code, 1)
                self.assertNotIn("secret", json.dumps(r))


if __name__ == "__main__":
    unittest.main()
