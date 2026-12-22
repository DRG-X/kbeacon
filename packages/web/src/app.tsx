import { Dock, SignalPath, useTimeline } from "./signal";
import {
  lazy,
  Suspense,
  useCallback,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Activity,
  Box,
  FolderSearch,
  GitPullRequest,
  CircleAlert,
  ClipboardList,
  Database,
  Command,
  LayoutDashboard,
  Network,
  PlugZap,
  Radio,
  RotateCw,
  ScrollText,
  Search,
  Settings,
  Timer,
  ShieldCheck,
  Waypoints,
} from "lucide-react";

import {
  api,
  ApiError,
  displayAge,
  logKey,
  matchesSearch,
  readApi,
  readFindings,
  readGraph,
  readLogs,
  runDoctor,
  STALE_MS,
  type Finding,
  type LogEntry,
  type Snapshot,
} from "./data";
import { CopilotControl } from "./copilot";
import { Inspector } from "./inspector";
import { count } from "./local-diagnostics";
import { SetupWizard } from "./onboarding";
import { SearchField } from "./ui";
import type { ScaffoldReceipt } from "./workspaces";
import {
  FindingsView,
  FramesView,
  LogsView,
  NodesView,
  Overview,
  SettingsView,
  TopicsView,
  type Entity,
} from "./views";

const GraphView = lazy(() => import("./graph"));
const BagsView = lazy(() => import("./bags"));
const PipelinesView = lazy(() => import("./pipelines"));
const WorkspaceView = lazy(async () => ({
  default: (await import("./workspaces")).WorkspaceView,
}));
const MigrateView = lazy(async () => ({
  default: (await import("./workspaces")).MigrateView,
}));
const PRODUCT_NAME = __PRODUCT_NAME__;
const POLL_MS = 2_000;
const NO_FINDINGS: readonly Finding[] = [];
const NO_LOGS: readonly LogEntry[] = [];

const NAV = [
  { name: "Overview", icon: LayoutDashboard },
  { name: "Graph", icon: Network },
  { name: "Topics", icon: Radio },
  { name: "TF", icon: Waypoints },
  { name: "Nodes", icon: Box },
  { name: "Logs", icon: ScrollText },
  { name: "Findings", icon: ClipboardList },
  { name: "Bags", icon: Database },
  { name: "Workspace", icon: FolderSearch },
  { name: "Migrate", icon: GitPullRequest },
  { name: "Pipelines", icon: Timer },
  { name: "Settings", icon: Settings },
] as const;
type Screen = (typeof NAV)[number]["name"];

const DESCRIPTIONS: Record<Screen, string> = {
  Overview: "Health and activity from the current ROS 2 source.",
  Graph: "Follow publishers, topics, and subscribers across the ROS graph.",
  Topics: "Inspect message rates, endpoint counts, and QoS.",
  TF: "Inspect frame hierarchy, transform age, and conflicting parents.",
  Nodes: "Explore observed processes, endpoints, and parameters.",
  Logs: "Review captured messages from /rosout.",
  Findings: "Review deterministic rules, evidence, and fix hints.",
  Bags: "Index a recording, inspect its timeline, and export a local report.",
  Workspace: "Inspect declared packages, code and the observed runtime graph.",
  Migrate: "Preview sourced changes between supported ROS 2 releases.",
  Pipelines:
    "Compare stage latency with observed correlation and timing evidence.",
  Settings: "Change appearance and inspect the local server.",
};

function Loading() {
  return (
    <div className="panel loading" role="status">
      <span>Loading diagnostics…</span>
      <div aria-hidden="true" />
      <div aria-hidden="true" />
      <div aria-hidden="true" />
    </div>
  );
}

function SourceUnavailable({
  disconnected,
  reload,
  openSetup,
  setupComplete,
}: {
  disconnected: boolean;
  reload: () => void;
  openSetup: () => void;
  setupComplete: boolean;
}) {
  const [showChecks, setShowChecks] = useState(false);
  const Icon = disconnected ? PlugZap : CircleAlert;
  return (
    <section className="panel source-unavailable" aria-label="Source status">
      <div className="source-icon">
        <Icon size={27} aria-hidden="true" />
      </div>
      <h2>
        {disconnected ? "No ROS graph found" : "Could not load the ROS graph"}
      </h2>
      <p>
        {disconnected
          ? "Start the observer in a sourced ROS 2 environment, then check the source again."
          : "Check that the local server is running and retry the request."}
      </p>
      <div className="inspect-actions">
        <button
          type="button"
          className="button button-primary"
          onClick={reload}
        >
          <RotateCw size={16} aria-hidden="true" /> Check source
        </button>
        {disconnected && !setupComplete && (
          <button type="button" className="button" onClick={openSetup}>
            First-run setup
          </button>
        )}
        {disconnected && (
          <button
            type="button"
            className="button"
            aria-expanded={showChecks}
            onClick={() => setShowChecks(!showChecks)}
          >
            Discovery checklist
          </button>
        )}
      </div>
      {disconnected && (
        <p>
          Load demo from a terminal with <code>roslens demo --port 7778</code>.
        </p>
      )}
      {disconnected && showChecks && (
        <ol className="discovery">
          <li>
            Source the ROS 2 distribution and start <code>lens up</code>.
          </li>
          <li>
            Match <code>ROS_DOMAIN_ID</code> and <code>RMW_IMPLEMENTATION</code>{" "}
            with the ROS processes.
          </li>
          <li>
            Check discovery range or <code>ROS_LOCALHOST_ONLY</code>.
          </li>
          <li>Check the observer logs for connection errors.</li>
        </ol>
      )}
    </section>
  );
}

function CommandPalette({
  dialog,
  snapshot,
  findings,
  go,
  inspect,
  doctor,
}: {
  dialog: React.RefObject<HTMLDialogElement>;
  snapshot: Snapshot | undefined;
  findings: readonly Finding[];
  go: (screen: Screen) => void;
  inspect: (entity: Entity, navigate?: boolean) => void;
  doctor: (() => void) | undefined;
}) {
  const [search, setSearch] = useState("");
  const options: { title: string; kind: string; execute: () => void }[] =
    NAV.map(({ name }) => ({
      title: name,
      kind: "Screen",
      execute: () => go(name),
    }));
  if (snapshot) {
    const entities: { kind: Entity["kind"]; id: string; title: string }[] = [
      ...(snapshot.nodes?.map(({ fqn }) => ({
        kind: "node" as const,
        id: fqn,
        title: fqn,
      })) ?? []),
      ...(snapshot.topics?.map(({ name }) => ({
        kind: "topic" as const,
        id: name,
        title: name,
      })) ?? []),
      ...(snapshot.tf?.frames?.map(({ id }) => ({
        kind: "frame" as const,
        id,
        title: id,
      })) ?? []),
      ...findings.map(({ id, title, rule_id }) => ({
        kind: "finding" as const,
        id,
        title: `${rule_id} · ${title}`,
      })),
    ];
    if (doctor)
      options.push({ title: "Run Doctor", kind: "Action", execute: doctor });
    for (const { kind, id, title } of entities) {
      if (search && matchesSearch(title, search))
        options.push({
          title,
          kind,
          execute: () => inspect({ kind, id }, true),
        });
      if (options.length > 80) break;
    }
  }
  const matches = options
    .filter(({ title }) => matchesSearch(title, search))
    .slice(0, 40);
  function execute(option: (typeof matches)[number]) {
    dialog.current?.close();
    setSearch("");
    option.execute();
  }
  return (
    <dialog
      className="palette"
      aria-label="Command palette"
      ref={dialog}
      onClose={() => setSearch("")}
    >
      <form
        onSubmit={(event) => {
          event.preventDefault();
          if (matches[0]) execute(matches[0]);
        }}
      >
        <SearchField
          label="Find a screen, node, topic, or rule"
          value={search}
          onChange={setSearch}
        />
        {matches.length ? (
          <ul className="palette-menu">
            {matches.map((option, index) => (
              <li key={option.title + index}>
                <button type="button" onClick={() => execute(option)}>
                  <span>{option.title}</span>
                  <small>{option.kind}</small>
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No matching commands or entities.</p>
        )}
        <button
          className="text-button palette-close"
          type="button"
          onClick={() => dialog.current?.close()}
        >
          Close <kbd>Esc</kbd>
        </button>
      </form>
    </dialog>
  );
}

export function App() {
  const demo = new URLSearchParams(window.location.search).get("demo") === "1";
  const [tour, setTour] = useState(demo ? 1 : 0);
  const [screen, setScreen] = useState<Screen>(demo ? "Findings" : "Overview");
  const [source, setSource] = useState(demo ? "qos_001" : "");
  const [theme, setTheme] = useState<"dark" | "light">(() =>
    localStorage.getItem("roslens-theme") === "light" ? "light" : "dark",
  );
  const [selected, setSelected] = useState<Entity | undefined>();
  const [category, setCategory] = useState("");
  const [now, setNow] = useState(Date.now);
  const [setupComplete, setSetupComplete] = useState(
    () => localStorage.getItem("roslens-setup") === "complete",
  );
  const [scaffoldReceipts, setScaffoldReceipts] = useState<ScaffoldReceipt[]>(
    [],
  );
  const dialog = useRef<HTMLDialogElement>(null);
  const setup = useRef<HTMLDialogElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    localStorage.setItem("roslens-theme", theme);
  }, [theme]);

  useEffect(() => {
    document.title = PRODUCT_NAME + " · ROS 2 diagnostics";
    const timer = setInterval(() => setNow(Date.now()), 1_000);
    function keyboard(event: KeyboardEvent) {
      if (!(event.ctrlKey || event.metaKey) || event.key.toLowerCase() !== "k")
        return;
      event.preventDefault();
      if (dialog.current?.open) dialog.current.close();
      else dialog.current?.showModal();
    }
    window.addEventListener("keydown", keyboard);
    return () => {
      clearInterval(timer);
      window.removeEventListener("keydown", keyboard);
    };
  }, []);
  useEffect(() => {
    const browserError = () => count("browser_error");
    const unhandledRejection = () => count("unhandled_rejection");
    window.addEventListener("error", browserError);
    window.addEventListener("unhandledrejection", unhandledRejection);
    return () => {
      window.removeEventListener("error", browserError);
      window.removeEventListener("unhandledrejection", unhandledRejection);
    };
  }, []);

  const graph = useQuery({
    queryKey: ["graph", source],
    queryFn: () => readGraph(source),
    refetchInterval: POLL_MS,
  });
  const current = graph.data;
  const checkSource = async () => {
    count("source_check");
    const result = await graph.refetch();
    return !result.isError && (result.data?.nodes?.length ?? 0) > 0;
  };
  const openSetup = () => setup.current?.showModal();
  const sourceList = useQuery({
    queryKey: ["sources"],
    queryFn: () => readApi(api.GET("/api/v1/sources")),
    refetchInterval: POLL_MS,
  });
  const version = useQuery({
    queryKey: ["version"],
    queryFn: () => readApi(api.GET("/api/v1/version")),
    staleTime: Infinity,
  });
  const sourceId = current?.source_id ?? source;
  const findingsQuery = useQuery({
    queryKey: ["findings", sourceId],
    queryFn: () => readFindings(sourceId),
    enabled: !!current,
    refetchInterval: POLL_MS,
  });
  const logsQuery = useQuery({
    queryKey: ["logs", sourceId],
    queryFn: () => readLogs(sourceId),
    enabled: !!current,
    refetchInterval: POLL_MS,
  });
  const doctor = useMutation({
    mutationFn: runDoctor,
    onSuccess: () => void findingsQuery.refetch(),
  });
  const { samples, frozen, setCursor } = useTimeline(
    current,
    findingsQuery.data ?? NO_FINDINGS,
    logsQuery.data ?? current?.logs ?? NO_LOGS,
  );
  const historical = !!frozen;
  const snapshot = frozen?.snapshot ?? current;
  const [focusTopic, setFocusTopic] = useState<string>();
  const help = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    function keys(e: KeyboardEvent) {
      if (
        e.key === "?" &&
        !document.querySelector("dialog[open]") &&
        !(
          e.target instanceof HTMLInputElement ||
          e.target instanceof HTMLTextAreaElement
        )
      )
        help.current?.showModal();
    }
    window.addEventListener("keydown", keys);
    return () => window.removeEventListener("keydown", keys);
  }, []);
  const report =
    !historical && doctor.data?.source_id === snapshot?.source_id
      ? doctor.data
      : undefined;
  const findings =
    frozen?.findings ?? findingsQuery.data ?? report?.findings ?? NO_FINDINGS;
  const logs = frozen?.logs ?? logsQuery.data ?? snapshot?.logs ?? NO_LOGS;
  const age = snapshot ? Math.max(0, now - Date.parse(snapshot.ts)) : 0;
  const recorded =
    demo &&
    ["qos_001", "healthy", "nav2-simulation"].includes(sourceId) &&
    sourceList.data?.includes("healthy") &&
    sourceList.data?.includes("qos_001");
  const fault = findings.find(
    (finding) =>
      finding.rule_id === "QOS-001" &&
      finding.entities.includes("/fixture_qos"),
  );
  const stale = !historical && !!snapshot && !recorded && age > STALE_MS;
  const disconnected =
    graph.error instanceof ApiError && graph.error.status === 503;
  const status = historical
    ? "Paused"
    : disconnected
      ? "Disconnected"
      : graph.isError
        ? "Unavailable"
        : recorded && snapshot
          ? "Recorded demo"
          : stale
            ? "Stale"
            : snapshot
              ? "Live"
              : "Connecting";
  const sources = [
    ...new Set([...(sourceList.data ?? []), ...(source ? [source] : [])]),
  ].sort();

  function go(next: Screen, filter = "") {
    setTour(0);
    setFocusTopic(undefined);
    setScreen(next);
    setSelected(undefined);
    setCategory(filter);
    requestAnimationFrame(() => heading.current?.focus());
  }

  function inspect(entity: Entity, navigate = false) {
    const page: Record<Entity["kind"], Screen> = {
      node: "Nodes",
      topic: "Topics",
      frame: "TF",
      finding: "Findings",
      log: "Logs",
    };
    if (navigate) go(page[entity.kind]);
    setSelected(entity);
  }

  const selectedId = selected?.id;
  const inspectGraph = useCallback((kind: "node" | "topic", id: string) => {
    setSelected({ kind, id });
  }, []);
  const usesGraph = ![
    "Settings",
    "Bags",
    "Pipelines",
    "Workspace",
    "Migrate",
  ].includes(screen);
  const activeFinding =
    selected?.kind === "finding"
      ? findings.find((f) => f.id === selected.id)
      : findings.find((f) => f.status === "open");
  const topic = activeFinding?.entities.find((id) =>
    snapshot?.topics?.some((t) => t.name === id),
  );
  function reveal(fix: boolean) {
    if (!activeFinding) return;
    inspect({ kind: "finding", id: activeFinding.id }, true);
    requestAnimationFrame(() => {
      const el = document.querySelector<HTMLElement>(
        fix ? "#signal-fix" : ".inspector .evidence summary",
      );
      el?.focus();
      el?.scrollIntoView({ block: "nearest" });
    });
  }
  let content: ReactNode;
  if (screen === "Bags")
    content = (
      <Suspense fallback={<Loading />}>
        <BagsView />
      </Suspense>
    );
  else if (screen === "Pipelines")
    content = (
      <Suspense fallback={<Loading />}>
        <PipelinesView />
      </Suspense>
    );
  else if (screen === "Workspace")
    content = (
      <Suspense fallback={<Loading />}>
        <WorkspaceView
          source={sourceId}
          live={!!snapshot}
          receipts={scaffoldReceipts}
          setReceipts={setScaffoldReceipts}
        />
      </Suspense>
    );
  else if (screen === "Migrate")
    content = (
      <Suspense fallback={<Loading />}>
        <MigrateView />
      </Suspense>
    );
  else if (screen === "Settings")
    content = (
      <SettingsView
        theme={theme}
        onTheme={setTheme}
        version={version.data?.version}
        snapshot={snapshot}
        onSetup={openSetup}
      />
    );
  else if (!snapshot)
    content = graph.isPending ? (
      <Loading />
    ) : (
      <SourceUnavailable
        disconnected={disconnected}
        reload={checkSource}
        openSetup={openSetup}
        setupComplete={setupComplete}
      />
    );
  else {
    switch (screen) {
      case "Overview":
        content = (
          <Overview
            snapshot={snapshot}
            findings={findings.filter(
              (finding) =>
                finding.status === "open" || finding.status === "ack",
            )}
            logs={logs}
            report={report}
            onSelect={inspect}
            onOpenGraph={() => go("Graph")}
            onOpenFindings={(filter) => go("Findings", filter)}
          />
        );
        break;
      case "Graph":
        content = (
          <Suspense fallback={<Loading />}>
            <GraphView
              key={sourceId}
              live={status === "Live" && !historical}
              {...(focusTopic ? { focusTopic } : {})}
              snapshot={snapshot}
              findings={findings}
              onSelect={inspectGraph}
            />
          </Suspense>
        );
        break;
      case "Topics":
        content = (
          <TopicsView
            history={samples
              .slice(0, frozen ? samples.indexOf(frozen) + 1 : undefined)
              .slice(-20)
              .map((sample) => sample.snapshot)}
            snapshot={snapshot}
            onSelect={inspect}
            selected={selectedId}
          />
        );
        break;
      case "TF":
        content = (
          <FramesView
            snapshotTime={snapshot.ts}
            historical={historical}
            frames={snapshot.tf?.frames ?? []}
            source={snapshot.source_id}
            onSelect={inspect}
            selected={selectedId}
          />
        );
        break;
      case "Nodes":
        content = (
          <NodesView
            nodes={snapshot.nodes ?? []}
            findings={findings}
            onSelect={inspect}
            selected={selectedId}
          />
        );
        break;
      case "Logs":
        content = (
          <LogsView
            logs={logs}
            onSelect={inspect}
            selected={
              selected?.kind === "log" &&
              logs.some((log) => logKey(log) === selectedId)
                ? selectedId
                : undefined
            }
          />
        );
        break;
      case "Findings":
        content = (
          <FindingsView
            findings={findings}
            category={category}
            onCategory={setCategory}
            onSelect={inspect}
            selected={selectedId}
          />
        );
        break;
    }
  }

  return (
    <div className="app-shell">
      <a className="skip-link" href="#main">
        Skip to diagnostics
      </a>
      <header className="topbar">
        <button className="brand" type="button" onClick={() => go("Overview")}>
          <span className="brand-icon">
            <Activity size={22} aria-hidden="true" />
          </span>
          {PRODUCT_NAME}
        </button>
        <div className="source-bar">
          <span className="connection" data-status={status}>
            <span className="status-dot" aria-hidden="true" />
            {status}
          </span>
          {sources.length > 0 && (
            <label className="select-source">
              <span className="sr-only">ROS source</span>
              <select
                value={source}
                onChange={(event) => {
                  setTour(0);
                  setCursor(undefined);
                  setFocusTopic(undefined);
                  setSource(event.target.value);
                  setSelected(undefined);
                  doctor.reset();
                }}
              >
                <option value="">Latest source</option>
                {sources.map((item) => (
                  <option key={item}>{item}</option>
                ))}
              </select>
            </label>
          )}
          {snapshot && (
            <div className="source-meta">
              <span title="Source">{snapshot.source_id}</span>
              <span>Domain {snapshot.domain_id}</span>
              <span>{snapshot.ros_distro}</span>
              <span title="ROS middleware">{snapshot.rmw}</span>
            </div>
          )}
        </div>
        <button
          type="button"
          className="button help-toggle"
          aria-label="Keyboard shortcuts"
          onClick={() => help.current?.showModal()}
        >
          ?
        </button>
        <CopilotControl
          key={sourceId}
          source={sourceId}
          available={!!snapshot && !historical}
        />
        <button
          type="button"
          className="button palette-trigger"
          onClick={() => dialog.current?.showModal()}
          aria-label="Search K"
          aria-keyshortcuts="Control+K"
        >
          <Search size={16} aria-hidden="true" />
          <span>Search</span>
          <kbd aria-hidden="true">
            <Command size={12} aria-hidden="true" /> K
          </kbd>
        </button>
      </header>
      <div className="app-body">
        <nav className="navigation" aria-label="Dashboard screens">
          {NAV.map(({ name, icon: Icon }) => (
            <button
              key={name}
              type="button"
              aria-current={screen === name ? "page" : undefined}
              onClick={() => go(name)}
            >
              <Icon size={18} aria-hidden="true" />
              <span>{name}</span>
            </button>
          ))}
        </nav>
        <main id="main" tabIndex={-1}>
          <div className="page-heading">
            <div>
              <h1 tabIndex={-1} ref={heading}>
                {screen}
              </h1>
              <p>{DESCRIPTIONS[screen]}</p>
            </div>
            {snapshot && usesGraph && (
              <button
                type="button"
                className="button button-primary run-doctor"
                onClick={() => {
                  count("doctor_run");
                  doctor.mutate(sourceId);
                }}
                disabled={doctor.isPending || historical}
              >
                <Activity size={16} aria-hidden="true" />{" "}
                {doctor.isPending ? "Checking…" : "Run Doctor"}
              </button>
            )}
          </div>
          {tour > 0 && recorded && fault && (
            <section className="demo-tour" aria-label="Recorded demo tour">
              <div aria-live="polite">
                <strong>
                  Demo · {tour} of 3 ·{" "}
                  {["Finding", "Graph", "Evidence"][tour - 1]}
                </strong>
                <p>
                  {tour === 1 ? (
                    <>
                      The subscriber gets no data on <code>/fixture_qos</code>.
                      Look for <code>QOS-001</code> in the recorded findings.
                    </>
                  ) : tour === 2 ? (
                    <>
                      Follow <code>/fixture_qos</code> from publisher to
                      subscriber. The topic exists even though the endpoints
                      cannot connect.
                    </>
                  ) : (
                    <>
                      The publisher offers best effort. The subscriber requires
                      reliable delivery. Expand Evidence to inspect both
                      profiles, then compare with a separate healthy recording.
                    </>
                  )}
                </p>
              </div>
              <button
                className="button button-primary"
                type="button"
                onClick={() => {
                  if (tour === 1) {
                    go("Graph");
                    setTour(2);
                  } else if (tour === 2) {
                    inspect({ kind: "finding", id: fault.id }, true);
                    setTour(3);
                  } else {
                    setSource("healthy");
                    doctor.reset();
                    go("Overview");
                  }
                }}
              >
                {tour === 1
                  ? "Trace the graph"
                  : tour === 2
                    ? "Inspect evidence"
                    : "Compare healthy graph"}
              </button>
              <button
                className="text-button"
                type="button"
                onClick={() => {
                  setTour(0);
                  heading.current?.focus();
                }}
              >
                End tour
              </button>
            </section>
          )}
          {activeFinding &&
            ["Overview", "Graph", "Findings"].includes(screen) && (
              <SignalPath
                finding={activeFinding}
                topic={topic}
                focus={() => {
                  if (topic) {
                    go("Graph");
                    setFocusTopic(topic);
                  } else reveal(false);
                }}
                open={reveal}
              />
            )}
          {snapshot && graph.isError && (
            <p className="inline-error" role="status">
              Live updates stopped. Showing the latest available snapshot.{" "}
              <button
                className="text-button"
                type="button"
                onClick={checkSource}
              >
                Retry
              </button>
            </p>
          )}
          {findingsQuery.isError &&
            (screen === "Findings" || screen === "Overview") && (
              <p className="inline-error" role="alert">
                Could not load findings.{" "}
                <button
                  className="text-button"
                  type="button"
                  onClick={() => void findingsQuery.refetch()}
                >
                  Retry
                </button>
              </p>
            )}
          {logsQuery.isError && screen === "Logs" && (
            <p className="inline-error" role="alert">
              Could not refresh logs.{" "}
              <button
                className="text-button"
                type="button"
                onClick={() => void logsQuery.refetch()}
              >
                Retry
              </button>
            </p>
          )}
          {!historical && doctor.isError && (
            <p className="inline-error" role="alert">
              Doctor could not evaluate this snapshot.{" "}
              <button
                className="text-button"
                type="button"
                onClick={() => doctor.mutate(sourceId)}
              >
                Retry
              </button>
            </p>
          )}
          <div
            className="workspace"
            data-inspecting={!!(snapshot && selected)}
            data-stale={stale}
          >
            <div className="view" key={screen}>
              {content}
            </div>
            {selected && snapshot && (
              <Dock>
                <Inspector
                  historical={historical}
                  key={selected.kind + selected.id}
                  entity={selected}
                  snapshot={snapshot}
                  findings={findings}
                  logs={logs}
                  onSelect={inspect}
                  onClose={() => {
                    setSelected(undefined);
                    if (tour === 3) setTour(0);
                  }}
                />
              </Dock>
            )}
          </div>
          <footer className="footer">
            <ShieldCheck size={16} aria-hidden="true" /> Read-only ROS 2
            development and diagnostics. RosLens is not a safety-critical
            monitor and never actuates the robot.
          </footer>
        </main>
      </div>
      <div
        className="signal-deck"
        role="region"
        aria-label="Timeline and connection"
      >
        {snapshot && usesGraph && (
          <div className="time-rail">
            <button
              type="button"
              className="button"
              aria-label={
                historical
                  ? "Resume observation timeline"
                  : samples.length < 2
                    ? "Snapshot observation timeline"
                    : "Pause observation timeline"
              }
              disabled={samples.length < 2 && !historical}
              onClick={() => {
                setSelected(undefined);
                setCursor(historical ? undefined : samples.at(-1));
              }}
            >
              {historical
                ? "Resume"
                : samples.length < 2
                  ? "Snapshot"
                  : "Pause"}
            </button>
            <time dateTime={snapshot.ts}>
              {new Date(snapshot.ts).toISOString().slice(11, 23)} UTC
            </time>
            <input
              type="range"
              aria-label="Observed snapshot"
              aria-valuetext={snapshot.ts}
              min={0}
              max={Math.max(1, samples.length - 1)}
              disabled={samples.length < 2}
              value={
                frozen
                  ? samples.indexOf(frozen)
                  : Math.max(0, samples.length - 1)
              }
              onChange={(e) => {
                setSelected(undefined);
                setCursor(samples[Number(e.target.value)]);
              }}
            />
            <span>{samples.length} observed</span>
          </div>
        )}
        <div className="signal-status">
          <strong>{historical ? "Ⅱ PAUSED" : status.toUpperCase()}</strong>
          {snapshot && (
            <>
              <span>
                Domain {snapshot.domain_id} · {snapshot.ros_distro} ·{" "}
                {snapshot.rmw}
              </span>
              <span>
                {recorded || historical ? "Frozen" : displayAge(age) + " old"}
              </span>
              <span>
                Observer CPU{" "}
                {snapshot.monitoring?.cpu_percent == null
                  ? "unavailable"
                  : snapshot.monitoring.cpu_percent.toFixed(1) + "%"}
              </span>
            </>
          )}
          {report && (
            <button className="text-button" onClick={() => go("Findings")}>
              Doctor score {report.score}/100 · Open findings
            </button>
          )}
        </div>
      </div>
      <dialog
        ref={help}
        className="panel shortcuts"
        aria-label="Keyboard shortcuts"
      >
        <h2>Keyboard shortcuts</h2>
        <p>
          <kbd>Ctrl / ⌘ K</kbd> Find a screen or entity
        </p>
        <p>
          <kbd>Ctrl / ⌘ J</kbd> Toggle Copilot
        </p>
        <p>
          <kbd>?</kbd> Keyboard shortcuts
        </p>
        <p>
          <kbd>← →</kbd> Step through observed snapshots with the timeline
          focused, or adjust the inspector divider
        </p>
        <p>
          <kbd>Esc</kbd> Close a dialog
        </p>
        <button className="button" onClick={() => help.current?.close()}>
          Close
        </button>
      </dialog>
      <CommandPalette
        dialog={dialog}
        snapshot={snapshot}
        findings={findings}
        go={go}
        inspect={inspect}
        doctor={
          historical
            ? undefined
            : () => {
                count("doctor_run");
                doctor.mutate(sourceId);
              }
        }
      />
      <SetupWizard
        dialog={setup}
        checkSource={checkSource}
        onFinish={() => {
          localStorage.setItem("roslens-setup", "complete");
          setSetupComplete(true);
        }}
      />
    </div>
  );
}
