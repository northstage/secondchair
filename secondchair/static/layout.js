// Reading comfort: collapse the left bar and scale the answer text. Both are per-browser conveniences, kept in
// localStorage when it is available and never needed for the page to work.
(() => {
  const store = {
    get(key) { try { return localStorage.getItem(key); } catch (err) { return null; } },
    set(key, value) { try { localStorage.setItem(key, value); } catch (err) { /* private window: the choice just does not stick */ } },
  };
  const body = document.body;
  const toggle = document.getElementById("side-toggle");
  const down = document.getElementById("size-down");
  const up = document.getElementById("size-up");

  function setSide(collapsed) {
    body.dataset.side = collapsed ? "collapsed" : "open";
    toggle.setAttribute("aria-expanded", String(!collapsed));
    toggle.title = collapsed ? "Show the left bar ([)" : "Hide the left bar ([)";
    store.set("sc.side", body.dataset.side);
  }

  const STEPS = [0.85, 1, 1.15, 1.3, 1.5, 1.75];
  let step = Math.max(0, STEPS.indexOf(Number(store.get("sc.scale"))));
  if (step < 0 || !STEPS.includes(Number(store.get("sc.scale")))) step = 1;

  function setScale(index) {
    step = Math.min(STEPS.length - 1, Math.max(0, index));
    document.documentElement.style.setProperty("--scale", String(STEPS[step]));
    down.disabled = step === 0;
    up.disabled = step === STEPS.length - 1;
    store.set("sc.scale", String(STEPS[step]));
  }

  toggle.addEventListener("click", () => setSide(body.dataset.side !== "collapsed"));
  down.addEventListener("click", () => setScale(step - 1));
  up.addEventListener("click", () => setScale(step + 1));
  document.addEventListener("keydown", (event) => {
    if (event.key !== "[" || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.target instanceof Element && event.target.closest("input, textarea, select, [contenteditable='true']")) return;
    setSide(body.dataset.side !== "collapsed");
  });

  setSide(store.get("sc.side") === "collapsed");
  setScale(step);
})();
