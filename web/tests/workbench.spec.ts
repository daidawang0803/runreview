import { expect, test, type Page } from "@playwright/test";
import { readFile } from "node:fs/promises";
import { resolve } from "node:path";

const samples = resolve(process.env.RUNREVIEW_SAMPLE_DIR || "../artifacts/digits");

async function openProject(page: Page, prefix: string) {
  const id = `${prefix}-${Date.now().toString(36)}`;
  await page.goto("/#runs");
  await expect(page.getByLabel("当前项目")).toHaveValue("digits");
  await page.getByRole("button", { name: "新建项目" }).click();
  await page.getByLabel("项目 ID").fill(id);
  await page.getByLabel("项目名称").fill(id);
  await page.getByRole("button", { name: "创建项目" }).click();
  await expect(page.getByLabel("当前项目")).toHaveValue(id);
  return id;
}

async function importRun(page: Page, id: string, name: string) {
  const run = JSON.parse(await readFile(resolve(samples, name, "run.json"), "utf8"));
  run.project_id = id;
  await page.getByLabel("运行清单").setInputFiles({
    name: "run.json", mimeType: "application/json", buffer: Buffer.from(JSON.stringify(run)),
  });
  await page.getByLabel("逐样本预测").setInputFiles(resolve(samples, name, "predictions.jsonl"));
  await page.getByRole("button", { name: "导入运行" }).click();
  await expect(page.getByRole("status")).toHaveText(`已导入 ${name}`, { timeout: 12_000 });
  await expect(page.getByRole("cell", { name, exact: true })).toBeVisible();
}

async function review(page: Page, baseline: string, candidate: string, rulesOnly = false) {
  await page.getByLabel("基线实验").selectOption({ label: baseline });
  await page.getByLabel("候选实验").selectOption({ label: candidate });
  if (rulesOnly) await page.getByLabel("调查方式").selectOption("rules");
  await page.getByRole("button", { name: "生成复盘" }).click();
  await expect(page.getByRole("link", { name: "导出 Markdown" })).toBeVisible({ timeout: 15_000 });
}

test("import runs, investigate or fall back, inspect evidence, and approve", async ({ page }) => {
  const id = await openProject(page, "browser");
  await importRun(page, id, "forest-leaf5");
  await importRun(page, id, "forest-full");
  await review(page, "forest-leaf5", "forest-full");
  const headline = page.getByRole("region", { name: "复盘摘要" });
  if (process.env.RUNREVIEW_EXPECT_FALLBACK === "1") {
    await expect(headline.getByText(/降级原因.*model_timeout/)).toBeVisible();
  } else {
    await expect(headline.getByText(/模型调用\s*[1-9]/)).toBeVisible();
    await page.getByText("规则检查与调查记录", {exact: true}).click();
    await expect(page.getByText(/min_samples_leaf 从 5 变为 1/).filter({visible: true}).first()).toBeVisible();
  }
  await page.getByText("指标与证据", {exact: true}).click();
  const evidenceButton = page.getByRole("button", { name: "召回率 label_1" });
  const evidenceRoute = "**/evidence/*";
  await page.route(evidenceRoute, route => route.fulfill({status: 503, json: {message: "测试用读取失败"}}));
  await evidenceButton.click();
  const dialog = page.getByRole("dialog", { name: "查看证据" });
  const retryEvidence = dialog.getByRole("button", {name: "重试读取证据"});
  await expect(retryEvidence).toBeVisible();
  await page.unroute(evidenceRoute);
  await retryEvidence.click();
  await expect(dialog).toContainText("/slice_metrics/label_1");
  await expect(dialog).toContainText("逐样本预测已复算");
  await expect(dialog.locator(".evidence-raw")).not.toHaveAttribute("open");
  await dialog.getByText("查看原始数据").click();
  await expect(dialog.locator("pre")).toContainText("artifact_sha256");
  await page.keyboard.press("Escape");
  await expect(dialog).toHaveCount(0);
  await expect(evidenceButton).toBeFocused();
  let releaseApproval = () => {};
  const approvalGate = new Promise<void>(resolve => { releaseApproval = resolve; });
  const approvalRoute = "**/approval";
  await page.route(approvalRoute, async route => { await approvalGate; await route.continue(); });
  await page.getByRole("button", { name: "标记已审核" }).focus();
  await page.keyboard.press("Enter");
  await expect(headline.getByText("已审核", { exact: true })).toBeVisible();
  const undo = headline.getByRole("button", {name: "撤销审核"});
  await expect(undo).toHaveAttribute("aria-disabled", "true");
  await expect(undo).toBeFocused();
  releaseApproval();
  await expect(headline.getByText("审核状态已保存。")).toBeVisible();
  await page.unroute(approvalRoute);
  await page.reload();
  await expect(headline.getByText("已审核", { exact: true })).toBeVisible();

  await page.route(approvalRoute, route => route.fulfill({status: 503, json: {message: "测试用保存失败"}}));
  await undo.click();
  await expect(headline.getByRole("alert")).toContainText("审核状态已恢复");
  await expect(headline.getByText("已审核", { exact: true })).toBeVisible();
  await page.unroute(approvalRoute);
  await undo.click();
  await expect(headline.getByText("已撤销审核。")).toBeVisible();
  await page.reload();
  await expect(headline.getByRole("button", {name: "标记已审核"})).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("report.png"), fullPage: true });
});

test("keyboard commands and returning to a filtered report work on a narrow screen", async ({ page }) => {
  test.setTimeout(55_000);
  await page.setViewportSize({width: 393, height: 700});
  const id = await openProject(page, "keyboard");
  await importRun(page, id, "forest-leaf5");
  await importRun(page, id, "forest-full");
  await review(page, "forest-leaf5", "forest-full", true);
  const launcher = page.getByRole("button", {name: "搜索指令"});
  await launcher.focus();
  await page.keyboard.press("Control+k");
  const palette = page.getByRole("dialog", {name: "工作台指令"});
  const query = palette.getByRole("combobox", {name: "你想做什么？"});
  await expect(query).toBeFocused();
  await query.fill("无此命令");
  await expect(palette.getByRole("status")).toContainText("没有匹配的指令");
  await page.keyboard.press("Escape");
  await expect(launcher).toBeFocused();

  await page.keyboard.press("Control+k");
  await query.fill("展开");
  const timeline = palette.getByRole("option", {name: "展开执行时间线"});
  await expect(timeline).toBeVisible();
  await page.keyboard.press("ArrowDown");
  await expect(timeline).toHaveAttribute("aria-selected", "true");
  await page.keyboard.press("Enter");
  const timelineHeading = page.getByText("执行时间线", {exact: true});
  await expect(timelineHeading).toBeFocused();
  await expect(page.locator("#execution-timeline")).toHaveAttribute("open");

  await page.getByRole("link", {name: "返回复盘记录"}).click();
  const search = page.getByRole("searchbox", {name: "搜索复盘"});
  await search.fill("no-run");
  await expect(page.getByText("没有匹配的复盘。可换一个运行名或状态。")).toBeVisible();
  await page.getByRole("button", {name: "清除搜索"}).click();
  await expect(search).toBeFocused();
  await search.fill("forest-full");
  const record = page.getByRole("link", {name: "forest-leaf5 → forest-full"});
  await record.focus();
  await page.keyboard.press("Enter");
  await expect(page.getByRole("heading", {name: "实验复盘"})).toBeVisible();
  await page.getByRole("link", {name: "返回复盘记录"}).click();
  await expect(search).toHaveValue("forest-full");
  await expect(record).toBeFocused();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
});

test("different test membership publishes a scope conflict with zero model calls", async ({ page }) => {
  const id = await openProject(page, "scope");
  await importRun(page, id, "forest-full");
  await importRun(page, id, "forest-other-split");
  await review(page, "forest-full", "forest-other-split");
  await expect(page.getByText("不可直接比较", { exact: true })).toBeVisible();
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();
  await page.getByText("规则检查与调查记录", {exact: true}).click();
  await page.getByRole("button", { name: "查看证据 1", exact: true }).first().click();
  await expect(page.getByRole("dialog")).toContainText("/split_fingerprint");
});

test("rules and schedule can be configured from the workbench", async ({ page }) => {
  const id = await openProject(page, "schedule");
  await importRun(page, id, "forest-leaf5");
  await page.getByRole("link", { name: "规则与调度" }).click();
  await page.getByLabel(/召回率 label_1/).fill("0.06");
  await page.getByRole("button", { name: "保存为新版本" }).click();
  await expect(page.getByText("规则 v2 已启用")).toBeVisible();
  await page.getByLabel("定时基线").selectOption({ label: "forest-leaf5" });
  await page.getByLabel("检查间隔（秒）").fill("5");
  await page.getByRole("button", { name: "保存调度" }).click();
  await expect(page.getByText("复盘周期已保存")).toBeVisible();
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/projects/${id}/schedule`);
    return (await response.json()).last_created_count;
  }).toBe(0);
  await page.getByRole("link", { name: "实验与导入" }).click();
  await importRun(page, id, "forest-full");
  await expect.poll(async () => {
    const response = await page.request.get(`/api/v1/projects/${id}/reviews`);
    return (await response.json()).length;
  }, { timeout: 12_000 }).toBe(1);
  await page.getByRole("link", { name: "复盘记录" }).click();
  await page.getByRole("link", { name: "forest-leaf5 → forest-full" }).click();
  await expect(page.getByRole("button", { name: "规则 v2" })).toBeVisible();
});
