// 反爬挑战共享状态：多个并发请求同时被挑战时共享同一个 Promise，
// 验证通过（或取消 / fail-closed）后统一 settle，所有挂起请求按结果重发或透传原始 403。
import { reactive } from 'vue'

export const crawlChallengeState = reactive({
    open: false,
})

let pendingPromise = null
let pendingResolve = null
let listenerCount = 0

export function registerCrawlChallengeListener() {
    listenerCount += 1
    let registered = true
    return () => {
        if (!registered) return
        registered = false
        listenerCount = Math.max(0, listenerCount - 1)
    }
}

export function hasCrawlChallengeListener() {
    return listenerCount > 0
}

export function requestCrawlChallenge() {
    // 没有任何已挂载的验证码弹窗时直接放弃等待，避免请求永久挂起。
    if (listenerCount === 0) return Promise.resolve(false)
    if (pendingPromise) return pendingPromise
    pendingPromise = new Promise((resolve) => {
        pendingResolve = resolve
        crawlChallengeState.open = true
    }).then((passed) => {
        pendingPromise = null
        pendingResolve = null
        crawlChallengeState.open = false
        return passed
    })
    return pendingPromise
}

export function resolveCrawlChallenge() {
    if (pendingResolve) pendingResolve(true)
}

export function closeCrawlChallenge() {
    if (pendingResolve) pendingResolve(false)
}
