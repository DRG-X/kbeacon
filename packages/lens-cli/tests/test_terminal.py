import asyncio
from pathlib import Path

from lens_cli.connection import load_snapshot
from lens_cli.terminal import LensTerminal
from textual.widgets import DataTable, Input, Static, TabbedContent

FIXTURE = (
    Path(__file__).resolve().parents[3]
    / "fixtures/snapshots/jazzy-fastrtps-qos_001.json"
)


def test_terminal_navigates_and_explains_in_eighty_by_twenty_four(monkeypatch) -> None:
    monkeypatch.setenv("NO_COLOR", "1")
    app = LensTerminal(load_snapshot(FIXTURE))

    async def operate() -> None:
        async with app.run_test(size=(80, 24)) as pilot:
            await pilot.press("3")
            assert app.query_one(TabbedContent).active == "topics"
            topics = app.query_one("#terminal-topics", DataTable)
            assert topics.row_count > 1
            await pilot.press("slash")
            app.query_one("#terminal-filter", Input).value = "fixture_qos"
            await pilot.pause()
            assert topics.row_count == 1
            await pilot.press("enter", "5")
            assert app.query_one(TabbedContent).active == "findings"
            table = app.query_one("#terminal-findings", DataTable)
            assert table.row_count == 1
            table.focus()
            await pilot.press("enter", "e")
            assert app.query_one(TabbedContent).active == "ask"
            assert (
                "BEST_EFFORT"
                in app.query_one("#terminal-answer", Static).render().plain
            )

    asyncio.run(operate())
