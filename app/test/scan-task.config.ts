import { defineConfig } from '@playwright/test';

const mockApi = process.env.MOCK_API_URL || 'http://127.0.0.1:18080';
const appUrl = process.env.SCAN_TEST_URL || 'http://127.0.0.1:13000';
const mockPort = Number(new URL(mockApi).port);
const appPort = Number(new URL(appUrl).port);
process.env.MOCK_API_URL = mockApi;

export default defineConfig({
    testDir: './e2e',
    testMatch: /admin-import-task.spec.ts/,
    workers: 1,
    timeout: 90000,
    use: {
        baseURL: appUrl,
        locale: 'zh-CN',
        launchOptions: process.env.SCAN_CHROMIUM ? { executablePath: process.env.SCAN_CHROMIUM } : {},
    },
    webServer: [
        { command: `"${process.execPath}" test/mock-server.js`, cwd: process.cwd(), port: mockPort, env: { PORT: String(mockPort) } },
        { command: `"${process.execPath}" node_modules/nuxt/bin/nuxt.mjs dev --port ${appPort} --host 127.0.0.1`,
            cwd: process.cwd(), port: appPort, timeout: 180000, env: { API_URL: mockApi } },
    ],
});
