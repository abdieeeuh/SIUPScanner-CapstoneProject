# Guidebook Produksi Arsip Vision pada Ubuntu

## Revisi sumber 20 Desember 2026
Gunakan [laporan implementasi skema 4, pengujian dan rollback](RELIABILITY_2026.md)
serta [backup dan recovery lengkap](BACKUP_RECOVERY.md) bersama panduan ini.
Perubahan sumber ini belum dipasang pada server aktif. Target Ubuntu 32 GB dan
server aktual Kali 16 GiB tetap dibedakan; tidak ada klaim kapasitas tanpa uji.

**Dokumen operasional:** instalasi, aktivasi akun, penggunaan, pemeliharaan dan pemulihan.
**Target:** Ubuntu Server 24.04 LTS, Python 3.12, RAM 32 GB, CPU saja, RapidOCR dan Gemma lokal sebagai satu-satunya alur pembacaan.
**Tanggal penyusunan:** 10 Desember 2026.
**Status:** panduan untuk deployment; bukan pernyataan bahwa server produksi telah dipasang atau lulus UAT.

**Pembaruan 11 Desember 2026:** Arsip Vision sudah dipasang pada server https://70.153.24.128. Mesin tersebut menggunakan **Kali Linux, 4 vCPU dan sekitar 16 GiB RAM**, sehingga berbeda dari target Ubuntu 32 GB dalam panduan ini. Akun telah diimpor dan layanan aktif; [laporan deployment aktual](DEPLOYMENT_70.153.24.128.md) mencatat konfigurasi, pengujian, backup dan batas kapasitasnya. Langkah Ubuntu di bawah tetap menjadi panduan untuk lingkungan Ubuntu yang sesuai.

## Daftar isi

1. [Ruang lingkup dan hasil yang sudah dibuktikan](#1-ruang-lingkup-dan-hasil-yang-sudah-dibuktikan)
2. [Arsitektur dan tanggung jawab](#2-arsitektur-dan-tanggung-jawab)
3. [Persiapan server, jaringan dan kapasitas](#3-persiapan-server-jaringan-dan-kapasitas)
4. [Akun OS, direktori dan source code](#4-akun-os-direktori-dan-source-code)
5. [Python dan dependensi produksi](#5-python-dan-dependensi-produksi)
6. [Database MySQL dan migrasi](#6-database-mysql-dan-migrasi)
7. [Ollama dan Gemma lokal](#7-ollama-dan-gemma-lokal)
8. [RapidOCR dan Gemma lokal serta operasi offline](#8-rapidocr-dan-gemma-lokal-serta-operasi-offline)
9. [Google Form dan browser pengiriman](#9-google-form-dan-browser-pengiriman)
10. [Administrator dan paket akun Petugas](#10-administrator-dan-paket-akun-petugas)
11. [Service produksi dengan systemd](#11-service-produksi-dengan-systemd)
12. [HTTPS, reverse proxy dan firewall](#12-https-reverse-proxy-dan-firewall)
13. [Pemeriksaan sebelum go-live](#13-pemeriksaan-sebelum-go-live)
14. [Panduan kerja petugas](#14-panduan-kerja-petugas)
15. [Operasional harian dan pemantauan](#15-operasional-harian-dan-pemantauan)
16. [Backup dan pemulihan](#16-backup-dan-pemulihan)
17. [Pembaruan, restart dan rollback](#17-pembaruan-restart-dan-rollback)
18. [Troubleshooting dan respons insiden](#18-troubleshooting-dan-respons-insiden)
19. [UAT produksi dan serah terima](#19-uat-produksi-dan-serah-terima)

## 1. Ruang lingkup dan hasil yang sudah dibuktikan

Guidebook ini mengoperasikan **project Arsip Vision yang sudah tersedia**. Jangan membuat aplikasi baru, menghapus tabel existing, atau menjadikan Excel sebagai sumber data utama. Deployment baru harus memakai salinan source yang telah ditinjau beserta konfigurasi private yang sesuai.

Pekerjaan akun pada workspace saat ini berupa **paket akun untuk diimpor saat deployment**, sesuai pilihan pengguna. Daftar Petugas dibaca ulang dari form yang sebenarnya: delapan field dan 40 pilihan Petugas telah diverifikasi baca-saja pada 10 Desember 2026. Pembuatan paket bukan bukti akun sudah masuk database produksi. Nama dan password lengkap ada dalam berkas private, bukan guidebook ini.

Alur release ini menggunakan **validasi per hardfile dan pengiriman batch per boks**. Validasi satu hardfile hanya menyimpan MySQL lalu menyiapkan hardfile berikutnya. Seluruh data dibekukan sebelum tindakan mulai batch; nomor resmi baru difinalisasi ketika semua respons boks terkonfirmasi. [Rincian alur dan state](BOX_BATCH_WORKFLOW.md).

Bukti development historis sebelum perubahan alur batch:

| Pemeriksaan | Hasil aktual dan batasnya |
|---|---|
| Suite awal Python 3.12 | 288 tes dan 23 subtes lulus, statement coverage 82,63%; lihat [hasil terminal awal](validation-results.txt) |
| Suite setelah provisioning | 310 tes dan 23 subtes lulus, statement coverage 82,19%, 48,61 detik; [hasil provisioning](validation-provisioning-results.txt) |
| Riwayat suite mapping/penomoran/pemulihan | **710 tes + 23 subtes lulus**, statement coverage **94,38%**, 116,35 detik; gate 90%, tanpa skip/failure; [output aktual](validation-officer-mapping-90-results.txt) |
| Runtime AI | Ollama 0.40.21, `gemma4:e4b`, Q4_K_M, digest prefix `dc35e8d9c606`; benar-benar dipasang di mesin development |
| OCR | RapidOCR 3.10.1 dan ONNX CPU, dua model PP-OCRv5 mobile lokal; tanpa backend OCR tambahan otomatis |
| Enam gambar contoh | OCR rata-rata 1,83 detik/gambar; OCR dan Gemma sekitar 11,60 detik; referensi masih provisional |
| 30 request pipeline RapidOCR sebelumnya | 30/30 selesai 338,56 detik, satu worker, enqueue p95 0,126 detik, tunggu antrean p95 315,19 detik; bukan pengukuran workload produksi dengan dokumen berbeda |
| Lingkungan pengukuran | Linux development, 4 vCPU/RAM sekitar 16 GiB, CPU saja; **bukan** Ubuntu produksi 32 GB |
| Google Form | Prefill tujuan diperiksa baca-saja; pengiriman diuji pada fixture browser lokal; tidak ada respons uji ke form produksi |

Angka load test mengulang satu gambar, sehingga cache dapat membantu. Itu bukan bukti throughput 30 browser dengan dokumen berbeda, akurasi produksi atau waktu kerja petugas. Suite historis 310 tes juga tidak membuktikan kelulusan perubahan batch; hasil integrasi batch dilaporkan terpisah sesudah dijalankan. Model/jumlah core CPU produksi belum tersedia. Rincian ada pada [evaluasi](TRAINING_EVALUATION.md) dan [kapasitas antrean](CONCURRENCY.md). Catat versi, tanggal dan hasil baru ketika menerima server produksi; jangan mengubah status UAT menjadi lulus hanya karena panduan diikuti.

## 2. Arsitektur dan tanggung jawab

```text
Browser petugas di LAN --HTTPS--> Nginx --loopback--> Streamlit
                                                    |
                                                    +--> MySQL: akun, sesi, draft, status, antrean
                                                    +--> storage_arsip/: original dan manifest
Worker AI: antrean MySQL --> preprocessing --> RapidOCR --> teks OCR --> Gemma lokal --> hasil MySQL
Petugas: validasi per hardfile --> MySQL VERIFIED --> lanjut hardfile berikutnya
Finalisasi boks: bekukan data/urutan --> mulai batch persisten
Worker Form: head batch boks --> Chromium --> Google Form --> bukti/status MySQL
Seluruh respons confirmed --> nomor resmi atomik --> folder/Excel --> tutup sesi
```

- Gemma hanya menghasilkan nama perusahaan dan alamat. Tahun, identitas, jumlah, boks dan nomor diatur aplikasi.
- MySQL adalah authoritative source. Excel/PDF adalah output. Simpan original tanpa perubahan.
- Satu boks aktif mempunyai satu penanggung jawab. Reassignment harus melalui administrator dan audit.
- Port MySQL, Ollama dan Streamlit hanya dapat diakses lokal; akses petugas melalui HTTPS reverse proxy.
- Akun OS `arsipvision` menjalankan aplikasi/worker. Akun MySQL `arsip_app` mengakses database. Akun petugas berada pada tabel `users`. Ketiganya berbeda.
- Akun petugas internal tidak membuat akun Google baru dan tidak memberi akses editor form. Mapping menyatakan nilai pilihan Petugas yang diisi pada respons.
- Inferensi lokal, validasi dan penyimpanan berjalan tanpa internet setelah model siap. Google Form membutuhkan internet; batch dimulai eksplisit setelah finalisasi data. Kegagalan Form tidak menghapus hasil validasi.
- Antrean AI dan antrean pengiriman berbeda. Menyimpan validasi per hardfile tidak membuat job Form. Pembacaan selalu memakai RapidOCR + Gemma lokal; pengaturan opsional hanya menyesuaikan gambar/halaman.
- Status sesi ACTIVE/PAUSED/COMPLETED dipisahkan dari tahap COLLECTING, FINALIZED, SUBMITTING, RECONCILIATION, FINALIZING, READY_TO_CLOSE dan CLOSED.

## 3. Persiapan server, jaringan dan kapasitas

Sediakan CPU dengan dukungan instruksi yang cocok dengan binary Ollama/ONNX, RAM 32 GB, SSD, pasokan listrik yang stabil dan media backup terpisah. Tentukan kapasitas disk dari ukuran original harian, retensi, model dan ruang backup; jangan memakai ukuran model sebagai kebutuhan disk total. Gunakan partisi/media terenkripsi sesuai kebijakan instansi.

Inventaris awal berikut tidak mencetak dokumen atau password:
```bash
lsb_release -ds
uname -m
lscpu
free -h
df -h
timedatectl status
```
Pastikan waktu/NTP benar untuk audit, TLS dan TOTP. Catat CPU/core/thread, RAM, disk, OS, versi kernel, zona waktu instansi, nama operator dan tanggal. Tetapkan DNS internal dan alamat IP tetap/reservasi DHCP.

Untuk 30 petugas, mulai dengan satu worker AI, dua thread Gemma, antrean global 120 dan maksimum empat pekerjaan aktif per akun. Gunakan dua thread OCR sebagai nilai awal. RapidOCR membaca halaman terpilih, lalu Gemma memproses teks OCR. Pengukuran sebelumnya tetap perlu diulang pada dokumen berbeda dan server tujuan. Banyak browser tidak berarti banyak model paralel. Antrean dapat responsif walaupun waktu tunggu bertambah. Naikkan concurrency hanya setelah pengukuran dokumen berbeda, CPU/RAM, wait p95 dan arrival rate membuktikan kapasitas cukup.

Pisahkan jaringan arsip dari Wi-Fi tamu. Hanya administrator membutuhkan SSH. Egress saat runtime dibatasi sesuai kebijakan, tetapi Google Form dan domain pendukung browser Google perlu dapat diakses jika otomatisasi aktif. Jangan memasang proxy yang merekam query prefilled; query mengandung metadata terverifikasi. Instalasi awal model/dependensi memerlukan akses unduh terkontrol atau paket offline yang telah diverifikasi.

## 4. Akun OS, direktori dan source code

Contoh ini menggunakan direktori tetap `/srv/arsip-vision`. Ganti konsisten bila instansi memakai lokasi lain. Jalankan perintah administrasi dengan akun sudo yang sah; gunakan akun layanan tanpa shell login untuk proses aplikasi.
```bash
sudo apt update
sudo apt install python3.12 python3.12-venv python3-pip mysql-server nginx curl zstd rsync ca-certificates ufw
sudo useradd --system --user-group --home-dir /srv/arsip-vision --shell /usr/sbin/nologin arsipvision
sudo install -d -o arsipvision -g arsipvision -m 0750 /srv/arsip-vision
```
Jika akun/direktori sudah ada, periksa dengan `getent passwd arsipvision` dan `stat` sebelum menjalankan langkah pembuatan; jangan mengganti kepemilikan data instansi secara massal tanpa inventaris. Sumber paket menggunakan repositori Ubuntu yang telah disetujui. Panduan instalasi MySQL resmi Ubuntu tersedia pada [Ubuntu Server](https://ubuntu.com/server/docs/how-to/databases/install-mysql/).

Salin **source existing yang sudah ditinjau** ke direktori tersebut dengan prosedur release instansi. Jangan menyalin `.venv` dari komputer lain, `.env` development, database uji, password uji, backup privat, dataset penelitian atau `.local` seluruhnya. Model, cache mapping dan paket akun ditransfer tersendiri melalui jalur private dengan checksum. Jangan gunakan opsi sinkronisasi `--delete` terhadap direktori data operasional.
```bash
sudo install -d -o arsipvision -g arsipvision -m 0700 /srv/arsip-vision/.local
sudo install -d -o arsipvision -g arsipvision -m 0700 /srv/arsip-vision/storage_arsip
sudo install -d -o arsipvision -g arsipvision -m 0700 /var/backups/arsip-vision
sudo -u arsipvision -H /bin/bash
cd /srv/arsip-vision
umask 077
```
Perintah selanjutnya yang tidak diawali `sudo` dijalankan pada shell akun layanan tersebut, dari root project. Akun OS tetap tidak dapat login langsung melalui SSH; shell ini dibuka administrator untuk pemasangan. Ketik `exit` untuk kembali ke akun sudo sebelum langkah `sudo` berikutnya. Jangan membuka terminal/sesi ini kepada petugas biasa.

Struktur yang harus dipertahankan:

| Lokasi | Fungsi dan perlindungan |
|---|---|
| `/srv/arsip-vision/app.py`, `modules/`, `views/` | Source release yang ditinjau |
| `.venv/` | Environment Python yang dibuat pada server ini |
| `.env` | Rahasia MySQL dan konfigurasi; mode `0600` |
| `.local/google_form_officers.json` | Pilihan Petugas yang terverifikasi; `0600` |
| `.local/provisioning/petugas-google-form/` | Paket akun/credential private; direktori `0700`, file `0600` |
| `.local/rapid_models/` | ONNX model lokal |
| `storage_arsip/` | Original/manifest/draft/folder final; akses hanya aplikasi/operator berwenang |
| `/var/lib/ollama/models/` | Model Gemma milik service Ollama pada contoh ini |
| `/var/backups/arsip-vision/` | Backup private; salinan lain harus ada pada media terpisah |

## 5. Python dan dependensi produksi

```bash
cd /srv/arsip-vision
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
.venv/bin/python --version
```
Gunakan virtual environment untuk isolasi; jangan memasang dependency aplikasi ke Python sistem dengan `sudo pip`. [Dokumentasi Python venv](https://docs.python.org/3.12/library/venv.html). Ekstra `rsa` mendukung autentikasi MySQL yang memerlukannya; jangan menurunkan plugin autentikasi server untuk menghindari pemasangan dependency.

`requirements.txt` memasang RapidOCR dan ONNX Runtime CPU. PaddleOCR hanya untuk penelitian melalui `benchmarks/requirements-paddle.txt`; tidak diperlukan pada workstation produksi. `requirements-runtime-linux.lock` yang tersedia adalah snapshot development termasuk alat uji/baseline riset, bukan lock produksi minimal. Uji dependency yang diselesaikan pada staging, lalu simpan daftar versi final private/release sesuai proses instansi; jangan menjalankan upgrade seluruh dependency pada jam kerja.

Siapkan `.env` hanya jika belum tersedia:
```bash
cp .env.example .env
chmod 600 .env
```
Untuk existing deployment, **jangan menjalankan `cp` yang menimpa `.env`**. Edit dengan editor private. Jangan menampilkan isi `.env` di chat, tiket, log atau layar bersama. File environment perlu format assignment biasa yang dapat dibaca systemd dan python-dotenv; hindari ekspansi shell. Nilai contoh password kosong bukan konfigurasi produksi.

## 6. Database MySQL dan migrasi

### 6.1 Fresh database atau database instansi existing

Untuk fresh deployment, DBA menyiapkan database `arsip_vision` dengan InnoDB dan `utf8mb4`. Untuk existing database, gunakan database itu setelah backup dan rekonsiliasi; jangan membuat database kosong lalu menyebut datanya sudah dimigrasikan. Pastikan MySQL hanya listen loopback jika berada pada mesin yang sama.

Jalankan sebagai akun sudo, bukan shell akun aplikasi:
```bash
sudo systemctl enable --now mysql
sudo mysql
```
Pembuatan user database adalah pekerjaan DBA. Contoh **MySQL 8.0.18+** berikut menghasilkan password unik oleh server; ini bukan syntax MariaDB. Rekam hasil password hanya ke pengelola rahasia/berkas private DBA, bukan panduan atau log. Jika akun sudah ada, jangan mengulang `CREATE USER` atau mereset password tanpa prosedur perubahan.
```sql
CREATE DATABASE IF NOT EXISTS arsip_vision CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER 'arsip_app'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
CREATE USER 'arsip_migrator'@'127.0.0.1' IDENTIFIED BY RANDOM PASSWORD;
GRANT SELECT, INSERT, UPDATE, DELETE ON arsip_vision.* TO 'arsip_app'@'127.0.0.1';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER, INDEX, REFERENCES ON arsip_vision.* TO 'arsip_migrator'@'127.0.0.1';
```
MySQL mengembalikan password hasil generate pada result set; gunakan terminal administrasi private dan mekanisme pencatatan yang disetujui. `FLUSH PRIVILEGES` tidak diperlukan setelah `CREATE USER`/`GRANT`. Jika DBA memakai policy/plugin berbeda, ikuti prosedurnya. [Referensi CREATE USER MySQL](https://dev.mysql.com/doc/refman/8.0/en/create-user.html).

Akun runtime tidak memerlukan hak global, `DROP`, `GRANT OPTION` atau akses tabel database lain. `CREATE` pada database terkait dibutuhkan migrator karena setup existing mengeluarkan `CREATE DATABASE IF NOT EXISTS` dan DDL tabel. Cocokkan grant dengan versi server aktual. Mode socket `localhost` dan TCP `127.0.0.1` dapat mencocokkan akun MySQL berbeda; contoh aplikasi ini menggunakan TCP loopback.

Isi `.env` milik aplikasi dengan akun **runtime**:
```dotenv
MYSQL_HOST=127.0.0.1
MYSQL_PORT=3306
MYSQL_DATABASE=arsip_vision
MYSQL_USER=arsip_app
MYSQL_PASSWORD=ISI_DARI_PENGELOLA_RAHASIA
```
Ganti placeholder password tersebut sebelum service dijalankan. Gunakan host lokal pada satu server. Koneksi MySQL remote/TLS belum dikonfigurasi otomatis oleh `get_connection`; bila topologi membutuhkan database remote, DBA/engineer harus menambahkan dan menguji TLS serta pembatasan jaringan sebelum menggunakan data nyata.

### 6.2 Backup sebelum migrasi

Hentikan UI dan kedua worker. Pada existing deployment, buat backup database-native dan original terlebih dahulu ketika seluruh penulis telah berhenti. Jangan mengandalkan snapshot JSON sebagai satu-satunya strategi disaster recovery. Lihat [bab backup](#16-backup-dan-pemulihan).

Migrasi aplikasi mengambil snapshot private seluruh tabel dan definisi schema sebelum DDL. Kegagalan snapshot menghentikan migrasi. DDL MySQL melakukan implicit commit sehingga rangkaian migrasi bukan satu transaksi yang dapat di-rollback penuh. Duplikat nomor boks/berkas lama membuat proses berhenti untuk rekonsiliasi; jangan menghapus record atau menomori ulang otomatis.

Dari shell akun aplikasi, masukkan password migrator tanpa menuliskannya pada command history:
```bash
cd /srv/arsip-vision
read -r -s -p 'Password MySQL migrator: ' ARSIP_MIGRATION_PASSWORD
printf '\n'
export MYSQL_USER=arsip_migrator
export MYSQL_PASSWORD="$ARSIP_MIGRATION_PASSWORD"
.venv/bin/python -m migrations.migrate --backup-dir /var/backups/arsip-vision/pre-migration
unset MYSQL_USER MYSQL_PASSWORD ARSIP_MIGRATION_PASSWORD
```
Variabel environment override `.env` hanya untuk proses migrasi ini. Setelah `unset`, proses baru kembali membaca akun runtime. Jangan menggunakan `set -x`, `env`, `printenv` atau logging shell pada sesi rahasia.

Verifikasi dengan akun runtime:
```bash
.venv/bin/python - <<'PY'
from modules.db_manager import get_connection
with get_connection() as conn, conn.cursor() as cur:
    cur.execute('SELECT version FROM schema_migrations ORDER BY version')
    print('Versi schema:', [r['version'] for r in cur.fetchall()])
    cur.execute('SELECT COUNT(*) AS n FROM arsip_siup')
    print('Jumlah record:', cur.fetchone()['n'])
PY
```
Schema sumber revisi 20 Desember harus memuat versi 4; lihat [upgrade dan rollback](RELIABILITY_2026.md). Bandingkan jumlah data lama sebelum/sesudah dan periksa constraints. Aplikasi tidak menjalankan migrasi otomatis saat login. Record lama berstatus `LEGACY_UNRECONCILED` memerlukan pemeriksaan SOP; draft lokal bukan bukti pernah terkirim ke Google Form. Migrasi versi 3 menambah state batch serta constraint nomor sementara secara non-destruktif. Jika nomor sementara existing bentrok, periksa snapshot dan lakukan rekonsiliasi, jangan menghapus record. Sesi baru memakai `BOX_BATCH`; sesi `PER_RECORD` existing tetap dipertahankan untuk recovery. Konversi ke batch hanya dilakukan melalui tindakan yang diotorisasi bila memenuhi syarat tanpa prepared/inflight attempts; histori confirmed dan nomor lama tetap. Jangan mengubah submission_mode langsung melalui SQL untuk melewati guard.

## 7. Ollama dan Gemma lokal

Pasang binary/runtime dari sumber Ollama yang disetujui. Contoh pemasangan resmi yang memisahkan unduh dan eksekusi:
```bash
ARSIP_INSTALL_DIR=$(mktemp -d)
chmod 700 "$ARSIP_INSTALL_DIR"
curl -fsSL https://ollama.com/install.sh -o "$ARSIP_INSTALL_DIR/install.sh"
less "$ARSIP_INSTALL_DIR/install.sh"
sudo env OLLAMA_VERSION=0.40.21 sh "$ARSIP_INSTALL_DIR/install.sh"
rm "$ARSIP_INSTALL_DIR/install.sh"
rmdir "$ARSIP_INSTALL_DIR"
unset ARSIP_INSTALL_DIR
```
Versi 0.40.21 adalah versi yang digunakan pada pengujian development, bukan janji versi paling baru/paling aman. Tinjau release/security update dan uji versi yang dipilih pada staging. Jangan mengeksekusi installer yang belum diperiksa atau menimpa instalasi Ollama instansi existing. Alternatif pemasangan manual dan pin versi ada pada [panduan resmi Linux Ollama](https://docs.ollama.com/linux).

Instalasi standar memakai `ollama.service` dan akun OS `ollama`. Periksa nama/binary aktual sebelum konfigurasi. Template `deploy/ollama.service` pada repository berisi path akun development; jangan menyalinnya langsung ke server lain.
```bash
sudo install -d -o ollama -g ollama -m 0700 /var/lib/ollama/models
sudo systemctl edit ollama.service
```
Isi drop-in berikut, lalu simpan:
```ini
[Service]
Environment="OLLAMA_HOST=127.0.0.1:11434"
Environment="OLLAMA_MODELS=/var/lib/ollama/models"
Environment="OLLAMA_NO_CLOUD=1"
Environment="OLLAMA_NUM_PARALLEL=1"
Environment="OLLAMA_MAX_LOADED_MODELS=1"
Environment="OLLAMA_MAX_QUEUE=4"
Environment="OLLAMA_CONTEXT_LENGTH=4096"
Environment="OLLAMA_KEEP_ALIVE=30m"
```
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now ollama.service
sudo systemctl restart ollama.service
ollama pull gemma4:e4b
ollama list
ollama --version
```
Tunggu endpoint siap bila CLI sesaat setelah start belum terhubung. Jangan menarik varian cloud atau mengganti model tanpa evaluasi. Unduh weights satu kali; pada operasi offline gunakan file model yang sudah ada. Semua inference aplikasi tetap menuju loopback. Simpan inventory model/digest/quantization dan versi Ollama. [Konfigurasi environment Ollama](https://docs.ollama.com/faq).

Profil client `.env` awal:
```dotenv
OLLAMA_HOST=http://127.0.0.1:11434
OLLAMA_MODEL=gemma4:e4b
OLLAMA_TIMEOUT=600
OLLAMA_MAX_RETRIES=0
OLLAMA_TEMPERATURE=0.0
OLLAMA_NUM_CTX=4096
OLLAMA_NUM_PREDICT=512
OLLAMA_NUM_THREADS=2
OLLAMA_KEEP_ALIVE=30m
OLLAMA_RELEVANT_TEXT_SELECTION=true
```
Uji kesehatan dari root project dengan akun aplikasi:
```bash
.venv/bin/python - <<'PY'
from modules.ai_client import get_ai_client
print(get_ai_client().health_check())
PY
```
Hasil harus menunjukkan `available=True`, model tepat, digest dan versi runtime. Port terbuka saja belum membuktikan model tersedia. Untuk uji inferensi awal gunakan teks sintetis atau gambar sintetis yang dibaca melalui tahap OCR; jangan memasukkan arsip nyata ke layanan cloud. Gemma tidak mendapat akses shell, SQL atau tool execution.

## 8. RapidOCR dan Gemma lokal serta operasi offline

Alur pembacaan tetap adalah **preprocessing → RapidOCR → teks OCR → Gemma lokal**. Gemma hanya menerima teks OCR, bukan gambar dokumen. Original tidak diubah. Uji menggunakan gambar sintetis dan halaman yang relevan; tulisan dokumen diperlakukan sebagai data, bukan instruksi. Jika OCR kosong/gagal atau AI tidak tersedia, field yang belum terbaca tetap kosong untuk input manual. Tidak ada pergantian metode otomatis. Hasil pengujian pendekatan lama tetap tersedia sebagai [evaluasi historis](TRAINING_EVALUATION.md), bukan petunjuk mengaktifkan mode lain.

Dua model ONNX lokal wajib tersedia agar tahap OCR dapat berjalan secara offline. Lakukan pemasangan model pada koneksi terkontrol, sebagai akun aplikasi:
```bash
cd /srv/arsip-vision
OCR_ENGINE=rapidocr OCR_ALLOW_DOWNLOAD=true .venv/bin/python - <<'PY'
from PIL import Image, ImageDraw
from modules.ocr_engine import run_ocr_with_metadata
im = Image.new('RGB', (1000, 500), 'white')
ImageDraw.Draw(im).text((30, 100), 'LOCAL OCR INSTALLATION TEST', fill='black', font_size=40)
text, engine = run_ocr_with_metadata(im)
print({'engine': engine, 'synthetic_text_recognized': bool(text.strip())})
PY
```
Pengaturan aplikasi memilih PP-OCRv5 mobile deteksi + recognizer English/Latin secara eksplisit, classifier tambahan nonaktif. Library RapidOCR mempunyai default berbeda antarversi; uji konfigurasi yang dipasang, bukan sekadar `import`. [API RapidOCR resmi](https://rapidai.github.io/RapidOCRDocs/main/install_usage/rapidocr/usage/).

Setelah file benar-benar tersedia, isi `.env` dengan path absolut:
```dotenv
OCR_ENGINE=rapidocr
OCR_ALLOW_DOWNLOAD=false
RAPIDOCR_MODEL_DIR=/srv/arsip-vision/.local/rapid_models
RAPIDOCR_MODEL_VERSION=PP-OCRv5
RAPIDOCR_MODEL_TYPE=mobile
RAPIDOCR_REC_LANG=en
RAPIDOCR_DET_MODEL_PATH=/srv/arsip-vision/.local/rapid_models/ch_PP-OCRv5_det_mobile.onnx
RAPIDOCR_REC_MODEL_PATH=/srv/arsip-vision/.local/rapid_models/en_PP-OCRv5_rec_mobile.onnx
OCR_CPU_THREADS=2
PROCESSING_WORKERS=1
PROCESSING_MAX_PENDING=120
PROCESSING_MAX_PER_USER=4
PROCESSING_LEASE_SECONDS=600
```
Periksa nama file aktual jika versi model berubah. Path yang kosong/salah pada mode offline menyebabkan error aman, bukan unduhan diam-diam. Restart worker setelah perubahan. Ulangi uji sintetis **tanpa** `OCR_ALLOW_DOWNLOAD=true` dan dengan internet terputus pada lingkungan uji. Jika OCR belum siap atau hasil OCR/AI kosong, periksa model/gambar dan gunakan input manual bila diperlukan. Job selesai tidak selalu berarti seluruh field sudah terbaca. Variabel pemilihan mode lama tidak diperlukan dan tidak dapat mengaktifkan metode alternatif.

Untuk server air-gapped, transfer dependency wheels yang cocok Python3.12/Linux/arsitektur, model Ollama, dua ONNX serta konfigurasi melalui media berizin. Verifikasi checksum dari sumber/paket yang telah disetujui dan uji restore/offline sebelum go-live. Jangan menyalin virtualenv development lintas mesin. Excel/database/form tidak perlu dijadikan data pelatihan model agar aplikasi berjalan.

## 9. Google Form dan browser pengiriman

### 9.1 Verifikasi field dan mapping

Saat internet tersedia:
```bash
cd /srv/arsip-vision
.venv/bin/python -m migrations.verify_google_form
```
Perintah membaca form publik dan memeriksa delapan entry terhadap `config/google_form.json`; tidak mengirim respons. Cache pilihan Petugas dibuat private pada `GOOGLE_FORM_OFFICERS_PATH` dari `.env`; environment operator yang sudah diekspor mengambil prioritas. Pada server tanpa koneksi saat pemasangan, transfer cache yang sudah diverifikasi bersama metadata tanggalnya, lalu verifikasi lagi sebelum mengaktifkan submission.

| Field Google Form | Sumber |
|---|---|
| Petugas | Mapping akun login, persis pilihan form |
| JENIS ARSIP / URAIAN INFORMASI | **Nama perusahaan**, tanpa tahun/alamat tambahan |
| ALAMAT | Alamat perusahaan yang telah diperiksa |
| TAHUN | Default sesi atau koreksi current document |
| TINGKAT PERKEMBANGAN | BAIK/RUSAK/SOBEK sesuai petugas |
| JUMLAH | 1 untuk satu hardfile, meskipun beberapa halaman |
| NOMOR BOKS | Identitas boks sesi |
| NOMOR BERKAS | Nomor sementara beku per hardfile; nomor resmi lokal difinalisasi setelah seluruh respons boks confirmed |

`FOLDER_ARSIP` hanya internal. Jangan membuat entry ID fiktif. Jika mapping berubah, hentikan pengiriman dan verifikasi bersama penanggung jawab; draft lokal tetap dapat disiapkan. Form saat ini menerima nomor boks angka; prefix lokal tidak dihapus diam-diam.

### 9.2 Chromium pada Ubuntu

Pasang browser terkelola Playwright agar tidak bergantung asumsi path paket Chromium/Snap Ubuntu. Dari akun sudo:
```bash
sudo /srv/arsip-vision/.venv/bin/python -m playwright install-deps chromium
sudo -u arsipvision -H /srv/arsip-vision/.venv/bin/python -m playwright install chromium
```
Periksa lokasi executable dengan akun yang akan menjalankan worker:
```bash
sudo -u arsipvision -H /srv/arsip-vision/.venv/bin/python - <<'PY'
from playwright.sync_api import sync_playwright
with sync_playwright() as p:
    print(p.chromium.executable_path)
PY
```
Masukkan hasil path absolut tersebut ke `GOOGLE_FORM_BROWSER_EXECUTABLE`. Browser aplikasi **tidak otomatis mencari** cache binary Playwright; mengosongkan path hanya mencari executable Chromium/Chrome pada `PATH`. Browser binary harus dapat dibaca/dijalankan oleh akun layanan. Library dan binary yang didukung dapat berubah setelah update; lakukan smoke test ulang sesuai [dokumentasi browser Playwright](https://playwright.dev/python/docs/browsers).
```dotenv
GOOGLE_FORM_OFFICERS_PATH=/srv/arsip-vision/.local/google_form_officers.json
GOOGLE_FORM_AUTO_TRANSPORT=browser
GOOGLE_FORM_BROWSER_ENABLED=false
GOOGLE_FORM_BROWSER_EXECUTABLE=ISI_PATH_ABSOLUT_DARI_PEMERIKSAAN
GOOGLE_FORM_BROWSER_TIMEOUT=30
GOOGLE_FORM_AUTO_ENABLED=false
```
Selesaikan pemeriksaan dengan konfigurasi nonaktif, jalankan pengujian pada form/fixture yang diizinkan, lalu administrator mengubah `GOOGLE_FORM_BROWSER_ENABLED=true` setelah go-live diotorisasi. Jangan menjalankan respons sintetis pada form produksi tanpa izin. Di workspace development fitur dapat sudah aktif dalam konfigurasi private; itu tidak berarti pengujian produksi sudah dilakukan.

Periksa readiness tanpa meluncurkan atau mengirim form:
```bash
.venv/bin/python - <<'PY'
from dotenv import load_dotenv
load_dotenv('.env')
from modules.browser_submission import BrowserFormClient
print(BrowserFormClient().available())
PY
```

### 9.3 Pengiriman baru dimulai setelah finalisasi boks

Petugas memeriksa satu hardfile, lalu memilih **Simpan Validasi dan Lanjut Hardfile**. Aksi ini menyimpan data lokal dan menyiapkan hardfile berikutnya; tidak membuka browser, tidak membuat job Form dan tidak menaikkan nomor resmi.

Setelah seluruh isi fisik boks didata dan semua record aktif valid, petugas mengonfirmasi kelengkapan fisik dan memilih **Finalisasi Data Boks**. Sistem membekukan data, urutan dan seluruh nomor sementara. Upload, koreksi, reorder dan reprocessing sesudah freeze ditolak. Petugas meninjau ringkasan lalu menekan **Kirim Boks ke Google Form** untuk membuat batch persisten.

Satu batch menghasilkan satu respons Google Form per hardfile secara berurutan. Worker membaca kembali delapan jawaban prefilled yang sudah dibekukan, lalu menekan Kirim bila semuanya sesuai. Tidak ada bulk response endpoint Google Forms yang diasumsikan tersedia. Browser memakai context baru tanpa profil Google pribadi; login/CAPTCHA tidak dilewati.

| State/konfirmasi | Makna dan tindakan |
|---|---|
| `COLLECTING` / record `VERIFIED` | Pendataan/validasi lokal; belum ada job pengiriman untuk sesi batch |
| `FINALIZED` / record `BATCH_READY` | Data/order/nomor sementara dibekukan; menunggu tindakan mulai batch |
| `SUBMITTING` / `AUTO_QUEUED` / `AUTO_SUBMITTING` | Batch berjalan; attempt disimpan sebelum network; nomor resmi batch belum final |
| `BROWSER_CONFIRMED` | Browser melihat konfirmasi form tujuan; ID respons API tidak tersedia |
| `NOT_SENT` / `SUBMISSION_FAILED` | Periksa alasan dan lakukan tindakan eksplisit; jangan mengubah data beku/nomor untuk retry |
| `RECONCILIATION` / `AUTO_UNCERTAIN` | Klik mungkin diterima; tidak ada retry otomatis sampai diperiksa |
| `OFFICER_CONFIRMED` | Petugas menyatakan telah memeriksa keberhasilan; bukan receipt API |
| `FINALIZING` | Semua respons boks confirmed; nomor resmi diselesaikan atomik lalu folder/Excel disiapkan |
| `READY_TO_CLOSE` | Nomor dan rekap READY; petugas boleh menutup sesi |
| `CLOSED` / `COMPLETED` | Sesi selesai |

Record berikut dalam boks sama tidak melewati head yang uncertain. Boks lain yang memenuhi syarat tetap dapat memperoleh giliran. Hanya record yang **dipastikan belum terkirim** boleh diantrekan ulang secara eksplisit, dengan nomor sementara yang sama; confirmed tidak dikirim ulang. UI harus membedakan hitungan tervalidasi dan terkonfirmasi.

UUID/hash outbox, unique constraint dan transaksi mencegah klik ganda/ulang lokal. Receipt dipersist sebelum finalisasi lokal. Sebagian receipt tersimpan belum berarti nomor resmi seluruh batch telah ditetapkan: finalisasi seluruh nomor terjadi setelah semua respons boks confirmed. Excel/storage gagal sesudahnya tidak menghapus receipt/nomor dan tidak mengirim ulang Form; retry hanya penyelesaian output.

Tanpa akses owner/editor, tidak ada API lookup yang membuktikan status remote ambigu. Petugas memeriksa bukti dengan penanggung jawab dan mencatat hasil rekonsiliasi. Jangan menaikkan nomor atau menandai confirmed hanya untuk melewati masalah. Struktur/pesan Google berubah dapat mengakibatkan kegagalan tertutup atau uncertainty.

Transport Apps Script tetap **nonaktif** karena akses owner/editor belum tersedia. Jangan menambahkan direct POST ke endpoint tidak terdokumentasi atau menganggap Google Forms REST API menyediakan create response. [Alur batch dan pemulihan](BOX_BATCH_WORKFLOW.md) adalah aturan operasional utama; [modul browser](BROWSER_SUBMISSION.md) dan [transport owner opsional](AUTOMATIC_SUBMISSION.md) menjelaskan transportnya.

## 10. Administrator dan paket akun Petugas

### 10.1 Administrator pertama

Bootstrap hanya untuk database tanpa akun. Pada existing database gunakan administrator yang sah; jangan membuat admin kedua melalui bypass bootstrap. Dari akun OS aplikasi:
```bash
cd /srv/arsip-vision
.venv/bin/python -c '
import getpass
import os
from modules.auth_manager import bootstrap_admin_from_env
os.environ["ARSIP_BOOTSTRAP_USERNAME"] = input("Username administrator: ").strip()
os.environ["ARSIP_BOOTSTRAP_FULL_NAME"] = input("Nama administrator: ").strip()
os.environ["ARSIP_BOOTSTRAP_PASSWORD"] = getpass.getpass("Password sementara unik (minimal 12 karakter): ")
ok, message = bootstrap_admin_from_env()
print(message)
raise SystemExit(0 if ok else 1)
'
```
Password tidak ada pada argumen/history atau dokumen. Proses berakhir tanpa meninggalkan variabel bootstrap pada shell. Login pertama wajib mengganti password; perubahan password mencabut sesi sehingga pengguna login ulang. Aktifkan TOTP untuk administrator sesuai kebijakan. Tidak ada default password produksi.

Cari **ID database** admin, bukan nomor identitas pegawai:
```bash
.venv/bin/python - <<'PY'
from modules.db_manager import get_connection
with get_connection() as conn, conn.cursor() as cur:
    cur.execute("SELECT id,username FROM users WHERE role='admin' AND is_active=1")
    for row in cur.fetchall():
        print(row['id'], row['username'])
PY
```

### 10.2 Berkas akun yang disiapkan

Paket private dipersiapkan dari pilihan Petugas yang terverifikasi. Username menggunakan nama yang aman; full name tampilan tidak memuat nomor identitas pegawai. Mapping Google menyimpan pilihan aslinya secara persis agar jawaban diterima form. Jangan menyederhanakan mapping menjadi nama tampilan jika pilihan form mengandung suffix/identifier.

| Berkas | Fungsi |
|---|---|
| `.local/provisioning/petugas-google-form/accounts.json` | Data impor dengan password hash dan mapping exact; tetap private |
| `.local/provisioning/petugas-google-form/credentials.md` | Nama, username dan password sementara unik untuk pembagian secara terbatas |
| `.local/provisioning/petugas-google-form/officer_accounts.sql` | Alternatif SQL privat dari paket akun yang sama, tanpa password plaintext |
| `.local/provisioning/petugas-google-form/apply-receipt.json` | Receipt akun baru/dilewati dan target impor; periksa sebelum membagikan credential |

Tidak ada password plaintext di source, `.env.example`, guidebook, audit log atau jawaban umum. Transfer paket lewat media/jalur terenkripsi yang disetujui, verifikasi checksum dan terapkan owner akun aplikasi, folder `0700`, file `0600`. Paket mengandung seluruh pilihan form dan hanya diberikan kepada admin/operator provisioning berwenang.

Jika paket yang disiapkan sudah dipindahkan dari workspace, **gunakan paket itu**, jangan menghasilkan password baru tanpa alasan. Untuk membuat paket baru saat diperlukan pada lingkungan yang memiliki cache pilihan terverifikasi:
```bash
.venv/bin/python -m scripts.provision_officers prepare --output-dir .local/provisioning/petugas-google-form
```
Perintah menolak menimpa paket existing. Pembuatan paket tidak membuat user di database; password pada paket belum dapat dipakai sebelum apply berhasil.

### 10.3 Impor ke database deployment

Pastikan `.env` menunjuk database instansi yang benar dan bukan database disposable `_test`. Hentikan UI dan worker saat provisioning awal, verifikasi cache form dan simpan snapshot. Gunakan ID admin aktif sebenarnya, bukan asumsi ID 1:
```bash
read -r -p 'ID database administrator aktif: ' ARSIP_ADMIN_ID
.venv/bin/python -m scripts.provision_officers apply .local/provisioning/petugas-google-form/accounts.json --admin-id "$ARSIP_ADMIN_ID" --backup-dir .local/backups/provisioning
unset ARSIP_ADMIN_ID
```
Importer memvalidasi admin, format dan mapping, mengambil snapshot users sebelum perubahan, menambahkan audit pada transaksi impor dan menggunakan lock untuk mencegah impor bersamaan. Pengulangan mempertahankan akun dan password yang telah tersedia. Konflik username/mapping harus diselesaikan admin; jangan mereset atau menggandakan akun secara diam-diam.

Periksa receipt dari apply. Status `CREATED` berarti akun baru memakai hash paket. `ALREADY_PROVISIONED` berarti hash paket yang sama masih terpasang dari apply sebelumnya. Hanya dua status itu yang mengonfirmasi password sementara paket masih terkait akun. Status `EXISTING_ACCOUNT` atau `EXISTING_INACTIVE` mempertahankan password sebelumnya; jangan membagikan password paket sebagai password yang berlaku untuk akun tersebut, termasuk bila pernah diubah petugas. Akun nonaktif/role berubah membutuhkan keputusan admin, bukan reaktivasi otomatis. Pembuatan password paket tidak dapat membaca password lama yang disimpan sebagai hash.

Seluruh **37 pilihan Petugas** yang diberikan pengguna telah dicocokkan persis dengan form. Paket tetap memuat 40 pilihan terverifikasi; tiga pilihan lainnya dipertahankan. Mapping tersimpan pada `users.google_form_officer`, sedangkan nama tampilan tidak memuat nomor identitas pegawai. Tidak perlu mengganti nama database atau membuat kolom akun duplikat.

Jika DBA membutuhkan script SQL, `officer_accounts.sql` sudah tersedia dari paket yang sama. Ekspor di lokasi lain dengan `python -m scripts.provision_officers export-sql PATH_ACCOUNTS_JSON --output PATH_SQL`. Impor SQL memerlukan backup native, admin aktif melalui `@arsip_officer_admin_id`, database yang telah dimigrasi dan koneksi batch baru yang berhenti pada error tanpa `--force`. SQL hanya mengaitkan mapping kosong bila username serta nama cocok persis; password/role/status/nama existing tetap. Receipt `PACKAGE_PASSWORD_MATCHES` berbeda dari `EXISTING_ACCOUNT`/`EXISTING_INACTIVE`. [Prosedur SQL lengkap dan status hasil](OFFICER_MAPPING_AND_NUMBERING.md#alternatif-sql-untuk-dba). Simpan SQL dan outputnya privat; literal hex bukan enkripsi. Importer Python tetap menyediakan snapshot users otomatis yang tidak dibuat oleh SQL native.

### 10.4 Pembagian dan login pertama

Berikan setiap petugas hanya username/password miliknya melalui kanal private. Jangan membagikan tabel lengkap ke seluruh petugas, spreadsheet publik atau grup chat umum. Petugas login, mengganti password sementara dengan frasa unik, lalu login ulang. Pemetaan Petugas mengikuti akun sehingga tidak dipilih ulang pada setiap hardfile. Uji satu akun yang berizin tanpa mengirim form produksi untuk memastikan tampilan nama dan mapping tepat.

Simpan master credential hanya selama masa distribusi sesuai kebijakan, kemudian keluarkan dari lokasi aplikasi setelah seluruh password diganti dan pindahkan/hapus dengan prosedur retensi yang sah. Jangan menghapus bukti pemetaan/audit yang masih dibutuhkan. Kehilangan password ditangani admin melalui Pengaturan/reset; reset mencabut sesi dan mewajibkan perubahan lagi. Perubahan nama/mapping akun tidak boleh mengubah snapshot arsip historis terkonfirmasi.

## 11. Service produksi dengan systemd

Gunakan service terpisah agar UI, worker AI dan worker Form dapat dipantau/restart sendiri. Jangan menjalankan launcher `scripts.run_local` bersamaan dengan service-service ini; itu akan membuat proses worker/UI tambahan. Semua unit berikut menggunakan account, directory dan `.env` yang sama.

Buat `/etc/systemd/system/arsip-vision-ui.service` sebagai akun sudo:
```ini
[Unit]
Description=Arsip Vision Streamlit UI
After=network-online.target mysql.service ollama.service
Wants=network-online.target
[Service]
Type=simple
User=arsipvision
Group=arsipvision
WorkingDirectory=/srv/arsip-vision
EnvironmentFile=/srv/arsip-vision/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/srv/arsip-vision/.venv/bin/python -m streamlit run app.py --server.address=127.0.0.1 --server.port=8501 --server.headless=true
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
TimeoutStopSec=45
[Install]
WantedBy=multi-user.target
```
Buat `/etc/systemd/system/arsip-vision-ai.service`:
```ini
[Unit]
Description=Arsip Vision local OCR and AI worker
After=network-online.target mysql.service ollama.service
Wants=network-online.target
[Service]
Type=simple
User=arsipvision
Group=arsipvision
WorkingDirectory=/srv/arsip-vision
EnvironmentFile=/srv/arsip-vision/.env
Environment=PYTHONUNBUFFERED=1
Environment=PROCESSING_CPU_THREADS=2
Environment=OMP_NUM_THREADS=2
Environment=MKL_NUM_THREADS=2
Environment=OPENBLAS_NUM_THREADS=2
ExecStart=/srv/arsip-vision/.venv/bin/python -m modules.processing_worker
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
TimeoutStopSec=660
[Install]
WantedBy=multi-user.target
```
Buat `/etc/systemd/system/arsip-vision-form.service`:
```ini
[Unit]
Description=Arsip Vision verified Google Form outbox worker
After=network-online.target mysql.service
Wants=network-online.target
[Service]
Type=simple
User=arsipvision
Group=arsipvision
WorkingDirectory=/srv/arsip-vision
EnvironmentFile=/srv/arsip-vision/.env
Environment=PYTHONUNBUFFERED=1
ExecStart=/srv/arsip-vision/.venv/bin/python -m modules.form_worker
Restart=on-failure
RestartSec=5
UMask=0077
NoNewPrivileges=true
PrivateTmp=true
TimeoutStopSec=180
[Install]
WantedBy=multi-user.target
```
`After` mengatur urutan startup, bukan bukti service/model/schema sehat. Health/readiness tetap diperiksa. Unit Form tidak menjalankan external call jika tidak ada job terverifikasi, tetapi jangan mengaktifkannya pada staging dengan salinan antrean produksi. Chromium harus diuji sebagai akun non-root pada server tersebut; jika AppArmor/dependency mencegah launch, perbaiki policy/paket secara terbatas. Jangan menjalankan worker sebagai root atau mematikan proteksi OS secara global sebagai jalan pintas; tinjau konfigurasi isolasi Chromium/Playwright pada versi yang dipasang sesuai kebijakan instansi.

Validasi syntax unit baru dan mulai layanan setelah database/model/mapping siap:
```bash
sudo systemd-analyze verify /etc/systemd/system/arsip-vision-ui.service /etc/systemd/system/arsip-vision-ai.service /etc/systemd/system/arsip-vision-form.service
sudo systemctl daemon-reload
sudo systemctl enable --now arsip-vision-ui.service arsip-vision-ai.service
```
Aktifkan worker Form hanya setelah transport dan otorisasi deployment diperiksa:
```bash
sudo systemctl enable --now arsip-vision-form.service
sudo systemctl is-active arsip-vision-ui.service arsip-vision-ai.service arsip-vision-form.service
```
Restart diperlukan setelah perubahan `.env`; `daemon-reload` diperlukan bila file unit/drop-in berubah. Inference AI dapat diselesaikan ulang melalui lease jika proses terputus. Pengiriman Form yang terputus menjadi uncertain dan tidak diulang otomatis; waktu tunggu stop tidak menggantikan rekonsiliasi. Untuk maintenance, hentikan akses masuk, tunggu job aktif sebisa mungkin, lalu stop worker.

## 12. HTTPS, reverse proxy dan firewall

### 12.1 TLS yang dipercaya perangkat

Sediakan domain DNS internal nyata dan sertifikat dari CA yang dipercaya perangkat petugas. `arsip.internal.example` berikut hanyalah contoh yang harus diganti. Internal CA perlu diinstal pada trust store desktop/ponsel. Sertifikat self-signed yang tidak dipercaya dapat mengganggu login/kamera; jangan meminta petugas mematikan pemeriksaan keamanan browser.

Streamlit menyarankan TLS termination pada reverse proxy untuk self-hosted production. [Panduan HTTPS Streamlit](https://docs.streamlit.io/develop/concepts/configuration/https-support). Akses kamera browser membutuhkan secure context, umumnya HTTPS; HTTP ke alamat IP LAN bukan pengganti HTTPS untuk kamera ponsel. [MDN getUserMedia](https://developer.mozilla.org/en-US/docs/Web/API/MediaDevices/getUserMedia).

Pada deployment, ganti bagian `[browser]` pada `/srv/arsip-vision/.streamlit/config.toml` agar URL eksternal dinyatakan jelas; jangan membuat section `[browser]` duplikat:
```toml
[browser]
serverAddress = "arsip.internal.example"
serverPort = 443
gatherUsageStats = false
```
Ganti hostname contoh dengan DNS sebenarnya. Pertahankan bagian `[server]` existing: `address = "127.0.0.1"`, `enableCORS = true`, `enableXsrfProtection = true` dan `maxUploadSize = 25`. Restart UI setelah perubahan. Host yang diteruskan proxy mendukung pemeriksaan same-origin; pengaturan URL eksternal ini bukan klaim adanya kegagalan CORS yang telah dibuktikan. Jangan mengubah konfigurasi development global hanya untuk menyesuaikan hostname produksi.

Buat `/etc/nginx/sites-available/arsip-vision` setelah file sertifikat sebenarnya disiapkan pada path yang ditentukan:
```nginx
map $http_upgrade $arsip_connection_upgrade {
    default upgrade;
    '' close;
}
server {
    listen 80;
    server_name arsip.internal.example;
    return 301 https://$host$request_uri;
}
server {
    listen 443 ssl;
    server_name arsip.internal.example;
    ssl_certificate /etc/ssl/arsip-vision/fullchain.pem;
    ssl_certificate_key /etc/ssl/arsip-vision/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;
    client_max_body_size 110m;
    access_log off;
    location / {
        proxy_pass http://127.0.0.1:8501;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $arsip_connection_upgrade;
        proxy_read_timeout 3600s;
        proxy_send_timeout 3600s;
        proxy_buffering off;
    }
}
```
Header `Upgrade`/`Connection` diteruskan untuk WebSocket; pola ini mengikuti [dokumentasi Nginx WebSocket](https://nginx.org/en/docs/http/websocket.html). Batas proxy mendukung total upload batch 100 MB; validasi aplikasi tetap membatasi individual file 25 MB dan ukuran/dimensi/halaman. Nilai ini tidak meniadakan backpressure atau batas RAM.
```bash
sudo ln -s /etc/nginx/sites-available/arsip-vision /etc/nginx/sites-enabled/arsip-vision
sudo nginx -t
sudo systemctl reload nginx
```
Jangan mengulang `ln` bila link sudah ada; periksa tujuan terlebih dahulu. Jangan menghapus default/vhost milik aplikasi lain. Private key sertifikat harus mengikuti permission yang disyaratkan administrator TLS; jangan menaruhnya dalam source project. Atur rotasi log/error Nginx sesuai retensi dan pastikan query metadata/private tidak direkam. CORS dan XSRF Streamlit tetap aktif; jangan menonaktifkannya untuk menutupi konfigurasi proxy yang salah.

### 12.2 Firewall LAN

Contoh subnet `192.168.10.0/24` harus diganti jaringan petugas/admin sebenarnya. Sebelum mengaktifkan firewall dari SSH, pastikan port/subnet SSH yang digunakan sudah diizinkan dan console recovery tersedia:
```bash
sudo ufw allow from 192.168.10.0/24 to any port 22 proto tcp
sudo ufw allow from 192.168.10.0/24 to any port 443 proto tcp
sudo ufw allow from 192.168.10.0/24 to any port 80 proto tcp
sudo ufw status verbose
```
Aktifkan UFW hanya setelah aturan existing dan akses remote diperiksa:
```bash
sudo ufw enable
sudo ufw status verbose
```
Jangan membuka port `3306`, `8501` atau `11434` ke LAN/internet. Periksa juga firewall IPv6 dan router/VPN agar tidak ada jalur terbuka lain. Jika SSH memakai port khusus, sesuaikan sebelum enable. [Panduan firewall Ubuntu](https://ubuntu.com/server/docs/how-to/security/firewalls/).

## 13. Pemeriksaan sebelum go-live

Jalankan sebagai akun aplikasi untuk probe yang membaca `.env`, dan sebagai admin OS untuk systemd/network:
```bash
curl --fail http://127.0.0.1:8501/_stcore/health
sudo ss -ltnp
sudo systemctl is-active mysql.service ollama.service arsip-vision-ui.service arsip-vision-ai.service arsip-vision-form.service
```
Health HTTP Streamlit tidak menguji MySQL, model atau worker. Periksa probe schema/AI/browser dari bab sebelumnya, status worker pada aplikasi, permission direktori dan original. Koneksi loopback diharapkan untuk port database/UI/Ollama. Browser petugas harus mengakses domain HTTPS yang dipercaya dan WebSocket tersambung, bukan hanya halaman HTML berhasil dimuat.

Daftar penerimaan:

- [ ] Versi OS/Python/paket/Ollama/model/digest dan CPU aktual dicatat.
- [ ] MySQL runtime memakai akun terbatas; schema versi 4 dan data existing konsisten.
- [ ] Snapshot pra-migrasi serta backup database+original dapat diakses operator pemulihan.
- [ ] Administrator dapat login, mengganti password sementara, memakai TOTP bila diaktifkan.
- [ ] Apply akun mempunyai receipt; mapping dan password awal hanya dibagikan kepada penerima yang benar.
- [ ] Login petugas menampilkan nama tanpa nomor identitas dan mengikuti pilihan Petugas form yang tepat.
- [ ] RapidOCR + Gemma lulus uji sintetis offline: OCR membaca gambar, Gemma hanya menerima teks, tidak ada panggilan AI cloud atau pilihan metode lain; kegagalan menyediakan input manual.
- [ ] Original tersimpan, beberapa halaman/group hardfile sesuai, koreksi bertahan setelah rerun/restart.
- [ ] Satu boks tidak dapat dikerjakan petugas lain tanpa reassignment sah.
- [ ] Validasi satu hardfile langsung menyiapkan hardfile berikutnya tanpa job Form; progress validated/confirmed terpisah.
- [ ] Freeze ditolak bila record belum valid, lalu data/urutan/nomor sementara terkunci; klik berulang idempotent.
- [ ] Nomor resmi batch tetap belum ditetapkan sampai seluruh respons boks confirmed; finalisasi semua nomor atomik.
- [ ] Urutan own-box berhenti pada uncertain, boks lain tetap mendapat giliran; retry hanya yang dipastikan belum terkirim.
- [ ] Excel/folder gagal dapat diulang tanpa respons kedua; penutupan menunggu recap READY.
- [ ] Google Form otomatis diuji pada test form yang disetujui; tidak mengirim respons sintetis ke produksi.
- [ ] Timeout sesudah klik menghasilkan uncertainty, tanpa pengiriman ulang otomatis.
- [ ] Backup/restore latihan terpisah lulus, termasuk review wajib sesi aktif, quarantine frozen unconfirmed/outbox, path rekap dan larangan autopost dari backup stale.
- [ ] HTTPS/kamera/zoom/upload desktop dan ponsel diuji petugas.
- [ ] Reboot terjadwal server diuji; layanan kembali aktif dan sesi/draft dapat dilanjutkan.

Tandai hasil aktual, bukti tanpa data sensitif, penguji dan tanggal. Langkah yang belum dijalankan tetap berstatus belum diuji. Daftar UAT terperinci tersedia pada [UAT](UAT.md).

## 14. Panduan kerja petugas

1. Buka HTTPS internal dan login dengan akun pribadi. Ganti password sementara/TOTP bila diminta.
2. Mulai atau lanjutkan sesi boks. Isi nomor boks, tahun default, estimasi opsional dan preset kondisi. Nama/mapping Petugas mengikuti akun.
3. Upload hardfile; kelompokkan beberapa foto/halaman dari hardfile sama menjadi satu record, jumlah 1.
4. Upload/kamera otomatis menyimpan draft dan intent pembacaan. Jika antrean penuh, jadwal tetap persisten dan dilanjutkan otomatis. **Proses Ulang** serta penyesuaian halaman/gambar tersedia bila diperlukan. Original tetap disimpan tanpa perubahan.
5. Bandingkan hasil dengan original. Periksa nama perusahaan sebagai subjek, alamat usaha, tahun dan BAIK/RUSAK/SOBEK; koreksi dari bagian yang dapat dibaca.
6. Centang pemeriksaan, lalu **Simpan Validasi dan Lanjut Hardfile**. Record tersimpan VERIFIED dan workspace siap berikutnya; tidak ada pengiriman Form atau nomor resmi yang maju.
7. Ulangi sampai semua hardfile selesai. Tahun individual berbeda tidak mengubah default sesi; nama/alamat/preview sebelumnya tidak terbawa.
8. Periksa seluruh record yang belum valid dan urutannya, centang kelengkapan fisik, lalu **Finalisasi Data Boks**. Data/order/nomor sementara dibekukan; tidak boleh ditambah atau diedit setelahnya.
9. Tinjau ringkasan dan **Kirim Boks ke Google Form**. Satu hardfile dikirim sebagai satu respons; worker mengirim urut dan menyimpan receipt.
10. Jika ada uncertainty, periksa bukti. Konfirmasikan yang sudah terkirim atau tandai yang dipastikan belum terkirim untuk retry eksplisit dengan nomor sama. Jangan mengirim ulang unknown.
11. Setelah seluruh respons confirmed, tunggu finalisasi nomor/folder/Excel. Bila output gagal, **Coba Lagi Rekap Boks**, tanpa mengirim ulang form.
12. Unduh/periksa rekap yang READY lalu **Tutup Sesi Boks**. Periksa identitas/default untuk boks berikutnya.

Nomor boks diisi **manual berdasarkan alokasi fisik**; field awal selalu kosong. Nomor bersifat acak, leading zero/prefix tetap dan tidak ada saran boks + 1 atau distribusi otomatis. Tiap boks baru memulai nomor berkas dari **1**; override di atas 1 ditolak bila belum mempunyai arsip lama. Boks existing memakai nomor lanjutan hasil rekonsiliasi. Database mencegah boks aktif dipakai petugas kedua. Estimasi 60–80 tidak memicu pergantian boks otomatis. Petugas dapat menuntaskan pendataan/validasi lokal tanpa internet; batch Google menunggu internet dan tindakan mulai. Sesi baru tetap satu boks aktif per penanggung jawab.

Sesi PER_RECORD existing ditangani sebagai recovery alur lama. Jangan mengonversi attempt yang belum pasti menjadi batch atau mengirimnya ulang. Riwayat officer/nilai final yang sudah tersimpan tidak diubah oleh login petugas lain. [Panduan petugas lengkap](USER_GUIDE.md).

## 15. Operasional harian dan pemantauan

### Awal dan akhir shift

Operator memeriksa service, kesehatan model/database, ruang disk, status backup, jumlah pending/uncertain dan tanggal cache form. Administrator memeriksa akun nonaktif/reassignment yang belum selesai. Jangan menampilkan password, isi OCR atau nomor identitas pada dashboard umum.

Pada akhir shift, petugas menyimpan koreksi/validasi, menjeda sesi yang masih dikumpulkan atau logout, serta mencatat tahap batch dan unresolved submissions. Data yang telah dibekukan tidak dibuka ulang hanya karena pergantian shift. Session token login memiliki masa berlaku; login ulang dapat diminta setelah refresh/restart, tetapi sesi boks tetap tersimpan. Jangan mengartikan logout sebagai selesainya boks.

### Pemantauan sistem

```bash
free -h
df -h
ollama ps
sudo systemctl status arsip-vision-ai.service --no-pager
sudo journalctl -u arsip-vision-ai.service --since '30 minutes ago' --no-pager
sudo journalctl -u arsip-vision-form.service --since '30 minutes ago' --no-pager
```
Log hanya boleh dibaca admin berwenang. Jangan membagikan log mentah; redaksi path/metadata sensitif sebelum membuat tiket. Jangan mengaktifkan request-body logging, URL prefilled logging, analytics eksternal atau screenshot browser untuk debugging arsip produksi.

Pantau antrean AI dan antrean Form secara terpisah: jumlah tervalidasi, confirmed, stage boks, durasi layanan, wait p50/p95, CPU/RAM/swap, disk, kegagalan OCR/Gemma, uncertainty dan recap FAILED. Durasi OCR dan inferensi Gemma harus diukur terpisah serta bersama-sama pada workload aktual. Kecepatan enqueue bukan kecepatan AI. Jika backlog tumbuh terus, ukur kapasitas dan pola kedatangan; jangan menaikkan worker menjadi 30. Preprocessing berlebihan, pemrosesan ulang yang tidak perlu dan model/context paralel dapat menambah beban.

Tetapkan jadwal backup/restore drill, retensi audit/log, pemeriksaan akun dan patch OS/dependency. Hindari menghapus draft/original sebagai cara mengatasi disk penuh; tambah kapasitas/arsipkan menurut SOP dan verifikasi backup terlebih dahulu.

## 16. Backup dan pemulihan

### 16.1 Isi backup dan batas implementasi

Backup ZIP aplikasi memuat users, sesi boks, arsip, peminjaman, audit, antrean AI, outbox form, original serta rekap yang tersedia. Token login tidak dipulihkan. ZIP berisi hash password/mapping dan tetap sensitif. ZIP **tidak terenkripsi otomatis**; simpan pada media terenkripsi dan akses terbatas.

Batas penting implementasi sekarang: backup dibangun dalam RAM dan restore menolak total hasil unpack **di atas 2 GiB**. Arsip produksi dapat melewati ukuran ini. Untuk data besar, gunakan backup database-native dan snapshot/salinan konsisten filesystem oleh DBA, ditambah latihan pemulihan; jangan menganggap ZIP kecil membuktikan pemulihan seluruh koleksi besar.

Backup ZIP juga bukan backup seluruh mesin. Simpan terpisah source/release, versi dependency, `.env`, cache mapping petugas, sertifikat/CA, unit systemd/Nginx dan konfigurasi/model yang diperlukan. Password sementara yang masih perlu didistribusikan dikelola terpisah dengan retensi lebih ketat. Salinan di disk server yang sama tidak cukup sebagai disaster recovery.

### 16.2 Backup ZIP operasional yang masih dalam batas

Umumkan maintenance, hentikan input baru dan tunggu operasi aktif. Hentikan UI dan kedua worker; service Form yang terputus mungkin telah mengirim, sehingga status unresolved harus dicatat sebelum restart.
```bash
sudo systemctl stop arsip-vision-ui.service arsip-vision-ai.service arsip-vision-form.service
```
Dari akun OS aplikasi/root project, gunakan ID admin aktif yang benar dan path backup baru. `--revoke-sessions` mencabut login agar backup konsisten:
```bash
read -r -p 'ID database administrator aktif: ' ARSIP_ADMIN_ID
ARSIP_MAINTENANCE=true .venv/bin/python -m migrations.backup create /var/backups/arsip-vision/backup-YYYYMMDDTHHMMSS.zip --admin-id "$ARSIP_ADMIN_ID" --revoke-sessions
unset ARSIP_ADMIN_ID
```
Ganti timestamp contoh dengan waktu aktual; perintah menolak overwrite file existing. Periksa hasil exit code, ukuran, checksum dan salin ke media backup terpisah dengan akses terbatas. `.env` tetap `ARSIP_MAINTENANCE=false` untuk operasi normal; override pada command hanya berlaku pada command tersebut.

Jangan memulai lagi writer sebelum salinan konsisten seluruh komponen selesai. Setelah backup diverifikasi, sebagai admin OS:
```bash
sudo systemctl start arsip-vision-ai.service arsip-vision-ui.service
sudo systemctl start arsip-vision-form.service
```
Periksa state boks, nomor sementara/resmi, receipt dan hasil rekonsiliasi sebelum membuka kembali akses petugas. Restart service biasa berbeda dari restore backup: restore memerlukan review khusus untuk menghindari replay snapshot stale.

### 16.3 Backup database-native untuk ukuran besar

DBA memakai tool MySQL dan credential store yang disetujui, misalnya login path private; jangan menaruh password dalam argumen `--password=...`. Saat seluruh writer berhenti, buat logical backup schema/data beserta pengaturan penting dan salinan `storage_arsip`, `.env`/mapping/config private yang konsisten. Contoh setelah `mysql_config_editor` dikonfigurasi secara private oleh DBA:
```bash
mysqldump --login-path=arsip_backup --single-transaction --routines --triggers --events --no-tablespaces --result-file=/lokasi-private/arsip-YYYYMMDD.sql arsip_vision
```
Tool/version/privilege harus sesuai server. Lokasi tersebut harus private dan punya ruang cukup. Salinan original disertai checksum; jangan memindahkan atau menghapus sumber selama backup. Kunci database saja tidak membuat filesystem snapshot konsisten bila worker masih menulis. Uji restore database dan filesystem bersama pada mesin terpisah; dokumentasikan urutan pemulihan, RPO/RTO dan jumlah record/file.

### 16.4 Restore ZIP ke lingkungan kosong

Restore bukan tindakan untuk menimpa database live. Siapkan direktori deployment pemulihan dan **database kosong yang sudah dimigrasi**. Jangan bootstrap admin/import akun pada database tujuan sebelum restore karena target harus kosong. `.env` recovery menunjuk database recovery, bukan produksi, dan storage/output belum berisi file. Worker Form tetap **berhenti** untuk mencegah respons eksternal dari salinan data.

Dari root project recovery:
```bash
ARSIP_MAINTENANCE=true .venv/bin/python -m migrations.backup restore /lokasi-private/backup-yang-diverifikasi.zip
```
Restore memeriksa checksum/path dan menolak overwrite. Lokasi original serta `recap_path` disesuaikan ke root storage recovery bila metadata mendukungnya. Token login dicabut. Pekerjaan AI RUNNING dapat dipulihkan sebagai QUEUED; hal itu bukan izin mengirim Google Form.

Sesi aktif hasil restore ditandai `restore_review_required=1`; worker pengiriman dan penutupan boks ditahan sampai petugas/administrator melakukan review eksplisit dengan alasan tercatat. Snapshot backup dapat lebih tua daripada respons yang sudah diterima Google setelah backup dibuat. Karena itu frozen records yang belum confirmed serta outbox QUEUED/RUNNING dikarantina menjadi uncertain, bukan langsung dijalankan ulang. Review sesi tidak otomatis membuktikan semua record belum terkirim: rekonsiliasi per record tetap diperlukan. Hanya record yang dipastikan belum terkirim boleh retry eksplisit dengan nomor sementara beku yang sama.

Jika file rekap hilang, path tidak tersedia atau lease output lama perlu dipulihkan, selesaikan output melalui FINALIZING/recap FAILED dan tindakan retry rekap. Jangan mengirim ulang respons untuk membangun file Excel. Worker Form tetap berhenti pada lingkungan latihan sampai seluruh status snapshot dan rencana rekonsiliasi dipahami.

Periksa users/sesi/nomor berikut, jumlah record, distribusi status, SHA-256 original, Excel dan unresolved submissions. Uji login serta akses dokumen secara offline tanpa mengirim Google Form. Catat hasil, kemudian operator yang berwenang memutuskan switch ke lingkungan pemulihan. Snapshot JSON pra-migrasi bukan input untuk perintah restore ZIP; pemulihan schema snapshot dilakukan DBA dengan prosedur terpisah.

## 17. Pembaruan, restart dan rollback

Lakukan update pada maintenance window setelah staging menerima release yang sama. Simpan source/dependency/config versi sebelumnya dan backup konsisten data. Workspace development saat ini tidak mempunyai metadata Git; gunakan checksum/label paket release jika tidak ada commit ID, dan jangan mengklaim commit yang tidak tersedia.

Urutan update:

1. Catat daftar pending/uncertain; hentikan input baru, tunggu job aktif dan stop UI/worker.
2. Buat backup database+original/config dan verifikasi dapat dibaca.
3. Terapkan source release yang sudah ditinjau tanpa menimpa `.env`, `.local` atau `storage_arsip`.
4. Bangun virtualenv baru/staging dengan dependency versi yang diuji; periksa `pip check`, compile/lint/tests pada environment uji. Jangan menjalankan suite SQL terhadap database produksi.
5. Bila schema berubah, jalankan migration dengan kredensial migrator, snapshot dan rencana pemulihan DBA.
6. Uji model/cache/browser, mapping, ownership dan unit configuration. Update Playwright dapat memerlukan browser binary baru/path baru.
7. Mulai AI/UI, periksa health dan UAT lokal. Mulai worker Form hanya setelah outbox ditinjau agar tidak memicu pengiriman yang tidak diinginkan.
8. Buka akses petugas bertahap, pantau backlog/error/uncertainty, lalu catat hasil penerimaan release.

Restart rutin mengikuti urutan dependensi: MySQL dan Ollama sehat terlebih dahulu, kemudian worker AI/UI, lalu worker Form setelah pemeriksaan. Reboot harus direncanakan; database/session persistent tidak berarti pekerjaan eksternal yang sedang berlangsung dapat diketahui otomatis.

Rollback source dapat mengembalikan file/env versi lama **hanya jika kompatibel dengan schema dan data sekarang**. Release yang mengasumsikan submit/nomor per record tidak boleh dijalankan pada sesi BOX_BATCH yang telah dibekukan tanpa pembuktian kompatibilitas. Jangan mengubah mode/stage melalui SQL agar kode lama terlihat menerima data. DDL MySQL tidak rollback otomatis bersama source. Jika perlu rollback data, DBA memakai backup konsisten dan mengidentifikasi submission Google yang mungkin sudah terkirim setelah backup; jangan mengirim ulang semua pending hasil restore. Google Form merupakan sistem eksternal yang tidak ikut di-rollback oleh database lokal. Catat perubahan/konfirmasi/reconciliation agar urutan lokal tidak menyebabkan duplikasi remote.

## 18. Troubleshooting dan respons insiden

| Gejala | Pemeriksaan dan tindakan |
|---|---|
| Database belum siap/access denied | Periksa target `.env`, TCP host/account grant, password private, MySQL aktif dan schema versi 4; jangan memakai akun root pada runtime |
| MySQL meminta RSA/cryptography | Periksa pemasangan `PyMySQL[rsa]` pada venv yang dipakai service; jangan mengganti ke plugin lama tanpa penilaian DBA |
| UI 502 atau terus reconnect | Periksa service UI, port 8501 loopback, Nginx syntax, header WebSocket, certificate trust dan domain Host; CORS/XSRF tetap aktif |
| Kamera tidak tersedia di ponsel | Periksa HTTPS yang dipercaya, izin kamera browser, DNS dan perangkat; upload file tetap dapat digunakan |
| AI tidak tersedia/model missing | Periksa `ollama list`, health model/digest, endpoint loopback, service owner/model directory; manual entry tetap dapat dipakai |
| Inferensi timeout/OOM | Periksa CPU/RAM/swap/context/durasi, satu worker/model; hentikan reprocessing berulang, jangan menaikkan parallelism sebelum diukur |
| RapidOCR model tidak ditemukan | Periksa dua ONNX/local paths/owner dan `.env` service; jangan mengaktifkan unduhan saat arsip diproses untuk menyembunyikan setup yang belum siap |
| Antrean tidak bergerak | Periksa worker AI, DB heartbeat/lease, job status dan log aman; UI saja tidak menjalankan OCR background |
| Username/password baru gagal | Periksa receipt apply, akun existing yang dilewati, status aktif, mandatory password change dan rate limit; jangan menebak/reset massal |
| Mapping Petugas belum sesuai | Verifikasi ulang cache, cocokkan exact choice, ubah lewat admin; draft boleh disimpan tetapi submission diblokir |
| Browser otomatis tidak tersedia | Periksa path absolut executable, paket Playwright, dependency OS dan permission akun layanan; tes browser sintetis di staging |
| Form login/CAPTCHA/label berubah | Hentikan otomatisasi, ikuti akses normal/manusia atau koordinasi owner; tidak ada bypass proteksi |
| Pengiriman uncertain | Pertahankan urutan boks itu; periksa bukti dan catat sudah/belum terkirim. Retry eksplisit hanya untuk yang dipastikan belum terkirim; boks lain boleh tetap diproses |
| Restore menahan pengiriman/penutupan | Review sesi hasil restore dengan alasan tercatat; selesaikan quarantine per record. Jangan menonaktifkan guard melalui SQL |
| Semua respons belum lengkap tetapi nomor resmi kosong | Ini perilaku batch: nomor resmi difinalisasi setelah seluruh respons boks confirmed; jangan mengisi manual |
| Bukti diterima tetapi nomor belum final | Receipt tetap disimpan; periksa konflik urutan/DB; selesaikan commit lokal, jangan kirim ulang |
| Relokasi storage/Excel gagal | Receipt/nomor tidak dihapus; periksa disk/permission/checksum dan retry penyelesaian rekap, bukan pengiriman form |
| Disk hampir penuh | Tahan upload baru, tambah ruang atau lakukan retensi sah setelah backup; jangan hapus original/draft untuk melompati error |
| Restore ditolak ukuran/target berisi | Gunakan target kosong dan batas ZIP; untuk koleksi besar gunakan recovery native DBA, bukan mode overwrite |

Jika password/credential bocor, nonaktifkan akun atau revoke sesi melalui administrator, reset melalui jalur resmi, periksa audit, ganti rahasia terkait dan salurkan ulang secara private. Jika data/original rusak, hentikan writer, amankan bukti dan lakukan restore terpisah untuk validasi. Jangan menimpa file rusak sebelum checksum/audit disimpan.

Jika Google Form mungkin menerima respons ganda, hentikan pengiriman otomatis pada sesi terdampak, catat UUID/nomor/waktu tanpa menyebarkan metadata, hubungi penanggung jawab yang mempunyai akses respons dan lakukan rekonsiliasi tercatat. Sistem tidak dapat menghapus respons Google secara otomatis atau membuktikan keberadaan respons ambigu tanpa akses yang tepat.

## 19. UAT produksi dan serah terima

Gate statement coverage pada `pyproject.toml` adalah **90%**. Jalankan seluruh scope existing tanpa pengecualian tambahan. Gunakan checkout/environment uji dengan akun database khusus, tiga database disposable `arsip_test`, `arsip_backup_test`, `arsip_restore_test` pada loopback **13306**, dan migrasi schema sebelum suite; jangan memakai data/credential produksi. Database backup/restore tersebut dikosongkan oleh pengujian. Aktifkan integration tests secara eksplisit hanya setelah target dipastikan:

```bash
GOOGLE_FORM_BROWSER_ENABLED=false ARSIP_MYSQL_TEST=1 ARSIP_BACKUP_TEST=1 \
MYSQL_DATABASE=arsip_test MYSQL_PORT=13306 \
.venv/bin/python -m pytest tests --cov=app --cov=benchmarks --cov=modules --cov=views --cov=config --cov=migrations --cov=scripts --cov-report=term --cov-fail-under=90 -q
```

Gunakan `MYSQL_USER`/`MYSQL_PASSWORD` khusus environment uji melalui konfigurasi privat. Login aplikasi, SQL riil, backup/restore, state UI Streamlit dan browser fixture lokal termasuk dalam suite; mock AI bukan pengukuran akurasi/inference. Jika SQL opt-in tidak tersedia, laporkan skip beserta cakupan aktual, jangan mengutip hasil run penuh sebagai hasil environment itu.

Gunakan hardfile berizin dan penguji petugas yang ditunjuk. Untuk test submission, sediakan test form/lingkungan yang disetujui dengan mapping yang diverifikasi; jangan sekadar mengubah URL produksi tanpa entry mapping dan prosedur yang sesuai. Dokumen/hasil harus tetap mengikuti kebijakan privasi.

UAT minimum mencakup boks kurang dari 60, 60, 75, 80 dan lebih dari 80 hardfile; validasi per hardfile langsung ke berikutnya tanpa Form; tahun individual berbeda pada urutan 25; freeze ditolak bila ada record belum valid; metadata/urutan terkunci sesudah freeze; batch dimulai eksplisit; uncertain nomor sementara 40 menahan 41 dalam boks sama tetapi boks lain memperoleh giliran; restart saat pengumpulan dan pengiriman urutan 50; seluruh nomor resmi difinalisasi hanya setelah semua confirmed; output gagal/retry tanpa replay; review snapshot restore; rekap READY sebelum tutup. Uji Petugas B ditolak dari boks A tanpa reassignment dan klik ganda tetap idempotent. [Matriks UAT lengkap](UAT.md).

Jalankan beban 30 petugas dengan **dokumen berbeda** pada server produksi/staging setara. Ukur durasi OCR, inferensi Gemma dan pemrosesan gabungan, wait p50/p95 antrean AI/Form, CPU/RAM puncak, upload/validasi, login/database, throughput batch, recovery dan responsiveness UI. Jangan hanya menguji satu input berulang dan menyebutnya workload lapangan. Target layanan ditentukan bersama petugas dari hasil tersebut.

Untuk capstone, gunakan ground truth anotasi manusia independen, development/test split dan sampel representatif. Ukur nama exact/normalized, alamat similarity/CER/WER, completion, hallucination/correction yang dilabeli manusia, durasi lengkap manual versus assisted dan penghematan per boks. Waktu assisted mencakup foto/upload, proses, validasi, koreksi, finalisasi data, batch Form, rekonsiliasi dan rekap; jangan mengecualikan waktu tahap boks untuk memberi angka efisiensi yang lebih tinggi. Jangan menulis angka akurasi atau efisiensi yang belum diukur.

Serah terima mencakup:

- [ ] Inventory server, release, dependency, model/digest dan konfigurasi tanpa password publik.
- [ ] URL HTTPS, akses admin OS/DB, daftar role/petugas dan receipt provisioning secara private.
- [ ] Bukti mandatory password change serta proses reset/revoke.
- [ ] Hasil UAT nyata, daftar known limitations dan keputusan go-live yang ditandatangani penanggung jawab.
- [ ] Backup tervalidasi, hasil restore drill, RPO/RTO, lokasi media dan operator pengganti.
- [ ] SOP freeze/batch, uncertainty/reconciliation, review restore, retry output, eskalasi Google Form, maintenance dan rollback.
- [ ] Catatan bahwa integrasi Apps Script tidak aktif tanpa otorisasi owner dan submission produksi belum diuji bila memang belum dilakukan.

Simpan bukti penerimaan produksi dan known limitations pada catatan operasional instansi.


Hasil integrasi historis sebelum penyederhanaan pembacaan: **710 tes dan 23 subtes lulus**, statement coverage **94,38%**; [output aktual](validation-officer-mapping-90-results.txt) dan [rincian perubahan](OFFICER_MAPPING_AND_NUMBERING.md). Hasil tersebut menggunakan database disposable; penerimaan Ubuntu/MySQL produksi serta UAT petugas masih perlu dijalankan.
