# Antrean AI untuk 30 petugas

Pembacaan selalu memakai RapidOCR → teks OCR → Gemma lokal; antrean AI dan antrean pengiriman batch tetap terpisah. Angka RapidOCR/PaddleOCR di bawah adalah pengukuran historis, bukan benchmark 30 pengguna dengan dokumen berbeda setelah perubahan ini. [Alur batch boks](BOX_BATCH_WORKFLOW.md) menjelaskan validasi tanpa menunggu Google Form.

UI petugas dan worker AI berjalan terpisah. Upload menyimpan draft dan permintaan pembacaan dalam transaksi yang sama. Worker memindahkannya secara adil ke antrean aktif ketika kapasitas tersedia. Browser dapat melanjutkan verifikasi dokumen lain. Worker membaca halaman secara bertahap dari manifest lokal, melakukan preprocessing, RapidOCR lalu inferensi Gemma dari teks OCR, dan menerapkan hasil dalam transaksi pendek dengan pemeriksaan versi/fingerprint. Nomor berkas dan pengiriman Google Form tidak berubah karena enqueue maupun penyelesaian pekerjaan AI. [Perubahan skema 4 dan batas pengukuran](RELIABILITY_2026.md).

## Kapasitas dan batas awal

Target produksi adalah Ubuntu, RAM 32 GB, CPU saja; spesifikasi CPU belum tersedia. Mesin pengujian development mempunyai 4 vCPU, RAM sekitar 16 GiB, tanpa GPU. Production memakai RapidOCR/ONNX, dua thread OCR dan dua thread Gemma sebagai nilai awal. Gunakan satu worker inferensi terlebih dahulu:

```dotenv
PROCESSING_MAX_PENDING=120
PROCESSING_MAX_PER_USER=4
PROCESSING_WORKERS=1
PROCESSING_LEASE_SECONDS=600
PROCESSING_CPU_THREADS=2
```

Parameter antrean dapat diatur melalui environment. Semua worker harus memakai batas `PROCESSING_WORKERS` yang sama. Menjalankan banyak proses worker tidak menghilangkan batas ini: claim memegang singleton scheduler dan memeriksa jumlah RUNNING secara transaksional. Jangan menaikkan concurrency hanya karena ada 30 browser; model/context paralel dapat menghabiskan RAM. Jumlah pengguna serentak berbeda dari jumlah inferensi yang benar-benar diproses paralel.

Setelah migrasi versi antrean dijalankan administrator:

```bash
python -m modules.processing_worker
```

Jalankan melalui service manager pada deployment. Worker harus memakai environment MySQL/storage/Ollama yang sama dengan Streamlit. `--once` memproses paling banyak satu pekerjaan untuk pemeriksaan operator; tidak memasukkan pekerjaan baru. Tidak ada AI inference pada Streamlit rerun biasa.

## Aturan integritas dan fairness

- Satu job QUEUED/RUNNING per record dipaksakan unique constraint. Klik berulang mengembalikan job yang sama.
- Kapasitas global dan per akun memberi backpressure; draft tetap tersimpan ketika antrean penuh.
- Scheduler memilih petugas yang paling lama belum mendapatkan giliran. Banyak hardfile dari satu petugas tidak mengambil seluruh giliran petugas lain. Maksimal satu RUNNING untuk petugas yang sama.
- Job menyimpan fingerprint state record pada saat enqueue. Koreksi, verifikasi, atau pergantian petugas sebelum hasil diterapkan membuat hasil menjadi STALE. Hasil AI tidak menimpa koreksi manusia.
- Status: QUEUED, RUNNING, SUCCEEDED, FAILED, CANCELLED, STALE. Gagal membaca tidak menghasilkan konfirmasi Google Form atau nomor resmi.
- Worker menyimpan lease token dan heartbeat. Worker lama tidak dapat menerapkan hasil setelah token dibatalkan/digantikan atau lease kedaluwarsa. Pekerjaan inferensi yang terputus boleh dijalankan ulang paling banyak dua attempt karena tidak mengirim data ke Google Form.
- Transaksi tidak ditahan ketika OCR/Gemma berjalan. Petugas tetap dapat menyimpan koreksi selama model membaca.
- Pembatalan mencegah penerapan hasil; request inferensi yang sudah berjalan dapat tetap menggunakan CPU sampai runtime selesai/timeout. Ini tidak dianggap sebagai pengiriman arsip.
- Polling browser hanya aktif saat diperlukan, setiap dua detik, menggunakan kolom status ringan tanpa OCR text/BLOB. Token login divalidasi pada setiap fragment rerun.

## Pengukuran aktual antrean

Pada 9 Desember 2026, 30 client serentak diuji terhadap MariaDB lokal dengan worker **simulasi** 20 ms. Seluruh enqueue, claim, commit hasil, polling dan cleanup benar-benar menggunakan MySQL. Hasil ini mengukur overhead antrean/database, **bukan kecepatan Gemma**:

| Pengukuran | Hasil |
|---|---:|
| Job berhasil | 30/30 |
| RUNNING maksimum teramati | 1 |
| Enqueue p50 / p95 / p99 | 0,164 / 0,195 / 0,206 detik |
| Query polling p95 | 0,018 detik |
| Waktu antrean p95 | 1,940 detik |
| Total run | 2,378 detik |
| Pengiriman Google Form | 0 |

Bukti privat tersimpan di `.local/load-test-30-simulated.json`. Waktu inferensi Gemma pada dokumen sebenarnya harus dilaporkan terpisah. Nilai antrean 30 client di atas tidak boleh ditulis sebagai kemampuan memproses 30 dokumen AI dalam 2,378 detik.

Untuk reproduksi pada database disposable berakhiran `_test` yang telah dimigrasi dan sedang tidak dipakai suite/worker lain:

```bash
python -m benchmarks.load_test --clients 30 --workers 1 --engine simulated \
  --output .local/load-test-30.json
```

Untuk pengukuran dengan inference sungguhan pada dokumen yang diizinkan:

```bash
python -m benchmarks.load_test --clients 30 --workers 1 --engine local \
  --document 'arsip-untuk-training-AI/FILE-YANG-DIIZINKAN.jpeg' \
  --max-seconds 3600 --output .local/load-test-30-gemma.json
```

Perintah local benar-benar menjalankan dokumen yang sama pada 30 akun uji terisolasi dan dapat membutuhkan waktu panjang pada CPU. Dokumen/hasil tetap lokal; tidak ada submission form. Jangan menjalankan benchmark ini pada database operasional. Worker benchmark dibatasi pada record fixture-nya sendiri, dan fixture dibersihkan setelah seluruh worker berhenti; apabila worker masih aktif, fixture dipertahankan untuk recovery.

## Menentukan kapasitas deployment

Ukur arrival rate, durasi OCR dan inference, wait p50/p95/p99, RAM/VRAM puncak, dan jumlah antrean. Batas throughput kira-kira jumlah worker dibagi durasi layanan aktual. Jika 30 petugas menghasilkan dokumen lebih cepat daripada kapasitas model, antrean akan bertambah meskipun UI responsif. Kurangi proses ulang, gunakan OCR saat cukup jelas, dan pertahankan model tetap hangat; untuk throughput yang lebih tinggi, ukur konfigurasi CPU/GPU yang lebih kuat sebelum menaikkan worker.

Tidak ada janji waktu respons 30 pengguna atau angka akurasi AI berdasarkan benchmark simulasi. Ukur kemampuan inference dan beban login/verifikasi pada hardware deployment sebenarnya.


## Pengujian 30 pengguna dengan OCR dan Gemma nyata

Run development memakai satu gambar yang diizinkan, 30 akun sintetis, 30 request serentak, satu worker, CPU 4 vCPU/RAM 16 GiB. Semua enqueue, OCR, inferensi Gemma, commit hasil dan polling benar-benar dijalankan. Tidak ada Google Form yang dikirim. `SUCCEEDED` berarti pekerjaan selesai disimpan, bukan setiap field pasti benar.

| Metrik | PaddleOCR + Gemma, run awal | RapidOCR + Gemma, run terbaru |
|---|---:|---:|
| Pekerjaan selesai | 30/30 | 30/30 |
| Worker aktif maksimum | 1 | 1 |
| Total run | 645.13 detik | 338.56 detik |
| Enqueue p95 | 0.105 detik | 0.126 detik |
| Query polling p95 | 0.015 detik | 0.014 detik |
| Tunggu antrean p95 | 593.53 detik | 315.19 detik |
| Enqueue sampai hasil p95 | 614.55 detik | 324.39 detik |
| Throughput run | 2.79 pekerjaan/menit | 5.32 pekerjaan/menit |

Bukti privat: `.local/load-test-30-real-ai.json`, `.local/load-test-30-rapidocr-real-ai.json`, serta `.local/load-test-30-rapidocr-environment.json`. Snapshot lingkungan saat run Rapid berjalan memeriksa metadata 15 pekerjaan yang saat itu sudah selesai: engine aktual RapidOCR, metode `ocr_gemma`. Tidak ada isi perusahaan/alamat pada snapshot lingkungan.

Model/input yang sama berulang dapat memperoleh keuntungan prompt cache; kedua run dilakukan berurutan, bukan eksperimen acak. Ollama service direstart sebelum run Rapid, sehingga pemuatan model awal juga masuk durasi. Perbedaan cache, workload host dan runtime membatasi perbandingan langsung. Angka sekitar 5.32 pekerjaan/menit ini tidak boleh dijanjikan untuk 30 dokumen berbeda, arsip sulit dibaca, atau server produksi yang CPU-nya belum diketahui.

Run Rapid mengukur antrean lengkap dengan AI, sedangkan angka 2,378 detik pada bagian sebelumnya menggunakan processor simulasi. Waktu enqueue yang rendah menjaga operasi UI singkat; antrean p95 sekitar 315 detik tetap menunjukkan bottleneck kapasitas inferensi. Kebutuhan peningkatan CPU/GPU atau jumlah worker harus diputuskan setelah benchmark hardware produksi, bukan berdasarkan RAM 32 GB saja. Pengujian ini tidak mengukur 30 browser nyata, kecepatan login/upload serentak, pengiriman Google Form atau waktu kerja manusia.
