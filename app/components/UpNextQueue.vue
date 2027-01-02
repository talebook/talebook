<template>
    <section
        class="up-next"
        data-testid="up-next-section"
        aria-labelledby="up-next-title"
    >
        <div class="up-next__header">
            <div>
                <h2
                    id="up-next-title"
                    class="up-next__title"
                >
                    <v-icon
                        start
                        size="small"
                    >
                        mdi-playlist-play
                    </v-icon>
                    {{ $t('shelf.upNext.title') }}
                </h2>
                <p class="up-next__description text-medium-emphasis">
                    {{ $t('shelf.upNext.description') }}
                </p>
            </div>
            <span
                class="up-next__count"
                data-testid="up-next-count"
            >
                {{ $t('shelf.upNext.count', { count: books.length, limit }) }}
            </span>
        </div>

        <div
            v-if="loading"
            class="up-next__state"
            data-testid="up-next-loading"
            role="status"
        >
            <v-progress-circular
                indeterminate
                size="24"
            />
            <span>{{ $t('shelf.upNext.loading') }}</span>
        </div>

        <v-alert
            v-else-if="error"
            type="error"
            variant="tonal"
            density="compact"
            role="alert"
            data-testid="up-next-error"
        >
            <div class="up-next__error">
                <span>{{ error }}</span>
                <v-btn
                    size="small"
                    variant="text"
                    data-testid="up-next-retry"
                    @click="$emit('retry')"
                >
                    {{ $t('shelf.upNext.retry') }}
                </v-btn>
            </div>
        </v-alert>

        <template v-else>
            <p
                v-if="books.length === 0"
                class="up-next__empty text-medium-emphasis"
                data-testid="up-next-empty"
            >
                {{ $t('shelf.upNext.empty') }}
            </p>
            <ol
                v-else
                class="up-next__list"
                data-testid="up-next-list"
            >
                <li
                    v-for="(book, index) in books"
                    :key="'upnext-' + book.id"
                    class="up-next__item"
                    data-testid="up-next-item"
                >
                    <span
                        class="up-next__order"
                        data-testid="up-next-order"
                    >{{ index + 1 }}</span>
                    <v-img
                        :src="book.img"
                        :alt="''"
                        width="44"
                        height="60"
                        cover
                        class="up-next__cover"
                    />
                    <div class="up-next__info">
                        <a
                            :href="withBasePath(`/book/${book.id}`)"
                            class="up-next__book-title"
                        >{{ book.title }}</a>
                        <span class="up-next__author text-medium-emphasis">{{ book.author }}</span>
                    </div>
                    <div class="up-next__actions">
                        <v-btn
                            icon
                            size="small"
                            variant="text"
                            :disabled="saving || index === 0"
                            :aria-label="$t('shelf.upNext.moveUp')"
                            :title="$t('shelf.upNext.moveUp')"
                            :data-testid="`up-next-move-up-${book.id}`"
                            @click="$emit('move', book, -1)"
                        >
                            <v-icon>mdi-arrow-up</v-icon>
                        </v-btn>
                        <v-btn
                            icon
                            size="small"
                            variant="text"
                            :disabled="saving || index === books.length - 1"
                            :aria-label="$t('shelf.upNext.moveDown')"
                            :title="$t('shelf.upNext.moveDown')"
                            :data-testid="`up-next-move-down-${book.id}`"
                            @click="$emit('move', book, 1)"
                        >
                            <v-icon>mdi-arrow-down</v-icon>
                        </v-btn>
                        <v-btn
                            size="small"
                            variant="tonal"
                            color="primary"
                            :href="withBasePath(`/read/${book.id}`)"
                            target="_blank"
                            data-testid="up-next-continue"
                        >
                            {{ $t('shelf.upNext.continueReading') }}
                        </v-btn>
                        <v-btn
                            size="small"
                            variant="text"
                            color="error"
                            :disabled="saving"
                            :data-testid="`up-next-remove-${book.id}`"
                            @click="$emit('remove', book)"
                        >
                            {{ $t('shelf.upNext.remove') }}
                        </v-btn>
                    </div>
                </li>
            </ol>

            <div
                v-if="candidates.length"
                class="up-next__candidates"
                data-testid="up-next-candidates"
            >
                <div class="up-next__candidates-head">
                    <h3>{{ $t('shelf.upNext.candidates') }}</h3>
                    <span class="text-caption text-medium-emphasis">{{ $t('shelf.upNext.candidatesHint') }}</span>
                </div>
                <div class="up-next__candidate-list">
                    <div
                        v-for="book in candidates"
                        :key="'candidate-' + book.id"
                        class="up-next__candidate"
                        data-testid="up-next-candidate"
                    >
                        <span class="up-next__candidate-title">{{ book.title }}</span>
                        <v-btn
                            size="small"
                            variant="tonal"
                            :disabled="saving"
                            :data-testid="`up-next-add-${book.id}`"
                            @click="$emit('add', book)"
                        >
                            {{ $t('shelf.upNext.add') }}
                        </v-btn>
                    </div>
                </div>
            </div>
        </template>
    </section>
</template>

<script setup>
import { withBasePath } from '@/utils/base-path';

defineProps({
    books: {
        type: Array,
        default: () => [],
    },
    candidates: {
        type: Array,
        default: () => [],
    },
    limit: {
        type: Number,
        default: 5,
    },
    loading: {
        type: Boolean,
        default: false,
    },
    error: {
        type: String,
        default: '',
    },
    saving: {
        type: Boolean,
        default: false,
    },
});

defineEmits(['add', 'remove', 'move', 'retry']);
</script>

<style scoped>
.up-next {
    margin: 0 4px 28px;
    padding: 16px;
    border: 1px solid rgba(var(--v-border-color), 0.16);
    border-radius: 14px;
    background: rgba(var(--v-theme-surface), 0.72);
}
.up-next__header {
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px;
    margin-bottom: 12px;
}
.up-next__title {
    display: flex;
    align-items: center;
    margin: 0;
    font-size: 1.15rem;
    font-weight: 500;
}
.up-next__description {
    margin: 4px 0 0;
    font-size: 0.82rem;
}
.up-next__count {
    flex: none;
    padding: 2px 10px;
    border-radius: 999px;
    background: rgba(var(--v-theme-primary), 0.12);
    color: rgb(var(--v-theme-primary));
    font-size: 0.82rem;
    font-weight: 500;
}
.up-next__state,
.up-next__error {
    display: flex;
    align-items: center;
    gap: 10px;
    min-height: 44px;
}
.up-next__empty {
    margin: 0;
    padding: 8px 0;
    font-size: 0.9rem;
}
.up-next__list {
    display: grid;
    gap: 10px;
    margin: 0;
    padding: 0;
    list-style: none;
}
.up-next__item {
    display: flex;
    align-items: center;
    gap: 12px;
    padding: 10px;
    border: 1px solid rgba(var(--v-border-color), 0.12);
    border-radius: 10px;
    background: rgba(var(--v-theme-surface-variant), 0.28);
}
.up-next__order {
    display: inline-flex;
    align-items: center;
    justify-content: center;
    width: 24px;
    height: 24px;
    flex: none;
    border-radius: 50%;
    background: rgba(var(--v-theme-primary), 0.14);
    color: rgb(var(--v-theme-primary));
    font-size: 0.8rem;
    font-weight: 600;
}
.up-next__cover {
    flex: none;
    border-radius: 4px;
}
.up-next__info {
    display: grid;
    gap: 2px;
    min-width: 0;
    flex: 1;
}
.up-next__book-title {
    overflow: hidden;
    color: inherit;
    font-weight: 500;
    text-decoration: none;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.up-next__book-title:hover {
    text-decoration: underline;
}
.up-next__author {
    overflow: hidden;
    font-size: 0.8rem;
    text-overflow: ellipsis;
    white-space: nowrap;
}
.up-next__actions {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: flex-end;
    gap: 4px;
}
.up-next__candidates {
    margin-top: 16px;
    padding-top: 12px;
    border-top: 1px dashed rgba(var(--v-border-color), 0.2);
}
.up-next__candidates-head {
    display: flex;
    flex-wrap: wrap;
    align-items: baseline;
    gap: 8px;
    margin-bottom: 8px;
}
.up-next__candidates-head h3 {
    margin: 0;
    font-size: 0.95rem;
    font-weight: 500;
}
.up-next__candidate-list {
    display: grid;
    gap: 8px;
}
.up-next__candidate {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 10px;
    padding: 8px 10px;
    border-radius: 8px;
    background: rgba(var(--v-theme-surface-variant), 0.2);
}
.up-next__candidate-title {
    overflow: hidden;
    text-overflow: ellipsis;
    white-space: nowrap;
}
@media (max-width: 600px) {
    .up-next {
        margin: 0 0 20px;
        padding: 12px;
    }
    .up-next__item {
        flex-wrap: wrap;
    }
    .up-next__info {
        flex-basis: calc(100% - 100px);
    }
    .up-next__actions {
        width: 100%;
        justify-content: flex-start;
    }
}
</style>
