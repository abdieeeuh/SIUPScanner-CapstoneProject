# Audit dan perbaikan Arsip Vision — 20 Desember 2026

Dokumen ini menjelaskan perubahan pada sumber setelah baseline `dd613a0`.
Layanan aktif, database produksi, kredensial dan Google Form produksi **tidak
diubah** pada pekerjaan ini. Panduan deployment aktual 11 Desember tetap menjadi
catatan historis; perubahan berikut memerlukan review dan deployment tersendiri.

## Kondisi awal dan ruang lingkup

Arsitektur existing sudah memisahkan Streamlit, MySQL, original lokal, worker
pembacaan dan outbox Google Form. Batch membekukan urutan setelah seluruh
hardfile diverifikasi; seluruh nomor resmi diselesaikan setelah penerimaan batch
terkonfirmasi. Kontrol tersebut dipertahankan. Tidak ada framework, database,
OCR engine, maupun model baru.

Temuan paling penting adalah denominator evaluasi yang mengabaikan pekerjaan
gagal; ground truth kosong bernilai sempurna; manifest kosong yang lolos;
rekap yang hanya diperiksa headernya; lokasi original dan ZIP tidak konsisten;
pembacaan PDF yang menampung semua raster; upload yang masih memerlukan tombol
pembacaan; koreksi last-write-wins; TOTP yang bisa digunakan kembali; dan celah
pemulihan status outbox sesudah worker berhenti.

## Arsitektur dan workflow terbaru

```mermaid
flowchart TD
    A[Login dan pemeriksaan akun aktif] --> B[Nomor boks manual + default sesi]
    B --> C[Validasi kompatibilitas boks dan mapping Google Form]
    C --> D[Upload satu hardfile atau kamera]
    D --> E[Simpan original, manifest, draft UUID]
    E --> F[Transaksi MySQL: draft + processing request]
    F --> G{Kapasitas antrean tersedia?}
    G -->|Belum| H[WAITING persisten; jadwalkan otomatis]
    H --> G
    G -->|Ya| I[Worker: satu halaman per tahap]
    I --> J[Preprocessing ringan → RapidOCR → teks]
    J --> K[Gemma lokal: nama dan alamat]
    K --> L[Periksa fingerprint dan versi sebelum menerapkan]
    L --> M[Petugas koreksi, validasi, lanjutkan]
    M -->|Masih ada hardfile| D
    M --> N[Ringkasan original, jumlah fisik, validasi, duplikat dan urutan]
    N --> O[Finalisasi data boks]
    O -->|Belum ada upaya kirim: batalkan| D
    O --> P[Petugas menyetujui batch]
    P --> Q[Worker Google Form; satu respons per hardfile]
    Q --> R{Penerimaan terkonfirmasi?}
    R -->|Tidak pasti| S[UNCERTAIN; rekonsiliasi; tidak auto retry]
    S -->|Dipastikan belum terkirim| Q
    R -->|Semua terkonfirmasi| T[Nomor resmi + folder + Excel tervalidasi]
    T --> U[Tutup boks; boks berikutnya tetap input manual]
```

Nomor boks tidak diubah, ditambah satu, atau dialokasikan otomatis. Leading zero
tetap dipertahankan. Google Form yang sudah diverifikasi hanya menerima angka;
format prefix ditolak sebelum mulai sesi dengan penjelasan, bukan dinormalisasi
diam-diam. Nama petugas dan mapping berasal dari akun; snapshot tetap historis.
Tahun individual tidak mengubah default sesi. Jumlah selalu satu per hardfile,
termasuk PDF atau beberapa foto dalam satu grup.

## Status temuan

| Temuan | Status implementasi | Bukti dan batas |
|---|---|---|
| Evaluator membuang pekerjaan gagal | FIXED | Metrik v2 memisahkan availability, conditional dan overall dengan denominator |
| Ground truth kosong mendapat skor sempurna | FIXED | UNSCORABLE, skor null; anotasi manusia tetap diperlukan |
| Alamat lanjutan dan komponen terpotong | PARTIALLY FIXED | Prompt lebih eksplisit; kandidat alamat prefix memilih teks panjang yang benar-benar dihasilkan; akurasi lapangan belum dibuktikan |
| Manifest kosong/hash/identitas/jumlah tidak diperiksa | FIXED | Pemeriksaan UUID, sesi, ukuran, file tak terdaftar, hash per file dan hash database |
| ZIP melewatkan original | FIXED | Menggabungkan folder final canonical dengan folder rekap legacy, tanpa memindahkan histori |
| Rekap hanya memeriksa header | FIXED | Sembilan metadata, jumlah, boks, nomor, duplikat dan status confirmed dibandingkan ke MySQL |
| Backup memakai buffer seluruh original | FIXED | Streaming file/checksum/restore; metadata JSON tetap dibatasi |
| Permintaan upload tertunda hilang saat backup | FIXED | Format backup 5 menyertakan processing_requests; format 2–4 dibaca dengan default eksplisit |
| Backup terenkripsi dan tujuan terpisah | PARTIALLY FIXED | GnuPG, verifikasi, retensi dan template timer tersedia; belum dipasang di layanan aktif/offsite |
| Crash sesudah receipt/gagal tersimpan | FIXED | Pemulihan bookkeeping lokal dari job durable, tanpa mengulang request remote |
| Kegagalan lama menimpa retry baru | FIXED | Urutan attempt persisten dan pemeriksaan attempt terbaru di bawah lock |
| Upload memerlukan tombol OCR | FIXED | Upload/kamera otomatis membuat intent; batch multi-hardfile hanya memerlukan konfirmasi pengelompokan |
| Queue penuh kehilangan penjadwalan | FIXED | WAITING persisten, scheduler bounded dan fair, UUID/idempotensi dan source fingerprint |
| Koreksi beberapa tab hilang | FIXED | UI membawa row_version; versi lama ditolak; hasil worker memakai fingerprint termasuk versi |
| Finalisasi tidak dapat dibatalkan | FIXED | Hanya sebelum riwayat outbox pertama; alasan dan pengembalian nomor sementara dicatat |
| Petugas nonaktif menghentikan penyelesaian batch | FIXED | Delegasi admin eksplisit, job belum dicoba dapat diambil alih, snapshot pemilik tetap |
| PDF memuat semua raster sekaligus | FIXED | Iterator per halaman, budget raster dan batas hardfile/teks eksplisit |
| Orientasi dan preprocessing untuk semua kondisi dokumen | PARTIALLY FIXED | EXIF dan enhancement ringan otomatis; rotasi tanpa EXIF/deskew sulit masih opsional; manfaat akurasi belum diukur pada dataset lapangan |
| TOTP replay | FIXED | Counter monoton dikonsumsi di transaksi dengan row lock, termasuk saat enrollment |
| Riwayat mengambil seluruh tabel | FIXED | Filter/pagination/selective columns di SQL; ekspor penuh hanya saat diminta dan scoped |
| Deteksi duplikat tanpa alasan pengecualian | FIXED | File identik membutuhkan review tercatat sebelum verifikasi; nama sama tidak otomatis ditolak |
| Exactly-once remote Google Form | REQUIRES EXTERNAL ACCESS | Google Form tidak menyediakan idempotensi remote untuk browser; UNCERTAIN tetap membutuhkan bukti |
| Reuse proses browser untuk mengurangi overhead batch | NOT FIXED | Konteks/browser terisolasi existing dipertahankan; belum ada benchmark berizin yang membuktikan manfaat dan keamanan reuse pada target |
| Kapasitas 30 petugas tanpa bottleneck | REQUIRES FIELD VALIDATION | Harness burst/continuous tersedia; simulasi SQL bukan benchmark inferensi |
| Akurasi 50–100 hardfile dan efisiensi petugas | REQUIRES FIELD VALIDATION | Memerlukan izin dataset, anotasi manusia, dev/test split dan observasi waktu nyata |
| UAT desktop/mobile petugas | REQUIRES FIELD VALIDATION | Skenario tersedia; belum dinyatakan lulus |

Status FIXED berarti perubahan perangkat lunak memiliki regression test; bukan
sertifikasi sistem operasional atau jaminan bahwa semua dokumen dapat terbaca.

## Penyelesaian per tahap

| Tahap | File utama dan hasil | Pengujian aktual | Pekerjaan berikutnya |
|---|---|---|---|
| 1 — Critical fixes | benchmarks/evaluate.py dan training_smoke.py; storage_manager, excel_handler, backup_manager, form_dispatch; metrik dan bukti penyimpanan/pengiriman diperiksa agar kegagalan tidak tersamarkan | Regression evaluator/storage direproduksi sebelum perbaikan; 11 tes integrasi output/restore terakhir lulus; semuanya tercakup suite akhir | Restore media instansi dan validasi dataset manusia |
| 2 — Workflow | archive_session_manager, processing_requests/queue, scanner/common/sessions, box_batch_manager, migrasi reliability; draft/intents atomik, versi koreksi, unfreeze/delegasi | 7 regression awal upload/versi lulus; suite SQL antrean dan UI akhir mencakup kapasitas penuh/restart/idempotensi; 28 tes tambahan batch/UI lulus | UAT petugas pada release staging |
| 3 — Performa/keamanan | processing_worker, preprocessor, extractor, ai_prompt, ocr_engine, auth_manager, history_repository dan views/history; membatasi RAM, menutup TOTP replay dan mengurangi pembacaan SQL | Kasus streaming/raster/kontrak AI, TOTP replay/race, otorisasi dan history termasuk dalam 921 tes; audit dependency 69 paket bersih | Ukur OCR/Gemma pada hardware dan dokumen berizin; review kebijakan MFA/retensi instansi |
| 4 — Testing/evaluasi | tests baru, benchmarks/load_test dan efficiency, scripts/verify_quality; metrik statement/branch dan efisiensi terpisah | 921 tes + 28 subtes, tanpa skip; 396 pekerjaan antrean simulasi; angka rinci di artefak | Continuous inference nyata, manual-vs-assisted dan test form berizin |
| 5 — Dokumentasi/review | README, panduan workflow/instalasi/Ubuntu/UAT, laporan ini dan BACKUP_RECOVERY | Review independen menemukan enam masalah integrasi yang diperbaiki; Ruff/compileall/pip check/diff check lulus | Persetujuan dan pelaksanaan deployment terencana; tidak ada perubahan produksi pada tahap ini |

Daftar lengkap file disediakan terpisah agar source, test, template deployment
dan dokumentasi dapat diperiksa tanpa menyembunyikan perubahan fixture pengujian.
Fixture revocation administrator diperbarui karena otorisasi kini memegang row
lock: pencabutan yang datang sesudah otorisasi menunggu transaksi import selesai,
kemudian memblokir operasi berikutnya. Pengujian tidak lagi mencoba menulis baris
terkunci secara sinkron dari koneksi kedua (yang sebelumnya mengakibatkan timeout).

## Skema dan kompatibilitas

Migrasi baru berada pada `migrations/reliability.py`, didaftarkan sebagai versi 4.
Migrasi lama tidak ditulis ulang. Runner menyimpan snapshot privat sebelum DDL;
DDL MySQL tidak transaksional, sehingga kolom/index diperiksa sebelum ditambah.

| Objek | Tambahan |
|---|---|
| users | totp_last_counter BIGINT NULL |
| arsip_siup | row_version BIGINT UNSIGNED default 0; duplicate_review MEDIUMTEXT |
| archive_sessions | batch_dispatch_user_id INT NULL, foreign key ke users |
| form_submission_jobs | dispatch_sequence BIGINT UNSIGNED AUTO_INCREMENT UNIQUE; UUID existing tetap ID |
| processing_requests | record_id PK/FK, user_id FK, status, preprocessing, options_json, source_fingerprint, requested_at, scheduled_at, job_id FK, failure_reason |
| Index arsip | user_id/created_at/id; nomor_boks/status/nomor_berkas; file_sha256 |

Draft dan intent otomatis commit bersama. Antrean aktif tetap mempunyai unique
constraint per record. Scheduler singleton menyerialkan promotion/claim singkat,
memilih urutan per petugas, dan membatasi running/per-user/global. Inference
berjalan tanpa transaksi database terbuka. Intent tidak dipromosikan selama
review pemulihan backup belum selesai. Koreksi manusia membatalkan intent yang
belum berjalan; lease/fingerprint memagari worker yang sudah berjalan.

Record hasil migrasi yang masih row_version=0 mempertahankan fingerprint versi
lama agar job yang sudah mengantre tidak otomatis menjadi STALE hanya karena
upgrade. Setelah perubahan pertama, versi nonzero ikut dihitung; edit dan edit
kembali pada detik yang sama tetap membatalkan hasil inference yang terlambat.
Launcher dan UI sama-sama memeriksa schema_migrations versi 4 sebelum bekerja.

`save_corrections` dan `verify_record` menerima `expected_version`; seluruh
panggilan UI memakainya. Parameter opsional dipertahankan untuk kode internal
legacy yang menjalankan transaksi terkunci. Tidak ada endpoint publik yang
menerima pembaruan tanpa versi. Audit koreksi menyimpan before/after dalam tabel
lokal privat; bukan pada application log.

## Pembacaan dan kontrak Gemma

Hanya `RapidOCR → teks → gemma4:e4b` aktif. Produksi menolak OCR_ENGINE selain
rapidocr. Helper penelitian lama tetap terisolasi dan bukan pilihan antarmuka.
Original disimpan utuh; EXIF diperbaiki pada citra kerja. Mode normal memilih
penyesuaian ringan berdasarkan sampel luminansi/kontras/warna; crop/deskew/rotasi
manual tetap opsional. Belum ada klaim peningkatan akurasi preprocessing tanpa
benchmark berizin yang sebanding.

Batas saat ini: 25 MiB per file, 100 MiB per hardfile, maksimum 100 halaman,
40 juta pixel citra input, maksimum 16 juta pixel raster PDF per halaman,
200 ribu karakter OCR per hardfile. Kelebihan batas gagal secara eksplisit dan
menawarkan input manual; tidak diam-diam mengabaikan halaman. CPU/GPU/RAM nyata
tetap menentukan kapasitas. Metadata mencatat durasi preprocessing/OCR/inference,
jumlah halaman, metode per halaman dan extraction_quality terpisah dari jobstatus.

Schema structured output tetap:

```json
{"type":"object","properties":{"nama_perusahaan":{"type":["string","null"]},"alamat":{"type":["string","null"]}},"required":["nama_perusahaan","alamat"],"additionalProperties":false}
```

Prompt lengkap ada di `modules/ai_prompt.py`. Alamat mencakup seluruh komponen
terbaca dan baris lanjutan dari perusahaan yang sama; tidak menambah wilayah
berdasarkan pengetahuan model. Kandidat bertentangan ditandai untuk petugas.
Tidak ada geographical enrichment otomatis atau tool execution oleh model.

## Pengujian, metrik dan batas klaim

Hasil final aktual dicatat pada `improvement-validation.json` dan laporan terminal
pendamping setelah seluruh pengujian selesai. Baseline historis 741 tes/94,53%
tetap tersedia; tidak diganti label menjadi hasil versi terbaru.

Hasil aktual final: **921 tes + 28 subtes lulus**, **0 gagal, 0 skip**, 118,15 detik.
Statement **6.615/7.062 = 93,67%**; branch **2.038/2.334 = 87,32%**. Pemeriksaan
tambahan sesudah perbaikan urutan attempt: 28 tes SQL/UI lulus dalam 5,14 detik;
41 tes browser lokal/backup/workflow/form lulus dalam 17,89 detik. Ruff, compileall,
pip check dan git diff check lulus. Audit 69 paket terpasang yang tepat cocok lock
produksi: 0 kerentanan dikenal, 0 paket dilewati; ini bukan audit seluruh paket OS.

Sepuluh skenario antrean terisolasi (1/5/10/20/30 petugas × burst/continuous,
tiga pekerjaan per petugas, satu worker, inferensi **simulasi 0,01 detik**) selesai
**396/396**, 0 failed, 0 unfinished. Skenario 30 petugas memiliki 90 dokumen sintetis
berbeda, masing-masing satu halaman, bukan variasi dokumen lapangan. Waktu burst
30 petugas 3,86 detik dan continuous 3,80 detik mengukur harness SQL sintetis, bukan
waktu ekstraksi AI. Laporan mentah memuat p50/p95/p99 dan resource yang diukur.
Tidak dilakukan benchmark Gemma aktual baru atau pengiriman Form produksi.

Artefak: [hasil otomatis](improvement-validation.json),
[terminal suite](validation-improvement.txt), [load queue](validation-load-queue.json),
[daftar file yang berubah](improvement-files.txt). UAT dan akurasi/efisiensi petugas
tetap belum diuji; tidak boleh diturunkan dari hasil software tests ini.

```bash
# Hanya database disposable yang sudah dimigrasi pada port 13306.
# Isi kredensial test secara lokal; jangan gunakan .env operasional.
ARSIP_MYSQL_TEST=1 ARSIP_BACKUP_TEST=1 \
python -m scripts.verify_quality --output-dir .local/validation tests -q
python -m ruff check app.py benchmarks config migrations modules scripts views tests
python -m compileall -q app.py benchmarks config migrations modules scripts views
```

Runner quality memakai seluruh scope existing dan threshold statement dari
pyproject (minimal 90%). Branch dikumpulkan dan dilaporkan dengan numerator dan
denominator sendiri. Persentase gabungan statement+branch bukan persentase
statement; tidak ada test yang dihapus atau source scope yang dikurangi.
Fixture lama yang sengaja tidak memiliki Form/storage asli menggunakan validator
terinjeksi secara eksplisit; regression boundary baru tetap menguji validator asli.

Evaluasi v2 tidak membuang failure. Availability memakai seluruh pekerjaan;
conditional accuracy memakai field scorable pada pekerjaan tersedia; overall
accuracy memakai seluruh field scorable termasuk pekerjaan gagal. Referensi kosong
UNSCORABLE tidak menjadi match. Hallucination/correction hanya dihitung dari
anotasi manusia. Komponen alamat merupakan ketercakupan teks anotasi, bukan
pembuktian relasi wilayah administratif. Baca `benchmarks/README.md`.

`benchmarks/efficiency.py` mengumpulkan event capture/upload/preprocessing/OCR/
queue/inference/verification/correction/submission/manual entry. Waktu kerja
petugas dihitung dari gabungan interval per petugas, terpisah dari wall time.
Tahap yang tidak diukur tetap null. Pasangan manual/assisted harus sebanding dalam
jumlah dan kesulitan. Efisiensi dihitung dari waktu aktual, bukan asumsi durasi AI.

## Deployment terencana dan rollback

1. Review diff, hasil test dan ruang disk. Server aktual Kali 4 vCPU/16 GiB berbeda
   dari target Ubuntu 32 GB; jangan menyalin klaim kapasitas antarhost.
2. Setelah memperoleh izin operator, jadwalkan maintenance, hentikan UI dan kedua
   worker, cabut sesi, buat dan verifikasi backup database serta original pada
   tujuan terpisah. Jangan menghapus boks historis untuk menyediakan ruang.
3. Simpan checkout/release lama. Gunakan Python 3.12 dan dependency produksi yang
   dikunci pada `config/deployment/requirements.lock`; GnuPG adalah dependensi OS
   opsional untuk backup terenkripsi. Tidak ada dependency Python baru diperlukan.
4. Jalankan `python -m migrations.migrate` dengan akun migrator terpisah. Verifikasi
   versi 4, jumlah record existing, leading zero, nomor dan orphan. Aplikasi baru
   memerlukan versi 4 dan tidak menjalankan DDL saat rerun Streamlit.
5. Jalankan worker/UI dengan akun database runtime terbatas. Pastikan manifest,
   antrean, mapping cache lokal, model RapidOCR dan Ollama tersedia. Satu worker
   inferensi tetap awal aman untuk CPU; naikkan hanya sesudah pengukuran.
6. Smoke test pada sesi/dokumen test terotorisasi, tanpa respons ke Form produksi.
   Periksa upload otomatis, koreksi versi, restart worker, recap dan akses per role.
7. Rollback kode: hentikan seluruh penulis dan periksa antrean baru terlebih dahulu.
   Release lama tidak mengenali processing_requests; upload baru yang WAITING harus
   dipertahankan dan direkonsiliasi, bukan dibuang. Jangan drop kolom/constraint baru.
   Pemulihan penuh hanya ke database/storage kosong dari backup terverifikasi,
   dengan login dicabut dan review submission wajib sebelum pengiriman.

Panduan operasional backup rinci: [BACKUP_RECOVERY.md](BACKUP_RECOVERY.md).
Pemasangan template service/timer atau perubahan `.env` operasional memerlukan
otorisasi terpisah dan **belum dilakukan** pada pekerjaan sumber ini.
