"""Pushes what matters to Slack, so nobody has to open the dashboard to find out.

Outbound only: one HTTPS POST to an Incoming Webhook, which can write to one
channel and read nothing. Nothing here listens, and nothing typed into Slack
ever reaches this machine.

The state lives outside the repo, next to the heartbeat. It records what was
already sent, so the same finding does not arrive every morning, and a send that
failed is not recorded, so it is tried again on the next run.

Silence has to stay meaningful, which is why there is a weekly digest even when
nothing is wrong: a Mac that stayed off sends nothing at all, and without the
digest that would read as good news.

Standard library only: the failure path must work when the venv is what broke.
"""

import json
import os
import tempfile
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Dict, List, Optional, Tuple

WEBHOOK_ENV = "EPHEMERIS_SLACK_WEBHOOK"
# Refusing anything else means a typo or a tampered .env cannot send the list of
# open vulnerabilities to some other host.
WEBHOOK_PREFIX = "https://hooks.slack.com/services/"
STATE_PATH = os.path.expanduser(
    "~/Library/Application Support/Ephemeris/notified.json")
LIST_CAP = 20
SEND_TIMEOUT_SECONDS = 15


class NotifyError(Exception):
    """A send that failed. The message never contains the webhook URL."""


def load_state(path: str = STATE_PATH) -> Dict:
    """An unreadable state starts over: a repeated alert beats a lost one."""
    try:
        with open(path) as fh:
            state = json.load(fh)
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def save_state(state: Dict, path: str = STATE_PATH) -> None:
    directory = os.path.dirname(path)
    os.makedirs(directory, exist_ok=True)
    handle, tmp = tempfile.mkstemp(dir=directory, suffix=".tmp")
    with os.fdopen(handle, "w") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
    os.replace(tmp, path)


def select(signals: List[Dict], sent: Dict[str, str], severities: List[str],
           also_kinds: List[str], remind_after_days: int,
           now: datetime) -> Tuple[List[Dict], List[Dict]]:
    """Splits what deserves a message into never-sent and sent-long-ago."""
    new, reminders = [], []
    for signal in signals:
        if (signal.get("severity") not in severities
                and signal.get("kind") not in also_kinds):
            continue
        last = _parse(sent.get(signal.get("id", "")))
        if last is None:
            new.append(signal)
        elif now - last >= timedelta(days=remind_after_days):
            reminders.append(signal)
    return new, reminders


def digest_due(last_digest: Optional[str], today: date, weekday: int) -> bool:
    """On the chosen weekday, or as soon as the Mac is back after missing it."""
    if not last_digest:
        return True
    try:
        last = date.fromisoformat(last_digest)
    except ValueError:
        return True
    if last == today:
        return False
    return today.weekday() == weekday or (today - last).days >= 7


def escape(text: str) -> str:
    """Slack's only three control characters. Titles come from third parties
    (GitHub advisories), and unescaped they could carry a fake link or an
    @channel."""
    return (str(text).replace("&", "&amp;")
            .replace("<", "&lt;").replace(">", "&gt;"))


def _line(signal: Dict, statuses: Dict[str, str]) -> str:
    project = signal.get("project") or "-"
    status = statuses.get(project)
    where = "{} ({})".format(project, status) if status else project
    line = "• [{}] {}: {}".format(
        signal.get("severity", "?"), escape(where), escape(signal.get("title", "")))
    url = signal.get("url", "")
    if url.startswith("https://") and not set(url) & set("<>| "):
        line += " <{}|open>".format(url)
    return line


def _section(heading: str, signals: List[Dict], statuses: Dict[str, str]) -> List[str]:
    if not signals:
        return []
    lines = [heading] + [_line(s, statuses) for s in signals[:LIST_CAP]]
    hidden = len(signals) - LIST_CAP
    if hidden > 0:
        lines.append("… and {} more on the dashboard".format(hidden))
    return lines


def render_alert(new: List[Dict], reminders: List[Dict],
                 statuses: Dict[str, str]) -> str:
    lines = _section(":rotating_light: *Ephemeris: {} new*".format(len(new)),
                     new, statuses)
    lines += _section("*Still open: {}*".format(len(reminders)),
                      reminders, statuses)
    return "\n".join(lines)


def render_digest(snapshot: Dict, severities_order: List[str]) -> str:
    counts: Dict[str, int] = {}
    for signal in snapshot.get("signals", []):
        counts[signal.get("severity", "?")] = counts.get(signal.get("severity", "?"), 0) + 1
    parts = ["{} {}".format(counts[s], s) for s in severities_order if counts.get(s)]
    text = "Ephemeris: the weekly run is alive. Open signals: {}.".format(
        ", ".join(parts) if parts else "none")
    errors = snapshot.get("errors") or []
    if errors:
        text += " :warning: {} collection errors: data incomplete.".format(len(errors))
    return text


def send(webhook: str, text: str) -> None:
    """Exceptions are rebuilt by hand and unchained, because the URL is the
    credential and must not reach a log through a traceback."""
    if not webhook.startswith(WEBHOOK_PREFIX):
        raise NotifyError("{} is not a Slack webhook".format(WEBHOOK_ENV))
    # No unfurling: Slack would otherwise fetch every link in the message.
    body = json.dumps({"text": text, "unfurl_links": False,
                       "unfurl_media": False}).encode("utf-8")
    request = urllib.request.Request(
        webhook, data=body, headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(request, timeout=SEND_TIMEOUT_SECONDS):
            return
    except urllib.error.HTTPError as exc:
        message = "Slack answered HTTP {}".format(exc.code)
    except (urllib.error.URLError, OSError) as exc:
        message = "Slack unreachable ({})".format(type(exc).__name__)
    raise NotifyError(message) from None


def notify_signals(snapshot: Dict, config: Dict, webhook: Optional[str],
                   severities_order: List[str], state_path: str = STATE_PATH,
                   now: Optional[datetime] = None,
                   sender: Callable[[str, str], None] = send) -> str:
    """Sends what is due and returns one line for the log.

    Raises NotifyError after recording it, so the collector can report on the
    next run that alerts have stopped arriving.
    """
    if not webhook:
        return "webhook not configured: no alert sent"

    now = now or datetime.now(timezone.utc)
    state = load_state(state_path)
    sent = state.get("sent", {})
    signals = list(snapshot.get("signals", []))
    errors = snapshot.get("errors") or []
    if errors:
        # The count only: the text of an error can hold anything the exception
        # did, the Cost Ledger URL with its access key included.
        signals.append({"id": "collection_errors", "severity": "high",
                        "project": "ephemeris",
                        "title": "{} collection errors: data incomplete, "
                                 "details in the log".format(len(errors))})
    statuses = {p.get("name"): p.get("status") for p in snapshot.get("projects", [])}
    new, reminders = select(signals, sent, config.get("severities", ["critical", "high"]),
                            config.get("also_kinds", []),
                            config.get("remind_after_days", 7), now)
    want_digest = digest_due(state.get("last_digest"), now.date(),
                             config.get("digest_weekday", 0))
    done = []
    try:
        if new or reminders:
            sender(webhook, render_alert(new, reminders, statuses))
            for signal in new + reminders:
                sent[signal["id"]] = now.isoformat()
            done.append("{} new, {} reminders".format(len(new), len(reminders)))
        if want_digest:
            sender(webhook, render_digest(snapshot, severities_order))
            state["last_digest"] = now.date().isoformat()
            done.append("weekly digest")
    except NotifyError as exc:
        state["sent"] = sent
        state["last_error"] = {"at": now.isoformat(), "message": str(exc)}
        save_state(state, state_path)
        raise

    # A finding that went away and comes back later is news again. Not while a
    # collector failed, though: its findings are missing, not resolved.
    if not errors:
        open_ids = {s.get("id") for s in signals}
        sent = {k: v for k, v in sent.items() if k in open_ids}
    state["sent"] = sent
    state.pop("last_error", None)
    save_state(state, state_path)
    return "sent: " + ", ".join(done) if done else "nothing to send"


def _parse(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None
