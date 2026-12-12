"""Uptime: is what the public sees still there, and is it about to expire.

Works from `monitor:` in the registry:

    monitor:
      urls: ["https://example.com"]     # must answer, certificate checked
      domains: ["example.com"]          # registration expiry, through RDAP

A Mac with no network sees every site as down, and that must not page anyone. So
when a site cannot be reached a second, unrelated host gets asked: if that fails
too, the finding is "cannot tell" rather than "down".

Standard library, no credentials, read-only: what it asks is public anyway.
"""

import json
import socket
import ssl
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from typing import Optional, Tuple
from urllib.parse import urlparse

from collectors.base import Collector, CollectorResult
from core.models import Signal

TIMEOUT_SECONDS = 15
ATTEMPTS = 3
RETRY_DELAY_SECONDS = 5
RDAP_URL = "https://rdap.org/domain/{}"
HEADERS = {"User-Agent": "Ephemeris-uptime"}


def _fetch(url: str) -> Tuple[Optional[int], str]:
    """(status, "") when the server answered, (None, why) when it did not."""
    request = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, ""
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except (urllib.error.URLError, OSError) as exc:
        return None, type(getattr(exc, "reason", exc)).__name__


def _cert_days(hostname: str) -> float:
    """Days until the certificate served by hostname expires."""
    context = ssl.create_default_context()
    with socket.create_connection((hostname, 443), timeout=TIMEOUT_SECONDS) as sock:
        with context.wrap_socket(sock, server_hostname=hostname) as tls:
            not_after = tls.getpeercert()["notAfter"]
    return (ssl.cert_time_to_seconds(not_after) - time.time()) / 86400.0


def _domain_days(domain: str) -> float:
    """Days until the registration expires, from the public RDAP record."""
    request = urllib.request.Request(RDAP_URL.format(domain), headers=HEADERS)
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        record = json.load(response)
    for event in record.get("events", []):
        if event.get("eventAction") == "expiration":
            expires = datetime.fromisoformat(event["eventDate"].replace("Z", "+00:00"))
            return (expires - datetime.now(timezone.utc)).total_seconds() / 86400.0
    raise ValueError("no expiration event in the RDAP record")


class UptimeCollector(Collector):
    name = "uptime"

    def collect(self) -> CollectorResult:
        result = CollectorResult()
        cfg = self.ctx.get("rules", {}).get("uptime", {})
        for project in self.ctx["projects"]:
            monitor = project.get("monitor") or {}
            if project.get("status") == "archived":
                continue
            for url in monitor.get("urls", []):
                if self._site(project["name"], url, cfg, result):
                    self._cert(project["name"], url, cfg, result)
            for domain in monitor.get("domains", []):
                self._domain(project["name"], domain, cfg, result)
        return result

    def _blind(self, result, project, what, why):
        result.signals.append(Signal(
            kind="uptime_blind", severity="medium", source=self.name, project=project,
            title="Cannot verify: {}".format(what),
            detail="The check could not reach a conclusion ({}): this does not "
                   "mean everything is fine.".format(why),
            action="Check by hand; if it repeats, read the job log",
        ))

    def _site(self, project, url, cfg, result) -> bool:
        """True when the site answered properly, so its certificate can be read."""
        status, why = None, ""
        for attempt in range(ATTEMPTS):
            if attempt:
                time.sleep(RETRY_DELAY_SECONDS)
            status, why = _fetch(url)
            if status is not None and status < 400:
                return True

        if status is None:
            canary, _ = _fetch(cfg.get("canary_url", "https://github.com"))
            if canary is None:
                self._blind(result, project, url, "the control host does not answer either")
                return False

        result.signals.append(Signal(
            kind="site_down", severity="critical", source=self.name, project=project,
            title="Site unreachable: {}".format(urlparse(url).hostname),
            detail="HTTP {}".format(status) if status else
                   "No answer after {} attempts ({}), while the control host "
                   "answers.".format(ATTEMPTS, why),
            action="Open the site, then look at the last deploy",
            url=url,
        ))
        return False

    def _cert(self, project, url, cfg, result):
        hostname = urlparse(url).hostname
        try:
            days = _cert_days(hostname)
        except (OSError, ssl.SSLError, KeyError, ValueError) as exc:
            self._blind(result, project, "certificate of " + str(hostname),
                        type(exc).__name__)
            return
        if days <= cfg.get("cert_warn_days", 21):
            result.signals.append(Signal(
                kind="cert_expiring", severity="high", source=self.name, project=project,
                title="Certificate of {} expiring".format(hostname),
                detail="It expires in {:.0f} days. If the provider manages it, it "
                       "should renew on its own: if we are here, it is not.".format(days),
                value=round(days, 1),
                action="Check the certificate renewal with the provider",
                url=url,
            ))

    def _domain(self, project, domain, cfg, result):
        try:
            days = _domain_days(domain)
        except (OSError, KeyError, ValueError) as exc:
            self._blind(result, project, "expiry of domain " + domain,
                        type(exc).__name__)
            return
        if days <= cfg.get("domain_warn_days", 25):
            result.signals.append(Signal(
                kind="domain_expiring", severity="high", source=self.name, project=project,
                title="Domain {} expiring".format(domain),
                detail="It expires in {:.0f} days. Losing it takes the site and "
                       "the mail with it.".format(days),
                value=round(days, 1),
                action="Check auto-renewal with your registrar",
            ))
