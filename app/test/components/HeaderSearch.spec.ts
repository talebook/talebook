// @vitest-environment nuxt
import { mockNuxtImport } from '@nuxt/test-utils/runtime';
import { flushPromises, mount } from '@vue/test-utils';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HeaderSearch from '@/components/HeaderSearch.vue';

vi.mock('#i18n', () => ({
    useI18n: () => ({
        locale: { value: 'zh-CN' },
        locales: { value: [{ code: 'zh-CN', name: '简体中文' }] },
        setLocale: vi.fn(),
        t: (key: string) => key,
    }),
}));

const { backend, push } = vi.hoisted(() => ({ backend: vi.fn(), push: vi.fn() }));
mockNuxtImport('useNuxtApp', (original) => {
    const proxies = new WeakMap<object, unknown>();
    return () => {
        const app = original();
        if (!app) return app;
        let proxy = proxies.get(app);
        if (!proxy) {
            proxy = new Proxy(app, {
                get(target, prop) {
                    if (prop === '$backend') return backend;
                    return Reflect.get(target, prop, target);
                },
            });
            proxies.set(app, proxy);
        }
        return proxy;
    };
});
mockNuxtImport('useRouter', (original) => () => ({ ...(original() || {}), push }));

function mountSearch() {
    return mount({
        components: { HeaderSearch },
        data: () => ({ name: '', field: 'all' }),
        template: [
            '<HeaderSearch v-model="name" :field="field" label="Search" v-slot="{ inputProps, submitOriginal }">',
            '<input v-bind="inputProps" v-model="name">',
            '<button type="button" @click="submitOriginal">Search</button>',
            '</HeaderSearch>',
        ].join(''),
    });
}

const suggestions = (...items: string[]) => ({ err: 'ok', items: items.map(name => ({ name, query: name })) });

describe('shared header search', () => {
    beforeEach(() => {
        vi.useFakeTimers();
        backend.mockReset();
        push.mockReset();
    });
    afterEach(() => vi.useRealTimers());

    it('ignores old responses when the same input reappears', async () => {
        const resolvers: ((value: ReturnType<typeof suggestions>) => void)[] = [];
        backend.mockImplementation(() => new Promise(resolve => resolvers.push(resolve)));
        const wrapper = mountSearch();
        const input = wrapper.get('input');
        await input.trigger('focusin');
        for (const term of ['余', '金', '余']) {
            await input.setValue(term);
            await vi.advanceTimersByTimeAsync(250);
        }
        expect(backend).toHaveBeenCalledTimes(3);
        expect(backend.mock.calls[0]?.[1].signal.aborted).toBe(true);

        resolvers[2]?.(suggestions('餘華'));
        resolvers[1]?.(suggestions('史蒂芬·金'));
        resolvers[0]?.(suggestions('余秋雨'));
        await flushPromises();
        expect(wrapper.findAll('[role="option"]').map(option => option.text())).toEqual(['餘華']);

        await input.trigger('keydown', { key: 'ArrowDown' });
        expect(input.attributes('aria-activedescendant')).toBe(wrapper.get('[role="option"]').attributes('id'));
        await wrapper.get('button').trigger('click');
        expect(push).toHaveBeenCalledExactlyOnceWith({ path: '/search', query: { name: '余' } });
        wrapper.unmount();
    });

    it('waits for composition to end and guards both keyboard and form submission', async () => {
        backend.mockResolvedValue(suggestions('餘華'));
        const wrapper = mountSearch();
        const input = wrapper.get('input');
        await input.trigger('focusin');
        await input.trigger('compositionstart');
        input.element.value = 'yu';
        await input.trigger('input', { isComposing: true });
        await input.trigger('keydown', { key: 'Enter', isComposing: true });
        await wrapper.get('form').trigger('submit');
        await vi.advanceTimersByTimeAsync(500);
        expect(backend).not.toHaveBeenCalled();
        expect(push).not.toHaveBeenCalled();

        input.element.value = '余';
        await input.trigger('compositionend');
        await wrapper.get('form').trigger('submit');
        expect(push).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(250);
        expect(backend).toHaveBeenCalledTimes(1);
        expect(backend.mock.calls[0]?.[0]).toBe('/search/suggestions?name=%E4%BD%99&field=all');

        await input.trigger('keydown', { key: 'Enter', keyCode: 229 });
        await wrapper.get('form').trigger('submit');
        expect(push).not.toHaveBeenCalled();
        await vi.advanceTimersByTimeAsync(1);
        await input.trigger('keydown', { key: 'Enter' });
        expect(push).toHaveBeenCalledExactlyOnceWith({ path: '/search', query: { name: '余' } });
        wrapper.unmount();
    });

    it('follows field changes, discards late results on Escape or blur and keeps ordinary search on failure', async () => {
        backend.mockResolvedValueOnce(suggestions('餘華'));
        let resolveLate: ((value: ReturnType<typeof suggestions>) => void) | undefined;
        backend.mockImplementationOnce(() => new Promise(resolve => { resolveLate = resolve; }));
        backend.mockRejectedValueOnce(new Error('offline'));
        const wrapper = mountSearch();
        const input = wrapper.get('input');
        await input.trigger('focusin');
        await input.setValue('余');
        await vi.advanceTimersByTimeAsync(250);
        expect(input.attributes('aria-expanded')).toBe('true');

        wrapper.vm.field = 'author';
        await wrapper.vm.$nextTick();
        expect(input.attributes('aria-expanded')).toBe('false');
        await vi.advanceTimersByTimeAsync(250);
        expect(backend.mock.calls[1]?.[0]).toContain('field=author');
        await input.trigger('keydown', { key: 'Escape' });
        resolveLate?.(suggestions('餘華'));
        await flushPromises();
        expect(input.attributes('aria-expanded')).toBe('false');

        await input.setValue('雨');
        await input.trigger('focusout');
        await vi.advanceTimersByTimeAsync(250);
        expect(backend).toHaveBeenCalledTimes(2);
        await input.trigger('focusin');
        await vi.advanceTimersByTimeAsync(250);
        expect(input.attributes('aria-expanded')).toBe('false');
        await input.trigger('keydown', { key: 'Enter' });
        expect(push).toHaveBeenCalledExactlyOnceWith({ path: '/search', query: { name: 'author:雨' } });
        wrapper.unmount();
    });
});
