# Audit dan hasil pengembangan — 9 Desember 2026

## Catatan versi terbaru

[Audit dan implementasi 20 Desember 2026](RELIABILITY_2026.md) serta
[rencana prioritas](COMPREHENSIVE_IMPROVEMENT_PLAN.md) menjadi rujukan perubahan
sumber terbaru. Bagian bertanggal sebelumnya di bawah tetap catatan historis,
termasuk hasil benchmark, kondisi repository dan batas verifikasinya pada waktu itu.

Catatan fase 1–6 berikut adalah riwayat implementasi awal. Instalasi model, pengujian dataset, antrean 30 petugas dan pengiriman otomatis ditambahkan pada pembaruan di bagian akhir serta [laporan evaluasi aktual](TRAINING_EVALUATION.md).

## Hasil audit awal dan prioritas

Repository awal berisi aplikasi Streamlit monolitik 3.082 baris, stylesheet 1.368 baris, modul autentikasi/CRUD MySQL/OCR/storage/Excel/PDF/backup, tanpa test suite. Folder dataset lokal tidak dipakai sebagai data penelitian atau dikirim keluar. Workspace ini tidak mempunyai metadata `.git`, sehingga tidak dibuat commit atau klaim pemeriksaan git diff.

Temuan utama:

1. Penomoran memakai maksimum record lokal dan Excel; draft belum dibedakan dari pengiriman Google Form.
2. Metadata boks hanya berada di session_state. Jumlah sekitar 70 diperlakukan sebagai acuan pergantian boks.
3. Extractor menggunakan model lama, mengekstrak tahun, memotong OCR 3.000 karakter, memperbaiki JSON longgar, dan fallback dapat mengambil kop pemerintah.
4. Autentikasi menanam akun bawaan, membuka pendaftaran publik, dan hanya memvalidasi cookie saat pemulihan awal.
5. Alur PDF dapat mengabaikan halaman, original bisa berubah saat rotasi, dan banyak gambar belum dikelompokkan sebagai satu hardfile.
6. Ekspor mempunyai batas query, belum melindungi formula spreadsheet. Backup lama tidak cukup untuk pemulihan sesi boks dan kredensial.

Urutan implementasi: kontrak AI dan keamanan → transaksi sesi/nomor → state Google Form → workspace petugas → preprocessing/vision/evaluasi → verifikasi dan dokumentasi. Streamlit, MySQL, PyMySQL, OCR lokal, filesystem dan fungsi reporting dipertahankan.

## Fase 1 — fondasi AI dan autentikasi

**File:** `config/settings.py`, `modules/ai_client.py`, `modules/ai_prompt.py`, `modules/extractor.py`, `modules/auth_manager.py`, `.env.example`, `.streamlit/config.toml`, requirements dan tests terkait.

**Implementasi:** model tepat `gemma4:e4b`, endpoint loopback tanpa proxy/redirect/cloud; schema JSON dua field; system prompt yang diminta; penolakan ekstra field/tipe/Markdown/duplikasi key; timeout/retry/health model/digest/version. Kolom database `uraian_informasi` tetap digunakan. Tahun tidak berasal dari AI. Login lokal mempertahankan PBKDF2/TOTP, menambahkan limiter persisten, mandatory password change, revocation, akun nonaktif, pendaftaran admin dan bootstrap eksplisit. Readiness autentikasi hanya SELECT, tanpa DDL saat login. Telemetri Streamlit dimatikan; CORS/XSRF tetap aktif.

**Alasan:** memisahkan informasi yang dibaca AI dari metadata deterministik dan menghapus credential bawaan.

**Pengujian aktual:** kontrak dan kegagalan AI memakai respons sintetis; autentikasi unit dan 10 integrasi MariaDB nyata lulus dalam suite final. Tidak ada inferensi Gemma nyata yang diklaim.

**Sisa/prioritas:** pasang weights/runtime Gemma dan OCR di hardware deployment; ukur kompatibilitas, RAM/VRAM dan durasi aktual.

## Fase 2 — Smart Archive Session

**File:** `modules/archive_session_manager.py`, `modules/archive_numbering.py`, `modules/submission_manager.py`, `modules/db_schema.py`, `modules/db_manager.py`, `migrations/migrate.py`, tests workflow/MySQL.

**Implementasi:** ACTIVE/PAUSED/COMPLETED persisten, metadata default, identitas petugas snapshot, UUID draft, antrean, year inheritance, satu penanggung jawab per boks dan satu sesi hidup per petugas. READ COMMITTED, session row lock, unique constraints, audit dalam transaksi dan confirmation idempotent. Nomor hanya bertambah pada `SUBMISSION_CONFIRMED`. Boks lama wajib rekonsiliasi eksplisit. Migrasi membuat snapshot privat lengkap sebelum DDL, menolak konflik nomor lama dan tidak menghapus record.

**Alasan:** refresh/restart tidak menghilangkan status dan double-click tidak mengalokasikan nomor ganda. READ COMMITTED ditambahkan setelah pengujian nyata menemukan konflik snapshot MariaDB.

**Pengujian aktual:** skenario 75 hardfile, tahun berbeda berkas 25, gagal berkas 40, pemulihan instance saat berkas 50, completion dan boks berikutnya lulus; 2/60/80/81 hardfile diuji. Pada MariaDB, enam confirmation bersamaan menghasilkan satu nomor/satu audit; lima create UUID bersamaan menghasilkan satu row. Konflik pemilik/antrean dan rekonsiliasi data lama diuji.

**Sisa/prioritas:** migrasi database instansi belum dijalankan. DBA perlu memeriksa duplikat dan SOP nomor awal. MySQL 8 target perlu uji deployment tersendiri; integrasi di sini memakai MariaDB 11.8.9.

## Fase 3 — integrasi Google Form

**File:** `modules/google_form_handler.py`, `modules/submission_manager.py`, `config/google_form.json`, `migrations/verify_google_form.py`, tests Google Form.

**Implementasi:** delapan identifier diperiksa dari HTML form asli dengan GET baca-saja; 40 pilihan Petugas disimpan dalam cache lokal privat yang diabaikan Git. Prefill URL, validasi wajib, salin data, state terpisah, retry/reconciliation dan konfirmasi manual `OFFICER_CONFIRMED`. Tidak ada endpoint automated submission. Record opened tidak berarti terkirim. Mapping berubah memblokir draft sampai diperbarui dan diverifikasi ulang. Pengalihan petugas diblokir saat ada reservasi belum terselesaikan; draft tanpa reservasi dialihkan dan harus diverifikasi ulang. Snapshot confirmed tidak berubah.

**Alasan:** petugas tidak menyalin delapan field, sementara sistem jujur tentang batas bukti pengiriman.

**Pengujian aktual:** identifier/encoding/delapan field, missing mapping/entry, tahun/kondisi/jumlah salah, format boks, idempotency dan status uncertainty lulus. Verifikasi ulang form mempunyai test perubahan identifier dan privasi cache. Tidak ada data arsip atau respons dikirim ke form produksi dalam pengujian.

**Sisa/prioritas:** prefill visual dan submission remote harus diuji pada test form berizin. Form asli sekarang mensyaratkan boks numerik; prefix lokal tetap disimpan, tetapi final form diblokir sampai format disepakati dengan pemilik form.

## Fase 4 — workspace petugas

**File:** `app.py`, `views/login.py`, `views/dashboard.py`, `views/scanner.py`, `views/sessions.py`, `views/history.py`, `views/settings.py`, `views/services.py`, `views/common.py`, `assets/styles.css`.

**Implementasi:** app tipis dengan empat navigasi utama; split view original/verifikasi; halaman/rotasi/fullscreen; pengelompokan multipage dan batch; antrean persisten/reorder; autosave koreksi; AI hanya berjalan dari aksi eksplisit. Default tahun dan boks tidak diinput per hardfile. Tombol konfirmasi memakai checkbox yang benar-benar memicu rerun. Widget dokumen terpisah; next-document membersihkan state dan tidak memodifikasi widget antrean yang sedang aktif. Rekonsiliasi, refresh mapping, discard tercatat, dan pemulihan lokasi file tersedia. Administrator dapat memperbaiki lokasi original sesudah handover tanpa mengubah identitas historis. Peminjaman dan PDF berada di menu sekunder admin. CSS tidak memuat font/CDN eksternal.

**Pengujian aktual:** AppTest + MySQL menjalankan login, koreksi persisten, verifikasi, prepare/open/confirm dan next; nomor tetap 1 sampai confirm, lalu 2 tanpa bertambah saat rerun. Halaman admin termasuk penugasan akun nonaktif, riwayat, laporan, start/default/pause/resume/completion serta grouping tiga gambar menjadi dua hardfile diuji.

**Sisa/prioritas:** AppTest bukan browser/perangkat nyata. Kamera, usability petugas, rendering desktop/mobile dan akses melalui LAN masih perlu UAT. Refresh browser meminta login ulang; sesi boks tersimpan di database dan dapat dilanjutkan. Antrean diproses satu hardfile setiap aksi, tanpa paralel inference agresif.

## Fase 5 — dokumen, storage dan evaluasi

**File:** `modules/preprocessor.py`, `modules/ocr_engine.py`, `modules/storage_manager.py`, `modules/excel_handler.py`, `benchmarks/evaluate.py`, `benchmarks/README.md` dan tests.

**Implementasi:** validasi format sebenarnya/ukuran/dimensi/PDF, EXIF, semua halaman atau pemilihan eksplisit, batas render RAM, mode preprocessing sesuai kondisi, warning blur/exposure/resolusi. RapidOCR reusable untuk production dan PaddleOCR sebagai backend riset eksplisit; unduhan weights dinonaktifkan secara default. OCR di-chunk tanpa pemotongan diam-diam. Vision saat OCR kosong/tidak lengkap; perbedaan kandidat ditampilkan. Regex hanya memakai label perusahaan/alamat yang eksplisit. Original immutable, SHA-256, draft UUID, relokasi final idempotent dan recovery. Excel sembilan kolom, status pending eksplisit, formula escaping, atomic save, query ekspor tanpa fixed limit.

Benchmark CLI membandingkan empat pendekatan berdasarkan manifest berizin dan ground truth; mencatat exact/normalized match, similarity, CER/WER, completion/failure, waktu, model/runtime/config, process CPU dan peak RSS. Backend OCR aktual tidak dilabeli sebagai backend lain. Hallucination/human correction memerlukan label manusia, dan nilai tanpa pengukuran dibiarkan null. Efisiensi hanya dihitung dari waktu manual/assisted aktual.

**Pengujian aktual:** PDF dua halaman, format palsu, file rusak, original/hash/path traversal/idempotency, formula injection, leading zero dan ekspor 501 record lulus. Model/OCR berat tidak diunduh untuk pengujian; mock menguji kegagalan/runtime contract.

**Sisa/prioritas:** belum ada dataset 50–100 hardfile berizin, anotasi manual, hasil akurasi, GPU benchmark, atau pengukuran waktu petugas. Tidak ada angka penelitian yang dibuat-buat. Perspective correction otomatis tidak diterapkan karena reliabilitasnya belum dibuktikan; gunakan crop/rotasi/deskew yang tersedia.

## Fase 6 — keamanan, recovery dan dokumentasi

**File:** `modules/backup_manager.py`, `migrations/backup.py`, `.gitignore`, seluruh tests, README, panduan instalasi/petugas/UAT dan laporan ini.

**Implementasi:** backup lengkap memerlukan aplikasi dihentikan, maintenance dan nol sesi login aktif. ZIP privat mempunyai checksum dan restore hanya ke database ter-migrasi kosong/file yang belum ada. Users/sesi boks/arsip/peminjaman/audit/original dipulihkan; token login tidak dipulihkan. Path original disesuaikan dengan root restore. Penghapusan arsip lama dinonaktifkan; jalur insert lama tidak dapat melewati konfirmasi. Admin edit legacy terpisah dari record sesi terkunci. Secret, dataset, original, hasil benchmark dan cache pilihan Petugas diabaikan Git.

**Pengujian aktual:** round-trip database + file mencakup satu confirmed dan satu draft pending, nomor berikutnya, relokasi final, snapshot pra-migrasi, pemetaan folder restore dan penolakan restore ulang. Peminjaman/pengembalian, paginasi PDF dan impor legacy berstatus belum direkonsiliasi diuji. Ruff dan kompilasi Python diperiksa.

**Sisa/prioritas:** uji restore backup instansi dan izin filesystem pada deployment nyata; gunakan media backup terenkripsi karena ZIP aplikasi tidak mengenkripsi isinya. Tidak ada migrasi/restore database produksi pada sesi ini.

## Bukti pengujian gabungan

Pengujian memakai data sintetis; tidak menggunakan dokumen penelitian nyata atau mengirim respons Google Form. Hasil terminal aktual disimpan di [validation-results-initial.txt](validation-results-initial.txt). Environment verifikasi awal: Linux, Python **3.13.12**, Streamlit **1.68.0**, MariaDB **11.8.9** lokal pada port terpisah. Target aplikasi tetap Python 3.12; instalasi dependency AI dan UAT Python 3.12 belum dibuktikan di sini.

Suite awal memakai RED berupa missing-module/behavior failures; implementasi kemudian diuji GREEN. Di antaranya pengujian tambahan berhasil menemukan dan memperbaiki login state yang terhapus saat submit, checkbox konfirmasi yang selalu disabled, perubahan selected widget setelah render, selectbox admin bertipe bool, dan penghitungan draft dibatalkan.

Perintah reproduksi setelah environment test disiapkan:

```bash
python -m pip install -r requirements-dev.txt
python -m pytest tests -q
python -m ruff check app.py modules config migrations views benchmarks tests
```

Default suite melewati integrasi SQL secara eksplisit jika flag belum diberikan. Untuk suite nyata, sediakan database disposable `arsip_test`, akun `arsip_test`, loopback port `13306`, lalu migrasikan. Backup integration memakai **dua database disposable tambahan** `arsip_backup_test` dan `arsip_restore_test`; test ini membersihkan isi database khusus tersebut. Jangan mengarahkan suite ke database operasional.

```bash
# MYSQL_PASSWORD diisi operator melalui environment privat.
ARSIP_MYSQL_TEST=1 ARSIP_BACKUP_TEST=1 \
MYSQL_HOST=127.0.0.1 MYSQL_PORT=13306 MYSQL_USER=arsip_test MYSQL_DATABASE=arsip_test \
python -m pytest tests --cov=app --cov=benchmarks --cov=modules --cov=views --cov=config --cov=migrations --cov-report=term --cov-fail-under=80 -q
```

**Hasil run awal: 202 pengujian lulus, 23 subtest lulus, tidak ada test yang dilewati pada run integrasi penuh; statement coverage 82,93% dan gate minimum 80% lulus. Durasi run 27,59 detik. Ruff dan kompilasi Python lulus.** Coverage adalah statement coverage pada lokasi yang disebut pada command; bukan bukti akurasi AI, kualitas mobile, atau penerimaan Google Form. Unit AI memakai mock; MySQL, storage/PDF/Excel dan alur AppTest SQL benar-benar dijalankan. [UAT](UAT.md) mencantumkan pekerjaan lapangan yang masih tertunda.


## Pembaruan — runtime lokal, RapidOCR, 30 petugas dan pengiriman otomatis

### Fondasi AI dan OCR produksi

**File:** `modules/ocr_engine.py`, `modules/ai_client.py`, `modules/extractor.py`, `modules/processing_worker.py`, `config/settings.py`, `requirements.txt`, `.env.example`, `benchmarks/requirements-paddle.txt`, `requirements-runtime-linux.lock`, `deploy/ollama.service`, tests OCR/AI/runtime terkait.

**Implementasi/alasan:** Ollama 0.40.21 dan Gemma 4 E4B Q4_K_M dipasang serta didaftarkan sebagai service lokal persisten, cloud nonaktif. RapidOCR 3.10.1 dan dua model ONNX lokal menjadi jalur production CPU. Backend OCR lama kedua beserta dependensi, fungsi, konfigurasi dan test kontrak lamanya dihapus. Paddle tetap baseline riset yang harus dipilih/dipasang secara eksplisit. Tidak ada loading backend tambahan ketika Rapid gagal. OCR kosong langsung menuju vision/manual dalam mode hybrid. Pemilihan seluruh blok label perusahaan/alamat mengurangi input tanpa cutoff karakter sembarang; inference tidak berulang pada perubahan metadata. Health check tidak lagi menunggu lock inference.

**Tes/hasil aktual:** tiga test RED membuktikan fallback lama, probe backend tambahan dan header OCR kosong; sesudah perbaikan 41 tes fokus lulus. Penambahan metadata benchmark melalui RED import-missing kemudian 17 tes smoke lulus. Uji sintetis Rapid menghasilkan teks tanpa mengimpor Paddle/PyTorch. Enam gambar arsip diuji lokal; 18 pengukuran Rapid (regex/OCR/hybrid) dan run vision/Paddle terpisah dicatat privat. OCR Rapid rata-rata 1,83 detik; OCR + Gemma sekitar 11,60 detik pada development. Model availability/digest terverifikasi dari akun OS aplikasi.

**Sisa/prioritas berikutnya:** referensi visual masih provisional; belum ada anotasi manusia independen atau test set penelitian. Vision kosong pada empat dari enam gambar. Ukur server Ubuntu 32 GB/CPU sebenarnya. [Evaluasi aktual](TRAINING_EVALUATION.md) memuat denominator, exact match, cache bias dan batas hasil.

### Antrean dan batas resource 30 petugas

**File:** `modules/processing_queue.py`, `modules/processing_worker.py`, `migrations/processing.py`, `views/scanner.py`, `views/services.py`, `benchmarks/load_test.py`, tests processing/preview, `docs/CONCURRENCY.md`.

**Implementasi/alasan:** antrean MySQL persisten dengan batas global/per akun, fairness, satu pekerjaan aktif per draft, lease/heartbeat, fingerprint untuk menolak hasil stale dan transaksi pendek. OCR/Gemma berjalan pada worker terpisah; UI hanya enqueue/poll. Preview memuat satu halaman berukuran terbatas, bukan semua halaman decoded per browser. Original tetap utuh untuk worker dan storage. Default satu worker/two threads mencegah oversubscription; tidak menjanjikan 30 inferensi paralel.

**Tes/hasil aktual:** SQL nyata menguji idempotency, fairness, capacity, expired lease, koreksi manusia, user reassignment dan stale results. Tiga run load terpisah: simulasi overhead 30/30 selesai 2,378 detik; Paddle + Gemma nyata 30/30 selesai 645,13 detik; Rapid + Gemma nyata 30/30 selesai 338,56 detik. Run Rapid enqueue p95 0,126 detik, wait p95 315,19 detik, maksimum satu pekerjaan RUNNING. Tidak ada submission Google Form.

**Sisa/prioritas berikutnya:** seluruh job real-load mengulang dokumen sama, sehingga cache/order mempengaruhi waktu. Ini bukan uji 30 browser atau dokumen berbeda. CPU tetap menjadi batas throughput; ukur arrival rate, RAM dan antrean pada server produksi sebelum menaikkan worker. [Rincian dan reproduksi](CONCURRENCY.md).

### Pengiriman otomatis sesudah verifikasi

**File:** `modules/browser_submission.py`, `modules/form_dispatch.py`, `modules/form_worker.py`, `modules/automatic_submission.py`, `modules/submission_manager.py`, `modules/archive_session_manager.py`, `migrations/dispatch.py`, `integrations/google_forms/`, views scanner/history/common, tests browser/dispatch/automatic/UI, `scripts/run_local.py`.

**Implementasi/alasan:** pengguna memberi otorisasi fitur auto-submit tetapi tidak memiliki akses editor/pemilik. Browser biasa mengisi prefill, memeriksa delapan nilai yang sudah diverifikasi lalu menekan Kirim; tidak ada direct POST ke endpoint tidak terdokumentasi atau bypass login/CAPTCHA. Nama perusahaan mengisi JENIS ARSIP / URAIAN INFORMASI. Antrean submission terpisah menyimpan UUID/hash/status sebelum network. Bukti penerimaan dipersist sebelum transaksi final nomor; crash tidak mengirim ulang. Browser sukses dicatat `BROWSER_CONFIRMED`, ID respons tetap null. Jalur Apps Script dengan receipt bertanda tangan tersedia opsional dan tetap nonaktif tanpa akses owner. Ketidakpastian memerlukan rekonsiliasi; nomor tetap ditahan. Worker dibatasi satu browser.

**Tes/hasil aktual:** Chromium nyata pada fixture HTTP lokal menguji semua nilai, sukses, gagal sebelum klik, timeout sesudah klik, login/CAPTCHA dan tujuan berubah. Prefill delapan field form tujuan diperiksa baca-saja; tombol Kirim produksi tidak ditekan. SQL menguji receipt valid/mismatch, idempotency, restart sebelum finalisasi, akun/mapping berubah, poisoned queue head, ambiguity dan rekonsiliasi. AppTest+SQL menguji kedua jalur manual/otomatis; verifikasi hanya enqueue, nomor tetap 1 sebelum worker, berubah menjadi 2 tepat sekali setelah receipt simulasi.

**Sisa/prioritas berikutnya:** belum ada submission end-to-end ke test form Google yang disetujui atau production form. Browser bergantung struktur/pesan konfirmasi Google; perubahan form/login/CAPTCHA gagal tertutup. Tanpa owner/API tidak ada response lookup untuk status tidak pasti. Lakukan UAT terkontrol pada form berizin. [Panduan browser](BROWSER_SUBMISSION.md).

### Recovery, dokumentasi dan verifikasi akhir pembaruan

**File:** `modules/backup_manager.py`, `migrations/migrate.py`, tests backup, README, panduan instalasi/petugas/UAT, laporan evaluasi/concurrency dan hasil validasi.

**Implementasi/alasan:** migration versi 2 menambah outbox tanpa menghapus data. Backup version 3 mencakup antrean AI/submission; restore mengabaikan generated columns, memulihkan AI RUNNING sebagai QUEUED dan pengiriman RUNNING sebagai UNCERTAIN, tanpa replay eksternal. Credentials produksi tidak dibuat/ditebak. File runtime privat dimiliki akun OS aplikasi dan direktori storage/evaluasi dibatasi. Launcher menggunakan environment yang sama untuk UI dan kedua worker; berhenti dengan pesan setup yang aman jika database belum dikonfigurasi.

**Tes/hasil aktual:** Python **3.12.16**, Streamlit **1.68.0**, MariaDB **11.8.9** loopback port 13306. Run penuh terbaru **288 tes lulus + 23 subtes lulus**, tanpa skip/failure, **46.05 detik**, statement coverage **82.63%** (minimum 80% lulus). [Output terminal asli](validation-results.txt). Ruff, compileall dan pip check lulus. `pip-audit` terhadap 114 paket terpasang: nol kerentanan dikenal, nol paket dilewati; [output audit](dependency-audit-results.json). Audit dependency bukan bukti tidak adanya kerentanan kode. Review sumber manual memeriksa batas otorisasi, preservasi receipt, redaksi log, jalur fallback, lock dan permission storage. Workspace tidak mempunyai `.git`, sehingga tidak dibuat commit atau klaim pemeriksaan git diff.

**Sisa/prioritas berikutnya:** kredensial/akses database instansi belum tersedia; tidak ada migrasi database produksi. Pengujian restore dan MySQL 8 produksi, Ubuntu 32 GB, beban 30 petugas dengan hardfile berbeda, UAT petugas/mobile dan benchmark penelitian independen tetap diperlukan. Dokumen dan hasil ekstraksi tidak dikirim ke layanan AI eksternal atau Google Form selama pengujian. Semua laporan membedakan implementasi lokal yang teruji dari penerimaan deployment yang belum dilakukan.


## Pembaruan — paket 40 akun Petugas dan guidebook Ubuntu

Daftar form diverifikasi ulang pada 10 Desember 2026. Sesuai pilihan pengguna, 40 akun beserta password sementara disiapkan sebagai paket privat untuk import pada deployment, tanpa memasukkan akun nyata ke database uji/produksi. Source provisioning, pengujian, RBAC, transaksi, preservasi password, field mapping dan batas hasil didokumentasikan di [laporan validasi paket](provisioning-validation.md). Guidebook produksi 19 bab berada di [PRODUCTION_UBUNTU.md](PRODUCTION_UBUNTU.md).

Full suite terbaru 310 tes dan 23 subtes lulus dengan coverage 82,19% termasuk scripts; laporan run 288 sebelumnya dipertahankan sebagai riwayat. [Output terbaru](validation-provisioning-results.txt). Tahap berikutnya adalah transfer paket privat, konfigurasi/migrasi database target, impor oleh admin aktif, penyaluran password per orang dan UAT pada Ubuntu 32 GB. Tidak ada deployment atau respons Google Form produksi yang diklaim sudah dilakukan.


## Pembaruan — validasi per hardfile dan pengiriman batch boks

Alur terbaru sudah diimplementasikan: validasi lokal langsung menyiapkan hardfile berikutnya; pengiriman hanya setelah seluruh data boks difinalisasi. Default pemrosesan menjadi Direct Gemma Vision. Penomoran resmi dilakukan atomik setelah semua submission boks terkonfirmasi, kemudian folder/Excel disiapkan dan sesi dapat ditutup. Snapshot dan migrasi skema 3 mempertahankan data/sesi lama. [Detail perubahan, file, alasan, pengujian dan batas](BOX_BATCH_WORKFLOW.md).

Run aktual: **374 tes + 23 subtes lulus**, coverage **82.14%**, 67.83 detik, tanpa skip/failure. [Output terminal](validation-box-batch-results.txt). Tidak ada pengiriman Google Form produksi atau migrasi database instansi yang dilakukan. Prioritas berikutnya adalah migrasi target secara berizin, UAT dan benchmark mode Vision pada Ubuntu 32 GB/CPU sebenarnya.
