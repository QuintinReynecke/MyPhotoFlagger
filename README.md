# KidGuard Local

**A free, open-source, local-only watchtower for your child's photos.**

Two steps, no account. Drop your child's photos into the local vault, press **Scan the public web**,
and read what came back: who posted it, where it lives, and exactly why it matched — so *you* decide
whether it is a leak. KidGuard opens only public pages, as an anonymous visitor, and compares every
picture it finds on your own machine.

There is no login, no cookie import, no cloud, no paid API, and no upload of your child's photos.
Not to Google, not to Yandex, not anywhere.

---

## Contents

1. [What it does (and what it deliberately does not do)](#1-what-it-does-and-what-it-deliberately-does-not-do)
2. [Privacy promise](#2-privacy-promise)
3. [Set up in four steps](#3-set-up-in-four-steps)
4. [Using the app](#4-using-the-app)
5. [Social media and other sources](#5-social-media-and-other-sources)
6. [How matching works](#6-how-matching-works) — including [the open-source stack, and what each part is allowed to see](#the-open-source-stack-and-what-each-part-is-allowed-to-see)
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
| Index each photo locally: pHash, PDQ hash and 512-d face embeddings | Upload a photo to Google Lens, Yandex, Bing or TinEye |
| Search the public web using **words you type** (a school name, a club tag) plus the **public pages you save** | Sign in to any platform, keep a cookie jar, or import a session |
| Open public pages and platform previews in a hidden local browser and collect their images | See behind a login, a closed group, or a profile that blocks anonymous visitors |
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
- **Your child's photo never leaves the machine.** The only outbound requests are (a) the public
  pages you asked it to scan, (b) a text search for the words you typed, asked of every engine in
  `text_pivot_engines` (DuckDuckGo, Bing, or your own local SearXNG), and (c) a reverse-image
  search, which is **on by default** and sends only a 320 px copy with its metadata stripped to
  Google Lens and Yandex — never the original, and never a photo you did not add to the vault. If
  you want nothing to leave at all, switch it off in Settings → Finding copies anywhere on the web;
  the app then searches only the sites you saved and the ones your words lead to.
- **No login, no session.** KidGuard never signs in, never stores cookies and never accepts a
  session file. What a logged-out visitor cannot see, it reports as a partial scan instead of
  pretending otherwise.
- **Archived copies, when a page is walled.** If a Facebook, Instagram or X page shows nothing to a
  logged-out visitor, the scanner asks `archive.org` (the Internet Archive, a non-profit public
  library) whether it kept a public capture of that same page, and reads the capture instead.
  archive.org receives the page address you asked to check — never a photo, never an account, never
  a cookie — and the log line and the evidence bundle both say when a finding came from an archived
  copy rather than the live page. Switch it off with `archive_fallback` in Settings if you would
  rather nothing at all was asked of a third party.
- **Every component is named.** [The open-source stack](#the-open-source-stack-and-what-each-part-is-allowed-to-see)
  lists each library, its licence, and what it is allowed to see, so you can check the promise
  against the code instead of taking it on trust.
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

**Step 4 — add a photo and press Scan**

1. Drag photos of your child into **Step 1** on the front page (or **Choose a file**, or paste
   with `Ctrl+V`). They are indexed on this computer: a pHash, a PDQ hash and, when a face is
   found, a 512-d facial embedding. Nothing is uploaded.
2. Optionally type **their name**, and a few **words that might appear with them** — a school
   name, a club tag, a neighbourhood. The name is the second search track: the public profiles
   that carry that name are opened as well as the pages the photo sweep reaches, because that is
   where a photo usually ends up. One name is enough — Facebook's people directory and Instagram's
   public embeds are read directly, so no search engine has to answer. Only the name and those
   words are ever sent anywhere, and the panel shows exactly which addresses the scan will read
   before you press anything.
3. Press **Scan now** in **Step 2**.
4. Read **What was found**: who posted it, where, the side-by-side comparison, and the confidence
   score. Mark each finding *verified leak* or *false positive*.

Nothing else is required. Everything voluntary lives under **More options**: the list of sites to
check, saved pages, the hands-on scan controls, accuracy packs, and the engine self-test. Press
**Run engine self-test** there if you want to prove the pHash and facial engines work on your
machine first — it uses generated images, so nothing leaves the computer.

## 4. Using the app

**The front page is the whole workflow: two steps, no account.**

```
Step 1  add a photo   →   Step 2  scan the public web   →   What was found
```

1. **Add a photo of your child.** Drag it onto the drop zone, choose a file, or paste it. It is
   copied into `data/vault/` and indexed there — this is the reference every scan compares against,
   so it stays available next week when you scan again. The badge on the card says it plainly:
   *100% local storage: photos never leave your device.*
2. **Optionally type their name, and the words that might appear with them.** A school, a club, a
   public handle. Two tracks run side by side: the **name search** (the public profiles that carry
   that name) and the **word search** (a school, a club tag). KidGuard shows *the addresses this
   scan reads* — the profiles Facebook lists for the name, and the Instagram handles the name
   suggests — and repeats that only words are sent. Leave both empty and the scan only opens the
   pages you saved.

   One name is enough; a surname is not required. Facebook and Instagram publish directories a
   logged-out visitor can read, so the name is looked up in those instead of being handed to a
   search engine: no engine has to answer, and the profiles found are scanned first, before the
   platform front pages. A name only decides *which profiles* to open — the picture comparison
   still has to agree before anything is called a match, so a common name costs a wasted page,
   never a wrong accusation.

   The name is yours to type. KidGuard never guesses who a face belongs to: there is no local face
   database to match a child against, and naming a child from a photograph would be a worse privacy
   problem than the leak itself. What the name buys you is coverage — a public post by a relative,
   a school newsletter, a club gallery, none of which a platform front page would ever show.
3. **Press *Scan now*.** KidGuard opens, as an anonymous visitor: the platform front pages, the
   pages you saved under *More options → Saved sites*, the link you pasted, and whatever the word
   search returned. Every picture it finds is compared against your vault on this computer. The
   progress bar names the page it is reading; **Stop** ends the run cleanly.
4. **Read *What was found*.** Each finding shows who posted it, where, a side-by-side comparison
   and a confidence score. Mark it *verified leak*, *false positive*, or leave it pending.

Each new scan starts from a blank list: the previous scan's *pending* findings are cleared so its
results never clutter the new ones, and verified leaks and false positives are kept because you
already made a decision on those.

The same picture reachable at two different links is two findings — each link is a place the photo
can be reported. The exact same link on the same page from the same author is stored once, however
often the page repeats it or however many times you re-scan.

Findings keep their own copy of the reference photo, the found image and the full-page screenshot
in `data/evidence/`. That copy is the proof and is what the export bundle ships.

**Everything else lives under *More options*** — nothing there is required for the flow above:

- **Saved sites** — public pages to check again on every scan: a daycare gallery, a club page, a
  public profile, a blog. Pasted links are recognised as Facebook / Instagram / TikTok / X / Reddit /
  Pinterest / YouTube and labelled with that platform. Each row reports its last scan:
  `Last scan read the page`, `Partial scan – not everything was read`, `Login wall – nothing public
  was read`, `Opened, no images`, `Could not open page`, or `Not scanned yet`.
- **Saved photos** — the same vault the front page writes to, with room to import a whole folder.
  Each photo stores a 64-bit pHash, a PDQ hash and, when a face is detected, 512-d facial
  embeddings. Removing a photo removes the findings that depended on it.
- **Sites & settings** — the roster of every place a scan can look, all switched on to begin with,
  plus any site you add. Switch one off and it is left alone. **Restore the default list** brings
  the built-ins back.
- **Watchlist scan** — the older, hands-on controls: scan every saved site, check one pasted link,
  check what an anonymous visitor can reach on a platform, compare one pasted image address, tune
  match sensitivity, install accuracy packs, look at source health, and run the engine self-test.
- **All findings** — the same verification table, on its own page.

**Watchlist (More options → Saved sites)** — public pages to check: a daycare gallery, a sports
club page, a public profile, a blog. Pause an entry with the switch, or run just that page with
**Scan now**.

**Scan (More options → Watchlist scan)** —

- **Run Scan Now** scans every active watchlist entry.
- **Check a link right now** scans a single pasted URL without adding it to the watchlist.
- **Check access before you scan** (`POST /api/platforms/probe`, see [§10](#10-api-reference)) reports
  what an anonymous visitor can reach on a platform — which public view, how many images, whether a
  login wall hid the rest — without saving any photo.
- **Check one image you already found** compares a single pasted image address against your vault —
  the fallback for feeds only you can see.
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

**Clear findings** (top of the findings list) empties the list in one go, asking first: every
finding goes, verified ones included, together with the screenshots and image copies saved as proof.
Export a bundle first if you want a copy of a verified leak. The photos in your photo list, the site
list and the images you dismissed stay as they are — a dismissed image stays ignored, because that
was a standing instruction, not a finding.

**Clear everything** (top of the scan page, and beside *What was found*) is the bigger broom, for
starting over with a different photo: it removes the findings *and* the photos in the photo list
*and* the images you dismissed, and blanks the scan report. Saved sites and settings stay, because
those are choices about how to search rather than things a search produced. Nothing is selective in
either case — you are asked once, and everything the button names goes.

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
| Instagram profile | 5–22 images from the embed stub | a login wall — KidGuard reports it instead of guessing |
| Facebook page | 2 photos from the plugin | the photo grid (80–200 pictures), still as an anonymous visitor |

Two things about Facebook are worth knowing before you judge a result.

The **front page of a profile is not the profile.** Logged out, Facebook shows the avatar, the
cover and a "See more on Facebook" dialog: 5 to 11 pictures, none of them the ones you are looking
for. The photo grid behind that dialog is public and dismissible, so KidGuard opens `/photos` first
and closes the dialog. The same profile URL went from 11 pictures checked to 84–201.

Facebook also **clamps an IP address** after a burst of page loads, and then serves a login page
instead of the grid. When that happens the scan no longer reports "0 matches" as if the profile
were clean: it says `Facebook showed only 3 picture(s), so this was not a real look at the profile`,
and the findings page keeps that sentence in view. Wait a few minutes and scan again.

Each source keeps a cursor: a scan that stops at post 300 continues at 301 next time, and once a
feed is exhausted the next scan starts again from the newest post, so new uploads are never missed.
Every scan reports how far it went — `120 images checked from 300 posts of ~364 walked` — and when a
platform refuses visitors it says so instead of reporting an empty feed.

Five more things make this work in practice:

1. **Check access first.** The Scan tab has *Check access before you scan*: it opens the URL with
   the platform's plan and reports, without downloading photos, how many images an anonymous
   visitor can actually reach and whether a login wall got in the way.
2. **Public only, and honest about it.** KidGuard is exactly what a stranger sees: no account, no
   cookies, nothing to configure, and no way to add a login. Instagram and X render little for
   strangers, and friends-only Facebook timelines render nothing — those pages are reported as a
   partial scan (`Login wall encountered - partial scan`), never as "nothing found".
3. **Manual image check.** For pages only a signed-in visitor can see (private groups,
   friends-only posts), open the post in your normal browser, copy the image address, paste it into
   *Check one image you already found* — KidGuard downloads that single image, runs the same pHash
   and face comparison, and files the finding with the page URL you supply.

4. **The walk is polite and open source.** Feed walking uses `yt-dlp` (TikTok, Pinterest) and
   `gallery-dl` (Instagram, Facebook), both local, both with a configurable pause between requests
   (`Posts per source` and the page delay in *Scan settings*). Nothing is uploaded, and no cookie
   file is ever created: the walkers run as an anonymous visitor.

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
| Instagram profile grid | stub only → reported as a login wall |
| Pinterest board | works — whole board walked, 300 pins per scan by default |
| Friends-only / private pages | blocked → use the manual image check |

---

## 5b. What KidGuard cannot read (and why that is on purpose)

Facebook and Instagram serve a login stub to any automated visitor. Signing the scanner into your
account would put your account at risk and breaks their terms, so KidGuard does not do it — and it
does not offer a session, a cookie file, or a browser extension either. Four honest routes remain,
and all of them keep the photos on your machine:

| Route | What it does | What it cannot do |
| --- | --- | --- |
| **Words, not photos** (built into the scan) | Runs two text tracks beside the photo comparison: the **name** you typed, and your own keywords (school, club tag, public handle). The pages that come back are queued and scanned | It never uploads a photo to a search engine, and it never guesses a name from a face |
| **The archived copy** (automatic, on by default) | When a walled page yields nothing, asks archive.org for its public capture of that same page and reads that instead | Only what archive.org happened to capture, and only if it captured it |
| **Saved page** (`.html`, `.mhtml`, `.zip`) | Scores a page you saved with Ctrl+S, without any network request at all | Only what your browser saved |
| **Paste an image address** (Watchlist scan) | Downloads that one public image and runs the same pHash and face comparison | Only the picture you point it at |

The archived copy is why a Facebook or Instagram profile can be read at all without an account —
and it is also what saves a page that answers with plenty of pictures that are all thumbnails. A
logged-out Facebook grid can hand over ninety 206 px thumbnails: enough to look like a good read,
useless for a face, because a face has to be about 64 px across before it can be compared honestly.
When a page shows faces but not one of them is big enough to judge, the scanner opens the archived
copy of the same page (archive.org keeps the uploads at full size) and says so in the log. If even
that fails, the page is marked *partial* with a plain sentence rather than a silent zero. It
is not a bypass: archive.org serves the same public page to everyone, and the scanner asks for a
page address, nothing more. Every scan that used it says so in the log — `Instagram showed nothing
public — opening the archived copy from archive.org instead`, followed by `Checked the archived copy
— the live page is behind a login wall.` The page address stored with the finding is the archive's
own timestamped URL, so the evidence still resolves long after Instagram's signed CDN link has
expired. Turn the whole route off in *Sites & settings → Permission to fetch* if you would rather no
third party was asked anything.

A scan that hits a wall says so in plain words — `Login wall encountered - partial scan` — and the
coverage report inside every evidence bundle repeats it, so a finding never claims more than it did.

**Checking on a schedule.** *Sites & settings* has an automatic mode: KidGuard re-runs the saved-site
scan and the word search every few hours. It never runs while you are already scanning, and the last
run and its outcome are shown for each job.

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

**The false-positive column is only as good as the photos you give it.** With the
bundled fixtures it rests on a single negative pair, so the tool prints a warning
instead of a confident `0.00`, and `--negatives <folder>` adds photos of other
people:

```bash
python scripts/eval_copy_recall.py --negatives ~/Pictures/not-my-child
```

Run it that way before you trust a threshold. Ten pairs is still a hint; a few
hundred is a rate.

**Does the small upload still find things?** Measured once against Yandex with a
public-domain portrait, comparing what each copy returned: the full-size photo
returned 56 pages and 44 images, the 320 px copy 54 pages and 46 images, the
160 px copy 59 pages and 41 images — the same volume of leads from every size,
with about two thirds of the exact image URLs in common. Shrinking the upload
does not starve the search, it shifts which results come back. That is a single
observation on one photo, not a recall figure: a real leak on a small site is
found or missed by the index, not by this app, and no local test can tell you
which.

Every image that does **not** match is deleted immediately from the temporary scan cache; only
findings keep a copy, plus one screenshot per matched page.

### Sites we check (Settings)
*More options → Sites & settings* is one list of every place KidGuard can look, and the only
thing that decides what a search touches:

| Column | Meaning |
| --- | --- |
| Switch | Whether the site is checked. Everything starts switched on. |
| Name + address | The platform or page, with the public front page it opens. |
| Status | `Connected` — the last search read photos there; `Login wall` — the public view was blocked (KidGuard never signs in); `Not checked yet` — run a search to test it; `Could not open` — the page did not load; `Ready` — the open Internet row, searched by words and by saved links only. |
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

### Ask where to look (optional advisor)

The list above is a starting point, not a cage. Under *Sites & settings → Ask where to look* you can
point KidGuard at a model you run yourself — Ollama at `http://127.0.0.1:11434`, or any
OpenAI-compatible address ending in `/v1` — and every scan then begins by asking it a single
question: *where could this child's photos plausibly be?* The answer is a fresh list of public pages
and profiles (school gallery, club page, local news, community group) plus search words, and those
become scan targets alongside the sites you saved.

- **Only words are sent.** The prompt contains the words you typed and nothing else — no photo, no
  filename, no face data. Point it at a local model and nothing leaves the machine at all.
- **It is an idea generator, not an authority.** Every place it names is opened by the scanner and
  the local matcher decides what is a match; a wrong suggestion costs one page view, never a false
  finding. Addresses on `localhost`, `127.x`, `10.x`, `192.168.x` and the other private ranges are
  refused outright, so a confused model cannot turn a scan into a request against your own network.
- **On out of the box, with nothing to switch on.** KidGuard looks for a model at
  `http://127.0.0.1:11434` on every scan and uses whichever model that machine has — no name to type,
  no toggle to find. Install [Ollama](https://ollama.com), run `ollama pull llama3.1`, and the next
  scan uses it. Everything stays on your computer in that setup: the model, the prompt and the answer.
- **A missing model is not an error.** If nothing is answering, the scan quietly uses your saved
  sites, the platform roster and the search for your words, and the card in *Sites & settings* says
  which of the two is happening. Nothing ever asks you to fix a setting before scanning.
- The model's suggestions and its search words appear per scan (`Advisor's list of places`,
  `N place(s) suggested`), so you can see exactly what it proposed and whether it was any use.
- Prefer a different runtime? *Model settings* under the card accepts any OpenAI-compatible address
  ending in `/v1`; the model name is optional there too.

### Finding copies anywhere on the web (reverse image search)

Crawling the sites you saved will never find the advert that reused your child's
photo on a domain you have never heard of. Only an image index can, so KidGuard
asks two of them — **Google Lens** and **Yandex** — on every scan, out of the box.

This is the one part of the app that hands anything to a third party, so it hands
over as little as possible:

| What goes out | What never goes out |
| --- | --- |
| A 320 px copy, re-encoded at quality 60 | The vault original, at full resolution |
| Nothing else — no words, no filenames | EXIF: GPS location, camera model, timestamp |
| Once per photo per scan | Your library, your findings, your evidence |

The copy is written to a temporary folder, uploaded, and deleted in the same
breath; `data/vault/` is only ever read. There is no "withdraw the upload" step,
because no provider offers one — which is precisely why the copy is small and
stripped rather than the original.

Both engines are on by default. Turn them off in *Sites & settings → Finding
copies anywhere on the web* if you would rather nothing left the machine at all;
the app then searches only the sites you saved and the pages your words lead to.
The same card can shrink the copy to 160 px if you want the smallest possible
upload, at the cost of a few matches.

If a provider answers with a captcha, that search stops and the scan says so
(`Google Lens: Google asked for a captcha, so that search stopped.`) — KidGuard
never solves captchas, and the rest of the scan carries on.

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

The visual pack is on by default and downloads itself once, in the background, the first time the
app starts — you do not have to install anything. The sharper-face pack is the only thing you may
want to add by hand, because it is 326 MB. Both are verified against a pinned SHA-256 checksum before
use, and nothing else ever leaves the machine.

| Pack | Size | What it adds |
| --- | --- | --- |
| Visual similarity (DINOv2-small, ONNX, Apache-2.0) | 24 MB | Composition embeddings, so heavy crops, screenshots and covered faces surface as *Visual lead*s |
| Sharper faces (InsightFace `buffalo_l`, MIT) | 326 MB | A larger face model for better facial matching at a slower speed per photo |

After installing the visual pack, vault photos are automatically re-indexed (the log line says how
many). Its lead threshold is adjustable in the same card (70–95%, default 80%): higher is stricter.

A visual lead is checked against the faces before it is shown. If both pictures contain a face that
the quality gates could score, and that face is nowhere near the face threshold — half of it, so
22% at the default 45% — the lead is dropped: a similar-looking photo of a different child is not
worth your evening. Leads survive when no face could be read (that is what they are for: crops,
screenshots, covered faces) or when the face is close enough that a turned head or a shadow could
explain the gap.

### Keeping coverage working when sites change

Social sites change their markup several times a year. KidGuard is built for that:

- **Adaptive extraction** — every platform extractor is followed by a layout-independent net
  (`srcset`, `<picture>`, inline CSS backgrounds, JSON-LD, any image-looking URL inside a JSON
  blob, escaped `\/` links). A redesign that still serves photos still yields photos.
- **Learned scan order** — the tiers that recently returned images for a platform are tried first;
  tiers that keep coming back empty move behind their alternatives.
- **Source health** — the Scan tab lists each platform with pages scanned, images checked and last
  contact. Two empty scans in a row are flagged: “layout may have changed — paste an image link, or
  enable a login”. Login walls are reported separately.
- **Opt-in live probe** — `pytest -m live` visits one real public page per platform from your
  machine and fails if a source stopped returning images, which is your early warning after a
  platform update. It is excluded from the default test run because it needs the internet.
- **Two ways to reach any photo** — the public page plan and the manual “paste an image link”
  check. If one path breaks, the other still works that day.

### The open-source stack, and what each part is allowed to see

Every part of this app is open source and runs on your machine. Nothing here is a black box, nothing
is a paid API, and nothing sends a photo anywhere. This table is the whole list — if a component is
not on it, it is not in the app.

| Part | What it does here | Licence | Where it runs | What it can see |
| --- | --- | --- | --- | --- |
| Python, FastAPI, Uvicorn | The local API server, bound to `127.0.0.1` | MIT / BSD-3-Clause | Your machine | Nothing — loopback only |
| SQLite | The database in `data/kidguard.db` | Public domain | Your machine | Nothing |
| React, Vite, Tailwind CSS | The dashboard | MIT | Your machine | Nothing |
| Playwright + Chromium | Opens the public pages you asked for | Apache-2.0 / BSD-3-Clause | Your machine | The public pages you asked to scan |
| ImageHash (pHash) | Catches resized, re-encoded, filtered copies | BSD-2-Clause | Your machine | Nothing |
| pdqhash (Meta PDQ) | A second hash that vetoes a pHash collision | MIT | Your machine | Nothing |
| InsightFace `buffalo_s` | Face detection and 512-dimension face embeddings | Code MIT, **weights non-commercial research** | Your machine, CPU | Nothing |
| OpenCV YuNet + SFace | An independent second opinion on a face | Apache-2.0 | Your machine | Nothing |
| DINOv2-small (ONNX) | Visual leads for crops and screenshots | Apache-2.0 | Your machine | Nothing |
| yt-dlp | Walks feeds that paginate (TikTok, Pinterest) | Unlicense | Your machine | The public feed you asked for |
| gallery-dl (separate program) | Walks image-first feeds (Instagram, Facebook photo tabs) | GPL-2.0 | Your machine, as a subprocess | The public feed you asked for |
| trafilatura | Reads the author and site name out of a page | Apache-2.0 | Your machine | Nothing |
| protego | Parses `robots.txt` so a scan can say what was allowed | BSD-3-Clause | Your machine | Nothing |
| bagit | Writes evidence bundles as BagIt bags with a checksum manifest | Public domain | Your machine | Nothing |
| opentimestamps-client | Optional: anchors a bundle fingerprint in Bitcoin | LGPL-3.0 | Your machine | A SHA-256 fingerprint, never a photo |
| archive.org Wayback | Optional: reads the public capture of a login-walled page | Third-party public service | Their server | One page address you asked to check |

Three honest footnotes:

- **The face weights are the only restricted part.** InsightFace's `buffalo_s` and `buffalo_l` are
  licensed for non-commercial research use. Everything else here — the hashes, the visual pack, all
  the code in this repository — is permissive. `NOTICE.md` has the full detail, including the
  SHA-256 of every model file so you can verify what you are running.
- **gallery-dl is GPL-2.0 and is run as a separate program**, not linked into this codebase, so its
  licence does not spread to the app. It is listed here because it is doing real work on your behalf.
- **No component phones home.** There is no analytics, no crash reporter, no update check, no
  licence server. The only outbound traffic is the list in [Privacy promise](#2-privacy-promise).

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
    ├── coverage_report.json   # how much of the page was read: capture mode (automated page,
    │                          # saved page, or pasted image), counters, expired URLs, warnings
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

Stored in the local database and edited in the Scan tab (thresholds) or *Sites & settings*
(schedule and keywords):

| Setting | Default | Meaning |
| --- | --- | --- |
| `face_similarity_threshold` | `0.45` | Cosine similarity needed for a facial match (0.45–0.75). Lower = finds harder photos of the same child, more lookalikes to dismiss. |
| `phash_hamming_threshold` | `10` | Max Hamming distance for a hash match (0–20). `0` = identical files only. |
| `robots_policy` | `user_initiated` | `user_initiated` reads one page as you would in your browser and records the site's robots.txt objection in the evidence; `respect` stops at any page robots.txt disallows (Facebook and Instagram profiles will be skipped); `ignore` never fetches robots.txt. |
| `reverse_image_enabled` | `true` | Ask Google Lens and Yandex where else a photo appears. Only a 320 px stripped copy is sent. |
| `reverse_image_engines` | `lens,yandex` | Which indexes to ask. |
| `reverse_image_derivative_px` | `320` | Long side of the uploaded copy. 160–1024. |
| `reverse_image_max_photos` | `5` | How many vault photos are checked per scan. |
| `notarize_bundles` | `true` | Stamp each exported bundle with OpenTimestamps. Only a file digest leaves the machine. |
| `face_engine` | `insightface` | `insightface` (512-d, non-commercial weights) or `opencv` (YuNet + SFace, 128-d, MIT/Apache-2.0). |
| `browser_engine` | `auto` | `auto`, `camoufox` (if installed) or `chromium`. A host that cannot start Camoufox falls back to Chromium and says so in the scan log. |
| `min_image_dimension` | `150` | Ignore images smaller than this (icons, logos, avatars). |
| `max_images_per_page` | `120` | Cap per page to keep scans quick. |
| `max_faces_per_page` | `400` | Cap on the CPU-heavy face step per page. Photos after the cap on that page are compared by hash only, and the scan log says so. |
| `scroll_steps` | `8` | Controlled scrolls to trigger lazy-loaded images. |
| `page_delay_min` / `page_delay_max` | `1.0` / `2.0` | Polite random delay between pages (seconds). |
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
| `child_name` | empty | The child's name, typed by the parent. Runs the name track: pages that mention the name are queued beside the photo comparison. Never inferred from a face. |
| `text_pivot_keywords` | empty | Words the scheduler may search for (school, club tag, public handle). |
| `text_pivot_engines` | `duckduckgo,bing` | Comma-separated list: `duckduckgo`, `bing`, `searxng` (a local instance). Every engine listed is asked and their pages are merged; one that refuses or answers a different question is skipped and reported. |
| `max_seconds_per_page` | `120` | How long one page may be worked on before the scan moves on (30–900). A page serving hundreds of dead or thumbnail-sized pictures is cut short rather than allowed to eat the run. |
| `max_pages_per_site` | `8` | How many pages one domain may contribute to a scan, so one site cannot fill the whole run. |
| `advisor_enabled` | `true` | Ask a model on this computer where to look. See *Ask where to look* above. |
| `advisor_url` / `advisor_model` | `http://127.0.0.1:11434` / empty | Ollama address, or an OpenAI-compatible address ending in `/v1`. Empty model name means *use whichever model is installed*. |
| `advisor_max_targets` | `12` | Most places the advisor may add to one scan. |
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
| `POST` | `/api/scan/all` | The front-page search: saved sites + the word search + saved pages, in one run. |
| `GET` | `/api/scan/all/status` | Live state of that search (`idle` when nothing runs). |
| `POST` | `/api/scan/all/stop` | Stop it after the current page. |
| `GET` / `POST` | `/api/scan/all/keywords` | Read or set the words used for the text search. |
| `PUT` | `/api/scan/all/name` | Save the child's name that drives the name track. |
| `GET` | `/api/matches?status=…` | Findings (`all`, `pending`, `verified`, `false_positive`). |
| `GET` / `PATCH` / `DELETE` | `/api/matches/{id}` | Read, review (`{"status": …}`) or delete a finding. |
| `GET` | `/api/matches/{id}/evidence?kind=reference\|matched\|screenshot\|bundle` | Evidence files; `bundle` requires `verified` (409 otherwise). |
| `GET` | `/api/matches/{id}/report` | Plain-text report + metadata JSON. |
| `POST` | `/api/matches/clear` | `{"keep_verified": true\|false}` — empty the findings list (and its proof files); returns what went and what is left. The dashboard always sends `false`: clearing is all-or-nothing. |
| `POST` | `/api/search/reset` | No body. Everything the last search produced — findings, proof, the photo list, the dismissed images, the report — so the app looks as it did before the search. Refused with `409` while a scan runs. |
| `POST` | `/api/matches/bulk` | `{"ids": [...], "status": …}` → one verdict for many findings. |
| `POST` | `/api/matches/bulk/export` | `{"ids": [...]}` → one zip with a `finding-<id>/` folder per verified finding (409 if none are verified). |
| `POST` | `/api/test-pipeline` | Run the in-app engine self-test. |
| `GET` | `/api/models` | Optional accuracy packs, install state and current lead threshold. |
| `POST` | `/api/models/{key}/install` | Download + checksum-verify a pack, then re-index the vault. |
| `DELETE` | `/api/models/{key}` | Remove a pack from this computer. |
| `GET` | `/api/sources` | Per-platform coverage health (images returned, empty scans, walls). |
| `GET` | `/api/platforms` | Supported platforms, coverage notes and what a visitor can see. |
| `POST` | `/api/platforms/probe` | `{"url": …}` → what an anonymous visitor can reach (no photos stored). |
| `POST` | `/api/scans/image` | `{"url", "page_url"?, "label"?}` → check a single pasted image URL. |
| `POST` | `/api/vault/faces/rebuild` | Re-read every vault photo with the current face engine. |
| `POST` | `/api/browser/install` | Download the Chromium build Playwright uses (the dashboard's **Download browser** button). |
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
│   ├── discovery.py        # Text-only page discovery: keyword fan-out + site expansion
│   ├── scan_all.py         # The front-page search: saved sites + words + saved pages, one job
│   ├── scanner.py          # Playwright scanner, image fetch, evidence capture
│   ├── platforms.py        # Per-platform scan plans (Facebook/Instagram/TikTok/…)
│   ├── deepwalk.py         # Whole-feed walking via yt-dlp / gallery-dl / public .json
│   ├── sources.py          # The site roster: defaults, add/clear, per-row status
│   ├── browser.py          # Browser launch (Camoufox when installed, else Chromium), anonymous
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
│       └── components/     # HomeScan, GlobalIntake, VaultManager, WatchlistManager,
│                           # ScanRunner, SitesManager, MatchReviewTable, ui
├── scripts/                # eval_copy_recall.py, eval_face_calibration.py
├── data/                   # git-ignored: vault, evidence, database, models, scratch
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
| A page clearly shows the photo but the scan found nothing | The page may load images only for signed-in visitors. Save the page (Ctrl+S → *Webpage, complete*) and score the saved file, or paste the direct image address into *Check one image you already found*. |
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
  `blocked` and stops. Use a saved page or a pasted image address instead of trying to defeat it.
- **Public pages only.** KidGuard visits pages as an anonymous visitor. Do not use it to access
  private data, and respect the terms of service of the sites you scan. Keep the scan delays
  polite; aggressive scanning can get your IP blocked.
- **"Everything on the internet" is a promise nobody can keep.** Reverse image search only sees
  what a provider has crawled and still holds in its index. That covers a lot of the open web, but
  it cannot see a closed Facebook group, a private Instagram account, a Discord server, a WhatsApp
  group, a page behind a login, or a photo that was never public. KidGuard says which engine
  proposed a page and reports empty or blocked answers instead of pretending the web is clean.
  Hidden places need a different approach (a saved site, a saved page, or a human report);
  no local tool can enumerate them.
- **Search engines rate-limit, captcha and change markup.** A blocked engine is reported as
  *Blocked by the provider* in the activity log. Wait, retry later, or run that engine from the
  manual helper. Engines are described by a small registry in `backend/discovery.py`; if a provider
  changes its result markup, harvesting degrades to "fewer sources", never to a false finding.
- **Social platforms change their walls.** Facebook, Instagram and TikTok decide what a logged-out
  visitor sees, and they change that without notice. KidGuard tries the public plugin/embed views
  first and reports honestly when a wall hid content; a scan that finds nothing there is not proof
  that nothing exists. Use the access check or the manual image check instead of assuming a clean
  result.
- **No logins, by design.** KidGuard never signs in and stores no cookies, so anything a
  logged-out visitor cannot see is out of reach. That is a deliberate limit: it keeps your accounts
  safe and keeps the tool on the right side of every platform's terms.
- **CPU cost.** Face analysis is the slow part: roughly 0.1–0.5 s per image on a modern laptop.
  Use `max_faces_per_page` and `max_images_per_page` to keep runs short.
- **Accuracy is probabilistic.** Resized/cropped/filtered copies are the sweet spot. Screenshots
  of screens, extreme rotation, heavy occlusion or very low resolution may be missed.
- **You are the data controller.** `data/` contains sensitive images of a child. Encrypt your disk
  (FileVault/BitLocker), and be careful where you copy evidence bundles.
- **HEIC/HEIF** photos are not decoded out of the box; export them as JPEG first.

## 13. Contributing

The project is public and contributions are welcome — especially from people who have run it on a
real machine, on Windows, or with a child's actual photos in the vault.

Read [CONTRIBUTING.md](CONTRIBUTING.md) first. The short version:

- **`main` is owner-reviewed.** Only the repository owners merge. Everything arrives through a pull
  request, and a pull request needs an approving review from a code owner
  ([`.github/CODEOWNERS`](.github/CODEOWNERS)); a later push dismisses that approval, so it always
  refers to the final code. Direct pushes, force pushes and branch deletion are rejected.
- **A pull request must pass three checks** — `ruff check backend`, `pytest backend/tests`,
  `npm run build` — and the required `backend` and `frontend` CI jobs run the same three.
- **The privacy rules are not negotiable.** The vault original never leaves the machine, the only
  upload is the 320 px EXIF-stripped copy in `backend/reverse_image.py`, there is no cloud or paid
  API, no logins, and no captcha solving.

Issues are the right place for questions about the privacy design; that feedback has shaped most of
this README. Everyone taking part agrees to the [code of conduct](CODE_OF_CONDUCT.md).

## 14. License

MIT — see [LICENSE](LICENSE). Use it, fork it, improve it, and keep children's photos on their
parents' machines.

**One licence detail matters before you use this commercially.** The code is MIT, but the
pretrained face models it downloads (`buffalo_s`, `buffalo_l`) come from the InsightFace model zoo
under a **non-commercial research licence**. Hash matching, the visual-similarity pack (DINOv2,
Apache-2.0) and everything written in this repository are unaffected; only facial recognition via
those InsightFace weights is restricted to non-commercial use. See [NOTICE.md](NOTICE.md) for the
full list of third-party components.
