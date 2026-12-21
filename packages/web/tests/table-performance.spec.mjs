import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const total = 10_000;
const topicName = (index) => `/sensor_${String(index).padStart(5, "0")}`;

test("scrolls and navigates 10000 virtualized topic rows offline", async ({
  page,
  context,
  baseURL,
}) => {
  const recorded = JSON.parse(
    await readFile(
      new URL(
        "../../../fixtures/snapshots/jazzy-fastrtps-healthy.json",
        import.meta.url,
      ),
      "utf8",
    ),
  );
  const topics = Array.from({ length: total }, (_, index) => ({
    name: topicName(index),
    types: ["std_msgs/msg/Float64"],
  }));
  const graph = { ...recorded, topics, ts: new Date().toISOString() };
  const external = [];
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== baseURL) {
      external.push(url.origin);
      return route.abort();
    }
    if (url.pathname === "/api/v1/graph") return route.fulfill({ json: graph });
    return route.continue();
  });

  await page.goto("/", { waitUntil: "commit" });
  await expect(
    page.getByRole("heading", { name: "Overview", exact: true }),
  ).toBeVisible();
  await expect(page.getByText("10,000", { exact: true }).first()).toBeVisible();
  const overviewReadyMs = await page.evaluate(() => performance.now());
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Topics", exact: true })
    .click();
  const table = page.getByRole("table", { name: "Observed topics" });
  await expect(table).toHaveAttribute("aria-rowcount", String(total + 1));
  const first = table.getByRole("button", { name: topicName(0), exact: true });
  await expect(first).toBeVisible();

  const result = await table.evaluate(
    (element) =>
      new Promise((resolve) => {
        const scroll = element.closest(".table-scroll");
        if (!scroll)
          throw new Error("Topic table is missing its scroll container");
        const readings = [];
        const frames = 120;
        const rowsPerFrame = 10;
        const rowHeight = 46;
        let maxRows = 0;
        let framesWithoutRequestedRow = 0;
        let previous = null;
        function frame(now) {
          if (previous !== null) readings.push(now - previous);
          previous = now;
          const requestedRow = readings.length * rowsPerFrame;
          if (!element.querySelector(`[data-row-index="${requestedRow}"]`)) {
            framesWithoutRequestedRow += 1;
          }
          maxRows = Math.max(
            maxRows,
            element.querySelectorAll(".data-row").length,
          );
          if (readings.length < frames) {
            scroll.scrollTop = (requestedRow + rowsPerFrame) * rowHeight;
            requestAnimationFrame(frame);
            return;
          }
          const elapsed = readings.reduce((sum, reading) => sum + reading, 0);
          const sorted = [...readings].sort((a, b) => a - b);
          resolve({
            frames,
            elapsedMs: elapsed,
            meanFps: (1000 * frames) / elapsed,
            frameP95Ms: sorted[Math.ceil(frames * 0.95) - 1],
            slowFrames: readings.filter((reading) => reading > 25).length,
            maxRows,
            framesWithoutRequestedRow,
          });
        }
        requestAnimationFrame(frame);
      }),
  );
  expect(result.maxRows).toBeLessThan(40);
  const measurement = { overviewReadyMs, ...result };
  console.log("10000-topic scroll measurement", JSON.stringify(measurement));
  await test.info().attach("table-scroll.json", {
    body: JSON.stringify(measurement, null, 2),
    contentType: "application/json",
  });

  await table.evaluate((element) => {
    element.closest(".table-scroll").scrollTop = 0;
  });
  await first.focus();
  await page.keyboard.press("End");
  const last = table.getByRole("button", {
    name: topicName(total - 1),
    exact: true,
  });
  await expect(last).toBeFocused();
  await page.keyboard.press("ArrowUp");
  await expect(
    table.getByRole("button", { name: topicName(total - 2), exact: true }),
  ).toBeFocused();
  await page.keyboard.press("Home");
  await expect(first).toBeFocused();

  await page
    .getByRole("searchbox", { name: "Filter topics" })
    .fill(topicName(total - 1));
  await expect(table).toHaveAttribute("aria-rowcount", "2");
  await expect(last).toBeVisible();
  expect(external).toEqual([]);
  expect(result.framesWithoutRequestedRow).toBe(0);
  if (process.env.ROSLENS_TABLE_BUDGET === "1") {
    // Chromium exposes animation timestamps in 0.1 ms increments in this fixture.
    expect(Math.round(result.elapsedMs * 10)).toBeLessThanOrEqual(
      (10_000 * result.frames) / 60,
    );
  }
});
