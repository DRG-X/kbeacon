import { expect, test } from "@playwright/test";

async function checkAccessibility(page) {
  const axePath = process.env.ROSLENS_AXE_PATH;
  if (!axePath) return;
  if (!(await page.evaluate(() => Boolean(window.axe)))) {
    await page.addScriptTag({ path: axePath });
  }
  const violations = await page.evaluate(async () => {
    const result = await window.axe.run();
    return result.violations.map(({ id, nodes }) => ({
      id,
      targets: nodes.map(({ target, failureSummary }) => ({
        target,
        failureSummary,
      })),
    }));
  });
  expect(violations).toEqual([]);
}

async function navigate(page, name) {
  await page
    .getByRole("navigation")
    .getByRole("button", { name, exact: true })
    .click();
  await expect(page.getByRole("heading", { name, exact: true })).toBeVisible();
}

test("review, apply and undo exact scaffold changes from the loopback dashboard", async ({
  page,
  request,
}) => {
  test.skip(
    !!process.env.ROSLENS_DASHBOARD_GENERATION_DISTRO,
    "This case applies an unverified preview",
  );
  const listPackages = async () =>
    (await (await request.get("/api/v1/workspace")).json()).packages.map(
      (entry) => entry.name,
    );
  const home = await page.goto("/");
  expect(home.headers()["x-frame-options"]).toBe("DENY");
  await navigate(page, "Workspace");
  for (const name of ["browser_apply_probe", "browser_apply_other"]) {
    await page.getByLabel("Package name").fill(name);
    await page.getByRole("button", { name: "Preview scaffold" }).click();
    await expect(page.getByLabel("Scaffold diff")).toContainText(
      `<name>${name}</name>`,
    );
    expect(await listPackages()).not.toContain(name);
    await page
      .getByRole("button", { name: "Apply unverified scaffold" })
      .click();
    await expect(
      page.getByText("Scaffold applied.", { exact: true }),
    ).toBeFocused();
    expect(await listPackages()).toContain(name);
  }
  await navigate(page, "Overview");
  await navigate(page, "Workspace");
  for (const name of ["browser_apply_probe", "browser_apply_other"]) {
    await page
      .getByRole("button", {
        name: new RegExp(`^Undo scaffold · src/${name}/`),
      })
      .click();
    await expect(
      page.getByText("Scaffold undone.", { exact: true }),
    ).toBeFocused();
    expect(await listPackages()).not.toContain(name);
  }
  await checkAccessibility(page);
});

test("preview a typed scaffold using the explicitly selected mock provider", async ({
  page,
  request,
}) => {
  test.skip(
    process.env.ROSLENS_DASHBOARD_PROVIDER !== "1",
    "Mock provider is opt-in",
  );
  await page.goto("/");
  await navigate(page, "Workspace");
  await page.getByLabel("Scaffold input").selectOption("prompt");
  await page
    .getByLabel("Scaffold prompt")
    .fill('Set heartbeat text to status "ready".');
  const provider = page.getByLabel("Use configured scaffold provider");
  await expect(provider).not.toBeChecked();
  await provider.check();
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    'status "ready"',
  );
  const workspace = await (await request.get("/api/v1/workspace")).json();
  expect(workspace.packages.map((entry) => entry.name)).not.toContain(
    "browser_provider_probe",
  );
  await checkAccessibility(page);
});

test("QoS Advisor offers a role override and a reviewed source diff", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByLabel("ROS source").selectOption("qos-advisor-fixture");
  await navigate(page, "Topics");
  await page.getByRole("button", { name: "/lab/state", exact: true }).click();
  const inspector = page.getByRole("complementary", {
    name: "topic inspector",
  });
  await expect(
    inspector.getByText(/State or status · Conventional topic name/),
  ).toBeVisible();
  await inspector.getByLabel("Topic role").selectOption("sensor_data");
  await expect(
    inspector.getByText("Sensor data · Selected topic role"),
  ).toBeVisible();
  await inspector
    .getByRole("button", { name: "Preview QoS fix for /lab/reader" })
    .click();
  await expect(inspector.getByLabel("QoS diff")).toContainText(
    "+                reliability=Reliability.BEST_EFFORT,",
  );
  await checkAccessibility(page);

  await page.getByLabel("ROS source").selectOption("qos_001");
  await page.getByRole("button", { name: "/fixture_qos", exact: true }).click();
  await inspector
    .getByRole("button", {
      name: "Preview QoS fix for /fixture_qos_subscriber",
    })
    .click();
  await expect(inspector.getByLabel("QoS diff")).toContainText(
    '+      "/fixture_qos", rclcpp::QoS(10).best_effort(),',
  );
});

test("inspect recorded diagnostics without external network or AI credentials", async ({
  page,
  context,
  baseURL,
}) => {
  const external = [];
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === baseURL) return route.continue();
    external.push(url.origin);
    return route.abort();
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.getByRole("button", { name: "Run Doctor", exact: true }).click();
  await expect(page.getByText("/ 100", { exact: true })).toBeVisible();
  await checkAccessibility(page);

  await navigate(page, "Graph");
  const topic = page
    .locator(".react-flow__node")
    .getByText("/fixture_qos", { exact: true });
  await expect(topic).toBeVisible();
  await topic.click();
  await expect(
    page.getByRole("heading", { name: "Pairwise reliability" }),
  ).toBeVisible();
  await expect(page.getByText("incompatible", { exact: true })).toBeVisible();
  const capture = process.env.ROSLENS_DASHBOARD_SCREENSHOT;
  if (capture) {
    await page.evaluate(() => document.fonts.ready);
    await page.screenshot({ path: capture, animations: "disabled" });
  }
  await page.getByRole("button", { name: "Close inspector" }).click();
  await checkAccessibility(page);

  await navigate(page, "Topics");
  await page
    .getByRole("searchbox", { name: "Filter topics" })
    .fill("fixture_qos");
  await page.getByRole("button", { name: "/fixture_qos", exact: true }).click();
  await expect(
    page.getByRole("heading", { name: "Pairwise reliability" }),
  ).toBeVisible();
  await checkAccessibility(page);

  await navigate(page, "TF");
  await expect(
    page.getByRole("heading", { name: "Transform lookup" }),
  ).toBeVisible();
  await navigate(page, "Logs");
  await page.getByRole("button", { name: "Pause", exact: true }).click();
  await expect(
    page.getByRole("button", { name: "Resume", exact: true }),
  ).toBeVisible();

  await navigate(page, "Findings");
  const table = page.getByRole("table", { name: "ROS findings" });
  await table.getByRole("button").first().click();
  await page.getByRole("button", { name: "Explain", exact: true }).click();
  await expect(page.getByText("Local rule explanation")).toBeVisible();
  const guidance = page.getByRole("region", { name: "Reference checks" });
  await expect(guidance).toContainText("ros2 topic info --verbose <topic>");
  await expect(guidance.getByRole("link").first()).toHaveAttribute(
    "href",
    /docs\.ros\.org.*qos-compatibilities/,
  );
  await expect(guidance.getByRole("link").first()).toHaveAttribute(
    "rel",
    /noreferrer/,
  );
  await page.getByRole("button", { name: "Acknowledge", exact: true }).click();
  await expect(
    page.getByRole("complementary").getByText("Acknowledged", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Clear acknowledgement" }).click();
  await expect(
    page.getByRole("button", { name: "Acknowledge", exact: true }),
  ).toBeVisible();
  await checkAccessibility(page);

  await page.keyboard.press("Control+k");
  await page
    .getByRole("dialog")
    .getByRole("searchbox")
    .fill("fixture_qos_subscriber");
  await page.keyboard.press("Enter");
  await expect(
    page.getByRole("heading", { name: "Nodes", exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("complementary", { name: "node inspector" }),
  ).toBeVisible();

  await navigate(page, "Settings");
  await expect(
    page.getByRole("heading", { name: "Default live observer budget" }),
  ).toBeVisible();
  await expect(page.getByText("150 MB", { exact: true })).toBeVisible();
  await expect(page.getByText("20 MB/s", { exact: true })).toBeVisible();
  await page.getByLabel("Dashboard theme").selectOption("light");
  await expect(page.locator("html")).toHaveAttribute("data-theme", "light");
  await checkAccessibility(page);

  await page.getByRole("button", { name: "Copilot", exact: true }).click();
  await page
    .getByLabel("Ask about the observed graph")
    .fill("Explain QOS-001 on /fixture_qos");
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(page.getByRole("heading", { name: /QOS-001/ })).toBeVisible();
  if (process.env.ROSLENS_TEST_DOCUMENTATION === "1") {
    const source = page.getByText(
      "ROS documentation · Quality of Service (QoS)",
      { exact: true },
    );
    await source.click();
    const dialog = page.getByRole("dialog", { name: "Local Copilot" });
    await expect(dialog).toContainText("CC BY 4.0");
    await expect(
      dialog.getByRole("link", { name: /docs\.ros\.org/ }),
    ).toHaveAttribute(
      "href",
      "https://docs.ros.org/en/jazzy/Concepts/Intermediate/About-Quality-of-Service-Settings.html",
    );
  }
  await expect(page.getByText("Workspace notes", { exact: true })).toHaveCount(
    0,
  );
  await page.getByLabel("Include workspace notes").check();
  await page.getByRole("button", { name: "Ask", exact: true }).click();
  await page.getByText("Workspace notes", { exact: true }).click();
  await expect(page.locator(".copilot-notes")).toContainText(
    "<script>fixture()</script>",
  );
  await expect(page.locator(".copilot-notes script")).toHaveCount(0);
  await checkAccessibility(page);
  await page
    .getByRole("dialog", { name: "Local Copilot" })
    .getByRole("button", { name: "Close" })
    .click();

  await page.setViewportSize({ width: 390, height: 844 });
  await navigate(page, "Overview");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(
    390,
  );
  await checkAccessibility(page);
  expect(external).toEqual([]);
  expect(errors).toEqual([]);
});

test("shows the reviewed Copilot meter and keeps local answers as the default", async ({
  page,
}) => {
  let reviewed = 0;
  const sent = [];
  await page.route("**/api/v1/ai/meter", (route) =>
    route.fulfill({
      json: {
        session_reserved_microusd: reviewed ? 100 : 0,
        session_cap_microusd: 900,
        daily_usage_microusd: reviewed ? 22 : 0,
        daily_cap_microusd: 900,
      },
    }),
  );
  await page.route("**/api/v1/ai/answer", (route) => {
    const body = route.request().postDataJSON();
    sent.push(body);
    if (!body.local_only) reviewed++;
    return route.fulfill({
      json: {
        answer: "Grounded answer",
        unknowns: [],
        usage: {
          provider_calls: body.local_only ? 0 : 1,
          cost_microusd: body.local_only ? 0 : 22,
        },
      },
    });
  });

  await page.goto("/");
  await page.getByRole("button", { name: "Copilot", exact: true }).click();
  const provider = page.getByLabel("Use Anthropic with terminal review");
  const notes = page.getByLabel("Include workspace notes");
  await expect(provider).toBeVisible();
  await expect(provider).not.toBeChecked();
  await notes.check();
  await page.getByLabel("Ask about the observed graph").fill("Explain QOS-001");
  const ask = page.getByRole("button", { name: "Ask", exact: true });
  await ask.click();
  await expect(page.getByText("Grounded answer")).toBeVisible();
  expect(sent).toEqual([
    expect.objectContaining({ local_only: true, workspace_notes: true }),
  ]);
  await provider.check();
  await expect(notes).toBeDisabled();
  await ask.click();
  await expect(
    page.getByText("Reported provider cost: 22 µUSD across 1 request(s)."),
  ).toBeVisible();
  await expect(
    page.getByText(/Daily charges and reservations: 22 of 900/),
  ).toBeVisible();
  expect(sent[1]).toEqual(
    expect.objectContaining({ local_only: false, workspace_notes: false }),
  );
  await checkAccessibility(page);
});

test("identifies topics placed on demand by the observer budget", async ({
  page,
}) => {
  await page.route("**/api/v1/graph*", async (route) => {
    const response = await route.fetch();
    const snapshot = await response.json();
    snapshot.monitoring = {
      ...snapshot.monitoring,
      demoted_topics: ["/fixture_qos"],
    };
    await route.fulfill({ response, json: snapshot });
  });
  await page.goto("/");
  await navigate(page, "Topics");
  const demoted = page.getByRole("row").filter({
    has: page.getByRole("button", { name: "/fixture_qos", exact: true }),
  });
  await expect(demoted).toContainText("On demand · budget");
  await checkAccessibility(page);
});

test("shows discovery guidance during an unavailable source", async ({
  page,
}) => {
  await page.route("**/api/v1/graph*", (route) =>
    route.fulfill({
      status: 503,
      json: { detail: "No graph snapshot is available" },
    }),
  );
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "No ROS graph found" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Discovery checklist" }).click();
  await expect(page.getByText("ROS_DOMAIN_ID", { exact: true })).toBeVisible();
  await checkAccessibility(page);
});

test("indexes a recorded bag, plots a field and exports an offline report", async ({
  page,
  context,
  baseURL,
}) => {
  const remote = [];
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === baseURL) return route.continue();
    remote.push(route.request().url());
    return route.abort();
  });
  await page.goto("/");
  await navigate(page, "Bags");
  await page
    .getByLabel("Path within the configured bag root")
    .fill("sample.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "sample.mcap" }),
  ).toBeVisible();
  await expect(
    page.getByRole("table", { name: "Recorded topics" }),
  ).toBeVisible();
  await page
    .getByLabel("Numeric field", { exact: true })
    .fill("/reading:reading");
  await page.getByRole("button", { name: "Plot field" }).click();
  await expect(
    page.getByRole("img", { name: /Numeric field series with/ }),
  ).toBeVisible();
  await checkAccessibility(page);
  const file = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export offline HTML" }).click();
  const download = await file;
  expect(download.suggestedFilename()).toBe("roslens-bag-report.html");
  const { readFile } = await import("node:fs/promises");
  const path = await download.path();
  const report = await context.newPage();
  await report.setContent(await readFile(path, "utf8"));
  await expect(report.getByRole("heading", { level: 1 })).toBeVisible();
  const format = page.getByLabel("Report format");
  await format.selectOption("markdown");
  const markdownFile = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export offline Markdown" }).click();
  const markdown = await markdownFile;
  expect(markdown.suggestedFilename()).toBe("roslens-bag-report.md");
  expect(await readFile(await markdown.path(), "utf8")).toMatch(
    /^# RosLens bag incident report/,
  );

  if (process.env.ROSLENS_REPORT_PDF === "1") {
    await format.selectOption("pdf");
    const pdfFile = page.waitForEvent("download");
    await page.getByRole("button", { name: "Export offline PDF" }).click();
    const pdf = await pdfFile;
    expect(pdf.suggestedFilename()).toBe("roslens-bag-report.pdf");
    const content = await readFile(await pdf.path());
    expect(content.subarray(0, 5).toString()).toBe("%PDF-");
    expect(content.subarray(-1024).toString().trimEnd()).toMatch(/%%EOF$/);
  }
  expect(remote).toEqual([]);
});

test("jumps from a finding to its exact recording interval", async ({
  page,
}) => {
  await page.goto("/");
  await navigate(page, "Bags");
  await page
    .getByLabel("Path within the configured bag root")
    .fill("timestamp_offsets.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "timestamp_offsets.mcap" }),
  ).toBeVisible();
  const topic = page.getByLabel("Timeline topic");
  await topic.selectOption("/sparse");
  await page.getByRole("button", { name: "Analyze findings" }).click();
  const source = page.getByRole("button", {
    name: "Show on timeline for /alternating · BAG-003",
  });
  await expect(source).toBeVisible();
  const request = page.waitForRequest((item) => {
    const url = new URL(item.url());
    return (
      url.pathname.endsWith("/timeline") &&
      url.searchParams.get("start_ns") === "1700000001000000037" &&
      url.searchParams.get("end_ns") === "1700000006000000038"
    );
  });
  await source.click();
  expect(new URL((await request).url()).searchParams.get("topic")).toBe(
    "/alternating",
  );
  await expect(topic).toHaveValue("/alternating");
  await expect(
    page.getByRole("heading", { name: "Recording timeline" }),
  ).toBeFocused();
  await expect(
    page.getByText("Filtered to the finding evidence"),
  ).toBeVisible();
  await expect(page.locator(".bag-timeline-markers span")).toHaveCount(1);
  await page.getByRole("button", { name: "Show full timeline" }).click();
  await expect(page.getByText("Filtered to the finding evidence")).toHaveCount(
    0,
  );
  await checkAccessibility(page);
});

test("marks recorded log errors on any topic and opens their exact log time", async ({
  page,
  context,
  baseURL,
}) => {
  const external = [];
  await context.route("**/*", (route) => {
    const url = route.request().url();
    if (new URL(url).origin === baseURL) return route.continue();
    external.push(url);
    return route.abort();
  });
  await page.goto("/");
  await navigate(page, "Bags");
  await page
    .getByLabel("Path within the configured bag root")
    .fill("rosout.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "rosout.mcap" }),
  ).toBeVisible();
  const topic = page.getByLabel("Timeline topic");
  await expect(topic).toHaveValue("/heartbeat");
  const markerTrack = page.locator(".bag-log-error-markers span");
  await expect(markerTrack).toHaveCount(2);
  await page.getByText("Recorded log errors (3)", { exact: true }).click();
  const errors = page.getByRole("list", { name: "Recorded /rosout errors" });
  await expect(errors.getByText("Lost motor feedback <drive>")).toBeVisible();
  await expect(errors.locator("drive")).toHaveCount(0);
  await expect(errors.getByRole("listitem")).toHaveCount(3);
  await expect(errors.getByText("Controller is late")).toHaveCount(0);
  await expect(errors.getByText("Unrelated stream")).toHaveCount(0);
  const focusedTimeline = page.waitForRequest((request) => {
    const url = new URL(request.url());
    return (
      url.pathname.endsWith("/timeline") &&
      url.searchParams.get("topic") === "/rosout"
    );
  });
  const button = errors.getByRole("button", {
    name: "Fatal · 2.000000038 s · drive.controller",
  });
  await button.focus();
  await page.keyboard.press("Enter");
  const parameters = new URL((await focusedTimeline).url()).searchParams;
  expect(parameters.get("start_ns")).toBe("1700000002000000038");
  expect(parameters.get("end_ns")).toBe("1700000002000000039");
  await expect(topic).toHaveValue("/rosout");
  await expect(
    page.getByRole("heading", { name: "Recording timeline" }),
  ).toBeFocused();
  await expect(markerTrack).toHaveCount(1);
  await expect(
    page.getByText("Recorded log errors (1)", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Show full timeline" }).click();
  await expect(markerTrack).toHaveCount(2);
  await checkAccessibility(page);

  const file = page.waitForEvent("download");
  await page.getByRole("button", { name: "Export offline HTML" }).click();
  const download = await file;
  const { readFile } = await import("node:fs/promises");
  const report = await context.newPage();
  await report.setContent(await readFile(await download.path(), "utf8"));
  await expect(
    report.getByRole("img", {
      name: "Timeline of recorded findings and log errors",
    }),
  ).toBeVisible();
  await expect(
    report
      .getByRole("listitem")
      .filter({ hasText: "FATAL on /rosout · 1700000002000000038 ns" }),
  ).toHaveCount(1);
  await expect(report.getByText("drive.controller")).toHaveCount(0);
  expect(external).toEqual([]);
});

test("checks an explicitly selected numeric field for stuck readings", async ({
  page,
}) => {
  await page.goto("/");
  await navigate(page, "Bags");
  await page
    .getByLabel("Path within the configured bag root")
    .fill("flatline_fault.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "flatline_fault.mcap" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Analyze findings" }).click();
  await expect(
    page.getByText("No findings from the implemented bag rules."),
  ).toBeVisible();
  await page.getByLabel("Fields expected to vary").fill("/sequence:data");
  await page.getByRole("button", { name: "Analyze findings" }).click();
  await expect(page.getByRole("list", { name: "Bag findings" })).toContainText(
    "BAG-004 The field /sequence:data stayed at 1152921504606846980 for 7 consecutive recorded samples.",
  );
});

test("previews source changes and reports pipeline timings from exact timestamps", async ({
  page,
}) => {
  await page.goto("/");
  await navigate(page, "Workspace");
  await expect(
    page.getByRole("table", { name: "Workspace packages" }),
  ).toBeVisible();
  await page.getByText("Launch files", { exact: true }).click();
  const launch = page.getByRole("table", { name: "Launch node declarations" });
  const xml = launch.getByRole("row").filter({ hasText: "talker.launch.xml" });
  await expect(xml).toContainText("/lab/stream");
  await expect(xml).toContainText("chatter → telemetry");
  await expect(xml).toContainText("use_sim_time true");
  await expect(xml).toContainText("launch_xml/launch/talker.launch.xml:2:3");
  const yaml = launch
    .getByRole("row")
    .filter({ hasText: "talker.launch.yaml" });
  await expect(yaml).toContainText("launch_yaml/launch/talker.launch.yaml:2:5");
  await checkAccessibility(page);
  await page.getByRole("button", { name: "Check source diagnostics" }).click();
  const diagnostics = page.getByRole("table", { name: "Source diagnostics" });
  await expect(
    diagnostics.getByRole("row").filter({ hasText: "DEP-010" }),
  ).toContainText("parameter_launch_fixture/config/stale_scope.yaml:1:1");
  const dependency = diagnostics.getByRole("row").filter({
    hasText: "broken_interfaces/CMakeLists.txt:4:1",
  });
  const openFix = dependency.getByRole("button", { name: "Preview fix" });
  await openFix.click();
  const patch = page.getByRole("region", { name: "Manifest fix preview" });
  await expect(patch.getByRole("heading")).toBeFocused();
  await expect(patch.getByLabel("Manifest diff")).toContainText(
    "<build_depend>healthy_interfaces</build_depend>",
  );
  await expect(patch.getByText(/Review digest/)).toContainText(/[a-f0-9]{64}/);
  await checkAccessibility(page);
  await patch.getByRole("button", { name: "Close fix preview" }).click();
  await expect(patch).toHaveCount(0);
  await expect(openFix).toBeFocused();
  await page
    .getByRole("button", { name: "Compare with observed graph" })
    .click();
  await expect(
    page.getByRole("heading", { name: "Static-to-runtime comparison" }),
  ).toBeVisible();
  const matched = page.getByRole("table", { name: "Matched nodes" });
  const publisher = matched
    .getByRole("row")
    .filter({ hasText: "/fixture_qos_publisher" });
  await expect(publisher).toContainText("Exact name · 100%");
  const location = publisher.getByRole("button", {
    name: "QOS-001/fault.cpp:11:25",
  });
  await location.click();
  const source = page.getByRole("region", { name: "Source preview" });
  await expect(source.getByRole("heading")).toBeFocused();
  await expect(source.locator("mark")).toContainText(
    'Node>("fixture_qos_publisher")',
  );
  await checkAccessibility(page);
  await source.getByRole("button", { name: "Close source preview" }).click();
  await expect(source).toHaveCount(0);
  await expect(location).toBeFocused();
  await page.getByLabel("Package name").fill("preview_fixture");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByText(/Scaffold diff/)).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Workspace conventions" }),
  ).toBeVisible();
  await expect(page.getByText("clang-format", { exact: true })).toBeVisible();
  await page.getByLabel("Scaffold template").selectOption("service_client");
  await expect(page.getByLabel("Scaffold language")).toHaveValue("auto");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "async_send_request",
  );
  await page.getByLabel("Scaffold language").selectOption("cpp");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  const service = page.getByLabel("Scaffold diff");
  await expect(service).toContainText("src/preview_fixture.cpp");
  await expect(service).toContainText("async_send_request");
  await expect(service).toContainText("std_srvs/srv/trigger.hpp");
  await page.getByLabel("Scaffold template").selectOption("action_client");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  const action = page.getByLabel("Scaffold diff");
  await expect(action).toContainText("example_interfaces/action/fibonacci.hpp");
  await expect(action).toContainText("async_send_goal");
  await expect(action).toContainText("async_get_result");
  await page.getByLabel("Scaffold template").selectOption("interfaces_pkg");
  await expect(page.getByLabel("Scaffold language")).toHaveCount(0);
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  const interfaces = page.getByLabel("Scaffold diff");
  await expect(interfaces).toContainText("rosidl_generate_interfaces");
  await expect(interfaces).toContainText("CollectStatus.action");
  await page.getByLabel("Scaffold template").selectOption("launch_test");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "test/test_preview_fixture_launch.py",
  );
  await page.getByLabel("Scaffold template").selectOption("github_ci");
  await page.getByLabel("ROS distribution").selectOption("humble");
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "workflow_dispatch",
  );
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "humble-ros-base@sha256:",
  );
  await page.getByLabel("Scaffold input").selectOption("prompt");
  const prompt = page.getByLabel("Scaffold prompt");
  await prompt.fill(
    "Create a Python node called prompt_probe in /lab with a 250 ms heartbeat period.",
  );
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "/lab/prompt_probe",
  );
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "period_ms: 250",
  );
  await prompt.fill(
    "Create a Python node called wrong_probe with arbitrary custom logic.",
  );
  await page.getByRole("button", { name: "Preview scaffold" }).click();
  await expect(page.getByRole("alert")).toContainText(
    "Could not render this prompt",
  );
  await expect(page.getByLabel("Scaffold diff")).toHaveCount(0);
  await checkAccessibility(page);
  await navigate(page, "Migrate");
  await page.getByRole("button", { name: "Plan migration" }).click();
  await expect(
    page.getByRole("heading", { name: /catalogue findings/ }),
  ).toBeVisible();
  await expect(
    page.getByRole("link", { name: "Release documentation" }).first(),
  ).toBeVisible();
  await navigate(page, "Pipelines");
  await page
    .getByLabel("Pipeline capture")
    .fill(
      `{"spec":{"name":"Synthetic fixture path","stages":["start","end"],"budget_ms":1},"events":[{"correlation_id":"first","stage":"start","timestamp_ns":1700000000000000001,"clock_domain":"fixture"},{"correlation_id":"first","stage":"end","timestamp_ns":1700000000002000001,"clock_domain":"fixture"}]}`,
    );
  await page.getByRole("button", { name: "Analyze capture" }).click();
  await expect(
    page.getByRole("table", { name: "Pipeline waterfall" }),
  ).toBeVisible();
  await expect(page.getByText("2 ms", { exact: true }).first()).toBeVisible();
  const finding = page.getByRole("region", { name: "Pipeline budget finding" });
  await expect(
    finding.getByRole("heading", { name: /PERF-005/ }),
  ).toBeVisible();
  await expect(finding).toContainText("1 trace over budget");
  await expect(finding).toContainText("2000000 ns");
  await checkAccessibility(page);
});

test("shows the local scaffold build and ten-second launch evidence", async ({
  page,
}) => {
  const distro = process.env.ROSLENS_DASHBOARD_GENERATION_DISTRO;
  test.skip(!distro, "Requires an installed local ROS verification image");
  test.setTimeout(175_000);
  await page.goto("/");
  await navigate(page, "Workspace");
  await page.getByLabel("Scaffold input").selectOption("prompt");
  await page
    .getByLabel("Scaffold prompt")
    .fill(
      "Create a Python node called browser_verified under /lab with a 200 ms heartbeat period.",
    );
  await page
    .getByRole("button", { name: `Build and verify in ${distro}` })
    .click();
  await expect(
    page.getByText("Scaffold verified", { exact: true }),
  ).toBeVisible({ timeout: 165_000 });
  await page.getByText("Scaffold verified", { exact: true }).click();
  await expect(
    page.getByText("Passed · lint, build, test, smoke, doctor"),
  ).toBeVisible();
  await expect(
    page.getByText(/Observed \/lab\/browser_verified for 10 seconds/),
  ).toBeVisible();
  await expect(page.getByLabel("Scaffold diff")).toContainText(
    "browser_verified",
  );
  await checkAccessibility(page);
});

test("first-run setup and opt-in diagnostic counts stay in the browser", async ({
  page,
}) => {
  const remote = [];
  page.on("request", (request) => {
    if (!request.url().startsWith("http://127.0.0.1:"))
      remote.push(request.url());
  });
  await page.route("**/api/v1/graph**", (route) =>
    route.fulfill({ status: 503, json: { detail: "No graph" } }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "First-run setup" }).click();
  const setup = page.getByRole("dialog", { name: "First-run setup" });
  await setup.getByLabel("Saved recording").check();
  await setup.getByRole("button", { name: "Continue" }).click();
  await expect(
    setup.getByText("lens server --bag-root /path/to/recordings --open"),
  ).toBeVisible();
  await setup.getByRole("button", { name: "Continue" }).click();
  const usage = setup.getByLabel("Count source checks and Doctor runs");
  const crashes = setup.getByLabel(
    "Count browser errors and unhandled rejections",
  );
  await expect(usage).not.toBeChecked();
  await expect(crashes).not.toBeChecked();
  await page.evaluate(() => {
    window.dispatchEvent(
      new ErrorEvent("error", { message: "fixture-private-value" }),
    );
  });
  await expect(
    setup.getByText("Browser errors 0", { exact: false }),
  ).toBeVisible();
  await usage.check();
  await crashes.check();
  await checkAccessibility(page);
  await setup.getByRole("button", { name: "Finish setup" }).click();
  await expect(setup).not.toBeVisible();
  await expect(
    page.getByRole("button", { name: "First-run setup" }),
  ).toHaveCount(0);
  await page.getByRole("button", { name: "Check source" }).click();
  await page.evaluate(() => {
    window.dispatchEvent(
      new ErrorEvent("error", { message: "fixture-private-value" }),
    );
  });
  await page.reload();
  await navigate(page, "Settings");
  await expect(
    page.getByText("Source checks 1", { exact: false }),
  ).toBeVisible();
  await expect(
    page.getByText("Browser errors 1", { exact: false }),
  ).toBeVisible();
  expect(await page.evaluate(() => JSON.stringify(localStorage))).not.toContain(
    "fixture-private-value",
  );
  await page.getByRole("button", { name: "Clear local counts" }).click();
  await expect(page.getByText("Local counts cleared.")).toBeVisible();
  await expect(
    page.getByText("Browser errors 0", { exact: false }),
  ).toBeVisible();
  expect(remote).toEqual([]);
});

test("local investigation previews the plan and ranks only observed evidence", async ({
  page,
}) => {
  await page.goto("/");
  await page.getByRole("button", { name: "Copilot", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog
    .getByLabel("Ask about the observed graph")
    .fill("Why QOS-001 on /fixture_qos?");
  await dialog.getByLabel("Investigate", { exact: true }).check();
  await expect(
    dialog.getByRole("heading", { name: "Investigation plan" }),
  ).toBeVisible();
  await expect(dialog.getByText(/up to 12 read-only tool calls/)).toBeVisible();
  const posted = page.waitForRequest("**/api/v1/ai/answer");
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  expect((await posted).postDataJSON()).toMatchObject({
    mode: "investigate",
    local_only: true,
  });
  await expect(
    dialog.getByRole("heading", { name: "Ranked causes" }),
  ).toBeVisible();
  await expect(
    dialog.getByRole("heading", { name: /^1\. QOS-001/ }),
  ).toBeVisible();
  await expect(
    dialog.getByRole("list", { name: "Read results" }),
  ).toContainText("Read evidence");
  await expect(dialog.getByText(/Local analysis · \d+ of 12/)).toBeVisible();
  await checkAccessibility(page);
  await dialog
    .getByLabel("Ask about the observed graph")
    .fill("Why /absent_robot?");
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  await expect(dialog.getByText(/do not establish a cause/)).toBeVisible();
  await expect(
    dialog.getByRole("heading", { name: "Ranked causes" }),
  ).toHaveCount(0);
});

test("stopping a reviewed investigation aborts its request and discards late results", async ({
  page,
}) => {
  await page.route("**/api/v1/ai/meter", (route) =>
    route.fulfill({
      json: {
        session_reserved_microusd: 0,
        session_cap_microusd: 500,
        daily_usage_microusd: 0,
        daily_cap_microusd: 500,
      },
    }),
  );
  let release;
  const hold = new Promise((resolve) => {
    release = resolve;
  });
  await page.route("**/api/v1/ai/answer", async (route) => {
    await hold;
    await route
      .fulfill({ json: { answer: "Late answer", unknowns: [] } })
      .catch(() => {});
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Copilot", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Ask about the observed graph").fill("Why QOS-001?");
  await dialog.getByLabel("Investigate", { exact: true }).check();
  await dialog.getByLabel("Use Anthropic with terminal review").check();
  const posted = page.waitForRequest("**/api/v1/ai/answer");
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  expect((await posted).postDataJSON()).toMatchObject({
    mode: "investigate",
    local_only: false,
    workspace_notes: false,
  });
  await dialog.getByRole("button", { name: "Stop investigation" }).click();
  await expect(dialog.getByText(/Investigation stopped/)).toBeVisible();
  await expect(
    dialog.getByRole("button", { name: "Start investigation" }),
  ).toBeEnabled();
  release();
  await expect(dialog.getByText("Late answer")).toHaveCount(0);
});

test("investigation displays health and guide reads separately from evidence", async ({
  page,
}) => {
  await page.route("**/api/v1/ai/answer", (route) =>
    route.fulfill({
      json: {
        answer: "No observed cause",
        mode: "provider",
        tool_trace: [
          { name: "get_health", evidence_ids: ["ev_health"] },
          { name: "kb_search", error: "missing_guide" },
          { name: "get_topic_stats", error: "missing_topic" },
          { name: "get_tf_tree", error: "missing_frame" },
          { name: "get_tf_tree", evidence_ids: ["ev_tf_f1"] },
          { name: "get_qos_report", evidence_ids: ["ev_qos_f1"] },
          { name: "get_evidence", evidence_ids: ["fact-1"] },
        ],
      },
    }),
  );
  await page.goto("/");
  await page.getByRole("button", { name: "Copilot", exact: true }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("Ask about the observed graph").fill("Why QOS-001?");
  await dialog.getByLabel("Investigate", { exact: true }).check();
  await dialog.getByRole("button", { name: "Start investigation" }).click();
  const reads = dialog.getByRole("list", { name: "Read results" });
  await expect(reads).toContainText("Read health scores ev_health");
  await expect(reads).toContainText(
    "Search the local guide · No matching guide",
  );
  await expect(reads).toContainText(
    "Read topic statistics · No unique topic with matching data",
  );
  await expect(reads).toContainText(
    "Inspect transform links · No matching transform data",
  );
  await expect(reads).toContainText("Inspect transform links ev_tf_f1");
  await expect(reads).toContainText("Compare endpoint policies ev_qos_f1");
  await expect(reads).toContainText("Read evidence fact-1");
  await expect(dialog.getByText("No observed cause")).toBeVisible();
});
