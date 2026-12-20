# Desain ruang kerja Arsip Vision

Revisi 20 Desember 2026. Desain diterapkan pada source aplikasi existing:
Streamlit, autentikasi, antrean dan aturan pendataan tetap dipakai.

## Kontrak tampilan

| Bagian | Tujuan dan keputusan |
|---|---|
| Pengguna | Petugas pengarsipan yang mengulang upload dan validasi per hardfile |
| Dashboard | Identitas petugas → boks aktif dan tahun → akses Scan → jumlah hardfile/validasi/konfirmasi → progres → status pembacaan |
| Login | Panel branding dokumen dan form akun; pada ponsel panel dipadatkan agar form mudah dijangkau |
| Navigasi | Label dan key existing dipertahankan, sidebar navy; tombol lanjut memakai callback sebelum widget navigasi dibuat |
| Warna | Kanvas terang, kartu putih, teks navy, aksi teal dan status native Streamlit |
| Tipografi | Font lokal/system; tidak ada font/CDN atau dependency UI baru |
| Responsif | Target 1440×1000 dan 390×844; sidebar otomatis menyempit, metrik dua kolom pada ponsel |
| Keamanan | Nama, inisial dan boks di-escape sebelum HTML; password, TOTP dan revocation tetap alur existing |
| Data | Metrik memakai session_progress existing; tidak ada statistik/akurasi AI atau aktivitas yang dikarang |

Dashboard tetap menyediakan form Mulai Sesi Boks. Sesi PAUSED menonaktifkan
shortcut scan. Sesi PER_RECORD lama menampilkan progres konfirmasi, sedangkan
BOX_BATCH menampilkan validasi selama pendataan dan konfirmasi saat pengiriman.
Checkbox, validasi, jumlah satu per hardfile dan penomoran tidak diubah oleh desain.

## State dan pemeriksaan

| State | Pemicu, tampilan dan langkah berikutnya |
|---|---|
| Loading | Pemeriksaan layanan lokal berlangsung; spinner terlihat, struktur dashboard dan progres tetap tersedia |
| Empty | Tidak ada sesi aktif; form boks ditampilkan tanpa angka pekerjaan fiktif |
| Error | Pemeriksaan layanan gagal; warning aman, tanpa detail exception, data pekerjaan tetap tampil |
| Partial | Record tersedia tetapi layanan pembacaan tidak siap; petugas dapat memeriksa/input manual |
| Success | Layanan siap dan progres tersedia; shortcut Scan memakai navigasi existing |
| Permission | Mapping akun belum tersedia; warning meminta administrator melengkapinya sebelum sesi baru |

Seluruh state diperiksa pada fixture lokal dengan identitas dan jumlah dokumen
**sintetis**, bukan data petugas/arsip sebenarnya. Tidak ada panggilan database,
model atau Google Form pada fixture visual. Pemeriksaan ini bukan UAT petugas.

Browser Chromium dengan sandbox memeriksa desktop dan ponsel, nama panjang,
tidak ada horizontal overflow, navigasi radio dengan keyboard, fokus terlihat,
aksi utama minimum 44 px dan reduced motion. Caption diperbaiki dari opacity
native 0,6 menjadi 1; rasio kontras terendah yang diukur pada caption adalah
**5,61:1**. Pemeriksaan ini tidak mengklaim sertifikasi aksesibilitas menyeluruh.

## Preview

Data pada gambar berikut adalah fixture desain sintetis. Bukan screenshot database
operasional dan bukan bukti deployment versi baru.

![Dashboard desktop dengan data sintetis](images/dashboard-desktop.png)

![Login desktop](images/login-desktop.png)

![Dashboard ponsel dengan data sintetis](images/dashboard-mobile.png)

## Implementasi dan verifikasi

File utama: `assets/styles.css`, `.streamlit/config.toml`, `views/presentation.py`,
`views/dashboard.py`, `views/login.py` dan `app.py`. Tema memakai konfigurasi native;
CSS tambahan memakai selector data-testid dan key container, tanpa class hash
Streamlit. Toolbar developer diperkecil melalui toolbarMode, bukan dengan
menyembunyikan kontrol kerja petugas.

Regression tests baru memeriksa progres dari status sebenarnya, navigasi shortcut,
form sesi baru, sesi dijeda, kegagalan layanan, escaping identitas, mapping kosong,
dan progres konfirmasi sesi lama. Test login/TOTP, scanner, batch dan seluruh
suite existing tetap dijalankan. Hasil aktual dan coverage tersedia pada
`ui-design-validation.json` dan `validation-ui-design.txt`.

Evidence visual rinci tersimpan privat pada `.local/ui-design/evidence/` dan
diperiksa dengan checker skill frontend-design-direction. Screenshot yang
dipublikasikan di atas hanya menggunakan data sintetis yang telah ditinjau.
Database, konfigurasi server aktif, kredensial dan Google Form produksi tidak
diubah pada pekerjaan desain/push ini. Pemasangan release yang mencakup perubahan
keandalan sebelumnya tetap mengikuti migrasi skema 4 dan panduan deployment.
