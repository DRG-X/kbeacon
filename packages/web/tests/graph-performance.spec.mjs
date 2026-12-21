import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const graphItems = ".flow-label";
const activeGraph = '.graph-canvas[aria-hidden="false"]';
const graphViewport = `${activeGraph} .react-flow__viewport`;
const graphPane = `${activeGraph} .react-flow__pane`;
const budgetMs = 100;

async function makeGraph() {
  const recorded = JSON.parse(
    await readFile(
      new URL(
        "../../../fixtures/snapshots/jazzy-fastrtps-healthy.json",
        import.meta.url,
      ),
      "utf8",
    ),
  );
  const nodes = [];
  const topics = [];
  const type = "std_msgs/msg/Float64";
  for (let group = 0; group < 10; group++) {
    const namespace = `/robot_${group}`;
    const streams = ["sensor", "estimate", "command"].map(
      (stage) => `${namespace}/${stage}`,
    );
    for (const topic of streams) {
      topics.push({
        name: topic,
        types: [type],
        stats: {
          topic,
          window_s: 10,
          hz_avg: 20,
          hz_min: 20,
          hz_max: 20,
          jitter_cv: 0,
          bw_bytes_s: 400,
          msg_count: 200,
          last_msg_age_ms: 20,
          monitor_mode: "rate_only",
        },
      });
    }
    for (let stage = 0; stage < streams.length; stage++) {
      for (let worker = 0; worker < 10; worker++) {
        const name = `stage_${stage}_worker_${worker}`;
        const fqn = `${namespace}/${name}`;
        function endpoint(kind, topic) {
          return {
            node_fqn: fqn,
            topic,
            type,
            kind,
            gid: `${fqn}:${kind}`,
            qos: { reliability: "reliable" },
          };
        }
        const endpoints = [endpoint("pub", streams[stage])];
        if (stage > 0) endpoints.push(endpoint("sub", streams[stage - 1]));
        nodes.push({ fqn, name, namespace, endpoints });
      }
    }
  }
  return { ...recorded, nodes, topics, ts: new Date().toISOString() };
}

async function measure(page, input, eventName, target, expected, interact) {
  await input.evaluate(
    (inputElement, { eventName, target, expected }) => {
      const before = document.querySelector(target)?.getAttribute("style");
      window.roslensGraphMeasurement = new Promise((resolve, reject) => {
        const deadline = setTimeout(
          () => reject(new Error(`Graph did not update ${target}`)),
          5000,
        );
        inputElement.addEventListener(
          eventName,
          (event) => {
            function observeFrame() {
              const element = document.querySelector(target);
              const matches =
                expected === "style changed"
                  ? element && element.getAttribute("style") !== before
                  : element?.textContent.includes(expected);
              if (matches) {
                // Wait through one frame where the changed state can paint.
                requestAnimationFrame(() => {
                  clearTimeout(deadline);
                  resolve(performance.now() - event.timeStamp);
                });
              } else {
                requestAnimationFrame(observeFrame);
              }
            }
            requestAnimationFrame(observeFrame);
          },
          { capture: true, once: true },
        );
      });
    },
    { eventName, target, expected },
  );
  await interact();
  return page.evaluate(() => window.roslensGraphMeasurement);
}

test("updates the graph from browser input with 300 synthetic ROS nodes", async ({
  page,
  context,
  baseURL,
}) => {
  test.setTimeout(60_000);
  const graph = await makeGraph();
  const errors = [];
  const external = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== baseURL) {
      external.push(url.origin);
      return route.abort();
    }
    if (url.pathname === "/api/v1/graph") return route.fulfill({ json: graph });
    if (url.pathname === "/api/v1/findings") return route.fulfill({ json: [] });
    return route.continue();
  });
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Graph", exact: true })
    .click();
  await expect(page.locator(graphItems)).toHaveText("330 graph items");
  await expect(page.locator(graphViewport)).toBeVisible();
  const filter = page.getByRole("searchbox", {
    name: "Filter nodes and topics",
  });
  const namespace = page.getByRole("combobox", {
    name: "Namespace",
    exact: true,
  });
  const overlay = page.getByRole("combobox", { name: "Overlay", exact: true });
  const zoomIn = page.locator(`${activeGraph} .react-flow__controls-zoomin`);
  const nodeName = "/robot_2/stage_2_worker_1";
  const foundNode = page.getByRole("group", { name: `node ${nodeName}` });
  const data = {};
  let firstInteractions;

  const repetitions = process.env.ROSLENS_GRAPH_BUDGET === "1" ? 5 : 1;
  for (let run = 0; run <= repetitions; run++) {
    const readings = {};
    readings.rateOverlay = await measure(
      page,
      overlay,
      "change",
      `${activeGraph} .react-flow__edge-text`,
      "20 Hz",
      () => overlay.selectOption("rate"),
    );
    readings.search = await measure(
      page,
      filter,
      "input",
      graphItems,
      "3 graph items",
      () => filter.fill(nodeName),
    );
    await expect(foundNode).toBeInViewport();
    readings.inspect = await measure(
      page,
      foundNode,
      "click",
      ".inspector h2",
      nodeName,
      () => foundNode.click(),
    );
    await page.getByRole("button", { name: "Close inspector" }).click();
    readings.clearSearch = await measure(
      page,
      filter,
      "input",
      graphItems,
      "330 graph items",
      () => filter.clear(),
    );
    readings.namespace = await measure(
      page,
      namespace,
      "change",
      graphItems,
      "33 graph items",
      () => namespace.selectOption("/robot_2"),
    );
    readings.clearNamespace = await measure(
      page,
      namespace,
      "change",
      graphItems,
      "330 graph items",
      () => namespace.selectOption(""),
    );
    readings.zoom = await measure(
      page,
      zoomIn,
      "click",
      graphViewport,
      "style changed",
      () => zoomIn.click(),
    );
    await overlay.selectOption("none");
    await page.locator(`${activeGraph} .react-flow__controls-fitview`).click();
    await expect(page.locator(graphPane)).toBeVisible();
    if (run === 0) {
      firstInteractions = Object.fromEntries(
        Object.entries(readings).map(([name, ms]) => [
          name,
          Math.round(ms * 10) / 10,
        ]),
      );
    } else {
      for (const [name, ms] of Object.entries(readings)) {
        (data[name] ??= []).push(Math.round(ms * 10) / 10);
      }
    }
  }

  await test.info().attach("graph-interaction-ms.json", {
    body: JSON.stringify({ first: firstInteractions, repeated: data }, null, 2),
    contentType: "application/json",
  });
  console.log(
    "300-node graph first interactions (ms)",
    JSON.stringify(firstInteractions),
  );
  console.log("300-node graph interaction samples (ms)", JSON.stringify(data));
  if (process.env.ROSLENS_GRAPH_BUDGET === "1") {
    for (const [name, value] of Object.entries(firstInteractions)) {
      expect
        .soft(value, `first ${name} exceeded ${budgetMs}ms`)
        .toBeLessThanOrEqual(budgetMs);
    }
    for (const [name, values] of Object.entries(data)) {
      expect
        .soft(Math.max(...values), `${name} exceeded ${budgetMs}ms`)
        .toBeLessThanOrEqual(budgetMs);
    }
  }
  await namespace.selectOption("/robot_2");
  await expect(page.locator(graphItems)).toHaveText("33 graph items");
  await expect(page.getByRole("button", { name: /^zoom in$/i })).toHaveCount(1);
  await expect(
    page.getByRole("group", { name: /^node \/robot_0\// }),
  ).toHaveCount(0);
  expect(external).toEqual([]);
  expect(errors).toEqual([]);
});
