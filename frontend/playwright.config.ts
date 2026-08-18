import { defineConfig, devices } from "@playwright/test";

const backendPort = process.env.PLAYWRIGHT_BACKEND_PORT ?? "8001";
const webPort = process.env.PLAYWRIGHT_WEB_PORT ?? "3000";
const backendUrl = `http://127.0.0.1:${backendPort}`;
const webUrl = process.env.PLAYWRIGHT_BASE_URL ?? `http://127.0.0.1:${webPort}`;

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  retries: 0,
  workers: 1,
  use: {
    baseURL: webUrl,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  webServer: [
    {
      command:
        `cd ../backend && FRONTEND_URL=${webUrl} uv run uvicorn tests.e2e_app:app --host 127.0.0.1 --port ${backendPort}`,
      url: `${backendUrl}/api/v1/health/live`,
      reuseExistingServer: false,
      timeout: 120_000,
    },
    {
      command:
        `BACKEND_URL=${backendUrl} FRONTEND_URL=${webUrl} NEXT_PUBLIC_GOOGLE_CLIENT_ID=e2e-client COOKIE_SECURE=false GUEST_SIGNING_SECRET=gggggggggggggggggggggggggggggggg INTERNAL_JOB_SECRET=iiiiiiiiiiiiiiiiiiiiiiiiiiiiiiii corepack pnpm dev --hostname 127.0.0.1 --port ${webPort}`,
      url: `${webUrl}/api/health`,
      reuseExistingServer: false,
      timeout: 120_000,
    },
  ],
});
