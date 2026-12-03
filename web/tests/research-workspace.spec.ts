import { expect, test } from "@playwright/test";
import { copyFile, mkdir, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;
const packages = resolve(process.env.RUNREVIEW_SAMPLE_DIR || "../artifacts/digits");

test("connected folder keeps an explicit baseline and reviews the selected candidate", async ({ page }) => {
  test.skip(!parent, "set RUNREVIEW_E2E_WORKSPACE_PARENT to the mounted host folder");
  test.setTimeout(80_000);
  const name = "e2e-research-" + Date.now().toString(36);
  const project = resolve(parent!, name);
  await mkdir(resolve(project, "experiments"), { recursive: true });
  await writeFile(resolve(project, "train.py"), "# original researcher file\n", "utf8");
  await page.goto("/#workspace");
  await page.getByRole("button", { name: "连接项目目录" }).click();
  await page.getByRole("button", { name: "连接 " + name, exact: true }).click();
  const runs = page.getByRole("list", { name: "已同步实验" });
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await expect(runs).toHaveCount(0);
  expect(await readFile(resolve(project, "train.py"), "utf8")).toBe("# original researcher file\n");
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
  await expect(runs.getByText("forest-leaf5", { exact: true })).toBeVisible({ timeout: 15_000 });
  const start = page.getByRole("button", { name: "生成 Agent 复盘" });
  await expect(start).toBeDisabled();
  await expect(page.getByLabel("项目基线")).toHaveValue("");
  await page.getByLabel("项目基线").selectOption({ label: "forest-leaf5" });
  await page.getByRole("button", { name: "保存为项目基线" }).click();
  await expect(page.getByText(/当前基线 forest-leaf5/)).toBeVisible();
  await publish("forest-full");
  await expect(runs.getByText("forest-full", { exact: true })).toBeVisible({ timeout: 15_000 });
  await publish("forest-other-split");
  await expect(runs.getByText("forest-other-split", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(runs.getByRole("listitem")).toHaveCount(3);
  await page.reload();
  await expect(page.getByText(/当前基线 forest-leaf5/)).toBeVisible();
  expect(await readFile(resolve(project, "project/profile.toml"), "utf8")).toContain('baseline_run_id = "forest-leaf5"');
  const projectId = await page.getByLabel("当前项目").inputValue();
  const runsUrl = `/api/v1/projects/${projectId}/runs`;
  const imported = await (await page.request.get(runsUrl)).json() as {id: string; run_id: string}[];
  const stalePair = await page.request.post(`/api/v1/projects/${projectId}/reviews`, {data: {
    baseline_id: imported.find(item => item.run_id === "forest-other-split")!.id,
    candidate_id: imported.find(item => item.run_id === "forest-full")!.id,
    mode: "research", use_project_baseline: true,
  }});
  expect(stalePair.status()).toBe(409);
  await expect(page.getByLabel("本次候选")).toHaveValue("");
  await expect(start).toBeDisabled();
  await page.getByLabel("本次候选").selectOption({ label: "forest-full" });
  await start.click();
  await expect(page.getByText("报告已生成", { exact: true })).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText(/主指标 macro_f1/).first()).toBeVisible();
  await expect(page.getByRole("heading", { name: "待验证问题" })).toBeVisible();
  const changed = page.getByRole("region", { name: "类别召回变化" });
  await changed.getByRole("button", { name: /^类别 1 / }).click();
  await expect(page.getByLabel("真实类别")).toHaveValue("1");
  await expect(page.getByText(/类别 1 · 46 个样本/)).toBeVisible();
  await expect(page.getByRole("region", { name: "复盘摘要" })).toContainText("forest-full");
  await expect(page.getByRole("region", { name: "复盘摘要" })).toContainText("forest-leaf5");
  await page.getByRole("link", { name: "科研工作台" }).click();
  await page.getByLabel("本次候选").selectOption({ label: "forest-other-split" });
  await start.click();
  await expect(page.getByText("不可直接比较", { exact: true })).toBeVisible({timeout: 15_000});
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();
});
