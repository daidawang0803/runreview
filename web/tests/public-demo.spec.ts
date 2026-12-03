import { expect, test } from "@playwright/test";
import { cp, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;

test("public traffic demo traces a regression and exports the review without a model key", async ({ page }) => {
  test.skip(!parent, "requires a mounted test workspace");
  test.setTimeout(65_000);
  const name = "e2e-traffic-" + Date.now().toString(36);
  const directory = resolve(parent!, name);
  await cp(resolve("../examples/public-traffic-class-weight"), directory, { recursive: true });
  const profile = resolve(directory, "project/profile.toml");
  await writeFile(profile, (await readFile(profile, "utf8")).replace('project_id = "public-traffic-class-weight"', `project_id = "${name}"`));

  await page.goto("/#workspace");
  await page.getByRole("button", { name: "连接项目目录" }).click();
  await page.getByRole("button", { name: `连接 ${name}`, exact: true }).click();
  await expect(page.getByText(/CNN-LSTM 使用类别加权后/)).toBeVisible();
  const baseline = page.getByLabel("项目基线");
  await expect(baseline).toHaveValue("");
  await baseline.selectOption({ label: "cnn-lstm-unweighted" });
  await page.getByRole("button", { name: "保存为项目基线" }).click();
  await page.getByLabel("本次候选").selectOption({ label: "cnn-lstm-balanced" });
  await page.getByRole("button", { name: "生成 Agent 复盘" }).click();

  const diagnosis = page.getByRole("region", { name: "研究诊断" });
  await expect(diagnosis.getByRole("heading", { name: "待验证问题" })).toBeVisible({timeout: 20_000});
  await expect(diagnosis.getByText(/class_weight/).first()).toBeVisible();
  await expect(diagnosis.getByText("下一轮怎么跑").first()).toBeVisible();
  if (process.env.RUNREVIEW_DEMO_SCREENSHOT) {
    await diagnosis.screenshot({ path: process.env.RUNREVIEW_DEMO_SCREENSHOT, animations: "disabled" });
  }
  await diagnosis.getByRole("button", { name: "打开该类新增错分" }).first().click();
  await expect(page.getByLabel("真实类别")).not.toHaveValue("");
  await expect(page.getByRole("button", {name: /^新增错分/})).toHaveAttribute("aria-pressed", "true");
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();

  const link = page.getByRole("link", { name: "导出 Markdown" });
  const response = await page.request.get((await link.getAttribute("href"))!);
  expect(response.ok()).toBeTruthy();
  expect(response.headers()["content-disposition"]).toMatch(/^attachment; filename="runreview-.+\.md"$/);
  const markdown = await response.text();
  expect(markdown).toContain("## 下一步验证");
  expect(markdown).toContain("538/565");
  expect(markdown).toContain("cnn-lstm-unweighted/predictions.jsonl");
});
