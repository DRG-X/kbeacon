"""Run registered deterministic rules against a snapshot without ROS."""

from lens_core.models import Finding, Snapshot
from lens_core.rules.clock import TIME_RULES
from lens_core.rules.context import LogSignature, RuleConfig, RuleContext
from lens_core.rules.contract import Rule as Rule
from lens_core.rules.graph import GRAPH_RULES
from lens_core.rules.logs import LOG_RULES
from lens_core.rules.performance import PERF_RULES
from lens_core.rules.qos import QOS_RULES
from lens_core.rules.tf import TF_RULES

SNAPSHOT_RULES = (
    *QOS_RULES,
    *GRAPH_RULES,
    *TIME_RULES,
    *TF_RULES,
    *PERF_RULES,
    *LOG_RULES,
)
_SNAPSHOT_RULE_IDS = {rule.id for rule in SNAPSHOT_RULES}


class UnknownSnapshotRule(LookupError):
    """The supplied identifier has no evaluator in this snapshot registry."""


def evaluate_snapshot(
    snapshot: Snapshot,
    *,
    settings: RuleConfig | None = None,
    log_signatures: tuple[LogSignature, ...] = (),
    extra_rules: tuple[Rule, ...] = (),
    rule_id: str | None = None,
) -> list[Finding]:
    if extra_rules:
        ids = {rule.id for rule in extra_rules}
        if len(ids) != len(extra_rules) or ids & _SNAPSHOT_RULE_IDS:
            raise ValueError(
                "Custom rule IDs must be unique and distinct from built-in rules"
            )
    rules: tuple[Rule, ...] = (*SNAPSHOT_RULES, *extra_rules)
    if rule_id is not None:
        rules = tuple(rule for rule in rules if rule.id == rule_id)
        if not rules:
            raise UnknownSnapshotRule(rule_id)
    ctx = RuleContext(snapshot, settings or RuleConfig(), log_signatures)
    return [finding for rule in rules for finding in rule.evaluate(ctx)]
