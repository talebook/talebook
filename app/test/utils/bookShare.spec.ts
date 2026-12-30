import { afterEach, describe, expect, it, vi } from 'vitest';
import { copyText } from '@/utils/clipboard';
import { shareCardFileName } from '@/utils/bookShareCard';

describe('clipboard utils', () => {
    afterEach(() => {
        vi.restoreAllMocks();
        document.body.innerHTML = '';
    });

    it('returns false for empty text', async () => {
        await expect(copyText('')).resolves.toBe(false);
    });

    it('uses the Clipboard API in a secure context', async () => {
        const writeText = vi.fn().mockResolvedValue(undefined);
        Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } });
        Object.defineProperty(window, 'isSecureContext', { configurable: true, value: true });

        await expect(copyText('https://example.test/s/token')).resolves.toBe(true);
        expect(writeText).toHaveBeenCalledWith('https://example.test/s/token');
    });

    it('falls back to execCommand when Clipboard API is unavailable', async () => {
        Object.defineProperty(navigator, 'clipboard', { configurable: true, value: undefined });
        Object.defineProperty(window, 'isSecureContext', { configurable: true, value: false });
        const execCommand = vi.fn().mockReturnValue(true);
        document.execCommand = execCommand;

        await expect(copyText('http://nas.local/s/token')).resolves.toBe(true);
        expect(execCommand).toHaveBeenCalledWith('copy');
        expect(document.body.textContent).not.toContain('nas.local');
    });
});

describe('share card file name', () => {
    it('sanitizes path separators and reserved characters', () => {
        expect(shareCardFileName('a/b\\c:d*e?f"g<h>i|j')).toBe('a_b_c_d_e_f_g_h_i_j_share-card');
        expect(shareCardFileName('')).toBe('book_share-card');
    });
});
