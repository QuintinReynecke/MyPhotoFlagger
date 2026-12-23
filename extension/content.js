// Runs in the page the parent is already looking at, in their own logged-in
// session. It only reads: no clicks, no scrolling, no credentials.
(() => {
  const urls = [];
  const seen = new Set();
  const push = (url, w, h) => {
    if (!url) return;
    const trimmed = String(url).trim();
    if (!trimmed || trimmed.startsWith('blob:') || trimmed.startsWith('data:')) return;
    if (seen.has(trimmed)) return;
    seen.add(trimmed);
    urls.push({ url: trimmed, w: Math.round(w || 0), h: Math.round(h || 0) });
  };
  const fromSrcset = (srcset) => {
    if (!srcset) return null;
    let best = null;
    let bestScore = -1;
    for (const part of srcset.split(',')) {
      const bits = part.trim().split(/\s+/);
      if (!bits[0]) continue;
      const d = bits[1] || '';
      const score = d.endsWith('w') ? parseFloat(d) : d.endsWith('x') ? parseFloat(d) * 1000 : 0;
      if (score >= bestScore) { best = bits[0]; bestScore = score; }
    }
    return best;
  };

  const visit = (root, depth) => {
    if (!root || depth > 3) return;
    let nodes;
    try { nodes = root.querySelectorAll('*'); } catch (err) { return; }
    for (const el of nodes) {
      const tag = el.tagName;
      if (tag === 'IMG') {
        const w = el.naturalWidth || el.width || el.clientWidth;
        const h = el.naturalHeight || el.height || el.clientHeight;
        push(el.currentSrc || el.src, w, h);
        push(fromSrcset(el.getAttribute('srcset')), w, h);
        ['data-src', 'data-original', 'data-lazy-src', 'data-full-src'].forEach((attr) => {
          const value = el.getAttribute(attr);
          if (value) push(value, w, h);
        });
      } else if (tag === 'VIDEO' && el.poster) {
        push(el.poster, el.videoWidth || el.clientWidth, el.videoHeight || el.clientHeight);
      } else if (tag === 'SOURCE' && el.parentElement && el.parentElement.tagName === 'PICTURE') {
        push(fromSrcset(el.getAttribute('srcset')), 0, 0);
      }
      if (tag === 'IFRAME') {
        try {
          const doc = el.contentDocument;
          if (doc && doc.body) visit(doc, depth + 1);
        } catch (err) { /* cross-origin frame */ }
      }
      try {
        const bg = getComputedStyle(el).backgroundImage;
        if (bg && bg.startsWith('url(')) {
          push(bg.slice(4, -1).replace(/^["']|["']$/g, ''), el.clientWidth, el.clientHeight);
        }
      } catch (err) { /* detached */ }
      if (el.shadowRoot) visit(el.shadowRoot, depth + 1);
    }
  };
  visit(document, 0);

  const looksLikeImage = (v) => /^https?:\/\/[^\s"']+\.(jpe?g|png|webp|avif|gif)(\?[^\s"']*)?$/i.test(v);
  const harvestJson = (text) => {
    let parsed;
    try { parsed = JSON.parse(text || 'null'); } catch (err) { return; }
    const queue = [parsed];
    let guard = 0;
    while (queue.length && guard++ < 3000) {
      const item = queue.shift();
      if (!item) continue;
      if (typeof item === 'string') { if (looksLikeImage(item)) push(item, 0, 0); continue; }
      if (typeof item !== 'object') continue;
      for (const value of Object.values(item)) queue.push(value);
    }
  };
  document.querySelectorAll('script[type="application/json"], script#__NEXT_DATA__').forEach((node) => {
    harvestJson(node.textContent || '');
  });

  const meta = (selector) => {
    const el = document.querySelector(selector);
    return el ? (el.getAttribute('content') || '').trim() : '';
  };
  const heading = document.querySelector('h1');
  return {
    url: location.href,
    page_title: (document.title || '').trim(),
    account_name: meta('meta[property="profile:username"]') || (heading ? (heading.innerText || '').trim().slice(0, 120) : ''),
    page_html: document.documentElement ? document.documentElement.outerHTML.slice(0, 2_000_000) : '',
    images: urls.slice(0, 60)
  };
})();
