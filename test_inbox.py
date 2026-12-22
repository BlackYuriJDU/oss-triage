"""My open pull requests across repositories. No network or credentials."""
import contextlib
import io
import unittest
from unittest.mock import patch

import pr_checks as cli
from test_checks import invoke, job
from test_queue import pull


def authored(repo, number=7, *jobs, **kwargs):
    pr = pull(number, *(jobs or [job()]), **kwargs)
    pr.update(repository={"nameWithOwner": repo}, author={"login": "dev"},
              updatedAt="2026-12-01T00:00:00Z", url=f"https://github.com/{repo}/pull/{number}")
    return pr


def page(*prs, total=None, cursor=None, viewer="dev"):
    prs = dict(nodes=list(prs), totalCount=len(prs) if total is None else total,
               pageInfo=dict(hasNextPage=cursor is not None, endCursor=cursor))
    return {"viewer": {"login": viewer, "pullRequests": prs}}


class InboxTests(unittest.TestCase):
    def test_only_abbreviates_titles_over_80_in_text(self):
        prefix = "a" * 78 + "é"
        for suffix, shown in (("", ""), ("猫", "猫"), ("猫!", "…")):
            with self.subTest(suffix=suffix):
                pr = authored("a/lib", 9, isDraft=True)
                pr["title"] = prefix + suffix
                with patch.object(cli, "graphql", return_value=page(pr)):
                    _, report = invoke("inbox")
                item, = report["groups"]["draft"]
                self.assertEqual(item["title"], pr["title"])
                output = io.StringIO()
                with contextlib.redirect_stdout(output):
                    cli.render(report)
                head = pr["headRefOid"][:7]
                self.assertIn(f"  a/lib#9 @{head} · {prefix}{shown}", output.getvalue().splitlines())

    def test_equal_numbers_and_branch_names_are_scoped_per_repository(self):
        review = authored("a/lib", reviewDecision="REVIEW_REQUIRED")
        review["reviewRequests"]["totalCount"] = 1
        fix = authored("b/lib", mergeable="CONFLICTING", mergeStateStatus="DIRTY")
        fix["baseRef"]["target"]["oid"] = "c" * 40
        pages = [page(review, total=2, cursor="more"), page(fix, total=2)]
        with patch.object(cli, "QUEUE_PAGE", 1), patch.object(cli, "graphql", side_effect=pages * 2) as api:
            code, report = invoke("inbox")
        self.assertEqual(code, 2, report)
        self.assertEqual(report["viewer"], "dev")
        self.assertEqual(report["scanned"], 2)
        self.assertFalse(report["truncated"])
        self.assertEqual(report["groups"]["author"][0]["repository"], "b/lib")
        self.assertEqual(report["groups"]["waiting"][0]["repository"], "a/lib")
        self.assertEqual(api.call_count, 4)
        self.assertEqual(api.call_args_list[1].args[1], {"size": 1, "cursor": "more"})
        self.assertNotIn("checkSuites", api.call_args.args[0])
        self.assertIn("UPDATED_AT", api.call_args.args[0])
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            cli.render(report)
        self.assertLess(text.getvalue().index("b/lib#7"), text.getvalue().index("a/lib#7"))
        self.assertIn("Resolve conflicts", text.getvalue())
        self.assertIn(fix["url"], text.getvalue())

    def test_routes_actions_without_guessing_merge_readiness(self):
        prs = [authored("a/lib", 1, job(result="FAILURE"), state="FAILURE"),
               authored("a/lib", 2, isDraft=True),
               authored("a/lib", 3, mergeStateStatus="BLOCKED"),
               authored("a/lib", 4, job(result=None, status="IN_PROGRESS"), state="PENDING"),
               authored("a/lib", 5, reviewDecision="REVIEW_REQUIRED")]
        with patch.object(cli, "graphql", return_value=page(*prs)):
            code, report = invoke("inbox")
        self.assertEqual(code, 2)
        self.assertEqual({k: [i["number"] for i in v] for k, v in report["groups"].items()},
                         {"author": [5], "investigate": [1], "maintainer": [3],
                          "waiting": [4], "draft": [2]})

    def test_refuses_moved_or_untrusted_rows(self):
        before = authored("a/lib")
        for change in (dict(headRefOid="c" * 40), dict(baseRefName="other"),
                       dict(baseRef=None), dict(updatedAt="2026-12-02T00:00:00Z"),
                       dict(author={"login": "somebody"}), dict(url="https://example.org/secret"),
                       dict(repository={"nameWithOwner": "b/lib"})):
            with self.subTest(change=change), patch.object(
                    cli, "graphql", side_effect=[page(before), page(dict(before, **change))]):
                code, report = invoke("inbox")
                self.assertEqual(code, 1)
                self.assertNotIn("groups", report)
                self.assertNotIn("secret", str(report))
        for changed in (page(), page(before, viewer="another"), page(before, before)):
            with patch.object(cli, "graphql", side_effect=[page(before), changed]):
                self.assertEqual(invoke("inbox")[0], 1)

    def test_limit_and_empty_account(self):
        data = page(authored("a/lib"), total=30, cursor="next")
        with patch.object(cli, "graphql", return_value=data) as api:
            code, report = invoke("inbox", "--limit", "1")
        self.assertEqual(code, 2)
        self.assertEqual(api.call_count, 2)
        self.assertEqual(api.call_args.args[1], {"size": 1})
        self.assertTrue(report["truncated"])
        with patch.object(cli, "graphql", return_value=page()):
            code, report = invoke("inbox")
        self.assertEqual(code, 0)
        self.assertEqual(report["total"], 0)

    def test_inbox_shows_evidence_and_keeps_input_out_of_terminal_controls(self):
        pr = authored("a/lib", 3, job(result="SKIPPED"))
        pr["title"] = "New\x1b[31m title\u202e"
        pr["reviewThreads"] = dict(totalCount=1, pageInfo={"hasNextPage": False}, nodes=[
            dict(id="r", isResolved=False, isOutdated=False,
                 comments={"nodes": [{"url": pr["url"] + "#discussion_r23"}]})])
        other = authored("b/lib", state=None)
        out = io.StringIO()
        with patch.object(cli, "graphql", return_value=page(pr, other)), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["inbox"]), 2)
        text = out.getvalue()
        self.assertIn("1 skipped", text)
        self.assertIn("no checks", text)
        self.assertIn(pr["url"] + "#discussion_r23", text)
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)

    def test_fail_line_separates_failed_from_cancelled_jobs(self):
        def ci_lines(*jobs):
            pr = authored("a/lib", 3, *jobs)
            out = io.StringIO()
            with patch.object(cli, "graphql", return_value=page(pr)), \
                    contextlib.redirect_stdout(out):
                cli.main(["inbox"])
            return [line.strip() for line in out.getvalue().splitlines() if " · CI " in line]

        mixed = ci_lines(job("lint", "FAILURE", "c1"), job("test", "CANCELLED", "c2"))
        self.assertEqual(len(mixed), 1)
        self.assertIn("CI FAIL (1 failed, 1 cancelled) · ", mixed[0])
        only_cancelled = ci_lines(job("test", "CANCELLED", "c2"))
        self.assertIn("CI FAIL (1 cancelled) · ", only_cancelled[0])
        only_failed = ci_lines(job("lint", "FAILURE", "c1"), job("test", "FAILURE", "c2"))
        self.assertIn("CI FAIL (2 failed) · ", only_failed[0])
        passing = ci_lines(job())
        self.assertNotIn("(", passing[0].split(" · CI ")[1].split(" · ")[0])

    def test_status_line_shows_a_moved_base_tip_only(self):
        def status(base_ref, oid="2" * 40):
            pr = authored("a/lib", 3, job(), baseRefOid=oid, baseRef=base_ref)
            out = io.StringIO()
            with patch.object(cli, "graphql", return_value=page(pr)), \
                    contextlib.redirect_stdout(out):
                cli.main(["inbox"])
            lines = [line.strip() for line in out.getvalue().splitlines() if " · CI " in line]
            self.assertEqual(len(lines), 1)
            return lines[0]

        moved = status({"target": {"oid": "3" * 40}})
        self.assertTrue(moved.endswith(" | base 2222222 · main now 3333333"), moved)
        self.assertNotIn("base ", status({"target": {"oid": "2" * 40}}))
        self.assertNotIn("base ", status(None))
        # Tips sharing the first seven characters are shown wide enough to differ.
        shared = status({"target": {"oid": "1234567b" + "0" * 32}}, oid="1234567a" + "0" * 32)
        self.assertIn(" | base 1234567a · main now 1234567b", shared)

    def test_moved_base_hint_keeps_action_group_and_json(self):
        pr = authored("a/lib", 3, job(), baseRef={"target": {"oid": "3" * 40}})
        same = authored("a/lib", 3, job(), baseRef={"target": {"oid": pr["baseRefOid"]}})
        reports = []
        for item in (pr, same):
            with patch.object(cli, "graphql", return_value=page(item)):
                code, report = invoke("inbox")
            self.assertEqual(code, 0)
            reports.append(report)
        moved, still = reports
        self.assertEqual(moved["groups"].keys(), still["groups"].keys())
        for key in moved["groups"]:
            self.assertEqual([i["next_step"] for i in moved["groups"][key]],
                             [i["next_step"] for i in still["groups"][key]])
        self.assertEqual(set(moved), set(still))

    def test_rejects_duplicates_or_account_changes_during_pagination(self):
        first = page(authored("a/lib"), total=2, cursor="next")
        for second in [page(authored("A/lib"), total=2),
                       page(authored("b/lib"), total=2, viewer="other")]:
            with patch.object(cli, "QUEUE_PAGE", 1), patch.object(cli, "graphql", side_effect=[first, second]):
                code, report = invoke("inbox")
                self.assertEqual(code, 1)
                self.assertNotIn("groups", report)

    def test_honors_workflow_gate_and_never_reads_annotations(self):
        from test_workflows import attach, suite

        pr = attach(authored("a/lib", state=None, isDraft=True), suite())
        pr["commits"]["nodes"][0]["commit"]["checkSuites"]["nodes"][0]["workflowRun"]["url"] = (
            "https://github.com/a/lib/actions/runs/3")
        data = page(pr, authored("b/lib", 2, job(result="FAILURE"), state="FAILURE"))
        with patch.object(cli, "graphql", side_effect=[data, data]) as api:
            code, report = invoke("inbox")
        self.assertEqual(code, 2)
        self.assertEqual(report["groups"]["maintainer"][0]["actions"], ["CHECK_WORKFLOW", "DRAFT"])
        self.assertEqual(api.call_count, 2)
        for call in api.call_args_list:
            self.assertNotIn("annotations", call.args[0])
            self.assertNotIn("mutation", call.args[0])

    def test_says_so_only_when_a_complete_scan_finds_no_prs(self):
        line = "No open authored PRs found for @dev."

        def text_run(data, *args):
            stdout = io.StringIO()
            with patch.object(cli, "graphql", return_value=data), \
                    contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
                code = cli.main(["inbox", *args])
            return code, stdout.getvalue()

        code, text = text_run(page())
        self.assertEqual(code, 0)
        self.assertEqual(text, "@dev | 0/0 open PRs\n" + line + "\n")
        with patch.object(cli, "graphql", return_value=page()):
            code, report = invoke("inbox")
        self.assertEqual(code, 0)
        self.assertEqual(set(report), {"viewer", "demo", "total", "scanned", "truncated", "groups"})

        code, text = text_run(page(authored("a/lib")))
        self.assertNotIn(line, text)
        self.assertIn("a/lib#7", text)

        # Incomplete coverage: nothing shown, but PRs exist outside the scan.
        limited = dict(viewer="dev", demo=False, scanned=0, total=3, truncated=True,
                       groups={name: [] for name in cli.INBOX_GROUPS})
        text = io.StringIO()
        with contextlib.redirect_stdout(text):
            cli.render_inbox(limited)
        self.assertNotIn(line, text.getvalue())

        # An error during the scan never claims the inbox is empty.
        with patch.object(cli, "graphql", side_effect=[page(), page(viewer="other")]), \
                contextlib.redirect_stdout(io.StringIO()) as out, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            code = cli.main(["inbox"])
        self.assertNotEqual(code, 0)
        self.assertNotIn(line, out.getvalue() + err.getvalue())

    def test_singular_pr_wording_for_one_total_or_omitted(self):
        cases = [
            (1, 1, False, "@dev | 1/1 open PR\n"),
            (3, 4, True, "@dev | 3/4 open PRs\n"
                         "Limited scan. 1 open PR outside this scan.\n"),
            (2, 4, True, "@dev | 2/4 open PRs\n"
                         "Limited scan. 2 open PRs outside this scan.\n"),
        ]
        for scanned, total, truncated, expected in cases:
            with self.subTest(scanned=scanned, total=total):
                data = dict(viewer="dev", demo=False, scanned=scanned, total=total,
                            truncated=truncated,
                            groups={name: [] for name in cli.INBOX_GROUPS})
                text = io.StringIO()
                with contextlib.redirect_stdout(text):
                    cli.render_inbox(data)
                self.assertEqual(text.getvalue(), expected)

    def test_demo_and_invalid_requests_are_offline(self):
        with patch.object(cli, "graphql", side_effect=AssertionError("must stay offline")):
            code, report = invoke("inbox", "--demo")
            self.assertEqual(code, 2)
            self.assertTrue(report["demo"])
            self.assertGreater(len({i["repository"] for group in report["groups"].values()
                                    for i in group}), 1)
            self.assertEqual(invoke("inbox", "somebody")[0], 1)
            for limit in ("0", "101", "no"):
                self.assertEqual(invoke("inbox", "--limit", limit)[0], 1)
