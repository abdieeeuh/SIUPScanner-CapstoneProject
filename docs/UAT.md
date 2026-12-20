# User Acceptance Testing — batch per boks

Tambahan revisi 20 Desember: uji upload otomatis tanpa klik OCR, kamera otomatis,
antrean penuh kemudian pulih, dua tab menyimpan versi berbeda, koreksi saat AI
masih berjalan, alasan duplikat, pembatalan finalisasi sebelum kirim, admin
mengambil alih batch petugas nonaktif, dan restore intent tertunda. Semua tetap
**BELUM DIJALANKAN oleh petugas**; hasil otomatis bukan keputusan UAT.

Dokumen ini adalah rencana uji manual, bukan laporan kelulusan. Setiap baris tetap **BELUM DIJALANKAN pada lingkungan deployment** sampai penguji mencatat hasil aktual dan bukti. Hasil automated tests pada mesin development dilaporkan terpisah; kelulusan unit test tidak otomatis meluluskan UAT petugas/Ubuntu produksi.

Gunakan database/storage test terpisah, akun sintetis Petugas A/B, model lokal dan dokumen sintetis atau berizin. Pengujian yang menekan Kirim wajib memakai form/lingkungan yang diotorisasi. Jangan mengirim arsip nyata atau respons uji ke form produksi tanpa izin.

Catat tanggal, penguji, release/checksum kode, Python/dependency, database/Ollama/model digest, hardware, langkah, hasil harapan, hasil aktual, bukti tanpa data sensitif serta keputusan LULUS/GAGAL. Nilai yang belum diuji tidak boleh diisi LULUS.

## Skenario bisnis utama — 75 hardfile

| ID | Langkah | Hasil yang harus diamati | Status |
|---|---|---|---|
| B01 | Login A; mulai boks 125, default 2015, estimasi 75 | Nama/mapping akun otomatis, jumlah 1, mode BOX_BATCH, tahap COLLECTING | Belum diuji |
| B02 | Upload hardfile pertama tanpa tombol pembacaan tambahan | Draft dan intent tersimpan; RapidOCR dan Gemma berjalan otomatis di worker, nama/alamat terisi, original utuh dan tahun dari sesi | Belum diuji |
| B03 | Periksa dan simpan validasi hardfile pertama | Record VERIFIED tersimpan; tidak ada job/Google Form dibuka/dikirim; nomor resmi kosong; workspace siap hardfile berikutnya | Belum diuji |
| B04 | Upload dan validasi hardfile kedua tanpa internet Google | Petugas dapat melanjutkan tanpa menunggu pengiriman hardfile pertama; nama/alamat/preview tidak terbawa | Belum diuji |
| B05 | Pada urutan hardfile 25, koreksi tahun ke 2016 | Hardfile 25 tersimpan 2016; default tetap 2015; hardfile 26 kembali 2015 | Belum diuji |
| B06 | Tutup aplikasi pada urutan 50 saat pendataan; restart/login | Boks/default/koreksi/validasi/antrean pulih; tidak ada pengiriman otomatis karena resume | Belum diuji |
| B07 | Validasi seluruh 75; jangan mulai batch dahulu | Tervalidasi 75, confirmed Google 0; nomor resmi seluruhnya belum ditetapkan | Belum diuji |
| B08 | Sisakan satu draft atau batalkan validasi dengan mengeditnya; coba finalisasi | Ditolak sampai seluruh record aktif valid dan proses yang menghalangi selesai | Belum diuji |
| B09 | Periksa urutan, centang seluruh hardfile fisik selesai, Finalisasi Data Boks | Tahap FINALIZED; nomor sementara 1–75 dibekukan; tidak ada job terkirim; nomor resmi tetap kosong | Belum diuji |
| B10 | Setelah freeze, coba upload/edit/reorder/reprocess dan klik finalisasi lagi | Mutasi ditolak server; paket/nomor sementara tetap; klik ulang idempotent | Belum diuji |
| B11 | Mulai Kirim Boks ke Google Form pada test form berizin | Job persisten satu per record, urutan tetap, satu respons per hardfile; tidak membuat satu respons berisi 75 perusahaan | Belum diuji |
| B12 | Respons 1–39 confirmed; hardfile nomor sementara 40 uncertain | Bukti 1–39 tersimpan, nomor resmi batch masih kosong; 40 tetap dan 41–75 dalam boks sama menunggu | Belum diuji |
| B13 | Pada boks B, ada batch yang siap ketika A uncertain | Boks B tetap dapat memperoleh giliran; satu boks gagal tidak mengunci seluruh sistem | Belum diuji |
| B14 | Pastikan 40 belum terkirim, catat dasar pemeriksaan lalu retry eksplisit | Hanya 40 yang diproses ulang; nomor sementara tetap 40; record confirmed tidak dikirim ulang | Belum diuji |
| B15 | Pada attempt lain, petugas memastikan respons sudah terkirim | Rekonsiliasi mencatat OFFICER_CONFIRMED tanpa respons kedua | Belum diuji |
| B16 | Restart saat pengiriman nomor sementara 50; resume | Attempt yang mungkin diterima tidak diulang otomatis; receipt persisten dipakai untuk commit lokal | Belum diuji |
| B17 | Seluruh 75 respons confirmed | Nomor resmi 1–75 ditetapkan atomik, nomor berikut sesi 76; tidak terjadi setengah finalisasi nomor | Belum diuji |
| B18 | Folder/Excel siap lalu Tutup Sesi Boks | Rekap 75 confirmed, pending 0, nomor/tahun/kondisi benar, sesi COMPLETED/CLOSED | Belum diuji |
| B19 | Mulai boks 126 | Sesi baru, nomor awal 1 sesuai SOP, default tahun diperiksa ulang, identitas A tetap | Belum diuji |
| B20 | Login B lalu akses boks aktif A | Identitas B otomatis; akses/aksi sesi A ditolak tanpa reassignment sah; histori A tetap | Belum diuji |

## Sesi, numbering dan integritas

| ID | Pengujian | Hasil yang diharapkan | Status |
|---|---|---|---|
| S01 | Boks <60, 60, 80 dan >80 hardfile | Estimasi bukan kapasitas; tidak menutup/mengganti boks otomatis | Belum diuji |
| S02 | Dua browser/petugas memulai boks sama | Satu penanggung jawab aktif; konflik ditolak | Belum diuji |
| S03 | Dua verifikasi/finalisasi/mulai batch/receipt yang bersamaan | Tidak ada duplikasi record/job/nomor; aksi idempotent dan transaksi konsisten | Belum diuji |
| S04 | Ubah default tahun setelah beberapa record diverifikasi | Hanya hardfile baru memakai default baru; histori tidak berubah | Belum diuji |
| S05 | Boks existing dengan leading zero/prefix dan nomor lama | Identitas lokal tidak diubah; nomor awal direkonsiliasi; form numerik menolak prefix secara jelas | Belum diuji |
| S06 | Sesi PER_RECORD existing dengan attempt lama unresolved | Dipertahankan untuk recovery; tidak otomatis dikonversi/dikirim ulang oleh alur baru | Belum diuji |
| S07 | Konversi sesi lama yang memenuhi syarat ke BOX_BATCH | Ditolak jika ada prepared/inflight attempt; histori confirmed dan nomor lama tetap bila konversi diizinkan | Belum diuji |
| S08 | Akun/mapping berubah atau dinonaktifkan sebelum pengiriman baru | Pengiriman baru ditahan; receipt yang sudah diterima tetap dapat diselesaikan tanpa mengubah snapshot | Belum diuji |
| S09 | DB mati atau disk penuh saat simpan/freeze | Gagal diberitahukan, data tersimpan tetap ada, tidak ada confirmed/nomor palsu | Belum diuji |
| S10 | Semua receipt sukses, kemudian relokasi/Excel gagal | Nomor/receipt/data tetap; recap FAILED, boks belum boleh ditutup; retry output tidak mengirim form | Belum diuji |
| S11 | Worker output mati atau lease habis | Penyelesaian lokal dapat dipulihkan tanpa dua worker menimpa output dan tanpa replay Form | Belum diuji |
| S12 | Memaksa Tutup Sesi sebelum semua confirmed/rekap READY | Ditolak server; tidak hanya mengandalkan tombol UI | Belum diuji |
| S13 | Selesaikan boks 00125 lalu mulai boks alokasi 0097/0413 | Field boks baru kosong; input manual dipertahankan termasuk leading zero; tidak ada saran +1; setiap boks baru mulai berkas 1 | Belum diuji |
| S14 | Coba nomor awal 7 pada boks tanpa arsip lama | Ditolak; rekonsiliasi nomor lanjutan hanya untuk boks existing | Belum diuji |

## Dokumen dan AI lokal

| ID | Pengujian | Hasil yang diharapkan | Status |
|---|---|---|---|
| D01 | Gambar jelas, pudar, menguning, sobek, miring, stempel | Original utuh; quality warning masuk akal; petugas dapat mengoreksi | Belum diuji |
| D02 | Satu hardfile lima foto, PDF multipage, enam foto dari tiga hardfile | Grouping/halaman benar; jumlah record 1/1/3, bukan jumlah foto | Belum diuji |
| D03 | File rusak/palsu/besar, gambar berlebihan, PDF terlalu banyak halaman | Ditolak sebelum pemrosesan berat | Belum diuji |
| D04 | Pembacaan baru dan konfigurasi mode lama | Hanya OCR + Gemma tersedia, tanpa pilihan metode; gambar tidak dikirim ke Gemma dan konfigurasi lama tidak mengaktifkan alternatif | Belum diuji |
| D05 | Model hilang, timeout/OOM, JSON invalid/extra field, hasil kosong | Pesan aman, input manual tersedia; tidak mengarang nama/alamat/tahun | Belum diuji |
| D06 | Kop pemerintah, beberapa perusahaan, alamat pemilik versus usaha | AI tidak mengambil subjek yang salah tanpa pemeriksaan; ambigu ditandai | Belum diuji |
| D07 | Prompt injection dalam OCR dan beberapa kandidat antarbagiannya | Teks dokumen diperlakukan sebagai data; tool/SQL tidak dijalankan; konflik ditampilkan untuk koreksi manusia | Belum diuji |
| D08 | RapidOCR lokal dan kegagalan OCR/AI | Engine/model aktual tercatat; kegagalan menyediakan input manual tanpa menjalankan metode lain | Belum diuji |
| D09 | Exact duplicate byte dan perusahaan sama pada dokumen berbeda | Peringatan tepat; kesamaan nama saja tidak otomatis menolak dokumen | Belum diuji |
| D10 | Ubah metadata, rerun, refresh | Tidak mengulang inference otomatis; koreksi tersimpan dapat dilanjutkan | Belum diuji |

## Keamanan dan akun

| ID | Pengujian | Hasil yang diharapkan | Status |
|---|---|---|---|
| A01 | Login valid/salah, username tidak ada, inactive | Hanya akun aktif valid masuk; pesan tidak membocorkan identitas/password | Belum diuji |
| A02 | Login gagal berulang dan restart | Rate limit persisten, tidak dapat dilewati dengan restart | Belum diuji |
| A03 | Token kedaluwarsa/dicabut pada tab lama dan fragment polling | Aksi server ditolak dan login ulang diperlukan | Belum diuji |
| A04 | Password sementara/TOTP | Wajib ganti password; OTP salah ditolak; OTP benar diterima | Belum diuji |
| A05 | Petugas mencoba admin/backup/reassignment/finalisasi sesi orang lain | Server menolak; admin sah dapat melakukan aksi yang diotorisasi | Belum diuji |
| A06 | Officer mapping tidak ada/berubah | Draft boleh disimpan, batch tidak mengirim dengan mapping yang tidak sah; histori tetap | Belum diuji |
| A07 | Apply paket 40 akun pada fresh dan existing DB uji | Hash/mapping tepat; replay tidak mereset; konflik berhenti; password privat hanya untuk penerima yang benar | Belum diuji |
| A08 | Native SQL paket sintetis: tanpa admin, nama konflik, mapping kosong yang tepat, replay | Admin/conflict ditolak tanpa perubahan; mapping tepat ditautkan; password/role/nama/status existing dipertahankan; receipt membedakan password paket dari existing | Belum diuji |

## Form, offline, backup dan pemulihan

| ID | Pengujian | Hasil yang diharapkan | Status |
|---|---|---|---|
| F01 | Semua delapan nilai pada test form berizin | Sesuai data beku; company mengisi uraian; folder/OCR/original tidak dikirim | Belum diuji |
| F02 | Form berubah/login/CAPTCHA/offline | Gagal tertutup atau uncertain sesuai tahap; tidak bypass, tidak menganggap HTTP200 sebagai sukses | Belum diuji |
| F03 | Gagal sebelum klik dibanding sesudah klik | NOT_SENT dibedakan dari UNCERTAIN; unknown tidak otomatis dikirim ulang | Belum diuji |
| F04 | Klik kirim batch/retry berulang dan browser tertutup | Tidak membuat job/respons ganda; durable state/receipt dipertahankan | Belum diuji |
| F05 | Internet putus selama pengumpulan 75 hardfile | Upload, RapidOCR + Gemma lokal, validasi, MySQL dan freeze yang valid tetap dapat dilakukan; confirmed tetap 0 | Belum diuji |
| F06 | Internet kembali dan batch dimulai eksplisit | Hanya paket yang dibekukan dikirim sesuai nomor sementara; tidak mengulang confirmed | Belum diuji |
| R01 | Backup/restore ke DB/storage kosong terpisah | Akun/sesi/stage/batch/provisional/receipt/original sesuai; token login lama tidak dipulihkan | Belum diuji |
| R02 | Restore backup lama sebelum respons remote tambahan terjadi | Sesi aktif memerlukan review; unconfirmed frozen records/QUEUED/RUNNING dikarantina uncertain; tidak ada autopost | Belum diuji |
| R03 | Review hasil restore dan rekonsiliasi per record | Alasan/audit tercatat; hanya status yang dipastikan belum terkirim boleh retry eksplisit | Belum diuji |
| R04 | Restore recap path, file hilang atau lease lama | Path disesuaikan; output lokal dipulihkan melalui FINALIZING/FAILED, tanpa mengirim ulang respons | Belum diuji |
| R05 | Restore ke DB/storage berisi, checksum rusak atau ZIP >batas | Ditolak tanpa menimpa data; koleksi besar menggunakan prosedur DBA native yang diuji | Belum diuji |

## Antarmuka, beban dan penelitian

| ID | Pengujian | Hasil yang diharapkan | Status |
|---|---|---|---|
| U01 | Desktop/ponsel, keyboard, kontras, zoom dan kamera HTTPS | Label/aksi terbaca, split-view menyesuaikan layar, kamera dapat digunakan | Belum diuji |
| U02 | Validasi per hardfile kemudian upload berikutnya | Tidak perlu menunggu Google Form; field perusahaan/preview bersih, metadata sesi tetap | Belum diuji |
| U03 | Progress sebelum/sesudah freeze dan saat39/75 confirmed | Validated dan confirmed terpisah; tidak mengklaim nomor resmi/progress Form dari foto yang diupload | Belum diuji |
| U04 | Ekspor >500 records, filter/pending/formula injection | Data lengkap, status pending eksplisit, formula sebagai teks, rekap final memakai official/confirmed | Belum diuji |
| L01 | 30 petugas dengan dokumen berbeda, OCR + Gemma, server target | Ukur CPU/RAM, waktu OCR, inferensi Gemma, total pemrosesan, antrean p50/p95, UI dan error; tidak OOM/duplikasi | Belum diuji |
| L02 | Banyak batch boks dan satu record uncertain | Fairness lintas boks; unknown menghalangi urutan boks sendiri, bukan semua petugas | Belum diuji |
| E01 | Benchmark pendekatan pada set berizin development/test terpisah | Mode/versi/hardware/config aktual tercatat; fallback tidak diklaim sebagai keberhasilan Gemma | Belum diuji |
| E02 | Observasi manual dan assisted lengkap | Assisted mencakup foto/upload, inference, koreksi, validasi, batch/reconciliation dan rekap; waktu tersimpan tidak ditebak | Belum diuji |

Pengukuran RapidOCR + Gemma 30 request sebelumnya mengulang satu gambar. Angka 338,56 detik tersebut bukan hasil beban produksi dengan 30 dokumen berbeda setelah perubahan ini. Lihat [evaluasi historis](TRAINING_EVALUATION.md), [benchmark](../benchmarks/README.md) dan [alur batch](BOX_BATCH_WORKFLOW.md). UAT produksi serta akurasi/efisiensi penelitian hanya boleh dilaporkan setelah pengukuran aktual.
