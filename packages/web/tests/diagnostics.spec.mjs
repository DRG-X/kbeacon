import { expect, test } from "@playwright/test";

test("opens current ROS diagnostic hierarchies offline", async ({
  baseURL,
  context,
  page,
}, testInfo) => {
  const receivedAt = "2026-12-12T00:01:02Z";
  const details = '<img src="https://example.invalid/sensor">';
  const aggregateStatuses = [
    { name: "/Drive", level: "ok", message: "Drive summary" },
    {
      name: "/Drive/Motor",
      level: "error",
      message: "Motor calibration failed",
      values: [
        { key: "Voltage", value: "18.2 V" },
        { key: "Voltage", value: "18.3 V" },
        { key: "Sensor note", value: details },
      ],
    },
    { name: "/Drive/Temperature", level: "stale", message: "Reading expired" },
  ].map((status) => ({
    topic: "/diagnostics_agg",
    received_at: receivedAt,
    values: [],
    ...status,
  }));
  const rawStatus = {
    topic: "/diagnostics",
    name: "/Drive/Motor",
    level: "warning",
    message: "Source reports low voltage",
    received_at: receivedAt,
    values: [],
  };
  let statuses;
  const external = [];
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin !== baseURL) {
      external.push(url.origin);
      return route.abort();
    }
    if (url.pathname === "/api/v1/graph")
      return route.fulfill({
        json: {
          source_id: "diagnostic-fixture",
          ts: new Date().toISOString(),
          nodes: [],
          topics: [],
          ...(statuses && { diagnostics: statuses }),
        },
      });
    if (["/api/v1/findings", "/api/v1/logs"].includes(url.pathname))
      return route.fulfill({ json: [] });
    return route.continue();
  });
  await page.goto("/");
  const panel = page.getByRole("region", { name: "Diagnostics", exact: true });
  await expect(
    panel.getByText("No diagnostic statuses received."),
  ).toBeVisible();
  statuses = [...aggregateStatuses, rawStatus];
  const group = (name) =>
    panel.locator("details").filter({
      has: page.getByText(name, { exact: true }),
    });
  const aggregate = group("/diagnostics_agg");
  const raw = group("/diagnostics");
  const drive = aggregate.locator("summary").filter({ hasText: "Drive" });
  await expect(drive).toContainText("error");
  const motor = aggregate.locator("summary").filter({ hasText: "Motor" });
  await expect(motor).toHaveCount(0);
  await drive.focus();
  await page.keyboard.press("Enter");
  await expect(drive).toBeFocused();
  await expect(aggregate.getByText("Drive summary")).toBeVisible();
  await expect(
    aggregate.locator("summary", { hasText: "Temperature" }),
  ).toContainText("stale");
  await motor.focus();
  await page.keyboard.press("Space");
  await expect(aggregate.getByText("Motor calibration failed")).toBeVisible();
  await expect(aggregate.getByText("18.2 V")).toBeVisible();
  await expect(aggregate.getByText("18.3 V")).toBeVisible();
  await expect(aggregate.getByText(details, { exact: true })).toBeVisible();
  await expect(aggregate.locator("img")).toHaveCount(0);
  await expect(aggregate.locator(`time[datetime="${receivedAt}"]`)).toHaveCount(
    2,
  );
  await raw.locator("summary", { hasText: "Drive" }).click();
  await raw.locator("summary", { hasText: "Motor" }).click();
  await expect(raw.getByText("Source reports low voltage")).toBeVisible();
  await expect(raw.getByText("Motor calibration failed")).toHaveCount(0);

  statuses = statuses.map((status) =>
    status.message === "Motor calibration failed"
      ? { ...status, message: "Calibration recovered", level: "ok" }
      : status,
  );
  await expect(aggregate.getByText("Calibration recovered")).toBeVisible();
  await expect(drive).toContainText("stale");
  const axe = process.env.ROSLENS_AXE_PATH;
  if (axe) {
    await page.addScriptTag({ path: axe });
    expect(
      await page.evaluate(async () => (await window.axe.run()).violations),
    ).toEqual([]);
  }
  expect(external).toEqual([]);
  expect(errors).toEqual([]);
  await panel.screenshot({ path: testInfo.outputPath("diagnostics.png") });
});
