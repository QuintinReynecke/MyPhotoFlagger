# KidGuard Local Capture

A small browser extension that reads the page you are already looking at and
sends its pictures to KidGuard **on your own computer**. It exists because
Facebook, Instagram and similar sites show a login stub to any automated
visitor. Signing a scanner into your account would risk the account and break
their terms; reading the page in your own signed-in browser does not.

## What it does

1. You open a public page and press **Scan this page**.
2. The extension collects the pictures that page is showing — `<img>`, `srcset`
   variants, CSS backgrounds, video posters, open shadow DOM, same-origin
   iframes and JSON hydration payloads.
3. The service worker downloads each picture (it has the host permissions a
   content script does not) and takes a viewport screenshot.
4. Everything is posted to `http://127.0.0.1:8000/api/ingest/browser-capture`
   with your local token.
5. KidGuard scores it with the same pHash, PDQ and face pipeline used everywhere
   else, and shows the findings in the dashboard.

## What it never does

* No request to any server other than `127.0.0.1` / `localhost`.
* No account, no login, no analytics, no telemetry.
* No clicks, scrolling, liking or posting on your behalf. It only reads.
* No CAPTCHA solving.

## Install (Chrome, Edge, Brave, Vivaldi)

1. Start KidGuard (`./start.sh`).
2. In KidGuard open **More options → My browser & auto-watch** and copy the token.
3. Open `chrome://extensions`, switch on **Developer mode**.
4. **Load unpacked** → choose this `extension/` folder.
5. Click the KidGuard icon, paste the token, press **Save settings**.
6. Open any public page, click the icon, press **Scan this page**.

Firefox: `about:debugging` → *This Firefox* → *Load Temporary Add-on* → pick
`manifest.json`. Temporary add-ons are removed when Firefox restarts.

## The bookmarklet (no install)

`bookmarklet.js` does the same job without an extension: open KidGuard once, copy
the token, create a bookmark whose URL is the contents of that file, then click
it on any page. A bookmarklet runs inside the page's own origin, so it can only
read pictures that origin allows it to read — the extension is the reliable
option.

## Files

| File | Purpose |
| --- | --- |
| `manifest.json` | MV3 manifest; host permissions limited to localhost plus image fetching |
| `content.js` | Reads the page's pictures and metadata (read-only) |
| `background.js` | Fetches pictures, takes the screenshot, posts to KidGuard |
| `popup.html` / `popup.js` | Token + address, "Scan this page", last results |
| `bookmarklet.js` | The same capture without an extension |

## Troubleshooting

| Symptom | Fix |
| --- | --- |
| `401` | The token does not match this install. Copy it again from KidGuard; it lives in `data/ingest_token`. |
| `Could not finish: Failed to fetch` | KidGuard is not running, or the address in the popup is wrong (default `http://127.0.0.1:8000`). |
| Fewer pictures than the page shows | Some CDNs refuse cross-origin reads. Save the page (Ctrl+S → *Webpage, complete*) and import it in KidGuard instead. |
| Nothing found on a page that clearly has the photo | Check the finding list first, then try the saved-page import; the two routes read pages differently. |
