import { useEffect, useRef, useState } from "react";
import {
  skipToken,
  useMutation,
  useQuery,
  useQueryClient,
} from "@tanstack/react-query";
import { api, ApiError, readApi, sourceParams } from "./data";
import type { components } from "./generated/api";
import { Details } from "./ui";

type Template = components["schemas"]["TemplateRequest"]["template"];
type ScaffoldLanguage = NonNullable<
  components["schemas"]["TemplateRequest"]["language"]
>;
type Distro = components["schemas"]["MigrationRequest"]["from_distro"];
type ScaffoldDistro = NonNullable<
  components["schemas"]["TemplateRequest"]["distro"]
>;
type ScaffoldResult = components["schemas"]["TemplatePreview"] & {
  verification?: components["schemas"]["TemplateVerification"];
};
export type ScaffoldReceipt = {
  receipt: components["schemas"]["ScaffoldUndo"];
  label: string;
};
type SourceAnchor = components["schemas"]["SourceAnchor"];
type DependencyFixRequest = components["schemas"]["DependencyFixRequest"];
const matchMethods = {
  name: "Exact name",
  launch: "Launch executable",
  topic_overlap: "Endpoint overlap",
};

function checkScaffoldEdit(response: Response, failure: unknown) {
  if (response.ok) return;
  if (response.status === 500) {
    if (
      failure &&
      typeof failure === "object" &&
      "detail" in failure &&
      typeof failure.detail === "string" &&
      /^Patch rollback was incomplete\. Preserve backup \.lens\/backups\/[0-9a-f]{32}$/.test(
        failure.detail,
      )
    ) {
      throw new Error(failure.detail);
    }
    throw new Error(
      "The server could not confirm the result. Check the workspace before retrying.",
    );
  }
  throw new ApiError(response.status);
}

function WorkspaceUnavailable() {
  return (
    <section className="panel bag-details">
      <h2>Workspace analysis unavailable</h2>
      <p>
        Start the server with <code>--workspace-root</code> pointing to the ROS
        workspace to inspect.
      </p>
    </section>
  );
}

function useWorkspace(watch = false) {
  return useQuery({
    queryKey: ["workspace"],
    queryFn: () => readApi(api.GET("/api/v1/workspace")),
    retry: false,
    refetchInterval: (query) => (watch && query.state.data ? 1_000 : false),
  });
}

export function WorkspaceView({
  source,
  live,
  receipts,
  setReceipts,
}: {
  source: string;
  live: boolean;
  receipts: ScaffoldReceipt[];
  setReceipts: (
    update: (current: ScaffoldReceipt[]) => ScaffoldReceipt[],
  ) => void;
}) {
  const queryClient = useQueryClient();
  const workspace = useWorkspace(true);
  const revision = workspace.data?.revision;
  const [selectedSource, setSelectedSource] = useState<{
    anchor: SourceAnchor;
    revision: number | undefined;
  } | null>(null);
  const sourceButton = useRef<HTMLButtonElement | null>(null);
  const sourceHeading = useRef<HTMLHeadingElement>(null);
  const fixButton = useRef<HTMLButtonElement | null>(null);
  const fixHeading = useRef<HTMLHeadingElement>(null);
  const anchor =
    selectedSource?.revision === revision ? selectedSource?.anchor : undefined;
  const [query, setQuery] = useState("");
  const [showLaunch, setShowLaunch] = useState(false);
  const [template, setTemplate] = useState<Template>("node_py");
  const [language, setLanguage] = useState<ScaffoldLanguage | "auto">("auto");
  const [distro, setDistro] = useState<ScaffoldDistro>("jazzy");
  const [name, setName] = useState("");
  const [usePrompt, setUsePrompt] = useState(false);
  const [useGenerationProvider, setUseGenerationProvider] = useState(false);
  const [prompt, setPrompt] = useState("");
  const editStatus = useRef<HTMLParagraphElement>(null);
  const supportsLanguageChoice =
    template === "service_server" ||
    template === "service_client" ||
    template === "action_server" ||
    template === "action_client";
  const infrastructure =
    template === "dockerfile" ||
    template === "devcontainer" ||
    template === "github_ci";
  const canVerify =
    !!workspace.data?.generation_distro &&
    (usePrompt ||
      (!infrastructure &&
        template !== "launch_py" &&
        template !== "launch_test" &&
        template !== "params_yaml"));
  const providerEnabled = !!workspace.data?.generation_provider;
  const fix = useMutation({
    mutationFn: ({
      request,
    }: {
      request: DependencyFixRequest;
      revision: number | undefined;
    }) => readApi(api.POST("/api/v1/workspace/fix/preview", { body: request })),
  });
  const fixPreview =
    fix.variables?.revision === revision ? fix.data : undefined;
  const diagnosis = useMutation({
    mutationFn: () => readApi(api.POST("/api/v1/workspace/diagnose")),
    onMutate: () => fix.reset(),
  });
  const refresh = useMutation({
    mutationFn: () => readApi(api.POST("/api/v1/workspace/scan")),
    onSuccess: (result) => {
      queryClient.setQueryData(["workspace"], result);
      diagnosis.reset();
      fix.reset();
    },
  });
  const graph = useQuery({
    queryKey: ["code-graph", workspace.data?.revision],
    enabled: !!workspace.data,
    queryFn: () => readApi(api.GET("/api/v1/workspace/codegraph")),
  });
  const launch = useQuery({
    queryKey: ["workspace-launch", workspace.data?.revision],
    enabled: showLaunch && !!workspace.data,
    queryFn: () => readApi(api.GET("/api/v1/workspace/launch")),
  });
  const diff = useMutation({
    mutationFn: ({
      observedSource,
    }: {
      observedSource: string;
      revision: number | undefined;
    }) =>
      readApi(
        api.GET("/api/v1/workspace/diff", {
          params: sourceParams(observedSource),
        }),
      ),
  });
  const comparison =
    diff.variables?.observedSource === source &&
    diff.variables.revision === revision
      ? diff.data
      : undefined;
  const preview = useQuery({
    queryKey: ["workspace-source", revision, anchor],
    queryFn:
      anchor && revision !== undefined
        ? () =>
            readApi(
              api.POST("/api/v1/workspace/source", {
                body: { ...anchor, revision },
              }),
            )
        : skipToken,
    retry: false,
    gcTime: 0,
  });
  const sourceExcerpt = preview.data;
  useEffect(() => {
    if (anchor) sourceHeading.current?.focus();
  }, [anchor]);
  useEffect(() => {
    if (fixPreview) fixHeading.current?.focus();
  }, [fixPreview]);

  function sourceLocation({ file, line, col }: SourceAnchor) {
    const label = (
      <code>
        {file}:{line}:{col}
      </code>
    );
    if (!workspace.data?.source_preview) return label;
    return (
      <button
        className="button"
        type="button"
        onClick={(event) => {
          sourceButton.current = event.currentTarget;
          setSelectedSource({ anchor: { file, line, col }, revision });
        }}
      >
        {label}
      </button>
    );
  }
  const scaffold = useMutation<ScaffoldResult, Error, boolean>({
    mutationFn: (verify) => {
      const body = usePrompt
        ? {
            prompt,
            use_provider: providerEnabled && useGenerationProvider,
          }
        : {
            template,
            name,
            namespace: "",
            ...(supportsLanguageChoice && language !== "auto" && { language }),
            ...(infrastructure && { distro }),
          };
      return verify
        ? readApi(api.POST("/api/v1/workspace/scaffold/verify", { body }))
        : readApi(api.POST("/api/v1/workspace/scaffold/preview", { body }));
    },
  });
  function refreshAfterScaffoldEdit() {
    void queryClient.invalidateQueries({ queryKey: ["workspace"] });
    diagnosis.reset();
    fix.reset();
  }
  const applyScaffold = useMutation({
    mutationFn: async (review: {
      body: components["schemas"]["ScaffoldApproval"];
      label: string;
    }) => {
      const { response, data, error } = await api.POST(
        "/api/v1/workspace/scaffold/apply",
        { body: review.body },
      );
      checkScaffoldEdit(response, error);
      if (!data) throw new Error("The server did not return an undo receipt.");
      return data;
    },
    onSuccess: (receipt, review) => {
      setReceipts((current) => [{ receipt, label: review.label }, ...current]);
      scaffold.reset();
      refreshAfterScaffoldEdit();
    },
  });
  const undoScaffold = useMutation({
    mutationFn: async (receipt: ScaffoldReceipt["receipt"]) => {
      const { response, error } = await api.POST(
        "/api/v1/workspace/scaffold/undo",
        {
          body: receipt,
        },
      );
      checkScaffoldEdit(response, error);
    },
    onSuccess: (_, receipt) => {
      setReceipts((current) =>
        current.filter(
          (item) => item.receipt.undo_token !== receipt.undo_token,
        ),
      );
      applyScaffold.reset();
      scaffold.reset();
      refreshAfterScaffoldEdit();
    },
  });
  useEffect(() => {
    if (applyScaffold.isSuccess || undoScaffold.isSuccess)
      editStatus.current?.focus();
  }, [applyScaffold.isSuccess, undoScaffold.isSuccess]);
  const editingScaffold = applyScaffold.isPending || undoScaffold.isPending;
  if (workspace.isError) return <WorkspaceUnavailable />;
  if (!workspace.data)
    return <p role="status">Scanning the configured workspace…</p>;
  const items = graph.data?.entities ?? [];
  const matching = items.filter((item) =>
    `${item.resolved_name ?? item.name_expr} ${item.kind} ${item.file}`
      .toLowerCase()
      .includes(query.trim().toLowerCase()),
  );
  const conventions = scaffold.data?.conventions;
  const conventionRows = [
    [
      "Language",
      conventions?.language === "cpp" ? "C++" : conventions?.language,
    ],
    ["Build type", conventions?.build_type],
    ["Python filenames", conventions?.python_naming],
    ["C++ filenames", conventions?.cpp_naming],
    ["Parameter keys", conventions?.parameter_naming],
    ["Publisher queue depth", conventions?.publisher_depth?.toString()],
    ["Test layout", conventions?.test_layout],
    ["Formatters", conventions?.formatters.join(", ")],
    ["Existing SPDX header", conventions?.license_identifier],
  ].flatMap(([label, value]) =>
    label && value ? [[label, value] as const] : [],
  );
  return (
    <>
      <section className="panel bag-details">
        <h2>{workspace.data.label}</h2>
        <p>
          {workspace.data.packages.length} packages · {workspace.data.files}{" "}
          files
        </p>
        <div className="bag-actions">
          <button
            className="button"
            type="button"
            disabled={refresh.isPending || diagnosis.isPending}
            onClick={() => refresh.mutate()}
          >
            Rescan workspace
          </button>
          <button
            className="button"
            type="button"
            disabled={!live || diff.isPending}
            onClick={() => diff.mutate({ observedSource: source, revision })}
          >
            Compare with observed graph
          </button>
          <button
            className="button"
            type="button"
            disabled={diagnosis.isPending || refresh.isPending}
            onClick={() => diagnosis.mutate()}
          >
            Check source diagnostics
          </button>
        </div>
        {(diff.isError || refresh.isError) && (
          <p role="alert">Could not refresh or compare this workspace.</p>
        )}
        {diagnosis.isPending && <p role="status">Checking workspace source…</p>}
        {diagnosis.isError && (
          <p role="alert">Could not diagnose this workspace.</p>
        )}
        {diagnosis.data && (
          <section aria-label="Source diagnostics">
            <p role="status">
              {diagnosis.data.total_diagnostics} source diagnostics ·{" "}
              {diagnosis.data.total_issues} scan issues
            </p>
            {diagnosis.data.diagnostics.length > 0 && (
              <div className="bag-table">
                <table aria-label="Source diagnostics">
                  <thead>
                    <tr>
                      <th>Rule</th>
                      <th>Severity</th>
                      <th>Source</th>
                      <th>Finding</th>
                      {workspace.data.source_preview && <th>Review</th>}
                    </tr>
                  </thead>
                  <tbody>
                    {diagnosis.data.diagnostics.map((item) => (
                      <tr
                        key={`${item.path}:${item.line}:${item.col}:${item.code}:${item.detail}`}
                      >
                        <td>
                          <code>{item.code}</code>
                        </td>
                        <td>{item.severity}</td>
                        <td>
                          <code>
                            {item.path}:{item.line}:{item.col}
                          </code>
                        </td>
                        <td>{item.detail}</td>
                        {workspace.data?.source_preview && (
                          <td>
                            {item.fixable &&
                              (item.code === "DEP-004" ||
                                item.code === "DEP-006") && (
                                <button
                                  className="button"
                                  type="button"
                                  disabled={fix.isPending}
                                  onClick={(event) => {
                                    fixButton.current = event.currentTarget;
                                    fix.mutate({
                                      request: {
                                        code: item.code as DependencyFixRequest["code"],
                                        file: item.path,
                                        line: item.line,
                                        col: item.col,
                                      },
                                      revision,
                                    });
                                  }}
                                >
                                  Preview fix
                                </button>
                              )}
                          </td>
                        )}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {fix.isPending && <p role="status">Preparing manifest diff…</p>}
            {fix.isError && (
              <p role="alert">
                Could not preview the repair. Refresh source diagnostics and try
                again.
              </p>
            )}
            {fixPreview && (
              <section aria-labelledby="workspace-fix-heading">
                <h3 id="workspace-fix-heading" ref={fixHeading} tabIndex={-1}>
                  Manifest fix preview
                </h3>
                <p>
                  <code>{fixPreview.files.join(", ")}</code>
                </p>
                <pre
                  className="workspace-diff"
                  aria-label="Manifest diff"
                  tabIndex={0}
                >
                  {fixPreview.diff}
                </pre>
                <p>
                  Review digest <code>{fixPreview.digest}</code>
                </p>
                <button
                  className="button"
                  type="button"
                  onClick={() => {
                    fix.reset();
                    fixButton.current?.focus();
                  }}
                >
                  Close fix preview
                </button>
              </section>
            )}
            {diagnosis.data.issues.length > 0 && (
              <ul aria-label="Source scan issues">
                {diagnosis.data.issues.map((issue, index) => (
                  <li key={index}>{issue}</li>
                ))}
              </ul>
            )}
            {(diagnosis.data.diagnostics.length <
              diagnosis.data.total_diagnostics ||
              diagnosis.data.issues.length < diagnosis.data.total_issues) && (
              <p>
                Run <code>lens workspace diagnose PATH</code> for the complete
                list.
              </p>
            )}
          </section>
        )}
        {!!workspace.data.issues.length && (
          <ul aria-label="Workspace issues">
            {workspace.data.issues.map((issue, index) => (
              <li key={index}>{issue}</li>
            ))}
          </ul>
        )}
        <div className="bag-table">
          <table aria-label="Workspace packages">
            <thead>
              <tr>
                <th>Package</th>
                <th>Build</th>
                <th>Version</th>
                <th>Path</th>
              </tr>
            </thead>
            <tbody>
              {workspace.data.packages.map((item) => (
                <tr key={item.path}>
                  <td>{item.name}</td>
                  <td>{item.build_types.join(", ") || "Unspecified"}</td>
                  <td>{item.version}</td>
                  <td>
                    <code>{item.path}</code>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {comparison && (
          <div aria-live="polite">
            <h3>Static-to-runtime comparison</h3>
            <p>
              {comparison.matched_nodes.length} matched ·{" "}
              {comparison.code_only.length} static only ·{" "}
              {comparison.runtime_only.length} runtime only ·{" "}
              {comparison.ambiguous.length} ambiguous
            </p>
            {!!comparison.matches?.length && (
              <div className="bag-table">
                <table aria-label="Matched nodes">
                  <thead>
                    <tr>
                      <th>Observed node</th>
                      <th>Match evidence</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {comparison.matches.map((match, index) => (
                      <tr key={index}>
                        <td>
                          <code>{match.runtime_fqn}</code>
                        </td>
                        <td>
                          {matchMethods[match.method]} ·{" "}
                          {Math.round(match.score * 100)}%
                          {match.score < 0.8 && " · Probable"}
                        </td>
                        <td>{sourceLocation(match.code)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {!!comparison.mismatches.length && (
              <ul aria-label="Comparison mismatches">
                {comparison.mismatch_details?.length
                  ? comparison.mismatch_details.map((item, index) => (
                      <li key={index}>
                        {sourceLocation(item)} · <code>{item.runtime_fqn}</code>
                        {item.topic && (
                          <>
                            {" "}
                            · <code>{item.topic}</code>
                          </>
                        )}
                        {" · "}
                        {item.field} · Expected {item.expected} · Observed{" "}
                        {item.observed.length
                          ? item.observed.join(", ")
                          : "no endpoint"}
                      </li>
                    ))
                  : comparison.mismatches.map((item, index) => (
                      <li key={index}>{item}</li>
                    ))}
              </ul>
            )}
            {!!comparison.rate_findings?.length && (
              <ul aria-label="Timer rate findings">
                {comparison.rate_findings.map((finding) => (
                  <li key={finding.id}>
                    <code>{finding.rule_id}</code> {finding.summary}
                    {finding.code_refs?.map((reference) => (
                      <div
                        key={`${reference.file}:${reference.line}:${reference.col}`}
                      >
                        {sourceLocation(reference)}
                      </div>
                    ))}
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </section>
      {anchor && (
        <section
          className="panel bag-details"
          aria-labelledby="workspace-source-heading"
        >
          <h2 id="workspace-source-heading" ref={sourceHeading} tabIndex={-1}>
            Source preview
          </h2>
          <p>
            <code>
              {anchor.file}:{anchor.line}:{anchor.col}
            </code>
          </p>
          <button
            className="button"
            type="button"
            onClick={() => {
              setSelectedSource(null);
              sourceButton.current?.focus();
            }}
          >
            Close source preview
          </button>
          {preview.isPending && <p role="status">Reading indexed source…</p>}
          {preview.isError && (
            <p role="alert">Could not read this source location.</p>
          )}
          {sourceExcerpt && (
            <pre className="workspace-source-code">
              {sourceExcerpt.lines.map((line, index) => {
                const number = sourceExcerpt.first_line + index;
                const text = `${number}  ${line}\n`;
                return number === anchor.line ? (
                  <mark key={number}>{text}</mark>
                ) : (
                  <span key={number}>{text}</span>
                );
              })}
            </pre>
          )}
        </section>
      )}
      <details
        className="panel bag-details"
        onToggle={(event) => setShowLaunch(event.currentTarget.open)}
      >
        <summary>Launch files</summary>
        {showLaunch && launch.isPending && (
          <p role="status">Reading launch files…</p>
        )}
        {launch.isError && <p role="alert">Could not read launch files.</p>}
        {launch.data && (
          <>
            <p>
              Showing {launch.data.nodes.length} of {launch.data.total_nodes}{" "}
              node declarations
              {launch.data.total_issues > 0 &&
                ` · ${launch.data.total_issues} file issues`}
            </p>
            {launch.data.nodes.length > 0 && (
              <div className="bag-table">
                <table aria-label="Launch node declarations">
                  <thead>
                    <tr>
                      <th>Node</th>
                      <th>Executable</th>
                      <th>Remappings</th>
                      <th>Parameters</th>
                      <th>Source</th>
                    </tr>
                  </thead>
                  <tbody>
                    {launch.data.nodes.map((node) => (
                      <tr key={`${node.path}:${node.line}:${node.col}`}>
                        <td>
                          <code>{node.fqn ?? node.name ?? "Unresolved"}</code>
                          {node.conditional && <div>Conditional</div>}
                          {node.unresolved.length > 0 && (
                            <div>Unresolved {node.unresolved.join(", ")}</div>
                          )}
                        </td>
                        <td>
                          {[node.package, node.executable]
                            .filter(Boolean)
                            .join("/")}
                        </td>
                        <td>
                          {node.remappings.map(([from, to], index) => (
                            <div key={index}>
                              <code>
                                {from} → {to}
                              </code>
                            </div>
                          ))}
                        </td>
                        <td>
                          {node.parameters.map((parameter) => (
                            <div key={parameter.name}>
                              <code>{parameter.name}</code>{" "}
                              {parameter.value == null
                                ? parameter.type
                                : String(parameter.value)}
                            </div>
                          ))}
                        </td>
                        <td>
                          <code>
                            {node.path}:{node.line}:{node.col}
                          </code>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
            {launch.data.issues.length > 0 && (
              <ul aria-label="Launch file issues">
                {launch.data.issues.map((issue) => (
                  <li key={issue}>{issue}</li>
                ))}
              </ul>
            )}
          </>
        )}
      </details>
      <section className="panel bag-details">
        <h2>Source observations</h2>
        <label className="bag-field">
          Filter source observations
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
          />
        </label>
        <p>
          Showing {Math.min(matching.length, 200)} of {matching.length} matching
          observations
        </p>
        <div className="bag-table">
          <table aria-label="Code graph observations">
            <thead>
              <tr>
                <th>Entity</th>
                <th>Kind</th>
                <th>Source</th>
              </tr>
            </thead>
            <tbody>
              {matching.slice(0, 200).map((item, index) => (
                <tr key={index}>
                  <td>{item.resolved_name ?? item.name_expr}</td>
                  <td>{item.kind}</td>
                  <td>{sourceLocation(item)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <section className="panel bag-details">
        <h2>Preview a scaffold</h2>
        <form
          className="bag-form"
          onChange={() => scaffold.reset()}
          onSubmit={(event) => {
            event.preventDefault();
            applyScaffold.reset();
            const submitter = (event.nativeEvent as SubmitEvent).submitter;
            scaffold.mutate(submitter?.getAttribute("value") === "verify");
          }}
        >
          <label className="bag-field">
            Scaffold input
            <select
              value={usePrompt ? "prompt" : "template"}
              onChange={(event) =>
                setUsePrompt(event.target.value === "prompt")
              }
            >
              <option value="template">Choose a template</option>
              <option value="prompt">Describe a scaffold</option>
            </select>
          </label>
          {usePrompt ? (
            <>
              <label className="bag-field">
                Scaffold prompt
                <textarea
                  maxLength={512}
                  rows={3}
                  value={prompt}
                  required
                  onChange={(event) => setPrompt(event.target.value)}
                  placeholder="Create a Python node called status_probe in /lab."
                />
              </label>
              {providerEnabled && (
                <label>
                  <input
                    type="checkbox"
                    checked={useGenerationProvider}
                    onChange={(event) =>
                      setUseGenerationProvider(event.target.checked)
                    }
                  />{" "}
                  Use configured scaffold provider
                </label>
              )}
            </>
          ) : (
            <>
              <label className="bag-field">
                Scaffold template
                <select
                  value={template}
                  onChange={(event) =>
                    setTemplate(event.target.value as Template)
                  }
                >
                  <option value="node_py">Python node package</option>
                  <option value="node_cpp">C++ node package</option>
                  <option value="lifecycle_py">
                    Python lifecycle node package
                  </option>
                  <option value="lifecycle_cpp">
                    C++ lifecycle node package
                  </option>
                  <option value="composable_cpp">C++ component package</option>
                  <option value="service_server">Service server package</option>
                  <option value="service_client">Service client package</option>
                  <option value="action_server">Action server package</option>
                  <option value="action_client">Action client package</option>
                  <option value="interfaces_pkg">ROS interface package</option>
                  <option value="launch_py">Python launch file</option>
                  <option value="params_yaml">ROS parameter file</option>
                  <option value="launch_test">ROS launch test</option>
                  <option value="dockerfile">Dockerfile</option>
                  <option value="devcontainer">Development container</option>
                  <option value="github_ci">
                    GitHub workflow draft
                  </option>
                </select>
              </label>
              {supportsLanguageChoice && (
                <label className="bag-field">
                  Scaffold language
                  <select
                    value={language}
                    onChange={(event) =>
                      setLanguage(
                        event.target.value as ScaffoldLanguage | "auto",
                      )
                    }
                  >
                    <option value="auto">
                      Match workspace (Python fallback)
                    </option>
                    <option value="python">Python</option>
                    <option value="cpp">C++</option>
                  </select>
                </label>
              )}
              {infrastructure && (
                <label className="bag-field">
                  ROS distribution
                  <select
                    value={distro}
                    onChange={(event) =>
                      setDistro(event.target.value as ScaffoldDistro)
                    }
                  >
                    <option value="humble">Humble</option>
                    <option value="jazzy">Jazzy</option>
                    <option value="lyrical">Lyrical</option>
                  </select>
                </label>
              )}
              <label className="bag-field">
                {infrastructure ? "Project name" : "Package name"}
                <input
                  pattern="[a-z][a-z0-9_]*"
                  maxLength={64}
                  value={name}
                  required
                  onChange={(event) => setName(event.target.value)}
                />
              </label>
            </>
          )}
          <div className="bag-actions">
            <button
              className="button"
              type="submit"
              disabled={scaffold.isPending || editingScaffold}
            >
              Preview scaffold
            </button>
            {canVerify && (
              <button
                className="button"
                type="submit"
                value="verify"
                disabled={scaffold.isPending || editingScaffold}
              >
                Build and verify in {workspace.data.generation_distro}
              </button>
            )}
          </div>
        </form>
        {scaffold.isPending && scaffold.variables && (
          <p role="status">Verifying the scaffold in a local container…</p>
        )}
        {scaffold.isError && (
          <p role="alert">
            {scaffold.variables
              ? "Could not verify this package in the configured ROS image."
              : usePrompt && useGenerationProvider && providerEnabled
                ? "The configured provider could not produce a scaffold preview."
                : usePrompt
                  ? "Could not render this prompt. Use a supported scaffold kind and a package name."
                  : "Could not render this scaffold."}
          </p>
        )}
        {scaffold.data?.verification && (
          <details>
            <summary>
              {scaffold.data.verification.passed
                ? "Scaffold verified"
                : "Scaffold verification failed"}
            </summary>
            <p>
              {scaffold.data.verification.stages.length
                ? `Passed · ${scaffold.data.verification.stages.join(", ")}`
                : "No verification steps passed"}
            </p>
            {!!scaffold.data.verification.doctor_findings.length && (
              <ul aria-label="Doctor findings from the verified graph">
                {scaffold.data.verification.doctor_findings.map((finding) => (
                  <li key={finding.id}>
                    <code>{finding.rule_id}</code> {finding.title}
                  </li>
                ))}
              </ul>
            )}
            <pre className="workspace-diff" tabIndex={0}>
              {scaffold.data.verification.log}
            </pre>
          </details>
        )}
        {scaffold.data && (
          <details open>
            <summary>
              Scaffold diff · {scaffold.data.files.length} files
            </summary>
            {conventionRows.length > 0 && (
              <>
                <h3>Workspace conventions</h3>
                <Details values={conventionRows} />
              </>
            )}
            <pre
              className="workspace-diff"
              tabIndex={0}
              aria-label="Scaffold diff"
            >
              {scaffold.data.diff}
            </pre>
            <p>
              Review digest <code>{scaffold.data.digest}</code>
            </p>
            {!!scaffold.data.apply_token && (
              <button
                className="button"
                type="button"
                disabled={editingScaffold || applyScaffold.isError}
                onClick={() => {
                  const result = scaffold.data;
                  const file = result?.files[0];
                  if (result?.apply_token && file) {
                    undoScaffold.reset();
                    applyScaffold.mutate({
                      label: file,
                      body: {
                        digest: result.digest,
                        apply_token: result.apply_token,
                      },
                    });
                  }
                }}
              >
                {scaffold.data.verification
                  ? "Apply reviewed scaffold"
                  : "Apply unverified scaffold"}
              </button>
            )}
          </details>
        )}
        {applyScaffold.isError && (
          <p role="alert">
            {applyScaffold.error instanceof ApiError
              ? "The scaffold could not be applied. Preview it again."
              : applyScaffold.error.message}
          </p>
        )}
        {(undoScaffold.isSuccess || applyScaffold.isSuccess) && (
          <p ref={editStatus} role="status" tabIndex={-1}>
            {undoScaffold.isSuccess ? "Scaffold undone." : "Scaffold applied."}
          </p>
        )}
        {receipts.map(({ receipt, label }) => (
          <div className="bag-actions" key={receipt.undo_token}>
            <button
              className="button"
              type="button"
              disabled={editingScaffold}
              onClick={() => undoScaffold.mutate(receipt)}
            >
              Undo scaffold · {label}
            </button>
            <details>
              <summary>Recovery token</summary>
              <p>
                <code>{receipt.undo_token}</code>
              </p>
            </details>
          </div>
        ))}
        {undoScaffold.isError && (
          <p role="alert">
            {undoScaffold.error instanceof ApiError
              ? "Could not restore the scaffold from its receipt."
              : undoScaffold.error.message}
          </p>
        )}
      </section>
    </>
  );
}

export function MigrateView() {
  const workspace = useWorkspace();
  const [from, setFrom] = useState<Distro>("humble");
  const plan = useMutation({
    mutationFn: () =>
      readApi(
        api.POST("/api/v1/workspace/migrate/plan", {
          body: {
            from_distro: from,
            to_distro: from === "humble" ? "jazzy" : "lyrical",
          },
        }),
      ),
  });
  if (workspace.isError) return <WorkspaceUnavailable />;
  if (workspace.isPending)
    return <p role="status">Loading the configured workspace…</p>;
  return (
    <section className="panel bag-details">
      <h2>Plan a distribution migration</h2>
      <p>
        Review source-backed changes for {workspace.data.label}. The preview
        leaves the workspace untouched.
      </p>
      <form
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          plan.mutate();
        }}
      >
        <label className="bag-field">
          Distribution pair
          <select
            value={from}
            onChange={(event) => setFrom(event.target.value as Distro)}
          >
            <option value="humble">Humble to Jazzy</option>
            <option value="jazzy">Jazzy to Lyrical</option>
          </select>
        </label>
        <button
          className="button button-primary"
          type="submit"
          disabled={plan.isPending}
        >
          Plan migration
        </button>
      </form>
      {plan.isError && <p role="alert">The migration plan is unavailable.</p>}
      {plan.data && (
        <div className="bag-details" aria-live="polite">
          <h3>{plan.data.findings.length} catalogue findings</h3>
          <ul>
            {plan.data.findings.map((item, index) => (
              <li key={index}>
                <strong>{item.title}</strong> ·{" "}
                {item.disposition.replaceAll("_", " ")} ·{" "}
                <code>
                  {item.path}:{item.line}
                </code>
                <p>{item.recommendation}</p>
                <a href={item.source_url} rel="noreferrer">
                  Release documentation
                </a>
              </li>
            ))}
          </ul>
          {!!plan.data.issues.length && (
            <ul aria-label="Migration issues">
              {plan.data.issues.map((item, index) => (
                <li key={index}>{item}</li>
              ))}
            </ul>
          )}
          {plan.data.diffs.map((diff, index) => (
            <pre
              className="workspace-diff"
              key={index}
              tabIndex={0}
              aria-label="Migration diff"
            >
              {diff}
            </pre>
          ))}
        </div>
      )}
    </section>
  );
}
