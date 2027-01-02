<template>
    <div :class="['tb-theme-header', `tb-theme-${variant}`, modeClass]">
        <v-app-bar
            class="tb-theme-appbar"
            :density="isMinimal ? 'default' : 'compact'"
            :order="0"
            :height="isMinimal ? 44 : undefined"
            :elevation="isMinimal ? 0 : 1"
        >
            <div class="tb-theme-brand-group">
                <v-btn
                    icon
                    class="tb-theme-nav-toggle"
                    :aria-label="t('navigation.toggle')"
                    :aria-expanded="sidebar && !rail"
                    @click.stop="toggleDrawer"
                >
                    <v-icon>
                        mdi-menu
                    </v-icon>
                </v-btn>

                <button
                    class="tb-theme-brand"
                    type="button"
                    :title="store.sys.title"
                    @click="router.push('/')"
                >
                    <span class="tb-theme-brand-mark">{{ brandMark }}</span>
                    <span class="tb-theme-brand-title">{{ store.sys.title }}</span>
                </button>
            </div>

            <v-spacer />

            <HeaderSearch
                v-if="display.smAndUp.value"
                v-slot="{ inputProps, submitOriginal }"
                v-model="search"
                class="tb-theme-search"
                :label="t('common.search')"
                :field="activeSearchCategory"
            >
                <div
                    v-if="isMinimal"
                    class="tb-theme-hn-search"
                >
                    <input
                        v-bind="inputProps"
                        v-model="search"
                        type="search"
                    >
                    <button
                        type="button"
                        @click="submitOriginal"
                    >
                        {{ t('common.search') }}
                    </button>
                </div>
                <v-text-field
                    v-else
                    v-bind="inputProps"
                    v-model="search"
                    class="tb-theme-search-field"
                    density="compact"
                    hide-details
                    :label="t('common.search')"
                    :prepend-inner-icon="isLightGray ? undefined : 'mdi-magnify'"
                    :variant="isLightGray ? 'solo-inverted' : 'solo'"
                >
                    <template
                        v-if="isLightGray"
                        #prepend-inner
                    >
                        <v-menu content-class="tb-theme-search-menu">
                            <template #activator="{ props: menuProps }">
                                <v-btn
                                    v-bind="menuProps"
                                    class="tb-theme-search-category"
                                    size="x-small"
                                    variant="text"
                                    :aria-label="activeSearchCategoryLabel"
                                >
                                    {{ activeSearchCategoryLabel }}
                                </v-btn>
                            </template>
                            <v-list density="compact">
                                <v-list-item
                                    v-for="category in searchCategories"
                                    :key="category.value"
                                    :active="category.value === searchCategory"
                                    @click="searchCategory = category.value"
                                >
                                    <v-list-item-title>{{ category.label }}</v-list-item-title>
                                </v-list-item>
                            </v-list>
                        </v-menu>
                    </template>
                </v-text-field>
            </HeaderSearch>

            <v-btn
                v-if="!display.smAndUp.value"
                icon
                class="tb-theme-icon"
                :aria-label="t('common.search')"
                :aria-expanded="mobileSearch"
                @click="toggleMobileSearch"
            >
                <v-icon>mdi-magnify</v-icon>
            </v-btn>
            <v-btn
                v-if="display.mdAndUp.value"
                icon
                class="tb-theme-icon"
                :aria-label="t('navigation.switchTheme')"
                @click="store.toggleTheme"
            >
                <v-icon>{{ store.theme === 'light' ? 'mdi-weather-night' : 'mdi-weather-sunny' }}</v-icon>
            </v-btn>
            <v-menu v-if="display.mdAndUp.value">
                <template #activator="{ props }">
                    <v-btn
                        :aria-label="t('book.language')"
                        v-bind="props"
                        icon
                        class="tb-theme-icon"
                    >
                        <v-icon>mdi-translate</v-icon>
                    </v-btn>
                </template>
                <v-list density="compact">
                    <v-list-item
                        v-for="localeItem in locales"
                        :key="localeItem.code"
                        :active="localeItem.code === locale"
                        @click="$selectLocale(localeItem.code)"
                    >
                        <template #prepend>
                            <v-icon>{{ localeItem.code === locale ? 'mdi-check' : 'mdi-translate' }}</v-icon>
                        </template>
                        <v-list-item-title>{{ localeItem.name }}</v-list-item-title>
                    </v-list-item>
                </v-list>
            </v-menu>
            <v-menu v-if="store.user.is_login">
                <template #activator="{ props }">
                    <v-btn
                        v-bind="props"
                        class="tb-theme-user"
                        :aria-label="t('messages.userCenter')"
                        variant="text"
                    >
                        <v-avatar
                            size="28"
                            :image="store.user.avatar"
                        />
                        <span v-if="display.mdAndUp.value">{{ store.user.nickname }}</span>
                    </v-btn>
                </template>
                <v-list density="compact">
                    <v-list-item
                        to="/me/account"
                        :title="t('messages.userCenter')"
                        prepend-icon="mdi-account-box"
                    />
                    <v-list-item
                        to="/me/history"
                        :title="t('messages.readingHistory')"
                        prepend-icon="mdi-history"
                    />
                    <v-list-item
                        to="/me/plugins"
                        :title="t('pluginManagement.personalPluginsNavigation')"
                        prepend-icon="mdi-power-plug-outline"
                    />
                    <v-list-item
                        v-if="store.user.is_admin"
                        to="/admin/settings"
                        :title="t('messages.adminEntry')"
                        prepend-icon="mdi-console"
                    />
                    <v-divider />
                    <v-list-item
                        to="/logout"
                        :title="t('messages.logout')"
                        prepend-icon="mdi-exit-to-app"
                    />
                </v-list>
            </v-menu>
            <v-btn
                v-else
                class="tb-theme-login"
                data-testid="header-login"
                variant="flat"
                @click="store.openLoginPrompt()"
            >
                {{ t('messages.pleaseLogin') }}
            </v-btn>

            <template
                v-if="mobileSearch && display.xs.value"
                #extension
            >
                <HeaderSearch
                    ref="mobileSearchForm"
                    v-slot="{ inputProps }"
                    v-model="search"
                    class="tb-theme-mobile-search"
                    :field="activeSearchCategory"
                    :label="t('common.search')"
                    mobile
                >
                    <v-text-field
                        v-bind="inputProps"
                        v-model="search"
                        density="compact"
                        hide-details
                        prepend-inner-icon="mdi-magnify"
                        :label="t('common.search')"
                        variant="solo"
                    />
                </HeaderSearch>
            </template>
        </v-app-bar>

        <v-navigation-drawer
            v-model="sidebar"
            :rail="rail"
            class="tb-theme-drawer"
            :order="2"
            mobile-breakpoint="md"
            :width="drawerWidth"
        >
            <NavigationRail
                v-if="rail"
                :items="navItems"
            />
            <v-list
                v-else
                v-model:opened="openedGroups"
                class="tb-theme-drawer__list"
                density="compact"
            >
                <template
                    v-for="item in navItems"
                    :key="item.key"
                >
                    <v-list-subheader v-if="item.heading">
                        {{ item.heading }}
                    </v-list-subheader>
                    <v-list-group
                        v-else-if="item.groups"
                        :value="item.key"
                    >
                        <template #activator="{ props }">
                            <v-list-item
                                v-bind="props"
                                :prepend-icon="isMinimal ? undefined : item.icon"
                                :title="item.text"
                            />
                        </template>
                        <v-list-item
                            v-for="link in item.groups"
                            :key="link.href"
                            :to="link.href"
                            :active="isPrimaryNavigationItemActive(link, route.path)"
                            :title="link.text"
                            :prepend-icon="isMinimal ? undefined : link.icon"
                        />
                    </v-list-group>
                    <div
                        v-else-if="item.links"
                        class="tb-theme-link-grid"
                    >
                        <v-list-item
                            v-for="link in item.links"
                            :key="link.href || link.text"
                            :to="item.target ? undefined : link.href"
                            :href="item.target ? link.href : undefined"
                            :target="item.target"
                            :title="link.text"
                            :prepend-icon="isMinimal ? undefined : link.icon"
                        />
                    </div>
                    <v-list-item
                        v-else
                        :to="item.href || undefined"
                        :active="isPrimaryNavigationItemActive(item, route.path)"
                        :title="item.text"
                        :prepend-icon="isMinimal ? undefined : item.icon"
                    >
                        <template
                            v-if="item.badge || item.count"
                            #append
                        >
                            <v-chip
                                size="x-small"
                                :color="item.badge ? 'amber-darken-3' : undefined"
                                :variant="item.badge ? 'tonal' : 'outlined'"
                                :data-testid="item.badge ? 'audiobook-nav-beta' : undefined"
                            >
                                {{ item.badge || item.count }}
                            </v-chip>
                        </template>
                    </v-list-item>
                </template>
            </v-list>
            <HeaderDrawerControls v-if="!display.mdAndUp.value" />
            <SidebarHelpMenu />
        </v-navigation-drawer>
    </div>
</template>

<script setup>
import { computed, nextTick, ref } from 'vue';
import { useDisplay } from 'vuetify';
import { useMainStore } from '@/stores/main';
import { isManagementNavigationPath, isPrimaryNavigationItemActive, useNavigationDrawer, usePrimaryNavigation } from '@/composables/usePrimaryNavigation';
import NavigationRail from '@/components/NavigationRail.vue';
import SidebarHelpMenu from '@/components/SidebarHelpMenu.vue';
import HeaderSearch from '@/components/HeaderSearch.vue';
import HeaderDrawerControls from '@/components/HeaderDrawerControls.vue';
import { useI18n } from '#i18n';

const props = defineProps({
    variant: {
        type: String,
        required: true,
        validator: value => ['light-gray', 'minimal', 'graphite', 'brass', 'warm-red'].includes(value),
    },
});

const store = useMainStore();
const router = useRouter();
const route = useRoute();
const display = useDisplay();
const { locale, locales, t } = useI18n();

const { sidebar, rail, toggleDrawer } = useNavigationDrawer(display.mdAndUp);
const openedGroups = ref([]);
const mobileSearch = ref(false);
const mobileSearchForm = ref(null);
const search = ref('');
const searchCategory = ref('all');

const isLightGray = computed(() => props.variant === 'light-gray');
const isMinimal = computed(() => props.variant === 'minimal');
const activeSearchCategory = computed(() => isLightGray.value ? searchCategory.value : 'all');
const modeClass = computed(() => `tb-theme-mode-${store.theme}`);
const drawerWidth = computed(() => {
    if (props.variant === 'light-gray') return 240;
    if (props.variant === 'minimal') return 190;
    if (props.variant === 'graphite') return 224;
    if (props.variant === 'brass') return 224;
    if (props.variant === 'warm-red') return 230;
    return 236;
});

const searchCategories = computed(() => [
    { value: 'all', label: t('common.search') },
    { value: 'title', label: t('pluginManagement.queryTitle') },
    { value: 'author', label: t('messages.author') },
    { value: 'isbn', label: 'ISBN' },
    { value: 'tag', label: t('navigation.tags') },
]);

const activeSearchCategoryLabel = computed(() => {
    return searchCategories.value.find(category => category.value === searchCategory.value)?.label || t('common.search');
});

const brandMark = computed(() => {
    return '书';
});

const navItems = usePrimaryNavigation(store, t);

function toggleMobileSearch(event) {
    mobileSearch.value = !mobileSearch.value;
    if (mobileSearch.value) nextTick(() => mobileSearchForm.value?.focus());
    else event.currentTarget?.focus();
}

watch(() => route.path, (path) => {
    if (isManagementNavigationPath(path)) {
        if (!openedGroups.value.includes('admin')) openedGroups.value = [...openedGroups.value, 'admin'];
        return;
    }
    openedGroups.value = openedGroups.value.filter(value => value !== 'admin');
}, { immediate: true });

</script>

<style scoped>
.tb-theme-appbar {
    --header-search-width: clamp(240px, 40vw, 560px);
}

.tb-theme-brand-group {
    display: flex;
    align-items: center;
    min-width: 0;
    padding-inline-start: 4px;
}

.tb-theme-brand-group:has(~ .tb-theme-search) {
    max-width: calc((100% - var(--header-search-width)) / 2);
}

.tb-theme-brand {
    align-items: center;
    background: transparent;
    border: 0;
    cursor: pointer;
    display: inline-flex;
    gap: 8px;
    min-width: 0;
    padding: 0 10px 0 2px;
}

.tb-theme-drawer :deep(.v-navigation-drawer__content) {
    display: flex;
    flex-direction: column;
}

.tb-theme-drawer__list {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto !important;
}

.tb-theme-brand-mark {
    align-items: center;
    border-radius: 5px;
    display: inline-flex;
    flex-shrink: 0;
    font-size: 12px;
    font-weight: 800;
    height: 24px;
    justify-content: center;
    width: 24px;
}

.tb-theme-brand-title {
    font-size: 15px;
    font-weight: 700;
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}

.v-app-bar :deep(.v-toolbar__content) {
    position: relative;
}
.v-app-bar :deep(.v-toolbar__content:has(.header-search__list--open)),
.v-app-bar :deep(.v-toolbar__extension:has(.header-search__list--open)) {
    overflow: visible;
}
.tb-theme-search {
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    width: var(--header-search-width);
}

.tb-theme-nav-toggle,
.tb-theme-icon {
    flex: 0 0 auto;
}

.tb-theme-user {
    display: inline-flex;
    gap: 6px;
    min-width: 0;
    padding-inline: 6px;
}

.tb-theme-login {
    margin-right: 8px;
}

.tb-theme-mobile-search {
    padding: 8px 12px;
    width: 100%;
}

.tb-theme-hn-search {
    align-items: center;
    display: flex;
    gap: 3px;
}

.tb-theme-hn-search input {
    background: #fff;
    border: 1px solid #000;
    border-radius: 0;
    color: #000;
    font-family: Verdana, Geneva, sans-serif;
    font-size: 11px;
    height: 19px;
    max-width: 220px;
    padding: 1px 3px;
    width: 24vw;
}

.tb-theme-hn-search button {
    background: #f6f6ef;
    border: 1px solid #000;
    border-radius: 0;
    color: #000;
    font-family: Verdana, Geneva, sans-serif;
    font-size: 11px;
    height: 19px;
    line-height: 16px;
    padding: 0 5px;
}

.tb-theme-minimal :deep(.v-toolbar__content) {
    height: 28px !important;
    padding-inline: 2px !important;
}

.tb-theme-minimal .tb-theme-brand,
.tb-theme-minimal .tb-theme-icon,
.tb-theme-minimal .tb-theme-nav-toggle {
    height: 24px !important;
    min-height: 24px !important;
    width: 24px;
}

.tb-theme-minimal .tb-theme-brand {
    width: auto;
}

.tb-theme-minimal :deep(.v-btn__content .v-icon) {
    font-size: 16px;
}

.tb-theme-light-gray :deep(.v-toolbar__content) {
    min-height: 48px;
}

</style>
