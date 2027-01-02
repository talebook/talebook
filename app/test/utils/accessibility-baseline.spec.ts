import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const appRoot = process.cwd();

describe('accessibility baseline configuration', () => {
    it('does not block browser zoom in the app viewport metadata', () => {
        const config = readFileSync(resolve(appRoot, 'nuxt.config.ts'), 'utf8');
        const viewport = config.match(/\{\s*name:\s*'viewport',\s*content:\s*'([^']+)'/);
        expect(viewport?.[1]).toBe('width=device-width, initial-scale=1');
        expect(config).not.toContain('user-scalable=no');
        expect(config).not.toContain('maximum-scale=1');
    });

    it('ships a global visible focus style instead of relying on browser defaults alone', () => {
        const app = readFileSync(resolve(appRoot, 'app.vue'), 'utf8');
        expect(app).toContain(':focus-visible');
        expect(app).toContain('outline: 3px solid rgb(var(--v-theme-primary))');
    });

    it('translates the skip-to-content label in all three locales', () => {
        for (const locale of ['zh-CN', 'en-US', 'ru-RU']) {
            const messages = JSON.parse(readFileSync(resolve(appRoot, `i18n/locales/${locale}.json`), 'utf8'));
            expect(messages.accessibility?.skipToContent, locale).toBeTruthy();
        }
    });
});
