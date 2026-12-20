# Instalasi dan pemulihan Arsip Vision

Alur baru memakai upload/pembacaan otomatis, validasi per hardfile dan pengiriman batch per boks, dengan skema database **versi 4**. Pembacaan selalu menggunakan RapidOCR, lalu teks OCR diproses Gemma lokal. Ikuti [revisi sumber dan prosedur upgrade/rollback](RELIABILITY_2026.md), [alur batch boks](BOX_BATCH_WORKFLOW.md) dan [guide produksi Ubuntu](PRODUCTION_UBUNTU.md); pengukuran sebelumnya tetap riwayat pengujian.

## Persiapan

Gunakan Python **3.12**, MySQL yang mendukung InnoDB, generated columns dan row locking, serta Ollama lokal. Pengujian development terbaru memakai Python 3.12.16, RapidOCR 3.10.1 dan Ollama 0.40.21. Kompatibilitas Ubuntu dan hardware produksi tetap perlu diperiksa. Jangan menyimpulkan kebutuhan RAM/GPU hanya dari ukuran model.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Di Windows gunakan `.venv\Scripts\Activate.ps1`. Jalankan perintah dari direktori project. `.env` dibaca aplikasi; jangan commit kredensial, dokumen, hasil benchmark privat, atau backup. Batasi akses folder aplikasi, `.local/`, dan `storage_arsip/` kepada operator yang berwenang.

## Database dan migrasi

Hentikan aplikasi sebelum migrasi. Database existing tetap menjadi sumber data utama; jangan membuat salinan aplikasi baru atau mengosongkan tabel lama.

DBA menyiapkan database `arsip_vision` dengan `utf8mb4`, akun migrasi khusus, serta akun runtime dengan password unik. Gunakan fasilitas provisioning aman DBA untuk membuat kredensial; jangan memakai akun `root` atau password contoh. Sesuaikan host akun dengan koneksi yang benar, misalnya `127.0.0.1` pada `.env`.

Hak runtime dasar adalah `SELECT`, `INSERT`, `UPDATE`, dan `DELETE` pada database aplikasi. Akun migrasi sementara memerlukan hak membaca data dan schema serta `CREATE`, `ALTER`, `INDEX`, dan `REFERENCES` untuk membuat atau menambah struktur. Jangan memberikan hak global administrasi server kepada akun aplikasi. Tinjau hak sebenarnya pada versi MySQL yang dipakai sebelum deployment.

Isi variabel berikut dalam `.env`:

```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=arsip_vision
MYSQL_USER=arsip_app
MYSQL_PASSWORD=
```

Nilai password kosong di atas adalah tempat pengisian, bukan konfigurasi produksi. Jalankan migrasi dengan kredensial migrasi melalui environment operator, lalu kembali gunakan kredensial runtime:

```bash
python -m migrations.migrate --backup-dir /lokasi/privat/backup-migrasi
```

Sebelum perubahan schema, alat membuat snapshot JSON privat dari **seluruh tabel existing dan definisi schema**. File berisi kredensial hash/rahasia autentikasi serta data arsip; izin file dibuat `0600`. Jika database belum ada, tidak ada data lama untuk disnapshot.

Migrasi menambah tabel sesi dan kolom ke tabel existing, membolehkan nomor final kosong pada draft, lalu membuat unique constraints. Jika ditemukan nomor boks/berkas lama duplikat, proses menolak melanjutkan. Record tidak dihapus dan nomor tidak diperbaiki diam-diam. Minta DBA/pemilik arsip menentukan rekonsiliasi sesuai SOP. Baris lama diberi status `LEGACY_UNRECONCILED`; jangan menganggapnya sebagai bukti pengiriman Google Form baru.

MySQL DDL melakukan auto-commit. Migrasi bukan satu transaksi atomik untuk semua perubahan schema. Setelah interupsi, periksa snapshot dan schema; perintah dapat dijalankan lagi karena pemeriksaan kolom/index dilakukan sebelum penambahan. Snapshot pra-migrasi berbeda dari backup ZIP operasional; jangan memberikannya kepada perintah restore ZIP.

## Administrator pertama

Pada database tanpa akun, isi sementara environment operator berikut dengan nilai nyata dan password minimal 12 karakter:

```text
ARSIP_BOOTSTRAP_USERNAME
ARSIP_BOOTSTRAP_FULL_NAME
ARSIP_BOOTSTRAP_PASSWORD
```

Kemudian jalankan:

```bash
python -m modules.auth_manager bootstrap-admin
```

Bootstrap ditolak jika akun sudah tersedia. Tidak ada password administrator bawaan. Hapus variabel bootstrap dari environment setelah selesai, login dengan akun tersebut, lalu ganti password sementara. Administrator mendaftarkan petugas, role, dan mapping Petugas Google Form melalui Pengaturan. Akun existing tetap dipertahankan.

## Ollama dan Gemma lokal

Pasang Ollama melalui [panduan resmi](https://docs.ollama.com/quickstart). Saat internet tersedia dan penggunaan model disetujui, unduh model:

```bash
ollama pull gemma4:e4b
ollama list
ollama run gemma4:e4b
```

Periksa bahwa nama yang terpasang tepat `gemma4:e4b`. Layanan harus tersedia di loopback lokal. Aplikasi memeriksa ketersediaan model, bukan hanya port, dan merekam metadata versi/digest bila disediakan runtime. Dokumentasi: [Gemma 4 E4B](https://ollama.com/library/gemma4:e4b), [structured output](https://docs.ollama.com/capabilities/structured-outputs).

Konfigurasi awal `.env`:

```dotenv
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=gemma4:e4b
OLLAMA_TIMEOUT=600
OLLAMA_MAX_RETRIES=0
OLLAMA_TEMPERATURE=0.0
OLLAMA_NUM_CTX=4096
OLLAMA_NUM_PREDICT=512
OLLAMA_KEEP_ALIVE=30m
OLLAMA_OCR_CHUNK_CHARS=10000
```

Hanya endpoint HTTP loopback diterima; varian cloud tidak digunakan. Timeout, context, output, dan keep-alive merupakan nilai awal yang harus dibenchmark. Restart aplikasi setelah mengganti konfigurasi. Pengukuran development dengan Gemma terpasang tersedia di [evaluasi aktual](TRAINING_EVALUATION.md); pengukuran server produksi Ubuntu 32 GB masih diperlukan.

### Service lokal yang dipasang pada workspace ini

`arsip-ollama.service` sudah diaktifkan untuk akun OS aplikasi, path model privat project dan mode cloud nonaktif. Periksa:

```bash
systemctl is-active arsip-ollama.service
ollama list
```

Template berada di `deploy/ollama.service`. Untuk mesin lain, sesuaikan `User`, `Group`, `ExecStart` dan `OLLAMA_MODELS` dengan instalasi sebenarnya; jangan menimpa service Ollama existing. Perubahan environment Ollama diterapkan pada service, sedangkan `.env` aplikasi mengatur client. Keduanya harus menunjuk endpoint/model lokal yang sama. [Panduan environment service Ollama](https://docs.ollama.com/faq).

## RapidOCR untuk Ubuntu 32 GB tanpa GPU

Production memakai RapidOCR + ONNX Runtime CPU. `requirements.txt` tidak memasang Paddle/PyTorch. Dependensi baseline penelitian dapat dipasang secara terisolasi melalui `benchmarks/requirements-paddle.txt`; produksi menolak `OCR_ENGINE=paddle`. Helper riset tidak menjadi pilihan pembacaan aplikasi.

Default runtime `OCR_ALLOW_DOWNLOAD=false` mencegah unduhan model selama pemrosesan arsip. Siapkan model sekali dengan internet pada tahap instalasi menggunakan gambar sintetis:

```bash
OCR_ENGINE=rapidocr OCR_ALLOW_DOWNLOAD=true python -c 'from PIL import Image, ImageDraw; from modules.ocr_engine import run_ocr; im=Image.new("RGB", (1000, 500), "white"); ImageDraw.Draw(im).text((30, 100), "LOCAL OCR INSTALLATION TEST", fill="black", font_size=40); print(run_ocr(im))'
```

Konfigurasi ini memilih deteksi PP-OCRv5 mobile dan pengenalan English/Latin secara eksplisit. RapidOCR versi baru mempunyai default model berbeda; jangan mengandalkan default library. Setelah dua ONNX tersedia, atur path file sebenarnya pada `.env`:

```dotenv
OCR_ENGINE=rapidocr
OCR_ALLOW_DOWNLOAD=false
RAPIDOCR_MODEL_DIR=.local/rapid_models
RAPIDOCR_MODEL_VERSION=PP-OCRv5
RAPIDOCR_MODEL_TYPE=mobile
RAPIDOCR_REC_LANG=en
RAPIDOCR_DET_MODEL_PATH=.local/rapid_models/ch_PP-OCRv5_det_mobile.onnx
RAPIDOCR_REC_MODEL_PATH=.local/rapid_models/en_PP-OCRv5_rec_mobile.onnx
OCR_CPU_THREADS=2
```

Restart worker lalu ulangi pengujian sintetis tanpa internet. Model dimuat sekali per worker; classifier tambahan dimatikan. Jika OCR kosong/gagal atau Gemma tidak tersedia, hasil yang belum terbaca tetap kosong dan petugas dapat mengisi manual. Aplikasi tidak menjalankan metode pembacaan lain. Tidak ada pembaca OCR kedua yang dimuat otomatis. Lihat [API RapidOCR resmi](https://rapidai.github.io/RapidOCRDocs/main/install_usage/rapidocr/usage/).

Gunakan satu worker AI terlebih dahulu pada server CPU 32 GB. RAM tidak menentukan throughput; jumlah core/model CPU produksi belum tersedia. [Panduan concurrency](CONCURRENCY.md) memisahkan kemampuan antrean 30 petugas dari kecepatan inferensi aktual.

## Mapping Google Form

Jalankan saat internet tersedia:

```bash
python -m migrations.verify_google_form
```

Perintah hanya membaca form publik, memeriksa delapan identifier terhadap `config/google_form.json`, lalu menyimpan pilihan petugas privat di `.local/google_form_officers.json` dengan izin `0600`. Lokasi dapat diatur memakai `GOOGLE_FORM_OFFICERS_PATH`. Pemeriksaan pada 9 Desember 2026 menemukan 40 pilihan petugas; nama dan identitasnya tidak dipublikasikan di repository.

Jika identifier berubah, perintah berhenti; periksa bersama pemilik form dan perbarui konfigurasi berdasarkan form sebenarnya. Jangan mengarang ID. Pilih mapping akun dari pilihan yang telah diverifikasi, jangan menebak dari nama lengkap. Tanpa mapping yang valid, draft lokal tetap boleh disiapkan tetapi submission final diblokir.

Nomor boks pada form saat ini harus angka. Format lokal dengan prefix tidak diubah diam-diam; perubahan kebutuhan form harus disepakati pemilik form. URL prefilled memuat data arsip: jangan log, kirim ke analytics, atau gunakan sebagai bukti sukses.

## Menjalankan dan memeriksa

```bash
python -m scripts.run_local
```

Launcher menjalankan UI, worker AI, dan worker pengiriman dengan `.env` yang sama. MySQL harus sudah dikonfigurasi dan dimigrasi. Untuk menjalankan proses terpisah, gunakan `streamlit run app.py`, `python -m modules.processing_worker`, dan `python -m modules.form_worker`.

Uji login, status model, pembuatan sesi sintetis, dokumen multipage, verifikasi, penyimpanan dan ekspor. Jangan menekan Kirim pada form produksi saat smoke test. Gunakan test form yang disetujui untuk pengujian submission end-to-end. Lihat [UAT](UAT.md) dan [benchmark](../benchmarks/README.md) untuk bukti yang masih harus dikumpulkan.

## Backup operasional

Hentikan proses aplikasi dan pastikan tidak ada operator menulis data. Aktifkan maintenance pada environment shell operator. `ID_ADMIN` di bawah adalah ID administrator aktif yang benar, bukan nomor identitas pegawai:

```bash
export ARSIP_MAINTENANCE=true
python -m migrations.backup create /lokasi/privat/arsip-backup.zip --admin-id ID_ADMIN --revoke-sessions
unset ARSIP_MAINTENANCE
```

Ganti `ID_ADMIN` dengan bilangan ID akun yang sah sebelum menjalankan. Perintah mencabut login aktif lalu membuat ZIP privat `0600` tanpa menimpa file backup existing. Backup operasional menyertakan users, sesi boks, arsip, peminjaman, audit, original, dan rekap yang tersedia. Token sesi login tidak dipulihkan. Simpan di media terenkripsi dan terbatas aksesnya; ZIP aplikasi tidak otomatis dienkripsi. Lakukan simulasi restore pada lingkungan terpisah sebelum mengandalkannya untuk pemulihan.

## Restore ke lingkungan pemulihan

Siapkan **database tujuan kosong yang sudah dimigrasikan**, kredensial sesuai, dan lokasi storage/output yang belum dipakai. Jangan bootstrap akun pada database tujuan sebelum restore. Jangan mencoba restore ke database produksi yang masih berisi data.

```bash
export ARSIP_MAINTENANCE=true
python -m migrations.backup restore /lokasi/privat/arsip-backup.zip
unset ARSIP_MAINTENANCE
```

Restore memeriksa manifest/checksum dan menolak path tidak aman, tabel tujuan berisi data, atau file tujuan yang akan tertimpa. Mode replace dinonaktifkan. Login perlu dilakukan kembali; periksa folder original, status sesi, jumlah record, dan unresolved submissions sebelum membuka layanan. Snapshot JSON pra-migrasi dipulihkan DBA dengan prosedur database terpisah, bukan dengan perintah ZIP ini.
