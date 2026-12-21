import sqlite3
from concurrent.futures import ThreadPoolExecutor

import pytest
from lens_server.provider_budget import DailySpendLedger, ProviderBudgetExceeded


def test_daily_budget_persists_and_reservation_is_atomic(tmp_path):
    path = tmp_path / "private" / "budget.sqlite3"

    def reserve(_):
        try:
            return DailySpendLedger(path, 100).reserve(30)
        except ProviderBudgetExceeded:
            return None

    with ThreadPoolExecutor(max_workers=5) as pool:
        accepted = [item for item in pool.map(reserve, range(5)) if item]
    assert len(accepted) == 3
    ledger = DailySpendLedger(path, 100)
    ledger.settle(accepted[0], 2)
    ledger.settle(accepted[0], 2)
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT micro_usd FROM spend").fetchone() == (62,)
        assert db.execute("SELECT COUNT(*) FROM pending").fetchone() == (2,)
    with pytest.raises(ProviderBudgetExceeded):
        ledger.reserve(39)
    assert ledger.reserve(38)
    assert path.stat().st_mode & 0o777 == 0o600


def test_public_budget_path_refuses_egress_boundary(tmp_path):
    path = tmp_path / "exposed"
    path.mkdir()
    path.chmod(0o755)
    with pytest.raises(ValueError, match="directory must be private"):
        DailySpendLedger(path / "budget.sqlite3", 20).reserve(10)
    assert not list(path.iterdir())
