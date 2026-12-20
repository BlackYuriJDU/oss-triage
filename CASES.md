# Three PRs worth a closer look

Use oss-triage to find the head, jobs and review signals. Then read the change. These examples come from public reviews. None of the three authors reported using this tool.

The commands below read **current** data with an existing GitHub CLI login. Follow the linked commits to see the historical changes.

## Prometheus · Did the Go tests actually run?

```sh
./oss-triage pr 'prometheus/prometheus#20759'
```

On `2cbf4c7`, [Go tests](https://github.com/prometheus/prometheus/actions/runs/48032752861/job/147361684813) stopped at `common-style`. [Lint](https://github.com/prometheus/prometheus/actions/runs/48032752861/job/147361684780) pointed to the same file. Before debugging test logic, open the first failed step in each job.

Running `gofmt -d cmd/promtool/main_test.go` narrowed it down to the alignment of one field, `link bool`. The [review comment](https://github.com/prometheus/prometheus/pull/20759#issuecomment-7678158307) and [one-line change](https://github.com/prometheus/prometheus/commit/f79f178eac97124bbfc5cf7a26e96d905431f96b) agree. That alone tells us nothing about the next test run.

**Try it yourself.** Open [Prometheus #20759](https://github.com/prometheus/prometheus/pull/20759) and paste its URL into the [browser inspector](https://larryhu0217.github.io/LarryHu0217/oss-triage/). Select **Inspect**. Does the short commit ID still match `2cbf4c7`? Compare the PR state and latest checks on GitHub with the inspector’s results. A merge or a rerun can change the advice even when the commit stays the same.

If the advice looks wrong, [tell us in #1](https://github.com/LarryHu0217/oss-triage/issues/1). Include the public PR link, when you checked, what you planned to do, what the inspector suggested and what you decided.

## HTTPie · Which input catches the parser regression?

```sh
./oss-triage 'httpie/cli#2020'
```

Record the head before comparing revisions. Try `foo[a:b\:c:d]:=1` in the parser. The escaped colon splits the key across tokens. The parser must keep track of the open bracket until it sees `]`, then recognize `:=` as the separator.

The [review](https://github.com/httpie/cli/pull/2020#issuecomment-7681693621) compared `5b604c3` and `b83a3c2`. The author [confirmed the addition](https://github.com/httpie/cli/pull/2020#issuecomment-7704565612) and [added the regression case](https://github.com/httpie/cli/commit/1ebc19ec4607bec1623e932825433c2c5ee03617).

## Black · Would the test pass with the wrong implementation?

```sh
./oss-triage 'psf/black#5823'
```

A passing check can't answer that. In the original test, returning the requested ranges unchanged gave the expected result. Changing both adjacent lines, including `y = 2` to `y = 20`, makes the difference visible. Selecting line 2 now has to include line 1.

Compare the [suggested test](https://github.com/psf/black/pull/5823#issuecomment-7681913138) with the [updated expectation](https://github.com/psf/black/commit/78b89b0581d1dd662542ffed3a360ff8f94e2895). The first range expands from `(2, 2)` to `(1, 2)`. As in the Prometheus example, the public diff shows a matching change without establishing what prompted it.

## Did oss-triage suggest the wrong next step?

If you tried it on a real PR, one sentence in [the feedback thread](https://github.com/LarryHu0217/oss-triage/issues/1) is enough. Which view did you use, what did you expect to do next, what did the tool suggest, and what happened? If you didn't act on it, just say so.

Fictional example: “In Review Delta, I expected to recheck approval after the head changed. The tool suggested waiting on CI instead. I checked GitHub and found the approval was for the previous commit.”

For private work, describe only what you're allowed to share. Leave out names, links, commit SHAs, and logs.
