"""Core data model.

The whole tool rests on two entities. Every view in the artifact - per
project, per provider, global, cost trend, signal feed - is a query over
these. Adding a new check means writing a collector that emits Signals;
it never means touching the UI.
"""

from dataclasses import dataclass, field, asdict
from typing import Any, Dict, List, Optional

# Severity ordering, most urgent first. Used for sorting everywhere.
SEVERITIES = ["critical", "high", "medium", "low", "info"]

# Lifecycle of a project, as declared in the registry.
STATUSES = ["production", "active", "dormant", "archived"]


@dataclass
class Component:
    """One thing that exists in a cloud account.

    `project` is the pivot: populated it gives the per-project view,
    grouped by provider/service it gives the global view, and null means
    the resource could not be attributed to anything - an orphan.
    """

    provider: str  # aws | gcp
    service: str  # lambda | s3 | cloud_run | firestore ...
    resource_id: str
    account: str = ""  # AWS account id or GCP project id
    region: str = ""
    project: Optional[str] = None  # FK to registry entry
    monthly_cost: float = 0.0
    tags: Dict[str, str] = field(default_factory=dict)

    @property
    def id(self) -> str:
        return "{}:{}:{}:{}".format(
            self.provider, self.account, self.service, self.resource_id
        )

    @property
    def is_orphan(self) -> bool:
        return self.project is None

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["id"] = self.id
        d["is_orphan"] = self.is_orphan
        return d


@dataclass
class Signal:
    """Anything worth surfacing.

    Deliberately generic: a CVE, an orphan resource, a deprecation
    deadline, an unpushed branch and a cost spike are all Signals. The
    artifact renders Signals without knowing what produced them, which is
    what keeps new collectors from rippling into the interface.
    """

    kind: str  # stable slug, e.g. "orphan_resource", "critical_cve"
    severity: str  # one of SEVERITIES
    title: str
    source: str  # collector name
    project: Optional[str] = None
    detail: str = ""
    value: Optional[float] = None  # USD, days, count - kind-dependent
    action: str = ""  # suggested remediation, ready to paste
    url: str = ""

    @property
    def id(self) -> str:
        return "{}:{}:{}".format(self.kind, self.project or "-", self.title)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["id"] = self.id
        return d


@dataclass
class CostPoint:
    """One month of spend for one project/service pair."""

    month: str  # YYYY-MM
    provider: str
    service: str
    project: Optional[str]
    account: str
    amount: float

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def sort_signals(signals: List[Signal]) -> List[Signal]:
    """Most urgent first, then by value descending (cost, days overdue)."""

    def key(s: Signal):
        rank = SEVERITIES.index(s.severity) if s.severity in SEVERITIES else 99
        return (rank, -(s.value or 0), s.title)

    return sorted(signals, key=key)
