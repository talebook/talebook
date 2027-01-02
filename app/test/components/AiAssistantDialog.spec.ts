import { flushPromises, mount } from '@vue/test-utils';
import { createVuetify } from 'vuetify';
import * as components from 'vuetify/components';
import * as directives from 'vuetify/directives';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

vi.mock('#i18n', () => ({
    useI18n: () => ({
        t: (key: string) => key,
    }),
}));

const storeRef = vi.hoisted(() => ({
    current: null as unknown as {
        user: { is_login: boolean };
        sys: { ai_assistant_enabled: boolean; ai_assistant_configured: boolean };
        loadUserInfo: ReturnType<typeof vi.fn>;
    },
}));

vi.mock('@/stores/main', async () => {
    const { reactive } = await import('vue');
    const store = reactive({
        user: {
            is_login: true,
        },
        sys: {
            ai_assistant_enabled: true,
            ai_assistant_configured: true,
        },
        loadUserInfo: vi.fn(),
    });
    storeRef.current = store;
    return { useMainStore: () => store };
});

const vuetify = createVuetify({ components, directives });
global.ResizeObserver = require('resize-observer-polyfill');
(globalThis as Record<string, unknown>).visualViewport = {
    addEventListener: () => {},
    removeEventListener: () => {},
    width: 1024,
    height: 768,
    scale: 1,
    offsetLeft: 0,
    offsetTop: 0,
};

class FakeWebSocket {
    static instances: FakeWebSocket[] = [];

    url: string;

    readyState = 0;

    sent: string[] = [];

    closed = false;

    onopen: ((event?: unknown) => void) | null = null;

    onmessage: ((event: { data: string }) => void) | null = null;

    onerror: ((event?: unknown) => void) | null = null;

    onclose: ((event: { code: number }) => void) | null = null;

    constructor(url: string) {
        this.url = url;
        FakeWebSocket.instances.push(this);
    }

    open() {
        this.readyState = 1;
        this.onopen?.({});
    }

    send(data: string) {
        this.sent.push(data);
    }

    close() {
        this.readyState = 3;
        this.closed = true;
        this.onclose?.({ code: 1000 });
    }

    emit(payload: Record<string, unknown>) {
        this.onmessage?.({ data: JSON.stringify(payload) });
    }

    drop(code = 1006) {
        this.readyState = 3;
        this.closed = true;
        this.onclose?.({ code });
    }
}

(globalThis as unknown as { WebSocket: typeof FakeWebSocket }).WebSocket = FakeWebSocket;

import AiAssistantDialog from '@/components/AiAssistantDialog.vue';

const storeState = storeRef.current;

function mountDialog() {
    return mount(AiAssistantDialog, {
        attachTo: document.body,
        global: {
            plugins: [vuetify],
        },
        props: {
            modelValue: true,
        },
    });
}

function element(testId: string): HTMLElement {
    const el = document.body.querySelector(`[data-testid="${testId}"]`) as HTMLElement | null;
    if (!el) {
        throw new Error(`element not found: ${testId}`);
    }
    return el;
}

function button(testId: string): HTMLButtonElement {
    return element(testId) as HTMLButtonElement;
}

async function typeMessage(wrapper: ReturnType<typeof mountDialog>, text: string) {
    const textarea = document.body.querySelector('[data-testid="assistant-input"] textarea') as HTMLTextAreaElement | null;
    if (!textarea) {
        throw new Error('assistant textarea not found');
    }
    textarea.value = text;
    textarea.dispatchEvent(new Event('input', { bubbles: true }));
    await wrapper.vm.$nextTick();
}

async function sendMessage(wrapper: ReturnType<typeof mountDialog>, text = '帮我找一本书') {
    await typeMessage(wrapper, text);
    button('assistant-send').click();
    await flushPromises();
    const ws = FakeWebSocket.instances[FakeWebSocket.instances.length - 1];
    expect(ws).toBeTruthy();
    expect(ws.url).toContain('/api/assistant/ws');
    ws.open();
    await flushPromises();
    return ws;
}

async function emit(wrapper: ReturnType<typeof mountDialog>, ws: FakeWebSocket, payload: Record<string, unknown>) {
    ws.emit(payload);
    await wrapper.vm.$nextTick();
    await flushPromises();
}

describe('AiAssistantDialog.vue', () => {
    beforeEach(() => {
        FakeWebSocket.instances = [];
        storeState.user.is_login = true;
        storeState.sys.ai_assistant_enabled = true;
        storeState.sys.ai_assistant_configured = true;
        storeState.loadUserInfo.mockReset();
        Object.defineProperty(navigator, 'clipboard', {
            configurable: true,
            value: { writeText: vi.fn().mockResolvedValue(undefined) },
        });
    });

    afterEach(() => {
        document.body.innerHTML = '';
    });

    it('shows empty state, unconfigured hint, and enables sending after typing', async () => {
        storeState.sys.ai_assistant_configured = false;
        const wrapper = mountDialog();
        await flushPromises();

        expect(document.body.textContent).toContain('aiAssistant.emptyTitle');
        expect(element('assistant-unconfigured-banner')).toBeTruthy();
        expect(button('assistant-send').disabled).toBe(true);

        await typeMessage(wrapper, '你好');
        expect(button('assistant-send').disabled).toBe(false);

        button('assistant-close').click();
        await wrapper.vm.$nextTick();
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
        wrapper.unmount();
    });

    it('streams answer deltas, shows tool status, and supports copy and hint', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        const ws = await sendMessage(wrapper, '帮我找书');

        expect(ws.sent).toEqual([JSON.stringify({ type: 'chat', message: '帮我找书' })]);
        expect(document.body.textContent).toContain('aiAssistant.thinking');

        await emit(wrapper, ws, { type: 'delta', channel: 'thinking', content: '内部思考' });
        expect(document.body.textContent).not.toContain('内部思考');
        await emit(wrapper, ws, { type: 'delta', channel: 'content', content: '找到了' });
        expect(document.body.textContent).toContain('找到了');

        await emit(wrapper, ws, { type: 'tool_status', status: 'running', tool: 'search_books', call_id: 'c1' });
        expect(document.body.textContent).toContain('search_books · aiAssistant.toolRunning');
        await emit(wrapper, ws, {
            type: 'tool_status',
            status: 'done',
            tool: 'search_books',
            call_id: 'c1',
            summary: '1 本书',
        });
        expect(document.body.textContent).toContain('search_books · aiAssistant.toolDone');

        await emit(wrapper, ws, {
            type: 'done',
            content: '找到了《百年孤独》',
            truncated: true,
            hint: '已达到单轮工具调用上限',
            error: null,
        });
        expect(document.body.textContent).toContain('找到了《百年孤独》');
        expect(document.body.textContent).toContain('已达到单轮工具调用上限');
        expect(button('assistant-retry')).toBeTruthy();

        button('assistant-copy').click();
        await flushPromises();
        expect(navigator.clipboard.writeText).toHaveBeenCalledWith('找到了《百年孤独》');
        expect(document.body.textContent).toContain('aiAssistant.copied');
        wrapper.unmount();
    });

    it('requires confirmation for destructive and bulk tools and sends the chosen answer', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        const ws = await sendMessage(wrapper, '删除这本书');

        await emit(wrapper, ws, {
            type: 'confirmation_required',
            request_id: 'req-1',
            tool: 'delete_book',
            impact: '将永久删除《百年孤独》，删除后无法恢复。',
            destructive: true,
            bulk: false,
        });
        expect(document.body.textContent).toContain('aiAssistant.confirmationTitle');
        expect(document.body.textContent).toContain('将永久删除《百年孤独》');
        expect(button('assistant-confirm-approve').disabled).toBe(false);

        button('assistant-confirm-approve').click();
        await wrapper.vm.$nextTick();
        expect(ws.sent.at(-1)).toBe(JSON.stringify({ type: 'confirm', request_id: 'req-1', approved: true }));
        expect(button('assistant-confirm-approve').disabled).toBe(true);

        await emit(wrapper, ws, {
            type: 'confirmation_required',
            request_id: 'req-2',
            tool: 'batch_update_metadata',
            impact: '将批量修改 2 本书的元数据。',
            destructive: false,
            bulk: true,
        });
        button('assistant-confirm-cancel').click();
        await wrapper.vm.$nextTick();
        expect(ws.sent.at(-1)).toBe(JSON.stringify({ type: 'confirm', request_id: 'req-2', approved: false }));
        wrapper.unmount();
    });

    it('shows model and tool errors and closes when assistant is disabled by server', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        let ws = await sendMessage(wrapper, '问题一');

        await emit(wrapper, ws, {
            type: 'error',
            code: 'assistant.unconfigured',
            message: 'AI 模型尚未配置',
        });
        expect(document.body.textContent).toContain('AI 模型尚未配置');
        expect(document.body.textContent).toContain('aiAssistant.retry');

        ws = await sendMessage(wrapper, '问题二');
        await emit(wrapper, ws, { type: 'done', content: '', error: 'tool_failed', truncated: false });
        expect(document.body.textContent).toContain('aiAssistant.errors.toolFailed');

        ws = await sendMessage(wrapper, '问题三');
        await emit(wrapper, ws, {
            type: 'error',
            code: 'assistant.disabled',
            message: '站内 AI 助手未开启',
        });
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
        expect(ws.closed).toBe(true);
        wrapper.unmount();
    });

    it('retries the last question and reuses the connection context', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        const ws = await sendMessage(wrapper, '推荐一本书');
        await emit(wrapper, ws, { type: 'done', content: '推荐《百年孤独》', truncated: false });

        button('assistant-retry').click();
        await wrapper.vm.$nextTick();
        await flushPromises();

        expect(ws.sent.at(-1)).toBe(JSON.stringify({ type: 'retry' }));
        expect(document.body.textContent).toContain('推荐一本书');
        expect(document.body.textContent).toContain('aiAssistant.thinking');
        const userMessages = document.body.querySelectorAll('[data-role="user"]');
        expect(userMessages).toHaveLength(1);
        wrapper.unmount();
    });

    it('reports network disconnect with partial content and handles auth close codes', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        let ws = await sendMessage(wrapper, '继续回答');
        await emit(wrapper, ws, { type: 'delta', channel: 'content', content: '部分结果' });
        ws.drop(1006);
        await wrapper.vm.$nextTick();
        await flushPromises();
        expect(document.body.textContent).toContain('部分结果');
        expect(document.body.textContent).toContain('aiAssistant.errors.network');

        ws = await sendMessage(wrapper, '登录过期');
        ws.drop(4401);
        await wrapper.vm.$nextTick();
        await flushPromises();
        expect(document.body.textContent).toContain('aiAssistant.errors.loginRequired');
        expect(storeState.loadUserInfo).toHaveBeenCalled();
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);
        wrapper.unmount();
    });

    it('closes the socket when logging out, disabling the module, or unmounting', async () => {
        const wrapper = mountDialog();
        await flushPromises();
        let ws = await sendMessage(wrapper, '会话一');

        storeState.user.is_login = false;
        await wrapper.vm.$nextTick();
        expect(ws.closed).toBe(true);
        expect(wrapper.emitted('update:modelValue')?.at(-1)).toEqual([false]);

        storeState.user.is_login = true;
        storeState.sys.ai_assistant_enabled = false;
        await wrapper.vm.$nextTick();
        expect(ws.closed).toBe(true);

        storeState.sys.ai_assistant_enabled = true;
        ws = await sendMessage(wrapper, '会话二');
        wrapper.unmount();
        expect(ws.closed).toBe(true);
    });
});
