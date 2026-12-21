import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

test("downloads CSV and Parquet for an exact recording slice", async ({
  page,
}) => {
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Bags", exact: true })
    .click();
  await page
    .getByLabel("Path within the configured bag root")
    .fill("sample.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "sample.mcap" }),
  ).toBeVisible();

  await page
    .getByLabel("Numeric field", { exact: true })
    .fill("/reading:reading");
  await page.getByLabel("Slice start (ns)").fill("1700000000000000001");
  await page
    .getByLabel("Slice end (ns, exclusive)")
    .fill("1700000001000000000");
  const button = page.getByRole("button", { name: "Export numeric slice" });
  const csvDownload = page.waitForEvent("download");
  await button.click();
  const csv = await csvDownload;
  expect(csv.suggestedFilename()).toBe("roslens-bag-slice.csv");
  expect(
    (await readFile(await csv.path(), "utf8")).trim().split(/\r?\n/),
  ).toEqual([
    "timestamp_ns,topic,/reading:reading",
    "1700000000500000000,/reading,4.0",
  ]);

  await page.getByLabel("Slice format").selectOption("parquet");
  const parquetDownload = page.waitForEvent("download");
  await button.click();
  const parquet = await parquetDownload;
  expect(parquet.suggestedFilename()).toBe("roslens-bag-slice.parquet");
  const contents = await readFile(await parquet.path());
  expect(contents.subarray(0, 4).toString()).toBe("PAR1");
  expect(contents.subarray(-4).toString()).toBe("PAR1");
});
