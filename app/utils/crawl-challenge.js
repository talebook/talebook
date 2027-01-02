// 反爬挑战共享状态：backend() 遇到 403 + crawl 场景时挂起原请求，
// 由 CrawlChallengeDialog 在全局渲染验证码；验证通过后恢复并重发原请求。
import { reactive } from 'vue'

export const crawlChallengeState = reactive({
    open: false,
    resolve: null,
})

export function requestCrawlChallenge() {
    return new Promise((resolve) => {
        crawlChallengeState.open = true
        crawlChallengeState.resolve = resolve
    })
}

export function resolveCrawlChallenge() {
    crawlChallengeState.open = false
    const resolve = crawlChallengeState.resolve
    crawlChallengeState.resolve = null
    if (resolve) resolve()
}

export function closeCrawlChallenge() {
    crawlChallengeState.open = false
    const resolve = crawlChallengeState.resolve
    crawlChallengeState.resolve = null
    if (resolve) resolve(false)
}
