import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';
import { STUDIO_FONT_PATH, studioFontFaceCss, studioFontUrl } from '../../utils/studio-font';

describe('studio font resource', () => {
    it('keeps the root deployment URL unchanged', () => {
        expect(studioFontUrl('')).toBe('/studio/design-693b77d4f3.woff2');
        expect(studioFontFaceCss('')).toContain("url('/studio/design-693b77d4f3.woff2')");
    });

    it.each(['/shelf', '/team/books', '/shelf/'])('prefixes the font with base path %s once', basePath => {
        const expected = `/shelf/studio/design-693b77d4f3.woff2`.replace('/shelf', basePath.replace(/\/$/, ''));
        expect(studioFontUrl(basePath)).toBe(expected);
        const css = studioFontFaceCss(basePath);
        expect(css).toContain(`url('${expected}')`);
        expect(css).not.toContain("url('/studio/");
    });

    it('renders the studio shelf font-face through the base-path helper', () => {
        const page = readFileSync(resolve(process.cwd(), 'pages/audio-studio/index.vue'), 'utf8');
        expect(page).toContain('studioFontFaceCss()');
        expect(page).not.toContain(`url('${STUDIO_FONT_PATH}')`);
    });
});
