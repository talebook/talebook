<template>
    <slot
        :href="href"
        :label="WAP_MODE_LABEL"
    >
        <v-btn
            small
            :href="href"
            data-testid="wap-mode-link"
            variant="text"
        >
            {{ WAP_MODE_LABEL }}
        </v-btn>
    </slot>
</template>

<script setup lang="ts">
import { WAP_MODE_LABEL, wapModePath } from '@/utils/wap-mode';

const route = useRoute();
const href = computed(() => wapModePath(route.path, route.query.name));
</script>
