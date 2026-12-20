# Validasi per hardfile dan pengiriman per boks

Dokumen ini menjelaskan alur `BOX_BATCH`. Petugas menyelesaikan pembacaan, koreksi dan validasi satu hardfile, lalu langsung mengerjakan hardfile berikutnya. Penyimpanan lokal dan pengiriman Google Form merupakan dua tahap berbeda.

## Alur operasional

```mermaid
flowchart TD
    A([Mulai]) --> B[Login Petugas]
    B --> C[Mulai atau Lanjutkan Sesi Boks]
    C --> D[Upload Satu Hardfile]
    D --> D1[Simpan Original + Draft + Permintaan Pembacaan ke MySQL]
    D1 --> D2[Antrean Persisten; Tunggu Kapasitas Otomatis]
    D2 --> E[Preprocessing Gambar Otomatis]
    E --> F[RapidOCR Membaca Teks]
    F --> G[Gemma Lokal Mengekstrak Nama dan Alamat dari Teks OCR]
    G --> H[Validasi dan Koreksi Petugas]
    H --> I{Data valid?}
    I -->|Belum| H
    I -->|Ya| J[Simpan Validasi ke MySQL]
    J --> K{Masih ada hardfile?}
    K -->|Ya| D
    K -->|Tidak| L{Seluruh record tervalidasi?}
    L -->|Belum| M[Selesaikan Validasi Record]
    M --> L
    L -->|Sudah| N[Finalisasi Data Boks dan Bekukan Urutan]
    N --> O[Mulai Pengiriman Batch Google Form]
    N -->|Belum pernah mulai dikirim: batalkan finalisasi| D
    O --> P{Seluruh submission terkonfirmasi?}
    P -->|Belum| Q[Rekonsiliasi Submission]
    Q --> R[Proses Hanya Record yang Dipastikan Belum Terkirim]
    R --> P
    P -->|Ya| S[Finalisasi Nomor Resmi dan Rekap Excel]
    S --> T[Tutup Sesi Boks]
    T --> U{Ada boks berikutnya?}
    U -->|Ya| C
    U -->|Tidak| V([Selesai])
```

Satu batch boks tetap menghasilkan **satu respons Google Form per hardfile**. Aplikasi mengantrekan respons tersebut secara berurutan melalui worker; tidak menggabungkan beberapa perusahaan menjadi satu jawaban dan tidak memakai endpoint bulk response Google Forms yang diasumsikan tersedia.

## Pemisahan tanggung jawab

| Komponen | Tanggung jawab |
|---|---|
| Gemma 4 E4B lokal | Membaca nama dan alamat perusahaan dari halaman relevan; tepat dua field |
| Aplikasi | Metadata akun/sesi, tahun default, jumlah 1, urutan, penyimpanan, batch, receipt, nomor resmi dan rekap |
| Petugas | Membandingkan original, mengoreksi, memvalidasi tiap hardfile, menyatakan isi fisik boks selesai dan melakukan rekonsiliasi bila perlu |

Satu-satunya alur pembacaan adalah **RapidOCR → teks OCR → Gemma lokal**. Pemrosesan gambar menyiapkan halaman yang sesuai tanpa mengubah original. Gemma hanya menerima teks OCR untuk mengekstrak nama perusahaan dan alamat. Jika OCR/AI gagal, informasi yang belum terbaca tetap kosong untuk input manual. Menyimpan koreksi atau berpindah record tidak menjalankan pembacaan ulang.

## Tahap satu — pendataan dan validasi

1. Login sekali. Nama petugas dan mapping Google Form mengikuti akun.
2. Mulai atau lanjutkan sesi dengan nomor boks tetap, tahun default, estimasi opsional dan preset kondisi.
3. Upload satu hardfile; beberapa foto/halaman yang berasal dari hardfile sama harus dikelompokkan menjadi satu record dengan jumlah 1.
4. Tekan **Proses dengan OCR + Gemma**; **Penyesuaian Gambar (Opsional)** hanya mengatur halaman dan gambar. Periksa nama perusahaan, alamat, tahun dan kondisi fisik.
5. Centang pemeriksaan, lalu simpan validasi dan lanjutkan hardfile berikutnya.
6. Ulangi sampai seluruh hardfile fisik selesai didata.

Tindakan menyimpan validasi tidak membuka Google Form, tidak membuat job pengiriman dan tidak menambah nomor berkas resmi. Jika tidak ada record lain yang perlu diperiksa, workspace tetap siap menerima upload berikutnya. Nama/alamat/preview sebelumnya tidak dipakai pada hardfile baru. Tahun kembali ke default sesi; koreksi tahun satu hardfile tidak mengubah default.

Record tervalidasi masih dapat ditinjau dan dikoreksi sebelum finalisasi boks. Koreksi membatalkan validasi record itu sehingga harus diperiksa kembali. Progress **tervalidasi** dan progress **terkonfirmasi di Google Form** ditampilkan terpisah. Memvalidasi 75 hardfile berarti 75 record siap, bukan 75 respons sudah terkirim.

Estimasi 60–80 hanya membantu pemantauan. Boks dengan 42, 75, 80 atau 95 hardfile mengikuti aturan yang sama, tanpa pergantian otomatis pada batas estimasi. Nomor boks diisi manual sesuai alokasi fisik yang acak; leading zero dipertahankan. Tidak ada saran boks berikutnya atau distribusi otomatis. Boks baru memulai nomor berkas dari 1.

## Tahap dua — finalisasi data boks

Petugas menyatakan seluruh hardfile fisik telah didata, lalu memilih **Finalisasi Data Boks**. Aplikasi memeriksa:

- Ada record yang akan diproses dan seluruh record yang tidak dibatalkan sudah tervalidasi.
- Field wajib, identitas/mapping Petugas dan metadata siap untuk form.
- Tidak ada proses pembacaan atau submission lama yang belum terselesaikan dan bertentangan dengan finalisasi.
- Urutan antrean konsisten dan nomor awal sesuai hasil rekonsiliasi boks existing.

Finalisasi membekukan metadata dan urutan. Aplikasi memberi setiap record nomor **sementara** yang tetap untuk pengiriman batch. Nomor resmi di MySQL belum ditetapkan dan nomor berikut resmi sesi belum maju. Sesudah tahap ini, upload, pengurutan ulang, koreksi dan pemrosesan ulang tidak boleh mengubah paket yang akan dikirim.

Klik finalisasi berulang tidak membuat paket/urutan baru. Jangan mengubah baris database secara manual untuk membuka data yang dibekukan. Jika diperlukan perubahan setelah finalisasi, hubungi administrator; pastikan tidak ada respons yang mungkin sudah diterima sebelum menentukan tindakan rekonsiliasi.

## Tahap tiga — pengiriman batch

Setelah meninjau ringkasan boks, petugas menekan **Kirim Boks ke Google Form**. Worker memproses job yang tersimpan di MySQL, bukan thread UI. Browser memuat prefill, membaca kembali delapan nilai terverifikasi, lalu menekan Kirim apabila sesuai.

| Field Google Form | Nilai |
|---|---|
| Petugas | Exact mapping akun yang dibekukan pada record |
| JENIS ARSIP / URAIAN INFORMASI | Nama perusahaan |
| ALAMAT | Alamat perusahaan |
| TAHUN | Tahun record yang telah diperiksa |
| TINGKAT PERKEMBANGAN | BAIK, RUSAK atau SOBEK |
| JUMLAH | 1 per hardfile |
| NOMOR BOKS | Boks sesi |
| NOMOR BERKAS | Nomor sementara yang telah dibekukan |

`FOLDER_ARSIP` tidak dikirim. Tidak ada original atau OCR text yang dikirim ke Google Form. Metadata terverifikasi pada prefilled URL tetap bersifat privat; jangan merekam URL tersebut pada log/analytics.

Worker menjaga urutan dalam satu boks. Record berikutnya dalam boks yang sama tidak melewati record sebelumnya yang belum pasti. Boks lain yang memenuhi syarat dapat tetap memperoleh giliran. Klik mulai batch berulang tidak membuat pengiriman ganda.

## Penomoran dan contoh 75 hardfile

| Kejadian pada boks baru 125 | Status lokal |
|---|---|
| Hardfile 1 divalidasi | Data tersimpan; belum ada pengiriman; nomor resmi kosong |
| Hardfile 2–75 divalidasi | Semua siap; petugas tidak menunggu Google Form per hardfile |
| Data boks difinalisasi | Nomor sementara 1–75 dibekukan; nomor resmi masih kosong |
| Respons 1–39 terkonfirmasi | Bukti disimpan; nomor resmi batch belum difinalisasi |
| Respons 40 tidak pasti | Nomor sementara 40 tetap; 41–75 menunggu dalam boks yang sama |
| Petugas memastikan 40 belum terkirim | Hanya record 40 yang boleh disiapkan ulang dengan nomor sementara 40 |
| Respons 1–75 seluruhnya terkonfirmasi | Nomor resmi 1–75 difinalisasi atomik; nomor berikut resmi sesi menjadi 76 |
| Folder dan Excel siap | Sesi boleh ditutup |

Tahun hardfile urutan 25 dapat diperiksa menjadi 2016 sementara default tetap 2015; hardfile urutan 26 kembali memakai 2015. Urutan hardfile selama pendataan tidak boleh diberi label seolah-olah sudah merupakan nomor resmi.

Untuk boks existing, nomor awal memakai rekonsiliasi data sebelumnya. Nomor resmi record yang telah terkonfirmasi secara historis tidak diubah ketika sisa pekerjaan boks menggunakan batch.

## Ketidakpastian dan retry

| Situasi | Tindakan |
|---|---|
| Gagal sebelum klik dan dipastikan belum terkirim | Catat hasil pemeriksaan; jalankan retry eksplisit hanya untuk record tersebut |
| Klik mungkin diterima tetapi konfirmasi tidak terlihat | Pertahankan nomor dan bukti attempt; jangan mengirim ulang otomatis |
| Petugas memastikan respons sudah masuk | Konfirmasi melalui rekonsiliasi yang tercatat; jangan membuat respons kedua |
| Receipt sudah tersimpan tetapi commit lokal terputus | Recovery menyelesaikan transaksi lokal memakai receipt, tanpa mengirim ulang |
| Semua receipt ada tetapi Excel/storage gagal | Ulangi penyelesaian output; data, receipt dan nomor yang sudah difinalisasi tetap tersimpan |

Browser yang melihat konfirmasi tujuan mencatat `BROWSER_CONFIRMED`; ID respons API tidak tersedia. Pernyataan petugas dicatat sebagai `OFFICER_CONFIRMED`. Transport Apps Script dengan receipt/ID remote hanya digunakan bila benar-benar diotorisasi owner; akses tersebut belum tersedia pada konfigurasi awal ini.

Tanpa akses respons owner, aplikasi tidak dapat membuktikan status remote yang ambigu melalui lookup API. Petugas harus memeriksa bukti yang tersedia dengan penanggung jawab sebelum menandai sudah/belum terkirim. Jangan mengonfirmasi hanya untuk melewati urutan.

## State sesi

Status sesi utama tetap `ACTIVE`, `PAUSED` atau `COMPLETED`; tahap pengerjaan disimpan terpisah.

| `workflow_stage` | Makna |
|---|---|
| `COLLECTING` | Upload, pembacaan, koreksi dan validasi per hardfile |
| `FINALIZED` | Data/urutan/nomor sementara dibekukan, batch belum dimulai |
| `SUBMITTING` | Worker mengirim respons sesuai urutan |
| `RECONCILIATION` | Ada pengiriman yang perlu diperiksa; record berikutnya dalam boks itu ditahan |
| `FINALIZING` | Seluruh respons terkonfirmasi; penyelesaian nomor/folder/rekap lokal |
| `READY_TO_CLOSE` | Nomor dan rekap siap; petugas dapat menutup sesi |
| `CLOSED` | Sesi telah ditutup dan berstatus `COMPLETED` |

Sesi baru menggunakan `submission_mode=BOX_BATCH`. Migrasi mempertahankan sesi `PER_RECORD` existing untuk recovery agar respons lama tidak dikirim ulang akibat perubahan alur. Mode lama bukan alur default untuk sesi baru dan tidak dikonversi diam-diam ketika ada attempt yang belum terselesaikan.

## Offline, restart dan penutupan

Pendataan, Gemma lokal, koreksi dan validasi tetap dapat berjalan offline setelah model siap. Data boks yang memenuhi syarat dapat difinalisasi menggunakan konfigurasi/mapping lokal yang sudah terverifikasi. Pengiriman Google Form menunggu internet dan tindakan mulai batch; pending tidak dihitung sebagai confirmed.

Browser/aplikasi/server restart tidak mengubah paket yang dibekukan. Lanjutkan sesi dari MySQL, tinjau jumlah tervalidasi/terkonfirmasi dan unresolved attempts, lalu lanjutkan sesuai status. Jangan membuat boks baru untuk menghindari batch yang belum selesai.

Setelah seluruh respons terkonfirmasi, nomor resmi difinalisasi dalam transaksi dan rekap Excel dibuat dari record terkonfirmasi. Bila rekap gagal, gunakan **Coba Lagi Rekap Boks**; tindakan itu tidak mengirim ulang form. **Tutup Sesi Boks** hanya tersedia setelah seluruh syarat penutupan terpenuhi. Petugas memasukkan nomor boks berikutnya secara manual dari alokasi fisik, dengan sesi baru, nomor berkas awal 1 dan default tahun yang diperiksa kembali.

## Pemulihan backup memerlukan review

Restore berbeda dari restart service biasa. Sesi aktif hasil restore ditandai `restore_review_required=1`; pengiriman dan penutupan ditahan sampai petugas/administrator mencatat review beserta alasan. Snapshot mungkin lebih tua daripada respons Google yang diterima sesudah backup, sehingga frozen records yang belum confirmed dan outbox QUEUED/RUNNING dikarantina sebagai uncertain.

Review sesi tidak membuktikan record belum terkirim. Rekonsiliasi per record tetap wajib; hanya yang dipastikan belum terkirim boleh menjalankan retry dengan nomor sementara yang sama. Receipt confirmed tidak dikirim ulang. Path rekap dipulihkan ke storage target; file/lease output yang belum siap diselesaikan melalui pemulihan rekap lokal tanpa mengubah respons Google.

## Bukti pengujian

Dokumen ini adalah spesifikasi operasional perubahan alur. Hasil uji batch terbaru harus dibaca dari laporan pengujian perubahan batch setelah integrasi dijalankan. Hasil 310 tes pada pembaruan akun serta pengukuran 30 request RapidOCR sebelumnya merupakan bukti historis, bukan bukti throughput workload produksi dengan dokumen berbeda atau kelulusan UAT batch di Ubuntu produksi.

Lihat [panduan petugas](USER_GUIDE.md), [guidebook Ubuntu](PRODUCTION_UBUNTU.md) dan [UAT](UAT.md) untuk pelaksanaan lapangan.


## Riwayat implementasi dan pengujian — 10 Desember 2026

Bagian ini mempertahankan hasil sebelum pembacaan dibatasi menjadi OCR + Gemma. Mode Vision yang disebut pada riwayat berikut tidak tersedia dalam alur pembacaan terbaru.

**Implementasi:** alur BOX_BATCH sudah diterapkan pada source existing. Penyimpanan validasi per hardfile tidak membuat job Google Form. Sesudah finalisasi data boks, metadata/urutan dibekukan dan seluruh nomor sementara dialokasikan. Tombol Kirim Boks membuat outbox persisten; worker mengirim respons per hardfile secara berurutan dan adil antar boks. Seluruh nomor resmi baru difinalisasi bersama setelah semua receipt boks terkonfirmasi. Rekap/folder dikerjakan setelahnya, dengan retry lokal tanpa pengiriman ulang.

**File utama yang berubah:** `modules/box_batch_manager.py`, `modules/archive_session_manager.py`, `modules/submission_manager.py`, `modules/form_dispatch.py`, `modules/processing_queue.py`, `modules/processing_worker.py`, `config/settings.py`, `migrations/box_batch.py`, `migrations/migrate.py`, `modules/backup_manager.py`, `modules/excel_handler.py`, scanner/session/dashboard/history/shared UI, `.env.example`, readiness app/launcher dan tests terkait. Panduan petugas, produksi Ubuntu, UAT serta README mengikuti alur baru.

**Migrasi:** skema versi **3** menambah mode/stage sesi, manifest batch, nomor sementara unik dalam sesi, state/lease rekap dan barrier pemeriksaan restore. Sesi existing tetap PER_RECORD untuk pemulihan; pengalihan eksplisit hanya ketika aman, tanpa mengubah record historis. Tidak ada database produksi yang dimigrasi dalam pengujian ini. Migrasi database disposable didahului snapshot privat. Backup format 4 menerima format 2/3/4; semua antrean salinan yang belum mempunyai bukti penerimaan dikarantina, bukan otomatis dikirim lagi.

Receipt pada skenario SQL berasal dari transport simulasi; pengujian browser memakai form HTTP fixture lokal. Tidak ada respons uji dikirim ke form produksi.

**Pengujian gabungan:** **374 tes + 23 subtes lulus**, tanpa skip atau failure, **67.83 detik**. Statement coverage **82.14%** pada app, benchmarks, config, migrations, modules, scripts dan views; gate minimum 80% lulus. Environment: Python 3.12.16, Streamlit 1.68.0, MariaDB 11.8.9 disposable di loopback 13306. [Output terminal aktual](validation-box-batch-results.txt). Ruff, kompilasi Python dan `pip check` lulus. Pernyataan ini tidak berarti Ubuntu produksi, MySQL 8 target atau pengiriman Google Form produksi sudah diuji.

Run berikutnya untuk mapping Petugas, nomor boks manual dan tambahan recovery/state tests mencapai **710 tes + 23 subtes lulus**, coverage **94,38%**, gate **90%**, tanpa skip/failure. [Hasil run tersebut](validation-officer-mapping-90-results.txt), [rincian perubahan](OFFICER_MAPPING_AND_NUMBERING.md). Angka 374/82,14% di atas dipertahankan sebagai hasil historis implementasi batch awal.

Cakupan bermakna yang benar-benar dijalankan:

- Simulasi 75 hardfile: nol job Form selama validasi; tahun urutan 25 menjadi 2016 dan urutan 26 kembali 2015; freeze mempertahankan 1–75 sebagai nomor sementara tanpa nomor resmi. Unknown pada 40 menahan 41; retry setelah pemeriksaan memakai 40; service dibuat ulang sesudah 50 dan data tetap tersimpan. Semua 75 receipt baru menghasilkan nomor resmi 1–75 dan nextfile 76. Rekap gagal tidak menghapus data/receipt; retry menghasilkan Excel lalu sesi dapat ditutup.
- Variasi 2/60/80/81 hardfile, penolakan draft belum tervalidasi dan pembekuan upload/koreksi/reorder/reprocessing setelah finalisasi.
- Enam pemanggilan bersamaan untuk freeze, mulai batch dan finalisasi receipt terakhir: batch/job/nomor/audit tidak digandakan.
- Ketidakpastian hanya menahan boks terkait; boks lain tetap memperoleh giliran. UUID/hash yang tidak cocok tidak dianggap bukti gagal-sebelum-kirim.
- AppTest + SQL: simpan validasi langsung maju ke hardfile berikutnya, tidak mengirim Form, reset tahun default, finalisasi boks, mulai batch, receipt parsial belum bernomor, semua receipt menjadi bernomor, rekap dan penutupan. Sesi lama diuji secara eksplisit sebagai PER_RECORD untuk kompatibilitas.
- Worker rekap lama yang kehilangan lease tidak dapat menimpa hasil worker baru. Rekap mencakup arsip historis terkonfirmasi/bernomor dari boks yang sama dan tidak memindahkan original sesi lama. Rekap hilang/rusak dapat dibuat ulang tanpa respons baru.
- Restore SQL nyata: partial receipt dipertahankan, queued/unknown dikarantina, review diperlukan, retry hanya sesudah pemeriksaan; lokasi rekap direbase, permission file 0600, partial write dibersihkan. Sesi login lama tidak dipulihkan.
- Default Vision memproses gambar tanpa memanggil OCR, mempertahankan original dan tetap menggunakan kontrak JSON nama/alamat. Pengujian ini memakai respons AI sintetis; tidak ada benchmark Vision baru yang diklaim.

**Alasan perubahan:** memisahkan kecepatan pendataan petugas dari koneksi/pengiriman Form, menjaga validasi manusia per hardfile, mempertahankan urutan saat gagal dan mencegah pengiriman ulang setelah crash/restore. Ekspor akhir tidak memasukkan receipt parsial yang belum mempunyai nomor resmi.

**Batas dan prioritas selanjutnya:** database produksi belum dikonfigurasi/dimigrasi; 40 akun nyata masih berupa paket import sesuai pilihan pengguna. Tidak ada dokumen/metadata uji dikirim ke Google Form produksi. Jalur browser bergantung pada struktur/konfirmasi Form dan tidak menyediakan ID respons API; status ambigu tetap memerlukan pemeriksaan manusia. UAT petugas, pengukuran Direct Vision dengan 30 dokumen berbeda pada Ubuntu 32 GB/CPU produksi, dan submission end-to-end pada form berizin masih diperlukan. Angka historis 338,56 detik adalah RapidOCR+Gemma pada development, bukan throughput Vision baru.

Validasi dokumentasi akhir: 35 contoh Bash lulus syntax check, 7 contoh Python lulus kompilasi AST, seluruh tautan lokal valid. Tidak ada perintah deployment yang dieksekusi oleh pemeriksaan syntax tersebut.

Uji runtime tambahan benar-benar dijalankan pada satu gambar berizin dari `arsip-untuk-training-AI` melalui `process_document` mode Vision/preprocessing Normal. Hasil memakai metode `vision`, tanpa OCR, dengan kontrak dua field; original tidak berubah. Durasi 86.16 detik pada mesin development CPU 16 GiB, termasuk cold load. Sebanyak 0 dari dua field terisi; ini belum merupakan penilaian akurasi. Output/metadata tetap privat di `.local/vision-batch-smoke/result.json`. Tidak ada penulisan database atau pengiriman Google Form. Angka satu gambar ini bukan benchmark 30 pengguna atau kapasitas Ubuntu 32 GB.
