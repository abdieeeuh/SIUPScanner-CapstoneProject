# Validasi paket akun dan guidebook produksi — 10 Desember 2026

**Status berikutnya, 11 Desember 2026:** paket 40 Petugas telah diimpor ke server https://70.153.24.128 bersama satu administrator. Password Petugas tetap memakai paket yang sama. [Laporan deployment aktual dan lokasi daftar credential](DEPLOYMENT_70.153.24.128.md). Bagian berikut mencatat kondisi persiapan pada 10 Desember sebelum impor.

## Hasil pekerjaan

Pengguna memilih **paket akun untuk diimpor saat deployment**. Form tujuan dibaca ulang secara read-only: delapan field cocok dengan mapping existing dan **40 pilihan Petugas** ditemukan. Paket aktual sudah dibuat di `.local/provisioning/petugas-google-form/`:

| Berkas privat | Isi |
|---|---|
| `accounts.json` | 40 username, nama tampilan, role petugas, PBKDF2 hash dan exact officer mapping; tidak berisi password plaintext |
| `credentials.md` | 40 nama/username/password sementara unik; tidak memuat nomor identitas pegawai |
| `validation.json` | Status PREPARED_NOT_IMPORTED, jumlah/password-hash check dan SHA-256 berkas |

Direktori `0700`, file `0600`, dimiliki akun OS aplikasi pada workspace. Password dihasilkan menggunakan `secrets`, berbeda untuk setiap akun, tidak disimpan pada source/guide/log. Seluruh **40 password dicocokkan ke hash paket** tanpa menghubungi database. Akun wajib mengganti password pada login pertama setelah impor. Paket bukan akun Google atau akses editor Google Form.

Belum ada 40 akun nyata yang ditambahkan ke database operasional/produksi. Database aplikasi belum dikonfigurasi dan tidak ditebak. Pengujian SQL menggunakan petugas sintetis pada database disposable saja.

Pembaruan berikutnya menambahkan `officer_accounts.sql` dari paket yang sama, tanpa menghasilkan ulang password. Seluruh 37 pilihan yang diminta pengguna cocok persis; tiga pilihan lainnya tetap dipertahankan. [Mapping, impor SQL, receipt credential dan penomoran manual](OFFICER_MAPPING_AND_NUMBERING.md). Hasil 310 tes di bawah adalah catatan historis; gate terbaru 90% dan hasil integrasi berikutnya dilaporkan pada [output terbaru](validation-officer-mapping-90-results.txt).

## Implementasi dan alasan

- `modules/officer_provisioning.py`: persiapan berkas privat, nama tampilan tanpa identifier, username stabil/unik, validasi format/mapping/hash, snapshot users sebelum import, administrator aktif, transaksi dan advisory lock, impor idempotent tanpa mereset akun existing. Role dan status password sementara dipaksakan.
- `scripts/provision_officers.py`: perintah `prepare`/`apply`, output hanya path/count/status. Tidak mencetak nama lengkap, identifier atau password. Paket existing tidak ditimpa.
- `migrations/verify_google_form.py`: membaca `.env` sebelum memilih cache mapping sehingga path custom pada deployment diterapkan; environment yang sudah diekspor tetap prioritas.
- `requirements.txt`: PyMySQL[rsa] agar dependency autentikasi MySQL yang memerlukannya tersedia; cryptography sudah terpasang. Koneksi MySQL8 produksi tetap harus diuji pada server tujuan.
- `docs/PRODUCTION_UBUNTU.md`: guidebook 19 bab untuk Ubuntu24.04/Python3.12/CPU32GB, instalasi hingga serah terima; tidak berisi kredensial nyata. README menautkan guidebook tersebut.

Impor memverifikasi mapping terhadap cache form yang sah dan hanya menulis users/audit. Record arsip, snapshot identitas historis dan nomor berkas tidak diubah. Receipt `apply-receipt.json` membedakan CREATED/ALREADY_PROVISIONED dari EXISTING_ACCOUNT/EXISTING_INACTIVE. Password dari paket tidak diklaim berlaku untuk akun existing yang dilewati. Snapshot otomatis berisi **users**, bukan seluruh database; backup operasional tetap mengikuti guidebook.

## Pengujian aktual

RED awal: modul provisioning belum tersedia. RED tambahan membuktikan klaim password yang salah ketika username/role berubah, format identifier lain yang berpotensi masuk nama, serta verifier yang belum membaca `.env`. Implementasi kemudian diuji GREEN. Satu fixture awal memakai angka acak dalam nama sintetis; guard privasi menolaknya dan fixture diperbaiki menjadi huruf sehingga sesuai kontrak nama tanpa identifier.

Focused suite: **21 tes lulus**, coverage provisioning/CLI **87,23%**. Termasuk persiapan privat, password/hash, username collision yang stabil, penolakan overwrite/mapping berubah, exact mapping, login/password change flag, replay, preservasi password existing, rollback setelah insert pertama beserta audit, penolakan admin nonaktif/yang dinonaktifkan bersamaan, dan pemulihan sesudah receipt gagal ditulis setelah commit. [Output fokus](validation-provisioning-focused.txt).

Full suite: **310 tes + 23 subtes lulus**, tanpa skip/failure, **48,61 detik**, statement coverage **82.19%**. Scope mencakup app, benchmarks, modules, views, config, migrations dan scripts; gate minimum 80% lulus. Python 3.12.16, Streamlit 1.68.0, MariaDB 11.8.9 lokal port 13306. [Output terminal aktual](validation-provisioning-results.txt). Ruff, compileall dan pip check juga lulus. Cakupan ini bukan angka akurasi AI atau bukti penerimaan produksi.

Review keamanan terpisah menemukan dan memperbaiki format identifier alternatif serta file installer `/tmp` yang dapat diprediksi pada contoh guide. Contoh installer kini menggunakan direktori mktemp privat. Validasi ulang admin dilakukan pada baris terkunci; status password siap pakai memerlukan username, role, status aktif dan hash yang cocok. Tidak ada temuan critical/high tambahan yang dilaporkan pada review sumber.

Contoh guidebook juga diperiksa tanpa menjalankan deployment: 33 blok Bash lulus `bash -n`, tujuh contoh Python lulus kompilasi AST, 45 code fences dan seluruh tautan lokal diperiksa. Validasi syntax tidak membuktikan bahwa konfigurasi tersebut telah dijalankan pada Ubuntu produksi.

## Batas dan prioritas deployment

Paket belum diimpor dan tidak ada perintah pemasangan Ubuntu yang dijalankan pada server produksi. Import harus dilakukan administrator sesudah backup/migrasi dan verifikasi form pada target. Jangan menaruh paket pada document root atau mengirim seluruh daftar password ke semua petugas; salurkan tiap kredensial kepada orang yang bersangkutan.

Guidebook menjelaskan service UI/AI/Form terpisah, Ollama lokal, RapidOCR offline, TLS/WebSockets, firewall, aktivasi auto-submit, backup besar, restore dan reconciliation. Backup ZIP aplikasi saat ini menggunakan RAM dan restore dibatasi total unpack 2 GiB; koleksi besar memerlukan prosedur database-native+filesystem konsisten yang diuji DBA. Waktu 30 pengguna development tidak menjamin kapasitas Ubuntu 32 GB; CPU produksi dan workload dokumen berbeda masih perlu diukur. Pengiriman Google Form produksi dan UAT lapangan belum dilaksanakan.
