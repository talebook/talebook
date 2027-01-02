import { describe, it, expect, beforeEach } from 'vitest';
import {
    crawlChallengeState,
    hasCrawlChallengeListener,
    registerCrawlChallengeListener,
    requestCrawlChallenge,
    resolveCrawlChallenge,
    closeCrawlChallenge,
} from '~/utils/crawl-challenge';

describe('crawl challenge shared promise', () => {
    let unregister = null;

    beforeEach(() => {
        if (unregister) {
            unregister();
            unregister = null;
        }
        if (crawlChallengeState.open) {
            closeCrawlChallenge();
        }
    });

    it('没有任何弹窗监听者时立即返回 false，不挂起请求', async () => {
        expect(hasCrawlChallengeListener()).toBe(false);
        await expect(requestCrawlChallenge()).resolves.toBe(false);
        expect(crawlChallengeState.open).toBe(false);
    });

    it('并发被挑战的请求共享同一个 Promise，验证通过后全部继续', async () => {
        unregister = registerCrawlChallengeListener();
        expect(hasCrawlChallengeListener()).toBe(true);

        const first = requestCrawlChallenge();
        const second = requestCrawlChallenge();
        const third = requestCrawlChallenge();
        expect(first).toBe(second);
        expect(second).toBe(third);
        expect(crawlChallengeState.open).toBe(true);

        resolveCrawlChallenge();
        const results = await Promise.all([first, second, third]);
        expect(results).toEqual([true, true, true]);
        expect(crawlChallengeState.open).toBe(false);

        // 挑战结束后可以再次发起新的挑战
        const next = requestCrawlChallenge();
        expect(crawlChallengeState.open).toBe(true);
        closeCrawlChallenge();
        await expect(next).resolves.toBe(false);
    });

    it('用户取消时挂起请求统一 resolve(false)', async () => {
        unregister = registerCrawlChallengeListener();
        const pending = requestCrawlChallenge();
        const pending2 = requestCrawlChallenge();
        closeCrawlChallenge();
        await expect(pending).resolves.toBe(false);
        await expect(pending2).resolves.toBe(false);
        expect(crawlChallengeState.open).toBe(false);
    });
});
