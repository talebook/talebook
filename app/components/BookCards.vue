<template>
    <div>
        <v-row>
            <v-col
                v-for="(book,idx) in render_books"
                :key="idx+'-books-'+book.id"
                cols="12"
                xs="12"
                sm="6"
                md="4"
                class="book-list-card"
            >
                <slot
                    name="selection"
                    :book="book"
                />
                <v-card
                    :to="book.href"
                    class="book-card-shell"
                    data-testid="book-card"
                >
                    <v-row>
                        <v-col
                            cols="3"
                            class="col-book-img"
                            style="position: relative;"
                        >
                            <v-img
                                :src="book.img"
                                :aspect-ratio="11/15"
                                class="book-cover"
                                data-testid="book-cover"
                                contain
                            />
                            <BookReadBadge :read-state="book.state?.read_state" />
                        </v-col>
                        <v-col
                            cols="9"
                            class="col-book-info"
                        >
                            <v-card-text
                                class="pb-0"
                                align-left
                            >
                                <div class="book-title">
                                    {{ book.title }}
                                    <v-chip
                                        v-if="showSeriesIndex && hasSeriesIndex(book.series_index)"
                                        size="x-small"
                                        color="secondary"
                                        variant="tonal"
                                        class="series-index-chip"
                                        data-testid="series-index-chip"
                                    >
                                        {{ $t('book.seriesIndexValue', { index: formatSeriesIndex(book.series_index) }) }}
                                    </v-chip>
                                    <v-chip
                                        v-if="book.state?.read_state === 2"
                                        size="x-small"
                                        color="primary"
                                        variant="tonal"
                                        class="read-chip"
                                    >
                                        <v-icon
                                            start
                                            size="12"
                                        >
                                            mdi-check
                                        </v-icon>
                                        {{ $t('readingState.done') }}
                                    </v-chip>
                                </div>
                                <slot
                                    name="introduce"
                                    :book="book"
                                />
                                <div class="book-comments">
                                    <p
                                        v-if="book.comments"
                                        v-html="book.comments"
                                    />
                                    <p v-else>
                                        {{ $t('messages.clickToView') }}
                                    </p>
                                </div>
                            </v-card-text>
                        </v-col>
                    </v-row>
                    <slot
                        name="actions"
                        :book="book"
                    />
                </v-card>
            </v-col>
        </v-row>
        
        <!-- 空状态提示 -->
        <v-row
            v-if="showEmptyState && render_books.length === 0"
            class="empty-state"
        >
            <v-col cols="12">
                <v-card class="ma-1 pa-6 text-center">
                    <v-icon
                        large
                        color="grey lighten-2"
                    >
                        mdi-book-open-variant
                    </v-icon>
                    <h3 class="text-h6 grey--text">
                        {{ $t('messages.noBooks') }}
                    </h3>
                    <p class="text-caption grey--text">
                        {{ $t('messages.addBooksFirst') }}
                    </p>
                </v-card>
            </v-col>
        </v-row>
    </div>
</template>

<script setup>
import { computed } from 'vue';
import BookReadBadge from '@/components/BookReadBadge.vue';
import { formatSeriesIndex, hasSeriesIndex } from '@/utils/series-index';
import { sanitizeBookComments } from '@/utils/safe-html';

const props = defineProps({
    books: {
        type: Array,
        default: () => [],
    },
    showEmptyState: {
        type: Boolean,
        default: false,
    },
    showSeriesIndex: {
        type: Boolean,
        default: false,
    },
});

const render_books = computed(() => {
    return props.books.map( b => {
        return {
            ...b,
            comments: sanitizeBookComments(b.comments),
            href: b.href ?? '/book/' + b.id,
        };
    });
});
</script>

<style scoped>
.book-title {
    display: block;
    /*height: 1em;*/
    overflow-y: hidden;
    display: -webkit-box;
    -webkit-line-clamp: 1;
    -webkit-box-orient: vertical;
    text-overflow: clip;
    text-align: left;
    font-weight: bold;
}
.read-chip {
    margin-left: 6px;
    vertical-align: middle;
}
.series-index-chip {
    margin-left: 6px;
    vertical-align: middle;
}
.book-comments {
    overflow: hidden;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    text-overflow: clip;
    margin-top: 6px;
    text-align: left;
}
.book-comments p {
    font-size: small;
    margin-bottom: 0px;
    line-height: 1.6;
}
.book-list-card .v-row {
    margin-bottom: 0px;
}
.book-card-shell {
    height: 150px;
    overflow: hidden;
    box-shadow: 0 0 6px rgb(0 0 0 / 24%);
}
.book-card-shell > .v-row {
    height: 100%;
    margin: 0;
    flex-wrap: nowrap;
}
.page-title {
    font-weight: bold;
    text-align: left;
}
.new-legend {
    margin-top: 30px;
    margin-bottom: 20px;
}
.col-book-img {
    flex: 0 0 auto;
    width: auto;
    max-width: none;
    height: 100%;
    padding: 0;
    aspect-ratio: 11 / 15;
}
.book-cover {
    height: 100%;
}
.col-book-info {
    flex: 1 1 0;
    width: auto;
    max-width: none;
    min-width: 0;
    margin-left: 0;
    padding: 0;
}
</style>
