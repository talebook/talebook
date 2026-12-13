<template>
    <v-btn
        :href="href"
        class="wap-mode-link"
        data-testid="wap-mode-link"
        variant="outlined"
    >
        {{ $t('navigation.wapVersion') }}
    </v-btn>
</template>

<script setup lang="ts">
import { wapModePath } from '@/utils/wap-mode';

const route = useRoute();
const href = computed(() => wapModePath(route.path, route.query.name));
</script>

<style scoped>
.wap-mode-link {
    flex: 0 0 auto;
    min-width: 44px;
    min-height: 44px;
    margin-inline: 4px;
    padding-inline: 8px;
    text-transform: none;
}
</style>
