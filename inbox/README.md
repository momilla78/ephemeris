# Deprecation inbox

Paste deprecation notices here, one Markdown file each, with the frontmatter
from `_template.md`.

On the next run the inbox collector matches each notice against the real
component inventory and reports which projects are actually affected. That
join is the part no vendor tool can do for you: Google knows what it is
deprecating, only your registry knows what you are running.

Severity comes from the deadline, not from the announcement:

| Deadline | Severity |
|---|---|
| passed or < 30 days | critical |
| < 90 days | high |
| < 180 days | medium |
| later | low |

Set `status: resolved` when handled - the file stays as a record but stops
producing signals.
