import { decodeHTML } from 'entities';
import {
    DOCUMENT_NODE,
    ELEMENT_NODE,
    TEXT_NODE,
    parse,
    type Node,
} from 'ultrahtml';

const ALLOWED_TAGS = new Set([
    'p',
    'br',
    'strong',
    'em',
    'b',
    'i',
    'u',
    's',
    'small',
    'sub',
    'sup',
    'blockquote',
    'ul',
    'ol',
    'li',
    'dl',
    'dt',
    'dd',
    'h1',
    'h2',
    'h3',
    'h4',
    'h5',
    'h6',
    'div',
    'span',
    'hr',
    'pre',
    'code',
    'a',
    'table',
    'thead',
    'tbody',
    'tfoot',
    'tr',
    'th',
    'td',
    'caption',
    'colgroup',
    'col',
]);

// 整体丢弃标签及其子节点，避免危险标签内的文本或嵌套内容残留。
const DROP_SUBTREE_TAGS = new Set([
    'script',
    'style',
    'iframe',
    'object',
    'embed',
    'applet',
    'svg',
    'math',
    'template',
    'noscript',
    'form',
    'input',
    'button',
    'select',
    'textarea',
    'option',
    'optgroup',
    'link',
    'meta',
    'base',
    'title',
    'head',
    'frame',
    'frameset',
    'video',
    'audio',
    'source',
    'track',
    'canvas',
    'img',
    'picture',
    'portal',
    'marquee',
]);

const VOID_TAGS = new Set(['br', 'hr', 'col']);

const ALLOWED_ATTRIBUTES: Record<string, ReadonlySet<string>> = {
    a: new Set(['href']),
};

function escapeHtml(value: string): string {
    return value
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

function decodeEntities(value: string): string {
    try {
        return decodeHTML(value);
    } catch {
        return value;
    }
}

function safeHref(value: string): string | null {
    const href = value.trim();
    if (!href || /[\u0000-\u001f\u007f]/.test(href)) return null;
    try {
        const url = new URL(href);
        if (url.protocol !== 'http:' && url.protocol !== 'https:') return null;
        if (!url.hostname) return null;
    } catch {
        return null;
    }
    return href;
}

function serializeNode(node: Node): string {
    if (node.type === TEXT_NODE) {
        return escapeHtml(decodeEntities(String(node.value ?? '')));
    }
    if (node.type === DOCUMENT_NODE) {
        return (node.children || []).map(serializeNode).join('');
    }
    if (node.type !== ELEMENT_NODE) return '';

    const name = String(node.name || '').toLowerCase();
    if (!name || DROP_SUBTREE_TAGS.has(name)) return '';

    const children = (node.children || []).map(serializeNode).join('');
    if (!ALLOWED_TAGS.has(name)) return children;

    const allowed = ALLOWED_ATTRIBUTES[name];
    let attributes = '';
    let hasHref = false;
    for (const [rawKey, rawValue] of Object.entries(node.attributes || {})) {
        const key = rawKey.toLowerCase();
        if (!allowed?.has(key)) continue;
        if (key !== 'href') continue;
        const href = safeHref(decodeEntities(String(rawValue ?? '')));
        if (!href) continue;
        attributes += ` href="${escapeHtml(href)}" rel="noopener noreferrer nofollow"`;
        hasHref = true;
    }

    if (name === 'a' && !hasHref) return children;
    if (VOID_TAGS.has(name)) return `<${name}${attributes}>`;
    return `<${name}${attributes}>${children}</${name}>`;
}

/** 仅保留白名单标签与安全链接，供书库简介的 v-html 渲染使用。 */
export function sanitizeBookComments(comments: unknown): string {
    if (typeof comments !== 'string' || !comments.trim()) return '';
    try {
        return serializeNode(parse(comments) as Node);
    } catch {
        return escapeHtml(comments);
    }
}
