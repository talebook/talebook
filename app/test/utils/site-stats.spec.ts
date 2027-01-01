import { beforeEach, describe, expect, it } from 'vitest';
import {
    applySiteStatsConfig,
    countSiteStatsScripts,
    createSiteStatsScriptElements,
    parseSiteStatsCode,
} from '@/utils/site-stats';

const INLINE = '<script type="text/javascript">window.__stats = 1;</script>';
const EXTERNAL = '<script async src="https://stats.example/script.js"></script>';

describe('site-stats 解析', () => {
    beforeEach(() => {
        document.body.innerHTML = '';
    });

    it('解析多个脚本及其属性', () => {
        const code = `${INLINE}\n${EXTERNAL}`;
        const scripts = parseSiteStatsCode(code);
        expect(scripts).toHaveLength(2);
        expect(scripts[0].attrs.type).toBe('text/javascript');
        expect(scripts[0].content).toBe('window.__stats = 1;');
        expect(scripts[1].attrs.src).toBe('https://stats.example/script.js');
        expect(scripts[1].attrs.async).toBeNull();
    });

    it('统计脚本数量', () => {
        expect(countSiteStatsScripts('')).toBe(0);
        expect(countSiteStatsScripts(INLINE)).toBe(1);
        expect(countSiteStatsScripts(`${INLINE}${EXTERNAL}`)).toBe(2);
    });

    it('通过 textContent 写入内联脚本，外部脚本只设置 src', () => {
        const [inline] = createSiteStatsScriptElements(INLINE);
        expect(inline.tagName).toBe('SCRIPT');
        expect(inline.getAttribute('type')).toBe('text/javascript');
        expect(inline.textContent).toBe('window.__stats = 1;');
        expect(inline.children).toHaveLength(0);

        const [external] = createSiteStatsScriptElements(EXTERNAL);
        expect(external.getAttribute('src')).toBe('https://stats.example/script.js');
        expect(external.hasAttribute('async')).toBe(true);
        expect(external.textContent).toBe('');
    });

    it('脚本内容里的比较符号不会被当成 HTML', () => {
        const code = '<script>if (1 < 2) { window.__ok = true; }</script>';
        const [el] = createSiteStatsScriptElements(code);
        expect(el.textContent).toBe('if (1 < 2) { window.__ok = true; }');
    });
});

describe('site-stats 注入与清理', () => {
    beforeEach(() => {
        document.body.innerHTML = '';
    });

    it('启用后注入脚本且只注入一次', () => {
        applySiteStatsConfig({ enabled: true, code: INLINE });
        expect(document.body.querySelectorAll('script')).toHaveLength(1);

        // 再次应用同一配置（例如路由切换后重新刷新）不会重复注入。
        applySiteStatsConfig({ enabled: true, code: INLINE });
        expect(document.body.querySelectorAll('script')).toHaveLength(1);
    });

    it('配置变更后替换为最新脚本', () => {
        applySiteStatsConfig({ enabled: true, code: INLINE });
        const updated = '<script>window.__stats = 2;</script>';
        applySiteStatsConfig({ enabled: true, code: updated });

        const scripts = document.body.querySelectorAll('script');
        expect(scripts).toHaveLength(1);
        expect(scripts[0].textContent).toBe('window.__stats = 2;');
    });

    it('关闭后移除已注入的脚本', () => {
        const twoInline = '<script>window.__a = 1;</script>\n<script>window.__b = 2;</script>';
        applySiteStatsConfig({ enabled: true, code: twoInline });
        expect(document.body.querySelectorAll('script')).toHaveLength(2);

        applySiteStatsConfig({ enabled: false, code: twoInline });
        expect(document.body.querySelectorAll('script')).toHaveLength(0);
    });

    it('配置为空或 enabled 不是 true 时不注入并清理旧脚本', () => {
        applySiteStatsConfig({ enabled: true, code: INLINE });
        applySiteStatsConfig(null);
        expect(document.body.querySelectorAll('script')).toHaveLength(0);

        applySiteStatsConfig({ enabled: true, code: '' });
        expect(document.body.querySelectorAll('script')).toHaveLength(0);

        applySiteStatsConfig({ enabled: 'true' as unknown as boolean, code: INLINE });
        expect(document.body.querySelectorAll('script')).toHaveLength(0);
    });

    it('重新开启后注入最新脚本', () => {
        applySiteStatsConfig({ enabled: true, code: INLINE });
        applySiteStatsConfig({ enabled: false, code: '' });
        expect(document.body.querySelectorAll('script')).toHaveLength(0);

        applySiteStatsConfig({ enabled: true, code: updatedCode() });
        const scripts = document.body.querySelectorAll('script');
        expect(scripts).toHaveLength(1);
        expect(scripts[0].textContent).toBe('window.__stats = 3;');
    });
});

function updatedCode() {
    return '<script>window.__stats = 3;</script>';
}
