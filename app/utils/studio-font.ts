import { withBasePath } from './base-path';

/** Studio shell font ships from `public/studio/`; keep its URL deployment-relative. */
export const STUDIO_FONT_PATH = '/studio/design-693b77d4f3.woff2';

export function studioFontUrl(basePath?: string) {
    return withBasePath(STUDIO_FONT_PATH, basePath);
}

export function studioFontFaceCss(basePath?: string) {
    return `@font-face { font-family: StudioInter; src: url('${studioFontUrl(basePath)}') format('woff2'); font-weight: 100 900; font-display: swap; }`;
}
