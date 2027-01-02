<template>
    <div id="txt-main" :class="mainStore.theme === 'dark' ? 'v-theme--dark' : 'v-theme--light'">
        <v-navigation-drawer
            v-model="sidebar"
            :order="1"
            width="240"
            :theme="mainStore.theme"
            :aria-label="t('book.tableOfContents')"
        >
            <v-list-subheader
                class="d-flex align-center px-4"
                style="height: 48px; font-size: 14px; font-weight: 500;"
            >
                {{ name }}
            </v-list-subheader>
            <v-virtual-scroll
                style="height: calc(100% - 48px)"
                :items="content"
                :item-height="48"
            >
                <template #default="{ item, index }">
                    <v-list-item
                        :key="item.title"
                        :active="selected === index"
                        color="primary"
                        @click="getNovelContent(index)"
                    >
                        <v-list-item-title style="font-size: 13px; font-weight: 500;">
                            {{ item.title }}
                        </v-list-item-title>
                    </v-list-item>
                </template>
            </v-virtual-scroll>
        </v-navigation-drawer>

        <v-navigation-drawer
            v-model="annotationsSidebar"
            :order="2"
            location="right"
            width="440"
            class="annotation-drawer"
            temporary
            :theme="mainStore.theme"
            :aria-label="t('annotations.title')"
        >
            <AnnotationPanel
                :book-id="bookid"
                chapter-navigation
                compact
                @locate="locateTxtAnnotation"
            />
        </v-navigation-drawer>

        <v-app-bar
            class="px-0"
            :color="mainStore.theme === 'light' ? 'blue' : undefined"
            density="compact"
            :theme="mainStore.theme"
        >
            <v-app-bar-nav-icon
                :aria-label="t('navigation.toggle')"
                @click.stop="sidebar = !sidebar"
            />
            <v-toolbar-title class="ml-2 mr-4 align-center">
                <a
                    :href="withBasePath('/')"
                    class="reader-title-link"
                    @click.prevent="router.push('/')"
                >
                    {{ name }}
                </a>
            </v-toolbar-title>
            <v-spacer />
            <v-btn
                v-if="mainStore.user.is_login"
                icon
                :aria-label="t('annotations.openPanel')"
                @click="annotationsSidebar = !annotationsSidebar"
            >
                <v-icon>mdi-note-multiple-outline</v-icon>
            </v-btn>
            <!-- 主题切换按钮 -->
            <v-btn
                icon
                :aria-label="t('navigation.switchTheme')"
                @click="toggleTheme"
            >
                <v-icon>{{ mainStore.theme === 'light' ? 'mdi-weather-night' : 'mdi-weather-sunny' }}</v-icon>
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

            <!-- 用户头像菜单（登录状态） -->
            <template v-if="mainStore.user.is_login">
                <v-menu
                    offset-y
                    right
                >
                    <template #activator="{ props }">
                        <v-btn
                            v-bind="props"
                            class="mr-4"
                            icon
                            size="45"
                            variant="outlined"
                            :aria-label="t('messages.userCenter')"
                        >
                            <v-avatar
                                size="32"
                                :image="mainStore.user.avatar"
                            />
                        </v-btn>
                    </template>
                    <v-list min-width="240">
                        <v-list-item>
                            <template #prepend>
                                <v-avatar
                                    size="40"
                                    :image="mainStore.user.avatar"
                                />
                            </template>
                            <v-list-item-title> {{ mainStore.user.nickname }} </v-list-item-title>
                            <v-list-item-subtitle> {{ mainStore.user.email }} </v-list-item-subtitle>
                        </v-list-item>
                        <v-divider class="my-2" />
                        <v-list-item
                            to="/user/detail"
                            :title="t('messages.userCenter')"
                            prepend-icon="mdi-account-box"
                        />
                        <v-list-item
                            to="/user/history"
                            :title="t('messages.readingHistory')"
                            prepend-icon="mdi-history"
                        />
                        <v-list-item
                            v-if="mainStore.sys.allow.FEEDBACK"
                            target="_blank"
                            :href="mainStore.sys.FEEDBACK_URL"
                            :title="t('messages.feedback')"
                            prepend-icon="mdi-message-alert"
                        />
                        <v-divider />
                        <template v-if="mainStore.user.is_admin">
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
            <!-- 登录按钮（未登录状态） -->
            <template v-else>
                <v-btn
                    class="px-xs-1 login-btn mr-4"
                    :to="loginLocation(route.fullPath)"
                    color="#304ffe"
                    variant="elevated"
                >
                    <v-icon
                        class="d-none d-sm-flex me-0"
                        size="24"
                    >
                        mdi-account-circle
                    </v-icon> {{ t('messages.pleaseLogin') }}
                </v-btn>
            </template>
        </v-app-bar>

        <div class="content-area">
            <v-container>
                <h1 class="d-sr-only">
                    {{ name }}
                </h1>
                <div
                    role="status"
                    aria-live="polite"
                    aria-atomic="true"
                    class="reader-status"
                >
                    {{ announcement }}
                </div>
                <v-card
                    v-if="!inited"
                    variant="outlined"
                    width="300"
                    max-width="100%"
                    class="prepare-card"
                    style="margin: 0 auto"
                >
                    <v-card-title ref="tipTitle">
                        {{ tip.title }}
                    </v-card-title>
                    <v-card-text>
                        {{ tip.content }}
                    </v-card-text>
                </v-card>
                <div v-else>
                    <div
                        v-if="loading"
                        class="d-flex justify-center align-content-center"
                        style="margin-bottom: 20px"
                        role="status"
                        aria-live="polite"
                    >
                        <v-progress-circular
                            color="primary"
                            indeterminate
                            size="28"
                            style="margin-right: 10px"
                            aria-hidden="true"
                        />
                        <span>{{ t('book.loading') }}</span>
                    </div>
                    <ReaderChapterContent
                        v-show="!loading"
                        :title="chapterTitle"
                        :content="chapterText"
                    />
                    <div
                        v-show="hasChapterContent && !loading"
                        class="d-flex justify-space-between mt-4"
                    >
                        <v-btn
                            color="info"
                            elevation="0"
                            :disabled="selected===0"
                            @click="getNovelContent(selected-1)"
                        >
                            {{ t('book.previousChapter') }}
                        </v-btn>
                        <v-btn
                            v-show="!sidebar"
                            variant="outlined"
                            elevation="0"
                            @click="sidebar=true"
                        >
                            {{ t('book.tableOfContents') }}
                        </v-btn>
                        <v-btn
                            color="primary"
                            elevation="0"
                            :disabled="selected===content.length-1"
                            @click="getNovelContent(selected+1)"
                        >
                            {{ t('book.nextChapter') }}
                        </v-btn>
                    </div>
                </div>
                <app-footer v-if="mainStore.nav" />
            </v-container>
        </div>
    </div>
</template>

<script setup>
import { withBasePath } from '@/utils/base-path';
import { loginLocation } from '@/utils/login-redirect';
import { ref, reactive, onMounted, onUnmounted, computed } from 'vue';
import { useI18n } from 'vue-i18n';
import { useRoute, useRouter } from 'vue-router';
import { useNuxtApp } from 'nuxt/app';
import { useMainStore } from '@/stores/main';
import AppFooter from '~/components/AppFooter.vue';
import AnnotationPanel from '~/components/AnnotationPanel.vue';
import ReaderChapterContent from '~/components/ReaderChapterContent.vue';

const { locale, locales } = useI18n();

const allLocales = computed(() => {
    return locales.value || [];
});

function toggleTheme() {
    mainStore.toggleTheme();
}

definePageMeta({
    layout: 'blank',
    themeRuntime: false,
});

const route = useRoute();
const router = useRouter();
const mainStore = useMainStore();
const { $backend } = useNuxtApp();

const bookid = route.params.bid;
const progressUrl = `/book/${bookid}/progress`;
const sidebar = ref(false);
const annotationsSidebar = ref(false);
const content = ref([]);
const inited = ref(false);
const wait = ref(0);
const announcement = ref('');
const name = ref(null);
const chapterTitle = ref('');
const chapterText = ref('');
const hasChapterContent = computed(() => Boolean(chapterTitle.value || chapterText.value));
const selected = ref(-1);
const loading = ref(true);
const { t } = useI18n();
const tip = reactive({
    title: t('messages.parsing'),
    content: t('messages.parsingContent')
});

let countdown = null;
let pollTimer = null;
let disposed = false;
let chapterRequest = 0;
let canSaveProgress = null;
let progressRevision = 0;
let progressStorageKey = '';
let progressRead = null;
let latestChapterSave = 0;
let lastSentProgress = null;
const requests = new AbortController();

const stopWaiting = () => {
    clearInterval(countdown);
    clearTimeout(pollTimer);
    countdown = null;
    pollTimer = null;
};

const showError = (message) => {
    stopWaiting();
    tip.title = t('messages.error');
    tip.content = message || t('book.prepareError');
    announcement.value = tip.content;
    loading.value = false;
};

const revisionOf = (progress) => Number.isSafeInteger(progress?.revision) && progress.revision > 0
    ? progress.revision
    : 0;

const getLocalProgress = () => {
    if (!progressStorageKey) return null;
    try {
        const progress = JSON.parse(localStorage.getItem(progressStorageKey));
        if (progress?.kind === 'txt' && revisionOf(progress)) return progress;
    } catch {
        // Browser storage can be unavailable.
    }
    return null;
};

const isSameWrite = (first, second) => Boolean(first && second
    && first.revision === second.revision
    && first.chapter_start === second.chapter_start
    && first.write_id === second.write_id);

const sendProgress = (progress, localWrite = progress) => {
    lastSentProgress = progress;
    $backend(progressUrl, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ progress }),
        keepalive: true,
        silent: true,
    }).then(({ err, progress: saved }) => {
        if (err !== 'ok') return;
        if (saved?.kind !== 'txt') {
            canSaveProgress = false;
            return;
        }
        const savedRevision = revisionOf(saved);
        progressRevision = Math.max(progressRevision, savedRevision);
        if (disposed || lastSentProgress !== progress || savedRevision !== progress.revision
            || isSameWrite(saved, progress)) return;
        // A same-version response can acknowledge another tab's write. Only retry the latest choice.
        if (isSameWrite(getLocalProgress() ?? localWrite, localWrite)) {
            sendProgress({ ...progress, revision: ++progressRevision }, localWrite);
        }
    }).catch(() => {});
};

const chapterIndex = (chapters, progress) => chapters.findIndex(chapter => chapter.start === progress?.chapter_start);

const readProgress = () => {
    if (progressRead) return progressRead.result;
    const controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 3000);
    const result = $backend(`${progressUrl}?format=txt`, {
        silent: true,
        cache: 'no-store',
        signal: controller.signal,
    }).then(({ err, progress, txt_scope }) => {
        if (disposed) return null;
        if (err === 'user.need_login') canSaveProgress = false;
        if (err !== 'ok' || !progress || typeof progress !== 'object' || Array.isArray(progress)) return null;
        if (txt_scope) progressStorageKey = withBasePath(`/txt-progress/${txt_scope}`);
        // The shared record can still hold an EPUB or another reader's position.
        canSaveProgress = progress.kind === 'txt' || Object.keys(progress).length === 0;
        progressRevision = Math.max(progressRevision, revisionOf(progress));
        return progress;
    }).catch(() => null).finally(() => {
        clearTimeout(timeout);
        progressRead = null;
    });
    progressRead = { controller, result };
    return result;
};

const readSavedChapter = async (chapters) => {
    const progress = await readProgress();
    if (disposed || !canSaveProgress) return 0;
    const savedRevision = revisionOf(progress);
    const local = getLocalProgress();
    progressRevision = Math.max(savedRevision, revisionOf(local));
    if (local && local.revision >= savedRevision && !isSameWrite(local, progress)) {
        const index = chapterIndex(chapters, local);
        if (index >= 0) {
            const progressToSend = local.revision === savedRevision ? { ...local, revision: ++progressRevision } : local;
            sendProgress(progressToSend, local);
            return index;
        }
    }
    return Math.max(0, chapterIndex(chapters, progress));
};

const saveChapter = async (start) => {
    const save = ++latestChapterSave;
    // A failed read leaves the format unknown. Recheck before saving a chapter in that case.
    if (canSaveProgress === null) await readProgress();
    if (disposed || save !== latestChapterSave || !canSaveProgress) return;
    progressRevision = Math.max(progressRevision, revisionOf(getLocalProgress())) + 1;
    const progress = {
        kind: 'txt',
        chapter_start: start,
        revision: progressRevision,
        write_id: crypto.getRandomValues(new Uint32Array(4)).join('-'),
    };
    // Keep the latest choice and its revision for other tabs, including after the server acknowledges it.
    if (progressStorageKey) {
        try {
            localStorage.setItem(progressStorageKey, JSON.stringify(progress));
        } catch {
            // The server can still accept the in-flight save.
        }
    }
    sendProgress(progress);
};

const openReadyBook = async (data) => {
    stopWaiting();
    if (!data.content?.length) {
        showError();
        return;
    }
    name.value = data.name;
    const chapter = await readSavedChapter(data.content);
    if (disposed) return;
    inited.value = true;
    announcement.value = t('book.prepared');
    content.value = data.content;
    getNovelContent(chapter, false);
};

const showPreparing = () => {
    tip.title = t('book.preparing');
    tip.content = t('book.preparingMessage');
    announcement.value = tip.content;
};

// Schedule only after the previous request settles, including slow responses.
const schedulePoll = () => {
    if (!disposed && !inited.value) pollTimer = setTimeout(pollReady, 5000);
};

const pollReady = async () => {
    if (disposed) return;
    try {
        const rsp = await $backend(`/book/txt/init?id=${bookid}&test=1`, { signal: requests.signal });
        if (disposed) return;
        if (rsp.err !== 'ok') {
            showError(rsp.msg);
            return;
        }
        if (rsp.msg === '已解析') {
            await openReadyBook(rsp.data);
            return;
        }
        schedulePoll();
    } catch (error) {
        if (!disposed) showError();
    }
};

onMounted(() => {
    mainStore.setNavbar(false);
    // 获取用户信息
    $backend('/user/info', { signal: requests.signal }).then((rsp) => {
        if (!disposed && rsp.err === 'ok') {
            mainStore.login(rsp);
        }
    }).catch(() => {});
    openPreferredReader();
});

const dispose = () => {
    disposed = true;
    stopWaiting();
    requests.abort();
    progressRead?.controller.abort();
};
// Confirm departure before cleanup: guards or lazy route loading can fail.
// afterEach runs before an outgoing page's transition has finished unmounting.
const readerPath = route.path;
const stopWatchingRoute = router.afterEach((to, from, failure) => {
    if (!failure && from.path === readerPath && to.path !== readerPath) dispose();
});
onUnmounted(() => {
    stopWatchingRoute();
    dispose();
});

const init = async () => {
    if (disposed) return;
    loading.value = true;
    announcement.value = t('book.preparing');
    try {
        const rsp = await $backend(`/book/txt/init?id=${bookid}&test=0`, { signal: requests.signal });
        if (disposed) return;
        if (rsp.err !== 'ok') {
            showError(rsp.msg);
            return;
        }
        if (rsp.msg === '已解析') {
            await openReadyBook(rsp.data);
            return;
        }
        loading.value = false;
        const estimate = Number(rsp.data.wait);
        wait.value = Number.isFinite(estimate) ? Math.max(0, Math.ceil(estimate)) : 0;
        const queLen = Number(rsp.data.que) || 0;
        name.value = rsp.data.name;
        announcement.value = queLen > 0
            ? t('book.initialQueueMessage', { count: queLen })
            : t('book.preparing');
        // 倒计时只显示预估，解析完成以服务端轮询结果为准。
        const updateTip = () => {
            if (wait.value <= 0) {
                clearInterval(countdown);
                countdown = null;
                showPreparing();
            } else if (queLen > 0) {
                tip.title = t('book.inQueue');
                tip.content = t('book.initialQueueMessage', { count: queLen });
            } else {
                tip.title = t('book.preparing');
                tip.content = t('book.preparingEstimate', { seconds: wait.value });
            }
        };
        updateTip();
        if (wait.value > 0) {
            countdown = setInterval(() => {
                wait.value = Math.max(0, wait.value - 1);
                updateTip();
            }, 1000);
        }
        schedulePoll();
    } catch (error) {
        if (!disposed) showError();
    }
};

// 从旧 TXT 地址进入时优先打开现有 EPUB。查询失败或没有 EPUB 时继续 TXT 流程。
const openPreferredReader = async () => {
    try {
        const rsp = await $backend(`/book/${bookid}`, { signal: requests.signal });
        if (disposed) return;
        const formats = rsp.book?.files?.map(file => String(file.format).toLowerCase()) || [];
        if (rsp.err === 'ok' && formats.includes('epub')) {
            window.location.replace(withBasePath(`/read/${bookid}`));
            return;
        }
    } catch (e) {
        if (disposed) return;
        console.error(e);
    }
    init();
};

const getNovelContent = (i, remember = true) => {
    const chapter = content.value[i];
    if (disposed || selected.value === i || !chapter) return;
    const request = ++chapterRequest;
    selected.value = i;
    const { title, start, end } = chapter;
    loading.value = true;
    announcement.value = t('book.loading');
    $backend(`/read/txt?id=${bookid}&start=${start}&end=${end}`, { signal: requests.signal })
        .then(res => {
            if (disposed || request !== chapterRequest) return;
            if (res.err !== 'ok') {
                chapterTitle.value = '';
                chapterText.value = t('book.contentError') + res.msg;
                announcement.value = chapterText.value;
                return;
            }
            chapterTitle.value = title || '';
            chapterText.value = res.content || '';
            announcement.value = chapterTitle.value;
            if (remember) saveChapter(start);
        }).catch(() => {
            if (!disposed && request === chapterRequest) {
                chapterTitle.value = '';
                chapterText.value = t('book.prepareError');
                announcement.value = chapterText.value;
            }
        }).finally(() => {
            if (disposed || request !== chapterRequest) return;
            loading.value = false;
            if (process.client) {
                window.scrollTo({ top: 0, behavior: 'smooth' });
            }
        });
};

const locateTxtAnnotation = (annotation) => {
    const chapter = String(annotation.chapter || '').trim();
    const index = content.value.findIndex(item => {
        const title = String(item.title || '').trim();
        return chapter && (title === chapter || title.includes(chapter) || chapter.includes(title));
    });
    if (index < 0) {
        mainStore.setAlert({ type: 'error', msg: t('annotations.locationFailed'), to: null });
        return;
    }
    annotationsSidebar.value = false;
    getNovelContent(index);
    mainStore.setAlert({ type: 'success', msg: t('annotations.chapterLocationDone'), to: null });
};
</script>

<style scoped>
.reader-title-link {
    color: inherit;
    text-decoration: none;
}

.reader-title-link:focus-visible {
    outline: 2px solid currentColor;
    outline-offset: 3px;
}

.reader-status {
    position: absolute;
    width: 1px;
    height: 1px;
    padding: 0;
    margin: -1px;
    overflow: hidden;
    clip: rect(0, 0, 0, 0);
    white-space: nowrap;
    border: 0;
}

#txt-main {
    background-color: #f5f5f5;
    min-height: 100vh;
}

#txt-main.v-theme--dark {
    background-color: #121212;
}

.content-area {
    color: #333;
}

#txt-main.v-theme--dark .content-area {
    color: #e0e0e0;
}

.novel-content {
    word-wrap: break-word;
    line-height: 1.8;
}

.annotation-drawer {
    max-width: 92vw;
}

#txt-main.v-theme--dark .novel-content :deep(h3) {
    color: #e0e0e0;
}

#txt-main.v-theme--dark .novel-content :deep(p) {
    color: #e0e0e0;
}
</style>
