import { readdirSync, readFileSync } from 'node:fs';
import { extname, join, relative, resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const appRoot = process.cwd();
const localeNames = ['zh-CN', 'en-US', 'ru-RU'] as const;
type LocaleName = (typeof localeNames)[number];

const sourceExtensions = new Set(['.vue', '.js', '.ts']);
const excludedDirectories = new Set([
    'node_modules',
    '.nuxt',
    '.output',
    'dist',
    'coverage',
    'test-results',
    'playwright-report',
    'public',
    'test',
    'tests',
]);

// Dynamic keys cannot be resolved statically. Every dynamic pattern in the
// codebase must match one of these prefixes, and each prefix must resolve to
// at least one translated key in every locale.
const dynamicKeyPrefixes = [
    'book.explore.dimension.',
    'admin.imports.email.errors.',
    'admin.reviews.status.',
    'reviews.status.',
    'annotationMerge.',
    'annotationMerge.runStats.',
    'audiobook.chapterStatus_',
    'audiobook.connection_',
    'audiobook.editionAction_',
    'audiobook.editionStatus_',
    'audiobook.generationStage_',
    'audiobook.generationState_',
    'audiobook.phase_',
    'audiobook.planPhase_',
    'audiobook.planStatus_',
    'audiobook.status_',
    'audiobook.waitReason_',
    'bookTools.epubRepair.',
    'bookTools.zhConverter.directions.',
    'bookVersions.types.',
    'booksource.config_',
    'brs.',
    'messages.titles.',
    'messages.uploadStatus.',
    'network.status.',
    'pluginManagement.access_',
    'pluginManagement.action_',
    'pluginManagement.health_',
    'pluginManagement.item_',
    'pluginManagement.preview_',
    'pluginManagement.run_',
    'searchAdvanced.fields.',
    'share.state.',
    'upgrade.error.',
    'upgrade.manageBody.',
    'upgrade.manageConfirm.',
    'upgrade.manageTitle.',
    'upgrade.managed.',
    'upgrade.phase.',
];

const keyPattern = /^[a-z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+)+$/;
const callPattern = /(^|[^A-Za-z0-9_$])(?:\$i18n\.t|\$t|i18n\.t|te|tm|t)\(/g;

function readLocale(name: LocaleName): Record<string, unknown> {
    return JSON.parse(readFileSync(resolve(appRoot, `i18n/locales/${name}.json`), 'utf8'));
}

function flatten(value: Record<string, unknown>, prefix = ''): Record<string, string> {
    return Object.fromEntries(Object.entries(value).flatMap(([key, item]) => {
        const path = prefix ? `${prefix}.${key}` : key;
        return typeof item === 'string'
            ? [[path, item]]
            : Object.entries(flatten(item as Record<string, unknown>, path));
    }));
}

function sourceFiles(directory: string): string[] {
    return readdirSync(directory, { withFileTypes: true }).flatMap(entry => {
        if (entry.isDirectory()) {
            return excludedDirectories.has(entry.name) ? [] : sourceFiles(join(directory, entry.name));
        }
        return sourceExtensions.has(extname(entry.name)) ? [join(directory, entry.name)] : [];
    });
}

function readFirstArgument(source: string, start: number): string {
    let quote: string | null = null;
    let paren = 0;
    let bracket = 0;
    let brace = 0;
    for (let index = start; index < source.length; index++) {
        const char = source[index];
        if (quote) {
            if (char === '\\') {
                index++;
                continue;
            }
            if (char === quote) quote = null;
            continue;
        }
        if (char === "'" || char === '"' || char === '`') {
            quote = char;
            continue;
        }
        if (char === '(') {
            paren++;
            continue;
        }
        if (char === ')') {
            if (paren === 0 && bracket === 0 && brace === 0) return source.slice(start, index);
            paren--;
            continue;
        }
        if (char === '[') {
            bracket++;
            continue;
        }
        if (char === ']') {
            bracket--;
            continue;
        }
        if (char === '{') {
            brace++;
            continue;
        }
        if (char === '}') {
            brace--;
            continue;
        }
        if (char === ',' && paren === 0 && bracket === 0 && brace === 0) return source.slice(start, index);
    }
    return source.slice(start);
}

function addUsage(target: Map<string, Set<string>>, key: string, file: string) {
    const files = target.get(key) ?? new Set<string>();
    files.add(file);
    target.set(key, files);
}

function scanSource() {
    const staticKeys = new Map<string, Set<string>>();
    const dynamicPrefixes = new Map<string, Set<string>>();

    for (const file of sourceFiles(appRoot)) {
        const source = readFileSync(file, 'utf8');
        const relativePath = relative(appRoot, file).replaceAll('\\', '/');

        for (const match of source.matchAll(callPattern)) {
            const argument = readFirstArgument(source, match.index! + match[0].length).trim();

            const literal = argument.match(/^(['"])([^'"]*)\1$/);
            if (literal) {
                if (keyPattern.test(literal[2])) addUsage(staticKeys, literal[2], relativePath);
                continue;
            }

            if (/^`[^`]*`$/.test(argument)) {
                const inner = argument.slice(1, -1);
                if (inner.includes('${')) {
                    addUsage(dynamicPrefixes, inner.slice(0, inner.indexOf('${')), relativePath);
                } else if (keyPattern.test(inner)) {
                    addUsage(staticKeys, inner, relativePath);
                }
                continue;
            }

            if (/^`[^`]*\$\{/.test(argument)) {
                const inner = argument.slice(1);
                addUsage(dynamicPrefixes, inner.slice(0, inner.indexOf('${')), relativePath);
                continue;
            }

            for (const usage of argument.matchAll(/(['"])([a-z][A-Za-z0-9]*(?:\.[A-Za-z0-9_]+)+)\1/g)) {
                addUsage(staticKeys, usage[2], relativePath);
            }
            const concatenatedPrefix = argument.match(/^(['"])([a-z][A-Za-z0-9_.]*\.)\1\s*\+/);
            if (concatenatedPrefix) addUsage(dynamicPrefixes, concatenatedPrefix[2], relativePath);
        }

        for (const match of source.matchAll(/keypath=(['"])([A-Za-z0-9_.]+)\1/g)) {
            if (keyPattern.test(match[2])) addUsage(staticKeys, match[2], relativePath);
        }
    }

    return { staticKeys, dynamicPrefixes };
}

describe('i18n locale keys', () => {
    const locales = Object.fromEntries(localeNames.map(name => [name, flatten(readLocale(name))])) as Record<LocaleName, Record<string, string>>;

    it('keeps the three locale catalogs in sync', () => {
        const reference = Object.keys(locales['zh-CN']);
        for (const name of localeNames) {
            const keys = new Set(Object.keys(locales[name]));
            const missing = reference.filter(key => !keys.has(key));
            const extra = [...keys].filter(key => !(key in locales['zh-CN']));
            expect({ missing, extra }, name).toEqual({ missing: [], extra: [] });
        }
    });

    it('defines every statically referenced t() key in every locale', () => {
        const { staticKeys } = scanSource();
        const missing = Object.fromEntries(localeNames.map(name => [
            name,
            [...staticKeys.keys()].filter(key => !(key in locales[name])).sort(),
        ]));
        expect(missing).toEqual({ 'zh-CN': [], 'en-US': [], 'ru-RU': [] });
    });

    // These components construct a local key before calling t(key).
    it('keeps annotation and plugin field labels in every locale', () => {
        const groups = {
            'annotations.sources.': ['talebook', 'weread', 'calibre', 'brs', 'moke', 'readest'],
            'annotations.types.': ['highlight', 'note', 'bookmark', 'chapter_comment'],
            'pluginManagement.field_': [
                'target_library', 'formats', 'endpoint', 'allowed_hosts', 'path', 'binary_path',
                'output_format', 'source', 'locale', 'image_quality', 'content_rating', 'timeout_seconds',
                'recursive', 'api_url', 'api_key', 'model', 'use_thinking', 'username', 'password',
                'token', 'book_map', 'chapter_map', 'segment_map',
            ],
        };
        for (const [prefix, suffixes] of Object.entries(groups)) {
            for (const name of localeNames) {
                const missing = suffixes.filter(suffix => !locales[name][prefix + suffix]);
                expect(missing, name + ' ' + prefix).toEqual([]);
            }
        }
    });

    it('only uses documented dynamic key patterns and keeps them translated', () => {
        const { dynamicPrefixes } = scanSource();
        const allowed = new Set(dynamicKeyPrefixes);
        const unknown = [...dynamicPrefixes.keys()].filter(prefix => !allowed.has(prefix)).sort();
        expect(unknown).toEqual([]);

        for (const prefix of dynamicKeyPrefixes) {
            for (const name of localeNames) {
                const translated = Object.keys(locales[name]).some(key => key.startsWith(prefix));
                expect(translated, `${name} should translate keys with prefix ${prefix}`).toBe(true);
            }
        }
    });
});
