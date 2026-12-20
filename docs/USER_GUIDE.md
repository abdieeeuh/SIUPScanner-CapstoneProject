# Panduan petugas Arsip Vision

## Alur kerja

```text
Login → Mulai/Lanjutkan Boks → Upload Hardfile → RapidOCR → Gemma Lokal
      → Periksa dan Simpan Validasi → Hardfile Berikutnya
      → Finalisasi Data Boks → Kirim Batch Google Form
      → Rekonsiliasi bila diperlukan → Nomor Resmi dan Rekap → Tutup Boks
```

Validasi tetap dilakukan **per hardfile**. Petugas tidak menunggu pengiriman Google Form untuk mengerjakan hardfile berikutnya. Google Form dikirim setelah seluruh isi boks selesai didata dan tervalidasi.

## Login dan sesi boks

Login menggunakan akun terdaftar. Nama Petugas dan mapping Google Form mengikuti akun; tidak perlu dipilih ulang pada setiap hardfile. Selesaikan perubahan password sementara pada login pertama sebelum mengelola arsip.

Mulai atau lanjutkan sesi boks melalui Dashboard/Scan Arsip. Isi nomor boks sesuai identitas fisik, tahun yang paling umum sebagai default, estimasi hardfile bila diketahui, serta preset kondisi jika sesuai. Jumlah setiap hardfile tetap 1. Satu boks memiliki satu penanggung jawab; petugas lain memerlukan reassignment administrator yang tercatat.

Nomor boks mengikuti alokasi fisik yang sudah diterima petugas: isi **manual**, termasuk leading zero. Field nomor boks baru selalu kosong. Aplikasi tidak menyarankan boks sebelumnya + 1 atau membagikan boks otomatis. Setiap boks baru memulai nomor berkas dari **1** secara independen.

Estimasi 60–80 bukan kapasitas tetap. Boks tidak selesai atau berganti otomatis ketika estimasi tercapai. Bila estimasi belum diketahui, biarkan kosong/0 sesuai tampilan; jumlah tervalidasi dan terkonfirmasi tetap ditampilkan tanpa persentase perkiraan yang menyesatkan.

Untuk boks existing, cocokkan dengan pendataan sebelumnya dan tentukan nomor lanjutan sesuai rekonsiliasi. Jangan mengulang dari nomor 1 secara otomatis. Sesi lama `PER_RECORD` dipertahankan untuk menangani pekerjaan lama; ikuti status yang ditampilkan dan hubungi admin bila terdapat pengiriman lama yang belum pasti.

## Unggah satu hardfile

Scan Arsip menerima JPG/JPEG, PNG, PDF dan foto kamera. Batas per file 25 MB, gambar maksimal 40 juta piksel dan PDF maksimal 100 halaman. File rusak, format palsu atau ukuran berlebihan ditolak sebelum pemrosesan.

Satu hardfile boleh terdiri dari beberapa foto atau halaman. Pilih **Semua halaman milik satu hardfile** bila sesuai. Untuk beberapa hardfile sekaligus, pilih **Beberapa hardfile**, lalu beri nomor grup sama pada halaman yang saling terkait. Enam foto dari tiga hardfile harus menghasilkan tiga record, bukan enam. PDF multipage dari satu hardfile tetap berjumlah 1.

Simpan unggahan ke antrean lokal. Original disimpan tanpa perubahan sebelum pembacaan. Antrean, hasil dan koreksi tersimpan di MySQL/storage sehingga dapat dilanjutkan setelah login ulang.

## Baca, koreksi dan validasi

Dokumen asli dan hasil ditampilkan berdampingan. Gunakan zoom, rotasi pratinjau dan navigasi halaman. Pilih halaman relevan bila tidak perlu memproses semuanya; halaman tidak dibuang diam-diam.

Upload atau kamera langsung menyimpan original dan draft, kemudian menjadwalkan pembacaan otomatis. Tidak perlu menekan tombol OCR. Aplikasi menyiapkan gambar, membaca teks dengan **RapidOCR**, lalu memberikan teks kepada **Gemma lokal** untuk mengisi nama perusahaan dan alamat. Jika kapasitas sedang penuh, draft tetap aman dan pembacaan dimulai ketika mendapat giliran. **Proses Ulang** tersedia untuk dokumen sulit. Bagian **Penyesuaian Gambar (Opsional)** mengatur halaman, kondisi, rotasi, kemiringan dan margin. Mengubah tahun, koreksi atau rerun tidak menjalankan inferensi ulang.

Jika tab lain sudah mengubah data, aplikasi menolak penyimpanan versi lama. Salin koreksi yang belum tersimpan, pilih **Muat Versi Terbaru dari Database**, lalu bandingkan dan simpan kembali. Jangan menganggap pesan gagal simpan sebagai data sudah tersimpan. File identik membutuhkan alasan pemeriksaan duplikat sebelum validasi; perusahaan yang sama tetap boleh memiliki dokumen berbeda.

Sebelum pengiriman pertama, finalisasi dapat dibatalkan dengan alasan untuk menambahkan hardfile tertinggal. Sesudah batch mulai dikirim, gunakan rekonsiliasi. Isi jumlah hardfile fisik aktual jika sudah dihitung; estimasi bukan batas boks. [Rincian revisi sumber dan deployment](RELIABILITY_2026.md).

Periksa:

1. Nama perusahaan benar sebagai subjek dokumen, bukan instansi penerbit, pemilik atau penandatangan.
2. Alamat berkaitan dengan usaha yang sama dan sesuai bagian yang terbaca.
3. Tahun dokumen benar.
4. Kondisi fisik BAIK/RUSAK/SOBEK benar.

Data tidak terbaca boleh diisi manual dari dokumen; jangan menebak bagian yang hilang. Peringatan kualitas/perbedaan kandidat membantu pemeriksaan, bukan angka akurasi.

Centang pemeriksaan dokumen, lalu tekan **Simpan Validasi dan Lanjut Hardfile**. Tindakan ini menyimpan record terverifikasi ke MySQL dan menyiapkan hardfile berikutnya. **Belum ada pengiriman Google Form dan belum ada nomor resmi yang bertambah.** Nama, alamat dan preview sebelumnya dibersihkan; petugas, boks dan preset sesi tetap. Bila belum ada dokumen lain, tambahkan upload berikutnya.

Record tervalidasi masih dapat ditinjau sebelum finalisasi boks. Koreksi membatalkan validasinya; lakukan pemeriksaan kembali. Tahun satu hardfile dapat diubah tanpa mengubah default sesi. Gunakan **Ubah Tahun Default** hanya jika ingin mengubah nilai awal hardfile berikutnya; record lama tidak berubah.

## Selesaikan pendataan dan finalisasi data boks

Setelah tidak ada hardfile fisik lain yang perlu ditambahkan:

1. Periksa daftar record yang belum tervalidasi dan selesaikan koreksinya.
2. Periksa urutan hardfile serta ringkasan tahun/kondisi.
3. Pastikan seluruh hardfile fisik telah didata, lalu centang konfirmasi tersebut.
4. Tekan **Finalisasi Data Boks**.

Aplikasi memeriksa seluruh record sebelum membekukan data. Jika masih ada draft, pembacaan aktif, field wajib/mapping yang belum benar atau submission lama yang belum terselesaikan, ikuti pesan pemeriksaan terlebih dahulu.

Setelah finalisasi, metadata dan urutan dikunci. Seluruh nomor sementara untuk batch dibekukan. Upload, koreksi, reordering dan proses ulang tidak boleh mengubah paket yang akan dikirim. Nomor sementara tetap berbeda dari nomor resmi yang baru difinalisasi setelah seluruh respons boks terkonfirmasi.

## Kirim Google Form satu batch boks

Tinjau ringkasan, lalu pilih **Kirim Boks ke Google Form**. Worker mengantrekan satu respons untuk setiap hardfile sesuai urutan. Batch tidak berarti beberapa perusahaan dijadikan satu respons Google Form.

**JENIS ARSIP / URAIAN INFORMASI diisi nama perusahaan.** Petugas memakai exact mapping akun; alamat, tahun, kondisi, jumlah 1, boks dan nomor sementara berasal dari data yang telah dibekukan. `FOLDER_ARSIP` hanya internal.

Pantau dua hitungan berbeda:

- **Tervalidasi:** hardfile yang sudah diperiksa dan disimpan lokal.
- **Terkonfirmasi Google Form:** respons yang mempunyai bukti/konfirmasi sesuai mekanisme yang tersedia.

Contoh: 75/75 tervalidasi dan 39/75 terkonfirmasi berarti seluruh pendataan selesai, tetapi pengiriman belum tuntas. Nomor resmi batch belum difinalisasi. Jangan mengonfirmasi record lain sekadar untuk menaikkan progress.

## Rekonsiliasi dan retry

Browser yang melihat konfirmasi tujuan mencatat `BROWSER_CONFIRMED`, tanpa ID respons API. Jika klik mungkin diterima tetapi konfirmasi tidak terlihat, status menjadi tidak pasti; sistem tidak mengirim ulang otomatis.

Periksa status bersama pihak yang mempunyai bukti yang diperlukan:

- **Sudah terkirim:** catat konfirmasi/reconciliation yang sesuai tanpa membuat respons kedua.
- **Dipastikan belum terkirim:** catat dasar pemeriksaan, lalu jalankan retry eksplisit untuk record tersebut dengan nomor sementara yang sama.
- **Masih belum pasti:** pertahankan status dan nomor; jangan menebak atau mengirim ulang.

Record berikut dalam boks yang sama menunggu record sebelumnya terselesaikan. Boks lain yang siap dapat tetap diproses worker. Klik mulai/retry berulang tidak boleh membuat job atau respons kedua.

Jika receipt sudah tersimpan tetapi aplikasi terputus sebelum finalisasi lokal, lanjutkan sesi; recovery menggunakan receipt untuk menyelesaikan commit, tanpa pengiriman ulang. Jangan membagikan URL prefilled atau log mentah karena berisi metadata arsip.

## Rekap dan tutup sesi

Setelah **seluruh** respons boks terkonfirmasi, aplikasi memfinalisasi nomor resmi secara atomik, menyesuaikan folder lokal dan menyiapkan rekap Excel dari record confirmed. Bila folder/Excel gagal, data dan receipt tetap ada. Pilih **Coba Lagi Rekap Boks**; tindakan itu tidak mengirim ulang Google Form.

Setelah rekap siap, unduh/periksa rekap dan tekan **Tutup Sesi Boks**. Sesi tidak ditutup hanya karena estimasi tercapai. Masukkan nomor boks berikutnya secara manual berdasarkan boks fisik yang dialokasikan, lalu isi tahun default. Boks baru memulai nomor berkas dari 1.

## Offline, jeda dan restart

Login lokal, preprocessing, Gemma terpasang, validasi, MySQL dan storage tetap dapat digunakan tanpa internet. Pendataan satu boks dapat selesai offline. Finalisasi data memakai konfigurasi lokal yang sudah valid; pengiriman Google Form memerlukan internet dan tindakan mulai batch.

Simpan koreksi lalu jeda/logout bila berhenti. Login ulang mungkin diperlukan setelah refresh/restart, tetapi sesi boks, hasil tersimpan, validasi, urutan beku dan unresolved attempts tetap ada. Resume sesuai tahap yang ditampilkan; jangan membuat sesi baru untuk menghindari pekerjaan pengiriman yang belum selesai.

## Sesi hasil pemulihan backup

Sesi aktif yang dipulihkan dari backup perlu diperiksa sebelum pengiriman/penutupan dilanjutkan. Gunakan **Konfirmasi Pemeriksaan Pemulihan** setelah memeriksa original, urutan, nomor dan status respons; isi dasar pemeriksaan yang benar.

Snapshot backup mungkin lebih tua daripada respons Google yang sudah masuk. Karena itu record beku yang belum confirmed serta antrean pengiriman yang belum selesai dapat dikarantina sebagai uncertain. Menyetujui review sesi tidak otomatis berarti semua record belum terkirim. Lakukan rekonsiliasi per record, lalu retry hanya yang dipastikan belum terkirim. Bila rekap hilang/path berubah, pulihkan output lokal tanpa mengirim ulang form.

## Administrator dan bantuan

Administrator mendaftarkan akun, mencocokkan mapping dengan pilihan form yang sebenarnya, mengatur role/status aktif serta mencabut sesi bila diperlukan. Password sementara wajib diganti. Reassignment harus tercatat dan tidak mengubah snapshot identitas arsip historis.

Backup, migrasi dan restore dilakukan operator melalui [guidebook produksi Ubuntu](PRODUCTION_UBUNTU.md). Jangan menimpa database aktif atau menjalankan pengiriman pada salinan restore sebelum status batch diperiksa.

| Kondisi | Tindakan |
|---|---|
| AI lokal/model tidak tersedia | Periksa Ollama/model atau isi manual dari dokumen |
| OCR atau hasil AI kosong | Gunakan foto yang lebih jelas atau penyesuaian gambar, proses ulang bila perlu, atau isi manual; aplikasi tidak beralih ke metode lain |
| Database/storage gagal | Pastikan perubahan benar-benar tersimpan sebelum melanjutkan |
| Mapping Petugas belum sesuai | Simpan pekerjaan lokal dan minta admin memperbaiki mapping sebelum finalisasi/pengiriman |
| Finalisasi ditolak | Selesaikan record belum tervalidasi, proses aktif atau konflik yang disebutkan |
| Pengiriman tidak pasti | Periksa bukti; jangan retry otomatis |
| Rekap gagal sesudah confirmed | Ulangi penyelesaian output, bukan form |
| Duplikat diperingatkan | Cocokkan original; nama perusahaan sama tidak otomatis berarti duplikat |

Rincian aturan dan state tersedia di [alur batch boks](BOX_BATCH_WORKFLOW.md).
