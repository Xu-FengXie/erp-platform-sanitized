(function (global) {
  function aborted() {
    return new DOMException("查询已取消", "AbortError");
  }

  function pause(ms, signal) {
    return new Promise((resolve, reject) => {
      if (signal?.aborted) { reject(aborted()); return; }
      const cancel = () => { clearTimeout(timer); reject(aborted()); };
      const timer = setTimeout(() => { signal?.removeEventListener("abort", cancel); resolve(); }, ms);
      signal?.addEventListener("abort", cancel, { once: true });
    });
  }

  function createClient({ request, timeoutMs = 8000, delays = [250, 750], recordFailure = () => {} }) {
    return async function query(path, options = {}) {
      // Mutations bypass the retry policy, even if this helper is called by mistake.
      if (String(options.method || "GET").toUpperCase() !== "GET") return request(path, options);
      const { signal, onRetry = () => {}, networkDelays = delays, ...requestOptions } = options;
      for (let attempt = 0; ; attempt++) {
        if (signal?.aborted) throw aborted();
        const controller = new AbortController();
        const cancel = () => controller.abort();
        signal?.addEventListener("abort", cancel, { once: true });
        const started = Date.now();
        let timedOut = false;
        const timer = setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs);
        let retryDelay;
        try {
          return await request(path, { ...requestOptions, signal: controller.signal });
        } catch (error) {
          if (signal?.aborted) throw aborted();
          const failure = timedOut ? new Error("查询超时，请重试") : error;
          const networkFailure = !timedOut && error.name === "TypeError";
          if (networkFailure || timedOut || [502, 503, 504].includes(error.status)) {
            retryDelay = (networkFailure ? networkDelays : delays)[attempt];
          }
          recordFailure({ at: new Date().toISOString(), path: String(path).split("?")[0],
            attempt: attempt + 1, elapsed_ms: Date.now() - started,
            status: error.status || 0, reason: timedOut ? "timeout" : error.name,
            will_retry: retryDelay !== undefined });
          if (retryDelay === undefined) throw failure;
        } finally {
          clearTimeout(timer);
          signal?.removeEventListener("abort", cancel);
        }
        onRetry(attempt + 1);
        await pause(retryDelay, signal);
      }
    };
  }

  global.ShareQuery = { createClient };
})(window);
