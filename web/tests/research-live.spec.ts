import { expect, test } from "@playwright/test";
import { copyFile, mkdir, readFile, readdir } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;
const packages = resolve(process.env.RUNREVIEW_SAMPLE_DIR || "../artifacts/digits");
const papers = resolve(process.env.RUNREVIEW_PAPER_DIR || "../artifacts/research-public-papers");

test("researcher connects once, traces a citation, saves a method, and reviews measured quality", async ({ page, browser }) => {
  test.skip(!parent || process.env.RUNREVIEW_LIVE_RESEARCH !== "1", "requires public demo files and the authorized live model");
  test.setTimeout(135_000);
  const name = "e2e-live-" + Date.now().toString(36);
  const root = resolve(parent!, name);
  await mkdir(root);
  await page.goto("/#workspace");
  await page.getByRole("button", { name: "连接项目目录" }).click();
  await page.getByRole("button", { name: "连接 " + name, exact: true }).click();
  await expect(page.getByRole("heading", { name })).toBeVisible();
  await copyFile(resolve(papers, "learning-before-memorising.pdf"), resolve(root, "papers/learning-before-memorising.pdf"));
  await copyFile(resolve(parent!, "digits-study/papers/baselines.json"), resolve(root, "papers/baselines.json"));
  await page.getByText("项目资料与设置", {exact: true}).click();
  await page.getByRole("button", { name: "编辑项目设定" }).click();
  const editor = page.getByLabel("项目设定（TOML）");
  await editor.fill(`name = "${name}"\nquestion = "检查树模型的错分"\nconstraints = ["固定测试集"]\nallow_external_model = true\n`);
  await page.getByRole("button", { name: "保存版本" }).click();
  await expect(page.getByText("已保存", { exact: true })).toBeVisible();
  await expect(page.getByText("检查树模型的错分", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "个人偏好", exact: true }).click();
  const preference = "公开演示偏好：优先选择低成本的单变量实验";
  await page.getByLabel("希望在不同项目中沿用的偏好").fill(preference);
  await page.getByRole("button", { name: "确认保存偏好" }).click();
  await expect(page.getByRole("status").getByText("已保存", { exact: true })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole("listitem").getByText(preference, { exact: true })).toBeVisible();
  const seen = await (await page.request.get("/api/v1/research/preferences")).json();
  const stored = seen.items.find((item: { text: string }) => item.text === preference);
  expect(stored?.id).toBeTruthy();
  const other = await browser.newContext({ baseURL: new URL(page.url()).origin });
  const isolated = await (await other.request.get("/api/v1/research/preferences")).json();
  expect(isolated.items).toHaveLength(0);
  expect((await other.request.put("/api/v1/research/preferences/" + stored.id, { data: { text: "其他会话试写" } })).status()).toBe(404);
  await other.close();

  for (const id of ["forest-leaf5", "forest-full"]) {
    const home = resolve(root, "experiments", id);
    await mkdir(home);
    await copyFile(resolve(packages, id, "predictions.jsonl"), resolve(home, "predictions.jsonl"));
    await copyFile(resolve(packages, id, "run.json"), resolve(home, "run.json"));
    await expect(page.getByLabel("参照运行").locator("option").filter({hasText: id})).toHaveCount(1, { timeout: 15_000 });
  }
  await page.getByLabel("参照运行").selectOption({label: "forest-leaf5"});
  await page.getByLabel("本次运行").selectOption({label: "forest-full"});
  await page.getByRole("button", { name: "生成实验复盘" }).click();
  const diagnosis = page.getByRole("region", { name: "研究诊断" });
  await expect(diagnosis).toBeVisible({ timeout: 90_000 });
  await expect(page.getByText("参考差值 -1.08 pp", { exact: false })).toBeVisible();
  const paperLink = diagnosis.locator('article a[href*="/paper?"]');
  const supported = await diagnosis.getByText("记录到项目 Wiki", { exact: true }).count() > 0;
  const hasPaperPlan = await paperLink.count() > 0;
  if (!hasPaperPlan) {
    await expect(diagnosis.getByRole("region", {name: "优先复核"})).toBeVisible();
    await diagnosis.getByText("调查读取的论文片段").click();
  }
  const original = (hasPaperPlan ? paperLink : diagnosis.locator(".research-papers a")).first();
  const reference = await original.getAttribute("href");
  expect(reference).toMatch(/sha256=[a-f0-9]{64}#page=\d+/);
  const response = await page.request.get(reference!);
  expect(response.headers()["content-type"]).toContain("application/pdf");
  expect(response.ok()).toBeTruthy();
  await diagnosis.getByText("本次采用的项目约束和个人偏好").click();
  await expect(diagnosis.getByText(preference)).toBeVisible();
  if (supported) {
    await diagnosis.getByText("记录到项目 Wiki").first().click();
    await diagnosis.getByLabel("实验记录").first().fill("先固定随机种子并保存逐样本预测。");
    await diagnosis.getByRole("button", { name: "保存方法卡" }).first().click();
    await expect(diagnosis.getByText("Wiki 已保存")).toBeVisible();
  }
  await page.getByRole("link", { name: "科研工作台" }).click();
  if (supported) {
    await page.getByText("项目资料与设置", {exact: true}).click();
    await page.getByRole("button", { name: "项目 Wiki" }).click();
    await expect(page.getByText("计划验证", { exact: false })).toBeVisible();
    const wiki = resolve(root, "project/wiki");
    const [card] = await readdir(wiki);
    expect(await readFile(resolve(wiki, card), "utf8")).toContain("先固定随机种子并保存逐样本预测。");
  }

  await page.getByRole("button", { name: "连接项目目录" }).click();
  await page.getByRole("button", { name: "连接 qa-study", exact: true }).click();
  await expect(page.getByRole("heading", { name: "论文问答 · 陈述级评估" })).toBeVisible();
  await expect(page.getByText("检查树模型的错分", { exact: true })).toHaveCount(0);
  await page.getByText("项目资料与设置", {exact: true}).click();
  await page.getByRole("button", { name: "项目 Wiki" }).click();
  await expect(page.getByText("在报告中把一项待验证的方法记入 Wiki。")).toBeVisible();
  await page.getByRole("button", { name: "个人偏好", exact: true }).click();
  await expect(page.getByText(preference, { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "编辑", exact: true }).click();
  await page.getByLabel("编辑已确认的偏好").fill("公开演示偏好：每次只变更一个检索参数");
  await page.getByRole("button", { name: "确认保存偏好" }).click();
  await expect(page.getByText("公开演示偏好：每次只变更一个检索参数", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "删除", exact: true }).click();
  await expect(page.getByText("已删除偏好", { exact: true })).toBeVisible();
  await page.getByLabel("参照运行").selectOption({label: "qa-baseline"});
  await page.getByLabel("本次运行").selectOption({label: "qa-candidate"});
  await page.getByText("比较选项", {exact: true}).click();
  await page.getByRole("button", { name: "仅对比指标", exact: true }).click();
  await expect(page.getByRole("heading", { name: "逐条核对问答陈述" })).toBeVisible({ timeout: 15_000 });
  await page.getByText("回答相关性怎样与原问题联系？", { exact: true }).click();
  await expect(page.getByText(/上下文 待判读/)).toBeVisible();

  await page.getByRole("link", { name: "Agent 评测" }).click();
  await expect(page.getByRole("heading", { name: "科研诊断能力对照" })).toBeVisible();
  await expect(page.getByRole("heading", { name: "LangGraph Agent" })).toBeVisible();
  await page.getByLabel("只看漏项或退步").check();
  await expect(page.getByRole("heading", { name: "逐条复查" })).toBeVisible();
});
