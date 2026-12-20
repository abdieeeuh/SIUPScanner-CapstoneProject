# Pengiriman Google Form melalui browser

Revisi sumber 20 Desember menambahkan urutan attempt persisten, pemulihan status
lokal setelah crash, dan delegasi admin tercatat tanpa mengganti snapshot petugas.
Kegagalan attempt lama tidak diterapkan pada retry baru. Tidak ada klaim exactly-once
remote atau respons produksi baru. [Implementasi dan batas bukti](RELIABILITY_2026.md).

Browser produksi dijalankan sebagai akun non-root dengan `chromium_sandbox=True`. Kegagalan sandbox ditangani sebelum klik dan tidak diturunkan otomatis ke mode tanpa sandbox. Uji browser nyata pada CI/server harus memakai akun non-root. Pada deployment 11 Desember 2026, halaman lokal berhasil dibuka dengan sandbox dan pembatasan systemd yang sama dengan service. [Laporan deployment](DEPLOYMENT_70.153.24.128.md).

Pada sesi BOX_BATCH baru, transport ini hanya dijalankan worker setelah seluruh hardfile diverifikasi, data boks dibekukan dan petugas memulai batch. Menyimpan validasi per hardfile tidak mengirim Google Form. Lihat [alur batch boks](BOX_BATCH_WORKFLOW.md). API transport di bawah tetap mendukung sesi PER_RECORD lama untuk recovery.

Jalur browser menjalankan interaksi form publik yang biasa dilakukan petugas. Data harus sudah diverifikasi dan seluruh delapan jawaban prefilled harus cocok dengan metadata lokal sebelum tombol **Kirim** ditekan. Jalur ini tidak memerlukan akses editor untuk merespons form publik, tetapi tetap mengikuti pengaturan akses form. Tidak ada bypass login, CAPTCHA, atau proteksi Google.

## Pemasangan

Pasang Playwright pada environment aplikasi dan Chromium lokal. Contoh Linux:

```bash
python -m pip install 'playwright>=1.49,<2'
```

Chromium dapat dipasang melalui paket distribusi yang disetujui administrator. Pada environment development ini Chromium sudah berada di `/usr/bin/chromium`; tidak ada browser baru yang diunduh untuk pengujian. Jika Chromium berada di lokasi lain, gunakan path absolutnya.

Konfigurasi awal tetap nonaktif:

```dotenv
GOOGLE_FORM_AUTO_TRANSPORT=browser
GOOGLE_FORM_BROWSER_ENABLED=false
GOOGLE_FORM_BROWSER_EXECUTABLE=/usr/bin/chromium
GOOGLE_FORM_BROWSER_TIMEOUT=30
```

Administrator mengaktifkan `GOOGLE_FORM_BROWSER_ENABLED=true` setelah prosedur, tujuan form, dan izin pengiriman diverifikasi. Pengaktifan tidak mengirim draft secara diam-diam: orchestration aplikasi hanya boleh membuat job otomatis setelah aksi verifikasi final petugas. Jangan menggunakan browser yang berisi profil Google pribadi; transport selalu membuat browser/context baru tanpa profil persisten, rekaman video, screenshot atau log URL prefilled.

## Integrasi aman

`BrowserFormClient.submit(record, persisted_uuid_key)` mengembalikan `BrowserSubmissionResult` dengan `status`, `idempotency_key`, `payload_hash`, `attempted`, `method` dan `remote_response_id`.

Sebelum memanggil transport, aplikasi wajib menyimpan UUID attempt, hash payload dan state `AUTO_SUBMITTING` di MySQL. Transaksi database ditutup sebelum browser/network berjalan. Transport menerima `verification_status=TERVERIFIKASI` dan hanya status `VERIFIED`, `SUBMISSION_PENDING`, atau `AUTO_SUBMITTING`. Status `FORM_OPENED` ditolak karena form mungkin sudah dikirim secara manual.

- `SUBMITTED`: browser melihat halaman `formResponse` untuk form yang sama, tidak ada lagi pertanyaan/tombol Kirim, dan pesan konfirmasi berhasil yang dikenal terlihat. Nomor berkas boleh difinalisasi sekali melalui transaksi aplikasi.
- `NOT_SENT`: masalah ditemukan sebelum batas klik, misalnya browser tidak tersedia, jawaban tidak cocok, pertanyaan berubah, login, atau CAPTCHA. Perlu tindakan/percobaan eksplisit; transport tidak mengulang otomatis.
- `UNCERTAIN`: klik sudah dicoba tetapi bukti konfirmasi tidak lengkap. Timeout saat klik juga masuk kategori ini. Jangan mengirim ulang. Pertahankan nomor, simpan attempt, dan lakukan rekonsiliasi.
- `REJECTED`: data, mapping, UUID atau status belum memenuhi syarat. Tidak ada klik.

`method=BROWSER_CONFIRMED` tidak setara dengan tanda terima API. `remote_response_id` selalu `None`: transport browser tidak mengarang ID respons Google. Tidak ada fungsi lookup remote yang dapat membuktikan apakah submission yang tidak pasti sudah masuk.

Transport mengizinkan satu browser aktif per proses, dengan waktu tunggu semaphore terbatas. Untuk 30 pengguna, jalankan melalui antrean worker aplikasi, bukan dengan membuka 30 browser di thread Streamlit. UUID/hash/status persisten pada orchestration merupakan pencegah duplikasi lintas restart; semaphore transport hanya membatasi resource lokal.

## Perubahan form

Transport memeriksa delapan label dan tipe kontrol yang sekarang benar-benar tersedia: Petugas sebagai dropdown, kondisi dan jumlah sebagai radio, serta input teks/textarea lainnya. Jawaban dropdown/radio yang terpilih dibaca kembali; jumlah tidak disamakan dengan jumlah halaman.

Pesan sukses default Inggris/Indonesia yang dikenal diperiksa secara ketat. Jika pemilik mengganti pesan, menambah pertanyaan, mengganti tipe field, membutuhkan login, atau menampilkan CAPTCHA, proses gagal tertutup atau menjadi tidak pasti. Petugas tetap dapat memakai prefilled form/manual reconciliation. Jangan memperlonggar pemeriksaan menjadi sekadar HTTP 200, URL berubah, atau teks yang terdapat dalam jawaban perusahaan.

## Bukti pengujian

Pengujian `tests/test_browser_submission.py` menjalankan Chromium nyata terhadap server fixture lokal: delapan jawaban, sukses satu POST, jawaban salah, CAPTCHA, field tambahan, konfirmasi palsu yang masih memuat form, hasil tidak pasti, data belum diverifikasi dan UUID tidak valid. Hasil awal RED adalah modul yang belum ada; setelah implementasi **12 tests lulus**, statement coverage **84%** pada modul browser.

Form publik tujuan juga dibuka **baca-saja** untuk memeriksa struktur kontrol. Pengujian prefill memakai nilai sintetis dan pilihan Petugas publik yang sudah dipetakan, kemudian berhasil membandingkan semua delapan kontrol setelah `DOMContentLoaded`. Pengujian ini menemukan dan memperbaiki race saat Google mengisi nilai prefill: assertion menunggu nilai terverifikasi tersedia sebelum pemeriksaan akhir. Tombol Kirim tidak ditekan pada form produksi. Belum ada bukti submission end-to-end pada Google Form produksi atau test form milik pemilik.

Referensi: [locator Playwright](https://playwright.dev/python/docs/locators), [BrowserContext](https://playwright.dev/python/docs/api/class-browsercontext), [pengaturan akses dan pesan konfirmasi Google Forms](https://support.google.com/docs/answer/2839588).
