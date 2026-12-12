"""The collector contract.

Anything that implements `run()` and returns components + signals plugs
into the pipeline. This is the extension point: uptime checks, SSL and
domain expiry, backup verification, new providers - all are ~50 lines
here and zero lines in the artifact.
"""

from dataclasses import dataclass, field
from typing import Any, Dict, List

from core.models import Component, CostPoint, Signal


@dataclass
class CollectorResult:
    components: List[Component] = field(default_factory=list)
    signals: List[Signal] = field(default_factory=list)
    costs: List[CostPoint] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)


class Collector:
    """Base class. Subclasses set `name` and implement `collect`."""

    name = "unnamed"
    # Set to False so a missing credential degrades into a warning row in
    # the artifact rather than killing the whole run.
    required = False

    def __init__(self, ctx: Dict[str, Any]):
        # ctx carries: projects, attribution index, config, previous snapshot
        self.ctx = ctx

    def collect(self) -> CollectorResult:
        raise NotImplementedError

    def run(self) -> CollectorResult:
        """Wraps collect() so one broken collector never aborts the run."""
        try:
            return self.collect()
        except Exception as exc:  # noqa: BLE001 - deliberate catch-all
            return CollectorResult(
                errors=["{}: {}: {}".format(self.name, type(exc).__name__, exc)]
            )
