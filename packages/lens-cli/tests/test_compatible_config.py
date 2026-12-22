import json
from argparse import Namespace

import pytest
from lens_cli import providers


def test_hosted_unavailable(tmp_path):
    config = tmp_path / "hosted.json"
    config.write_text('{"provider":"hosted"}')
    with pytest.raises(ValueError, match="Hosted Copilot is not available"):
        providers._load_config(config, compatible=True)


def test_local_compatible_dashboard_and_ask(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setattr(providers.sys.stdin, "isatty", lambda: True)
    config = tmp_path / "config.json"
    config.write_text(
        json.dumps(
            dict(
                provider="openai",
                model="fixture",
                base_url="http://127.0.0.1:11434/v1",
                input_usd_per_million="0",
                output_usd_per_million="0",
                daily_cap_microusd=0,
            )
        )
    )
    args = Namespace(
        anthropic_config=config,
        provider_cap_microusd=0,
        provider_audit=tmp_path / "dashboard.log",
    )
    with providers.dashboard_provider(args) as client:
        assert client.meter().daily_cap_microusd == 0
    args.provider_audit = tmp_path / "ask.log"
    with providers._reviewed_provider(args, 1, compatible=True) as (adapter, _):
        assert isinstance(adapter, providers.CompatibleProvider)
    with pytest.raises(ValueError, match="dashboard and live"):
        providers._load_config(config)
