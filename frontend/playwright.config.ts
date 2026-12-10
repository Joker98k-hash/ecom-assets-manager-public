import { defineConfig } from "@playwright/test";

const OWNER_TOKEN = "e2e-owner-token-0123456789";

/** 后端测试环境变量（数据目录固定为项目根 .e2e-data，绝不影响正式数据）。 */
function backendEnv(): Record<string, string> {
  const env: Record<string, string> = {};
  for (const [key, value] of Object.entries(process.env)) {
    if (typeof value === "string") env[key] = value;
  }
  env.ECOM_DATA_DIR = ".e2e-data";
  env.ECOM_TEST_MODE = "1";
  env.ECOM_OWNER_TOKEN = OWNER_TOKEN;
  return env;
}

/**
 * Playwright 配置：
 * - 不下载浏览器，使用本机已安装的 Microsoft Edge（channel: msedge）；
 * - webServer 数组同时启动 FastAPI 后端（127.0.0.1:8765）与 Vite 前端 dev server（127.0.0.1:5173）；
 * - 后端 cwd 为项目根，前端 cwd 为 frontend；测试数据只写 .e2e-data。
 */
export default defineConfig({
  testDir: "./e2e",
  timeout: 180_000,
  expect: { timeout: 20_000 },
  fullyParallel: false,
  workers: 1,
  retries: 0,
  reporter: [["list"]],
  use: {
    baseURL: "http://127.0.0.1:5173",
    channel: "msedge",
    headless: true,
    trace: "retain-on-failure",
    screenshot: "only-on-failure",
  },
  projects: [{ name: "msedge", use: { channel: "msedge" } }],
  webServer: [
    {
      command: "uv run python -m uvicorn backend.app.main:app --host 127.0.0.1 --port 8765",
      cwd: "..",
      url: "http://127.0.0.1:8765/health",
      reuseExistingServer: false,
      timeout: 180_000,
      stdout: "pipe",
      stderr: "pipe",
      env: backendEnv(),
    },
    {
      command: "npm run dev",
      cwd: ".",
      url: "http://127.0.0.1:5173",
      reuseExistingServer: false,
      timeout: 180_000,
      stdout: "pipe",
      stderr: "pipe",
    },
  ],
});
