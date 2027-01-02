<template>
    <ThemeRuntimeProvider>
        <NuxtLayout>
            <NuxtPage :key="store.authEpoch" />
        </NuxtLayout>
    </ThemeRuntimeProvider>
</template>

<script setup>
import ThemeRuntimeProvider from '@/components/ThemeRuntimeProvider.vue';
import { useMainStore } from '@/stores/main';

const store = useMainStore();
</script>

<style>
/* 键盘焦点在全站使用统一、可见的焦点环，鼠标操作保持原有视觉。 */
:where(a, button, input, select, textarea, summary, [role="button"], [tabindex]:not([tabindex="-1"])):focus-visible,
:where(.v-btn, .v-list-item, .v-tab, .v-chip[role="button"]):focus-visible {
  outline: 3px solid rgb(var(--v-theme-primary));
  outline-offset: 2px;
}

@media (forced-colors: active) {
  :where(a, button, input, select, textarea, summary, [role="button"], [tabindex]:not([tabindex="-1"])):focus-visible,
  :where(.v-btn, .v-list-item, .v-tab, .v-chip[role="button"]):focus-visible {
    outline-color: Highlight;
  }
}

/* 全局样式：为所有卡片标题添加顶部空隙 */
.v-card-title {
  padding-top: 16px !important;
}

/* 公告内容链接样式 */
.press-content a,
a.press-content {
  color: rgb(var(--v-theme-primary)) !important;
}
</style>
