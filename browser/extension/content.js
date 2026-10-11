// Desktop Playground bridge: content script.
// Reads ONLY the layout rectangles of visible page elements and sends them to the extension's service worker.
// Never reads text, attribute values, form values, URLs or cookies, and never modifies the page.
(() => {
  'use strict';
  if (window.top !== window) return;               // top frame only

  const CONFIG = {
    minW: 24, minH: 10,            // CSS px: smaller elements are not platforms
    maxAreaFrac: 0.6,              // elements covering more of the viewport are containers, not platforms
    maxCount: 250,
    minIntervalMs: 33,             // at most ~30 updates per second while scrolling
    heartbeatMs: 1000,
    selector: [
      'img', 'picture', 'svg', 'button', 'a', 'input', 'select', 'textarea', 'label',
      '[role=button]', '[role=tab]', '[role=link]', '[role=img]', '[role=menuitem]',
      'h1', 'h2', 'h3', 'h4', 'p', 'li', 'td', 'th', 'figure', 'article', 'header', 'nav', 'aside',
      '[class*="card"]', '[class*="Card"]', '[class*="tile"]', '[class*="thumb"]', '[class*="Thumb"]'
    ].join(','),
    // moving-video surfaces are not used yet; embeds and canvases are often animated
    exclude: 'video, iframe, canvas, embed, object'
  };
  // coarse structural kind only (no content): 1 image, 2 control, 3 link, 4 heading, 5 text block, 6 card/other
  const kindOf = (el) => {
    const t = el.tagName;
    if (t === 'IMG' || t === 'PICTURE' || t === 'SVG' || t === 'svg' || el.getAttribute('role') === 'img') return 1;
    if (t === 'BUTTON' || t === 'INPUT' || t === 'SELECT' || t === 'TEXTAREA' || t === 'LABEL' ||
        el.getAttribute('role') === 'button' || el.getAttribute('role') === 'tab' ||
        el.getAttribute('role') === 'menuitem') return 2;
    if (t === 'A' || el.getAttribute('role') === 'link') return 3;
    if (/^H[1-4]$/.test(t)) return 4;
    if (t === 'P' || t === 'LI' || t === 'TD' || t === 'TH') return 5;
    return 6;
  };

  const ids = new WeakMap();
  let nextId = 1;
  const idOf = (el) => { let i = ids.get(el); if (!i) { i = nextId++; ids.set(el, i); } return i; };

  const visibleTop = (el, r) => {
    // the element's top edge must be what the user actually sees there (not covered by a header/overlay)
    const y = r.top + 2;
    for (const x of [r.left + r.width / 2, r.left + 4, r.right - 4]) {
      const hit = document.elementFromPoint(x, y);
      if (hit && (hit === el || el.contains(hit))) return true;
    }
    return false;
  };

  function scan() {
    const vw = window.innerWidth, vh = window.innerHeight, va = vw * vh;
    const out = [];
    const seen = [];
    let nodes;
    try { nodes = document.querySelectorAll(CONFIG.selector); } catch (e) { return out; }
    for (const el of nodes) {
      const r = el.getBoundingClientRect();                                       // cheap checks first
      if (r.top < 0 || r.top > vh - 2 || r.right < 0 || r.left > vw) continue;   // top edge must be on screen
      if (r.width < CONFIG.minW || r.height < CONFIG.minH) continue;
      if (r.width * r.height > CONFIG.maxAreaFrac * va) continue;
      if (el.closest(CONFIG.exclude)) continue;
      const cs = getComputedStyle(el);
      if (cs.visibility !== 'visible' || cs.display === 'none' || parseFloat(cs.opacity) < 0.2) continue;
      if (!visibleTop(el, r)) continue;
      // nested duplicates (a > img, li > a ...): one platform per visible top edge
      const l = Math.max(0, r.left), rr = Math.min(vw, r.right);
      let dup = false;
      for (const s of seen) {
        if (Math.abs(s[1] - r.top) <= 3) {
          const ov = Math.min(s[2], rr) - Math.max(s[0], l);
          if (ov > 0.8 * Math.min(s[2] - s[0], rr - l)) { dup = true; break; }
        }
      }
      if (dup) continue;
      seen.push([l, r.top, rr]);
      out.push([idOf(el), kindOf(el), +r.left.toFixed(1), +r.top.toFixed(1), +r.width.toFixed(1), +r.height.toFixed(1)]);
    }
    out.sort((a, b) => b[4] - a[4]);
    return out.slice(0, CONFIG.maxCount);
  }

  let last = 0, pending = false, seq = 0;
  function send() {
    pending = false;
    last = performance.now();
    const visible = document.visibilityState === 'visible';
    const msg = {
      type: 'geom', seq: ++seq, visible,
      vw: window.innerWidth, vh: window.innerHeight, dpr: window.devicePixelRatio,
      sx: window.screenX, sy: window.screenY, ow: window.outerWidth, oh: window.outerHeight,
      scx: window.scrollX, scy: window.scrollY,
      els: visible ? scan() : []
    };
    try { chrome.runtime.sendMessage(msg); } catch (e) { /* extension reloaded: stop quietly */ }
  }
  function schedule() {
    if (pending) return;
    pending = true;
    const wait = Math.max(0, CONFIG.minIntervalMs - (performance.now() - last));
    // background tabs get no animation frames: send the "hidden" state right away so the app drops the platforms
    if (document.visibilityState !== 'visible') { setTimeout(send, 0); return; }
    setTimeout(() => requestAnimationFrame(send), wait);
  }

  addEventListener('scroll', schedule, { passive: true, capture: true });
  addEventListener('resize', schedule, { passive: true });
  addEventListener('load', schedule, { passive: true, capture: true });   // images finishing loading
  document.addEventListener('visibilitychange', schedule);
  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true, attributes: true,
                                                                      attributeFilter: ['class', 'style', 'hidden'] });
  setInterval(schedule, CONFIG.heartbeatMs);
  schedule();
})();
