(function attachShareSuggestPipeline(root, factory) {
  const api = factory();
  if (root) root.ShareSuggestPipeline = api;
  if (typeof module === "object" && module.exports) module.exports = api;
})(typeof window !== "undefined" ? window : globalThis, function shareSuggestPipelineFactory() {
  function createSingleFlight() {
    let active = null;
    return {
      run(task) {
        if (active) return active;
        active = Promise.resolve().then(task).finally(() => {
          active = null;
        });
        return active;
      },
    };
  }

  return { createSingleFlight };
});
