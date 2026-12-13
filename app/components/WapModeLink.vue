<template>
    <slot :href="href">
        <v-btn
            small
            :href="href"
            data-testid="wap-mode-link"
            variant="text"
        >
            {{ $t('navigation.wapVersion') }}
        </v-btn>
    </slot>
</template>

<script setup lang="ts">
import { wapModePath } from '@/utils/wap-mode';

const route = useRoute();
const href = computed(() => wapModePath(route.path, route.query.name));
</script>
