# Instalasi dan pengujian aktual lokal

## Catatan metodologi 20 Desember 2026

Angka pada dokumen ini adalah hasil historis, bukan hasil evaluator v2 atau akurasi
versi sumber terbaru. Evaluator v2 memasukkan kegagalan dalam metrik overall,
menandai referensi kosong UNSCORABLE, dan melaporkan denominator secara eksplisit.
Lihat [kontrak evaluasi terbaru](../benchmarks/README.md) dan
[laporan implementasi](RELIABILITY_2026.md). Tidak ada dataset/hasil baru yang
diklaim hanya berdasarkan perbaikan evaluator.

Pengukuran berikut berasal dari pengujian historis sebelum perubahan alur batch boks. Pada eksperimen tersebut aplikasi pernah memakai Direct Gemma Vision; mode itu sudah dihapus dari produksi kini. Waktu RapidOCR + Gemma tidak boleh digunakan sebagai waktu Vision; hasil Vision tetap catatan development terdahulu, tanpa klaim penelitian baru.

Pengukuran development 9 Desember 2026 memakai Linux Kali VM, Python 3.12.16, 4 vCPU (2 core/4 thread), RAM sekitar 16 GiB, tanpa GPU. Target produksi dari pengguna adalah **Ubuntu, RAM 32 GB, CPU saja**; model/jumlah core CPU belum tersedia. Pengukuran ini tidak membuktikan kapasitas server produksi.

## Runtime yang benar-benar dipasang

- Ollama **0.40.21**, model **gemma4:e4b**, digest prefix **dc35e8d9c606**, quantization **Q4_K_M**, download sekitar 6,6 GB.
- Service `arsip-ollama.service` aktif dan enabled; berjalan sebagai akun OS aplikasi, endpoint `127.0.0.1:11434`, `OLLAMA_NO_CLOUD=1`, satu model/satu inferensi paralel, context 4096, keep-alive 30 menit. Health check sebagai akun OS aplikasi menemukan model dan digest sebenarnya.
- RapidOCR **3.10.1**, ONNX Runtime CPU, model deteksi PP-OCRv5 mobile dan recognizer English/Latin terpasang di `.local/rapid_models`. Dua thread CPU, classifier tambahan nonaktif. Uji sintetis offline mengembalikan teks; Paddle/PyTorch tidak diimpor dalam proses RapidOCR tersebut.
- Jalur OCR legacy kedua sudah dihapus. `requirements.txt` memakai RapidOCR/ONNX; PaddleOCR hanya dependency riset opsional melalui `benchmarks/requirements-paddle.txt`.
- Gemma mengembalikan tepat dua field nama/alamat dengan schema ketat. Tahun tidak diekstrak AI. Inference memakai `think=false`, temperature 0, dua thread, timeout 600 detik dan retry 0 pada profil CPU ini.

Pada startup pertama service, perintah CLI yang langsung menyusul sempat gagal terhubung sebelum port siap; pengecekan ulang service dan health model kemudian berhasil. Tidak ada klaim restart seluruh komputer sudah diuji.

## Sampel dan batas evaluasi

Enam JPEG pada `arsip-untuk-training-AI` diuji lokal sesuai instruksi pengguna. Resource fork `__MACOSX` diabaikan. Pengelompokan memeriksa subjek utama yang tampak pada tiap gambar; lembar yang saling bertumpuk tidak diam-diam dihitung sebagai hardfile tambahan.

Referensi privat ditinjau agen dari gambar dan masih **provisional**, belum divalidasi petugas secara independen. Nama satu sampel ambigu sehingga dikeluarkan dari scoring nama: lima nama dan enam alamat dapat diberi skor (11 field). Seluruh sampel adalah development smoke set, bukan test set penelitian. Tidak ada klaim akurasi produksi dari sampel kecil ini. Nama/alamat asli, OCR, manifest dan keluaran AI tidak ditulis dalam laporan publik.

## Hasil yang terukur

| Pendekatan | Sampel tersedia | Field terisi | Nama cocok setelah normalisasi (5) | Similarity alamat (6) | Rata-rata ekstraksi, detik |
|---|---:|---:|---:|---:|---:|
| RapidOCR + Regex | 6/6 | 100.0% | 80.0% | 0.661 | 0.00 |
| RapidOCR + Gemma | 6/6 | 100.0% | 100.0% | 0.914 | 9.77 |
| RapidOCR + Gemma hybrid | 6/6 | 100.0% | 100.0% | 0.914 | 6.25 |
| PaddleOCR + Gemma (teks relevan) | 6/6 | 100.0% | 100.0% | 0.937 | 12.01 |
| Gemma Vision langsung | 6/6 | 33.3% | 20.0% | 0.278 | 47.46 |

Strict exact match nama pada RapidOCR + Gemma adalah **0/5**, sedangkan normalized match **5/5**; perbedaan format/tanda baca tidak boleh disembunyikan dengan hanya melaporkan normalized match. Exact match alamat RapidOCR + Gemma **0/6**; similarity bukan akurasi. CER alamat rata-rata 0.114 dan WER 0.431. Hasil tetap perlu verifikasi manusia.

Waktu RapidOCR per gambar: 2.91, 1.88, 1.84, 1.50, 1.47, 1.39 detik; rata-rata **1.83 detik**, termasuk inisialisasi model pada gambar pertama. Run Paddle pembanding memakai rata-rata **14.26 detik** OCR. Selisih ini berasal dari run terpisah, bukan eksperimen teracak pada server produksi.

Rata-rata RapidOCR + Gemma pada run ini sekitar **11.60 detik** untuk OCR dan ekstraksi. Angka tersebut belum termasuk pengambilan foto, upload, koreksi manusia, jaringan Google Form atau konfirmasi; bukan total assisted workflow. Puncak RSS Ollama+llama-server tersampling pada run Rapid sekitar **6,77 GiB**; ini penjumlahan RSS proses yang dapat menghitung shared pages lebih dari sekali, bukan pengukuran RAM model eksklusif.

Hybrid dijalankan setelah OCR + Gemma pada input yang sama sehingga memperoleh keuntungan prompt cache/model hangat. Seluruh hasil hybrid Rapid pada sampel ini lengkap melalui jalur OCR; tidak ada fallback vision yang terpicu. Waktu hybrid tidak membuktikan percepatan intrinsik terhadap OCR + Gemma. Run Paddle awal tanpa relevant selection memerlukan rata-rata 49,29 detik ekstraksi; setelah pemilihan blok label perusahaan/alamat tanpa pemotongan karakter sembarang, run development terpisah menghasilkan 12,01 detik. Urutan/cache/beban host berbeda, sehingga perbandingan ini indikatif.

Vision langsung menghasilkan dua field kosong pada empat dari enam gambar (completion gabungan 33,3%). Nilai kosong tersebut dihitung sebagai kegagalan melengkapi data; kemampuan multimodal tidak menjamin keterbacaan arsip pudar.

Hallucination rate, human correction rate, waktu manual, waktu assisted lengkap dan penghematan per boks belum diukur. Diperlukan anotasi manusia, 50–100 hardfile berizin yang representatif, pemisahan development/test, urutan eksperimen terkontrol dan hardware produksi untuk kesimpulan capstone.

## Bukti privat dan reproduksi

- `.local/evaluation/rapid_manifest.json`, `rapid_ocr_run.json`, `rapid_progress.log`: tiga pendekatan, 18 pengukuran atas enam gambar.
- `.local/evaluation/vision_run.json`: enam pengukuran vision langsung.
- `.local/evaluation/ocr_hybrid_run.json`: 18 pengukuran Paddle awal.
- `.local/evaluation/optimized_ocr_run.json`: enam pengukuran Paddle dengan pemilihan teks relevan.

JSON hasil/manifest dibuat `0600` dan diabaikan Git. Rescore tidak menjalankan inferensi ulang atau mengubah hasil AI. Lihat [benchmark CLI](../benchmarks/README.md) dan [kapasitas antrean](CONCURRENCY.md). Pengujian ini tidak mengirim data ke Google Form.

## Pekerjaan produksi yang masih diperlukan

Konfigurasikan kredensial database instansi, backup dan migrasi eksplisit; database produksi tidak disentuh. Database uji lokal MariaDB port 13306 bersifat disposable dan bukan database operasional. Uji instalasi Ubuntu 32 GB, CPU sebenarnya, permissions, backup/restore, beban pengguna dengan dokumen berbeda serta UAT mobile/desktop belum dijalankan pada server tujuan. Google Form telah diperiksa baca-saja; uji submit otomatis memakai Chromium pada form fixture lokal, bukan arsip/form produksi.
