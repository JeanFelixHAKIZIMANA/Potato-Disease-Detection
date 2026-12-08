# Roadmap

1. **Disease classifier**: inspect and merge datasets, train with transfer learning, evaluate per disease (precision, recall, F1, confusion matrix), export to `.tflite`. Code in `ml/`.
2. **Knowledge base**: symptoms, causes, prevention and treatment for each class, in Kinyarwanda. Treatment and pesticide advice must come from verified Rwandan agricultural guidance.
3. **Kinyarwanda voice and text**: Whisper-based speech recognition and Mbaza TTS, tested on native speakers and on Android offline.
4. **Mobile app**: Flutter app that brings it together, with SQLite history and optional sync.

Key risks: lab images don't match farm photos, similar-looking diseases, model size and speed on low-end phones, and the quality of Kinyarwanda speech models.
