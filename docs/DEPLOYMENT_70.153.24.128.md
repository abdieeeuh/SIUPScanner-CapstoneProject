# Deployment Arsip Vision — 70.153.24.128

**Pembacaan aktif di server, 11 Desember 2026:** hanya **RapidOCR + Gemma lokal**; pilihan metode lain telah dihapus. **741 tes + 28 subtes lulus**, statement coverage **94,53%**. [Perubahan dan hasil pengujian](OCR_GEMMA_ONLY.md).

Tanggal: **11 Desember 2026 UTC**. Aplikasi telah dipasang dan diaktifkan langsung pada server tempat workspace berada.

**URL aplikasi: https://70.153.24.128**

## Kondisi server yang benar-benar diperiksa

| Komponen | Kondisi aktual |
|---|---|
| OS | Kali Linux Rolling 2026.2, keluarga Debian |
| CPU | 4 vCPU, AMD EPYC 7763, tanpa GPU |
| RAM | Sekitar 16 GiB; bukan target Ubuntu 32 GB pada guidebook awal |
| Disk | Volume 63 GB, sekitar 91% terpakai; ruang bebas sekitar 5,7 GB setelah pemasangan |
| Python | 3.12.16 pada `/opt/arsip-python`, virtual environment terpisah pada release |
| Database | MySQL Community **8.4.13**, paket vendor 8.4.13.1, InnoDB/utf8mb4 |
| AI | Ollama 0.40.21, `gemma4:e4b`, Q4_K_M, digest prefix `dc35e8d9c606` |
| OCR | RapidOCR 3.10.1, ONNX CPU dan model lokal; tidak memasang Paddle/EasyOCR pada environment produksi |
| TLS | Sertifikat IP Let's Encrypt dipercaya oleh client; berlaku sampai 16 Desember 2026 pada pemeriksaan ini |

Kapasitas 30 petugas dengan dokumen berbeda **belum dibuktikan** pada server ini. Satu worker AI, dua thread inferensi, antrean global 120 dan maksimal empat pekerjaan aktif per akun dipakai sebagai konfigurasi awal. Pengguna dapat memvalidasi dan menyimpan hardfile berikutnya tanpa menunggu Google Form, tetapi waktu tunggu inferensi tetap bergantung antrean/CPU. Tambahkan kapasitas disk sebelum pendataan dalam jumlah besar; jangan mengandalkan sisa disk ini untuk banyak boks beserta backup.

## Lokasi dan layanan

| Lokasi | Fungsi |
|---|---|
| `/srv/arsip-vision` | Salinan release existing source, terpisah dari workspace development |
| `/srv/arsip-vision/.venv` | Dependency produksi, menggunakan versi yang telah diuji |
| `/srv/arsip-vision/.env` | Konfigurasi runtime privat `0600`; tanpa credential default |
| `/srv/arsip-vision/storage_arsip` | Original, draft, manifest dan rekap persisten |
| `/srv/arsip-vision/.local/rapid_models` | Dua model OCR lokal |
| `/var/lib/arsip-mysql` | Data MySQL persisten, tidak berada di `/tmp` |
| `/etc/arsip-vision/mysql.cnf` | Konfigurasi database lokal |
| `/var/backups/arsip-vision` | Snapshot migrasi, snapshot users, backup database dan rahasia DBA privat |
| `/home/abdieeuh/capstone/Capstone-Project-Sanner-main/.local/deployment-70.153.24.128` | Bukti deployment dan daftar credential privat untuk operator |

Layanan berikut telah **active dan enabled**:

- `arsip-vision-db.service`: database sebagai akun OS `arsipmysql`.
- `arsip-ollama.service`: service Ollama existing dengan model lokal.
- `arsip-vision-ui.service`: Streamlit sebagai `arsipvision`.
- `arsip-vision-ai.service`: worker inferensi sebagai `arsipvision`.
- `arsip-vision-form.service`: worker batch Google Form sebagai `arsipvision`.

Nginx existing tetap mengakhiri TLS dan meneruskan WebSocket ke UI. Port `3306`, `8501` dan `11434` hanya listen di loopback. Layanan aplikasi menggunakan `NoNewPrivileges`, `ProtectHome`, `ProtectSystem` dan direktori tulis terbatas. Cookie secret disimpan pada environment privat. Akun database runtime `arsip_app` hanya mempunyai SELECT/INSERT/UPDATE/DELETE pada database aplikasi; migrasi memakai akun terpisah.

Template tanpa rahasia tersedia di [`config/deployment/`](../config/deployment), termasuk unit systemd, konfigurasi MySQL/Nginx, script backup, hook TLS dan lock dependency aktual. Unit test database pada port 13306 digunakan terpisah selama pengujian dan dihentikan setelah selesai; tidak diaktifkan saat boot.

## Akun dan login

**40 akun Petugas dan 1 administrator** telah dimasukkan ke database operasional. Semua password awal dicocokkan dengan hash; mapping Petugas memakai nilai persis dari form. Seluruh 37 pilihan yang diberikan pengguna tercakup dan tiga pilihan lainnya dipertahankan. Password paket Petugas yang disiapkan sebelumnya tidak dibuat ulang.

Daftar lengkap username/password ada pada berkas privat:

```text
/home/abdieeuh/capstone/Capstone-Project-Sanner-main/.local/deployment-70.153.24.128/credentials.md
```

File memakai permission `0600` dan dapat diakses operator OS `abdieeuh`; berkas ini tidak disajikan melalui website. Administrator memakai username **`admin.arsip`**. Semua akun wajib mengganti password sementara ketika login pertama. Bagikan tiap baris kepada pemilik akun yang bersangkutan. Daftar tidak berisi nomor identitas pegawai; mapping lengkap tersimpan privat dalam MySQL/cache yang diperlukan form.

`apply-receipt.json` pada paket provisioning mencatat 40 akun `CREATED`; snapshot users sebelum impor berada di `/var/backups/arsip-vision/officer-import`. Record arsip sebelum deployment berjumlah nol; tidak ada record existing dihapus untuk menjalankan deployment ini.

## Perilaku operasional

1. Login dan ganti password sementara.
2. Masukkan nomor boks fisik secara manual, termasuk leading zero. Tidak ada saran boks + 1.
3. Upload satu hardfile; beberapa halaman tetap satu record. Tekan **Proses dengan OCR + Gemma**: RapidOCR membaca gambar, lalu Gemma lokal mengekstrak nama/alamat dari teks OCR. Penyesuaian gambar/halaman tetap tersedia tanpa pilihan metode.
4. Periksa hasil, tahun dan kondisi, lalu simpan validasi ke MySQL. Lanjutkan hardfile berikutnya segera.
5. Setelah seluruh isi boks tervalidasi, finalisasi data boks dan mulai batch Google Form.
6. Worker mengirim satu respons per hardfile. Nomor resmi difinalisasi atomik setelah seluruh respons boks terkonfirmasi; hasil tidak pasti memerlukan rekonsiliasi.
7. Setelah rekap siap, tutup sesi dan masukkan nomor boks alokasi berikutnya secara manual.

Transport browser otomatis telah diaktifkan sesuai permintaan pengguna, tetapi pengujian deployment **tidak menekan Kirim pada Google Form produksi**. Sebelum batch nyata pertama, petugas tetap bertanggung jawab memeriksa data final. Tanpa akses owner/editor, browser tidak menyediakan ID respons API; uncertainty tidak dikirim ulang otomatis. [Panduan batch](BOX_BATCH_WORKFLOW.md).

## Perbaikan yang diperlukan pada deployment ini

- MySQL 8.4 menolak FK CASCADE pada kolom dasar dari generated column STORED. Antrean AI/Form baru memakai generated column **VIRTUAL yang diindeks**; unique constraint dan cascade tetap diuji. Tabel existing tidak dihapus atau diubah destruktif. [Referensi MySQL](https://dev.mysql.com/doc/refman/8.4/en/create-table-generated-columns.html).
- Ekspor SQL Petugas menetapkan collation `utf8mb4_unicode_ci` secara eksplisit agar tidak berbenturan dengan default MySQL 8 `utf8mb4_0900_ai_ci`. Mapping nama/alamat tetap persis.
- Chromium kini diluncurkan dengan `chromium_sandbox=True`. Jika sandbox tidak tersedia, pengiriman gagal sebelum klik; tidak ada fallback otomatis ke browser tanpa sandbox.
- Nginx memakai access log tanpa query string, memblokir path tersembunyi dan menerapkan `Referrer-Policy: no-referrer`.
- Hook renewal menjalankan `nginx -t` lalu reload setelah sertifikat diperbarui.

## Riwayat pengujian deployment sebelum penyederhanaan pembacaan

**712 tes + 23 subtes lulus**, tanpa skip/failure, **110,48 detik**, statement coverage **94,38%**. Scope tetap app, benchmarks, modules, views, config, migrations dan scripts, tanpa pengecualian tambahan. Suite dijalankan sebagai akun **non-root** pada MySQL 8.4 disposable terpisah dan browser fixture lokal. [Output lengkap](validation-deployment-mysql8.txt).

Pemeriksaan tambahan:

- HTTPS halaman utama/health `200`; browser memercayai sertifikat tanpa mengabaikan error TLS.
- Login administrator dan satu petugas melalui browser asli, kewajiban ganti password dan logout berhasil; password tidak diubah oleh smoke test.
- Model Gemma tersedia, RapidOCR lokal dapat dimuat, satu worker AI aktif dan transport browser tersedia.
- Pada deployment sebelumnya, satu gambar **sintetis** mode Vision menghasilkan nama dan alamat sesuai dua nilai uji, selama **93,57 detik**, termasuk cold load dan persaingan CPU dengan pengujian. Ini bukan benchmark akurasi arsip lapangan atau kapasitas 30 pengguna.
- Browser sandbox berhasil meluncurkan halaman lokal dengan pembatasan systemd yang sama dengan service; tidak mengirim data ke Google.
- Delapan field dan 40 pilihan Petugas form dibaca ulang secara read-only.
- `certbot renew --dry-run` berhasil; `certbot.timer` enabled.
- Path `/.env` dan `/.local/credentials.md` menghasilkan `404`.
- Ruff, kompilasi Python, `pip check`, verifikasi unit systemd dan `nginx -t` lulus.

## Backup dan pemulihan

`arsip-vision-db-backup.timer` aktif setiap **02:15 UTC**, dengan delay acak maksimal 15 menit dan `Persistent=true`. Perintah berikut membuat backup database konsisten secara transaksi dan memvalidasi gzip:

```bash
sudo systemctl start arsip-vision-db-backup.service
sudo systemctl status arsip-vision-db-backup.timer --no-pager
sudo systemctl list-timers arsip-vision-db-backup.timer certbot.timer --no-pager
```

Backup awal benar-benar dibuat pada `/var/backups/arsip-vision/database`, format SQL gzip, permission `0600`; integritas gzip diperiksa. Script menahan backup jika ruang bebas di bawah 512 MiB. Backup tidak dihapus otomatis; operator perlu menentukan retensi dan memantau ruang.

**Backup ini mencakup database, bukan original dokumen atau keseluruhan mesin.** Backup original dan salinan offsite belum dikonfigurasi karena tujuan penyimpanan eksternal belum tersedia. Siapkan tujuan terpisah, kebijakan retensi dan restore drill sebelum operasi besar. Backup pada volume yang sama tidak melindungi dari kehilangan server/volume. Ikuti [bab 16 guidebook](PRODUCTION_UBUNTU.md#16-backup-dan-pemulihan) untuk snapshot database+filesystem yang konsisten dan pemulihan pada target terpisah; jangan menimpa database live.

## Pemeriksaan dan pemeliharaan

```bash
curl --fail https://70.153.24.128/_stcore/health
sudo systemctl is-active arsip-vision-db.service arsip-ollama.service arsip-vision-ui.service arsip-vision-ai.service arsip-vision-form.service
sudo journalctl -u arsip-vision-ui.service -u arsip-vision-ai.service -u arsip-vision-form.service -n 50 --no-pager
df -h /
free -h
```

Jangan menjalankan `scripts.run_local` bersamaan dengan layanan systemd, melakukan upgrade dependency saat petugas bekerja, menyalin credential produksi ke database test, atau me-retry submission yang belum pasti. Pembaruan source harus disalin ke release setelah backup dan pengujian, lalu restart layanan yang terpengaruh. Workspace development tidak otomatis menjadi deployment ketika diedit.

## Pekerjaan operasional yang masih diperlukan

- Tambah kapasitas disk dan sediakan tujuan backup original/offsite beserta restore drill.
- Ukur 30 petugas dengan dokumen berbeda pada mesin ini atau pindahkan ke target Ubuntu 32 GB yang direncanakan.
- Lakukan UAT petugas dan pengujian submission end-to-end pada form yang diizinkan. Kelulusan fixture lokal bukan kelulusan Google Form produksi.
- Validasi kualitas ekstraksi pada arsip berizin dan ground truth manusia; hasil sintetis tidak menjadi angka akurasi penelitian.

Deployment aplikasi dan akun selesai; keterbatasan kapasitas, backup eksternal dan penerimaan lapangan tersebut tetap berlaku.
