import { useI18n } from '#i18n';

export function useSiteLocaleOptions() {
    const { locales, t } = useI18n();
    return computed(() => [
        { text: t('common.followBrowserLanguage'), value: '' },
        ...locales.value.map(({ code, name }) => ({ text: name, value: code })),
    ]);
}
