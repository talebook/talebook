import { afterEach, describe, expect, it, vi } from 'vitest';
import '../../public/static/reader-key-guard.js';

const guard = (window as unknown as {
    __talebookReaderKeyGuard: {
        isBlockedTarget: (target: EventTarget | null) => boolean;
        isPagingKey: (event: KeyboardEvent) => boolean;
        shouldBlockKeyup: (event: KeyboardEvent) => boolean;
    };
}).__talebookReaderKeyGuard;

let readerKeyup: ReturnType<typeof vi.fn> | null = null;

function fireKey(target: EventTarget, init: KeyboardEventInit = {}) {
    target.dispatchEvent(new KeyboardEvent('keyup', {
        key: 'ArrowRight',
        bubbles: true,
        cancelable: true,
        ...init,
    }));
}

afterEach(() => {
    if (readerKeyup) {
        document.removeEventListener('keyup', readerKeyup);
        readerKeyup = null;
    }
    document.body.innerHTML = '';
});

describe('reader key guard', () => {
    it('lets the reader turn pages from the reading body', () => {
        readerKeyup = vi.fn();
        document.addEventListener('keyup', readerKeyup);

        fireKey(document.body, { key: 'ArrowRight' });
        expect(readerKeyup).toHaveBeenCalledTimes(1);
    });

    it.each([
        ['input', '<input type="text">'],
        ['textarea', '<textarea></textarea>'],
        ['select', '<select><option>1</option></select>'],
        ['contenteditable', '<div contenteditable="true"><span>editable</span></div>'],
        ['dialog', '<div role="dialog"><span>dialog text</span></div>'],
        ['menu', '<div class="v-overlay"><span>menu item</span></div>'],
        ['button', '<button type="button">toolbar</button>'],
    ])('does not hijack arrow keys inside %s', (_name, markup) => {
        document.body.innerHTML = markup;
        const target = document.body.querySelector('input, textarea, select, span, button') || document.body.firstElementChild!;
        readerKeyup = vi.fn();
        document.addEventListener('keyup', readerKeyup);

        fireKey(target, { key: 'ArrowRight' });
        expect(readerKeyup).not.toHaveBeenCalled();
        expect(guard.isBlockedTarget(target)).toBe(true);
    });

    it('ignores modified arrows even from the reading body', () => {
        readerKeyup = vi.fn();
        document.addEventListener('keyup', readerKeyup);

        for (const modifier of ['ctrlKey', 'metaKey', 'altKey', 'shiftKey'] as const) {
            fireKey(document.body, { key: 'ArrowLeft', [modifier]: true });
        }
        expect(readerKeyup).not.toHaveBeenCalled();
        expect(guard.shouldBlockKeyup(new KeyboardEvent('keyup', { key: 'ArrowDown', ctrlKey: true }))).toBe(true);
    });

    it('leaves non-paging keys for the focused control', () => {
        document.body.innerHTML = '<input type="text">';
        const input = document.body.querySelector('input')!;
        readerKeyup = vi.fn();
        document.addEventListener('keyup', readerKeyup);

        fireKey(input, { key: 'Enter', code: 'Enter', keyCode: 13 });
        expect(readerKeyup).toHaveBeenCalledTimes(1);
    });
});
