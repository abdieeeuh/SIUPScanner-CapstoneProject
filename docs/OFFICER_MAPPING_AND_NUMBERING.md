# Mapping Petugas, impor SQL dan nomor boks manual

## Data Petugas

Daftar yang diberikan pengguna memuat **37 pilihan Petugas**. Seluruhnya cocok persis dengan pilihan form tujuan yang dibaca ulang pada 10 Desember 2026. Form memiliki **40 pilihan**; tiga pilihan lainnya dipertahankan. Tanda `..` pada pesan bukan nama akun. Daftar beridentitas pegawai disimpan pada berkas privat dan tidak disalin ke dokumentasi publik.

Paket 40 akun yang telah disiapkan tetap digunakan. Password sementara tidak dibuat ulang. Paket disiapkan pada 10 Desember, kemudian **diimpor pada 11 Desember 2026** ke database operasional server https://70.153.24.128 bersama satu administrator. [Deployment aktual dan lokasi daftar credential](DEPLOYMENT_70.153.24.128.md). Akun nyata tidak dimasukkan ke database pengujian.

| Data | Penyimpanan dan pemakaian |
|---|---|
| Nama tampilan | `users.full_name`; nomor identitas pegawai tidak ditampilkan pada header |
| Pilihan Petugas lengkap | `users.google_form_officer`; nilai persis dari form, termasuk suffix/identifier yang diwajibkan pilihan |
| Password | `users.password_hash`; PBKDF2, wajib ganti password sementara saat login pertama |
| Identitas historis | Snapshot petugas pada record; perubahan akun tidak mengubah record terdahulu |
| Nama perusahaan | `arsip_siup.uraian_informasi` → **JENIS ARSIP / URAIAN INFORMASI** |

Login mengambil mapping akun secara otomatis. Petugas tidak perlu memilih nama pada setiap hardfile. Mapping kosong/tidak sesuai tetap mengizinkan draft lokal, tetapi menahan finalisasi/pengiriman. Mapping ini mengisi pilihan **Petugas** pada form; bukan login atau pembuatan akun Google.

## Berkas deployment privat

Direktori `.local/provisioning/petugas-google-form/` memakai permission `0700`; seluruh berkas akun/SQL memakai `0600`.

| Berkas | Isi |
|---|---|
| `accounts.json` | 40 akun, hash dan mapping terverifikasi |
| `credentials.md` | Username dan password sementara untuk distribusi individual |
| `officer_accounts.sql` | Impor SQL dari paket yang sama; tidak mengandung password plaintext |
| `requested-officers.txt` | Daftar 37 pilihan yang diminta pengguna, untuk pemeriksaan terbatas |
| `requested-mapping-validation.json` | Ringkasan 37 cocok, 0 hilang, 3 pilihan lain dipertahankan |

SQL menggunakan literal UTF-8 hex agar tanda petik, koma dan karakter non-ASCII tersimpan tepat. Encoding tersebut **bukan enkripsi**; berkas tetap memuat data pribadi dan hash yang harus dilindungi. Tidak ada database atau tabel akun baru. Kolom existing `users.google_form_officer` dipakai kembali.

## Cara impor yang disarankan

Ikuti [guidebook Ubuntu bab 10](PRODUCTION_UBUNTU.md#10-administrator-dan-paket-akun-petugas): backup, migrasi schema, verifikasi form dan administrator aktif. Gunakan importer Python untuk snapshot users otomatis, transaksi, audit dan receipt privat:

```bash
.venv/bin/python -m scripts.provision_officers apply .local/provisioning/petugas-google-form/accounts.json --admin-id ID_ADMIN_AKTIF --backup-dir .local/backups/provisioning
```

`ID_ADMIN_AKTIF` adalah placeholder untuk ID akun database aplikasi, bukan nomor identitas pegawai. Akun existing dipertahankan. Konflik mapping/username harus diperiksa administrator. Password paket berlaku untuk receipt `CREATED`/`ALREADY_PROVISIONED`; status lainnya memakai password existing.

## Alternatif SQL untuk DBA

SQL sudah disiapkan. Untuk ekspor di lingkungan lain dari paket yang sama:

```bash
.venv/bin/python -m scripts.provision_officers export-sql .local/provisioning/petugas-google-form/accounts.json --output .local/provisioning/petugas-google-form/officer_accounts.sql
```

Perintah menolak overwrite dan symlink. Password tidak dibuat ulang. Sebelum menjalankan SQL:

1. Hentikan UI/worker selama provisioning awal dan buat backup database-native. SQL tidak membuat backup otomatis; pilih importer Python bila membutuhkan snapshot users otomatis.
2. Pastikan schema telah dimigrasi dan database target benar. Nama database mengikuti deployment existing; tidak ada nama database yang ditebak atau diganti untuk mencocokkan nama petugas.
3. Buat berkas driver SQL privat, permission `0600`, yang hanya berisi pengaturan `@arsip_officer_admin_id` dan isi `officer_accounts.sql`. Gunakan ID administrator aktif sebenarnya. Driver tidak memuat password koneksi.
4. Jalankan driver melalui **koneksi MySQL baru khusus impor**, dengan client batch yang berhenti pada error dan tanpa `--force`. Berikan password koneksi melalui prompt `mysql -p` atau credential client privat. Jangan menjalankan script di tengah transaksi aplikasi; `START TRANSACTION` memulai transaksi impor baru.
5. Simpan output ke berkas privat, periksa status akhir dan receipt username. Jika ada SQL error, hentikan dan periksa rollback/koneksi sebelum retry.

Contoh isi driver, dengan placeholder yang harus diganti DBA:

```sql
SET @arsip_officer_admin_id = ID_ADMIN_AKTIF;
-- Tempel isi officer_accounts.sql setelah baris ini pada driver privat.
```

Jalankan dari shell operator; ganti nama user/database dengan target yang telah diverifikasi. `umask` membatasi file output sejak dibuat:

```bash
umask 077
mysql --user=NAMA_USER_DB --password --database=NAMA_DATABASE < .local/provisioning/import-driver.sql > .local/provisioning/sql-import-receipt.txt
```

`SOURCE` interaktif yang melanjutkan setelah error tidak menjadi prosedur impor yang disarankan. SQL mengambil advisory lock dan row lock, memeriksa admin serta seluruh konflik sebelum perubahan. Username existing hanya ditautkan bila mapping kosong dan nama akun cocok persis dengan nama bersih/pilihan form. Mapping yang sudah berbeda tidak ditimpa. Password, role, status aktif, nama dan arsip historis tidak diubah. Replay tidak menambah akun ganda.

| Status akhir | Arti |
|---|---|
| `READY` | Seluruh pilihan paket mempunyai mapping; periksa receipt akun sebelum membagikan password |
| `ADMIN_REQUIRED` | ID tidak menunjuk administrator aktif; tidak ada akun ditulis |
| `LOCK_BUSY` | Importer lain memegang lock; tidak ada akun ditulis |
| `CONFLICT` | Username/mapping bertabrakan; tidak ada perubahan paket dilakukan |
| `INCOMPLETE` | Jumlah mapping belum lengkap; periksa hasil sebelum membuka layanan |

Receipt per akun hanya memuat username dan status credential. `PACKAGE_PASSWORD_MATCHES` berarti hash paket masih terpasang pada akun petugas aktif. `EXISTING_ACCOUNT` mempertahankan password sebelumnya; `EXISTING_INACTIVE` tetap nonaktif. Jangan membagikan password paket untuk kedua status terakhir. Output SQL juga privat karena username dapat mengidentifikasi petugas.

Gunakan **username dari receipt SQL** saat menyerahkan kredensial. Akun yang pernah diganti username-nya dapat tetap memakai hash paket yang sama, sehingga username pada receipt berbeda dari tabel `credentials.md`. Pada kasus tersebut, administrator mencocokkan mapping akun secara privat dengan `accounts.json` sebelum mengambil password yang sesuai; jangan membagikan baris username lama secara langsung. SQL tidak mengganti username/password untuk menyamakan tabel kredensial.

## Nomor boks dan urutan berkas

- Petugas memasukkan nomor pada **boks fisik yang sudah dialokasikan**, secara manual. Field awal kosong, termasuk setelah sesi sebelumnya selesai.
- Tidak ada auto-increment, saran `boks + 1`, atau distribusi boks otomatis. `0007`, `0193` dan boks berprefix merupakan identitas terpisah; leading zero tetap disimpan.
- Database menolak sesi boks yang masih aktif/dijeda dan membatasi satu penanggung jawab aktif. Pergantian petugas melalui reassignment administrator yang tercatat.
- Boks **baru** selalu memulai nomor berkas dari **1**. Override awal di atas 1 ditolak bila belum ada arsip lama. Boks existing memerlukan rekonsiliasi terhadap nomor yang sudah tersimpan.
- Satu hardfile adalah satu record dengan jumlah 1, meskipun mempunyai beberapa halaman.
- Validasi per hardfile menyimpan MySQL dan langsung menyiapkan upload berikutnya; tidak menaikkan nomor resmi dan tidak menunggu Google Form.
- Setelah semua hardfile selesai dan tervalidasi, petugas memfinalisasi data boks dan memulai batch. Nomor sementara dibekukan; semua nomor resmi difinalisasi atomik setelah seluruh respons boks terkonfirmasi.
- Ketidakpastian pengiriman memerlukan rekonsiliasi. Retry hanya untuk record yang dipastikan belum terkirim; nomor sementara tetap sama.
- Rekap siap dan seluruh submission selesai menjadi syarat tutup boks. Nomor boks berikutnya diisi manual berdasarkan alokasi fisik berikutnya.

Format lokal tetap dipertahankan. Form saat ini meminta boks angka; prefix yang tidak diterima form menahan pengiriman dan perlu koordinasi owner, bukan dihapus otomatis. [Rincian alur batch](BOX_BATCH_WORKFLOW.md), [panduan petugas](USER_GUIDE.md) dan [hasil pengujian terbaru](validation-officer-mapping-90-results.txt).

## Perubahan dan hasil pengujian aktual

| Area | File utama | Alasan/perilaku |
|---|---|---|
| Impor SQL | `modules/officer_sql.py`, `scripts/provision_officers.py` | Ekspor dari paket terverifikasi; admin, lock, preflight konflik, replay aman dan receipt credential |
| Nomor boks | `views/sessions.py`, `modules/archive_numbering.py`, `modules/archive_session_manager.py` | Hapus saran boks berikutnya; input manual dan nomor awal 1 pada boks baru |
| Benchmark | `benchmarks/evaluate.py` | Izin penelitian harus boolean `true`; output privat atomik dan penolakan symlink sebelum inference |
| Gate kualitas | `pyproject.toml`, pengujian state/runtime/auth/recovery/SQL baru dalam `tests/` | Ambang 90% dengan scope yang sama; tambah pemeriksaan perilaku dan pemulihan |
| Dokumentasi | Guidebook Ubuntu, panduan petugas, UAT dan laporan aktual | Prosedur deploy SQL, alokasi fisik manual dan batas verifikasi |

**Run akhir: 710 tes + 23 subtes lulus, tanpa skip/failure, 116,35 detik.** Statement coverage **94,38%**: 5.732 dari 6.073 statement pada app, benchmarks, modules, views, config, migrations dan scripts. Baseline sebelumnya 374 tes dan coverage 82,14%; scope tidak dipersempit dan pengecualian tidak ditambah. Gate 90% dikonfigurasi pada `pyproject.toml`. [Output terminal](validation-officer-mapping-90-results.txt), [ringkasan mesin](coverage-validation.json).

SQL riil diuji pada MariaDB disposable dengan akun sintetis, termasuk penolakan tanpa admin, konflik nama yang membatalkan seluruh paket, pengaitan mapping kosong yang tepat, preservasi password, UTF-8/tanda petik, receipt, replay dan konflik mapping. Test antarmuka memakai AppTest dan browser fixture lokal; state batch, uncertainty, output retry, restore, login/role dan reset dokumen turut diuji. Ruff, compileall dan `pip check` lulus. Contoh shell pada lima panduan/README diperiksa dengan `bash -n` sebanyak 39 blok; hal itu bukan eksekusi deployment.

Review kode/keamanan pada tahap ini tidak menemukan temuan critical/high tambahan. Run 710 tes di atas adalah hasil sebelum deployment. Pada **11 Desember**, migrasi MySQL 8.4, impor akun, login HTTPS dan pemeriksaan layanan diselesaikan; pengujian berikutnya mencapai **712 tes + 23 subtes lulus**, coverage **94,38%**. [Laporan deployment](DEPLOYMENT_70.153.24.128.md) mencatat perbaikan kompatibilitas MySQL dan sandbox browser. UAT petugas, pengukuran 30 pengguna dengan dokumen berbeda, backup original/offsite dan perluasan disk masih diperlukan. Tidak ada respons uji dikirim ke form produksi.
