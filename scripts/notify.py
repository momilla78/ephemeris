#!/usr/bin/env python3
"""Sends the morning's findings to Slack. Called by scheduled_run.sh.

    .venv/bin/python scripts/notify.py            what is due, from today's run
    .venv/bin/python scripts/notify.py --test     one test message, nothing recorded
    .venv/bin/python scripts/notify.py --failure "message"

The webhook comes from EPHEMERIS_SLACK_WEBHOOK in .env. To try it from a
shell, load it first: set -a && . ./.env && set +a

Exits 1 when a message could not be sent, so the job can warn in another way.
"""

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.notify import WEBHOOK_ENV, NotifyError, escape, notify_signals, send  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--test", action="store_true")
    parser.add_argument("--failure", help="report a failed run right away")
    args = parser.parse_args()

    webhook = os.environ.get(WEBHOOK_ENV, "")
    try:
        if args.test or args.failure:
            if not webhook:
                print("{} not set".format(WEBHOOK_ENV))
                return 1
            text = ("Ephemeris: test message, the channel works."
                    if args.test else
                    ":x: *Ephemeris: run failed.* " + escape(args.failure))
            send(webhook, text)
            print("sent")
            return 0

        # Imported here because they need the venv, and the two paths above
        # must keep working when the venv is what broke.
        from core.models import SEVERITIES
        from core.rules import load_rules
        from core.snapshot import LATEST
        with open(LATEST) as fh:
            snapshot = json.load(fh)
        print(notify_signals(snapshot, load_rules().get("notify", {}), webhook, SEVERITIES))
        return 0
    except NotifyError as exc:
        print("alert not sent: {}".format(exc))
        return 1


if __name__ == "__main__":
    sys.exit(main())
