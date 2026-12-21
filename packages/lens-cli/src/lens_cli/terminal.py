"""Keyboard-first diagnostic views for a local or remote terminal."""

from collections.abc import Callable

from lens_core.diagnostics import health_report
from lens_core.models import Finding, Snapshot
from lens_core.rules import evaluate_snapshot
from lens_server.copilot import Copilot, CopilotAnswer, CopilotRequest
from rich.text import Text
from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import VerticalScroll
from textual.widgets import (
    DataTable,
    Footer,
    Input,
    Static,
    TabbedContent,
    TabPane,
    Tree,
)

from lens_cli.connection import ConnectionFailure


class LensTerminal(App[None]):
    TITLE = "RosLens terminal diagnostics"
    AUTO_FOCUS = None
    CSS = """
    #terminal-status, #terminal-detail { height: 1; padding: 0 1; }
    #terminal-status { text-style: bold; }
    #terminal-filter, #terminal-question { height: 3; }
    #diagnostics-tabs { height: 1fr; }
    TabPane { height: 1fr; padding: 0 1; }
    DataTable, Tree, VerticalScroll { height: 1fr; }
    #terminal-answer { padding: 1 0; }
    """
    BINDINGS = [
        Binding(str(index), f"show('{section}')", section.title(), show=False)
        for index, section in enumerate(
            ("overview", "graph", "topics", "tf", "findings", "logs", "ask"), 1
        )
    ] + [
        Binding("slash", "filter", "Filter"),
        Binding("e", "explain", "Explain"),
        Binding("m", "mute", "Mute in terminal"),
        Binding("question_mark", "help", "Help"),
        Binding("q", "quit", "Quit"),
    ]

    def __init__(
        self, snapshot: Snapshot, refresh: Callable[[], Snapshot] | None = None
    ) -> None:
        super().__init__()
        self.snapshot = snapshot
        self.refresh_source = refresh
        self.findings: list[Finding] = []
        self.hidden: set[str] = set()
        self.selected_finding: str | None = None
        self.busy = False
        self.assistant = Copilot()

    def compose(self) -> ComposeResult:
        yield Static(id="terminal-status", markup=False)
        yield Input(
            placeholder="Filter observed names or findings", id="terminal-filter"
        )
        with TabbedContent(initial="overview", id="diagnostics-tabs"):
            with TabPane("Overview", id="overview"), VerticalScroll():
                yield Static(id="terminal-overview", markup=False)
            with TabPane("Graph", id="graph"):
                yield Tree("Observed ROS graph", id="terminal-graph")
            with TabPane("Topics", id="topics"):
                yield DataTable(id="terminal-topics", cursor_type="row")
            with TabPane("TF", id="tf"):
                yield Tree("Observed transforms", id="terminal-tf")
            with TabPane("Findings", id="findings"):
                yield DataTable(id="terminal-findings", cursor_type="row")
            with TabPane("Logs", id="logs"), VerticalScroll():
                yield Static(id="terminal-logs", markup=False)
            with TabPane("Ask", id="ask"):
                yield Input(
                    placeholder="Ask about observed ROS evidence",
                    id="terminal-question",
                )
                with VerticalScroll():
                    yield Static(id="terminal-answer", markup=False)
        yield Static(
            "1–7 views · / filter · Enter inspect · e explain · m mute · q quit",
            id="terminal-detail",
            markup=False,
        )
        yield Footer()

    def on_mount(self) -> None:
        self.query_one("#terminal-topics", DataTable).add_columns(
            "Topic", "Type", "Hz", "Messages"
        )
        self.query_one("#terminal-findings", DataTable).add_columns(
            "Rule", "Severity", "Finding"
        )
        self.render_observations()
        self.set_focus(None)
        if self.refresh_source is not None:
            self.set_interval(2, self.poll_source)

    @work(thread=True, group="source")
    def refresh_snapshot(self) -> None:
        try:
            if self.refresh_source is not None:
                self.call_from_thread(self.with_snapshot, self.refresh_source())
        except (ConnectionFailure, ValueError):
            self.call_from_thread(
                self.query_one("#terminal-status", Static).update,
                "Source unavailable · showing last observation",
            )
        finally:
            self.call_from_thread(setattr, self, "busy", False)

    def poll_source(self) -> None:
        if not self.busy:
            self.busy = True
            self.refresh_snapshot()

    def with_snapshot(self, snapshot: Snapshot) -> None:
        self.snapshot = snapshot
        self.render_observations()

    def render_observations(self) -> None:
        snapshot = self.snapshot
        self.findings = evaluate_snapshot(snapshot)
        report = health_report(snapshot, self.findings)
        self.query_one("#terminal-status", Static).update(
            f"{snapshot.source_id} · {snapshot.ros_distro} · Domain {snapshot.domain_id} · {report.score}/100"
        )
        needle = self.query_one("#terminal-filter", Input).value.strip().casefold()

        def visible(value: str) -> bool:
            return needle in value.casefold()

        self.query_one("#terminal-overview", Static).update(
            f"Observed {len(snapshot.nodes)} nodes and {len(snapshot.topics)} topics\n"
            f"Captured {snapshot.ts.isoformat()}\n"
            f"{len(report.findings)} deterministic findings"
        )
        topics = self.query_one("#terminal-topics", DataTable)
        topics.clear()
        for item in snapshot.topics:
            types = ", ".join(item.types)
            if visible(item.name + " " + types):
                stats = item.stats
                hz = (
                    "—"
                    if stats is None or stats.hz_avg is None
                    else f"{stats.hz_avg:.2f}"
                )
                count = "—" if stats is None else str(stats.msg_count)
                topics.add_row(Text(item.name), Text(types), hz, count, key=item.name)
        graph = self.query_one("#terminal-graph", Tree)
        graph.clear()
        groups = {}
        for node in snapshot.nodes:
            if visible(node.fqn):
                if node.namespace not in groups:
                    groups[node.namespace] = graph.root.add(
                        Text(node.namespace), expand=True
                    )
                part = groups[node.namespace].add(Text(node.fqn), data=node.fqn)
                for endpoint in node.endpoints:
                    part.add_leaf(
                        Text(f"{endpoint.kind} {endpoint.topic}"), data=endpoint.topic
                    )
        graph.root.expand()
        tf = self.query_one("#terminal-tf", Tree)
        tf.clear()
        parents = {}
        for frame in snapshot.tf.frames:
            if visible(frame.id):
                parent = frame.parent or "Unattached"
                if parent not in parents:
                    parents[parent] = tf.root.add(Text(parent), expand=True)
                parents[parent].add_leaf(Text(frame.id), data=frame.id)
        tf.root.expand()
        findings = self.query_one("#terminal-findings", DataTable)
        findings.clear()
        for item in report.findings:
            if item.id not in self.hidden and visible(
                f"{item.rule_id} {item.title} {item.summary}"
            ):
                findings.add_row(
                    item.rule_id, item.severity, Text(item.title), key=item.id
                )
        logs = [
            f"{item.ts:%H:%M:%S} {item.level} {item.node} {item.message}"
            for item in snapshot.logs
            if visible(f"{item.node} {item.message}")
        ]
        self.query_one("#terminal-logs", Static).update(
            "\n".join(logs[-200:]) or "No matching log records."
        )

    def on_input_changed(self, event: Input.Changed) -> None:
        if event.input.id == "terminal-filter":
            self.render_observations()

    def show_answer(self, answer: CopilotAnswer) -> None:
        lines = [answer.answer]
        for ref in answer.references:
            lines.append(f"{ref.title} · {ref.url}\n{ref.excerpt}\n{ref.attribution}")
        self.query_one("#terminal-answer", Static).update("\n\n".join(lines))

    def on_input_submitted(self, event: Input.Submitted) -> None:
        if event.input.id == "terminal-question" and event.value.strip():
            answer = self.assistant.answer(
                CopilotRequest(question=event.value.strip()),
                self.snapshot,
                self.findings,
            )
            self.show_answer(answer)
        elif event.input.id == "terminal-filter":
            self.set_focus(None)

    def on_data_table_row_selected(self, event: DataTable.RowSelected) -> None:
        key = event.row_key.value
        if event.data_table.id == "terminal-findings" and key is not None:
            self.selected_finding = key
            finding = next((item for item in self.findings if item.id == key), None)
            if finding is not None:
                self.query_one("#terminal-detail", Static).update(finding.summary)
        elif key is not None:
            self.query_one("#terminal-detail", Static).update(key)

    def on_tree_node_selected(self, event: Tree.NodeSelected) -> None:
        if event.node.data:
            self.query_one("#terminal-detail", Static).update(event.node.data)

    def action_show(self, section: str) -> None:
        self.query_one("#diagnostics-tabs", TabbedContent).active = section

    def action_filter(self) -> None:
        self.query_one("#terminal-filter", Input).focus()

    def action_explain(self) -> None:
        if self.selected_finding is not None:
            request = CopilotRequest(
                question="Explain the selected finding",
                mode="explain",
                finding_id=self.selected_finding,
            )
            answer = self.assistant.answer(request, self.snapshot, self.findings)
            self.show_answer(answer)
            self.action_show("ask")

    def action_mute(self) -> None:
        if self.selected_finding is not None:
            self.hidden.add(self.selected_finding)
            self.render_observations()
            self.query_one("#terminal-detail", Static).update(
                "Finding muted in this terminal session"
            )

    def action_help(self) -> None:
        self.query_one("#terminal-detail", Static).update(
            "1 Overview · 2 Graph · 3 Topics · 4 TF · 5 Findings · 6 Logs · 7 Ask"
        )
