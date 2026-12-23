// One-click fallback when installing an extension is too much: open KidGuard,
// copy the token, then run this file as a bookmarklet on the page you are
// looking at. It can only send images this page's own origin allows it to read,
// so the extension is the more reliable path.
(async () => {
  const API = localStorage.getItem('kidguardApi') || 'http://127.0.0.1:12000';
  let token = localStorage.getItem('kidguardToken');
  if (!token) {
    token = window.prompt('Paste the KidGuard local token (shown in the app):') || '';
    if (!token) return;
    localStorage.setItem('kidguardToken', token);
  }

  const urls = [];
  const seen = new Set();
  const push = (url) => {
    if (!url) return;
    const trimmed = String(url).trim();
    if (!trimmed || trimmed.startsWith('data:') || trimmed.startsWith('blob:')) return;
    if (seen.has(trimmed)) return;
    seen.add(trimmed);
    urls.push(trimmed);
  };

  const visit = (root, depth) => {
    if (!root || depth > 3) return;
    for (const el of root.querySelectorAll('*')) {
      if (el.tagName === 'IMG') push(el.currentSrc || el.src);
      if (el.tagName === 'VIDEO' && el.poster) push(el.poster);
      if (el.tagName === 'IFRAME') {
        try {
          if (el.contentDocument && el.contentDocument.body) visit(el.contentDocument, depth + 1);
        } catch (err) { /* cross-origin */ }
      }
      try {
        const bg = getComputedStyle(el).backgroundImage;
        if (bg && bg.startsWith('url(')) push(bg.slice(4, -1).replace(/^["']|["']$/g, ''));
      } catch (err) { /* detached */ }
      if (el.shadowRoot) visit(el.shadowRoot, depth + 1);
    }
  };
  visit(document, 0);

  const toDataUrl = async (url) => {
    const response = await fetch(url, { credentials: 'omit' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const blob = await response.blob();
    if (!blob.type.startsWith('image/') || blob.type.includes('svg')) throw new Error('not a bitmap');
    if (blob.size > 25 * 1024 * 1024) throw new Error('too large');
    return await new Promise((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => resolve(reader.result);
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  };

  const images = [];
  let skipped = 0;
  for (const url of urls.slice(0, 40)) {
    try {
      images.push({ url, data_url: await toDataUrl(url) });
    } catch (err) {
      skipped += 1;
    }
  }

  const response = await fetch(`${API}/api/ingest/browser-capture`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${token}` },
    body: JSON.stringify({
      url: location.href,
      page_title: document.title || '',
      account_name: (document.querySelector('h1')?.innerText || '').slice(0, 120),
      images
    })
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    alert(`KidGuard refused the capture: ${body.detail || response.status}`);
    return;
  }
  const findings = body.findings || [];
  const summary = findings.length
    ? `${findings.length} finding(s):\n` +
      findings.map((f) => `#${f.id} ${f.review_tier || 'review'} (${Number(f.confidence || 0).toFixed(1)}%)`).join('\n')
    : `Checked ${body.media_scored} of ${body.images_seen} picture(s) — no match.`;
  alert(`${summary}\n${skipped ? `${skipped} picture(s) this page would not let the bookmarklet read.\n` : ''}Open KidGuard to review the evidence.`);
})();
