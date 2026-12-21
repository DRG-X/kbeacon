const assert = require("node:assert/strict");
const { once } = require("node:events");
const { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync } = require("node:fs");
const { createServer } = require("node:http");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const {
  Api,
  findingsInSelection,
  isFresh,
  launchLensEntity,
  lensText,
  parseFindings,
  parseGraph,
  parseScan,
  parseSnapshot,
  parseWorkspaceDiagnostics,
  previewGeneration,
  previewMigration,
  scanWorkspace,
  serverOrigin,
  terminalEvidenceLinks,
  topicEvidence,
  topicReferences,
  utf16Column,
  workspacePath,
} = require("../dist/packages/lens-vscode/src/data.js");

const root = path.join(__dirname, "../../..");
const recorded = JSON.parse(
  readFileSync(
    path.join(root, "fixtures/snapshots/jazzy-fastrtps-qos_001.json"),
    "utf8",
  ),
);
const publisher = {
  file: "fault.cpp",
  line: 3,
  col: 1,
  kind: "publisher",
  name: "/fixture_qos",
  expression: '"/fixture_qos"',
  dynamic: false,
};

async function withServer(t, listener) {
  const server = createServer(listener).listen(0, "127.0.0.1");
  await once(server, "listening");
  t.after(
    () =>
      new Promise((done) => {
        server.close(done);
        server.closeAllConnections();
      }),
  );
  return new URL(`http://127.0.0.1:${server.address().port}`);
}

test("reads fixture endpoint evidence and never turns missing rate into zero", () => {
  const snapshot = parseSnapshot(recorded);
  const topic = topicEvidence(snapshot, "/fixture_qos");
  assert.deepEqual(topic.types, ["std_msgs/msg/String"]);
  assert.equal(topic.pubs.length, 1);
  assert.equal(topic.subs.length, 1);
  assert.match(
    lensText(publisher, snapshot, true),
    /Rate unavailable.*1 pub.*1 sub.*BEST_EFFORT/,
  );
  assert.equal(lensText(publisher, snapshot, false), "ROS observation stale");
  assert.equal(
    lensText({ ...publisher, name: "fixture_qos" }, snapshot, true),
    "Runtime name unresolved",
  );
  assert.equal(lensText(publisher, null, false), "No ROS observation");
  assert.equal(
    lensText({ ...publisher, name: "/missing" }, snapshot, true),
    "Not observed",
  );
});

test("stale observation threshold preserves old and future evidence as non-current", () => {
  const snapshot = parseSnapshot(recorded);
  const ts = Date.parse(snapshot.ts);
  assert.equal(isFresh(snapshot, 1000, ts + 14999), true);
  assert.equal(isFresh(snapshot, 1000, ts + 15001), false);
  assert.equal(isFresh(snapshot, 1000, ts - 5001), false);
  assert.throws(
    () => parseSnapshot({ ...recorded, nodes: "unexpected" }),
    /Unsupported snapshot/,
  );
});

test("corroborates launch remaps with endpoints on the unique observed node", () => {
  const remapped = {
    ...publisher,
    file: "src/driver.cpp",
    line: 8,
    col: 18,
    name: "~/status",
  };
  const binding = {
    file: remapped.file,
    line: remapped.line,
    col: remapped.col,
    node_name: "default_stream",
    runtime_fqn: "/lab/stream",
    topic: "/lab/telemetry",
    message_type: "std_msgs/msg/String",
  };
  const graph = parseGraph({
    entities: [],
    issues: [],
    launch_topics: [binding],
  });
  const capture = JSON.parse(
    readFileSync(
      path.join(
        root,
        "fixtures/ws_launch_graph/recorded_join/cmake-fast-dds.json",
      ),
      "utf8",
    ),
  );
  const snapshot = parseSnapshot(capture);
  const target = launchLensEntity(remapped, graph, snapshot);
  assert.equal(target.name, "/lab/telemetry");
  assert.match(
    lensText(target, snapshot, true),
    /1 pub.*RELIABLE.*Inspect topic/,
  );
  const wrongOwner = {
    ...snapshot,
    nodes: [
      ...snapshot.nodes.map((node) => ({ ...node, endpoints: [] })),
      { ...snapshot.nodes[0], fqn: "/other_node" },
    ],
  };
  const wrongTarget = launchLensEntity(remapped, graph, wrongOwner);
  assert.equal(
    lensText(wrongTarget, wrongOwner, true),
    "No matching endpoint observed",
  );
  const competingName = {
    ...snapshot,
    nodes: [...snapshot.nodes, { fqn: "/other/default_stream", endpoints: [] }],
  };
  assert.equal(
    launchLensEntity(remapped, graph, competingName).name,
    "~/status",
  );
  const ambiguous = parseGraph({
    entities: [],
    issues: [],
    launch_topics: [binding, binding],
  });
  assert.equal(
    launchLensEntity(remapped, ambiguous, snapshot).name,
    "~/status",
  );
});

test("keeps source anchors inside the worktree and references fully qualified static endpoints", () => {
  const make = (name, kind, file = "src/test.cpp") => ({
    file,
    line: 1,
    col: 1,
    kind,
    name_expr: name,
    resolved_name: name,
    dynamic: false,
  });
  const graph = parseGraph({
    entities: [
      make("/fixture_qos", "publisher"),
      make("/fixture_qos", "subscriber"),
      make("/fixture_qos", "service"),
      make("fixture_qos", "publisher"),
      make("/fixture_qos", "publisher", "../secret"),
    ],
    issues: [],
  });
  assert.deepEqual(
    topicReferences(graph, "/fixture_qos").map(({ kind }) => kind),
    ["publisher", "subscriber"],
  );
  assert.deepEqual(topicReferences(graph, "fixture_qos"), []);
  assert.equal(workspacePath("C:\\outside"), undefined);
  assert.equal(workspacePath("src/a.py"), "src/a.py");
  assert.equal(utf16Column("π𐐀foo", 7), 3);
  assert.deepEqual(
    parseScan({
      packages: [{ name: "fixture", manifest_path: "src/package.xml" }],
      issues: [],
    }).packages,
    [{ name: "fixture", manifest: "src/package.xml" }],
  );
});

test("allows loopback HTTP and HTTPS origins, rejecting credentials, paths and lookalikes", () => {
  assert.equal(serverOrigin("http://127.0.0.1:7777").hostname, "127.0.0.1");
  assert.equal(serverOrigin("http://[::1]:7777").hostname, "[::1]");
  assert.equal(
    serverOrigin("https://server.example").hostname,
    "server.example",
  );
  for (const bad of [
    "http://127.0.0.1.example",
    "http://127.1",
    "http://server.example",
    "https://u:secret@server.example",
    "https://server.example/other",
    "https://server.example/?query",
    "ftp://localhost",
  ]) {
    assert.throws(() => serverOrigin(bad), /origin/);
  }
});

test("scopes finding reads to the observed source and anchor checks remain defensive", async (t) => {
  const requested = [];
  const origin = await withServer(t, (request, response) => {
    requested.push([
      request.method,
      request.url,
      request.headers.authorization,
    ]);
    response.setHeader("Content-Type", "application/json");
    response.end(
      JSON.stringify(
        request.url === "/api/v1/graph"
          ? recorded
          : [
              {
                id: "qos_test",
                rule_id: "QOS-001",
                severity: "error",
                summary: "Incompatible fixture profiles",
                title: "Fixture",
                status: "open",
                entities: ["/fixture_qos"],
                code_refs: [
                  { file: "../outside", line: 1, col: 1 },
                  { file: "source.cpp", line: 2, col: 1 },
                ],
              },
            ],
      ),
    );
  });
  const live = await new Api(origin, "fixture-secret").live();
  assert.equal(live.findings[0].rule_id, "QOS-001");
  assert.deepEqual(live.findings[0].refs, [
    { file: "source.cpp", line: 2, col: 1 },
  ]);
  assert.deepEqual(requested, [
    ["GET", "/api/v1/graph", "Bearer fixture-secret"],
    [
      "GET",
      `/api/v1/findings?source=${recorded.source_id}`,
      "Bearer fixture-secret",
    ],
  ]);
  assert.deepEqual(parseFindings([{ status: "resolved", id: "resolved" }]), []);
});

test("rejects redirects without forwarding a bearer token", async (t) => {
  let contacted = false;
  const destination = await withServer(t, (_request, response) => {
    contacted = true;
    response.end();
  });
  const origin = await withServer(t, (_request, response) => {
    response.writeHead(302, { Location: destination.href });
    response.end();
  });
  await assert.rejects(new Api(origin, "fixture-secret").live());
  await assert.rejects(
    new Api(origin, "fixture-secret").askCopilot("sample", "Explain QOS-001"),
  );
  assert.equal(contacted, false);
});

test("sends an evidence-scoped local Copilot request and projects the reply", async (t) => {
  const citation = {
    id: "doc-jazzy-01",
    title: "Quality of Service",
    excerpt: "Example text",
    url: "https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Quality-of-Service-Settings.html",
    attribution: "ROS 2 Documentation contributors",
  };
  const response = {
    source: "sample",
    mode: "local",
    answer: "Fixture answer",
    sections: [
      {
        finding_id: "finding",
        rule_id: "QOS-001",
        title: "Mismatch",
        summary: "Fixture",
        entities: ["/fixture_qos"],
      },
      { finding_id: 42 },
    ],
    references: [
      { ...citation, internal: "private" },
      { ...citation, url: "https://docs.ros.org.example.org/en/" },
      { ...citation, url: "command:invalid" },
    ],
    evidence: [{ id: "fact", kind: "table", payload: "private" }],
    suggested_fixes: [
      { id: "hint", title: "Align reliability", command: "private" },
    ],
    unknowns: ["Not observed", 42],
    workspace_notes: "private workspace notes",
    usage: { private: true },
  };
  const origin = await withServer(t, async (request, reply) => {
    assert.equal(request.method, "POST");
    assert.equal(request.url, "/api/v1/ai/answer");
    assert.equal(request.headers.authorization, "Bearer fixture-secret");
    assert.equal(request.headers["content-type"], "application/json");
    let body = "";
    for await (const part of request) body += part;
    assert.deepEqual(JSON.parse(body), {
      source: "sample",
      question: "Explain QOS-001",
      mode: "ask",
      local_only: true,
      workspace_notes: false,
    });
    reply.setHeader("Content-Type", "application/json");
    reply.end(JSON.stringify(response));
  });
  const api = new Api(origin, "fixture-secret");
  assert.deepEqual(await api.askCopilot("sample", "Explain QOS-001"), {
    answer: "Fixture answer",
    sections: [
      {
        finding_id: "finding",
        rule_id: "QOS-001",
        title: "Mismatch",
        summary: "Fixture",
      },
    ],
    references: [citation],
    evidence: [{ id: "fact", kind: "table" }],
    suggested_fixes: [{ id: "hint", title: "Align reliability" }],
    unknowns: ["Not observed"],
  });
  response.mode = "provider";
  await assert.rejects(
    api.askCopilot("sample", "Explain QOS-001"),
    /Unsupported local/,
  );
  response.mode = "local";
  response.source = "other";
  await assert.rejects(
    api.askCopilot("sample", "Explain QOS-001"),
    /Unsupported local/,
  );
});

test("handles unobserved API separately from network failure", async (t) => {
  const origin = await withServer(t, (_request, response) => {
    response.writeHead(503);
    response.end();
  });
  assert.deepEqual(await new Api(origin).live(), {
    snapshot: null,
    findings: [],
  });
  await assert.rejects(
    new Api(origin, undefined, async () => {
      throw new Error("offline");
    }).live(),
    /offline/,
  );
});

test("reads indexed recordings through the scoped GET route", async (t) => {
  const valid = {
    id: "a".repeat(64),
    label: "sample.mcap",
    storage: "mcap",
    duration_s: 2.5,
    topics: [
      { name: "/status", type: "std_msgs/msg/String", count: 1, rate_hz: null },
    ],
    issues: [],
  };
  let reply = 200;
  const origin = await withServer(t, (request, response) => {
    assert.equal(request.method, "GET");
    assert.equal(request.url, "/api/v1/bags");
    assert.equal(request.headers.authorization, "Bearer test-only");
    response.writeHead(reply, { "Content-Type": "application/json" });
    response.end(JSON.stringify([{ ...valid, id: "invalid" }, valid]));
  });
  const api = new Api(origin, "test-only");
  assert.deepEqual(await api.bags(), [valid]);
  reply = 404;
  assert.equal(await api.bags(), null);
  reply = 503;
  await assert.rejects(api.bags(), /HTTP 503/);
});

test("links only observed rule IDs and exact ROS names in terminal excerpts", () => {
  const findings = parseFindings([
    {
      id: "qos_test", title: "Incompatible reliability", rule_id: "QOS-001",
      summary: "Fixture evidence", severity: "error", status: "open",
      entities: ["/fixture_qos", "relative"],
      fixes: [{ title: "Align reliability", command: "unrelated" }],
    },
  ]);
  const line = "info QOS-001: /fixture_qos, /fixture_qos_2, relative";
  assert.deepEqual(findingsInSelection(findings, line), findings);
  assert.deepEqual(findings[0].fixTitles, ["Align reliability"]);
  assert.deepEqual(terminalEvidenceLinks(findings, line), [
    { text: "QOS-001", startIndex: 5, length: 7 },
    { text: "/fixture_qos", startIndex: 14, length: 12 },
  ]);
  assert.deepEqual(findingsInSelection(findings, "QOS-0011 /fixture_qos_2"), []);
});

test(
  "previews node generation and migration through the real CLI without writes",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async (t) => {
    const scratch = mkdtempSync(path.join(os.tmpdir(), "roslens-editor-authoring-"));
    t.after(() => rmSync(scratch, { recursive: true, force: true }));
    const workspace = path.join(scratch, "workspace");
    cpSync(path.join(root, "fixtures/ws_api_deprecation"), workspace, { recursive: true });
    const initial = readdirSync(workspace, { recursive: true }).sort();
    const executable = process.env.ROSLENS_TEST_EXECUTABLE;
    const node = await previewGeneration(
      executable, workspace, { template: "node_py", name: "editor_preview" },
    );
    assert.match(node, /src\/editor_preview\/package\.xml/);
    assert.match(node, /Review digest [a-f0-9]{64}/);
    const prompt = await previewGeneration(executable, workspace, {
      prompt: "Create a C++ node called editor_heartbeat with a 250 ms heartbeat period.",
    });
    assert.match(prompt, /editor_heartbeat\/src\/editor_heartbeat\.cpp/);
    const migration = await previewMigration(executable, workspace, "humble", "jazzy");
    assert.match(migration, /Release evidence.*https:\/\//);
    assert.deepEqual(readdirSync(workspace, { recursive: true }).sort(), initial);
  },
);

test(
  "runs the real read-only scanner against the repository ROS fixture",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const fixture = path.join(root, "fixtures/ws_faults");
    const scan = parseScan(
      await scanWorkspace(process.env.ROSLENS_TEST_EXECUTABLE, fixture, "scan"),
    );
    const graph = parseGraph(
      await scanWorkspace(
        process.env.ROSLENS_TEST_EXECUTABLE,
        fixture,
        "graph",
      ),
    );
    assert.ok(scan.packages.length > 0);
    assert.deepEqual(
      topicReferences(graph, "/fixture_qos").map((item) => item.kind),
      ["publisher", "subscriber"],
    );
  },
);

test(
  "loads dependency diagnostics from the real CLI with source anchors",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_dep_checks"),
      "diagnose",
    );
    output.diagnostics.push({
      code: "DEP-004",
      path: "../outside/CMakeLists.txt",
      line: 1,
      col: 1,
      detail: "Out of scope",
    });
    const diagnostics = parseWorkspaceDiagnostics(output);
    assert.deepEqual(
      diagnostics.map(({ code, file, line, col }) => [code, file, line, col]),
      [
        ["DEP-004", "broken_interfaces/CMakeLists.txt", 4, 1],
        ["DEP-004", "broken_interfaces/CMakeLists.txt", 5, 1],
        ["DEP-006", "broken_interfaces/CMakeLists.txt", 6, 1],
      ],
    );
  },
);

test(
  "loads source dependency diagnostics and keeps manifest repairs opt-in",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_dep_sources"),
      "diagnose",
    );
    output.diagnostics[0].repair = [["exec_depend", "launch"]];
    const findings = parseWorkspaceDiagnostics(output);
    assert.equal(findings.length, 6);
    assert.ok(findings.every(({ fixable }) => !fixable));
    assert.deepEqual(
      findings.map(({ code, severity }) => [code, severity]),
      [["DEP-003", "warning"], ...Array(5).fill(["DEP-001", "error"])],
    );
    const [unused] = parseWorkspaceDiagnostics({
      diagnostics: [
        {
          code: "DEP-002",
          path: "probe/package.xml",
          manifest_path: "probe/package.xml",
          detail: "Review the unreferenced interface dependency.",
          severity: "info",
          line: 9,
          col: 3,
        },
      ],
    });
    assert.equal(unused.severity, "info");
    assert.equal(unused.fixable, false);
  },
);

test(
  "loads the missing launch executable diagnostic from the CLI",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_launch_executables"),
      "diagnose",
    );
    const findings = parseWorkspaceDiagnostics(output);
    assert.deepEqual(
      findings.map(({ code, file, line, col, severity, fixable }) => [
        code, file, line, col, severity, fixable,
      ]),
      [["DEP-007", "launch_executable_fixture/launch/missing.launch.py", 10, 28, "error", false]],
    );
  },
);

test(
  "loads missing parameter files and stale node scopes from the CLI",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_launch_params"),
      "diagnose",
    );
    const findings = parseWorkspaceDiagnostics(output);
    assert.deepEqual(
      findings.map(({ code, file, line, col, severity, fixable }) => [
        code, file, line, col, severity, fixable,
      ]),
      [
        ["DEP-010", "parameter_launch_fixture/config/stale_scope.yaml", 1, 1, "warning", false],
        ["DEP-008", "parameter_launch_fixture/launch/fault.launch.py", 14, 13, "error", false],
      ],
    );
  },
);

test(
  "loads the parameter name warning at the YAML key",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_param_names"),
      "diagnose",
    );
    const findings = parseWorkspaceDiagnostics(output);
    assert.deepEqual(
      findings.map(({ code, file, line, col, severity, fixable }) => [
        code, file, line, col, severity, fixable,
      ]),
      [["DEP-010", "name_probe/config/fault.yaml", 3, 5, "warning", false]],
    );
  },
);

test(
  "loads the parameter type warning from the CLI without offering a manifest repair",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_param_types"),
      "diagnose",
    );
    output.diagnostics[0].repair = [["depend", "rclpy"]];
    const findings = parseWorkspaceDiagnostics(output);
    assert.deepEqual(
      findings.map(({ code, file, line, col, severity, fixable }) => [
        code, file, line, col, severity, fixable,
      ]),
      [["DEP-011", "parameter_probe/config/fault.yaml", 3, 18, "warning", false]],
    );
  },
);

test(
  "loads Python and C++ callback diagnostics without manifest Quick Fixes",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async () => {
    const output = await scanWorkspace(
      process.env.ROSLENS_TEST_EXECUTABLE,
      path.join(root, "fixtures/ws_concurrency"),
      "diagnose",
    );
    output.diagnostics[0].repair = [["depend", "rclpy"]];
    const diagnostics = parseWorkspaceDiagnostics(output);
    assert.equal(diagnostics.length, 12);
    assert.ok(diagnostics.every((finding) => !finding.fixable));
    assert.deepEqual(
      diagnostics
        .filter(({ code }) => code === "CONC-001")
        .map(({ file, line, col, severity }) => [file, line, col, severity]),
      [
        ["faulty_callbacks/fault_cases.py", 30, 9, "error"],
        ["faulty_cpp/cases.cpp", 34, 5, "error"],
      ],
    );
    assert.ok(
      diagnostics.some(
        ({ code, severity }) => code === "CONC-004" && severity === "warning",
      ),
    );
  },
);
