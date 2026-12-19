---
name: Incorrect result
about: Report a mismatch between a CLI summary and GitHub for the same PR head, or a problem with saved reports.
---

### What did you expect to do next?

### What did oss-triage report?

Include the version, command mode and exit code. Replace private names and links with examples.

### What did GitHub show for the same commit?

For a public PR, include its URL, head SHA and the time you checked. Did any checks, reviews or base branch updates arrive between the two reads?

### Saved report comparison (`diff` / `review-delta`) (Optional)

If comparing saved JSON reports, specify:
1. Command (`diff` or `review-delta`).
2. Input order (earlier report first).
3. Head commit (same or different heads).
4. Base movement (known or unknown base movement).
5. Expected versus observed behavior.

*Fictional example:*
> `oss-triage diff before.json after.json` (earlier report first, same head commit, base movement unknown). I expected the change from CI FAIL to PASS to appear, but the tool reported no changes.

Please omit credentials, confidential repository details, raw reports, local paths, and private links.
