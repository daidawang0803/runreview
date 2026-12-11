import { expect, test } from "@playwright/test";
import { copyFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;
const packages = resolve(process.env.RUNREVIEW_SAMPLE_DIR || "../artifacts/digits");

test("connected folder previews the selected pair before review and can save a default later", async ({ page }) => {
  test.skip(!parent, "set RUNREVIEW_E2E_WORKSPACE_PARENT to the mounted host folder");
  test.setTimeout(100_000);
  const name = "e2e-research-" + Date.now().toString(36);
  const project = resolve(parent!, name);
  await mkdir(resolve(project, "experiments"), { recursive: true });
  await writeFile(resolve(project, "train.py"), "# original researcher file\n", "utf8");
  await page.goto("/#workspace");
  await page.getByRole("button", { name: "连接项目目录" }).click();
  await page.getByRole("button", { name: "连接 " + name, exact: true }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(page.getByText("已识别 0 次运行")).toBeVisible();
  expect(await readFile(resolve(project, "train.py"), "utf8")).toBe("# original researcher file\n");
  await page.getByText("项目资料与设置", {exact: true}).click();
  await page.getByRole("button", { name: "编辑研究设定" }).click();
  await page.getByLabel("研究问题").fill("新的树参数如何影响分类错误？");
  await page.getByLabel("主要指标").selectOption("macro_f1");
  await page.getByRole("button", { name: "保存研究设定" }).click();
  await expect(page.getByText("新的树参数如何影响分类错误？")).toBeVisible({ timeout: 15_000 });

  async function publish(id: string) {
    const home = resolve(project, "experiments", id);
    await mkdir(home);
    await copyFile(resolve(packages, id, "predictions.jsonl"), resolve(home, "predictions.jsonl"));
    await copyFile(resolve(packages, id, "run.json"), resolve(home, "run.json"));
  }

  await publish("forest-leaf5");
  await expect(page.getByText("已识别 1 次运行")).toBeVisible({ timeout: 15_000 });
  const start = page.getByRole("button", { name: "生成实验复盘" });
  await expect(start).toBeDisabled();
  await expect(page.getByLabel("参照运行")).toHaveValue("");
  await publish("forest-full");
  await publish("forest-other-split");
  await expect(page.getByText("已识别 3 次运行")).toBeVisible({ timeout: 15_000 });
  await page.getByLabel("参照运行").selectOption({ label: "forest-leaf5" });
  await page.getByLabel("本次运行").selectOption({ label: "forest-full" });
  await expect(page.getByText("可以比较", {exact: true})).toBeVisible();
  await page.getByRole("button", {name: "刷新", exact: true}).click();
  await expect(page.getByLabel("参照运行").locator("option:checked")).toHaveText("forest-leaf5");
  await expect(page.getByLabel("本次运行").locator("option:checked")).toHaveText("forest-full");
  expect(await readFile(resolve(project, "project/profile.toml"), "utf8")).not.toContain("baseline_run_id");
  await start.click();
  await expect(page.getByRole("region", { name: "复盘摘要" }).getByRole("heading", {name: /Macro-F1/}))
    .toBeVisible({ timeout: 15_000 });
  await expect(page.getByRole("region", { name: "优先复核" })).toBeVisible();
  const errors = page.getByRole("region", { name: "错分摘要" });
  await errors.getByLabel("真实类别").selectOption("1");
  await expect(errors).toContainText(/召回从 \d+\/46 降到 \d+\/46/);

  await page.getByRole("link", { name: "科研工作台" }).click();
  await page.getByLabel("参照运行").selectOption({ label: "forest-leaf5" });
  await page.getByText("比较选项", {exact: true}).click();
  await page.getByRole("button", { name: "保存为默认参照" }).click();
  await expect(page.getByText(/默认参照 forest-leaf5/)).toBeVisible();
  const picker = page.getByLabel("当前项目");
  await expect(picker.locator("option:checked")).toHaveText(name);
  const projectId = await picker.inputValue();
  await page.reload();
  await expect(picker).toHaveValue(projectId);
  const runsUrl = `/api/v1/projects/${projectId}/runs`;
  const importedResponse = await page.request.get(runsUrl);
  expect(importedResponse.ok()).toBeTruthy();
  const imported = await importedResponse.json() as {id: string; run_id: string}[];
  await expect(page.getByLabel("参照运行")).toHaveValue(imported.find(item => item.run_id === "forest-leaf5")!.id);
  expect(await readFile(resolve(project, "project/profile.toml"), "utf8")).toContain('baseline_run_id = "forest-leaf5"');
  const stalePair = await page.request.post(`/api/v1/projects/${projectId}/reviews`, {data: {
    baseline_id: imported.find(item => item.run_id === "forest-other-split")!.id,
    candidate_id: imported.find(item => item.run_id === "forest-full")!.id,
    mode: "research", use_project_baseline: true,
  }});
  expect(stalePair.status()).toBe(409);

  const metricsOnly = resolve(project, "experiments", "metrics-only");
  await mkdir(metricsOnly);
  const manifest = JSON.parse(await readFile(resolve(packages, "forest-full", "run.json"), "utf8"));
  await writeFile(resolve(metricsOnly, "run.json"),
    JSON.stringify({...manifest, run_id: "metrics-only", artifacts: {}}), "utf8");
  await expect(page.getByLabel("本次运行").locator("option").filter({hasText: "metrics-only"}))
    .toHaveCount(1, {timeout: 15_000});
  await page.getByLabel("本次运行").selectOption({label: "metrics-only"});
  await expect(page.getByText("可以比较汇总指标", {exact: true})).toBeVisible();
  await expect(page.getByRole("region", { name: "已有运行" })).toContainText("forest-full");
  await expect(page.getByText(/本次运行「metrics-only」缺少逐样本预测/)).toBeVisible();
  await start.click();
  await expect(page.getByRole("region", {name: "复盘摘要"})).toContainText("metrics-only");
  await expect(page.getByText(/生成错分摘要需要两次实验的逐样本预测文件/)).toBeVisible();
  await page.getByRole("link", {name: "科研工作台"}).click();

  await page.getByLabel("本次运行").selectOption({ label: "forest-other-split" });
  await expect(page.getByText("不可直接比较", { exact: true })).toBeVisible();
  await expect(page.getByText(/只在参照运行中的样本/)).toBeVisible();
  await page.getByRole("button", {name: "生成核对记录"}).click();
  await expect(page.getByText("不可直接比较", { exact: true })).toBeVisible({timeout: 15_000});
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();

  await page.getByRole("link", { name: "科研工作台" }).click();
  await page.getByText("项目资料与设置", { exact: true }).click();
  await page.getByRole("button", { name: "编辑研究设定" }).click();
  await page.getByLabel("仅复核已有结果", { exact: true }).check();
  await page.getByRole("button", { name: "保存研究设定" }).click();
  await expect(page.getByText("研究设定已保存")).toBeVisible();
  await page.getByLabel("本次运行").selectOption({ label: "forest-full" });
  await start.click();
  const diagnosis = page.getByRole("region", { name: "研究诊断" });
  await expect(diagnosis.getByText(/项目已开启「仅复核已有结果」/)).toBeVisible();
  await expect(diagnosis.getByRole("button", { name: "生成 Agent 提示词" })).toHaveCount(0);
  await diagnosis.getByText("复盘轨迹", { exact: true }).click();
  const inspector = diagnosis.getByRole("region", { name: "阶段详情" });
  await expect(inspector).toContainText("项目限制 · 仅复核已有结果");
  await diagnosis.getByRole("button", { name: /检索论文原文.*跳过/ }).click();
  await expect(inspector).toContainText("沿用已有预测的复核流程");
});
