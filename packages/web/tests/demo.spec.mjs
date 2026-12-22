import { expect, test } from "@playwright/test";

test("follow the recorded QoS demo to its endpoint evidence and healthy control", async ({
  page,
}) => {
  const external = [];
  page.on("request", (request) => {
    if (new URL(request.url()).hostname !== "127.0.0.1")
      external.push(request.url());
  });
  await page.goto("/?demo=1");
  const tour = page.getByRole("region", { name: "Recorded demo tour" });
  await expect(tour).toContainText("1 of 3");
  await expect(page.getByLabel("ROS source")).toHaveValue("qos_001");
  await expect(page.getByText("Recorded demo", { exact: true })).toBeVisible();
  await tour.getByText("Trace the graph").click();
  await expect(tour).toContainText("2 of 3");
  await expect(page.getByRole("region", { name: "ROS graph" })).toBeVisible();
  await tour.getByText("Inspect evidence").click();
  await expect(tour).toContainText("3 of 3");
  await expect(
    page.getByRole("heading", { name: "Evidence", exact: true }),
  ).toBeVisible();
  await page.locator("details.evidence summary").first().click();
  await expect(page.locator("details.evidence[open] pre")).toContainText(
    "best_effort",
  );
  await tour.getByText("Compare healthy graph").click();
  await expect(tour).toHaveCount(0);
  await expect(page.getByLabel("ROS source")).toHaveValue("healthy");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  expect(external).toEqual([]);
});

test("tour is optional and only shown on request", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  const tour = page.getByRole("region", { name: "Recorded demo tour" });
  await expect(tour).toHaveCount(0);
  await page.goto("/?demo=1");
  await tour.getByText("End tour").click();
  await expect(tour).toHaveCount(0);
});

test("Signal evidence chain, keyboard dock and shortcut help", async ({
  page,
}) => {
  await page.goto("/?demo=1");
  await page.getByText("End tour").click();
  const chain = page.getByRole("region", { name: "Evidence chain" });
  await chain.getByText(/Observation/).click();
  await expect(page.getByLabel("Focus topic")).toHaveValue("/fixture_qos");
  await chain.getByText(/Remedy/).click();
  await expect(page.locator("#signal-fix")).toBeFocused();
  const divider = page.getByRole("separator", { name: "Inspector width" });
  const initial = Number(await divider.getAttribute("aria-valuenow"));
  await divider.press("ArrowLeft");
  await expect(divider).toHaveAttribute("aria-valuenow", String(initial + 20));
  await page.keyboard.press("?");
  await expect(page.getByRole("dialog")).toContainText("Keyboard shortcuts");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
});

test("key entry stays opt-in and clears the field without saving it in browser storage", async ({
  page,
}) => {
  await page.route("**/api/v1/settings/plan", (route) =>
    route.fulfill({
      json: { plan: "Free (local)", keyring_enabled: true, waitlist: null },
    }),
  );
  const sent = [];
  await page.route("**/api/v1/settings/credential/anthropic", (route) => {
    sent.push(route.request().postData());
    return route.fulfill({ status: 204 });
  });
  await page.goto("/");
  await page.getByRole("navigation").getByText("Settings").click();
  await expect(
    page.getByRole("heading", { name: "Plan: Free (local)" }),
  ).toBeVisible();
  const field = page.getByLabel("API key", { exact: true });
  await field.fill("synthetic-test-value");
  await page.getByText("Save to OS keyring").click();
  await expect(page.getByText(/Saved in the OS keyring/)).toBeVisible();
  await expect(field).toHaveValue("");
  expect(sent).toEqual(["synthetic-test-value"]);
  expect(
    await page.evaluate(() => JSON.stringify([localStorage, sessionStorage])),
  ).not.toContain("synthetic-test-value");
});
