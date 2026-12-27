<template>
    <v-list density="compact">
        <v-list-item
            :title="t('navigation.switchTheme')"
            :prepend-icon="store.theme === 'light' ? 'mdi-weather-night' : 'mdi-weather-sunny'"
            @click="store.toggleTheme()"
        />
        <v-list-group value="drawer-languages">
            <template #activator="{ props }">
                <v-list-item
                    v-bind="props"
                    prepend-icon="mdi-translate"
                    :title="t('book.language')"
                />
            </template>
            <v-list-item
                v-for="item in locales"
                :key="item.code"
                :active="item.code === locale"
                :title="item.name"
                @click="setLocale(item.code)"
            />
        </v-list-group>
        <v-list-group
            v-if="store.user.is_login && store.messages.length"
            value="drawer-messages"
        >
            <template #activator="{ props }">
                <v-list-item
                    v-bind="props"
                    prepend-icon="mdi-bell"
                    :title="t('navigation.notifications')"
                />
            </template>
            <v-list-item
                v-for="(message, index) in store.messages"
                :key="message.id"
            >
                <v-list-item-title class="text-wrap">
                    {{ message.data.message }}
                </v-list-item-title>
                <v-list-item-subtitle>{{ message.create_time }}</v-list-item-subtitle>
                <v-btn
                    size="small"
                    @click="store.hideMessage(index, message.id)"
                >
                    {{ t('messages.ok') }}
                </v-btn>
            </v-list-item>
        </v-list-group>
    </v-list>
</template>

<script setup>
import { useMainStore } from '@/stores/main';
import { useI18n } from '#i18n';

const store = useMainStore();
const { locale, locales, setLocale, t } = useI18n();
</script>
