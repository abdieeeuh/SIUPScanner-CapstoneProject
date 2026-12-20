# Evaluasi lokal

`python -m benchmarks.evaluate manifest.json --output hasil.json`

Manifest hanya berisi hardfile berizin. Setiap item `documents` mewakili **satu hardfile**, `pages` berisi path JPG/PNG halaman relatif terhadap manifest. PDF perlu dirender menjadi halaman yang relevan terlebih dahulu. Pisahkan manifest `development` dan `test`; jangan menyetel prompt menggunakan test set. Contoh struktur (bukan dataset atau hasil penelitian):

```json
{
  "approved_for_research": true,
  "split": "test",
  "preprocessing": "original",
  "hardware_notes": "Isi spesifikasi CPU, RAM, GPU, VRAM dan versi driver aktual",
  "documents": [{
    "id": "sampel-001",
    "pages": ["halaman-1.png", "halaman-2.png"],
    "ground_truth": {"nama_perusahaan": "Isi anotasi manual", "alamat": "Isi anotasi manual"}
  }]
}
```

Evaluator saat ini hanya menjalankan **RapidOCR + Gemma lokal**. Teks dari seluruh halaman hardfile digabungkan dan diberikan ke Gemma; gambar tidak dikirim ke model. OCR kosong/gagal, backend selain RapidOCR, atau AI yang tidak tersedia ditandai sebagai pengukuran tidak tersedia dan membutuhkan input manual. Tidak ada metode pembacaan lain yang dijalankan otomatis. Setiap hasil merekam metode aktual, digest model, quantization jika tersedia, versi Ollama, parameter, spesifikasi platform, durasi pemrosesan, CPU process time dan peak RSS Linux kumulatif. Angka RSS merupakan puncak proses sepanjang run, bukan pemakaian RAM eksklusif satu hardfile. Belum ada pengukuran GPU otomatis.

Exact match, normalized match, similarity, CER, WER dan completion dihitung dari anotasi. CER/WER dapat lebih besar dari 1. Label hallucination dan human correction tetap null sampai dievaluasi manusia; ketidakcocokan teks tidak otomatis merupakan hallucination.

`manual_workflow_seconds` dan `assisted_workflow_seconds` opsional harus berasal dari observasi nyata. Assisted time mencakup upload, pemrosesan, verifikasi, koreksi, Google Form dan konfirmasi. Durasi inference tidak dianggap total assisted workflow. Efisiensi hanya dihitung jika kedua pengukuran tersedia. Jangan mengirim arsip/form produksi selama benchmark.

Output memuat teks perusahaan/alamat dan harus dilindungi seperti arsip asli. Jangan commit manifest privat, hasil, atau dokumen uji ke repository. Hasil pengukuran development aktual dirangkum tanpa isi arsip di [evaluasi](../docs/TRAINING_EVALUATION.md). Manifest, OCR, referensi dan output tetap privat.

Referensi API: [Ollama chat](https://docs.ollama.com/api/chat), [structured output](https://docs.ollama.com/capabilities/structured-outputs), [Gemma 4 E4B](https://ollama.com/library/gemma4:e4b).


## Pengujian dataset contoh dengan RapidOCR

`python -m benchmarks.training_smoke MANIFEST_PRIVAT --output .local/evaluation/hasil.json --modes ocr`

Manifest memerlukan `approved_for_local_testing: true`, `split: "development_smoke"`, `source_directory`, `ocr_engine: "RapidOCR"`, serta array `samples` dengan `id`, `pages` dan dua `reference` berisi `value`/`scorable`. Referensi ambigu harus ditandai `scorable: false`. Setiap sampel mewakili pengelompokan hardfile yang diperiksa, bukan asumsi satu foto sama dengan satu hardfile. Nilai yang hanya ditinjau agen masih memerlukan validasi petugas sebelum dipakai sebagai ground truth penelitian. Output dapat dilanjutkan tanpa inferensi ulang; perubahan model/manifest/config memerlukan output baru.

Baik `benchmarks.evaluate` maupun `benchmarks.training_smoke` menggunakan RapidOCR + Gemma lokal yang sama dengan aplikasi. Flag `--modes` dipertahankan hanya untuk kompatibilitas CLI dan menerima satu nilai `ocr`; nilai lain ditolak. Resume mencocokkan kontrak pipeline, hash sumber, konfigurasi dan model agar hasil historis tidak dicampur dengan pengukuran baru.

Hasil empat pendekatan dari pengukuran sebelumnya tetap merupakan catatan historis; perubahan alur aplikasi tidak mengubah hasil, referensi atau angka lama. Gunakan output baru untuk menjalankan pipeline saat ini. Rescoring hanya memperbarui anotasi/skor pada output yang dipilih operator, tanpa mengulang inferensi atau mengganti metode aktual yang tersimpan.
