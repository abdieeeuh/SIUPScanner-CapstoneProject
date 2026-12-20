# Pengiriman otomatis Google Form yang diotorisasi

Orkestrasi sesi baru menggunakan batch boks setelah finalisasi seluruh data, bukan pengiriman pada setiap validasi. Transport Apps Script tetap opsional dan nonaktif tanpa akses/otorisasi pemilik form. Lihat [alur batch boks](BOX_BATCH_WORKFLOW.md).

Implementasi client dan bridge Apps Script tersedia, tetapi **belum diaktifkan atau diuji ke Google**. Pada sesi pengembangan ini pengguna menyatakan tidak mempunyai akses pemilik/editor form. Endpoint pemilik dan secret belum tersedia. Prefilled form dan konfirmasi petugas tetap menjadi alur operasional sampai pemilik form memasang bridge.

Bridge menggunakan API resmi Apps Script `Form.createResponse()`, `FormResponse.withItemResponse()` dan `FormResponse.submit()`. ID bukti diterima dari `FormResponse.getId()`, yang baru tersedia sesudah submit. Ini memerlukan otorisasi akun pemilik/editor; tautan form publik saja tidak memberikan akses tersebut. Lihat [Form](https://developers.google.com/apps-script/reference/forms/form) dan [FormResponse](https://developers.google.com/apps-script/reference/forms/form-response).

## Berkas dan batas tanggung jawab

- `modules/automatic_submission.py`: client server lokal, HMAC request/receipt, batas endpoint dan penanganan uncertainty.
- `integrations/google_forms/Code.gs`: bridge milik pemilik form, validasi delapan pertanyaan, ledger persisten dan submit resmi.
- `integrations/google_forms/appsscript.json`: runtime V8 dan scope form/spreadsheet yang perlu disetujui pemilik.
- `tests/test_automatic_submission.py`: kontrak HTTP sintetis dan eksekusi source Apps Script dengan mock Forms/Sheets lokal.

Tidak ada POST ke endpoint internal/undocumented Google Forms. Tidak ada bypass login, CAPTCHA atau pembatasan Google Workspace. Jika kebijakan pemilik tidak mengizinkan bridge web app yang diautentikasi HMAC, tetap gunakan prefill atau sediakan gateway resmi yang disetujui administrator Workspace.

## Pemasangan oleh pemilik form

1. Pemilik membuat project Apps Script dan menyalin `Code.gs` serta manifest. Gunakan **test form yang disetujui** terlebih dahulu.
2. Atur Script Properties secara privat:

| Property | Isi |
|---|---|
| `FORM_ID` | ID form dari URL editor, bukan ID publik `/d/e/...` |
| `EXPECTED_PUBLISHED_FORM_ID` | ID publik form tujuan/test form yang benar |
| `SHARED_SECRET` | Secret acak minimal 32 karakter, dibagikan hanya ke server Arsip Vision |
| `AUTO_SUBMIT_ENABLED` | `false` saat persiapan; `true` hanya setelah mapping dan test form lulus |
| `LEDGER_SPREADSHEET_ID` | Spreadsheet privat khusus ledger; boleh kosong sebelum setup |

3. Jalankan `initializeAuthorizedLedger()` sebagai pemilik. Fungsi memeriksa target form dan menyiapkan ledger privat, tanpa membuat response atau mengubah pertanyaan/settings form. Jika spreadsheet ID kosong, fungsi membuat spreadsheet privat di akun pemilik.
4. Verifikasi delapan judul pertanyaan sesuai `config/google_form.json`. Script menyelesaikan mapping melalui `form.getItems()` dan judul sebenarnya; **entry IDs prefill bukan item IDs Apps Script**. Duplicate/missing/extra question, pilihan Petugas/kondisi/jumlah yang salah, atau tipe pertanyaan yang belum didukung menyebabkan penolakan.
5. Deploy sebagai Web app menggunakan akun pemilik yang telah mengotorisasi scope Forms dan Sheets. Batasi akses sesuai kebijakan Workspace. Client ini memerlukan URL deployment `/macros/s/.../exec` yang dapat menerima request server HMAC; deployment yang mengharuskan interactive Google login tidak dapat diakses tanpa gateway OAuth tambahan.
6. Lakukan uji idempotency, timeout dan recovery pada test form. Baru setelah pemilik menyetujui hasilnya, konfigurasi form produksi, redeploy versi yang telah ditinjau, lalu aktifkan di server lokal.

Form produksi yang sudah dibaca sebelumnya mempunyai public ID `1FAIpQLSce2Z13DUiDvqrvWCkgjElwXWyvJyRGD2o4ZoP9BzJGngzZew`. Nilai ini **bukan** `FORM_ID` editor dan tidak dapat dipakai untuk memperoleh izin owner. Jangan membuat response pengujian pada form produksi tanpa persetujuan pemilik.

## Konfigurasi server lokal

```dotenv
GOOGLE_FORM_AUTO_ENABLED=false
GOOGLE_FORM_AUTO_ENDPOINT=
GOOGLE_FORM_AUTO_SECRET=
GOOGLE_FORM_AUTO_TIMEOUT=30
```

Isi endpoint HTTPS deployment dan secret melalui `.env` privat setelah pemasangan owner. Jangan kirim secret melalui chat, URL/query string, application log atau analytics. Restart aplikasi setelah perubahan environment.

Endpoint awal dibatasi tepat ke `https://script.google.com/macros/s/DEPLOYMENT/exec`. ContentService Google mengalihkan hasil ke URL sementara di `script.googleusercontent.com`; client hanya melakukan GET untuk mengambil hasil, tanpa meneruskan POST body. Pengalihan ke host lain ditolak. Perilaku pengalihan ini didokumentasikan pada [Content Service](https://developers.google.com/apps-script/guides/content#redirects).

## Integrasi transaksi lokal

Tanggung jawab service lokal sebelum request:

1. Validasi sesi login/role/penanggung jawab dan status verifikasi manusia.
2. Lock sesi boks, ambil nomor provisional untuk head antrean, validasi delapan field dan mapping Petugas.
3. Buat **satu UUID submission** serta SHA-256 canonical payload; simpan keduanya secara permanen bersama snapshot metadata sebelum HTTP.
4. Lepaskan transaksi database sebelum jaringan. Kirim request menggunakan `AutomaticFormClient.submit(record, uuid_yang_tersimpan)`.
5. Finalisasi nomor hanya jika hasil `SUBMITTED` mempunyai key/hash/nonce yang sesuai, signature valid dan `remote_response_id` nyata. Konfirmasi remote lokal harus tetap idempotent dalam transaksi.

`canonical_payload(record)` mengembalikan delapan field form dan fingerprint. Client sendiri menolak `verification_status` selain `TERVERIFIKASI` dan tidak mengirim original, OCR, path penyimpanan, password atau data akun tambahan.

| Status transport | Tindakan lokal |
|---|---|
| `SUBMITTED` | Simpan ID respons dan finalisasi tepat sekali |
| `NOT_FOUND` | Hasil lookup saja; bukan izin membuat UUID baru atau melepas reservasi otomatis |
| `UNCERTAIN` | Pertahankan nomor/snapshot/key; lookup atau rekonsiliasi sebelum tindakan lain |
| `REJECTED` | Periksa konfigurasi/validasi; jangan menganggap ada konfirmasi remote |
| `UNAVAILABLE` | Simpan pending; gunakan alur manual bila belum ada request otomatis yang tidak pasti |

Jangan menggabungkan alur manual dengan submission otomatis yang masih `UNCERTAIN`: respons otomatis yang terlambat dan pengiriman manual bisa menduplikasi hardfile. Retry harus memakai UUID dan payload yang sama. Payload berubah memerlukan rekonsiliasi sebelumnya, bukan sekadar UUID baru.

## Idempotency dan keterbatasan yang disengaja

Request dan receipt ditandatangani HMAC-SHA256. Request mempunyai timestamp batas 300 detik dan nonce; receipt harus mengembalikan nonce/key/hash yang sama. Secret tidak dimasukkan ke isi data form. Script tidak mencatat payload atau nama/nomor identitas petugas pada log/ledger; ledger menyimpan key, hash, state, response ID dan waktu.

`LockService` menserialisasi claim/submit. Sebelum `submit()`, ledger Sheet menyimpan `SENDING` dan di-flush. Setelah submit berhasil, ID response disimpan sebagai `SUBMITTED`. Duplicate UUID dengan fingerprint sama mengembalikan receipt sebelumnya; fingerprint berbeda ditolak. Ledger persisten tidak bergantung pada cache atau browser.

Google Form dan Google Sheet bukan satu transaksi atomik. Jika proses mati setelah form menerima response tetapi sebelum ID tercatat, state `SENDING` diperlakukan `UNCERTAIN` dan **tidak dikirim ulang**. Pemilik perlu memeriksa respons melalui akses Forms yang sah, memperoleh ID response sebenarnya, lalu menjalankan `reconcileExistingResponse(uuid, responseId)` dari wrapper owner. Helper memeriksa bahwa delapan jawaban response tersebut mempunyai fingerprint sama sebelum menandainya `SUBMITTED`.

Tidak tersedia endpoint untuk menghapus claim uncertainty atau menandainya belum terkirim. Jangan menghapus/mengubah ledger secara manual untuk memaksa retry. Retensi, kuota, backup ledger dan akses editor adalah tanggung jawab pemilik. Antrean lokal dibatasi; keberhasilan 30 pengguna tetap tergantung kuota Google, jaringan dan runtime inference lokal, bukan hanya kemampuan client HTTP.

## Bukti pengujian

Run lokal yang benar-benar dijalankan:

```bash
/tmp/arsip-test-env/bin/python -m pytest tests/test_automatic_submission.py -q
node --check < integrations/google_forms/Code.gs
/tmp/arsip-test-env/bin/python -m ruff check modules/automatic_submission.py tests/test_automatic_submission.py
```

Saat modul diperkenalkan, RED berupa `ModuleNotFoundError` dicatat; setelah implementasi **20 tests lulus**, pemeriksaan syntax Node dan Ruff lulus. Empat test menjalankan source Apps Script sebenarnya di Node VM dengan mock lokal, menguji satu submit untuk UUID berulang, penolakan hash berbeda, dan tidak ada resend sesudah crash submit/penyimpanan receipt.

Bukti tersebut menguji kontrak dan failure handling, **bukan deployment Google atau penerimaan response produksi**. Aktivasi end-to-end masih terblokir oleh tidak tersedianya akses pemilik/editor, endpoint berizin dan secret. Tidak ada data arsip nyata yang dikirim dalam pengujian modul ini.
