const apiBase = document.getElementById('apiBase');
const token = document.getElementById('token');
const status = document.getElementById('status');
const results = document.getElementById('results');

const TIER_TEXT = {
  high_review: 'Strong lead — review first',
  borderline: 'Borderline — compare the pictures',
  visual_lead: 'Visual lead — experimental'
};

function render(result) {
  results.innerHTML = '';
  const findings = result.findings || [];
  if (!findings.length) {
    status.textContent = `Checked ${result.media_scored} of ${result.images_seen} picture(s) — no match.`;
  } else {
    status.textContent = `${findings.length} finding(s) from ${result.media_scored} picture(s).`;
  }
  for (const finding of findings) {
    const item = document.createElement('li');
    item.className = finding.review_tier || '';
    const title = TIER_TEXT[finding.review_tier] || 'Review';
    const score = typeof finding.confidence === 'number' ? `${finding.confidence.toFixed(1)}%` : '';
    item.innerHTML = `<strong>#${finding.id}</strong> ${title}` +
      (score ? ` <span class="muted">(${score})</span>` : '') +
      (finding.already_flagged ? ' <span class="muted">already in your list</span>' : '');
    results.appendChild(item);
  }
  if (result.skipped && result.skipped.length) {
    const note = document.createElement('li');
    note.className = 'muted';
    note.textContent = `${result.skipped.length} picture(s) could not be read by the browser.`;
    results.appendChild(note);
  }
}

async function load() {
  const config = await chrome.runtime.sendMessage({ type: 'kidguard-settings' });
  apiBase.value = config.apiBase || '';
  token.value = config.token || '';
  const stored = await chrome.storage.local.get(['lastResult']);
  if (stored.lastResult) render(stored.lastResult);
}

document.getElementById('save').addEventListener('click', async () => {
  await chrome.storage.local.set({
    apiBase: apiBase.value.trim() || 'http://127.0.0.1:12000',
    token: token.value.trim()
  });
  status.textContent = 'Saved on this machine.';
});

document.getElementById('capture').addEventListener('click', async () => {
  status.textContent = 'Reading the page…';
  results.innerHTML = '';
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (!tab?.id) {
    status.textContent = 'No active tab.';
    return;
  }
  const response = await chrome.runtime.sendMessage({ type: 'kidguard-capture', tabId: tab.id });
  if (!response?.ok) {
    status.textContent = `Could not finish: ${response?.error || 'unknown error'}`;
    return;
  }
  render(response.result);
});

load();
