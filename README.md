# Arsip Vision 

**Tampilan ruang kerja diperbarui:** login dengan identitas visual arsip, sidebar
navy, dashboard boks aktif, progres yang mudah dibaca, dan tombol langsung ke Scan
Arsip. Layout menyesuaikan desktop dan ponsel, memakai font lokal dan kontrol
Streamlit existing. [Preview dan panduan desain](docs/UI_DESIGN.md).

Validasi setelah redesain: **927 tes + 28 subtes lulus**, tanpa skip; statement
coverage **93,67%** dan branch **87,20%**. Pemeriksaan browser meliputi dua ukuran
layar, keyboard, fokus, nama panjang dan kondisi layanan tidak tersedia.
[Bukti pengujian desain](docs/ui-design-validation.json).

![Preview dashboard; seluruh data pada gambar bersifat sintetis](docs/images/dashboard-desktop.png)

**Perbaikan sumber, 20 Desember 2026:** upload menjadwalkan pembacaan otomatis,
antrean penuh tidak kehilangan draft, koreksi dilindungi versi record, dan integritas
manifest/ZIP/Excel/backup diperketat. Evaluator memisahkan kegagalan dan referensi
UNSCORABLE. Perubahan ini memerlukan **migrasi 4** dan **belum diterapkan ke layanan
produksi**. [Laporan implementasi, arsitektur, verifikasi dan deployment/rollback](docs/RELIABILITY_2026.md).

Validasi revisi sumber: **921 tes + 28 subtes lulus**, tanpa skip; **statement
93,67%** dan **branch 87,32%**. Sepuluh skenario beban antrean simulasi menyelesaikan
396/396 pekerjaan; ini bukan klaim kapasitas inferensi 30 petugas.
[Bukti pengujian](docs/improvement-validation.json), [hasil antrean](docs/validation-load-queue.json).

**Pembacaan aktif di server, 11 Desember 2026:** hanya **RapidOCR + Gemma lokal**; pilihan metode lain telah dihapus. **741 tes + 28 subtes lulus**, statement coverage **94,53%**. [Perubahan dan hasil pengujian](docs/OCR_GEMMA_ONLY.md).

**Deployment aktif, 11 Desember 2026:** https://70.153.24.128 — 40 akun Petugas dan 1 administrator sudah diimpor. Server aktual menggunakan Kali Linux, 4 vCPU dan sekitar 16 GiB RAM. [Laporan deployment, lokasi credential privat, layanan dan batas kapasitas](docs/DEPLOYMENT_70.153.24.128.md).

Arsip Vision adalah workstation pendataan arsip SIUP untuk petugas pengarsipan. Aplikasi existing menggunakan Python, Streamlit, MySQL, OCR, dan Ollama lokal. MySQL menjadi sumber data utama; Excel menjadi rekap keluaran.

Alur kerja utama:

```text
Login → Mulai/Lanjutkan Boks → Upload Hardfile → RapidOCR → Gemma Lokal
      → Validasi dan Simpan Lokal → Hardfile Berikutnya
      → Finalisasi Data Boks → Kirim Batch Google Form
      → Rekonsiliasi bila perlu → Nomor Resmi dan Rekap → Tutup Boks
```

Gemma 4 E4B (`gemma4:e4b`) hanya mengekstrak **nama perusahaan** dan **alamat perusahaan**. Petugas, tahun default, jumlah 1, boks, dan urutan berkas diatur aplikasi. Petugas memeriksa hasil serta kondisi fisik dokumen sebelum pengiriman.

## Perilaku utama

- Sesi boks, draft, antrean, koreksi, dan status submission tersimpan di MySQL sehingga dapat dilanjutkan setelah login kembali.
- Nomor boks diisi manual dari alokasi fisik, tanpa saran nomor berikutnya; leading zero dipertahankan. Tiap boks baru memulai nomor berkas dari 1.
- Validasi dilakukan per hardfile dan langsung menyiapkan hardfile berikutnya, tanpa membuka atau mengantrekan Google Form.
- Setelah seluruh hardfile tervalidasi, petugas memfinalisasi data boks dan membekukan urutan/nomor sementara, lalu memulai batch pengiriman.
- Nomor resmi seluruh batch baru difinalisasi setelah semua respons boks terkonfirmasi. Kegagalan atau ketidakpastian mempertahankan nomor sementara; record yang dipastikan belum terkirim dapat dicoba ulang secara eksplisit.
- Satu hardfile boleh mempunyai beberapa foto atau halaman PDF. Pengelompokan halaman menentukan satu record dengan jumlah 1.
- Tahun dokumen dapat dikoreksi tanpa mengubah default sesi; perubahan default berlaku untuk dokumen berikutnya.
- Satu-satunya alur pembacaan adalah **RapidOCR → teks OCR → Gemma lokal**. Upload atau kamera menyimpan draft dan permintaan pembacaan secara otomatis, tanpa memilih metode atau menekan tombol OCR tambahan. **Proses Ulang** tersedia bila diperlukan. Jika OCR atau AI gagal, field yang belum terbaca tetap kosong untuk input manual.
- Dokumen asli tersimpan lokal tanpa perubahan, dilengkapi manifest SHA-256. Identitas draft tidak bergantung pada nomor final.
- Pemrosesan lokal dapat berjalan tanpa internet setelah dependency dan model siap. Google Form membutuhkan internet; draft offline tetap belum terkonfirmasi.
- Setelah semua respons terkonfirmasi, aplikasi menyelesaikan nomor resmi, folder dan rekap Excel sebelum sesi dapat ditutup. Kegagalan rekap dapat dipulihkan tanpa mengirim ulang form. Ekspor pending menyertakan status agar tidak tertukar.

## Mulai menjalankan

Gunakan Python **3.12**, MySQL dengan tabel InnoDB, RapidOCR dan Ollama lokal. Target Ubuntu 32 GB memakai alur tetap OCR + Gemma; model OCR lokal wajib dipasang agar dokumen dapat dibaca tanpa internet. Pengukuran sebelumnya berada di [evaluasi historis](docs/TRAINING_EVALUATION.md); kapasitas pada dokumen berbeda dan server tujuan tetap perlu diukur.

```bash
python3.12 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Isi kredensial MySQL khusus aplikasi dalam `.env`. Ikuti [panduan instalasi](docs/INSTALLATION.md) untuk backup, migrasi, pembuatan administrator, pemasangan model OCR, dan verifikasi mapping Google Form sebelum menjalankan:

```bash
python -m scripts.run_local
```

Tidak ada akun/password produksi bawaan. Data lama tidak dihapus oleh migrasi; konflik nomor lama harus direkonsiliasi terlebih dahulu.

## Google Form dan privasi

Delapan field pada form tujuan telah diperiksa ulang secara baca-saja pada **10 Desember 2026**. Identifier berada di `config/google_form.json`. Daftar pilihan petugas disimpan privat pada cache lokal, bukan ditulis di dokumentasi. Jalankan `python -m migrations.verify_google_form` untuk memeriksa ulang mapping dan memperbarui cache saat internet tersedia.

Pengiriman otomatis tersedia melalui browser **setelah data seluruh boks difinalisasi dan petugas memulai batch**. Validasi satu hardfile hanya menyimpan data lokal. Satu batch menghasilkan satu respons per hardfile yang dikirim worker secara berurutan. Browser membaca ulang seluruh delapan jawaban sebelum menekan Kirim; konfirmasi halaman Google dicatat sebagai `BROWSER_CONFIRMED` tanpa ID respons API. Hasil tidak pasti memerlukan rekonsiliasi dan tidak dikirim ulang otomatis. **JENIS ARSIP / URAIAN INFORMASI diisi nama perusahaan.** Aktifkan Chromium/Playwright dan `GOOGLE_FORM_BROWSER_ENABLED=true` pada deployment yang diotorisasi; jalankan worker pengiriman terpisah. Tidak ada respons uji ke form produksi yang diklaim pada dokumentasi ini.

Pemilik/editor form tidak tersedia, sehingga transport Google Apps Script tetap nonaktif. Lihat [browser otomatis](docs/BROWSER_SUBMISSION.md) dan [transport owner opsional](docs/AUTOMATIC_SUBMISSION.md).

Form saat ini meminta nomor boks berupa angka. Prefix boks lokal tetap dipertahankan; pengiriman diblokir jika format tersebut tidak diterima form. Koordinasikan perubahan format dengan pemilik form. Jangan mencatat atau membagikan URL prefilled karena memuat metadata arsip.

## Dokumentasi

- [Alur validasi per hardfile dan batch per boks](docs/BOX_BATCH_WORKFLOW.md)
- [Guidebook produksi Ubuntu lengkap](docs/PRODUCTION_UBUNTU.md)
- [Deployment aktual server 70.153.24.128](docs/DEPLOYMENT_70.153.24.128.md)
- [Instalasi, database, Ollama, backup dan restore](docs/INSTALLATION.md)
- [Validasi paket akun dan prosedur import](docs/provisioning-validation.md)
- [Mapping Petugas, impor SQL dan aturan nomor boks manual](docs/OFFICER_MAPPING_AND_NUMBERING.md)
- [Panduan petugas dan administrator](docs/USER_GUIDE.md)
- [Skenario User Acceptance Testing](docs/UAT.md)
- [Audit, perubahan, hasil pengujian dan keterbatasan](docs/DEVELOPMENT.md)
- [Benchmark capstone menggunakan data berizin](benchmarks/README.md)
- [Pengujian aktual dataset dan instalasi model](docs/TRAINING_EVALUATION.md)
- [Antrean dan kapasitas 30 petugas](docs/CONCURRENCY.md)

## Struktur kode

| Lokasi | Tanggung jawab |
|---|---|
| `app.py`, `views/`, `assets/` | Antarmuka Streamlit berbahasa Indonesia |
| `config/` | Konfigurasi AI lokal dan mapping field form |
| `modules/auth_manager.py` | Akun lokal, role, password, 2FA dan sesi login |
| `modules/archive_session_manager.py`, `modules/box_batch_manager.py` | Sesi, validasi, pembekuan batch, nomor resmi dan rekap |
| `modules/form_dispatch.py` | Outbox pengiriman dan rekonsiliasi per boks |
| `modules/ai_client.py`, `modules/extractor.py` | Teks OCR ke Ollama lokal, kontrak JSON dua field dan petunjuk input manual |
| `modules/preprocessor.py`, `modules/ocr_engine.py` | Validasi dokumen, gambar, PDF dan OCR |
| `modules/storage_manager.py`, `modules/excel_handler.py` | Original lokal, integritas dan rekap |
| `migrations/` | Migrasi non-destruktif dan alat maintenance eksplisit |
| `tests/`, `benchmarks/` | Pengujian otomatis dan evaluasi penelitian |

## Batas verifikasi

Pengujian historis sebelum perubahan batch boks dengan Python 3.12: **310 tests + 23 subtests lulus**, statement coverage **82.19%**, pada database MariaDB terisolasi. Ruff, kompilasi dan `pip check` lulus; audit 114 paket terpasang tidak menemukan kerentanan yang dikenal pada saat diperiksa. Bukti ada di [laporan pengembangan](docs/DEVELOPMENT.md) dan [hasil terminal provisioning](docs/validation-provisioning-results.txt).

Gemma dan RapidOCR benar-benar dipasang serta diuji pada enam gambar contoh pada pipeline sebelumnya. Uji 30 permintaan RapidOCR + Gemma lokal selesai 30/30 dalam 338,56 detik pada CPU development 16 GiB; p95 tunggu antrean 315,19 detik. Pengujian tersebut mengulang satu dokumen, bukan bukti throughput 30 dokumen berbeda atau kapasitas server Ubuntu 32 GB. Kredensial/migrasi database instansi, hardware produksi, validasi anotasi manusia, submission pada test form Google berizin dan UAT petugas masih diperlukan. Refresh dapat meminta login ulang; sesi boks/data tersimpan tetap dapat dilanjutkan dari MySQL.

Pengujian deployment sebelum penyederhanaan pembacaan, pada MySQL Community 8.4 dan akun OS non-root: **712 tes + 23 subtes lulus**, tanpa skip/failure, statement coverage **94.38%** (5.732/6.073 statement), **110,48 detik**. Gate minimum **90%** memakai scope existing app, benchmarks, modules, views, config, migrations dan scripts tanpa pengecualian tambahan. [Hasil deployment aktual](docs/validation-deployment-mysql8.txt), [laporan deployment](docs/DEPLOYMENT_70.153.24.128.md) dan [hasil 710 tes sebelumnya](docs/validation-officer-mapping-90-results.txt). Ruff, compileall dan `pip check` lulus. Tidak ada submission uji ke Google Form produksi. Sesi baru memakai BOX_BATCH; sesi PER_RECORD existing dipertahankan untuk recovery melalui migrasi non-destruktif versi 3.

Konfirmasi manual tidak dapat membuktikan apakah respons Google Form yang sama telah terkirim sebelumnya. Jika pengiriman tidak pasti, periksa respons terlebih dahulu dan gunakan rekonsiliasi; jangan langsung mengirim ulang.

## Paket akun Petugas untuk deployment

Paket aktual 40 akun pada `.local/provisioning/petugas-google-form/` sudah diimpor ke database operasional server ini pada 11 Desember 2026. Password paket tidak dibuat ulang. Ditambah satu administrator, terdapat **41 akun aktif**. Daftar username/password untuk operator berada di `.local/deployment-70.153.24.128/credentials.md`, permission `0600`, terpisah dari website. Seluruh akun wajib mengganti password sementara pada login pertama. Seluruh 37 pilihan yang diminta pengguna tercakup; tiga pilihan lain tetap dipertahankan. [Rincian deployment](docs/DEPLOYMENT_70.153.24.128.md), [mapping dan prosedur SQL](docs/OFFICER_MAPPING_AND_NUMBERING.md). Jangan memasukkan credential ke source control; distribusikan hanya akun yang sesuai kepada tiap petugas.

## Tim Pengembang

**Program Studi Sarjana Sistem Informasi — Universitas Telkom Surabaya (2026)**

| Nama | NIM |
|---|---|
| Farrel Mario Prasetyo | 1204230049 |
| Muhammad Alfidian Aqilamir | 1204230075 |
| Rifqi Abdillah Aufa F | 1204230092 |
| Ayundha Claudia Rappan | 1204230117 |
