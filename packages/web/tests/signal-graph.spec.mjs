import { expect, test } from "@playwright/test";

async function open(page, screen) {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: screen, exact: true })
    .click();
}

async function checkPanel(page, selector) {
  if (!process.env.ROSLENS_AXE_PATH) return;
  await page.addScriptTag({ path: process.env.ROSLENS_AXE_PATH });
  expect(
    await page.evaluate(
      async (selector) =>
        (await window.axe.run(selector)).violations.map(({ id, nodes }) => ({
          id,
          targets: nodes.map((node) => node.target),
        })),
      selector,
    ),
  ).toEqual([]);
}

test("QoS edges target only affected endpoints, and exact topic focus resets", async ({
  page,
}) => {
  await page.route("**/api/v1/graph*", async (route) => {
    const response = await route.fetch();
    const graph = await response.json();
    const original = graph.nodes.find(
      (node) => node.fqn === "/fixture_qos_publisher",
    );
    const extra = structuredClone(original);
    extra.fqn = extra.name = "/auxiliary";
    for (const endpoint of extra.endpoints) {
      endpoint.node_fqn = extra.fqn;
      endpoint.gid = "aux-" + endpoint.gid;
      endpoint.qos.reliability = "reliable";
    }
    graph.nodes.push(extra);
    await route.fulfill({ response, json: graph });
  });
  await open(page, "Graph");
  const active = page.locator('.graph-canvas[aria-hidden="false"]');
  await expect(active.locator(".react-flow__minimap")).toBeVisible();
  await expect(active.locator(".traffic-problem")).toHaveCount(2);
  await expect(active.locator(".traffic-idle")).toHaveCount(1);
  await checkPanel(page, ".graph-panel");
  await page.getByLabel("Hide infrastructure").uncheck();
  const focus = page.getByRole("combobox", { name: "Focus topic" });
  await focus.selectOption("/fixture_qos");
  await expect(active.locator(".graph-vertex")).toHaveCount(4);
  await expect(active.getByText("/rosout", { exact: true })).toHaveCount(0);
  await page.getByRole("button", { name: "Clear topic focus" }).click();
  await expect(active.getByText("/rosout", { exact: true })).toBeVisible();
  await page.getByLabel("Group namespaces").check();
  await expect(
    active.getByRole("group", { name: "namespace /", exact: true }),
  ).toBeVisible();
  await active
    .getByRole("group", { name: "namespace /", exact: true })
    .press("Enter");
  await expect(
    page.getByRole("combobox", { name: "Namespace", exact: true }),
  ).toHaveValue("/");
});

test("TF tree collapses subtrees and keeps lookup scoped to the selected time", async ({
  page,
}) => {
  let polls = 0;
  const initial = "2026-11-28T08:51:29.000Z";
  await page.route("**/api/v1/graph*", async (route) => {
    const response = await route.fetch();
    const graph = await response.json();
    graph.ts = new Date(Date.parse(initial) + 1000 * polls++).toISOString();
    graph.tf = {
      frames: [
        {
          id: "base",
          parent: "odom",
          is_static: false,
          rate_hz: 20,
          age_ms: 30,
        },
        { id: "laser", parent: "base", is_static: true },
        { id: "map", parent: "map", is_static: false },
      ],
    };
    await route.fulfill({ response, json: graph });
  });
  await page.route("**/api/v1/tf/lookup*", (route) =>
    route.fulfill({ json: { status: "ok", path: ["odom", "base", "laser"] } }),
  );
  await open(page, "TF");
  const tree = page.getByRole("region", { name: "Transform tree" });
  await expect(
    tree.getByRole("button", { name: "laser", exact: true }),
  ).toBeVisible();
  await tree.getByRole("button", { name: "Collapse base" }).click();
  await expect(
    tree.getByRole("button", { name: "laser", exact: true }),
  ).toHaveCount(0);
  await tree.getByRole("button", { name: "Expand base" }).click();
  await expect(
    tree.getByRole("button", { name: "map", exact: true }),
  ).toHaveCount(1);
  await page.getByLabel("From frame").selectOption("odom");
  await page.getByLabel("To frame").selectOption("laser");
  await page.getByLabel("Time (optional)").fill("2026-11-28T08:51:29");
  const request = page.waitForRequest("**/api/v1/tf/lookup*");
  await page.getByRole("button", { name: "Find transform" }).click();
  const body = (await request).postDataJSON();
  expect(body.source_frame).toBe("odom");
  expect(body.target_frame).toBe("laser");
  expect(body.at).toBe(
    await page.evaluate(() => new Date("2026-11-28T08:51:29").toISOString()),
  );
  await expect(
    page.getByText("odom → base → laser", { exact: true }),
  ).toBeVisible();
  await expect(tree.locator("[data-on-path=true]")).toHaveCount(2);
  await checkPanel(page, ".frame-grid");
  const slider = page.getByRole("slider", { name: "Observed snapshot" });
  await expect(slider).toBeEnabled({ timeout: 10000 });
  await slider.press("Home");
  await expect(slider).toHaveAttribute("aria-valuetext", initial);
  await expect(tree.locator("[data-on-path=true]")).toHaveCount(0);
  await page.getByLabel("From frame").selectOption("odom");
  await page.getByLabel("To frame").selectOption("laser");
  const paused = page.waitForRequest("**/api/v1/tf/lookup*");
  await page.getByRole("button", { name: "Find transform" }).click();
  expect((await paused).postDataJSON().at).toBe(initial);
});
