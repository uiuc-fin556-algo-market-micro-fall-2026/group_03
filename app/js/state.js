// One state object for the whole app (phase 5c): which run, which moment, which view.
// Views read it; the shell writes it and mirrors it in the URL hash.

export function createStore(initial) {
  let state = { ...initial };
  const subs = new Set();
  return {
    get: () => state,
    set(patch) {
      const changed = Object.keys(patch).filter((k) => patch[k] !== state[k]);
      if (!changed.length) return;
      state = { ...state, ...patch };
      for (const f of [...subs]) f(state, changed);
    },
    subscribe(f) {
      subs.add(f);
      return () => subs.delete(f);
    },
  };
}

/** Wait ``ms`` after the last call before running ``f`` (scrubbing re-queries once it settles). */
export function debounce(f, ms) {
  let t = null;
  return (...args) => {
    if (t !== null) clearTimeout(t);
    t = setTimeout(() => {
      t = null;
      f(...args);
    }, ms);
  };
}
