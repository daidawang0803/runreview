import { defineConfig } from "@playwright/test";

const channel = process.env.RUNREVIEW_BROWSER_CHANNEL;

export default defineConfig({
  testDir: "./tests",
  timeout: 35_000,
  workers: 1,
  use: {
    baseURL: process.env.RUNREVIEW_WEB_URL || "http://127.0.0.1:8787",
    ...(channel ? { channel } : {}),
    trace: "retain-on-failure",
  },
});
