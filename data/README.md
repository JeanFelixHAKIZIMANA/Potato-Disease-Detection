# Datasets

Images are not committed. On Kaggle, attach them with **Add Input**. Locally, put them under `data/` (git ignores everything here except this file).

| Dataset | Content | Used for |
|---|---|---|
| [aarishasifkhan/plantvillage-potato-disease-dataset](https://www.kaggle.com/datasets/aarishasifkhan/plantvillage-potato-disease-dataset) | PlantVillage lab images: Early blight, Late blight, Healthy | leaf model |
| [faysalmiah1721758/potato-dataset](https://www.kaggle.com/datasets/faysalmiah1721758/potato-dataset) | Same PlantVillage images (removed by dedupe) | leaf model |
| [warcoder/potato-leaf-disease-dataset](https://www.kaggle.com/datasets/warcoder/potato-leaf-disease-dataset) | Field photos, uncontrolled environment | leaf model: Healthy, Phytopthora (as Late_Blight), Pest only. Broad labels (Bacteria, Fungi, Virus, Nematode) are skipped. |
| [Mendeley d5b3fzpw3g v1](https://data.mendeley.com/datasets/d5b3fzpw3g/1) | Field photos, Bangladesh: Healthy, Late blight, Soft rot, Leaf roll, PVX, PVY (CC BY 4.0) | leaf model. Upload the ZIP to Kaggle as your own dataset. |
| [Mendeley 7vm7xskfg4 v2 (PotatoCare)](https://data.mendeley.com/datasets/7vm7xskfg4/2) | Tuber photos | **not used yet**: kept for a later tuber model |

Unified leaf classes: Healthy, Early_Blight, Late_Blight, Bacterial_Soft_Rot, Leaf_Roll_Virus, PVX, PVY, Pest_Damage.

Still missing: real photos from Rwandan farms. When collected, keep them as a separate `field` test set (`split_dataset.py --field-test`) and never train on them.
