// https://nuxt.com/docs/api/configuration/nuxt-config
import { readFileSync, mkdirSync, writeFileSync, readdirSync } from 'node:fs'
import { join, resolve } from 'node:path'
import { normalizeBasePath, withBasePath } from './utils/base-path'
import { WAP_MODE_LABEL } from './utils/wap-mode'

const basePath = normalizeBasePath(process.env.TALEBOOK_BASE_PATH || '')

export default defineNuxtConfig({
    vite: { define: { 'import.meta.env.TALEBOOK_BASE_PATH': JSON.stringify(basePath) } },
    compatibilityDate: '2024-04-03',
    devtools: { enabled: true },
    ignore: [
        '**/node_modules/**',
    ],
    modules: [
        'vuetify-nuxt-module',
        '@pinia/nuxt',
        '@nuxtjs/i18n'
    ],
    vuetify: {
        vuetifyOptions: {
            icons: {
                // A pre-create plugin replaces this with the repository-owned
                // SVG registry. `custom` prevents the module from adding a CDN
                // or icon-font stylesheet before that hook runs.
                defaultSet: 'custom',
            },
            theme: {
                defaultTheme: 'light',
                themes: {
                    light: {
                        colors: {
                            primary: '#1976D2',
                        }
                    },
                    dark: {
                        colors: {
                            primary: '#1976D2',
                        }
                    }
                }
            }
        }
    },
    runtimeConfig: {
        api_url: process.env.API_URL || 'http://127.0.0.1:8080',
        public: {
            api_url: process.env.API_URL || 'http://127.0.0.1:8080',
            site_title: process.env.TITLE || 'talebook',
        }
    },
    routeRules: {
        // Main site pages (SSR/dev) must allow the admin-configured site stats
        // scripts: inline snippets injected via textContent and http(s) external
        // scripts allowed by the backend whitelist. Reader pages keep their
        // strict CSP below because they render untrusted EPUB content.
        '/**': {
            headers: {
                'Content-Security-Policy': "script-src 'self' 'unsafe-inline' http: https:; object-src 'none'; base-uri 'self'",
            },
        },
        '/readest/legacy-worker-cleanup.js': {
            headers: {
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'X-Content-Type-Options': 'nosniff',
            },
        },
        '/readest/talebook-launch.html': {
            headers: {
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'X-Content-Type-Options': 'nosniff',
            },
        },
        '/readest/talebook-launch.js': {
            headers: {
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'X-Content-Type-Options': 'nosniff',
            },
        },
        '/readest/sw.js': {
            headers: {
                'Cache-Control': 'no-cache, no-store, must-revalidate',
                'Service-Worker-Allowed': '/',
            },
        },
        '/readest/**': {
            headers: {
                'Content-Security-Policy': "default-src 'self'; script-src 'self' 'wasm-unsafe-eval'; connect-src 'self' data:; img-src 'self' blob: data:; style-src 'self' 'unsafe-inline' blob:; font-src 'self' data:; object-src 'none'; frame-src blob:; worker-src 'self' blob:; base-uri 'none'; form-action 'none'; frame-ancestors 'self'",
                'Cross-Origin-Opener-Policy': 'same-origin',
                'Cross-Origin-Embedder-Policy': 'require-corp',
                'X-Content-Type-Options': 'nosniff',
            },
        },
        '/api/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/api/**' },
        '/get/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/get/**' },
        '/read-comic/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/read-comic/**' },
        '/read-online-comic': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/read-online-comic' },
        '/wap': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/wap' },
        '/wap/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/wap/**' },
        '/books/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/books/**' },
        '/media/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/media/**' },
        '/static/themes/**': { proxy: (process.env.API_URL || 'http://127.0.0.1:8080') + '/static/themes/**' },
    },
    app: {
        baseURL: basePath + "/",
        head: {
            title: 'talebook',
            titleTemplate: '%s | talebook',
            meta: [
                { charset: 'utf-8' },
                { name: 'viewport', content: 'width=device-width, initial-scale=1, maximum-scale=1, user-scalable=no, minimal-ui' },
                { name: 'keywords', content: '在线阅读 电子书 下载 推送 kindle epub mobi' },
                {
                    name: 'description',
                    content: '这是个安静读书的地方。在线阅读Epub/Mobi/Pdf/Azw3等格式的电子书，也支持下载或推送到Kindle设备里',
                },
            ],
            link: [
                { rel: 'shortcut icon', type: 'image/x-icon', href: withBasePath('/logo/favicon.ico', basePath) }
            ],
            script: [
                { type: 'module', src: withBasePath('/readest/legacy-worker-cleanup.js', basePath) }
            ],
            noscript: [
                {
                    tagPosition: 'bodyClose',
                    innerHTML: `<div style="margin:1rem;color:#152638;background:#fff;font:1rem/1.5 sans-serif"><strong>Talebook</strong><p>完整版需要 JavaScript。</p><footer><a style="display:inline-block;min-height:44px;line-height:44px;color:#145ca1" href="${withBasePath('/wap/', basePath)}">${WAP_MODE_LABEL}</a></footer></div>`,
                },
            ]
        }
    },
    devServer: {
        port: 9000,
        host: '0.0.0.0'
    },
    hooks: {
        'nitro:config'(nitroConfig) {
            nitroConfig.hooks ??= {}
            nitroConfig.hooks['prerender:done'] = async () => {
                const publicDir = resolve('.output/public')
                const cacheDir = resolve('node_modules/.cache/nuxt/.nuxt/dist/client/_nuxt')
                // The generated client requests this build-specific path. Mirror it for static hosting.
                let hash = ''
                try {
                    const jsFiles = readdirSync(cacheDir).filter((f: string) => f.endsWith('.js'))
                    for (const file of jsFiles) {
                        const content = readFileSync(join(cacheDir, file), 'utf8')
                        const match = content.match(/_i18n\/([A-Za-z0-9_-]+)\//)
                        if (match) { hash = match[1]; break }
                    }
                } catch { }
                if (!hash) return
                const langDir = resolve('i18n/locales')
                for (const locale of ['zh-CN', 'en-US', 'ru-RU']) {
                    const outDir = join(publicDir, '_i18n', hash, locale)
                    mkdirSync(outDir, { recursive: true })
                    const messages = JSON.parse(readFileSync(join(langDir, `${locale}.json`), 'utf8'))
                    writeFileSync(join(outDir, 'messages.json'), JSON.stringify({ [locale]: messages }))
                }
            }
        }
    },
    nitro: {
        prerender: {
            crawlLinks: false,
            failOnError: false,
        }
    },
    
    i18n: {
        // 策略配置
        strategy: 'no_prefix', // 使用 cookie 管理语言，不添加路径前缀
        defaultLocale: 'zh-CN', // 默认语言
        locales: [
            {
                code: 'zh-CN',
                name: '简体中文',
                iso: 'zh-CN',
                file: 'zh-CN.json'
            },
            {
                code: 'en-US',
                name: 'English (US)',
                iso: 'en-US',
                file: 'en-US.json'
            },
            {
                code: 'ru-RU',
                name: 'Русский',
                iso: 'ru-RU',
                file: 'ru-RU.json'
            }
        ],
        
        // 语言文件目录 - 相对于i18n/locales/目录
        langDir: 'locales/',
        
        // 由 ui-language 插件解析优先级，避免自动选择被记录为读者偏好。
        detectBrowserLanguage: false,
        
        // Vue I18n 配置
        vueI18n: './i18n.config.ts',
        // SPA 静态托管需要把语言包输出到 _i18n 下，启用模块自带的预渲染。
        experimental: {
            prerenderMessages: true
        }
    }
});
