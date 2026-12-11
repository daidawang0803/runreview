import { expect, test } from "@playwright/test";
import { cp, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;

test("public traffic demo traces a regression and lets a reader review it again without a model key", async ({ page, browser }) => {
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
  await expect(page.getByRole("form", {name: "比较两次运行"})).toBeVisible();
  const baseline = page.getByLabel("参照运行");
  await expect(baseline.locator("option").filter({ hasText: "cnn-lstm-unweighted" })).toHaveCount(1, { timeout: 15_000 });
  await expect(baseline).toHaveValue("");
  await baseline.selectOption({ label: "cnn-lstm-unweighted" });
  await page.getByLabel("本次运行").selectOption({ label: "cnn-lstm-balanced" });
  await expect(page.getByText("可以比较", { exact: true })).toBeVisible();
  await page.getByRole("button", { name: "生成实验复盘" }).click();

  const brief = page.getByRole("region", { name: "复盘摘要" });
  await expect(brief.getByRole("heading", { name: "Macro-F1 从 35.80% 降至 34.19%" })).toBeVisible({timeout: 20_000});
  await expect(brief).toContainText("P2P 141/200 → 67/200");
  await expect(brief).toContainText("MAIL 0/49 → 15/49");
  await expect(brief).toContainText(/模型调用\s*0/);
  await expect(page.locator("details.report-details").first()).not.toHaveAttribute("open");
  const architecture = page.getByRole("region", { name: "模型结构预览" });
  await page.getByText("模型结构图", { exact: true }).click();
  const flow = architecture.getByRole("list", { name: "模型数据流" });
  await expect(flow.getByRole("listitem")).toHaveCount(6);
  const difference = architecture.getByRole("region", { name: "两次运行的差异" });
  await expect(difference).toContainText("已记录的组件和连接一致");
  const weight = difference.locator(".model-config > div").filter({ hasText: "class_weight" });
  await expect(weight).toHaveCount(1);
  await expect(weight).toContainText(/分类头.*基线.*uniform.*候选.*balanced/);
  await expect(difference.locator(".model-config > div")).toHaveCount(1);
  await expect(flow.locator('[data-model-node="head"]')).toContainText("参数变化");
  await expect(architecture.getByRole("button", { name: "候选", exact: true })).toHaveAttribute("aria-pressed", "true");
  await expect(architecture.getByText("cnn-lstm-balanced", { exact: true })).toBeVisible();
  await architecture.getByRole("button", { name: "基线", exact: true }).click();
  await expect(architecture.getByText("cnn-lstm-unweighted", { exact: true })).toBeVisible();
  await expect(flow.getByText("分类头", { exact: true })).toBeVisible();
  const viewport = page.viewportSize()!;
  await page.setViewportSize({ width: 375, height: 780 });
  await expect(flow).toHaveCSS("flex-direction", "column");
  expect(await flow.evaluate(element => element.scrollWidth === element.clientWidth)).toBe(true);
  await page.setViewportSize(viewport);
  await page.getByText("模型结构图", { exact: true }).click();
  await brief.getByRole("button", { name: "查看 P2P 错分摘要" }).click();
  const errors = page.getByRole("region", {name: "错分摘要"});
  await expect(errors.getByRole("combobox", { name: "真实类别" }).locator("option:checked")).toHaveText("P2P");
  await expect(errors).toContainText("P2P 召回从 141/200 降到 67/200");
  await expect(errors).toContainText("83 条新增错分");
  await expect(errors).toContainText("60 条被判为 VPN-P2P");
  await expect(errors).toContainText("23 条被判为 CHAT");
  await expect(errors).toContainText("复核时可以先看 P2P 被判为 VPN-P2P 的这组");
  await expect(page.getByText("查看错分清单", {exact: true})).toHaveCount(0);
  const diagnosis = page.getByRole("region", { name: "研究诊断" });
  const trace = page.getByRole("region", { name: "复盘轨迹" });
  const toggle = trace.getByRole("button", { name: "复盘轨迹" });
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await brief.getByRole("button", { name: "查看复盘轨迹" }).click();
  await expect(trace).toBeFocused();
  await expect(toggle).toHaveAttribute("aria-expanded", "true");
  await expect(trace.getByRole("region", { name: "阶段详情" })).toBeVisible();
  await toggle.click();
  await expect(toggle).toHaveAttribute("aria-expanded", "false");
  await brief.getByRole("button", { name: "查看下一步验证" }).click();
  await expect(diagnosis).toBeFocused();
  const focus = diagnosis.getByRole("region", { name: "优先复核" });
  await expect(focus.getByRole("heading", { name: "优先复核" })).toBeVisible({timeout: 20_000});
  const planSection = diagnosis.getByRole("region", {name: "验证计划"});
  await expect(planSection.getByRole("heading", { name: "验证草案" })).toBeVisible();
  await expect(planSection.getByText(/class_weight/).first()).toBeVisible();
  await expect(planSection.getByText("怎么判读")).toBeVisible();
  const searchRequests: string[] = [];
  await page.route("**/literature/search", async route => {
    searchRequests.push(route.request().postDataJSON().query);
    await route.fulfill({ json: { source: "OpenAlex", items: [
      { id: "W123", title: "Open full text", authors: [], year: 2025, url: "https://openalex.org/W123",
        pdf_url: "https://arxiv.org/pdf/1911.12046", brief: {
          problem: {text: "训练集类别不平衡", excerpt: "We address class imbalance."},
          method: {text: "少数类重采样", excerpt: "We resample minority examples."},
        } },
      { id: "W456", title: "Metadata only", authors: [], year: 2025, url: "https://openalex.org/W456", pdf_url: null },
      { id: "W789", title: "Abstract only", authors: [], year: 2025, url: "https://openalex.org/W789", pdf_url: null,
        abstract_preview: "The study uses class-balanced training." },
    ] } });
  });
  const literature = diagnosis.getByRole("region", { name: "公开论文检索" });
  await expect(literature).toHaveCount(1);
  await literature.getByRole("button", { name: "搜索公开论文" }).click();
  expect(searchRequests).toEqual([]);
  await literature.getByLabel("公开论文检索词").fill("encrypted traffic classification");
  await literature.getByRole("button", { name: "开始检索" }).click();
  await expect(literature.getByText("联网检索 · OpenAlex").first()).toBeVisible();
  expect(searchRequests).toEqual(["encrypted traffic classification"]);
  await expect(literature.getByRole("listitem").filter({ hasText: "Open full text" })
    .getByRole("button", { name: "添加公开 PDF 到项目" })).toBeVisible();
  const withBrief = literature.getByRole("listitem").filter({ hasText: "Open full text" });
  await expect(withBrief).toContainText("少数类重采样");
  await expect(withBrief).toContainText("公开摘要未明确说明");
  await withBrief.getByText("查看公开摘要依据").click();
  await expect(withBrief.getByText(/We resample minority examples/)).toBeVisible();
  await expect(literature.getByRole("listitem").filter({ hasText: "Metadata only" })).toContainText("补充原文");
  await expect(literature.getByRole("listitem").filter({ hasText: "Metadata only" })).toContainText("公开索引暂无摘要");
  await expect(literature.getByRole("listitem").filter({ hasText: "Abstract only" })).toContainText("公开摘要节选");
  await literature.getByRole("button", { name: "搜索公开论文" }).click();

  await expect(planSection.getByLabel("Agent Goal 提示词")).toHaveCount(0);
  const replayPurpose = "在预先选定的新训练种子上复跑，检查目标召回是否稳定。";
  const history = planSection.getByRole("region", { name: "已有运行" });
  await expect(history).toContainText("cnn-lstm-balanced");
  await expect(planSection.getByRole("button", { name: "生成复跑提示词" })).toBeDisabled();
  await planSection.getByLabel("这次为什么要复跑").fill(replayPurpose);
  await planSection.getByRole("button", { name: "生成复跑提示词" }).click();
  const goal = planSection.getByLabel("Agent Goal 提示词");
  await expect(goal).toHaveValue(/验证基线：cnn-lstm-unweighted/);
  await expect(goal).toHaveValue(/只改一个因素：class_weight/);
  await expect(goal).toHaveValue(/experiments\/.*run\.json.*predictions\.jsonl/);
  await expect(goal).toHaveValue(/分开报告实际执行的验证集与冻结测试集结果/);
  await expect(goal).toHaveValue(/复现信息从成功的执行记录逐字提取/);
  await expect(goal).toHaveValue(/另用工具读取已落盘的产物/);
  await expect(goal).toHaveValue(/方向不一致，稳定性待验证/);
  await expect(goal).toHaveValue(new RegExp(replayPurpose));
  await planSection.getByRole("button", { name: "收起提示词" }).click();
  if (process.env.RUNREVIEW_DEMO_SCREENSHOT) {
    await diagnosis.screenshot({ path: process.env.RUNREVIEW_DEMO_SCREENSHOT, animations: "disabled" });
  }
  await focus.getByRole("button", { name: "查看错分摘要", exact: true }).click();
  const reviewedClass = (await errors.getByLabel("真实类别").locator("option:checked").textContent())!.trim();
  await expect(focus).toContainText(`${reviewedClass} 召回率`);
  await expect(errors).toContainText("条新增错分");
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();

  const link = page.getByRole("link", { name: "导出 Markdown" });
  const response = await page.request.get((await link.getAttribute("href"))!);
  expect(response.ok()).toBeTruthy();
  expect(response.headers()["content-disposition"]).toMatch(/^attachment; filename="runreview-.+\.md"$/);
  const markdown = await response.text();
  expect(markdown).toContain("## 下一步验证");
  expect(markdown).toContain("538/565");
  expect(markdown).toContain("cnn-lstm-unweighted/predictions.jsonl");

  await planSection.getByRole("button", {name: "查看并保存草案"}).click();
  await expect(planSection.getByLabel("要验证的假设")).toHaveValue(/相同条件下复跑/);
  await expect(planSection.getByLabel("只改一个参数")).toHaveValue("class_weight");
  await expect(planSection.getByLabel("怎么跑")).toHaveValue(/class_weight/);
  await expect(planSection.getByLabel("怎么判断是否支持")).toHaveValue(/验证集.*macro_f1/);
  await expect(planSection.getByLabel("验证基线").locator("option:checked")).toHaveText("cnn-lstm-unweighted");
  await planSection.getByRole("button", {name: "保存验证计划"}).click();
  await expect(history).toContainText("cnn-lstm-balanced");
  await expect(planSection.getByRole("button", { name: "保存复跑计划" })).toBeDisabled();
  await planSection.getByLabel("这次为什么要复跑").fill(replayPurpose);
  await planSection.getByRole("button", { name: "保存复跑计划" }).click();
  await expect(planSection.getByRole("heading", {name: /相同条件下复跑/})).toBeVisible();
  await planSection.getByRole("button", { name: "生成复跑提示词" }).click();
  await expect(planSection.getByLabel("Agent Goal 提示词")).toHaveValue(/判读条件：验证集/);
  await expect(planSection.getByText("关联新实验", {exact: true})).toBeVisible();

  const sourceUrl = page.url();
  const project = await page.getByLabel("当前项目").inputValue();
  const sourceId = sourceUrl.split("/").pop();
  expect(sourceUrl).toContain(`#/projects/${project}/reviews/${sourceId}`);
  const feedbackPath = `/api/v1/projects/${project}/reviews/${sourceId}/feedback`;
  const memoryBefore = await (await page.request.get("/api/v1/research/preferences")).json();
  const note = "验收用的一次性备注：这周算力有限，先检查已有预测。";
  await diagnosis.getByRole("button", {name: "反馈这条问题"}).first().click();
  await expect(diagnosis.getByText("反馈对象 · 第 1 条待验证问题")).toBeVisible();
  await diagnosis.getByLabel("本次复查要求").fill(note);
  await diagnosis.getByRole("button", {name: "按反馈复查", exact: true}).click();
  await expect(page).not.toHaveURL(sourceUrl);
  await expect(diagnosis.getByText("影响了「下一步验证」：先核对已有结果。")).toBeVisible();
  await expect(diagnosis.getByText(/用两次实验已保存的预测和评估记录完成本轮核对/).first()).toBeVisible();
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();
  const feedbackId = page.url().split("/").pop();
  const replay = await page.request.post(feedbackPath, { data: { text: note, target: {kind: "question", index: 0}, prefer_saved_outputs: true } });
  expect(replay.status()).toBe(200);
  expect((await replay.json()).review_id).toBe(feedbackId);
  expect((await (await page.request.get("/api/v1/research/preferences")).json()).items).toEqual(memoryBefore.items);
  const foreign = await browser.newContext({baseURL: new URL(page.url()).origin});
  try {
    const hidden = await foreign.request.get(`/api/v1/projects/${project}/reviews/${feedbackId}`);
    expect((await hidden.json()).report.research_diagnosis.feedback).toBeUndefined();
    expect(await (await page.request.get((await link.getAttribute("href"))!)).text()).not.toContain(note);
    const newcomer = await foreign.newPage();
    await newcomer.goto(sourceUrl);
    await expect(newcomer.getByRole("region", {name: "复盘摘要"})).toContainText("35.80%");
    await expect(newcomer.getByLabel("当前项目")).toHaveValue(project);
    await newcomer.evaluate(() => localStorage.removeItem("runreview-project"));
    await newcomer.goto(`/#review/${sourceId}`);
    await expect(newcomer).toHaveURL(sourceUrl);
    await expect(newcomer.getByRole("region", {name: "复盘摘要"})).toContainText("34.19%");
  } finally { await foreign.close(); }
  await diagnosis.getByRole("link", {name: "查看来源报告"}).click();
  await expect(page).toHaveURL(sourceUrl);
  await expect(planSection.getByRole("heading", {name: "已保存的验证计划"})).toBeVisible();
  await brief.getByRole("link", { name: "cnn-lstm-unweighted" }).click();
  const record = page.getByRole("region", { name: "运行记录" });
  await expect(record).toContainText("Macro-F1 35.80%");
  await record.getByRole("button", { name: "回到这次实验继续" }).click();
  await expect(record.getByText("当前默认参照")).toBeVisible();
  await record.getByRole("link", { name: "打开科研工作台" }).click();
  await expect(page.getByLabel("参照运行").locator("option:checked")).toHaveText("cnn-lstm-unweighted");
});

test("empty review history gives a reader an example and opens the project picker", async ({ page }) => {
  await page.route("**/api/v1/projects/*/reviews", route => route.fulfill({json: []}));
  await page.goto("/#history");
  await expect(page.getByRole("link", {name: "打开示例报告"})).toHaveAttribute("href", /example-report\.md$/);
  await page.getByRole("link", {name: "连接我的项目"}).click();
  await expect(page.getByRole("region", {name: "选择项目目录"})).toBeVisible();
});
