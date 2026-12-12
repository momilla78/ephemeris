#!/usr/bin/env python3
"""Prints the denylist for public copies, one term per line.

A public copy is a repository you publish from a private one (a portfolio
version, an open-sourced tool). The denylist is what must never appear in it:
a hand-kept base file (names, user names, addresses) plus what the registry
already knows, so a new project or account is protected the day it is
registered:
- project names and repository names;
- AWS account ids and GCP project ids;
- domains named in the registry.

Entries with `public_copy_of` are public copies themselves: their own names are
left out, or the copy could never mention itself.

The output is personal data. It goes to the pre-push hook through a temporary
file and to the CI secret PUBLIC_DENYLIST through stdin: never write it to a
repository, never print it in a log.
"""

import argparse
import glob
import os
import re
import sys

import yaml

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BASE = os.environ.get("EPHEMERIS_DENYLIST_BASE",
                      os.path.expanduser("~/.config/ephemeris/denylist.txt"))
DOMAIN = re.compile(r"\b(?:[a-z0-9-]+\.)+(?:com|net|org|de|it|eu|io|app|dev)\b", re.I)
NOT_PERSONAL = ("example.com", "example.org", "example.net", "google.com", "github.com",
                "amazonaws.com", "amazon.com", "slack.com")
MIN_LENGTH = 4  # shorter terms match too much ordinary text


def base_terms(path):
    with open(path, encoding="utf-8") as fh:
        return [line.strip() for line in fh
                if line.strip() and not line.lstrip().startswith("#")]


def registry_terms(registry_dir):
    terms = []
    for path in sorted(glob.glob(os.path.join(registry_dir, "*.yaml"))):
        if os.path.basename(path).startswith("_"):
            continue
        with open(path, encoding="utf-8") as fh:
            raw = fh.read()
        entry = yaml.safe_load(raw) or {}
        if not entry.get("public_copy_of"):
            terms.append(str(entry.get("name", "")))
            if entry.get("repo"):
                terms.append(str(entry["repo"]).split("/")[-1])
        cloud = entry.get("cloud") or {}
        for account in cloud.get("aws_accounts") or []:
            terms.append(str(account["id"] if isinstance(account, dict) else account))
        terms += [str(p) for p in cloud.get("gcp_projects") or []]
        for domain in DOMAIN.findall(raw):
            domain = domain.lower()
            if not any(domain == d or domain.endswith("." + d) for d in NOT_PERSONAL):
                terms.append(domain)
    return terms


def build(base, registry_dir):
    seen, result = set(), []
    for term in base_terms(base) + registry_terms(registry_dir):
        term = term.strip()
        if len(term) >= MIN_LENGTH and term.lower() not in seen:
            seen.add(term.lower())
            result.append(term)
    return sorted(result, key=str.lower)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base", default=BASE)
    parser.add_argument("--registry", default=os.path.join(ROOT, "registry"))
    parser.add_argument("--count", action="store_true", help="print only how many terms")
    args = parser.parse_args()
    if not os.path.isfile(args.base):
        sys.exit("denylist: missing base file {} (names, user names, addresses)".format(args.base))
    terms = build(args.base, args.registry)
    print(len(terms) if args.count else "\n".join(terms))


if __name__ == "__main__":
    main()
