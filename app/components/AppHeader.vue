<template>
    <div>
        <v-app-bar
            class="px-0"
            :color="store.theme === 'light' ? 'blue' : undefined"
            density="compact"
            :theme="store.theme"
            :order="0"
            extension-height="64"
        >
            <template
                v-if="btn_search && display.xs.value"
                #extension
            >
                <HeaderSearch
                    ref="mobileSearch"
                    v-slot="{ inputProps, submitOriginal }"
                    v-model="search"
                    class="mobile-search"
                    :label="t('common.search')"
                    mobile
                >
                    <v-text-field
                        v-bind="inputProps"
                        v-model="search"
                        class="mobile-search-field search-field"
                        density="comfortable"
                        flat
                        hide-details
                        single-line
                        prepend-inner-icon="mdi-magnify"
                        :placeholder="t('common.search')"
                        variant="solo"
                    />
                    <v-btn
                        class="mobile-search-submit"
                        color="primary"
                        height="48"
                        rounded
                        type="button"
                        variant="flat"
                        @click="submitOriginal"
                    >
                        {{ t('common.search') }}
                    </v-btn>
                </HeaderSearch>
            </template>

            <div class="app-header-brand">
                <v-app-bar-nav-icon
                    :aria-label="t('navigation.toggle')"
                    :aria-expanded="sidebar && !rail"
                    @click.stop="toggleDrawer"
                />
                <v-toolbar-title class="ml-1 mr-1 ml-sm-2 mr-sm-4 align-center">
                    <span
                        class="site-title"
                        style="cursor: pointer"
                        :title="store.sys.title"
                        @click="router.push('/')"
                    >
                        {{ store.sys.title }}
                    </span>
                </v-toolbar-title>
            </div>

            <template v-if="display.smAndUp.value">
                <HeaderSearch
                    v-slot="{ inputProps }"
                    v-model="search"
                    class="search-wrapper"
                    :label="t('common.search')"
                >
                    <v-text-field
                        v-bind="inputProps"
                        v-model="search"
                        flat
                        variant="solo-inverted"
                        hide-details
                        prepend-inner-icon="mdi-magnify"
                        name="name"
                        :label="t('common.search')"
                        class="d-none d-sm-flex search-field"
                        :theme="store.theme"
                    />
                </HeaderSearch>
                <v-spacer />
            </template>

            <v-btn
                v-else
                icon
                class="d-flex d-sm-none"
                :aria-label="t('common.search')"
                :aria-expanded="btn_search"
                @click="toggleMobileSearch"
            >
                <v-icon>mdi-magnify</v-icon>
            </v-btn>

            <template v-if="err == 'ok'">
                <template v-if="store.user.is_login">
                    <span
                        class="d-sr-only"
                        role="status"
                    >
                        {{ messages.length ? t('messages.unreadSiteNotifications', { count: messages.length }) : '' }}
                    </span>
                    <v-menu
                        v-if="display.mdAndUp.value && messages.length > 0"
                        offset-y
                        right
                        :close-on-content-click="false"
                    >
                        <template #activator="{ props }">
                            <v-btn
                                v-bind="props"
                                :aria-label="t('messages.siteNotifications')"
                                icon
                            >
                                <v-icon>mdi-bell</v-icon>
                            </v-btn>
                        </template>
                        <v-list
                            lines="three"
                            density="compact"
                            width="400"
                        >
                            <v-list-item
                                v-for="msg in messages"
                                :key="msg.id"
                            >
                                <template #prepend>
                                    <v-avatar>
                                        <v-icon
                                            v-if="msg.status == 'success'"
                                            size="large"
                                            color="green"
                                        >
                                            mdi-information
                                        </v-icon>
                                        <v-icon
                                            v-else
                                            size="large"
                                            color="red"
                                        >
                                            mdi-alert
                                        </v-icon>
                                    </v-avatar>
                                </template>

                                <v-list-item-title style="white-space: normal; word-break: break-word;">
                                    {{ msg.data.message }}
                                </v-list-item-title>
                                <v-list-item-subtitle>{{ msg.create_time }}</v-list-item-subtitle>

                                <template #append>
                                    <v-btn @click.prevent="store.hideMessage(msg.id)">
                                        {{ t('messages.ok') }}
                                    </v-btn>
                                </template>
                            </v-list-item>
                        </v-list>
                    </v-menu>

                    <!-- 站内 AI 助手入口（仅登录且管理员开启模块时显示） -->
                    <v-btn
                        v-if="store.sys.ai_assistant_enabled"
                        :aria-label="t('aiAssistant.open')"
                        icon
                        data-testid="ai-assistant-entry"
                        @click="assistantOpen = true"
                    >
                        <v-icon>mdi-robot-outline</v-icon>
                    </v-btn>

                    <!-- 主题切换按钮 -->
                    <v-btn
                        :aria-label="t('navigation.switchTheme')"
                        icon
                        @click="toggleTheme"
                    >
                        <v-icon>{{ store.theme === 'light' ? 'mdi-weather-night' : 'mdi-weather-sunny' }}</v-icon>
                    </v-btn>

                    <!-- 多语言切换入口 -->
                    <v-menu
                        offset-y
                        right
                    >
                        <template #activator="{ props }">
                            <v-btn
                                :aria-label="t('book.language')"
                                v-bind="props"
                                icon
                            >
                                <v-icon>mdi-translate</v-icon>
                            </v-btn>
                        </template>
                        <v-list min-width="240">
                            <!-- 显示所有语言选项，当前语言高亮显示 -->
                            <v-list-item
                                v-for="localeItem in allLocales"
                                :key="localeItem.code"
                                :active="localeItem.code === locale"
                                @click="$selectLocale(localeItem.code)"
                            >
                                <template #prepend>
                                    <v-icon v-if="localeItem.code === locale">
                                        mdi-check
                                    </v-icon>
                                    <v-icon v-else>
                                        mdi-translate
                                    </v-icon>
                                </template>
                                <v-list-item-title>{{ localeItem.name }}</v-list-item-title>
                            </v-list-item>
                        </v-list>
                    </v-menu>

                    <v-menu
                        offset-y
                        right
                    >
                        <template #activator="{ props }">
                            <v-btn
                                v-bind="props"
                                class="mr-1 mr-sm-4"
                                :aria-label="t('messages.userCenter')"
                                icon
                                size="45"
                                variant="outlined"
                            >
                                <v-avatar
                                    size="32"
                                    :image="store.user.avatar"
                                />
                            </v-btn>
                        </template>
                        <v-list min-width="240">
                            <v-list-item>
                                <template #prepend>
                                    <v-avatar
                                        size="40"
                                        :image="store.user.avatar"
                                    />
                                </template>
                                <v-list-item-title> {{ store.user.nickname }} </v-list-item-title>
                                <v-list-item-subtitle> {{ store.user.email }} </v-list-item-subtitle>
                            </v-list-item>
                            <v-divider class="my-2" />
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
                                to="/scopedbooks"
                                :title="t('navigation.scopedBooks')"
                                prepend-icon="mdi-shield-account"
                            />
                            <v-list-item
                                v-if="store.sys.allow.FEEDBACK"
                                target="_blank"
                                :href="store.sys.FEEDBACK_URL"
                                :title="t('messages.feedback')"
                                prepend-icon="mdi-message-alert"
                            />
                            <v-divider />
                            <template v-if="store.user.is_admin">
                                <v-list-item
                                    to="/admin/settings"
                                    :title="t('messages.adminEntry')"
                                >
                                    <template #prepend>
                                        <v-icon color="red">
                                            mdi-console
                                        </v-icon>
                                    </template>
                                </v-list-item>
                            </template>

                            <v-list-item
                                to="/logout"
                                :title="t('messages.logout')"
                                prepend-icon="mdi-exit-to-app"
                            />
                        </v-list>
                    </v-menu>
                </template>

                <template v-else>
                    <!-- 主题切换按钮（未登录状态） -->
                    <v-btn
                        :aria-label="t('navigation.switchTheme')"
                        icon
                        @click="toggleTheme"
                    >
                        <v-icon>{{ store.theme === 'light' ? 'mdi-weather-night' : 'mdi-weather-sunny' }}</v-icon>
                    </v-btn>

                    <!-- 多语言切换入口（未登录状态） -->
                    <v-menu
                        offset-y
                        right
                    >
                        <template #activator="{ props }">
                            <v-btn
                                :aria-label="t('book.language')"
                                v-bind="props"
                                icon
                            >
                                <v-icon>mdi-translate</v-icon>
                            </v-btn>
                        </template>
                        <v-list min-width="240">
                            <v-list-item
                                v-for="localeItem in allLocales"
                                :key="localeItem.code"
                                :active="localeItem.code === locale"
                                @click="$selectLocale(localeItem.code)"
                            >
                                <template #prepend>
                                    <v-icon v-if="localeItem.code === locale">
                                        mdi-check
                                    </v-icon>
                                    <v-icon v-else>
                                        mdi-translate
                                    </v-icon>
                                </template>
                                <v-list-item-title>{{ localeItem.name }}</v-list-item-title>
                            </v-list-item>
                        </v-list>
                    </v-menu>

                    <v-btn
                        class="px-xs-1 login-btn mr-1 mr-sm-4"
                        data-testid="header-login"
                        color="#304ffe"
                        variant="elevated"
                        @click="store.openLoginPrompt()"
                    >
                        <v-icon
                            class="d-none d-sm-flex me-0"
                            size="24"
                        >
                            mdi-account-circle
                        </v-icon> {{ t('messages.pleaseLogin') }}
                    </v-btn>
                </template>
            </template>
        </v-app-bar>

        <v-navigation-drawer
            v-model="sidebar"
            :rail="rail"
            class="app-navigation-drawer"
            :order="2"
            mobile-breakpoint="md"
            width="240"
        >
            <NavigationRail
                v-if="rail"
                :items="items"
            />
            <v-list
                v-else
                v-model:opened="openedGroups"
                class="app-navigation-list"
                density="compact"
            >
                <template
                    v-for="(item, idx) in items"
                    :key="idx"
                >
                    <v-list-subheader v-if="item.heading">
                        {{ item.heading }}
                    </v-list-subheader>

                    <!-- 二级菜单 -->
                    <v-list-group
                        v-else-if="item.groups"
                        class="app-navigation-group"
                        :value="item.key"
                    >
                        <template #activator="{ props }">
                            <v-list-item
                                v-bind="props"
                                :prepend-icon="item.icon"
                                :title="item.text"
                            />
                        </template>

                        <v-list-item
                            v-for="link in item.groups"
                            :key="link.href"
                            :to="link.href"
                            :active="isPrimaryNavigationItemActive(link, route.path)"
                            :title="link.text"
                            :prepend-icon="link.icon"
                        />
                    </v-list-group>

                    <!-- 友情链接 -->
                    <template v-else-if="item.links">
                        <v-list-item
                            v-for="(links, cidx) in chunk(item.links, 2)"
                            :key="idx + 'chunk' + cidx"
                            class="nav-links-item"
                        >
                            <v-row no-gutters>
                                <v-col
                                    v-for="link in links"
                                    :key="link.href"
                                    cols="6"
                                    class="nav-link-col"
                                >
                                    <v-btn
                                        v-if="item.target != ''"
                                        variant="text"
                                        target="_blank"
                                        :href="link.href"
                                        class="nav-link-btn"
                                    >
                                        <v-icon
                                            v-if="link.icon"
                                            start
                                        >
                                            {{ link.icon }}
                                        </v-icon> {{ link.text }}
                                    </v-btn>
                                    <v-btn
                                        v-else
                                        variant="text"
                                        :to="link.href"
                                        class="nav-link-btn"
                                    >
                                        <v-icon
                                            v-if="link.icon"
                                            start
                                        >
                                            {{ link.icon }}
                                        </v-icon> {{ link.text }}
                                    </v-btn>
                                </v-col>
                            </v-row>
                        </v-list-item>
                    </template>

                    <!-- 导航菜单 -->
                    <v-list-item
                        v-else
                        :key="item.text"
                        density="compact"
                        :to="item.href"
                        :active="isPrimaryNavigationItemActive(item, route.path)"
                        :target="item.target"
                        :title="item.text"
                        :prepend-icon="item.icon"
                    >
                        <template
                            v-if="item.badge || item.count"
                            #append
                        >
                            <v-chip
                                :size="item.badge ? 'x-small' : 'small'"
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
        <AiAssistantDialog v-model="assistantOpen" />
    </div>
</template>

<script setup>
import { nextTick } from 'vue';
import { useDisplay } from 'vuetify';
import { useMainStore } from '@/stores/main';
import { isManagementNavigationPath, isPrimaryNavigationItemActive, useNavigationDrawer, usePrimaryNavigation } from '@/composables/usePrimaryNavigation';
import NavigationRail from '@/components/NavigationRail.vue';
import SidebarHelpMenu from '@/components/SidebarHelpMenu.vue';
import HeaderSearch from '@/components/HeaderSearch.vue';
import HeaderDrawerControls from '@/components/HeaderDrawerControls.vue';
import AiAssistantDialog from '@/components/AiAssistantDialog.vue';
import { useI18n } from '#i18n';

const store = useMainStore();
const display = useDisplay();
const router = useRouter();
const route = useRoute();
const { locale, locales, t } = useI18n();

const err = ref('');
const assistantOpen = ref(false);
const openedGroups = ref([]);
const { sidebar, rail, toggleDrawer } = useNavigationDrawer(display.mdAndUp);
const btn_search = ref(false);
const search = ref('');
const messages = computed(() => store.messages);

const mobileSearch = ref(null);

// 多语言相关
const availableLocales = computed(() => {
    return (locales.value || []).filter(l => l.code !== locale.value);
});

const allLocales = computed(() => {
    return locales.value || [];
});

const items = usePrimaryNavigation(store, t);

onMounted(() => {
    store.bootstrap().then((rsp) => {
        err.value = rsp.err;
    });
});

watch(() => route.path, (path) => {
    if (isManagementNavigationPath(path)) {
        if (!openedGroups.value.includes('admin')) openedGroups.value = [...openedGroups.value, 'admin'];
        return;
    }
    openedGroups.value = openedGroups.value.filter(value => value !== 'admin');
}, { immediate: true });

function chunk(arr, len) {
    var e = arr.length;
    var r = [];
    for (var idx = 0; idx < e; idx += len) {
        var n = Math.min(idx + len, e);
        r.push(arr.slice(idx, n));
    }
    return r;
}

function toggleMobileSearch(event) {
    btn_search.value = !btn_search.value;
    if (btn_search.value) nextTick(() => mobileSearch.value?.focus());
    else event.currentTarget?.focus();
}

function toggleTheme() {
    store.toggleTheme();
}
</script>

<style scoped>
.v-app-bar :deep(.v-toolbar__content) {
    position: relative;
}
.v-app-bar :deep(.v-toolbar__content:has(.header-search__list--open)),
.v-app-bar :deep(.v-toolbar__extension:has(.header-search__list--open)) {
    overflow: visible;
}
.v-app-bar {
    --header-search-width: clamp(250px, 40vw, 600px);
}
.mobile-search {
    display: flex;
    flex: 1;
    align-items: center;
    gap: 8px;
    min-width: 0;
    margin-inline: 12px;
}
.mobile-search-field {
    flex: 1;
    min-width: 0;
}
.mobile-search-field :deep(.v-field) {
    outline: 1px solid rgba(var(--v-theme-on-surface), 0.4);
    outline-offset: -1px;
}
.mobile-search-field :deep(.v-field:focus-within) {
    outline: 2px solid rgba(var(--v-theme-on-surface), 0.55);
    outline-offset: -2px;
}
.mobile-search-field :deep(input::placeholder) {
    color: currentColor;
    opacity: 1;
}
.mobile-search-submit {
    flex: none;
}
.app-header-brand {
    display: flex;
    align-items: center;
    flex: 1;
    min-width: 0;
    padding-inline-start: 4px;
}
.app-header-brand :deep(.v-app-bar-nav-icon) {
    flex-shrink: 0;
}
@media (max-width: 599px) {
    .site-title {
        font-size: 17px;
    }
}
.app-header-brand:has(+ .search-wrapper) {
    max-width: calc((100% - var(--header-search-width)) / 2);
}
.search-wrapper {
    position: absolute;
    left: 50%;
    transform: translateX(-50%);
    width: var(--header-search-width);
}
.search-wrapper .search-field,
.search-wrapper .search-field :deep(.v-input__control) {
    width: 100% !important;
}
.search-field :deep(.v-field) {
    background-color: rgba(255, 255, 255, 0.2);
    border-radius: 10px;
}
.search-field :deep(.v-field__overlay) {
    background-color: transparent !important;
}
.search-field :deep(.v-icon) {
    opacity: 1 !important;
}
.search-wrapper .search-field :deep(.v-field__input),
.search-wrapper .search-field :deep(.v-icon) {
    color: white !important;
}
.search-wrapper .search-field :deep(.v-label) {
    color: rgba(255, 255, 255, 0.85) !important;
}

:deep(.app-navigation-drawer .v-navigation-drawer__content) {
    display: flex;
    flex-direction: column;
}

.app-navigation-list {
    flex: 1 1 auto;
    min-height: 0;
    overflow-y: auto !important;
}
/* 侧边栏字体大小 */
:deep(.v-navigation-drawer) .v-list-item-title {
    font-size: 13px !important;
    font-weight: 500 !important;
}
:deep(.v-navigation-drawer) .v-list-subheader__text {
    font-size: 12px !important;
    font-weight: 500 !important;
}
:deep(.v-navigation-drawer) .v-list-item--density-compact .v-list-item-title {
    font-size: 13px !important;
    font-weight: 500 !important;
}
:deep(.v-navigation-drawer) .v-btn__content {
    font-size: 14px !important;
    font-weight: 500 !important;
}

/* 侧边栏额外内容居中 */
:deep(.v-navigation-drawer) .sidebar-extra-item .v-list-item__content {
    display: flex !important;
    justify-content: center !important;
    align-items: center !important;
}
:deep(.v-navigation-drawer) .sidebar-extra-content {
    display: flex;
    justify-content: center;
    align-items: center;
    width: 100%;
}
:deep(.v-navigation-drawer) .sidebar-extra-content img {
    margin: 0 auto;
    display: block;
}

/* 侧边栏图标和文字间距 */
:deep(.v-navigation-drawer) .v-list-item__spacer {
    width: 8px !important;
}

/* 默认侧边栏二级菜单：保留层级，但不要使用 Vuetify 默认的大幅缩进 */
:deep(.app-navigation-drawer) .app-navigation-group .v-list-group__items .v-list-item {
    padding-inline-start: 24px !important;
}
:deep(.app-navigation-drawer) .app-navigation-group .v-list-group__items .v-list-item__prepend {
    width: auto !important;
}

/* 导航链接样式 */
:deep(.v-navigation-drawer) .nav-links-item {
    padding-left: 8px;
    padding-right: 8px;
}
:deep(.v-navigation-drawer) .nav-links-item .v-list-item__content {
    display: block;
    width: 100%;
}
:deep(.v-navigation-drawer) .nav-link-col {
    padding: 0 4px;
    display: flex;
    justify-content: flex-start;
}
:deep(.v-navigation-drawer) .nav-link-btn {
    justify-content: flex-start;
    padding-left: 8px;
    padding-right: 8px;
    width: auto;
    min-width: unset;
}
</style>
