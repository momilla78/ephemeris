"""Checks the local machine: the scheduler and the alert channel.

Both are local state that goes wrong silently. A scheduler that stopped running
means a dashboard whose numbers are simply old, with nothing on the page to say
so; an alert channel that stopped working looks exactly like nothing being wrong.

**Scheduler.** The daily launchd job cannot report its own death: when it does
not run, nothing runs to notice. It leaves a heartbeat on every exit path
instead, and that gets read back here.

It reads outside the repo - ~/Library - but it never writes, anywhere. Reporting
on local state requires looking at it; changing it does not belong to a
collector.
"""

import datetime
import json
import os

from collectors.base import Collector, CollectorResult
from core.models import Signal
from core.notify import STATE_PATH, WEBHOOK_ENV, load_state

# The tool reports on itself under this registry name.
SELF_PROJECT = "ephemeris"

# Outside the repo on purpose: this is local machine state, not portfolio data,
# and it should not churn the repository every day.
HEARTBEAT = os.path.expanduser(
    "~/Library/Application Support/Ephemeris/last_run.json")
RUN_LOG = "~/Library/Logs/Ephemeris/scheduled_run.log"
AGENT_PLIST = os.path.expanduser(
    "~/Library/LaunchAgents/com.example.ephemeris.plist")
INSTALL_CMD = "python3 scripts/install_schedule.py"
# The job runs daily. Two missed days is a pattern, not a laptop that stayed
# shut over a weekend.
HEARTBEAT_STALE_HOURS = 48


def _parse_iso(value):
    if not value:
        return None
    try:
        return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


class LocalEnvCollector(Collector):
    name = "local_env"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        self._schedule_signals(result)
        self._notify_signals(result)
        return result

    def _notify_signals(self, result: CollectorResult, state_path: str = STATE_PATH):
        """Alerts that stopped arriving look exactly like nothing being wrong.

        Medium on purpose: only critical and high go to Slack, so this cannot
        loop trying to report through the channel it says is broken.
        """
        if not os.environ.get(WEBHOOK_ENV):
            result.signals.append(Signal(
                kind="notify_not_configured", severity="medium", source=self.name,
                project=SELF_PROJECT,
                title="Slack alerts not configured",
                detail="{} is not set: critical signals stay on the dashboard "
                       "only.".format(WEBHOOK_ENV),
                action="Create the webhook and put it in .env (README, Configuration)",
            ))
            return
        error = load_state(state_path).get("last_error")
        if error:
            result.signals.append(Signal(
                kind="notify_failing", severity="medium", source=self.name,
                project=SELF_PROJECT,
                title="The last Slack alert was not delivered",
                detail=str(error.get("message", "unknown error")),
                action="set -a && . ./.env && set +a && "
                       ".venv/bin/python scripts/notify.py --test",
            ))

    def _schedule_signals(self, result: CollectorResult):
        """Reports on the unattended run, which cannot report on itself.

        A scheduled job that dies is invisible by construction: nothing runs
        to notice. The job therefore leaves a heartbeat on every exit path,
        and this reads it back. When the run failed, the failure surfaces on
        the next successful one - and the job also raises a macOS
        notification at the time, since "the next successful run" may be days
        away.
        """
        if not os.path.isfile(AGENT_PLIST):
            result.signals.append(Signal(
                kind="run_not_scheduled", severity="info", source=self.name,
                project=SELF_PROJECT,
                title="Run not scheduled",
                detail="No launchd agent installed: the tool only runs when you "
                       "start it by hand, so the history has gaps and trends "
                       "are not reliable.",
                action=INSTALL_CMD,
            ))
            return

        if not os.path.isfile(HEARTBEAT):
            result.signals.append(Signal(
                kind="run_never_ran", severity="medium", source=self.name,
                project=SELF_PROJECT,
                title="Agent installed but never ran",
                detail="No heartbeat in ~/Library/Application Support/Ephemeris. "
                       "The agent is registered but has not completed a run yet.",
                action=INSTALL_CMD + " --check",
            ))
            return

        try:
            with open(HEARTBEAT) as fh:
                beat = json.load(fh)
        except (ValueError, OSError) as exc:
            result.signals.append(Signal(
                kind="run_heartbeat_unreadable", severity="low", source=self.name,
                project=SELF_PROJECT,
                title="Run heartbeat unreadable",
                detail="last_run.json cannot be parsed: {}".format(exc),
                action="Delete it and wait for the next scheduled run",
            ))
            return

        if beat.get("status") != "ok":
            result.signals.append(Signal(
                kind="run_failed", severity="high", source=self.name,
                project=SELF_PROJECT,
                title="The last scheduled run failed",
                detail="Step '{}': {}".format(
                    beat.get("step", "?"), beat.get("message", "no message")),
                action="Read " + RUN_LOG + ", then " + INSTALL_CMD + " --check",
            ))
            return

        finished = _parse_iso(beat.get("finished_at"))
        if finished is None:
            return
        if finished.tzinfo is None:
            finished = finished.replace(tzinfo=datetime.timezone.utc)
        hours = (datetime.datetime.now(datetime.timezone.utc)
                 - finished).total_seconds() / 3600.0
        if hours > HEARTBEAT_STALE_HOURS:
            result.signals.append(Signal(
                kind="run_stale", severity="medium", source=self.name,
                project=SELF_PROJECT,
                title="Last successful run {:.0f} hours ago".format(hours),
                detail="The agent is installed and the last run went fine, but "
                       "none has completed since: Mac switched off, agent "
                       "unloaded, or a job that does not start.",
                value=round(hours, 1),
                action=INSTALL_CMD + " --check",
            ))
