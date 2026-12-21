import { expect, test } from "@playwright/test";

test("compares indexed recordings with lossless event alignment", async ({
  page,
  context,
  baseURL,
}) => {
  const remote = [];
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === baseURL) return route.continue();
    remote.push(url.origin);
    return route.abort();
  });
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Bags", exact: true })
    .click();
  const path = page.getByLabel("Path within the configured bag root");
  const index = page.getByRole("button", { name: "Index recording" });
  for (const recording of ["sample.mcap", "sqlite"]) {
    await path.fill(recording);
    await index.click();
    await expect(
      page.getByRole("heading", { name: recording, exact: true }),
    ).toBeVisible();
  }
  await page
    .getByLabel("Indexed recording")
    .selectOption({ label: "sample.mcap" });
  const comparison = page.getByRole("region", { name: "Compare recordings" });
  const compare = comparison.getByRole("button", {
    name: "Compare",
    exact: true,
  });
  await comparison
    .getByLabel("Numeric fields (optional)")
    .fill("/reading:reading");
  await compare.click();
  await expect(comparison.getByRole("status")).toHaveText(
    "sample.mcap → sqlite · Start alignment · 0 to 6000000001 ns",
  );
  const readings = comparison.getByRole("table", { name: "Topic comparison" });
  await expect(
    readings.getByRole("row").filter({ hasText: "/reading" }),
  ).toContainText("4 → 4 (0)");
  await expect(
    comparison.getByRole("table", { name: "Signal statistics" }),
  ).toContainText("4 samples · min -2");

  await comparison.getByLabel("Align recordings by").selectOption("event");
  await comparison
    .getByLabel("Baseline event timestamp (ns)")
    .fill("1700000000000000001");
  await comparison
    .getByLabel("Candidate event timestamp (ns)")
    .fill("1700000000000000002");
  const observed = page.waitForResponse(
    (response) => new URL(response.url()).pathname === "/api/v1/bags/compare",
  );
  await compare.click();
  const response = await observed;
  expect(response.ok()).toBe(true);
  expect((await response.json()).alignment).toEqual({
    mode: "event",
    baseline_anchor_ns: "1700000000000000001",
    candidate_anchor_ns: "1700000000000000002",
    start_ns: "-1",
    end_ns: "5999999999",
  });
  await expect(comparison.getByRole("status")).toContainText("Event alignment");
  const axe = process.env.ROSLENS_AXE_PATH;
  if (axe) {
    await page.addScriptTag({ path: axe });
    const violations = await page.evaluate(async () =>
      (await window.axe.run()).violations.map(({ id }) => id),
    );
    expect(violations).toEqual([]);
  }
  expect(remote).toEqual([]);
});
