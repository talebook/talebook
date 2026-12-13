import { expect, test, type APIRequestContext, type APIResponse } from '@playwright/test';

// Start the disposable Tornado fixture from the repo root with `python3 -m tests.plugin_api_server`.
// From app, run `TALEBOOK_PLUGIN_API_TEST_URL=http://127.0.0.1:8092 npx playwright test plugins-api.integration.spec.ts`.
const baseURL = process.env.TALEBOOK_PLUGIN_API_TEST_URL;
const pluginKey = 'talebook.test.browser-api';
const adminPath = '/api/admin/plugins';
const readerPath = '/api/plugins';
const listPath = `${readerPath}/list`;
const exec = (plugin: string, action: string) => `${readerPath}/${plugin}/exec/${action}`;

async function json(response: APIResponse, err = 'ok') {
    expect(response.status()).toBe(200);
    const body = await response.json();
    expect(body).toMatchObject({ err });
    return body;
}

async function signIn(api: APIRequestContext, username: string) {
    await json(await api.post('/api/user/sign_in', { form: { username, password: 'playwright-fixture' } }));
}

test.describe('Plugin API integration against Tornado', () => {
    test.skip(!baseURL, 'Set TALEBOOK_PLUGIN_API_TEST_URL to the disposable Tornado fixture.');
    test.use({ baseURL });

    test('maintains instance configuration and records its standard actions', async ({ request }) => {
        await signIn(request, 'fixture_admin');
        const catalog = await json(await request.get(adminPath));
        expect(catalog.definitions).toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: pluginKey })]));
        const { installation } = await json(await request.post(`${adminPath}/install`, { data: { plugin_key: pluginKey } }));
        expect(installation.plugin_key).toBe(pluginKey);
        const installationPath = `${adminPath}/installations/${installation.id}/state`;
        await json(await request.post(installationPath, { data: { enabled: false } }));
        await json(await request.post(exec(pluginKey, 'metadata.search'), { data: { params: { title: 'Fixture' } } }), 'plugin.installation_disabled');
        const { plugins } = await json(await request.get(listPath, { params: { capability: 'metadata.lookup' } }));
        expect(plugins).not.toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: pluginKey })]));
        await json(await request.post(installationPath, { data: { enabled: true } }));

        const preferencesPath = `${adminPath}/preferences`;
        const preferences = await json(await request.get(preferencesPath));
        await json(await request.post(preferencesPath, { data: { metadata: preferences.metadata, devices: preferences.devices } }));
        const opdsEnabled = catalog.builtin_state['talebook.source.opds'].service_enabled;
        expect(await json(await request.post(`${adminPath}/opds-service`, { data: { enabled: opdsEnabled } }))).toMatchObject({ enabled: opdsEnabled });

        const connectionsPath = `${adminPath}/connections`;
        const { connection } = await json(await request.post(connectionsPath, {
            data: { installation_id: installation.id, role: 'browser-test', name: 'Fixture connection' },
        }));
        expect(connection).toMatchObject({ owner_type: 'instance', role: 'browser-test' });
        const connections = await json(await request.get(connectionsPath));
        expect(connections.connections).toEqual(expect.arrayContaining([expect.objectContaining({ id: connection.id })]));
        expect(connections.connections.every((item: { owner_type: string }) => item.owner_type === 'instance')).toBe(true);
        const statePath = `${connectionsPath}/${connection.id}/state`;
        const { connection: disabled } = await json(await request.post(statePath, { data: { enabled: false } }));
        expect(disabled.enabled).toBe(false);
        await json(await request.post(statePath, { data: { enabled: true } }));

        const runPath = `${connectionsPath}/${connection.id}`;
        const { run: check } = await json(await request.post(`${runPath}/test`, { data: {} }));
        const { run: preview } = await json(await request.post(`${runPath}/preview`, { data: {} }));
        const { run: applied } = await json(await request.post(`${runPath}/run`, { data: {} }));
        await expect.poll(async () => (await json(await request.get(`${adminPath}/runs/${applied.id}`))).run.status).toBe('succeeded');
        await json(await request.post(`${runPath}/retry`, { data: { parent_run_id: applied.id } }), 'plugin.retry_not_allowed');
        const { run: rollback } = await json(await request.post(`${runPath}/rollback`, { data: { parent_run_id: applied.id } }));
        await expect.poll(async () => (await json(await request.get(`${adminPath}/runs/${rollback.id}`))).run.status).toBe('rolled_back');
        const { runs } = await json(await request.get(`${adminPath}/runs`, { params: { connection_id: connection.id } }));
        expect(runs.map((run: { id: number }) => run.id)).toEqual(expect.arrayContaining([check.id, preview.id, applied.id, rollback.id]));
        await json(await request.get(`${readerPath}/runs/${applied.id}`), 'plugin.run_missing');
    });

    test('keeps personal connections and extra features scoped to the current owner', async ({ request, playwright }) => {
        await signIn(request, 'fixture_reader');
        const { plugins } = await json(await request.get(readerPath));
        expect(plugins).toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: pluginKey })]));
        const { connection } = await json(await request.post(`${readerPath}/connections`, { data: { plugin_key: pluginKey } }));
        expect(connection).toMatchObject({ owner_type: 'user', role: 'default' });
        const { connections } = await json(await request.get(`${readerPath}/connections`));
        expect(connections).toEqual(expect.arrayContaining([expect.objectContaining({ id: connection.id })]));
        const actionPath = `${readerPath}/connections/${connection.id}`;
        const readRun = async (id: number) => (await json(await request.get(`${readerPath}/runs/${id}`))).run;
        const { run } = await json(await request.post(`${actionPath}/test`, { data: {} }));
        const { run: preview } = await json(await request.post(`${actionPath}/preview`, { data: {} }));
        await expect.poll(async () => (await readRun(preview.id)).status).toBe('succeeded');
        const { run: failed } = await json(await request.post(`${actionPath}/run`, { data: { input_data: { fail_once: true } } }));
        await expect.poll(async () => (await readRun(failed.id)).status).toBe('failed');
        const { run: retry } = await json(await request.post(`${actionPath}/retry`, { data: { parent_run_id: failed.id } }));
        await expect.poll(async () => (await readRun(retry.id)).status).toBe('succeeded');
        const { run: rollback } = await json(await request.post(`${actionPath}/rollback`, { data: { parent_run_id: retry.id } }));
        await expect.poll(async () => (await readRun(rollback.id)).status).toBe('rolled_back');
        const data = { params: { term: 'fixture feature' } };
        const canonical = await json(await request.post(exec(pluginKey, 'lookup'), { data }));
        const legacy = await json(await request.post(`${readerPath}/${pluginKey}/features/lookup`, { data }));
        expect(canonical.data).toEqual({ term: 'fixture feature' });
        expect(legacy.data).toEqual(canonical.data);
        const detail = await json(await request.get(`${readerPath}/${pluginKey}`));
        expect(detail.plugin.extra_features).toHaveProperty('lookup');
        expect(detail.connections.map((item: { id: number }) => item.id)).toContain(connection.id);
        expect((await json(await request.get(`${readerPath}/runs`))).runs).toEqual(expect.arrayContaining([expect.objectContaining({ id: run.id })]));
        expect((await json(await request.get(`${readerPath}/runs/${run.id}`))).run.connection_id).toBe(connection.id);

        const admin = await playwright.request.newContext({ baseURL });
        try {
            await signIn(admin, 'fixture_admin');
            await json(await admin.get(`${adminPath}/runs/${run.id}`), 'plugin.run_missing');
            await json(await admin.post(`${adminPath}/connections/${connection.id}/test`, { data: {} }), 'plugin.connection_forbidden');
            await json(await admin.post(`${readerPath}/connections/${connection.id}/test`, { data: {} }), 'plugin.connection_forbidden');
        } finally {
            await admin.dispose();
        }
    });

    test('performs a WeRead lookup with the concrete provider and preserves verified credentials', async ({ request }) => {
        await signIn(request, 'fixture_reader');
        const weread = 'talebook.combo.weread';
        const action = exec(weread, 'search');
        const params = { keyword: '微信读书接口测试', scope: 10 };
        const { connection, data } = await json(await request.post(action, {
            data: { params, credentials: { api_key: 'playwright-weread-fixture' } },
        }));
        expect(data).toMatchObject({ results: [{ books: [{ bookInfo: { title: params.keyword } }] }] });
        expect(connection).toMatchObject({ owner_type: 'user', secret: { configured: true } });
        expect(JSON.stringify(connection)).not.toContain('playwright-weread-fixture');
        await json(await request.post(action, {
            data: { params, credentials: { api_key: 'unverified-fixture' } },
        }), 'provider_unauthorized');
        const legacy = await json(await request.post(`${readerPath}/${weread}/features/search`, { data: { params } }));
        expect(legacy.connection.id).toBe(connection.id);
        expect(legacy.data).toEqual(data);
    });

    test('returns the same probe results through canonical actions and legacy adapters', async ({ request }) => {
        await signIn(request, 'fixture_admin');
        const { installations } = await json(await request.get(adminPath));
        const installation = installations.find((item: { plugin_key: string }) => item.plugin_key === pluginKey);
        const { connections } = await json(await request.get(`${adminPath}/connections`));
        const connection = connections.find((item: { installation_id: number; role: string }) => item.installation_id === installation.id && item.role === 'builtin');
        const queries = [
            { action: 'metadata.search', old: 'metadata/search', capability: 'metadata.lookup', params: { title: 'Fixture metadata', authors: ['Fixture author'] }, legacyQuery: { title: 'Fixture metadata', authors: ['Fixture author'] }, item: { title: 'Fixture metadata', authors: ['Fixture author'] } },
            { action: 'source.search', old: 'source/search', capability: 'sources.search', params: { query: 'Fixture source' }, legacyQuery: 'Fixture source', item: { title: 'Fixture source', external_id: 'fixture-book' } },
            { action: 'review.lookup', old: 'reviews/lookup', capability: 'reviews.lookup', params: { isbn: '9787506365437' }, legacyQuery: { isbn: '9787506365437' }, item: { source: 'Fixture Reviews', external_id: '9787506365437' } },
        ];
        for (const query of queries) {
            const canonical = await json(await request.post(exec(pluginKey, query.action), { data: { params: query.params, connection_id: connection.id } }));
            expect(canonical).toMatchObject({ capability: query.capability, items: [query.item] });
            const legacy = await json(await request.post(`${adminPath}/${pluginKey}/${query.old}`, { data: { query: query.legacyQuery } }));
            expect(legacy).toEqual(canonical);
        }
        await json(await request.post(exec(pluginKey, 'source.search'), {
            data: { params: { query: 'Fixture source' }, connection_id: 999999 },
        }), 'plugin.connection_forbidden');
    });

    test('discovers active plugins by capability and book format', async ({ request }) => {
        await signIn(request, 'fixture_admin');
        const { plugins: all } = await json(await request.get(listPath));
        const fixturePlugin = {
            plugin_key: pluginKey,
            name: 'Playwright fixture',
            capabilities: ['metadata.lookup', 'reviews.lookup', 'sources.search'],
            icon: 'mdi-puzzle-outline',
            route: null,
        };
        expect(all).toContainEqual(fixturePlugin);
        const { plugins: metadata } = await json(await request.get(listPath, { params: { capability: 'metadata.lookup' } }));
        expect(metadata).toContainEqual(fixturePlugin);
        expect(metadata.every((item: { capabilities: string[] }) => item.capabilities.includes('metadata.lookup'))).toBe(true);
        const { plugins: unrelated } = await json(await request.get(listPath, { params: { capability: 'metadata.lookup', book_id: 1 } }));
        expect(unrelated).toEqual([]);

        const { plugins: epub } = await json(await request.get(listPath, { params: { capability: 'integrations.tool', book_id: 1 } }));
        expect(epub).toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: 'talebook.tool.epub-beautify' })]));
        expect(epub).not.toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: 'talebook.tool.txt-fixer' })]));
        const { plugins: txt } = await json(await request.get(listPath, { params: { book_id: 2 } }));
        expect(txt).toEqual(expect.arrayContaining([expect.objectContaining({
            plugin_key: 'talebook.tool.txt-fixer', route: '/plugins/txt-fixer',
        })]));
        expect(txt).not.toEqual(expect.arrayContaining([expect.objectContaining({ plugin_key: 'talebook.tool.epub-beautify' })]));
        const { actions } = await json(await request.get(`${readerPath}/tools/book-actions`, { params: { book_id: 1 } }));
        expect(actions).toEqual(epub.filter((item: { route: string | null }) => item.route)
            .map(({ plugin_key, name, icon, route }: { plugin_key: string; name: string; icon: string; route: string }) => ({ plugin_key, name, icon, route })));
        await json(await request.get(listPath, { params: { book_id: 0 } }), 'params.invalid');
        await json(await request.get(listPath, { params: { book_id: 999999 } }), 'book.not_found');
    });

    test('serves book tools and preserves the legacy routes and response shapes', async ({ request }) => {
        await signIn(request, 'fixture_admin');
        const toolsPath = `${readerPath}/tools`;
        const tool = (name: string, action: string) => exec(`talebook.tool.${name}`, `tool.${action}`);
        expect((await json(await request.get(`${toolsPath}/books`, { params: { book_id: 2 } }))).books).toMatchObject([{ id: 2 }]);
        const describe = await json(await request.post(tool('epub-beautify', 'describe'), { data: {} }));
        const legacyPresets = await json(await request.get(`${toolsPath}/epub-beautify/presets`));
        expect(describe.output_modes).toEqual(['new']);
        expect(describe.options.presets.length).toBeGreaterThan(0);
        expect(legacyPresets.presets).toEqual(describe.options.presets);

        const rule = { pattern: '自由', replacement: '世界', use_regex: false };
        const previews = [
            { name: 'text-replace', verb: 'preview', canonical: { book_id: 2, params: rule }, legacy: { book_id: 2, ...rule }, field: 'matches' },
            { name: 'txt-fixer', verb: 'analyze', canonical: { book_id: 2 }, legacy: { book_id: 2 }, field: 'encoding' },
            { name: 'epub-beautify', verb: 'preview', canonical: { book_id: 1 }, legacy: { book_id: 1 }, field: 'analysis' },
        ];
        for (const preview of previews) {
            const result = await json(await request.post(tool(preview.name, 'preview'), { data: preview.canonical }));
            const legacy = await json(await request.post(`${toolsPath}/${preview.name}/${preview.verb}`, { data: preview.legacy }));
            expect(result).toHaveProperty(preview.field);
            expect(legacy[preview.field]).toEqual(result[preview.field]);
        }
        const conversions = [
            { name: 'text-replace', legacy: { book_id: 2, ...rule, suffix: '（Playwright）' } },
            { name: 'txt-fixer', legacy: { book_id: 2, output_mode: 'new' } },
            { name: 'epub-beautify', legacy: { book_id: 1, preset: 'classic', suffix: '（Playwright）' } },
            { name: 'zh-converter', legacy: { book_id: 2, direction: 't2s', output_mode: 'replace', backup: false } },
        ];
        for (const conversion of conversions) {
            const legacy = await json(await request.post(`${toolsPath}/${conversion.name}/run`, { data: conversion.legacy }));
            expect(legacy.output_mode).toBe(conversion.legacy.output_mode === 'replace' ? 'replace' : 'new');
            expect(typeof legacy.book_id).toBe('number');
            expect(legacy).not.toHaveProperty('run_id');
        }
        const result = await json(await request.post(tool('zh-converter', 'run'), { data: { book_id: 2, params: { direction: 's2t' }, output_mode: 'new' } }));
        expect(result).toMatchObject({ output_mode: 'new', direction: 's2t' });
        expect(result.book_id).not.toBe(2);
        expect(result.run_id).toEqual(expect.any(Number));
        expect(result).not.toHaveProperty('path');
        expect(result).not.toHaveProperty('backup_path');
        const detail = await json(await request.get(`${adminPath}/runs/${result.run_id}`));
        expect(detail.run.cursor_after.book_id).toBe(result.book_id);
        expect(detail.run.cursor_after).not.toHaveProperty('backup_path');
        const { runs } = await json(await request.get(`${adminPath}/runs`));
        expect(runs).toEqual(expect.arrayContaining([expect.objectContaining({ action: 'write', status: 'succeeded', cursor_after: expect.objectContaining({ book_id: result.book_id }) })]));
    });

    test('enforces authorization and returns stable error envelopes over HTTP', async ({ request }) => {
        const txtPlugin = 'talebook.tool.txt-fixer';
        const previewUrl = exec(txtPlugin, 'tool.preview');
        await json(await request.post(previewUrl, { data: { book_id: 2 } }), 'user.need_login');
        await json(await request.get(listPath), 'user.need_login');
        await signIn(request, 'fixture_reader');
        await json(await request.get(adminPath), 'permission.not_admin');
        await json(await request.get(listPath, { params: { book_id: 2 } }), 'permission.not_admin');
        for (const action of ['metadata.search', 'source.search', 'review.lookup']) {
            await json(await request.post(exec(pluginKey, action), { data: {} }), 'permission.not_admin');
        }
        await json(await request.post(exec(txtPlugin, 'tool.run'), { data: { book_id: 2 } }), 'permission.not_admin');
        await json(await request.post(`${readerPath}/tools/txt-fixer/run`, { data: { book_id: 2 } }), 'permission.not_admin');
        await json(await request.post(previewUrl, { data: { book_id: 2 } }));
        await json(await request.post(previewUrl, { data: '{', headers: { 'Content-Type': 'application/json' } }), 'plugin.request_invalid');
        await json(await request.post(previewUrl, { data: [] }), 'plugin.request_invalid');
        await json(await request.post(previewUrl, { data: { book_id: true } }), 'plugin.request_invalid');
        await json(await request.post(previewUrl, { data: { book_id: 2, params: [] } }), 'plugin.request_invalid');
        await json(await request.post(previewUrl, { data: { book_id: 2, unknown: true } }), 'plugin.request_invalid');
        await json(await request.post(exec(txtPlugin, 'tool.no_such_action'), { data: {} }), 'plugin.action_not_supported');
        await json(await request.post(exec(pluginKey, 'no_such_feature'), { data: {} }), 'plugin.feature_not_supported');
    });
});
