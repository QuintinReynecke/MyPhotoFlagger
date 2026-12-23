# Third-party notices

KidGuard Local is MIT licensed (see [LICENSE](LICENSE)). It stands on other people's work, and a
few of those pieces carry terms you should know before you redistribute or sell anything built on
this project.

## Python dependencies

| Package | Licence |
| --- | --- |
| FastAPI, Uvicorn, Starlette, Pydantic | MIT / BSD-3-Clause |
| Pillow | MIT-CMU |
| ImageHash | BSD-2-Clause |
| NumPy | BSD-3-Clause |
| Playwright (Python + Chromium) | Apache-2.0 |
| InsightFace (library code) | MIT |
| ONNX Runtime | MIT |

`pip install -r backend/requirements.txt` pulls these from PyPI under their own terms.

## Frontend dependencies

React, React DOM and Vite are MIT. Tailwind CSS is MIT. Icons are drawn locally in
`frontend/src/components/ui.jsx` — no icon package is bundled.

## Downloaded model weights

These are fetched only when the user clicks install in the *Accuracy packs* card, and they are
stored locally under `data/models/` or `~/.insightface/models/`.

| Model | Where it comes from | Licence | What it means for you |
| --- | --- | --- | --- |
| `buffalo_s` (default face engine) | InsightFace model zoo, downloaded automatically by the InsightFace library on first facial match | **Non-commercial research use only** | Facial recognition in this app is restricted to non-commercial use. Personal, family, school, NGO and research use is fine; a paid product that ships this model is not. |
| `buffalo_l` (optional sharper face pack) | Same source, fetched on install | **Non-commercial research use only** | Same restriction as above. |
| DINOv2-small, quantized ONNX (optional visual pack) | `onnx-community/dinov2-small` on Hugging Face, converted from Meta's DINOv2 weights | Apache-2.0 | Usable commercially. Model card: <https://huggingface.co/facebook/dinov2-small> |

The pinned DINOv2 file is verified against a SHA-256 checksum before use, so the file you run is the
file that was audited:

```
dinov2-small-quantized.onnx
sha256 c179f8f7f592449c4c1bca4cd124a7538021428c5ffb89afde9503935b197efb
```

### Practical consequence

Perceptual-hash matching, the visual-similarity pack and every line of code in this repository can
be used commercially under MIT. If you need commercial facial recognition, swap the InsightFace
weights for a model you are licensed to use (`KIDGUARD_DISABLE_FACE=1` runs the app hash-and-visual
only) or obtain a commercial licence from InsightFace. Do not present this app's facial matching as
commercially licensed without doing one of those two things.

## Scanned content

Screenshots and matched images saved into `data/evidence/` are copies of other people's pages. They
are evidence for a parent's own review and for platform or legal reporting. They are not yours to
republish, and copyright in them stays with whoever published them.

## Sample media used by the self-test

The engine self-test and test suite ship two public-domain nineteenth-century portraits (Abraham
Lincoln, Frederick Douglass) so facial matching can be proven without ever using a real child's
photo. The same two portraits are the sample folder the in-app self-test compares against
(`backend/sample_data/`). Provenance and regeneration steps are in
[backend/tests/fixtures/README.md](backend/tests/fixtures/README.md).
