# Contributing to oss-triage

Start with a case where a contributor would make a different decision after seeing the report. Small examples and regression tests are especially useful.

## Your first PR

1. Pick an [unassigned good first issue](https://github.com/LarryHu0217/oss-triage/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+label%3A%22good+first+issue%22) or an [open enhancement](https://github.com/LarryHu0217/oss-triage/issues?q=is%3Aissue+is%3Aopen+no%3Aassignee+label%3Aenhancement). Check the comments and open PRs for work already underway. If you’d like to help without writing code, [try two PRs](https://github.com/LarryHu0217/oss-triage/issues/77) and share which one you chose and why. No assignment needed for feedback.
2. If it's available, comment with your plan and one check you'll run. **Wait for a maintainer to assign the issue to you or confirm in the thread before starting.**
3. Fork the repo, clone your fork, and create a branch. Try `./oss-triage --demo`. It intentionally exits 2 because the sample PR has a merge conflict.
4. Keep the change focused. Run the [offline tests](#run-the-tests), then open a PR against `main`. Link the issue and include your test command or a short before/after example. No GitHub token is needed for tests.
5. If GitHub Actions needs maintainer approval for your fork, the tests haven't run yet. You don't need to push another commit to start them.

You can help without installing the CLI or opening a PR. Before opening the [browser inspector](https://larryhu0217.github.io/LarryHu0217/oss-triage/), choose what you would do next on a public PR. Paste its link, select **Inspect**, and compare the first **Next steps** suggestion with GitHub for the same commit.

If you're comfortable sharing publicly, select **Share feedback on GitHub** or reply in [issue #1](https://github.com/LarryHu0217/oss-triage/issues/1). You can use this one-line example:

> On [safe public PR link], I planned to ___. The inspector suggested ___. I decided to ___ because ___.

Sharing is optional; wrong or missing suggestions are useful feedback too. Leave out private details, credentials, and logs. You can still share feedback from the demo or confirm an existing report in issue #1 without opening a PR.

## Reproduce a misleading result

The most useful bug report shows where the CLI and the GitHub pull request page disagree for the **same commit**.

1. Record the CLI version, time, and whether you used the PR summary or the CI-only command.
2. Record the expected result and the actual exit code. Include the head SHA and public PR link only when safe to share.
3. Mention any changes to the base branch, reviews or CI between reads. A head SHA alone cannot freeze those signals.
4. Leave out tokens, private links, personal information, full job logs and raw API responses.

## Run the tests

From the project root, run

```sh
python3 -B -m unittest discover -v
```

No sign-in, network access or additional packages are required. The tests use synthetic PRs. Start with a failing regression in `test_brief.py` for summary behavior, `test_queue.py` for repository scans, `test_checks.py` for CI-only behavior or `test_diff.py` for saved report comparisons.

## Verify a source release

Run `make dist` or `python3 -B build_release.py` to create the source ZIP and SHA-256 file in `dist/`. On macOS verify it with `(cd dist && shasum -a 256 -c *.sha256)`. On Linux use `(cd dist && sha256sum -c *.sha256)`.

The builder packages only files listed in `build_release.py`, using fixed timestamps, file modes and order. Include new source files in that list. Work from a clean checkout. If your source changes, move earlier artifacts out of `dist/` before rebuilding. Extract the archive into a new folder and rerun the tests there.

## Review checklist

- Keep live reads limited to the requested PR or repository and the existing GitHub CLI identity. Keep raw annotations out of output.
- Test the success case and the corresponding missing or inconsistent data case.
- Preserve head verification across pages and CI-only exit codes.
- Explain the evidence behind an action. Avoid inferring who caused a failure or which rule blocked a merge.
- Keep labels and branch names out of executable shell commands. Never put credentials in a fixture.
- Update the command reference for changes to JSON fields or exit behavior.

The maintainer reviews changes and decides what ships in the upstream release. Running a local check never authorizes a comment, rerun, push or merge.
