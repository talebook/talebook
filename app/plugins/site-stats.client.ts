import { applySiteStatsConfig } from '@/utils/site-stats';

// 前台页面加载后注入管理员配置的统计脚本，只在浏览器端执行（.client 插件）。
// 配置变更或关闭时清理旧脚本并按最新配置重新注入。
export default defineNuxtPlugin({
    name: 'talebook:site-stats',
    setup(nuxtApp) {
        const { $backend } = nuxtApp;
        // 防抖旧响应：配置刷新以最新响应为准，避免旧配置覆盖新配置。
        let seq = 0;

        async function refresh() {
            const id = ++seq;
            try {
                const rsp = await $backend('/site_stats', { silent: true });
                if (id !== seq) {
                    return;
                }
                if (rsp && rsp.err === 'ok') {
                    applySiteStatsConfig(rsp);
                }
            } catch {
                // 公开配置接口不可用时保持默认（不注入任何脚本）。
            }
        }

        window.addEventListener('talebook:site-stats-refresh', refresh);
        refresh();
        return {};
    },
});
