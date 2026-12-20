# Backup lengkap, integritas dan pemulihan

Revisi sumber 20 Desember 2026. Tidak ada pemasangan timer, kunci, tujuan offsite,
atau perubahan database operasional yang dilakukan oleh revisi ini. Backup SQL
terjadwal existing saja tidak membuktikan bahwa original telah dibackup.

## Batas konsistensi

Backup lengkap format 5 memuat users (termasuk password hash dan mapping), sesi
boks, record, peminjaman, audit, processing_users/jobs/requests, form outbox,
original, manifest dan rekap. Login aktif tidak dipulihkan. Format 2–4 dibaca
dengan adaptasi eksplisit; format lama tidak mempunyai permintaan pembacaan
tertunda, sehingga field tersebut tidak dapat direkonstruksi dari bukti yang
tidak ada. File historis tidak dihapus.

Sebelum backup, operator harus menghentikan UI, worker AI dan worker Form,
menyalakan maintenance pada deployment dan mencabut sesi login. Pemeriksaan
database menolak sesi login atau worker RUNNING yang masih aktif. Flag environment
yang hanya diatur di proses backup tidak otomatis menghentikan penulis lain.
Gunakan jendela maintenance yang telah disetujui, jangan jalankan backup penuh
seolah-olah konsisten saat aplikasi masih menerima perubahan.

Snapshot database memakai consistent snapshot InnoDB; setiap original yang
direferensikan UUID draft harus memiliki manifest/identitas/hash/ukuran sesuai
database. Perubahan ukuran/mtime selama streaming membatalkan pembuatan. SHA-256
seluruh anggota ZIP diperiksa sebelum publikasi. Original/checksum/restore dibaca
bertahap maksimum 1 MiB per chunk; metadata JSON masih mempunyai batas memori.
Saat ini restore menolak total arsip terurai melebihi 2 GiB dan dump JSON melebihi
64 MiB. Untuk koleksi lebih besar, gunakan native database backup dan snapshot
filesystem terkoordinasi; jangan menganggap CLI ini sudah cocok untuk semua
volume data instansi.

## Pembuatan manual

Jalankan dari release yang sama, dengan akun OS berwenang dan kredensial MySQL
privat. Periksa `df -h` dan kapasitas tujuan terpisah terlebih dahulu.

```bash
# Layanan penulis sudah dihentikan oleh operator, ID administrator nyata sudah diketahui.
ARSIP_MAINTENANCE=true python -m migrations.backup create \
  /var/backups/arsip-vision/full/snapshot.zip --admin-id ID_ADMIN --revoke-sessions
```

Snapshot tidak menimpa file yang sudah ada; gunakan nama baru setiap kali.
File/folder privat dibuat 0600/0700. Backup mengandung data sensitif dan hash
password; perlakukan sebagai data rahasia. Pemeriksaan file tidak menggantikan
kontrol akses ataupun enkripsi pada media penyimpanan.

## Enkripsi dan tujuan terpisah

Instal GnuPG melalui prosedur OS instansi. Operator membuat kunci dengan kebijakan
instansi, menyimpan private key/passphrase di tempat terpisah dan mengimpor public
key pada mesin backup. Gunakan **fingerprint penuh**, bukan email atau key ID
pendek. Jangan memasukkan private key/passphrase dalam repository, `.env.example`
atau log. Kehilangan private key berarti backup terenkripsi tidak dapat dibuka.

```bash
ARSIP_MAINTENANCE=true python -m migrations.backup create \
  /var/backups/arsip-vision/full/snapshot-baru.zip --admin-id ID_ADMIN \
  --repository /mnt/arsip-backup --recipient FINGERPRINT_PUBLIK_PENUH \
  --gpg-home /lokasi/keyring-privat --keep 7
```

Direktori tujuan harus telah dipasang dan disiapkan, bukan symlink. Publikasi
memeriksa arsip terlebih dahulu, kapasitas disk minimal tersisa 512 MiB, kemudian
menulis file sementara privat dan menggantinya secara atomik. Sidecar JSON memuat
hash dan ukuran ciphertext. Retensi hanya menghapus backup yang dibuat publisher
dan masih lolos pemeriksaan; file tidak dikenal/rusak dipertahankan untuk investigasi.
Salinan ZIP lokal plaintext tetap ada untuk ditangani menurut kebijakan instansi;
tidak dihapus otomatis.

Mount terpisah belum tentu offsite. Pastikan tujuan benar-benar di host/media
lain, akses minimum, dan hasil pemantauan dapat diterima operator. Tool tidak
mengirim melalui jaringan atau mengkonfigurasi mount/kredensial secara otomatis.

## Jadwal opsional

Template `config/deployment/arsip-vision-full-backup.service` dan `.timer` disiapkan
untuk pukul 03:00 UTC. Operator harus meninjau path, izin dan jendela maintenance.
Service hanya berjalan jika marker
`/run/arsip-vision/full-backup-maintenance-approved` tersedia. Marker tersebut
adalah persetujuan operator setelah seluruh penulis berhenti; hapus sesudah backup.
Ini bukan jadwal unattended tanpa koordinasi aplikasi.

Isi `/etc/arsip-vision/full-backup.env` secara privat dengan BACKUP_REPOSITORY,
BACKUP_STAGING, BACKUP_GPG_RECIPIENT, BACKUP_GPG_HOME, BACKUP_ADMIN_ID dan BACKUP_KEEP.
`scripts.scheduled_backup` mewajibkan recipient enkripsi. Sesuaikan ReadWritePaths
systemd dengan mount/keyring yang digunakan; jangan melonggarkan sandbox secara
menyeluruh. Pemasangan dan pengaktifan unit memerlukan otorisasi deployment.

Template menyediakan StateDirectory privat `/var/lib/arsip-vision-backup` dengan
keyring default pada subfolder `gnupg`; impor public key di sana sebagai akun OS
backup. Jika environment file memilih lokasi lain, sesuaikan izin tulis yang
dibutuhkan GnuPG untuk lock/trustdb pada keyring tersebut.

Pantau kegagalan unit/timer, usia backup terakhir, hasil verifikasi, kapasitas disk
sumber dan tujuan, serta hasil latihan restore. Perintah `disk_capacity()` pada
`scripts.backup_repository` mengembalikan free/total/used_percent untuk monitoring;
tidak ada klaim bahwa notifikasi eksternal sudah terpasang.

## Restore dan rekonsiliasi

1. Hentikan penulis pada lingkungan pemulihan. Siapkan MySQL/storage **kosong** dan
   migrasikan skema 4. Restore replace/destruktif ditolak.
2. Verifikasi ciphertext dan ketersediaan private key pada operator yang berwenang.
   Jalankan restore pada salinan/lingkungan test lebih dahulu.

```bash
ARSIP_MAINTENANCE=true python -m migrations.backup restore \
  /mnt/arsip-backup/arsip-full-IDENTITAS.zip.gpg --gpg-home /lokasi/keyring-privat
```

3. Periksa jumlah record, identitas boks/nomor, hash original/manifest dan rekap.
   Path folder database dan kolom FOLDER_ARSIP rekap direbase ke tujuan baru.
   Rekap READY dibangun ulang dan dibandingkan dengan database sesudah rebase.
4. Login lama dicabut; setiap sesi aktif memerlukan pemeriksaan pemulihan.
   Pekerjaan AI yang RUNNING dikembalikan ke antrean dengan lease baru. Intent
   WAITING tetap tersimpan tetapi tidak dijalankan sebelum review pemulihan.
5. Backup tidak membuktikan bahwa submission belum terkirim sesudah snapshot.
   Record frozen tanpa bukti penerimaan dikarantina sebagai UNCERTAIN. Periksa
   bukti penerimaan sebelum mengonfirmasi atau mengizinkan retry. Tidak ada
   pengiriman ulang otomatis karena restore.
6. Jika transaksi restore gagal, file yang baru ditulis dibersihkan dan database
   di-rollback. Jika mesin mati di tengah operasi, gunakan laporan orphan untuk
   pemeriksaan manual. Jangan menghapus original tanpa verifikasi.

`find_orphan_documents(records, root)` adalah pemeriksaan baca-saja yang juga
mendeteksi folder parsial tanpa manifest. Tidak menebak pemilik file dan tidak
melakukan garbage collection otomatis.

## Bukti pengujian

Suite memakai database disposable arsip_backup_test/arsip_restore_test pada port
13306, original sintetis dan keyring GnuPG sementara. Pengujian meliputi roundtrip
database/file, permission, checksum, path traversal, kehilangan original, rekap
kosong/tidak cocok, quarantine submission, intent tertunda, enkripsi/dekripsi
GnuPG aktual, retensi dan kegagalan disk. Hasil aktual akhir ada pada
[laporan validasi](improvement-validation.json). Latihan restore instansi,
disaster recovery, RPO/RTO dan offsite operasional tetap **REQUIRES FIELD VALIDATION**.
