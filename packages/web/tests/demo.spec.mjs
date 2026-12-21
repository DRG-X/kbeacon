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
