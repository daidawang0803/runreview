import { expect, test } from "@playwright/test";
import { cp, readFile, writeFile } from "node:fs/promises";
import { resolve } from "node:path";

const parent = process.env.RUNREVIEW_E2E_WORKSPACE_PARENT;

test("an explicitly saved report preference changes how another project is reviewed", async ({ page }) => {
  test.skip(!parent || process.env.RUNREVIEW_LIVE_RESEARCH !== "1", "requires the authorized Mem0 vector service");
  test.setTimeout(105_000);

  const first = "e2e-pref-" + Date.now().toString(36);
  const second = first + "-other";
  for (const name of [first, second]) {
    const root = resolve(parent!, name);
    await cp(resolve("../examples/public-traffic-class-weight"), root, {recursive: true});
    const profile = resolve(root, "project/profile.toml");
    await writeFile(profile, (await readFile(profile, "utf8")).replace('project_id = "public-traffic-class-weight"', `project_id = "${name}"`));
  }

  async function review(name: string) {
    await page.getByRole("button", {name: "连接项目目录"}).click();
    await page.getByRole("button", {name: `连接 ${name}`, exact: true}).click();
    await expect(page.getByLabel("当前项目")).toHaveValue(name);
    await page.getByLabel("项目基线").selectOption({label: "cnn-lstm-unweighted"});
    await page.getByRole("button", {name: "保存为项目基线"}).click();
    await page.getByLabel("本次候选").selectOption({label: "cnn-lstm-balanced"});
    await page.getByRole("button", {name: "生成 Agent 复盘"}).click();
    await expect(page.getByRole("region", {name: "研究诊断"})).toBeVisible({timeout: 20_000});
  }

  await page.goto("/#workspace");
  await review(first);
  const diagnosis = page.getByRole("region", {name: "研究诊断"});
  await expect(diagnosis.getByText("下一轮怎么跑").first()).toBeVisible();
  await diagnosis.getByText("反馈并复查", {exact: true}).click();
  const text = "公开验收偏好：算力紧张时先用已有预测检查。";
  await diagnosis.getByLabel("本次复查要求").fill(text);
  await diagnosis.getByRole("button", {name: "保存为跨项目偏好", exact: true}).click();
  await expect(diagnosis.getByRole("status")).toContainText("已保存为跨项目偏好", {timeout: 20_000});
  const memory = await (await page.request.get("/api/v1/research/preferences")).json();
  const stored = memory.items.find((item: {text: string}) => item.text === text);
  expect(stored.prefer_saved_outputs).toBe(true);

  await page.getByRole("link", {name: "科研工作台"}).click();
  await review(second);
  await expect(diagnosis.getByText(/已应用到下一步验证，先核对已有结果/)).toContainText(text);
  await expect(diagnosis.getByText("本轮怎么查").first()).toBeVisible();
  await expect(page.getByText(/模型调用\s*0/)).toBeVisible();
  expect((await page.request.delete("/api/v1/research/preferences/" + stored.id)).ok()).toBeTruthy();
});
