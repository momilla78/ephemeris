Monthly security review of the portfolio (level 2). You are working in the
Ephemeris repository; the projects are the git checkouts under the folders listed in
`discovery.local_roots` of `rules/rules.yaml`.

## Scope

1. Read `registry/*.yaml`. Review the projects whose `status` is `production` or
   `active`, in this order of priority: anything reachable from the internet (a
   site, an API, a Lambda behind a URL, a webhook), then anything that holds
   credentials or personal data, then the rest.
2. Find the previous review: the newest `data/security/reviews/*.json`. For each
   project, look first at what changed since that date (`git log --since`, then the
   diffs), then at the parts that are always worth a second look: authentication,
   authorisation and ownership checks, session and token handling, input that
   reaches a query, a shell, a template, a file path or an outbound URL, and
   secret handling. With no previous review, cover those parts in full.
3. Read the open signals of kind `code_finding`, `config_finding` and
   `vulnerable_dependency` in the latest `data/snapshots/*.json`: say for each one
   whether it is real, and why.

What the scanners already cover (dependency versions, known misconfiguration
patterns, secrets in history) is not the point here. The point is what they miss:
logic errors, missing checks, flows that trust what they should not.

## Rules

- Read only. Do not change any project's code, do not commit in other repositories,
  do not call deployed sites or APIs. Fixes are proposed, not applied.
- Read each project's `CLAUDE.md` / `AGENTS.md` before judging it: some choices
  that look wrong are documented decisions.
- Never copy a secret, a token or personal data into the report, even redacted
  partially. Name the file and the line.
- Do not report a finding you have not checked in the code. If you are unsure, say
  so, and say what would settle it.

## Output

Write two files, dated today:

- `data/security/reviews/YYYY-MM-DD.md`: the report, for the portfolio owner. One
  section per project: what was looked at, what was found, what is fine. Then the
  verdict on the scanner signals. Short and concrete.
- `data/security/reviews/YYYY-MM-DD.json`: the findings only, as a JSON list, one
  object per real problem:
  `{"project": "<registry name>", "severity": "critical|high|medium|low",
    "title": "<short, no figures that change>",
    "detail": "<what and why>", "file": "<path:line>",
    "action": "<the fix, in one line>"}`.
  An empty list `[]` if nothing real was found: the file must exist either way,
  because it is what records that the review happened.

Ephemeris turns each entry into a signal on the next run; critical and high
ones reach Slack. A finding judged acceptable goes to `security/accepted.yaml`
with tool `review`, the title as rule, and the reason.

Then commit both files in the Ephemeris repository (`git add data/security`),
push, and end with a five-line summary.
