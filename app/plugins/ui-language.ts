export default defineNuxtPlugin({
    name: 'talebook:ui-language',
    dependsOn: ['i18n:plugin:route-locale-detect'],
    async setup(nuxtApp) {
        const { $i18n, $backend } = nuxtApp;
        if (!$i18n) return;

        useHead({ htmlAttrs: { lang: $i18n.locale } });
        const preference = useCookie<string | null>('i18n_redirected', {
            path: '/',
            sameSite: 'lax',
            maxAge: 60 * 60 * 24 * 365,
        });
        const resolvedOnServer = useState('site-locale-resolved', () => false);
        const isSupported = (value: unknown): value is typeof $i18n.locale.value =>
            $i18n.localeCodes.value.some(code => code === value);

        async function applyInitialLocale() {
            let locale = preference.value;
            if (!isSupported(locale)) {
                const config = await $backend('/site/locale', { silent: true }).catch(() => null);
                locale = config?.site_default_locale;
            }
            if (!isSupported(locale)) {
                locale = $i18n.getBrowserLocale() || $i18n.defaultLocale;
            }
            if (locale && locale !== $i18n.locale.value) {
                await $i18n.setLocale(locale);
            }
        }

        async function selectLocale(locale: string) {
            if (!isSupported(locale)) return;
            preference.value = locale;
            await $i18n.setLocale(locale);
        }

        if (!import.meta.prerender && !resolvedOnServer.value) {
            if (import.meta.client && nuxtApp.payload.serverRendered) {
                // Hydrate static HTML before applying this deployment's locale.
                nuxtApp.hook('app:mounted', applyInitialLocale);
            } else {
                await applyInitialLocale();
                if (import.meta.server) resolvedOnServer.value = true;
            }
        }

        return { provide: { selectLocale } };
    },
});
