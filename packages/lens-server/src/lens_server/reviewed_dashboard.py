"""Loopback dashboard access to a locally reviewed, metered Copilot."""

from collections.abc import Sequence
from threading import Lock

from lens_core.models import Contract, Finding, Snapshot

from lens_server.copilot import Copilot, CopilotAnswer, CopilotRequest
from lens_server.provider_budget import DailySpendLedger


class DashboardMeter(Contract):
    session_reserved_microusd: int
    session_cap_microusd: int
    daily_usage_microusd: int
    daily_cap_microusd: int


class ReviewedDashboard:
    def __init__(self, copilot: Copilot, ledger: DailySpendLedger) -> None:
        self.copilot = copilot
        self._ledger = ledger
        self._review = Lock()

    def meter(self) -> DashboardMeter:
        session_used, session_cap = self.copilot.session_usage()
        daily_used, daily_cap = self._ledger.daily_usage()
        return DashboardMeter(
            session_reserved_microusd=session_used,
            session_cap_microusd=session_cap,
            daily_usage_microusd=daily_used,
            daily_cap_microusd=daily_cap,
        )

    def answer(
        self, request: CopilotRequest, snapshot: Snapshot, findings: Sequence[Finding]
    ) -> CopilotAnswer:
        if not self._review.acquire(blocking=False):
            answer = self.copilot.answer(
                request.model_copy(update={"local_only": True}), snapshot, findings
            )
            answer.fallback_reason = "review_denied"
            return answer
        try:
            status = self.meter()
            if self.copilot.estimate_run(request.mode) > min(
                status.session_cap_microusd - status.session_reserved_microusd,
                status.daily_cap_microusd - status.daily_usage_microusd,
            ):
                answer = self.copilot.answer(
                    request.model_copy(update={"local_only": True}), snapshot, findings
                )
                answer.fallback_reason = "budget"
                return answer
            return self.copilot.answer(request, snapshot, findings)
        finally:
            self._review.release()
