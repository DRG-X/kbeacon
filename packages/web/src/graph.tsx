import {
  createContext,
  memo,
  useCallback,
  useContext,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type ComponentProps,
  type MouseEvent,
} from "react";
import { graphlib, layout } from "@dagrejs/dagre";
import {
  Background,
  BaseEdge,
  Controls,
  getNodesBounds,
  getSmoothStepPath,
  getViewportForBounds,
  MarkerType,
  Position,
  ReactFlow,
  useReactFlow,
  useViewportStore,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import { Download, Network } from "lucide-react";
import "@xyflow/react/dist/style.css";

import {
  displayBandwidth,
  displayNumber,
  matchesSearch,
  type Finding,
  type Snapshot,
} from "./data";
import { Empty, SearchField } from "./ui";

type SelectionKind = "node" | "topic" | "namespace" | "interface";
type GraphNode = Node<{ label: string; value: string; kind: SelectionKind }>;
type GraphEdge = Edge<{ topic: string }, "traffic">;
type Overlay = "none" | "rate" | "bandwidth" | "latency";
type ExportFormat = "dot" | "mermaid" | "svg" | "png";
const WIDTH = 196;
const HEIGHT = 48;
const NODE_SIZE = { width: WIDTH, height: HEIGHT };
// React Flow can place edges and cull off-screen nodes before mounting the DOM.
const NODE_HANDLES: NonNullable<GraphNode["handles"]> = [
  {
    type: "source",
    position: Position.Right,
    x: WIDTH,
    y: HEIGHT / 2,
    width: 0,
    height: 0,
  },
  {
    type: "target",
    position: Position.Left,
    x: 0,
    y: HEIGHT / 2,
    width: 0,
    height: 0,
  },
];
const INFRASTRUCTURE = new Set(["/rosout", "/parameter_events"]);
const FIT_VIEW_OPTIONS = { padding: 0.24, maxZoom: 1.12 };
const MIN_ZOOM = 0.5;
const NO_OVERLAYS = new Map<string, string>();
const OverlayLabels = createContext<ReadonlyMap<string, string>>(NO_OVERLAYS);
const EMPTY_NODES: GraphNode[] = [];
const EMPTY_EDGES: GraphEdge[] = [];

const GraphVertex = memo(function GraphVertex({ data }: NodeProps<GraphNode>) {
  // React Flow measures these static anchors when a vertex enters the viewport.
  return (
    <>
      <span
        aria-hidden="true"
        className="react-flow__handle react-flow__handle-left target"
        data-handlepos={Position.Left}
      />
      {data.label}
      <span
        aria-hidden="true"
        className="react-flow__handle react-flow__handle-right source"
        data-handlepos={Position.Right}
      />
    </>
  );
});

const NODE_TYPES = { vertex: GraphVertex };

function TrafficLabel({
  topic,
  x,
  y,
}: {
  topic: string;
  x: number;
  y: number;
}) {
  const label = useContext(OverlayLabels).get(topic);
  return label && label !== "—" ? (
    <text
      className="react-flow__edge-text traffic-edge-label"
      x={x}
      y={y}
      textAnchor="middle"
      dominantBaseline="central"
    >
      {label}
    </text>
  ) : null;
}

const TrafficEdge = memo(function TrafficEdge({
  id,
  data,
  sourceX,
  sourceY,
  sourcePosition,
  targetX,
  targetY,
  targetPosition,
  markerEnd,
  style,
}: EdgeProps<GraphEdge>) {
  const [path, labelX, labelY] = getSmoothStepPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        {...(markerEnd && { markerEnd })}
        {...(style && { style })}
      />
      {data && <TrafficLabel topic={data.topic} x={labelX} y={labelY} />}
    </>
  );
});

const EDGE_TYPES = { traffic: TrafficEdge };

function buildGraph(
  nodes: Snapshot["nodes"],
  topics: Snapshot["topics"],
  findings: readonly Finding[],
  options: {
    search: string;
    namespace: string;
    hideInfrastructure: boolean;
    problemsOnly: boolean;
    showInterfaces: boolean;
  },
) {
  const observedTopics = new Map(topics?.map((topic) => [topic.name, topic]));
  const problemEntities = new Set(
    findings
      .filter(
        (finding) =>
          finding.severity !== "info" &&
          (finding.status === "open" || finding.status === "ack"),
      )
      .flatMap((finding) => finding.entities),
  );
  const vertices = new Map<string, GraphNode>();
  const links = new Map<string, GraphEdge>();
  const grouped =
    (nodes?.length ?? 0) > 300 && !options.namespace && !options.search;

  function upsert(kind: SelectionKind, value: string, label = value) {
    const id = kind + ":" + value;
    if (!vertices.has(id)) {
      vertices.set(id, {
        id,
        type: "vertex",
        position: { x: 0, y: 0 },
        ...NODE_SIZE,
        measured: NODE_SIZE,
        handles: NODE_HANDLES,
        sourcePosition: Position.Right,
        targetPosition: Position.Left,
        data: { label, value, kind },
        className: `graph-vertex vertex-${kind}${problemEntities.has(value) ? " vertex-problem" : ""}`,
        ariaLabel: `${kind} ${value}`,
        draggable: false,
        connectable: false,
        selectable: true,
      });
    }
    return id;
  }

  function link(source: string, target: string, topicName?: string) {
    const id = JSON.stringify([source, target]);
    if (links.has(id)) return;
    const topic = topicName ? observedTopics.get(topicName) : undefined;
    const stats = topic?.stats;
    const age = stats?.last_msg_age_ms;
    const expected = stats?.hz_avg ? 1000 / stats.hz_avg : null;
    const overage =
      age != null && expected != null && age > Math.max(5 * expected, 1_000);
    const tone =
      topicName && problemEntities.has(topicName)
        ? "problem"
        : overage
          ? "stale"
          : stats?.msg_count
            ? "traffic"
            : "idle";
    const color = `var(--edge-${tone})`;
    links.set(id, {
      id,
      source,
      target,
      ...(topicName && { data: { topic: topicName } }),
      type: "traffic",
      markerEnd: { type: MarkerType.ArrowClosed, color },
      style: {
        stroke: color,
        strokeWidth: stats
          ? Math.min(5, 1 + Math.log10(1 + stats.bw_bytes_s) / 2)
          : 1.5,
        strokeDasharray: tone === "problem" ? "5 3" : undefined,
      },
    });
  }

  const counts = new Map<string, number>();
  for (const node of nodes ?? [])
    counts.set(node.namespace, (counts.get(node.namespace) ?? 0) + 1);

  for (const node of nodes ?? []) {
    if (options.namespace && node.namespace !== options.namespace) continue;
    const endpoints = (node.endpoints ?? []).filter((endpoint) => {
      if (options.hideInfrastructure && INFRASTRUCTURE.has(endpoint.topic))
        return false;
      if (
        options.problemsOnly &&
        !problemEntities.has(node.fqn) &&
        !problemEntities.has(endpoint.topic)
      )
        return false;
      return matchesSearch(node.fqn + " " + endpoint.topic, options.search);
    });
    if (
      !endpoints.length &&
      (!matchesSearch(node.fqn, options.search) ||
        (options.problemsOnly && !problemEntities.has(node.fqn)))
    )
      continue;
    const nodeId = grouped
      ? upsert(
          "namespace",
          node.namespace,
          `${node.namespace} · ${counts.get(node.namespace)} nodes`,
        )
      : upsert("node", node.fqn);
    for (const endpoint of endpoints) {
      const topicId = upsert("topic", endpoint.topic);
      if (endpoint.kind === "pub") link(nodeId, topicId, endpoint.topic);
      else link(topicId, nodeId, endpoint.topic);
    }
    if (!options.showInterfaces) continue;
    for (const service of node.services ?? [])
      link(nodeId, upsert("interface", service.name, `svc ${service.name}`));
    for (const client of node.clients ?? [])
      link(upsert("interface", client.name, `svc ${client.name}`), nodeId);
    for (const action of node.action_servers ?? [])
      link(nodeId, upsert("interface", action.name, `action ${action.name}`));
    for (const client of node.action_clients ?? [])
      link(upsert("interface", client.name, `action ${client.name}`), nodeId);
  }

  const dag = new graphlib.Graph().setGraph({
    rankdir: "LR",
    nodesep: 20,
    ranksep: 62,
    ranker: "longest-path",
  });
  dag.setDefaultEdgeLabel(() => ({}));
  for (const vertex of vertices.values())
    dag.setNode(vertex.id, { width: WIDTH, height: HEIGHT });
  for (const edge of links.values()) dag.setEdge(edge.source, edge.target);
  layout(dag);
  return {
    nodes: [...vertices.values()].map((vertex) => {
      const point = dag.node(vertex.id);
      return {
        ...vertex,
        position: { x: point.x - WIDTH / 2, y: point.y - HEIGHT / 2 },
      };
    }),
    edges: [...links.values()],
    grouped,
  };
}

function overlayLabels(overlay: Overlay, topics: Snapshot["topics"]) {
  if (overlay === "none") return NO_OVERLAYS;
  return new Map(
    topics?.map(({ name, stats }) => [
      name,
      overlay === "rate"
        ? displayNumber(stats?.hz_avg, " Hz")
        : overlay === "bandwidth"
          ? displayBandwidth(stats?.bw_bytes_s)
          : displayNumber(stats?.latency_ms?.p95, " ms p95"),
    ]),
  );
}

function FitGraph({ scope, nodes }: { scope: string; nodes: GraphNode[] }) {
  const previous = useRef(scope);
  const flow = useReactFlow();
  const width = useViewportStore((viewport) => viewport.width);
  const height = useViewportStore((viewport) => viewport.height);
  useLayoutEffect(() => {
    if (
      !nodes.length ||
      !flow.viewportInitialized ||
      !width ||
      !height ||
      previous.current === scope
    )
      return;
    previous.current = scope;
    const viewport = getViewportForBounds(
      getNodesBounds(nodes),
      width,
      height,
      MIN_ZOOM,
      FIT_VIEW_OPTIONS.maxZoom,
      FIT_VIEW_OPTIONS.padding,
    );
    void flow.setViewport(viewport);
  }, [flow, scope, nodes, width, height]);
  return null;
}

const GraphCanvas = memo(function GraphCanvas({
  id,
  nodes,
  edges,
  scope,
  cull,
  fitOnMount = true,
  onNodeClick,
}: {
  id: string;
  nodes: GraphNode[];
  edges: GraphEdge[];
  scope: string;
  cull: boolean;
  fitOnMount?: boolean;
  onNodeClick: (event: MouseEvent, node: GraphNode) => void;
}) {
  return (
    <ReactFlow
      id={id}
      nodes={nodes}
      edges={edges}
      nodeTypes={NODE_TYPES}
      edgeTypes={EDGE_TYPES}
      fitView={fitOnMount}
      fitViewOptions={FIT_VIEW_OPTIONS}
      minZoom={MIN_ZOOM}
      onlyRenderVisibleElements={cull}
      onNodeClick={onNodeClick}
      nodesConnectable={false}
      nodesDraggable={false}
      proOptions={{ hideAttribution: true }}
    >
      <Background gap={24} size={1} color="var(--diagram-grid)" />
      <Controls showInteractive={false} fitViewOptions={FIT_VIEW_OPTIONS} />
      <FitGraph nodes={nodes} scope={scope} />
    </ReactFlow>
  );
});

// Keep a cached viewport sized while its controls and nodes are inactive.
function GraphLayer({
  active,
  ...canvas
}: ComponentProps<typeof GraphCanvas> & { active: boolean }) {
  return (
    <div
      className="graph-canvas"
      aria-hidden={!active}
      ref={(element) => {
        if (element) element.inert = !active;
      }}
    >
      <GraphCanvas {...canvas} />
    </div>
  );
}

function quoteXml(value: string) {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function download(name: string, blob: Blob) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = name;
  anchor.click();
  setTimeout(() => URL.revokeObjectURL(url), 1_000);
}

async function exportGraph(
  format: ExportFormat,
  nodes: GraphNode[],
  edges: Edge[],
) {
  const ids = new Map(nodes.map((node, index) => [node.id, "n" + index]));
  if (format === "dot") {
    const vertices = nodes.map(
      (node) =>
        `  ${ids.get(node.id)} [label=${JSON.stringify(node.data.label)}];`,
    );
    const links = edges.map(
      (edge) => `  ${ids.get(edge.source)} -> ${ids.get(edge.target)};`,
    );
    download(
      "ros-graph.dot",
      new Blob([
        ["digraph ROS {", "  rankdir=LR;", ...vertices, ...links, "}"].join(
          "\n",
        ),
      ]),
    );
    return;
  }
  if (format === "mermaid") {
    const vertices = nodes.map(
      (node) => `  ${ids.get(node.id)}["${quoteXml(node.data.label)}"]`,
    );
    const links = edges.map(
      (edge) => `  ${ids.get(edge.source)} --> ${ids.get(edge.target)}`,
    );
    download(
      "ros-graph.mmd",
      new Blob([["flowchart LR", ...vertices, ...links].join("\n")]),
    );
    return;
  }

  const byId = new Map(nodes.map((node) => [node.id, node]));
  const width = Math.max(...nodes.map((node) => node.position.x + WIDTH)) + 32;
  const height =
    Math.max(...nodes.map((node) => node.position.y + HEIGHT)) + 32;
  const lines = edges.map((edge) => {
    const source = byId.get(edge.source);
    const target = byId.get(edge.target);
    if (!source || !target) return "";
    return `<line x1="${source.position.x + WIDTH}" y1="${source.position.y + HEIGHT / 2}" x2="${target.position.x}" y2="${target.position.y + HEIGHT / 2}" stroke="#536578"/>`;
  });
  const labels = nodes.map(
    ({ data, position }) =>
      `<g transform="translate(${position.x} ${position.y})"><rect width="${WIDTH}" height="${HEIGHT}" rx="7" fill="#17222d" stroke="#3a5164"/><text x="${WIDTH / 2}" y="${HEIGHT / 2 + 4}" text-anchor="middle" fill="#e8f1f5" font-size="11" font-family="monospace">${quoteXml(data.label)}</text></g>`,
  );
  const svg = new Blob(
    [
      `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}"><rect width="100%" height="100%" fill="#0f151d"/><g transform="translate(16 16)">${lines.join("")}${labels.join("")}</g></svg>`,
    ],
    { type: "image/svg+xml;charset=utf-8" },
  );
  if (format === "svg") {
    download("ros-graph.svg", svg);
    return;
  }
  const url = URL.createObjectURL(svg);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const canvas = document.createElement("canvas");
    const scale = Math.min(1, 4_096 / Math.max(width, height));
    canvas.width = Math.ceil(width * scale);
    canvas.height = Math.ceil(height * scale);
    const drawing = canvas.getContext("2d");
    if (!drawing) throw new Error("Canvas is unavailable.");
    drawing.drawImage(image, 0, 0, canvas.width, canvas.height);
    const png = await new Promise<Blob | null>((resolve) =>
      canvas.toBlob(resolve, "image/png"),
    );
    if (!png) throw new Error("PNG generation failed.");
    download("ros-graph.png", png);
  } finally {
    URL.revokeObjectURL(url);
  }
}

function GraphView({
  snapshot,
  findings,
  onSelect,
}: {
  snapshot: Snapshot;
  findings: readonly Finding[];
  onSelect: (kind: "node" | "topic", value: string) => void;
}) {
  const [search, setSearch] = useState("");
  const [namespace, setNamespace] = useState("");
  const [recentNamespace, setRecentNamespace] = useState("");
  const [hideInfrastructure, setHideInfrastructure] = useState(true);
  const [showInterfaces, setShowInterfaces] = useState(false);
  const [problemsOnly, setProblemsOnly] = useState(false);
  const [overlay, setOverlay] = useState<Overlay>("none");
  const [format, setFormat] = useState<ExportFormat>("svg");
  const [exportError, setExportError] = useState("");
  const namespaces = useMemo(
    () => [...new Set(snapshot.nodes?.map((node) => node.namespace))].sort(),
    [snapshot.nodes],
  );
  const selectNamespace = useCallback((value: string) => {
    setNamespace(value);
    if (value) setRecentNamespace(value);
  }, []);
  const selectNode = useCallback(
    (_event: MouseEvent, node: GraphNode) => {
      const { kind, value } = node.data;
      if (kind === "namespace") selectNamespace(value);
      if (kind === "node" || kind === "topic") onSelect(kind, value);
    },
    [onSelect, selectNamespace],
  );
  const topologyOptions = useMemo(
    () => ({ hideInfrastructure, showInterfaces, problemsOnly }),
    [hideInfrastructure, showInterfaces, problemsOnly],
  );
  const { nodes: observedNodes, topics: observedTopics } = snapshot;
  const overview = useMemo(
    () =>
      buildGraph(observedNodes, observedTopics, findings, {
        ...topologyOptions,
        search: "",
        namespace: "",
      }),
    [observedNodes, observedTopics, findings, topologyOptions],
  );
  const { buildNamespaceGraph, preparedNamespaces } = useMemo(
    () => ({
      buildNamespaceGraph: (name: string) =>
        buildGraph(observedNodes, observedTopics, findings, {
          ...topologyOptions,
          search: "",
          namespace: name,
        }),
      preparedNamespaces: new Map<string, ReturnType<typeof buildGraph>>(),
    }),
    [observedNodes, observedTopics, findings, topologyOptions],
  );
  useEffect(() => {
    if (recentNamespace || !window.requestIdleCallback || namespaces.length < 2)
      return;
    // Prepare one layout per idle callback, with a bounded cache for the first drill-down.
    const candidates = namespaces.slice(0, 8)[Symbol.iterator]();
    let request = window.requestIdleCallback(function prepare() {
      const candidate = candidates.next();
      if (candidate.done) return;
      preparedNamespaces.set(
        candidate.value,
        buildNamespaceGraph(candidate.value),
      );
      request = window.requestIdleCallback(prepare);
    });
    return () => window.cancelIdleCallback(request);
  }, [buildNamespaceGraph, namespaces, preparedNamespaces, recentNamespace]);
  const namespaceGraph = useMemo(
    () =>
      recentNamespace
        ? (preparedNamespaces.get(recentNamespace) ??
          buildNamespaceGraph(recentNamespace))
        : null,
    [buildNamespaceGraph, preparedNamespaces, recentNamespace],
  );
  const searchGraph = useMemo(
    () =>
      search
        ? buildGraph(observedNodes, observedTopics, findings, {
            ...topologyOptions,
            search,
            namespace,
          })
        : null,
    [
      observedNodes,
      observedTopics,
      findings,
      topologyOptions,
      search,
      namespace,
    ],
  );
  const labels = useMemo(
    () => overlayLabels(overlay, observedTopics),
    [overlay, observedTopics],
  );
  const graph = searchGraph ?? (namespace ? namespaceGraph : null) ?? overview;
  const visible = graph.nodes.length > 0;
  const cull = (snapshot.nodes?.length ?? 0) > 100;
  const topologyScope = JSON.stringify(topologyOptions);

  return (
    <section className="panel graph-panel" aria-label="ROS graph">
      <div className="panel-toolbar">
        <SearchField
          label="Filter nodes and topics"
          value={search}
          onChange={setSearch}
        />
        <label className="select-field">
          <span className="sr-only">Namespace</span>
          <select
            value={namespace}
            onChange={(event) => selectNamespace(event.target.value)}
          >
            <option value="">All namespaces</option>
            {namespaces.map((value) => (
              <option key={value}>{value}</option>
            ))}
          </select>
        </label>
        <label className="select-field">
          <span className="sr-only">Overlay</span>
          <select
            value={overlay}
            onChange={(event) => setOverlay(event.target.value as Overlay)}
          >
            <option value="none">No overlay</option>
            <option value="rate">Rate</option>
            <option value="bandwidth">Bandwidth</option>
            <option value="latency">Latency</option>
          </select>
        </label>
      </div>
      <div className="panel-toolbar graph-options">
        <label>
          <input
            type="checkbox"
            checked={hideInfrastructure}
            onChange={(event) => setHideInfrastructure(event.target.checked)}
          />{" "}
          Hide infrastructure
        </label>
        <label>
          <input
            type="checkbox"
            checked={problemsOnly}
            onChange={(event) => setProblemsOnly(event.target.checked)}
          />{" "}
          Problems only
        </label>
        <label>
          <input
            type="checkbox"
            checked={showInterfaces}
            onChange={(event) => setShowInterfaces(event.target.checked)}
          />{" "}
          Services and actions
        </label>
        <div className="export-group">
          <label className="sr-only" htmlFor="graph-format">
            Graph export format
          </label>
          <select
            id="graph-format"
            value={format}
            onChange={(event) => setFormat(event.target.value as ExportFormat)}
          >
            <option value="svg">SVG</option>
            <option value="png">PNG</option>
            <option value="dot">DOT</option>
            <option value="mermaid">Mermaid</option>
          </select>
          <button
            type="button"
            className="button"
            disabled={!graph.nodes.length}
            onClick={() => {
              setExportError("");
              void exportGraph(format, graph.nodes, graph.edges).catch(() =>
                setExportError("Could not export this graph."),
              );
            }}
          >
            <Download size={16} aria-hidden="true" /> Export
          </button>
        </div>
      </div>
      {exportError && (
        <p className="inline-error" role="alert">
          {exportError}
        </p>
      )}
      <OverlayLabels.Provider value={labels}>
        <div className={visible ? "flow" : "flow flow-empty"}>
          {overview.nodes.length > 0 && (
            <GraphLayer
              active={graph === overview}
              id="ros-graph-overview"
              nodes={overview.nodes}
              edges={overview.edges}
              scope={JSON.stringify([overview.grouped, topologyScope])}
              cull={cull}
              onNodeClick={selectNode}
            />
          )}
          {overview.nodes.length > 0 && (
            <GraphLayer
              active={visible && graph === namespaceGraph}
              id="ros-graph-namespace"
              nodes={namespaceGraph?.nodes ?? EMPTY_NODES}
              edges={namespaceGraph?.edges ?? EMPTY_EDGES}
              scope={JSON.stringify([recentNamespace, topologyScope])}
              cull={(namespaceGraph?.nodes.length ?? 0) > 100}
              fitOnMount={false}
              onNodeClick={selectNode}
            />
          )}
          {searchGraph?.nodes.length ? (
            <GraphLayer
              active
              id="ros-graph-search"
              nodes={searchGraph.nodes}
              edges={searchGraph.edges}
              scope={JSON.stringify([namespace, search, topologyScope])}
              cull={searchGraph.nodes.length > 100}
              onNodeClick={selectNode}
            />
          ) : null}
          {visible ? (
            <span className="flow-label">
              <Network size={15} aria-hidden="true" /> {graph.nodes.length}{" "}
              graph items{graph.grouped ? " · namespaces collapsed" : ""}
            </span>
          ) : (
            <Empty title="No graph matches">
              Adjust the filters or check that the ROS source has discovered
              nodes.
            </Empty>
          )}
        </div>
      </OverlayLabels.Provider>
    </section>
  );
}

export default memo(GraphView);
