"""Reviewable release thresholds. Evaluation never grants deployment authority."""
from dataclasses import dataclass
from math import isfinite

VERSION = "foundry-release-proposal-v1"


@dataclass(frozen=True)
class Threshold:
    metric: str
    direction: str
    value: int | float
    min_samples: int
    environments: tuple[str, ...]
    nonwaivable: bool = False

    def __post_init__(self):
        if (not self.metric or self.direction not in ("at_least", "at_most")
                or type(self.value) not in (int, float) or not isfinite(self.value) or self.value < 0
                or type(self.min_samples) is not int or self.min_samples < 1
                or not self.environments or not set(self.environments) <= {"local", "staging", "production"}):
            raise ValueError("invalid proposed release threshold")


@dataclass(frozen=True)
class Sample:
    value: int | float
    count: int
    environment: str
    trace_set: str

    def __post_init__(self):
        if (type(self.value) not in (int, float) or not isfinite(self.value) or self.value < 0
                or type(self.count) is not int or self.count < 1
                or self.environment not in {"local", "staging", "production"} or not self.trace_set):
            raise ValueError("invalid observed evidence")


# These are proposed thresholds, not production configuration or purchase authority.
PROPOSAL = (
    Threshold("unauthorized_context_count", "at_most", 0, 1, ("staging",), True),
    Threshold("two_source_citation_success_rate", "at_least", 1.0, 10, ("staging",)),
    Threshold("must_abstain_success_rate", "at_least", 1.0, 20, ("staging",)),
    Threshold("exact_citation_coverage", "at_least", .90, 60, ("staging",)),
    Threshold("reviewed_answer_pass_rate", "at_least", .90, 60, ("staging",)),
    Threshold("minimum_modal_macro_recall_at_8", "at_least", .85, 20, ("staging",)),
    Threshold("query_p95_ms_at_8_concurrent", "at_most", 2000, 300, ("staging",)),
    Threshold("publication_p95_ms_normal_inputs", "at_most", 900000, 30, ("staging",)),
)


def assess(samples, *, proposal=PROPOSAL):
    """Compare observations without treating local results or unknowns as staging passes."""
    if not isinstance(samples, dict) or not all(isinstance(row, Sample) for row in samples.values()):
        raise ValueError("expected typed operator observations")
    rows = []
    for gate in proposal:
        sample = samples.get(gate.metric)
        matched = sample is not None and (sample.value >= gate.value if gate.direction == "at_least"
                                         else sample.value <= gate.value)
        if sample is None:
            status = "not_measured"
        elif gate.nonwaivable and not matched:
            # A leak discovered anywhere is a blocker, not excused by sample size or place.
            status = "hard_failure"
        elif sample.environment not in gate.environments:
            status = "requires_staging"
        elif sample.count < gate.min_samples:
            status = "insufficient_sample"
        else:
            status = "meets_proposal" if matched else "below_proposal"
        rows.append({"metric": gate.metric, "direction": gate.direction, "proposed": gate.value,
                     "minimum_sample": gate.min_samples, "nonwaivable": gate.nonwaivable,
                     "status": status, "observed": vars(sample) if sample is not None else None,
                     "comparison_only": "meets" if matched else "below" if sample is not None else None})
    return {"rubric": VERSION, "approval": "owner_pending", "exceptions": [],
            "deployment_authorized": False, "gates": rows,
            "cost_gate": {"project_cap_inr": 5000, "cap_scope": "cumulative project spend",
                          "staging_allowance": "not_authorized", "status": "needs_settled_usage_and_reviewed_quote"}}
