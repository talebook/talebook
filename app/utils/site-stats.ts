// 站点统计脚本的浏览器端解析与注入。
// 服务端已经按白名单校验过代码（只允许 script 片段），这里只做 DOM 操作。

export interface SiteStatsScript {
    attrs: Record<string, string | null>;
    content: string;
}

export interface SiteStatsConfig {
    enabled?: boolean;
    code?: string;
}

const SCRIPT_TAG_RE = /<script\b([^>]*)>([\s\S]*?)<\/script>/g;
const ATTR_TOKEN_RE = /([a-zA-Z_:][-a-zA-Z0-9_:.]*)\s*(?:=\s*("[^"]*"|'[^']*'|[^\s>]+))?/g;

function parseAttrs(text: string): Record<string, string | null> {
    const attrs: Record<string, string | null> = {};
    for (const match of text.matchAll(ATTR_TOKEN_RE)) {
        const name = match[1];
        if (!name || Object.prototype.hasOwnProperty.call(attrs, name)) {
            continue;
        }
        if (match[2] !== undefined) {
            let value: string = match[2];
            if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
                value = value.slice(1, -1);
            }
            attrs[name] = value;
        } else {
            attrs[name] = null;
        }
    }
    return attrs;
}

// 解析代码，返回各 script 片段（attrs 与内容）。服务端已校验，这里只做轻量提取。
export function parseSiteStatsCode(code: string): SiteStatsScript[] {
    const scripts: SiteStatsScript[] = [];
    for (const match of code.matchAll(SCRIPT_TAG_RE)) {
        scripts.push({ attrs: parseAttrs(match[1]), content: match[2] });
    }
    return scripts;
}

export function countSiteStatsScripts(code: string): number {
    return parseSiteStatsCode(code).length;
}

// 根据解析结果创建尚未插入 DOM 的 script 元素。
export function createSiteStatsScriptElements(code: string): HTMLScriptElement[] {
    const elements: HTMLScriptElement[] = [];
    for (const script of parseSiteStatsCode(code)) {
        const el = document.createElement('script');
        for (const [name, value] of Object.entries(script.attrs)) {
            if (value === null || value === undefined) {
                el.setAttribute(name, '');
            } else {
                el.setAttribute(name, value);
            }
        }
        // 内联脚本只通过 textContent 注入内容，不经 HTML 解析；
        // 带 src 的脚本只加载外部资源。
        if (!Object.prototype.hasOwnProperty.call(script.attrs, 'src')) {
            el.textContent = script.content;
        }
        elements.push(el);
    }
    return elements;
}

// 已注入的 script 元素；applySiteStatsConfig 会先清理旧元素再按最新配置注入。
const injectedElements = new Set<HTMLElement>();

// 按公开配置（{enabled, code}）应用站点统计脚本：关闭或 enabled 不是 true 时清理旧脚本。
export function applySiteStatsConfig(config: SiteStatsConfig | null, target: ParentNode = document.body): HTMLScriptElement[] {
    for (const el of injectedElements) {
        el.remove();
    }
    injectedElements.clear();
    if (!config || config.enabled !== true) {
        return [];
    }
    const code = typeof config.code === 'string' ? config.code : '';
    const elements: HTMLScriptElement[] = [];
    for (const el of createSiteStatsScriptElements(code)) {
        target.appendChild(el);
        injectedElements.add(el);
        elements.push(el);
    }
    return elements;
}
