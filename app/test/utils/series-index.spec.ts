import { describe, expect, it } from 'vitest';
import { formatSeriesIndex, hasSeriesIndex } from '../../utils/series-index';

describe('series-index utils', () => {
    it('formats integer and decimal indexes without trailing zeroes', () => {
        expect(formatSeriesIndex(1.0)).toBe('1');
        expect(formatSeriesIndex('2.50')).toBe('2.5');
        expect(formatSeriesIndex(0)).toBe('0');
    });

    it('returns an empty string for missing or invalid indexes', () => {
        for (const value of [null, undefined, '', 'abc', -1, Number.NaN, Number.POSITIVE_INFINITY]) {
            expect(formatSeriesIndex(value)).toBe('');
            expect(hasSeriesIndex(value)).toBe(false);
        }
        expect(hasSeriesIndex(1.5)).toBe(true);
    });
});
