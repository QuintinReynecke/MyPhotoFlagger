# KidGuard Local

**A free, open-source, local-only watchtower for your child's photos.**

Give it one photo and it asks the image search engines where else that photo appears, opens every
source they return, compares each image against your own reference photos, and gives you a clear,
verifiable evidence log of what matched and why — so *you* can decide whether it is a leak. You can
still add specific public pages yourself when you want a particular gallery watched.

It runs entirely on your own computer. There is no account, no cloud, no paid API, and no upload
of your child's photos. Ever.

---

## Contents

1. [What it does (and what it deliberately does not do)](#1-what-it-does-and-what-it-deliberately-does-not-do)
2. [Privacy promise](#2-privacy-promise)
3. [Set up in four steps](#3-set-up-in-four-steps)
4. [Using the app](#4-using-the-app)
5. [Social media and other sources](#5-social-media-and-other-sources)
6. [How matching works](#6-how-matching-works)
7. [Evidence files and the export bundle](#7-evidence-files-and-the-export-bundle)
8. [Settings you can change](#8-settings-you-can-change)
9. [Manual setup for developers](#9-manual-setup-for-developers)
10. [Project layout](#10-project-layout)
11. [Troubleshooting](#11-troubleshooting)
12. [Limitations and responsible use](#12-limitations-and-responsible-use)
13. [License](#13-license)

---

## 1. What it does (and what it deliberately does not do)

**Phase 1 — detection and evidence logging only.**

| Does | Does not |
| --- | --- |
| Store approved photos of your child in a local vault | Send your photos to any server, ever |
| Search for copies of a photo across the public web, starting from that photo alone | See behind a login, a closed group, or a profile that blocks anonymous visitors |
| Open public URLs (and each platform's public plugin/embed) in a hidden local browser and collect images | Log into private accounts for you without your say-so |
| Match images by perceptual hash (exact, resized, re-compressed, lightly cropped copies) | Guarantee that a match is a leak |
| Match faces locally with InsightFace (512-d embeddings, CPU) to catch *unseen* photos of the same child | Recognise a child who is not in your vault |
| Save a full-page screenshot, the found image, and metadata for every finding | Report or file takedowns automatically |
| Let you mark a finding as verified (evidence locked) or as a false positive (ignored later) | Store anything outside `./data/` |
| Export a `.zip` evidence bundle with screenshot, images, `metadata.json` and `report.txt` | Require a GPU, an internet account, or money |

Every finding is a *candidate*. KidGuard's job is to make human verification fast and reliable —
you remain the decision maker.

## 2. Privacy promise

- Photos, thumbnails, screenshots, the SQLite database and the face-embedding vectors all live in
  `./data/` on this machine. The `data/` folder is git-ignored.
- The backend binds to `127.0.0.1` only: nothing on your network, let alone the internet, can open
  the app.
- The only outbound network requests are (a) the public pages you asked it to scan, (b) the search
  engines in **Find online** — and those only after you switch "Send the chosen photo to the search
  engines" on, because reverse image search cannot work any other way — and (c) a one-time download
  of the InsightFace `buffalo_s` model (~280 MB) into `~/.insightface/models` on first face use.
  After that, face matching works offline.
- Imported photos have their EXIF/GPS metadata stripped on import.
- No analytics, no telemetry, no crash reporting.

## 3. Set up in four steps

You need **Python 3.10+** and **Node.js 20+** installed once.

| | Download | Check it works |
| --- | --- | --- |
| Python | <https://www.python.org/downloads/> | `python3 --version` |
| Node.js | <https://nodejs.org/> (LTS) | `node --version` |

**Step 1 — get the project**

```bash
git clone <this-repository-url> kidguard-local
cd kidguard-local
```

**Step 2 — start it (one command)**

macOS / Linux:

```bash
./start.sh
```

Windows: double-click `start.bat` (or run it from a terminal).

The first run creates a private Python environment, installs the open-source dependencies,
downloads a local Chromium for Playwright and builds the dashboard. Expect 5–15 minutes and
roughly 1.5 GB of disk space; every later start takes a couple of seconds.

**Step 3 — open the dashboard**

`start.sh` opens <http://127.0.0.1:8000> for you. If not, open it manually.

**Step 4 — add a photo and let it look**

1. Drag a photo of your child onto the front page. It stays on this computer while you compare
   what was found, and is deleted the moment you press **Finish session**.
2. Press **Scan the internet**. The first time, answer the one-time question about showing the
   photo to the image search engines (or say no to only re-check sites you saved yourself).
3. Read **What was found**: who posted it, where, the side-by-side comparison, and the confidence
   score. Mark each finding *verified leak* or *false positive*.

Nothing else is required. Everything voluntary lives under **More options**: sites to check again,
an optional long-term photo vault, the hands-on scan controls, and the engine self-test. Press
**Run engine self-test** there if you want to prove the pHash and facial engines work on your
machine first — it uses generated images, so nothing leaves the computer.

## 4. Using the app

**The front page is the whole workflow.** One photo in, one button, findings out.

```
Add a photo  →  Scan the internet  →  What was found
```

1. **Add a photo of your child.** Drag one in or pick it from disk. It is written to a temporary
   session folder, never to the vault, and it stays there while you check the findings — you need
   your own picture next to the suspect one. Press **Finish session** when you are done and it is
   deleted; nothing is kept but the evidence for what was found.
2. **Press *Scan the internet*.** That is the only button you need. KidGuard asks the image search
   engines where the photo appears (Google Lens and Yandex), opens what they return, adds the sites
   you saved under *More options → Saved sites*, and compares every picture it finds with yours —
   on this computer, with the local matcher.
   What it looks at is the list under *More options → Sites & settings*: Instagram, TikTok,
   Facebook, Pinterest, Meta (Threads), WhatsApp, Reddit, X, YouTube and the open Internet, all
   switched on to begin with, plus any site you add there. Switch one off and it is left alone.
   Each new search starts from a blank list: the previous search's *pending* findings are cleared
   so its results never clutter the new ones, and verified leaks and false positives are kept
   because you already made a decision on those.
3. **Read *What was found*.** Each finding shows who posted it, where, a side-by-side comparison
   and a confidence score. Mark it *verified leak*, *false positive*, or leave it pending. The
   counter row above the list has a **Show the sites** button: it opens the full list of every site
   the scan opened, ticked off one by one, with how many photos it held, how many findings it
   produced, and whether it blocked the scan. Nothing is hidden behind a summary count.

The first time you press the button, KidGuard asks one question: may it show the photo to the image
search engines? They can only answer if they have the picture. Say no and KidGuard still checks the
sites you saved yourself, and says so instead of pretending it searched the whole internet. You can
change the answer later under *More options → Watchlist scan*.

The same picture reachable at two different links is two findings — each link is a place the photo
can be reported. The exact same link on the same page from the same author is stored once, however
often the page repeats it or however many times you re-scan.

Findings are unaffected by the deletion of your upload: each one keeps its own copy of the reference
photo, the found image and the full-page screenshot in `data/evidence/`. That copy is the proof and
is what the export bundle ships.

**Everything else lives under *More options*** — nothing there is required for the flow above:

- **Saved sites** — public pages to check again on every scan: a daycare gallery, a club page, a
  public profile, a blog. Pasted links are recognised as Facebook / Instagram / TikTok / X / Reddit /
  Pinterest / YouTube and labelled with that platform. Each row reports its last scan:
  `Last scan OK`, `Partial scan – login notice`, `Login wall – partial scan`, `Opened, no images`,
  `Could not open page`, or `Not scanned yet`.
- **Saved photos** — an optional long-term vault of reference photos. Use it if you want a fixed set
  of photos that every scan compares against; the front page does not need it. Each photo stores a
  64-bit pHash and, when a face is detected, 512-d facial embeddings. The magnifier opens the manual
  reverse-image-search helper (Google Lens / Yandex / Bing / TinEye / DuckDuckGo in *your* browser,
  no upload by KidGuard).
- **Watchlist scan** — the older, hands-on controls: scan every saved site, check one pasted link,
  check what an anonymous visitor can reach on a platform, compare one pasted image address, reuse
  your own login kept on this computer, tune match sensitivity, install accuracy packs, look at
  source health, and run the engine self-test.
- **Find online** — the discovery flow with the engine list exposed, if you want to pick engines or
  seed sites by hand.
- **All findings** — the same verification table, on its own page.

**Photo vault (More options → Saved photos)** — optional long-term reference photos of your child. Each photo stores a 64-bit pHash and,
when a face is detected, 512-d facial embeddings. A card shows how many faces were indexed.
The magnifier button opens the manual reverse-image-search helper: it opens Google Lens / Yandex /
Bing / TinEye / DuckDuckGo in *your* browser and you drag the photo in yourself — KidGuard never
uploads anything on that path. Use it when you want to look with your own accounts; use **Find
online** when you want KidGuard to do the searching and collect the evidence. The trash button
removes the photo and any findings that depended on it.

**Watchlist (More options → Saved sites)** — public pages to check: a daycare gallery, a sports club page, a public
profile, a blog. Pasted links are recognised as Facebook / Instagram / TikTok / X / Reddit /
Pinterest / YouTube and labelled with that platform. Each row shows the last scan status:
`Last scan OK`, `Partial scan – login notice`, `Login wall – partial scan`,
`Opened, no images`, `Could not open page`, or `Not scanned yet`. Pause an entry with the switch,
or run just that page with **Scan now**.

**Scan (More options → Watchlist scan)** —

- **Run Scan Now** scans every active watchlist entry.
- **Check a link right now** scans a single pasted URL without adding it to the watchlist.
- **Check access before you scan** shows what an anonymous visitor can reach on a platform (which
  public view, how many images, whether a login wall hid the rest) without saving any photo.
- **Check one image you already found** compares a single pasted image address against your vault —
  the fallback for feeds only you can see.
- **Your own login, kept on this computer** optionally reuses a local sign-in (or a linked
  `cookies.txt`) so logged-out walls stop hiding public photos.
- The activity log streams progress live: pages opened, images checked, matches, rejected
  look-alikes and login walls.
- **Match sensitivity** sliders (saved automatically) tune the facial and edited-photo thresholds.
- **Accuracy packs** optionally add a 24 MB visual model (and a sharper face model) — see
  [§6](#6-how-matching-works). **Source health** shows which platforms still return images.
- **Run engine self-test** also proves that a rotated, mirrored and trimmed copy is caught, and
  exercises the visual pack when it is installed.

**Matches (front page, and More options → All findings)** — the verification table. Every row shows *who* (account/domain/watchlist
label, platform and how it was captured), *where* (page title, clickable page and image URLs,
timestamp), *visual proof*
(vault photo next to the found image, plus the full-page screenshot), and *why* (match type,
confidence %, pHash distance, face similarity, plain-language explanation).

Three review states:

| State | Effect |
| --- | --- |
| `Pending review` | Default. Shown in the main list. |
| `Verified unauthorized leak` | Row turns red, evidence is copied to `data/evidence/verified/match_<id>/`, and **Export evidence bundle (.zip)** unlocks. |
| `False positive / authorized` | Hidden from the main list; the same image is skipped in future scans. |

Use **Report** to read/copy the plain-text report, **Screenshot proof** for the captured page,
and **Export evidence bundle (.zip)** once a finding is verified.

Tick the checkbox on one or more rows (or **Select all shown**) to review in bulk: **Verified
leak**, **False positive**, **Back to pending**, or **Export bundles (.zip)**, which downloads a
single zip with one `finding-<id>/` folder per verified finding.

**Clear findings** (top of the findings list) empties the list in one go, asking first: it removes
every finding together with the screenshots and image copies saved as proof. It offers to
**Keep the verified leaks** so evidence you have already decided on survives. Your photos, the
site list and the images you dismissed are never touched — a dismissed image stays ignored, because
that was a standing instruction, not a finding.

## 5. Social media and other sources

KidGuard scans Facebook, Instagram, TikTok, X, Reddit, Pinterest, YouTube and ordinary websites.
Each platform gets its own plan, because each one hides public content differently:

| Platform | What KidGuard opens | What it can read |
| --- | --- | --- |
| Facebook page/profile | the **photo grid** (`/photos`, `/photos_by`), then the public **page plugin** / **post plugin**, then the normal page, then `mbasic` | the account's public photo grid — 80 to 200 pictures — instead of the 5 to 11 the front page shows |
| Instagram profile | the public **profile embed**, then the profile page | embed grid photos (`display_url`/`cdninstagram` links) |
| Instagram post | the **captioned embed**, then the post page | the post's own photo(s) |
| TikTok profile | the public profile page | `originCover`/`cover` images from `__UNIVERSAL_DATA_FOR_REHYDRATION__`, plus XHR payloads |
| Reddit | `old.reddit.com` and the public `.json` listing | post images and previews |
| Anything else | the URL itself | `<img>`, CSS backgrounds, `og:image`, `twitter:image`, `image_src` |

A browser only sees the first screen of a profile, so a scan first **walks the public feed**
(`backend/deepwalk.py`) the way the site's own app does. Measured on this machine:

| Feed | One page (old behaviour) | Whole-feed walk |
| --- | --- | --- |
| Pinterest board, 364 pins | 120 images, first screen only | **300 pins per scan**, full-size originals; next scan continues at 301 |
| TikTok profile | ~70 cover images | every cover in the profile, with the post URL for each |
| Reddit user/subreddit | one page of posts | paginated `.json` listing, 100 posts per request |
| Instagram profile | 5–22 images from the embed stub | the profile's posts, **with your own session** |
| Facebook page | 2 photos from the plugin | the photo grid (80–200 pictures); the whole timeline and albums **with your own session** |

Two things about Facebook are worth knowing before you judge a result.

The **front page of a profile is not the profile.** Logged out, Facebook shows the avatar, the
cover and a "See more on Facebook" dialog: 5 to 11 pictures, none of them the ones you are looking
for. The photo grid behind that dialog is public and dismissible, so KidGuard opens `/photos` first
and closes the dialog. The same profile URL went from 11 pictures checked to 84–201.

Facebook also **clamps an IP address** after a burst of page loads, and then serves a login page
instead of the grid. When that happens the scan no longer reports "0 matches" as if the profile
were clean: it says `Facebook showed only 3 picture(s), so this was not a real look at the profile`,
and the findings page keeps that sentence in view. Wait a few minutes and scan again, or turn on
`Use my own browser session`.

Each source keeps a cursor: a scan that stops at post 300 continues at 301 next time, and once a
feed is exhausted the next scan starts again from the newest post, so new uploads are never missed.
Every scan reports how far it went — `120 images checked from 300 posts of ~364 walked` — and when a
platform refuses visitors it says so instead of reporting an empty feed.

Four more things make this work in practice:

1. **Check access first.** The Scan tab has *Check access before you scan*: it opens the URL with
   the platform's plan and reports, without downloading photos, how many images an anonymous
   visitor can actually reach and whether a login wall got in the way.
2. **Public first; a login is optional.** The default is exactly what a stranger sees: no account,
   no cookies, nothing to configure. Instagram and X render little for strangers, and friends-only
   Facebook timelines render nothing — only then is *a login you already have* useful. Sign in once in
   a local Chromium window (`data/browser_profile/`, never uploaded) or link a Netscape `cookies.txt`
   exported from your own browser, then flip *Also use my saved session*. A **Reset session** button
   sits next to the scan controls and on the session panel: one click (twice, to be sure) deletes the
   saved profile and cookie copy and puts scans back on public content.
3. **Manual image check.** For feeds no browser can reach without your account (private groups,
   friends-only posts), open the post in your normal browser, copy the image address, paste it into
   *Check one image you already found* — KidGuard downloads that single image, runs the same pHash
   and face comparison, and files the finding with the page URL you supply.

4. **The walk is polite and open source.** Feed walking uses `yt-dlp` (TikTok, Pinterest) and
   `gallery-dl` (Instagram, Facebook), both local, both with a configurable pause between requests
   (`Posts per source` and the page delay in *Scan settings*). Nothing is uploaded: the engines only
   fetch public pages, and when your own session is used its cookies are copied to
   `data/session/cookies.txt` (mode 0600, git-ignored) for those local tools.

5. **The adapters learn.** Every scan records which entry point (public page, plugin, embed, JSON…)
   actually returned images for that platform, and the next scan tries those first. A source that
   keeps coming back empty is listed under *Source health* in the Scan tab with a plain-language
   hint, so a silent redesign shows up as a warning instead of a quiet gap in coverage. Adapters also
   no longer depend on one remembered class name or JSON key: `srcset`, CSS background images,
   JSON-LD galleries and any image-looking URL in a JSON payload are all harvested.

Every finding records the platform and *how* it was captured (`public page`, `public plugin`,
`public embed`, `pasted image link`, …), so the report says exactly where the evidence came from.
When a site shows a login wall, the watchlist row reports `Login wall – partial scan` and the
activity log keeps only the real error markers (`invalid`, `suspicious`, `not found`, …).

**Typical reality check (anonymous visitor, no session):**

| Target | Result |
| --- | --- |
| Public TikTok profile | works — covers and profile media are in the page payload |
| Public Facebook page/post | works via the plugin; some pages still hide the timeline |
| Public Instagram post | works via the embed view |
| Instagram profile grid | anonymous: stub only → whole-feed walk with your own session |
| Pinterest board | works — whole board walked, 300 pins per scan by default |
| Friends-only / private pages | blocked → use own session or the manual image check |

---

## 5b. Reading pages a headless browser cannot reach

Facebook and Instagram serve a login stub to any automated visitor. Rather than
signing the scanner into your account — which risks your account and is against
their terms — KidGuard offers three honest alternatives, all of which keep the
photos on your machine.

| Route | What it does | What it cannot do |
| --- | --- | --- |
| **Your own browser** (extension) | Reads the page you are already looking at in your signed-in session and posts the pictures to `127.0.0.1` | Nothing is fetched in the background; you choose the page |
| **Saved page** (`.html`, `.mhtml`, `.zip`) | Scores a page you saved with Ctrl+S, without any network request at all | Only what your browser saved |
| **Words, not photos** (text pivot) | Searches your own keywords (school, club tag, public handle) and queues the results as sites to check | It never uploads a photo to a search engine |

Each capture is recorded with the route it came through (`capture_tier`:
`browser_capture`, `archive_import`, or `public` for automated scans), so a
finding never claims more than it did. The coverage report inside every evidence
bundle repeats it.

**Setting up the extension (once).** Open *More options → My browser & auto-watch*.
Copy the local token, then load the folder `extension/` in your browser
(`chrome://extensions` → *Developer mode* → *Load unpacked*; Firefox uses
`about:debugging` → *Load Temporary Add-on*). Paste the token into the popup.
The extension can only talk to `127.0.0.1`, and the server refuses captures from
any other machine.

The **bookmarklet** in the same folder does the same job without an install: drag
it to your bookmarks bar, open a page, click it. It can only read pictures the
page's own origin lets it read, so the extension is the reliable option.

**Checking on a schedule.** *My browser & auto-watch* also has an automatic mode:
KidGuard re-runs the saved-site scan and the word search every few hours. It
never runs while you are already scanning, and the last run and its outcome are
shown for each job.

## 6. How matching works

```
vault photo ─┬─ 64-bit pHash + rotations/crops ┐
             ├─ 256-bit PDQ hash                ┤
             ├─ face crop → 512-d embedding     ┤
             └─ DINOv2 → 384-d visual vector    ┤   (optional pack)
                                                ▼
scanned image ─┬─ pHash, best of its own rotations (≤ threshold → exact/edited copy)
               ├─ PDQ distance (≤ 10% of bits → same picture, re-encoded)
               ├─ faces (cosine ≥ threshold → facial match)
               └─ DINOv2 vector (cosine ≥ lead threshold → visual lead)
```

1. **pHash** — a 64-bit perceptual hash. Hamming distance `0` is the same image; a small distance
   (default ≤ `10`) catches resizing, re-compression, mild cropping and filters. It is described in
   the UI as *Identical photo* or *Edited copy*.
2. **PDQ** — a second, independent 256-bit hash (Meta's open-source ThreatExchange PDQ). Measured on
   this repo's sample photos: the same picture after a 50% resize scored **6/256**, after a JPEG
   re-encode **2/256**, a different photo **124/256**. It is compared alongside pHash and flags a
   match at ≤ 10% of bits (26/256), so a re-posted photo that pHash drifts away from — a resize, a
   re-encode, a slight colour shift — is still caught and labelled *Edited copy*, with the reason
   naming which hash recognised it. PDQ also reports a **quality** score, stored with each finding,
   so a flat logo cannot masquerade as a photograph.
3. **Facial matching** — InsightFace `buffalo_s` runs on CPU (`CPUExecutionProvider`), detects
   faces in vault photos and in scanned images, and compares 512-d embeddings by cosine
   similarity. Threshold defaults to `0.45` (adjustable 0.45–0.75). This is what finds a photo of
   your child that you have never seen: a different day, different clothes, a different photograph
   altogether. It is not a search for copies of the file you uploaded.

   Measured on this engine's bundled public-domain pair (two *different* photographs of the same
   person, 1860 and 1863): same person scores **0.52**, different people score **0.08** and
   **0.02**. That is the whole reason the default sits at `0.45` — at `0.55` the same person in a
   second photograph was being missed. Raise it if lookalikes clutter the list.

   Those numbers come from **two public-domain portraits of an adult**, not from your child. They
   are a sanity check, not a calibration. `scripts/eval_face_calibration.py` measures the engine on
   a set you label yourself and prints the ROC, the false-positive rate at each threshold and the
   threshold that keeps false positives under 1%. Anything built from a proxy set stays tagged
   `proxy_only` in its output.

   A live check against one public Wikipedia article, from a single 1863 reference photo, found
   **seven** findings: the reference photo itself at three thumbnail sizes (one finding, 100%) plus
   six *different* photographs of the same person between **53% and 74%**. It also flagged a
   photograph of a **statue** of that person at 48.5% — a sculpted face is still a face. Expect a
   few of those; that is what the review tier and the side-by-side comparison are for, and
   **False positive** keeps them out of later scans.
4. **Hash-coincidence guard** — if the pHash says "identical" but both photos contain faces that
   clearly *do not* match (e.g. a stock template with a different child), the finding is rejected
   and logged. This is what keeps layout look-alikes from flooding the list.
5. **Facial-only cross-check** — a hash hit on a face-heavy reference must also pass the facial
   check, again to prevent false "identical" flags.
6. **Framing hashes** — vault photos are also hashed rotated 90°/180° and mirrored, and trimmed by
   4% and 8%, and scanned images are hashed in their own four orientations. A repost that someone
   rotated in their gallery or trimmed before uploading still matches, and the UI says which change
   it survived.
7. **Visual leads (optional pack)** — if you install the 24 MB DINOv2-small pack, composition is
   compared too. This is the only thing that can catch a heavy crop, a screenshot of a screen, or a
   photo where the face is covered by a sticker — the cases where hashing and face matching both
   fail. Such a finding is labelled **Visual lead**, never auto-confirmed, and always needs your eye.
8. **Deduplication** — re-scanning the same page does not create duplicate rows for the same
   photo + image URL; dismissed findings are skipped entirely. The same image on a *different*
   page is kept as a separate finding, because where it appears matters.
9. **A new scan starts clean** — the previous search's pending findings are deleted, with their
   evidence copies, so the list only shows what the current search found. Verified leaks (their
   evidence is locked) and false positives (your ignore list) survive, and the report tells you how
   many rows it cleared.

### How much to trust a finding

A similarity score is not a probability, and a bare percentage invites
over-trust. Every finding therefore carries a **review tier** and the numbers
behind it:

| Tier | Meaning | What to do |
| --- | --- | --- |
| **Strong lead** | clears the face threshold *and* the high-review threshold, with a clear runner-up margin | review first |
| **Borderline** | clears the threshold but not the stricter one, or wins by a thin margin | compare the two photos before deciding |
| **Visual lead** | composition only (optional DINOv2 pack); no identity claim at all | experimental, needs your eye |

Beside the tier the dashboard shows the winning score, the **runner-up score**
and the margin. A 53% win over a 51% runner-up is a coin toss between two vault
photos; the same 53% with a 20-point margin is a clear answer. When the margin is
under 5 points the card says so in words.

**Faces that cannot be judged are not guessed at.** Before a face is scored it
must pass four gates — minimum size (default 64 px), sharpness, yaw and pitch —
and the model's own detection score. A face that fails is counted and its reason
codes are stored with the finding (`gated_faces`), so "we saw a face but could
not judge it" is visible rather than silently dropped. The gates are settings,
listed in §8.

**Model provenance is recorded.** Every embedding stores which engine and which
model version produced it (`insightface:buffalo_s`, `opencv:sface`, …) and its
dimension. Vectors from different engines are never compared — the scan would
otherwise produce confident nonsense.

**Measured copy detection.** `scripts/eval_copy_recall.py` applies twelve
deterministic edits (crops, resizes, blur, JPEG q40, borders, flips, rotations,
watermark) to local photos and reports pHash and PDQ recall and false-positive
rate at each threshold. On the two bundled fixtures, the shipped pHash threshold
of 10 finds **67%** of those edits and PDQ at 10% finds **33%** — the harshest
edits (90° rotation, heavy crops) are the misses. That is why the pipeline uses
both hashes, orientation variants and facial matching together, and why the
number on the card is a tier rather than a promise.

Every image that does **not** match is deleted immediately from the temporary scan cache; only
findings keep a copy, plus one screenshot per matched page.

### Sites we check (Settings)
*More options → Sites & settings* is one list of every place KidGuard can look, and the only
thing that decides what a search touches:

| Column | Meaning |
| --- | --- |
| Switch | Whether the site is checked. Everything starts switched on. |
| Name + address | The platform or page, with the public front page it opens. |
| Status | `Connected` — the last search read photos there; `Login wall` — the public view was blocked (your own session can read more); `Not checked yet` — run a search to test it; `Could not open` — the page did not load; `Needs your permission` — the Internet row sends the photo to Google Lens and Yandex, which stays off until you allow it in the search step. |
| Selected / Off | Same as the switch, readable at a glance. |

- **Add a site** you found yourself — a daycare gallery, a sports club page, a blog post. It is
  checked with everything else, and only the address you give is opened.
- **Select all / Select none** flips the whole list; the default list is all-on out of the box.
- **Clear all** starts from scratch: every site you added and every saved profile link is removed
  and the rest is switched off. Findings, photos and evidence are untouched, and
  *Restore the default list* brings the defaults back.
- A profile link saved under *Saved sites* is preferred over the platform's front page — the
  specific page is the better target — and both are listed in the per-scan checklist.

WhatsApp chats are end-to-end encrypted, so no scanner can read them; public channel links still
can, and the row says so. Meta is read through Threads and the Facebook adapter.

### Face engine: two choices, both local

| Engine | Vectors | Licence | When to pick it |
| --- | --- | --- | --- |
| **InsightFace buffalo** (default) | 512 numbers per face | Code MIT; **model weights non-commercial** | You want the strongest matching on hard angles and low light. |
| **OpenCV YuNet + SFace** | 128 numbers per face | MIT + Apache-2.0, weights included | You need everything licensed for any use, or want a 39 MB download instead of a model bundle. |

Both run on the CPU through ONNX Runtime, both are downloaded once into `data/models/`, and neither
ever sends a photo anywhere. Measured on this repo's sample pair (two different photographs of the
same person): SFace scores **0.59** for the same person and **0.09–0.13** for different people —
comparable separation to InsightFace. Switch in *Accuracy packs → Face engine*, then press
**Re-read my photos with this engine**; vectors from the two engines are never compared with each
other, so a stale vault degrades to hash-only matching rather than producing nonsense scores, and the
UI tells you how many vectors are stale.

### Optional accuracy packs (still 100% local)

The Scan tab has a card called *Accuracy packs*. Both packs are optional, downloaded once, and
verified against a pinned SHA-256 checksum before use; nothing else ever leaves the machine.

| Pack | Size | What it adds |
| --- | --- | --- |
| Visual similarity (DINOv2-small, ONNX, Apache-2.0) | 24 MB | Composition embeddings, so heavy crops, screenshots and covered faces surface as *Visual lead*s |
| Sharper faces (InsightFace `buffalo_l`, MIT) | 326 MB | A larger face model for better facial matching at a slower speed per photo |

After installing the visual pack, vault photos are automatically re-indexed (the log line says how
many). Its lead threshold is adjustable in the same card (70–95%, default 80%): higher is stricter.

### Keeping coverage working when sites change

Social sites change their markup several times a year. KidGuard is built for that:

- **Adaptive extraction** — every platform extractor is followed by a layout-independent net
  (`srcset`, `<picture>`, inline CSS backgrounds, JSON-LD, any image-looking URL inside a JSON
  blob, escaped `\/` links). A redesign that still serves photos still yields photos.
- **Learned scan order** — the tiers that recently returned images for a platform are tried first;
  tiers that keep coming back empty move behind their alternatives.
- **Source health** — the Scan tab lists each platform with pages scanned, images checked and last
  contact. Two empty scans in a row are flagged: “layout may have changed — paste an image link, or
  enable your own session”. Login walls are reported separately.
- **Opt-in live probe** — `pytest -m live` visits one real public page per platform from your
  machine and fails if a source stopped returning images, which is your early warning after a
  platform update. It is excluded from the default test run because it needs the internet.
- **Three ways to reach any photo** — public page plan, your own local session, and the manual
  “paste an image link” check. If one path breaks, the others still work that day.

## 7. Evidence files and the export bundle

```
data/
├── kidguard.db                     # SQLite: vault, faces, watchlist, matches, scans, settings
├── vault/                          # your approved reference photos (metadata stripped)
├── cache/thumbs/                   # UI thumbnails for vault photos
├── tmp_scan/                       # scratch space, emptied after every scan
└── evidence/
    ├── pending/                    # screenshot_*.png, match_*.jpg, snapshot_*.html
    ├── verified/match_<id>/        # locked copy created when you verify a finding
    │   ├── screenshot.png
    │   ├── matched_image.jpg
    │   ├── reference_photo.jpg
    │   ├── page_snapshot.html
    │   ├── metadata.json
    │   ├── scoring_metadata.json
    │   ├── coverage_report.json
    │   └── report.txt
    └── bundles/                    # generated .zip downloads (+ .zip.ots proofs)
```

Each bundle is a **BagIt bag** — the package format libraries, archives and courts already accept:

```
KIDGUARD-MATCH-000007/
├── bagit.txt                  # "this is a BagIt 1.0 bag"
├── bag-info.txt               # who made it, when, and for which case
├── manifest-sha256.txt        # SHA-256 of every payload file
├── tagmanifest-sha256.txt     # SHA-256 of the manifest itself
└── data/
    ├── screenshot.png         # full-page capture, timestamped
    ├── matched_image.jpg      # the image as it appeared on the page
    ├── reference_photo.jpg    # the vault photo it matched
    ├── page_snapshot.html     # the whole page in one file, images inlined — still readable
    │                          # if the page is later deleted or made private
    ├── metadata.json          # case id, URLs, timestamps, match analysis (pHash + PDQ +
    │                          # face + visual scores), robots.txt policy, file hashes, history
    ├── scoring_metadata.json  # the score and what it means: tier, runner-up, margin, vault
    │                          # size, comparisons, model provenance, gated faces with reasons,
    │                          # and the thresholds + quality gates that were in force
    ├── coverage_report.json   # how much of the page was read: capture mode (automated vs your
    │                          # own browser), exact counters, expired URLs, warnings
    └── report.txt             # human-readable log for a platform report or police complaint
```

The **who** field is read from the page's own author and site metadata (trafilatura), so a finding
says "Riverdale Primary" where a domain alone would say "facebook.com".

Alongside the screenshot, every finding keeps a **self-contained copy of the page**: one HTML file
with its images shrunk and inlined, so it opens offline years later, can be searched and read aloud,
and survives the page being taken down (the same goal as ArchiveBox and monolith, implemented here on
Playwright and Pillow so nothing extra is installed). It downloads from *Saved page* on the finding
and is served as an attachment, never rendered inside the dashboard.

Because every file is checksummed, a bundle that was altered in transit fails to validate instead of
quietly passing as evidence. Validate one with any BagIt tool (`pip install bagit`, then
`python -m bagit --validate KIDGUARD-MATCH-000007/`), or with `sha256sum -c` on the manifest.

Bundles are only served for findings you have marked as verified.

**Notarizing a bundle (optional).** Turn on *Anchor exported evidence bundles in Bitcoin* in the Scan
tab and KidGuard stamps each `.zip` with [OpenTimestamps](https://opentimestamps.org) the moment it is
built. The proof (`KIDGUARD-MATCH-000007_evidence.zip.ots`) is stored next to the zip and can be
verified offline later with `ots verify` — it shows the bundle existed at that moment and has not
changed since. Only a SHA-256 digest of the zip is sent to the public calendar servers; no photo, no
filename and no personal detail ever leaves the machine. Leave it off and bundles stay 100% local.

Back up `data/` and you have backed up everything.

## 8. Settings you can change

Stored in the local database and edited in the Scan tab (thresholds) or *My browser &
auto-watch* (schedule and keywords):

| Setting | Default | Meaning |
| --- | --- | --- |
| `face_similarity_threshold` | `0.45` | Cosine similarity needed for a facial match (0.45–0.75). Lower = finds harder photos of the same child, more lookalikes to dismiss. |
| `phash_hamming_threshold` | `10` | Max Hamming distance for a hash match (0–20). `0` = identical files only. |
| `robots_policy` | `user_initiated` | `user_initiated` reads one page as you would in your browser and records the site's robots.txt objection in the evidence; `respect` stops at any page robots.txt disallows (Facebook and Instagram profiles will be skipped); `ignore` never fetches robots.txt. |
| `notarize_bundles` | `false` | Stamp each exported bundle with OpenTimestamps. Only a file digest leaves the machine. |
| `face_engine` | `insightface` | `insightface` (512-d, non-commercial weights) or `opencv` (YuNet + SFace, 128-d, MIT/Apache-2.0). |
| `browser_engine` | `auto` | `auto`, `camoufox` (if installed) or `chromium`. A host that cannot start Camoufox falls back to Chromium and says so in the scan log. |
| `min_image_dimension` | `150` | Ignore images smaller than this (icons, logos, avatars). |
| `max_images_per_page` | `120` | Cap per page to keep scans quick. |
| `max_faces_per_page` | `400` | Cap on the CPU-heavy face step per page. Photos after the cap on that page are compared by hash only, and the scan log says so. |
| `scroll_steps` | `8` | Controlled scrolls to trigger lazy-loaded images. |
| `page_delay_min` / `page_delay_max` | `1.0` / `2.0` | Polite random delay between pages (seconds). |
| `use_own_session` | `false` | Reuse your local browser session / linked cookies when scanning. |
| `allow_photo_upload_for_search` | `false` | Let **Find online** send the chosen photo to Google Lens / Yandex. Off = no upload, site expansion only. |
| `discovery_max_pages` | `40` | Most sources one search may open (1–200). |
| `discovery_max_candidates` | `400` | Most URLs one engine may return (20–2000), before de-duplication and the page cap. |
| `high_review_threshold` | `0.60` | Score at or above which a facial finding becomes a **Strong lead** (below it, **Borderline**). |
| `margin_floor` | `0.05` | Runner-up margin below which a finding is downgraded to **Borderline** and the card warns. |
| `face_min_pixels` | `64` | Smallest face (longest side, pixels) that will be scored. Smaller faces are counted and gated out. |
| `face_min_sharpness` | `30.0` | Laplacian variance needed before a face is scored; blurrier faces are gated out. |
| `face_max_yaw` / `face_max_pitch` | `40.0` / `35.0` | Head rotation (degrees) beyond which a face is too oblique to judge. |
| `max_faces_per_image` | `5` | Faces scored per image, ranked by area × detection score. |
| `scheduler_enabled` | `false` | Run the saved-site scan and the word search on a schedule. |
| `scheduler_interval_minutes` | `360` | How often the scheduler runs (60–10080). |
| `text_pivot_keywords` | empty | Words the scheduler may search for (school, club tag, public handle). |
| `text_pivot_engines` | `duckduckgo` | Comma-separated: `duckduckgo`, `searxng` (a local instance). |
| `searxng_url` | empty | Address of your local SearXNG, e.g. `http://127.0.0.1:8080`. |
| `text_pivot_max_results` | `20` | Results kept per query. |

Environment variables (optional):

| Variable | Default | Purpose |
| --- | --- | --- |
| `PORT` | `8000` | Port used by `start.sh`. |
| `KIDGUARD_DATA_DIR` | `./data` | Move the vault, database and evidence elsewhere (e.g. an external drive). |
| `KIDGUARD_DB_PATH` | `<data>/kidguard.db` | Override just the database file. |
| `KIDGUARD_FACE_MODEL` | `buffalo_s` | Try `buffalo_l` for higher accuracy (slower on CPU). |
| `KIDGUARD_DISABLE_FACE` | unset | `1` runs hash matching only — useful on very old machines. |

## 9. Manual setup for developers

```bash
# backend
python3 -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r backend/requirements-dev.txt
# The download lives beside the app, not in a cache folder a cleanup tool can delete:
PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright-browsers" playwright install chromium
python -m uvicorn main:app --app-dir backend --reload --port 8000

# frontend (second terminal, optional: start.sh serves the built dashboard)
cd frontend
npm install
npm run dev        # http://127.0.0.1:5173 with /api proxied to :8000
npm run build      # production bundle served by FastAPI at /
```

Tests (database, vision, platform adapters, scanner, API — all local, no network mocks):

```bash
cd backend
python -m pytest -q
```

The scanner tests spin up a real local HTTP server and a real headless Chromium, so they take
about 40 seconds and need `playwright install chromium` to have been run once (into
`.playwright-browsers`, the path `start.sh` and the app both use). If that download goes missing,
the dashboard shows a **Download browser** button instead of failing at scan time.

### API reference (local)

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/api/health` | Engine + data-directory status (used by the UI badges). |
| `GET` / `PUT` | `/api/settings` | Read or update thresholds (unknown keys → 422). |
| `GET` | `/api/stats` | Counters for the sidebar. |
| `GET` / `POST` | `/api/vault` | List / upload reference photos (`multipart`, field `files`). |
| `POST` | `/api/vault/import-folder` | Import a local folder path. |
| `DELETE` | `/api/vault/{id}` | Remove a photo and dependent findings. |
| `GET` | `/api/vault/{id}/image?variant=thumb\|full` | Serve a vault image. |
| `GET` | `/api/vault/{id}/reverse-search` | Engine links for manual reverse-image search. |
| `GET` | `/api/sites` | The site roster with per-row status (`sites`, `selected`, `consent`). |
| `POST` | `/api/sites` | Add a site (`name`, `url`) — 400 on a bad address. |
| `PATCH` / `DELETE` | `/api/sites/{id}` | Switch a site on/off; deleting a default row switches it off, an added row is removed. |
| `POST` | `/api/sites/select-all` | `{"enabled": true\|false}` for the whole roster. |
| `POST` | `/api/sites/clear-all` | Remove every added site and saved link, switch the rest off. |
| `POST` | `/api/sites/restore-defaults` | Put the built-in roster back, switched on. |
| `GET` / `POST` | `/api/watchlist` | List / add watchlist entries. |
| `PATCH` / `DELETE` | `/api/watchlist/{id}` | Rename, pause or remove an entry. |
| `POST` | `/api/scans/run` | Start a scan (all active entries, `watchlist_ids`, or ad-hoc `urls`). |
| `POST` | `/api/scans/stop` | Request a graceful stop. |
| `GET` | `/api/scans/status` | Live progress, counters and log. |
| `GET` | `/api/scans` | Scan history. |
| `GET` | `/api/discovery/engines` | Available search engines, their consent state and whether each is ready. |
| `POST` | `/api/discover` | Start an automatic search (`photo_ids`, `engines`, `seed_urls`) — 409 with a reason when consent or a vault photo is missing. |
| `GET` | `/api/discover/status` | Live stage, per-engine results and log for the automatic search. |
| `POST` | `/api/discover/stop` | Stop after the current page. |
| `GET` | `/api/quick` | Front-page state: session uploads, consent flag, engine list, live search snapshot. |
| `POST` | `/api/quick/photos` | Multipart photo upload used for the session, never saved to the vault. |
| `DELETE` | `/api/quick/photos` | Delete the session uploads now (findings keep their own copies). |
| `POST` | `/api/quick/consent` | `{"allow": true\|false}` — may KidGuard show the photo to the image search engines. |
| `POST` | `/api/quick/scan` | The one-button search; the upload is kept so it can be compared. |
| `POST` | `/api/quick/stop` | Stop the running search. |
| `POST` | `/api/quick/finish` | End the session: delete the uploads, clear the report (409 while a search runs). |
| `GET` | `/api/matches?status=…` | Findings (`all`, `pending`, `verified`, `false_positive`). |
| `GET` / `PATCH` / `DELETE` | `/api/matches/{id}` | Read, review (`{"status": …}`) or delete a finding. |
| `GET` | `/api/matches/{id}/evidence?kind=reference\|matched\|screenshot\|bundle` | Evidence files; `bundle` requires `verified` (409 otherwise). |
| `GET` | `/api/matches/{id}/report` | Plain-text report + metadata JSON. |
| `POST` | `/api/matches/clear` | `{"keep_verified": true\|false}` — empty the findings list (and its proof files); returns what went and what is left. |
| `POST` | `/api/matches/bulk` | `{"ids": [...], "status": …}` → one verdict for many findings. |
| `POST` | `/api/matches/bulk/export` | `{"ids": [...]}` → one zip with a `finding-<id>/` folder per verified finding (409 if none are verified). |
| `POST` | `/api/test-pipeline` | Run the in-app engine self-test. |
| `GET` | `/api/models` | Optional accuracy packs, install state and current lead threshold. |
| `POST` | `/api/models/{key}/install` | Download + checksum-verify a pack, then re-index the vault. |
| `DELETE` | `/api/models/{key}` | Remove a pack from this computer. |
| `GET` | `/api/sources` | Per-platform coverage health (images returned, empty scans, walls). |
| `GET` | `/api/platforms` | Supported platforms, coverage notes, session status. |
| `POST` | `/api/platforms/probe` | `{"url": …}` → what an anonymous visitor can reach (no photos stored). |
| `POST` | `/api/scans/image` | `{"url", "page_url"?, "label"?}` → check a single pasted image URL. |
| `GET` | `/api/session` | Local browser-session status. |
| `POST` | `/api/session/login` | Open a local window for you to sign in (needs a desktop). |
| `PUT` | `/api/session/cookies` | `{"path"}` link a Netscape `cookies.txt` export. |
| `DELETE` | `/api/session` | Forget the saved profile + cookies link. |
| `GET` | `/api/ingest` | Local capture status: token, extension folder, limits (localhost only). |
| `POST` | `/api/ingest/browser-capture` | The extension/bookmarklet posts the page it read (`url`, `images[]` as data URLs, optional screenshot + HTML). Needs `Authorization: Bearer <local token>`. |
| `POST` | `/api/ingest/archive` | Score a saved page: multipart `file` (`.html`, `.mhtml`, `.zip`) + `label`/`platform`. No network access. |
| `GET` | `/api/ingest/bookmarklet.js` | Serves the bookmarklet source. |
| `GET` / `POST` | `/api/text-pivot` | List the text-search engines / search your keywords and queue the results as saved sites. |
| `GET` | `/api/scheduler` | Schedule state: enabled, interval, last run and outcome per job. |
| `POST` | `/api/scheduler/run` | Run the due jobs now. |

## 10. Project layout

```text
kidguard-local/
├── backend/
│   ├── main.py             # FastAPI app, endpoints, scan manager, SPA serving
│   ├── database.py         # SQLite schema + CRUD
│   ├── vision_engine.py    # pHash, InsightFace embeddings, matching rules
│   ├── discovery.py        # Find online: reverse-image + expansion engines, background job
│   ├── session.py          # One-button flow: uploads kept until the parent finishes the session
│   ├── scanner.py          # Playwright scanner, image fetch, evidence capture
│   ├── platforms.py        # Per-platform scan plans (Facebook/Instagram/TikTok/…)
│   ├── deepwalk.py         # Whole-feed walking via yt-dlp / gallery-dl / public .json
│   ├── sources.py          # The site roster: defaults, add/clear, per-row status
│   ├── browser.py          # Browser launch (Camoufox when installed, else Chromium), sessions
│   ├── ingest.py           # Your own browser + saved pages: token, decoding, scoring
│   ├── text_pivot.py       # Keyword discovery (DuckDuckGo / local SearXNG), never image upload
│   ├── scheduler.py        # Recurring scans and word searches, state in SQLite
│   ├── probe.py            # "Check public access" probes
│   ├── self_test.py        # In-app engine validation
│   ├── evidence.py         # Evidence locking, reports, zip bundles
│   ├── paths.py            # Local data layout
│   ├── requirements.txt
│   ├── requirements-dev.txt
│   └── tests/              # pytest suite (unit + real-scanner integration)
├── frontend/
│   └── src/
│       ├── App.jsx
│       ├── api.js
│       └── components/     # VaultManager, DiscoverPanel, WatchlistManager, ScanRunner,
│                           # AccessPanel, MatchReviewTable, LocalCapture, ui
├── extension/              # MV3 capture extension + bookmarklet (load unpacked, token only)
├── scripts/                # eval_copy_recall.py, eval_face_calibration.py
├── data/                   # git-ignored: vault, evidence, database, browser_profile, session
├── start.sh / start.bat    # one-command launchers
└── README.md
```

## 11. Troubleshooting

| Symptom | What to do |
| --- | --- |
| `Facial matching unavailable` badge / self-test warns about InsightFace | Install build tools (`xcode-select --install` on macOS, `sudo apt install build-essential python3-dev` on Debian/Ubuntu, "Desktop development with C++" on Windows) and re-run `pip install insightface`. Until then KidGuard runs in hash-only mode, which still catches copies of known photos. |
| First face check hangs for a while | InsightFace is downloading `buffalo_s` (~280 MB) into `~/.insightface/models`. One time only; wait for it to finish. |
| `Address already in use` | Another KidGuard (or app) is using port 8000. Run `PORT=8010 ./start.sh`. |
| Scan says `Could not open page` | The page may be offline, private, or blocking bots. Public **previews** work; full feeds behind a login do not. |
| Scan says `Login wall encountered – partial scan` | Expected on many social platforms. KidGuard closes cookie/login overlays, captures what is publicly visible and tells you the scan was partial. |
| `browser was not found` / Playwright error | Press **Download browser** in the dashboard, or run `PLAYWRIGHT_BROWSERS_PATH="$PWD/.playwright-browsers" .venv/bin/playwright install chromium` (Windows: set the same variable, then `.venv\Scripts\playwright install chromium`). |
| Dashboard shows a "build missing" message | Run `cd frontend && npm install && npm run build`. |
| The extension says `401` | The token in the popup does not match this install. Copy it again from *My browser & auto-watch*; it lives in `data/ingest_token`. |
| The extension says it cannot reach KidGuard | The server must be running on `127.0.0.1:8000` (or set another address in the popup). Nothing leaves the machine either way. |
| A capture found nothing but the page clearly shows the photo | Some CDNs refuse cross-origin reads. Save the page (Ctrl+S → *Webpage, complete*) and import it instead; the saved copy is scored locally. |
| Photos of a *different* child match | Raise the facial threshold (0.60–0.70) and mark such findings as **False positive** so they are skipped in future scans. |
| My child appears in a photo but nothing was found | Add more reference photos (different angles/ages), lower the facial threshold slightly, or scan the direct image/page URL. |
| Want anti-detect browsing (optional) | `pip install camoufox && python -m camoufox fetch`, then choose *Browser engine: Camoufox* in Settings. KidGuard detects it and falls back to Playwright Chromium when it is absent, with the same result shape. |
| Windows: `pip install insightface` fails | Use Python 3.10–3.12 (not 3.13), install "Desktop development with C++" from Visual Studio Build Tools, then retry. `KIDGUARD_DISABLE_FACE=1` works without it. |

Logs from `start.sh` are printed in the terminal; the backend also logs to it (`kidguard.*`).

## 12. Limitations and responsible use

- **Phase 1 scope:** detection and evidence only. No automated reporting, no platform APIs, no
  takedown submission.
- **Not legal advice.** A finding is a lead, not proof. Verify context (family accounts, school
  consent lists) before making allegations or filing reports.
- **Thresholds ship uncalibrated for your child.** The defaults come from a handful of public
  proxy pairs. Run `scripts/eval_face_calibration.py` with your own labelled photos before treating
  any number here as a measurement of your child.
- **No CAPTCHA solving, ever.** If a site challenges an automated visitor, the scan records
  `blocked_auth` and stops. Use the browser capture route instead of trying to defeat it.
- **Public pages only.** KidGuard visits pages as an anonymous visitor. Do not use it to access
  private data, and respect the terms of service of the sites you scan. Keep the scan delays
  polite; aggressive scanning can get your IP blocked.
- **"Everything on the internet" is a promise nobody can keep.** Reverse image search only sees
  what a provider has crawled and still holds in its index. That covers a lot of the open web, but
  it cannot see a closed Facebook group, a private Instagram account, a Discord server, a WhatsApp
  group, a page behind a login, or a photo that was never public. KidGuard says which engine
  proposed a page and reports empty or blocked answers instead of pretending the web is clean.
  Hidden places need a different approach (a watchlist entry, your own session, or a human report);
  no local tool can enumerate them.
- **Search engines rate-limit, captcha and change markup.** A blocked engine is reported as
  *Blocked by the provider* in the activity log. Wait, retry later, or run that engine from the
  manual helper. Engines are described by a small registry in `backend/discovery.py`; if a provider
  changes its result markup, harvesting degrades to "fewer sources", never to a false finding.
- **Social platforms change their walls.** Facebook, Instagram and TikTok decide what a logged-out
  visitor sees, and they change that without notice. KidGuard tries the public plugin/embed views
  first and reports honestly when a wall hid content; a scan that finds nothing there is not proof
  that nothing exists. Use the access check, your own session, or the manual image check instead of
  assuming a clean result.
- **Own session = your responsibility.** If you link cookies or sign in locally, KidGuard browses
  public pages as *you*. Only point it at pages you may legitimately view, and remember the session
  file in `data/browser_profile/` grants access to your account — delete it with **Forget session**
  when you are done.
- **CPU cost.** Face analysis is the slow part: roughly 0.1–0.5 s per image on a modern laptop.
  Use `max_faces_per_page` and `max_images_per_page` to keep runs short.
- **Accuracy is probabilistic.** Resized/cropped/filtered copies are the sweet spot. Screenshots
  of screens, extreme rotation, heavy occlusion or very low resolution may be missed.
- **You are the data controller.** `data/` contains sensitive images of a child. Encrypt your disk
  (FileVault/BitLocker), and be careful where you copy evidence bundles.
- **HEIC/HEIF** photos are not decoded out of the box; export them as JPEG first.

## 13. License

MIT — see [LICENSE](LICENSE). Use it, fork it, improve it, and keep children's photos on their
parents' machines.

**One licence detail matters before you use this commercially.** The code is MIT, but the
pretrained face models it downloads (`buffalo_s`, `buffalo_l`) come from the InsightFace model zoo
under a **non-commercial research licence**. Hash matching, the visual-similarity pack (DINOv2,
Apache-2.0) and everything written in this repository are unaffected; only facial recognition via
those InsightFace weights is restricted to non-commercial use. See [NOTICE.md](NOTICE.md) for the
full list of third-party components.
