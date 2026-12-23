// Service worker: fetches the pictures the page is showing and posts them to
// KidGuard on 127.0.0.1. The extension's host permissions make these fetches
// work for CDN images that a content script could not read itself.
const DEFAULTS = { apiBase: 'http://127.0.0.1:12000', token: '' };
const MAX_IMAGES = 40;
const MAX_BYTES = 25 * 1024 * 1024;

async function settings() {
  const stored = await chrome.storage.local.get(DEFAULTS);
  return { ...DEFAULTS, ...stored };
}

function toBase64(buffer) {
  const bytes = new Uint8Array(buffer);
  let binary = '';
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    binary += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return btoa(binary);
}

async function fetchAsDataUrl(url) {
  const response = await fetch(url, { credentials: 'omit' });
  if (!response.ok) {
    return { error: `HTTP ${response.status}` };
  }
  const type = (response.headers.get('content-type') || '').split(';')[0].trim();
  if (!type.startsWith('image/') || type.includes('svg')) {
    return { error: `not a bitmap image (${type || 'unknown type'})` };
  }
  const buffer = await response.arrayBuffer();
  if (!buffer.byteLength || buffer.byteLength > MAX_BYTES) {
    return { error: 'image size outside the accepted range' };
  }
  return { data_url: `data:${type};base64,${toBase64(buffer)}` };
}

async function capture(tabId) {
  const config = await settings();
  const [injection] = await chrome.scripting.executeScript({
    target: { tabId },
    files: ['content.js']
  });
  const page = injection?.result || { images: [] };
  const images = [];
  const skipped = [];

  for (const candidate of (page.images || []).slice(0, MAX_IMAGES)) {
    try {
      const fetched = await fetchAsDataUrl(candidate.url);
      if (fetched.data_url) {
        images.push({ url: candidate.url, data_url: fetched.data_url });
      } else {
        skipped.push(`${candidate.url}: ${fetched.error}`);
      }
    } catch (err) {
      skipped.push(`${candidate.url}: ${String(err).slice(0, 80)}`);
    }
  }

  let screenshot = null;
  try {
    screenshot = await chrome.tabs.captureVisibleTab({ format: 'png' });
  } catch (err) {
    skipped.push('viewport screenshot unavailable');
  }

  const payload = {
    url: page.url,
    page_title: page.page_title || '',
    account_name: page.account_name || '',
    page_html: page.page_html || '',
    screenshot_data_url: screenshot || undefined,
    images
  };

  const response = await fetch(`${config.apiBase}/api/ingest/browser-capture`, {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      Authorization: `Bearer ${config.token}`
    },
    body: JSON.stringify(payload)
  });
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(body.detail || `KidGuard answered HTTP ${response.status}`);
  }
  body.skipped = skipped;
  body.captured = images.length;
  await chrome.storage.local.set({ lastResult: body, lastCapturedAt: Date.now() });

  const findings = (body.findings || []).length;
  await chrome.action.setBadgeText({ text: findings ? String(findings) : '' });
  await chrome.action.setBadgeBackgroundColor({ color: findings ? '#b91c1c' : '#15803d' });
  return body;
}

chrome.runtime.onMessage.addListener((message, _sender, sendResponse) => {
  if (message?.type === 'kidguard-capture') {
    capture(message.tabId)
      .then((result) => sendResponse({ ok: true, result }))
      .catch((error) => sendResponse({ ok: false, error: String(error.message || error) }));
    return true;
  }
  if (message?.type === 'kidguard-settings') {
    settings().then((config) => sendResponse(config));
    return true;
  }
  return false;
});
