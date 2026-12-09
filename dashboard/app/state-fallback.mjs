/** @param {(signal: AbortSignal) => Promise<unknown>} loadState */
export function startStateFallback(loadState, delay = 10_000) {
  let timer;
  let request;

  function refresh() {
    request?.abort();
    request = new AbortController();
    void loadState(request.signal).catch(() => {});
    timer = setTimeout(refresh, delay);
  }

  function stop() {
    clearTimeout(timer);
    request?.abort();
    request = undefined;
  }

  function reset() {
    stop();
    timer = setTimeout(refresh, delay);
  }

  reset();
  return { reset, stop };
}
