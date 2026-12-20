# Rencana perbaikan menyeluruh — 20 Desember 2026

Baseline sumber: `dd613a0`. Perubahan dilakukan pada checkout pengembangan;
database operasional, layanan aktif, kredensial, dan Google Form produksi tidak
diubah. Pengujian database menggunakan instance terpisah pada port 13306.

## Arsitektur yang dipertahankan

Streamlit memakai MySQL sebagai sumber kebenaran. Dokumen asli berada pada
filesystem lokal. Antrean MySQL menghubungkan UI dengan worker RapidOCR →
Gemma `gemma4:e4b` di Ollama lokal dan worker Google Form Playwright terpisah.
Validasi dilakukan per hardfile, sedangkan pengiriman dilakukan per batch boks.
Nomor boks dimasukkan manual; nomor berkas final hanya ditetapkan sesudah seluruh
respons batch terkonfirmasi. Tidak ada penggantian framework atau model.

## Temuan awal dan urutan pekerjaan

| Tahap | Bukti awal | Perubahan yang direncanakan |
|---|---|---|
| 1 | Evaluator menyaring kegagalan; ground truth kosong mendapat kecocokan sempurna | Denominator eksplisit, UNSCORABLE, metrik keseluruhan dan bersyarat terpisah |
| 1 | Manifest kosong dapat lolos; folder original dan ZIP berbeda | Pemeriksaan identitas/hash/jumlah, paket original + manifest + rekap |
| 1 | Pemeriksaan rekap hanya header | Bandingkan isi workbook dengan record terkonfirmasi |
| 1 | Backup/restore membaca seluruh anggota ZIP ke RAM | Streaming, integritas, enkripsi opsional, publikasi terpisah dan prosedur restore |
| 1 | Celah crash sesudah status kegagalan submission tersimpan | Pemulihan status lokal dari bukti durable; UNCERTAIN tidak diulang otomatis |
| 2 | Upload dan pembacaan masih membutuhkan tombol tambahan | Draft dan permintaan pembacaan atomik; penjadwalan ulang ketika kapasitas tersedia |
| 2 | Koreksi lintas tab masih last-write-wins | Versi record dan penolakan pembaruan dari versi lama |
| 2 | Data boks beku tidak dapat dibuka sebelum pengiriman | Pembatalan finalisasi bersyarat dan pengambilalihan batch tercatat |
| 3 | Worker menampung semua halaman PDF; prompt perlu memperjelas alamat lanjutan | Pemrosesan halaman bertahap, batas raster, metrik tahap, kontrak dua field |
| 3 | Kode TOTP dapat digunakan kembali; riwayat difilter di Python | Counter atomik, query terotorisasi dengan filter dan pagination SQL |
| 4 | Beban historis bukan 30 petugas dengan dokumen berbeda dan kontinu | Harness burst/continuous terisolasi, fase waktu manual vs assisted, UAT belum dinilai |
| 5 | Panduan tersebar antara hasil historis dan implementasi kini | Laporan temuan/status, diagram, migrasi, deployment/rollback, batas bukti |

Migrasi baru bersifat additive, diperiksa sebelum setiap DDL, dan tetap memakai
snapshot privat sebelum migrasi. Migrasi lama tidak ditulis ulang. Tidak ada
record historis maupun dokumen original yang dihapus.

## Verifikasi

Setiap masalah mendapat regression test sebelum perbaikan. Pengujian murni
menggunakan fixture sintetis dan direktori sementara. Integrasi MySQL dijalankan
serial pada database `_test`; browser menggunakan fixture lokal. Seluruh suite
lama dipertahankan. Gate statement coverage tetap minimal 90%; branch coverage
dilaporkan terpisah. Benchmark AI aktual, kemampuan 30 petugas, restore lapangan,
dan UAT hanya dinyatakan berhasil jika benar-benar diukur.

Hasil aktual, daftar file, risiko tersisa, dan status setiap temuan dicatat pada
laporan akhir sesudah integrasi dan pengujian.
