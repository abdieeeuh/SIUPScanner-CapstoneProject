# Pembacaan tetap OCR + Gemma lokal

Catatan historis deployment **11 Desember**. Revisi sumber **20 Desember**
mempertahankan pipeline yang sama dan mengganti tombol awal dengan pembacaan
otomatis sesudah upload. Lihat [laporan terbaru](RELIABILITY_2026.md); revisi baru
belum diterapkan pada layanan aktif.

Perubahan diterapkan pada https://70.153.24.128 tanggal **11 Desember 2026**.

## Alur yang aktif

```text
Dokumen asli → Penyesuaian gambar → RapidOCR → Teks OCR
             → Gemma 4 E4B lokal → Nama dan alamat → Verifikasi petugas
```

Pilihan **Metode Pembacaan** telah dihapus. Tombol awal menjadi **Proses dengan OCR + Gemma**; proses ulang menggunakan alur yang sama. Pengaturan opsional hanya menyesuaikan gambar/halaman, seperti kondisi gambar, rotasi, crop dan deskew.

Vision langsung, hybrid dan ekstraksi regex tidak dijalankan lagi. Gemma hanya menerima teks OCR, tanpa payload gambar. Konfigurasi lama tidak dapat mengaktifkan metode lain. Jika OCR kosong/gagal atau AI belum tersedia, nama/alamat dibiarkan kosong untuk input manual, bukan diisi menggunakan tebakan atau regex.

## File dan alasan perubahan

| File | Perubahan |
|---|---|
| `views/scanner.py` | Hapus pemilih metode dan state widget lama; gunakan OCR secara tetap |
| `modules/processing_queue.py` | Tolak metode alternatif sebelum akses database; normalisasi pekerjaan lama saat claim |
| `modules/processing_worker.py` | Semua halaman terpilih diproses OCR; hanya teks dikirim ke extractor |
| `modules/extractor.py` | Hapus jalur Vision/hybrid/regex dan fallback otomatis; pertahankan chunking, schema dua field dan verifikasi konflik |
| `modules/ai_client.py` | API teks saja; hapus encoding/payload gambar |
| `config/settings.py`, `.env.example` | Mode tetap `ocr`; hapus pengaturan Vision fallback/pemilihan metode |
| `benchmarks/evaluate.py`, `benchmarks/training_smoke.py` | Pengujian baru hanya OCR + Gemma; hasil pengukuran lama dipertahankan sebagai histori |
| `tests/` dan panduan operasional | Sesuaikan kontrak UI, antrean, worker, AI dan benchmark dengan satu alur |

Private environment deployment juga dibersihkan dari `DEFAULT_EXTRACTION_MODE` dan `ENABLE_VISION_FALLBACK`. Password, akun, mapping Google Form serta metadata sesi tidak diganti.

## Keamanan data dan deployment

Snapshot database serta salinan source/config sebelumnya dibuat di lokasi backup privat. Worker AI lama dihentikan secara graceful sebelum source diganti. UI dan worker kemudian dimulai kembali; health HTTPS dan layanan UI/AI/Form diperiksa sehat.

Pekerjaan QUEUED atau yang dipulihkan dari lease lama mengikuti OCR + Gemma saat diambil worker, dengan ID dan urutan yang sama. Pekerjaan SUCCEEDED serta hasil ekstraksi terdahulu tetap memakai metadata historis aslinya. Koreksi petugas tetap dilindungi fingerprint/lease sehingga hasil antrean yang terlambat tidak menimpa data yang telah berubah.

Alur validasi per hardfile, batch per boks, nomor berkas, session resume dan konfirmasi Google Form dipertahankan. Tidak ada respons pengujian dikirim ke Google Form produksi.

## Hasil pengujian aktual

**741 tes + 28 subtes lulus**, tanpa skip/failure, **118,57 detik**. Statement coverage **94,53%**: 5.690/6.019 statement pada scope app, benchmarks, modules, views, config, migrations dan scripts. Gate minimum tetap 90%; pengecualian tidak ditambah. [Output lengkap](validation-ocr-only.txt).

Suite menggunakan akun OS non-root, MySQL 8.4 terpisah di port 13306 dan browser fixture lokal. Termasuk:

- Tidak ada dropdown metode dan state mode lama dibersihkan.
- Enqueue alternatif ditolak; pekerjaan lama/recovery menjadi OCR tanpa mengubah histori selesai.
- Halaman yang dipilih tetap melalui OCR dan gambar asli tidak berubah.
- Gemma hanya menerima teks; OCR kosong tidak memanggil AI.
- AI tidak tersedia/hasil kosong membuka input manual tanpa regex fallback.
- Koreksi, validasi, antrean, batch, autentikasi dan numbering tetap lulus.
- Benchmark menolak mode lain dan tidak melanjutkan output multimode lama sebagai OCR baru.

Pemeriksaan runtime tambahan memakai satu gambar **sintetis**, tanpa record database: RapidOCR menghasilkan 130 karakter, Gemma dipanggil sekali dengan **nol payload gambar**, metode aktual `ocr_gemma`, durasi **14,20 detik**. Nama cocok secara literal, alamat berbeda dari string pembanding. Pemeriksaan ini membuktikan jalur teks aktif, bukan akurasi lapangan; hasil tetap harus diperiksa petugas. Tidak ada prompt yang disetel untuk memaksakan kecocokan sampel tersebut.

Review terpisah tidak menemukan masalah critical/high. Ruff, kompilasi Python dan `pip check` lulus. Dokumen panduan diperbarui; hasil Vision/benchmark sebelumnya tetap ditandai historis.

## Penggunaan setelah pembaruan

Muat ulang halaman aplikasi dan login kembali jika diminta. Lanjutkan sesi boks yang sama. Tekan **Proses dengan OCR + Gemma**, periksa nama/alamat dan metadata, lalu simpan validasi. Tidak diperlukan pemilihan metode pada setiap hardfile.

Pengukuran akurasi pada dataset berizin, UAT lapangan dan kapasitas 30 pengguna tetap mengikuti batas deployment sebelumnya. Pembaruan ini tidak menjadi klaim kenaikan akurasi atau throughput yang belum diukur.
