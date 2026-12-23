# Test fixtures

Two nineteenth-century portraits, both public domain:

- `face_a.jpg` — Abraham Lincoln (photograph by Alexander Gardner, 1863).
- `face_b.jpg` — Frederick Douglass (photograph, c. 1880s).

Both photographs were published well before 1929 and are in the public domain in every
jurisdiction, which is why they are used here: the engine self-test and the test suite need to prove
that facial matching identifies the same person and separates different people, and it must never use
a real child's photo to do that.

`face_a.npy` and `face_b.npy` are cached face embeddings generated from these two images, so tests
that only need a vector do not have to run the detector.

To regenerate them:

```bash
.venv/bin/python - <<'EOF'
import numpy as np, vision_engine
analysis = vision_engine.analyze_image("backend/tests/fixtures/face_a.jpg", max_faces=1)
np.save("backend/tests/fixtures/face_a.npy", analysis.faces[0].embedding)
EOF
```
