# Hinga

Offline-first potato disease assistant for farmers in Rwanda. A farmer photographs a potato leaf. The app suggests the most likely disease, or says it isn't sure, and explains what to do in Kinyarwanda, by text or voice. Everything works without internet.

## Repository layout

| Folder | What it holds | Status |
|---|---|---|
| [`ml/`](ml/) | Leaf disease classifier: merge datasets, dedupe, split, train, evaluate, export to `.tflite` | **Phase 1: in progress** |
| [`data/`](data/) | Where datasets go locally (not committed) and where they come from | reference |
| [`app/`](app/) | Flutter Android app (offline inference, SQLite history, Kinyarwanda UI) | Phase 4 |
| [`docs/`](docs/) | Roadmap and design notes | reference |

## Quick start (Phase 1)

The easiest path is Kaggle: import [`ml/hinga_phase1_kaggle.ipynb`](ml/hinga_phase1_kaggle.ipynb), attach the datasets listed in [`data/README.md`](data/README.md), turn on GPU and Internet, and choose **Run All**.

To run locally on Windows with VS Code, see [`ml/README.md`](ml/README.md).

## Model contract (what the app receives)

- Input: `float32 [1, 224, 224, 3]`, RGB, raw 0-255 (resize the short side to 255, then centre-crop 224).
- Output: class probabilities in `labels.txt` order. Normalisation and softmax are built into the model.
- If the highest probability is below `confidence_threshold` (in `model_meta.json`), the app shows "not sure" instead of a diagnosis.

## History

This repository started as a Next.js + Firebase web prototype with a small Keras CNN (3 classes). That code needed a server and couldn't work offline, so it was removed in favour of the Hinga plan. It is still in the git history before this restructure.
