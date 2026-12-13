<template>
    <v-list
        class="navigation-rail"
        density="compact"
    >
        <template
            v-for="item in items"
            :key="item.key"
        >
            <v-divider
                v-if="item.heading || item.groups"
                class="mx-3 my-2"
            />
            <template v-if="!item.heading">
                <v-list-item
                    v-for="link in item.groups || item.links || [item]"
                    :key="link.key"
                    :aria-label="link.text"
                    :to="item.target ? undefined : link.href"
                    :href="item.target ? link.href : undefined"
                    :target="item.target"
                    :active="isPrimaryNavigationItemActive(link, route.path)"
                    :prepend-icon="link.icon"
                >
                    <v-tooltip
                        activator="parent"
                        location="end"
                        :text="link.text"
                    />
                </v-list-item>
            </template>
        </template>
    </v-list>
</template>

<script setup lang="ts">
import { isPrimaryNavigationItemActive, type PrimaryNavigationItem } from '@/composables/usePrimaryNavigation';

defineProps<{ items: PrimaryNavigationItem[] }>();
const route = useRoute();
</script>

<style scoped>
.navigation-rail {
    flex: 1 1 auto;
    min-height: 0;
    overflow-x: hidden;
    scrollbar-width: none;
}
</style>
