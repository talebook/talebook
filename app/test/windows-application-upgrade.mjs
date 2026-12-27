import { execFileSync } from 'node:child_process';
import { join } from 'node:path';
import { chromium, expect } from '@playwright/test';

const [container, fixture, fixtureScript, python, output] = process.argv.slice(2);
const username = 'upgraderqa';
const password = 'TalebookUpgrade-9';
const browser = await chromium.launch({ channel: 'msedge', args: ['--no-proxy-server'] });
const baseURL = () => {
    const ip = JSON.parse(execFileSync('docker.exe', ['inspect', container], { encoding: 'utf8' }))[0].NetworkSettings.Networks.nat.IPAddress;
    if (!ip) throw new Error('The Windows container has no NAT address.');
    return `http://${ip}:8080`;
};
const settingsPath = '/admin/settings/general';

async function ready(context, expected) {
    await expect.poll(async () => {
        try {
            const response = await context.request.get('/api/admin/install', { timeout: 3000 });
            if (!response.ok()) return `HTTP ${response.status()}`;
            return (await response.json()).err;
        } catch (error) {
            return error.message.split('\n')[0];
        }
    }, { timeout: 90_000 }).toBe(expected);
}

async function signIn(page) {
    await page.goto(`/login?next=${settingsPath}`);
    const form = page.locator('form').filter({ has: page.locator('[autocomplete=current-password]') });
    await form.locator('[autocomplete=username]').fill(username);
    await form.locator('[autocomplete=current-password]').fill(password);
    const [response] = await Promise.all([
        page.waitForResponse(r => new URL(r.url()).pathname === '/api/user/sign_in' && r.request().method() === 'POST'),
        form.locator('[type=submit]').click(),
    ]);
    expect((await response.json()).err).toBe('ok');
    await expect(page.locator('button[data-navkey="basicInfo"]')).toBeVisible({ timeout: 25_000 });
}

async function status(context) {
    const response = await context.request.get('/api/admin/upgrade', { timeout: 4000 });
    if (!response.ok()) {
        return { diagnostic: `HTTP ${response.status()}` };
    }
    const result = await response.json();
    return result.status ?? { diagnostic: result.err };
}

async function install(page, context, version, expectedPhase) {
    await page.goto(settingsPath);
    const section = page.locator('#sec-updateCheck');
    await section.getByRole('button', { name: 'Check version', exact: true }).click();
    await expect(section.getByText(/First update the container image once/)).toHaveCount(0);
    await expect(section.getByRole('heading', { name: `Checked version: ${version}` })).toBeVisible();
    await section.getByRole('button', { name: 'Download and install' }).click();
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm installation' }).click();
    await expect.poll(async () => {
        try {
            const result = await status(context);
            return { phase: result.phase, version: result.current?.version, error: result.error, diagnostic: result.diagnostic };
        } catch (error) {
            return { diagnostic: error.message.split('\n')[0] };
        }
    }, { timeout: 140_000 }).toMatchObject({
        phase: expectedPhase,
        version: 'fixture-windows-good',
        error: expectedPhase === 'succeeded' ? null : 'health',
    });
    const phaseText = expectedPhase === 'succeeded'
        ? 'Upgrade complete; reload the page'
        : 'Previous application restored';
    await expect(section.getByRole('status')).toContainText(phaseText, { timeout: 20_000 });
    await section.getByRole('button', { name: 'Reload the current version' }).click();
    await expect(section).toContainText('Current application: fixture-windows-good');
    await expect(page.locator('html')).toHaveAttribute('data-talebook-version', 'fixture-windows-good');
    await section.screenshot({ path: join(output, `${version}-${expectedPhase}.png`) });
    console.log(`Windows Settings installed ${version}, phase=${expectedPhase}`);
}

async function verifyBook(page, context) {
    await page.goto('/book/1');
    await expect(page.locator('h1.book-title')).toHaveText('Windows Container Sample', { timeout: 25_000 });
    const details = await context.request.get('/api/book/1');
    expect((await details.json()).book.authors).toEqual(['Talebook QA']);
    const response = await context.request.get('/api/book/1.txt');
    expect(await response.text()).toBe('TB-569 Windows container smoke test.\n');
}

async function restart(context) {
    await context.close();
    execFileSync('docker.exe', ['restart', container], { timeout: 70_000 });
    const next = await browser.newContext({ baseURL: baseURL(), locale: 'en-US' });
    await ready(next, 'installed');
    return next;
}

try {
    let context = await browser.newContext({ baseURL: baseURL(), locale: 'en-US' });
    let page = await context.newPage();
    await ready(context, 'not_intalled');
    await page.goto('/');
    await expect(page).toHaveURL(/\/install$/, { timeout: 25_000 });
    const form = page.locator('form').filter({ has: page.locator('[autocomplete=new-username]') });
    await form.locator('input[type=text]').first().fill('Windows upgrade fixture');
    await form.locator('[autocomplete=new-username]').fill(username);
    await form.locator('[autocomplete=new-password]').fill(password);
    await form.locator('[autocomplete=new-email]').fill('upgrade@example.com');
    const [installation] = await Promise.all([
        page.waitForResponse(r => new URL(r.url()).pathname === '/api/admin/install' && r.request().method() === 'POST'),
        form.locator('[type=submit]').click(),
    ]);
    expect((await installation.json()).err).toBe('ok');
    // First-run setup persists a new cookie secret. Load it before starting the upgrade session.
    context = await restart(context);
    page = await context.newPage();
    await signIn(page);
    const internalProbe = await context.request.get('/__talebook_upgrade_frontend');
    expect(internalProbe.status()).toBe(403);
    await install(page, context, 'fixture-windows-good', 'succeeded');
    await verifyBook(page, context);

    context = await restart(context);
    page = await context.newPage();
    await signIn(page);
    await expect.poll(async () => (await status(context))?.current.version).toBe('fixture-windows-good');
    await expect(page.locator('html')).toHaveAttribute('data-talebook-version', 'fixture-windows-good');
    await verifyBook(page, context);
    console.log('Windows container restart preserved the upgraded version, admin, book metadata and TXT.');

    execFileSync(python, [fixtureScript, 'advance', fixture, 'd']);
    await install(page, context, 'fixture-windows-fail', 'rolled_back');
    await verifyBook(page, context);
    execFileSync(python, [fixtureScript, 'advance', fixture, 'e']);
    await install(page, context, 'fixture-windows-nginx-fail', 'rolled_back');
    await page.setViewportSize({ width: 320, height: 1000 });
    const upgradePanel = page.locator('#sec-updateCheck');
    await expect(upgradePanel.getByRole('button', { name: 'Reload the current version' })).toBeVisible();
    await expect.poll(() => upgradePanel.locator('.upgrade-actions').evaluate(element => element.scrollWidth - element.clientWidth), {
        message: 'The upgrade actions fit after the settings layout reflows at 320px',
    }).toBe(0);
    await upgradePanel.screenshot({ path: join(output, 'rollback-narrow.png') });
    await page.setViewportSize({ width: 1280, height: 720 });
    await verifyBook(page, context);
    await context.close();
    context = await browser.newContext({ baseURL: baseURL(), locale: 'en-US' });
    page = await context.newPage();
    await signIn(page);
    await verifyBook(page, context);
    console.log('Windows rollback restored the previous application and retained the admin and book.');
} finally {
    await browser.close();
}
