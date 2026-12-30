"""Renders the artifact.

The page ships with its data inlined: artifacts cannot fetch external
resources, so the snapshot is injected into the template at build time.
"""

import json
import os
import re

import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
TEMPLATE = os.path.join(HERE, "template.html")
LATEST = os.path.join(ROOT, "data", "latest.json")
OUT = os.path.join(ROOT, "dist", "index.html")
LINKS = os.path.join(ROOT, "rules", "links.yaml")
TODO = os.path.join(ROOT, "TODO.md")

PLACEHOLDER = "/*__EPHEMERIS_DATA__*/null"


def load_links(path=LINKS):
    """Returns (groups, error). A broken links file must not cost the whole
    dashboard, so the error is shown in the section instead of raised."""
    try:
        with open(path) as fh:
            groups = yaml.safe_load(fh) or []
        for group in groups:
            for link in group["links"]:
                url = link.get("url", "")
                if url and (not url.startswith("https://") or "key=" in url
                            or "hooks.slack.com" in url):
                    # The URL itself stays out of the message: it may be a credential.
                    raise ValueError("URL not allowed for '{}'".format(link["label"]))
        return groups, None
    except yaml.YAMLError:
        return [], "rules/links.yaml is not valid YAML"
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
        return [], "rules/links.yaml: {}".format(exc)


TODO_HEADING = re.compile(r"^#{1,6} Open now \(updated (\d{4}-\d{2}-\d{2})\)$")
TODO_COLUMNS = ["Priority", "Project", "What", "Who", "When"]
TODO_PRIORITIES = ["high", "medium", "low"]


def load_todo(path=TODO):
    """The "Open now" table of TODO.md, most urgent first. A malformed table is reported
    in the section, never shown in part: a missing item would look like a closed one."""
    try:
        with open(path, encoding="utf-8") as fh:
            lines = [line.strip() for line in fh]
    except (OSError, UnicodeDecodeError) as exc:
        return {"items": [], "error": "TODO.md: {}".format(type(exc).__name__)}
    start = next((i for i, line in enumerate(lines) if TODO_HEADING.match(line)), None)
    if start is None:
        return {"items": [], "error": "TODO.md: no heading 'Open now (updated YYYY-MM-DD)'"}
    table, inside = [], False
    for number, line in enumerate(lines[start + 1:], start + 2):
        if line.startswith("#"):
            break
        # In Markdown a table goes on until a blank line, with or without the first "|".
        inside = line.startswith("|") or (inside and bool(line))
        if inside:
            table.append((number, [cell.strip() for cell in line.strip("|").split("|")]))
    if len(table) < 2 or table[0][1] != TODO_COLUMNS:
        return {"items": [], "error": "TODO.md: the 'Open now' table does not have the expected columns"}
    if not all(re.match(r"^:?-+:?$", cell) for cell in table[1][1]):
        return {"items": [], "error": "TODO.md, line {}: separator row missing".format(table[1][0])}
    items = []
    for number, cells in table[2:]:
        if len(cells) != len(TODO_COLUMNS) or not all(cells) or cells[0] not in TODO_PRIORITIES:
            return {"items": [], "error": "TODO.md, line {}: item not valid".format(number)}
        items.append(dict(zip(("priority", "project", "what", "who", "when"), cells)))
    items.sort(key=lambda item: TODO_PRIORITIES.index(item["priority"]))
    return {"items": items, "updated": TODO_HEADING.match(lines[start]).group(1), "error": None}


def load_security(root=ROOT, reviews_dir=None, scans_dir=None, demo=False):
    """What the Security section needs: the level 2 prompt, the level 3 command and
    when each was last done. A missing prompt degrades the section, not the page."""
    from collectors.security import REVIEWS_DIR, SITE_SCANS_DIR, latest_dated
    from core.rules import load_rules
    reviews_dir = reviews_dir or REVIEWS_DIR
    scans_dir = scans_dir or SITE_SCANS_DIR
    cfg = load_rules().get("security", {})
    try:
        with open(os.path.join(root, "security", "review-prompt.md")) as fh:
            prompt = fh.read()
    except OSError as exc:
        return {"error": "security/review-prompt.md: {}".format(exc)}
    review = latest_dated(reviews_dir, "*.json")
    scan = latest_dated(scans_dir)
    # The demo page is meant to be shared: no local path of whoever built it.
    where = "ephemeris" if demo else root
    return {
        "review_prompt": prompt,
        "scan_command": "cd {} && ./scripts/site_scan.sh".format(where),
        "last_review": review[0].isoformat() if review else None,
        "last_scan": scan[0].isoformat() if scan else None,
        "review_every_days": cfg.get("review_every_days", 30),
        "site_scan_every_days": cfg.get("site_scan_every_days", 90),
    }


def build(latest=LATEST, snapshot_dir=None, reviews_dir=None, scans_dir=None,
          todo=TODO, demo=False) -> str:
    """Renders dist/index.html. The defaults read the real run; the demo passes
    the files under examples/."""
    from core.snapshot import SNAPSHOT_DIR, load_history

    with open(latest) as fh:
        snapshot = json.load(fh)
    snapshot["history"] = load_history(directory=snapshot_dir or SNAPSHOT_DIR)
    snapshot["links"], snapshot["links_error"] = load_links()
    snapshot["todo"] = load_todo(todo)
    snapshot["security"] = load_security(reviews_dir=reviews_dir, scans_dir=scans_dir,
                                         demo=demo)
    snapshot["demo"] = demo

    with open(TEMPLATE) as fh:
        html = fh.read()

    if PLACEHOLDER not in html:
        raise RuntimeError("template.html lost its data placeholder")

    payload = json.dumps(snapshot, ensure_ascii=False, default=str)
    # No "<" reaches the page: neither </script> nor <!--<script> can change how the
    # surrounding script is parsed. Same rule as lambda/render.py.
    payload = payload.replace("<", "\\u003c")

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        fh.write(html.replace(PLACEHOLDER, payload))
    return OUT


if __name__ == "__main__":
    import sys
    sys.path.insert(0, ROOT)
    print(build())
