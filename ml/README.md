# Hinga ML · Phase 1: Potato leaf disease classifier

Transfer-learning pipeline: **inspect → split → train → evaluate → export to LiteRT (.tflite)**.
Tested end to end (synthetic images): PyTorch, ONNX and int8 TFLite give identical predictions.

## 1. One-time setup (Windows, VS Code)

```powershell
# In VS Code: Terminal > New Terminal (PowerShell), inside this folder
py -3.11 -m venv .venv
.venv\Scripts\Activate.ps1          # if blocked: Set-ExecutionPolicy -Scope CurrentUser RemoteSigned

# PyTorch: pick ONE
pip install torch torchvision --index-url https://download.pytorch.org/whl/cu124   # NVIDIA GPU
pip install torch torchvision                                                      # CPU only

pip install -r requirements.txt
```
Then in VS Code: `Ctrl+Shift+P` → *Python: Select Interpreter* → `.venv`.

No NVIDIA GPU? Training on CPU works but is slow (hours). Google Colab's free GPU is the easy alternative:
upload this folder + the dataset ZIP to Drive and run the same commands with `!python ...`.

## 2. Dataset layout

```
Potato_Dataset/
  Early_Blight/  img001.jpg ...
  Late_Blight/   ...
  Healthy/       ...
```
Sub-folders inside a class folder are fine (e.g. per farm/session; see `--group-depth`).

## 3. Run the pipeline

```powershell
$DATA = "D:\Potato_Dataset"

# Step 0 (optional) - merge several datasets + remove duplicates
#   class_map.json: {"Late_Blight": ["D:\\dsA\\Late_blight", "D:\\dsB\\Potato___Late_blight"], ...}
python merge_datasets.py --map class_map.json --out merged --embed
$DATA = "merged"    # then run the steps below on the merged folder
#   (add  ../embed_groups.json  after --dups in step 2)

# Step 1 - inspect: counts, imbalance, formats, sizes, corrupt files, duplicates
python inspect_dataset.py --data $DATA --out reports

# Step 2 - split 70/15/15, keeping each plant/session/near-duplicate group in ONE split
python split_dataset.py --data $DATA --out splits --dups reports/near_duplicates.json
#   add  --group-regex "^(plant\d+)_"   if filenames encode the plant/farm
#   add  --group-depth 1                if class/<session>/img.jpg
#   add  --field-test "D:\Rwanda_Field" to hold out real farm photos as a separate test

# Step 3 - train (MobileNetV3; try --model tf_efficientnet_lite0 to compare)
python train.py --data $DATA --splits splits/splits.csv --out runs/mnv3
#   Windows DataLoader error?  add  --workers 0

# Step 4 - evaluate on the untouched test set
python evaluate.py --data $DATA --splits splits/splits.csv --run runs/mnv3
python evaluate.py --data $DATA --splits splits/splits.csv --run runs/mnv3 --split field   # if provided

# Try a photo
python predict.py --run runs/mnv3 my_leaf.jpg
```

**Kaggle:** `hinga_phase1_kaggle.ipynb` runs all of this on Kaggle with datasets attached as inputs.

## 4. Export for Android (WSL2 or Colab)

LiteRT's PyTorch converter doesn't run on native Windows. Use WSL2 (`wsl --install`, then the same
venv steps in Ubuntu) or Colab, only for this step:
```bash
pip install -r requirements.txt -r requirements-export.txt
python export.py --run runs/mnv3
python evaluate_tflite.py --data /path/to/Potato_Dataset --splits splits/splits.csv \
       --model runs/mnv3/export/hinga_potato_int8w.tflite
```
Output in `runs/mnv3/export/`: `hinga_potato_int8w.tflite` (~4.5 MB, use in Flutter),
`hinga_potato_fp32.tflite`, `hinga_potato.onnx`, `labels.txt`, `model_meta.json`.

**Flutter contract:** input `float32 [1,224,224,3]` RGB, raw 0-255 (resize short side to 255, centre-crop 224);
output = probabilities in `labels.txt` order. Normalisation and softmax are inside the model.
If max probability < `confidence_threshold` (in `model_meta.json`), show "not sure".

## What each output tells you

| File | Use |
|---|---|
| `reports/dataset_report.json`, `class_distribution.png` | Classes, counts, imbalance, sizes |
| `reports/conflicting_label_duplicates.json` | Same image under two labels: fix before training |
| `splits/splits.csv` | Which image is in train/val/test, and its group |
| `runs/*/history.csv` | Loss / accuracy / macro-F1 per epoch |
| `runs/*/eval_test/summary.md` | Headline results, weakest class, top confusions |
| `runs/*/eval_test/confusion_matrix.png` | Which diseases get mixed up |
| `runs/*/eval_test/misclassified.csv` | Every error, for manual review |
| `runs/*/eval_test/uncertainty.json` | "Not sure" threshold (tuned on val) |

## Design choices (short)
- **Best model = best validation macro-F1**, so a rare but serious disease counts as much as a common one.
- **Class-weighted loss + label smoothing** handle imbalance without duplicating images.
- **Field-style augmentation** (lighting, blur, rotation, crops) to narrow the lab→farm gap.
- **Group-aware split + near-duplicate merging** prevents inflated test scores.
- **Confidence threshold tuned on val, reported on test**: the app says "not sure" instead of guessing.
