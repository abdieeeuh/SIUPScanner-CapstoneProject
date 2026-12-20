# Evaluasi lokal

Evaluator menggunakan **RapidOCR + Gemma lokal (`gemma4:e4b`)**. Pengujian ini tidak mengirim Google Form dan tidak menyediakan mode pembacaan produksi lainnya. Jalankan hanya pada lingkungan pengujian terisolasi, dengan dokumen yang telah memperoleh izin. Target penelitian awal 50–100 hardfile dengan variasi kualitas, ukuran dan halaman; angka ini merupakan rencana dataset, bukan jumlah yang telah diuji.

## Manifest penelitian

```bash
python -m benchmarks.evaluate MANIFEST_PRIVAT.json --output .local/evaluation/hasil-v2.json
```

Satu item `documents` mewakili **satu hardfile**. `pages` berisi path JPG/JPEG/PNG relatif terhadap direktori manifest, sesuai urutan halaman. PDF harus dirender menjadi halaman relevan terlebih dahulu. Jangan menghitung tiap halaman sebagai hardfile berbeda. Contoh berikut merupakan struktur sintetis, bukan ground truth atau hasil penelitian:

```json
{
  "approved_for_research": true,
  "split": "test",
  "preprocessing": "normal",
  "hardware_notes": "Isi CPU, core, RAM, GPU jika ada, OS dan driver aktual",
  "documents": [{
    "id": "sampel-001",
    "pages": ["halaman-1.png", "halaman-2.png"],
    "ground_truth": {
      "nama_perusahaan": "Anotasi nama resmi yang diperiksa manusia",
      "alamat": "Anotasi seluruh alamat yang benar-benar tercantum"
    },
    "address_components": {
      "street": "Bagian jalan yang dianotasi manusia",
      "district": {"value": null, "scorable": false}
    },
    "human_review": {
      "nama_perusahaan": {"hallucination": false, "human_corrected": false}
    }
  }]
}
```

Manifest wajib berupa objek dengan izin boolean `true`, split `development` atau `test`, daftar hardfile tidak kosong, ID unik, halaman tidak kosong, serta tepat dua referensi. Validasi struktur, tipe, path dan anotasi selesai sebelum mengakses model. Path absolut/keluar direktori, berkas tidak tersedia dan duplikasi halaman dalam satu hardfile ditolak. Referensi boleh berupa teks, `null`, atau objek `{"value": null, "scorable": false}`. Anotasi ambigu atau tidak dapat dinilai wajib ditandai tidak dapat diskor. Referensi `scorable: true` harus memuat teks nonkosong; jangan menggunakan tebakan atau keluaran AI sebagai ground truth.

Pisahkan development dan test set berdasarkan hardfile; halaman dari hardfile yang sama tidak boleh berada di dua split. Gunakan development set untuk pemilihan prompt/preprocessing. Bekukan prompt dan konfigurasi sebelum pengujian test set, dan dokumentasikan pemeriksa serta versi anotasi. Pilihan preprocessing terisolasi untuk eksperimen: `normal`, `original`, `faded`, `dark`, `yellowed`, `clahe`, `otsu`, `adaptive`; ini tidak menambah pengaturan di aplikasi produksi.

Halaman didekode, diproses dan dilepas satu per satu. Batas per hardfile: 100 halaman, 25 MiB per berkas, 100 MiB total berkas, 40 juta piksel per halaman dan satu juta karakter OCR. Melampaui batas dicatat sebagai kegagalan pengukuran, tanpa pemotongan teks diam-diam. Gambar rusak, format aktual tidak sesuai ekstensi, kegagalan OCR/inferensi dan timeout tetap menghasilkan baris pengukuran gagal. Original tidak diubah. OCR kosong/gagal tidak memanggil metode alternatif. Status teknis/kelengkapan hasil: `FAILED`, `EMPTY`, `PARTIAL`, `COMPLETE`; status ini tidak menyatakan bahwa isi hasil benar.

## Definisi metrik versi 2.0.0

Hasil mencantumkan `metrics_version` dan objek `denominators`. Jangan menggabungkan skor versi lama dengan versi ini. Nilai metrik tanpa denominator yang memenuhi syarat adalah `null`, bukan nol atau kecocokan sempurna.

| Metrik | Pembilang | Denominator |
|---|---|---|
| `processing_availability_rate` | Pekerjaan yang menghasilkan metode RapidOCR + Gemma sesuai kontrak dan model tersedia | Semua hardfile yang diminta, termasuk gagal |
| `conditional_extraction_accuracy` | Kedua field cocok setelah normalisasi dan pekerjaan tersedia | Hardfile tersedia dengan kedua referensi dapat diskor |
| `overall_extraction_success_rate` | Kedua field cocok setelah normalisasi dan pekerjaan tersedia | Semua hardfile dengan kedua referensi dapat diskor, termasuk pekerjaan gagal |
| `company/address_exact_match_rate` | Field yang identik, termasuk kapitalisasi dan tanda baca | Field referensi dapat diskor pada pekerjaan tersedia |
| `company/address_normalized_match_rate` | Field cocok setelah casefold, penggantian tanda baca dengan spasi dan perapian spasi | Field referensi dapat diskor pada pekerjaan tersedia |
| `company/address_overall_*_rate` | Field cocok dan pekerjaan tersedia | Semua referensi field dapat diskor, termasuk pekerjaan gagal |
| `field_completion_rate` | Field berisi teks nonkosong | Dua field × semua hardfile |
| `extraction_failure_rate` | Pekerjaan tidak tersedia, atau kedua field kosong | Semua hardfile |
| `incomplete_extraction_rate` | Sedikitnya satu field kosong | Semua hardfile |
| `hallucination_rate` / `human_correction_rate` | Anotasi manusia bernilai `true` | Hanya field dengan anotasi boolean metrik tersebut |

Exact match, normalized match, similarity, CER dan WER bernilai `null` dengan `score_status: UNSCORABLE` bila referensi kosong, null atau tidak dapat dinilai. Kegagalan ekstraksi terhadap referensi nonkosong tetap dapat diskor sebagai gagal pada metrik keseluruhan. CER adalah jarak Levenshtein karakter dibagi jumlah karakter referensi; WER menggunakan token yang dipisahkan whitespace. CER/WER dapat melebihi 1. Similarity menggunakan `SequenceMatcher`; ketiganya adalah rata-rata per field pada pekerjaan tersedia, bukan ukuran keberhasilan end-to-end. Ketidakcocokan teks tidak otomatis membuktikan hallucination. Tanpa penilaian manusia eksplisit, hallucination dan correction tetap `null` dengan denominator nol.

`address_components` opsional menerima `street`, `building_number`, `rt_rw`, `hamlet`, `village`, `district`, `city`, `province`, `postal_code`. Nilai merupakan teks yang dianotasi manusia atau referensi tidak dapat dinilai. `surface_text_coverage` mengukur keberadaan urutan token komponen tersebut dalam hasil alamat, dengan batas token; tidak melakukan pelengkapan wilayah, geocoding atau penilaian kebenaran semantik. Komponen tanpa anotasi tidak masuk denominator. Lakukan pemeriksaan manusia terpisah untuk alamat yang mengandung komponen serupa milik pihak lain.

Setiap hasil menyimpan metode aktual, informasi model/digest dan versi runtime dari health check, konfigurasi inferensi, platform, durasi OCR dan inferensi, CPU process time serta peak RSS Linux. Peak RSS bersifat kumulatif sepanjang proses, bukan RAM eksklusif satu hardfile. Belum ada pengukuran GPU otomatis. `average_processing_seconds` mencakup semua percobaan termasuk gagal; `conditional_average_processing_seconds` hanya pekerjaan tersedia.

## Efisiensi pendataan dan uji beban

`manual_workflow_seconds` dan `assisted_workflow_seconds` opsional harus diisi bersama dari observasi aktual yang sebanding. Nilai manual harus positif dan assisted tidak negatif, keduanya finite. Assisted mencakup pengambilan foto/upload, antrean, pemrosesan, verifikasi, koreksi, Google Form dan konfirmasi. Rumus: `(manual − assisted) / manual × 100%`. Durasi inferensi tidak sama dengan durasi kerja petugas atau durasi penyelesaian boks; pisahkan waktu aktif petugas dan waktu sistem jika pekerjaan paralel.

Gunakan [pengukuran efisiensi](efficiency.py) untuk rincian tahap kerja dan pasangan pengamatan, serta [panduan concurrency](../docs/CONCURRENCY.md) untuk skenario 1/5/10/20/30 petugas, burst/continuous, dan batas interpretasi hasil simulasi. Jangan menggunakan database atau Google Form operasional untuk load test. Kapasitas 30 petugas memerlukan pengukuran aktual berkelanjutan di hardware sasaran; RAM 32 GB saja belum membuktikannya.

## Pengujian development smoke yang dapat dilanjutkan

```bash
python -m benchmarks.training_smoke MANIFEST_PRIVAT.json --output .local/evaluation/smoke-v2.json --modes ocr
```

Manifest smoke memerlukan `approved_for_local_testing: true`, `split: "development_smoke"`, `source_directory` eksplisit, `ocr_engine: "RapidOCR"`, serta array `samples` tidak kosong dengan ID unik, `pages` dan dua `reference` berisi `value`/`scorable`:

```json
{
  "approved_for_local_testing": true,
  "split": "development_smoke",
  "source_directory": "/lokasi/privat/berizin",
  "ocr_engine": "RapidOCR",
  "samples": [{
    "id": "contoh-001",
    "pages": ["halaman-1.jpg"],
    "reference": {
      "nama_perusahaan": {"value": "Anotasi manusia", "scorable": true},
      "alamat": {"value": null, "scorable": false}
    }
  }]
}
```

Pengelompokan hardfile dan referensi yang hanya ditinjau agen tetap memerlukan validasi petugas. Smoke menggunakan definisi metrik v2 yang sama: `scored_fields` menghitung seluruh field dapat diskor termasuk pekerjaan gagal, `conditional_scored_fields` hanya yang tersedia. Sampel kecil smoke bukan klaim akurasi penelitian. Pemantauan host CPU/RAM berjalan selama inferensi; mencakup pekerjaan host lain dan bukan konsumsi eksklusif model.

Resume mencocokkan versi metrik, kontrak pipeline, hash sumber, konfigurasi dan digest model; OCR/inferensi selesai tidak diulang. Hash dihitung secara streaming. Perubahan versi/model/manifest/config memerlukan output baru. Flag `--modes` hanya menerima `ocr`.

Untuk menerapkan referensi yang telah diperiksa ulang tanpa inferensi:

```bash
cp .local/evaluation/hasil-lama.json .local/evaluation/hasil-rescore-v2.json
python -m benchmarks.training_smoke MANIFEST_REFERENSI_PRIVAT.json --output .local/evaluation/hasil-rescore-v2.json --rescore-only
```

Rescoring memeriksa hash dokumen, mempertahankan hasil mentah, metode dan timing inferensi, lalu mencatat versi, waktu, hash referensi baru serta `scoring_history` berisi skor/ringkasan sebelumnya. Metode historis tidak diganti labelnya dan tidak dijalankan kembali. Resume versi baru menolak output legacy; gunakan salinan terpisah untuk rescoring. Hasil empat pendekatan lama tetap catatan historis dan tidak membuktikan kinerja pipeline saat ini.

## Beban antrean burst dan continuous

`benchmarks.load_test` hanya menerima database lokal berakhiran `_test` pada port
**13306**. Jangan menargetkan database operasional. Antrean test harus kosong dan
tidak dipakai suite/worker lain. Script membuat akun/draft sintetis lalu membersihkan
fixture miliknya. Tidak membuat submission Google Form. Dokumen berbeda dibangkitkan
untuk engine simulated; variasi ini menguji antrean/penyimpanan, bukan akurasi OCR.

```bash
python -m benchmarks.load_test --clients 30 --workers 1 --engine simulated \
  --pattern continuous --jobs-per-client 3 --interval-seconds 0.1 \
  --output .local/evaluation/queue-continuous-30.json
```

Jalankan skenario clients **1, 5, 10, 20, 30**, masing-masing burst dan continuous.
Untuk pengujian kapasitas yang representatif, gunakan durasi kedatangan dan jumlah
hardfile yang menyerupai kerja petugas (misalnya satu boks per petugas), dokumen
berbeda/berizin, variasi ukuran/kualitas/halaman dan waktu cukup untuk mencapai
steady state. Contoh singkat tiga pekerjaan bukan bukti sustained capacity.

```bash
python -m benchmarks.load_test --clients 30 --workers 1 --engine local \
  --manifest /lokasi/privat/manifest-berizin.json \
  --pattern continuous --jobs-per-client 75 --interval-seconds 30 \
  --max-seconds 14400 --output .local/evaluation/local-continuous-30.json
```

Manifest harus memenuhi kontrak penelitian di atas dan memuat dokumen berbeda
sebanyak pekerjaan. `--document` lama masih tersedia untuk reproduksi historis;
pengulangan satu file ditampilkan sebagai distinct_documents=1, bukan dataset
representatif. Uji local memakai model/server test terpisah yang sudah diotorisasi;
jangan mengganggu inference operasional atau menganggap konfigurasi default cepat.

Laporan memisahkan engine/pattern, requested/success/failed/unfinished/incomplete,
throughput, enqueue/poll/queue/end-to-end p50/p95/p99, CPU host, peak memory host,
RSS proses Python, disk dan koneksi database. RSS proses Python **tidak** mencakup
Ollama eksternal; CPU/memory host juga memuat proses lain. Recovery worker diuji
pada integration tests terpisah dan ditandai NOT_EXERCISED pada load harness ini.
Tidak ada pengukuran throughput Google Form dari script; gunakan fixture lokal
atau form test berizin, bukan load terhadap produksi.

## Waktu manual dan assisted

Gunakan `TimingRecorder` di `benchmarks/efficiency.py` untuk merekam waktu aktual
per tahap dengan jam monoton. Simpan JSON daftar pengamatan berpasangan: pair_id,
method manual/assisted, difficulty, document_count dan events. Setiap event memiliki
stage, started_seconds, finished_seconds dan officer_id (null untuk kerja sistem).
Tahap yang tidak diukur tetap null, bukan nol. Jangan mengisi angka ilustrasi lalu
melaporkannya sebagai hasil petugas.

```bash
python -m benchmarks.efficiency --input /lokasi/privat/observasi-aktual.json \
  --output .local/evaluation/workflow-aktual.json
```

Tool menolak pasangan hilang, jumlah/kesulitan tidak sebanding dan interval tidak
valid. Wall time dihitung dari rentang event; kerja petugas menggunakan gabungan
interval per petugas agar event paralel tidak dihitung dua kali. Efisiensi memakai
((manual wall time − assisted wall time)/manual wall time) × 100%. Nilai negatif
tetap dilaporkan. Hasil belum mengukur efisiensi jika tahapan awal/akhir tidak
diobservasi; laporkan missing_stages dan protokol observasi bersama hasilnya.

## Kerahasiaan dan status validasi

Output memuat teks perusahaan/alamat serta anotasi; lindungi seperti original. Penulisan JSON memakai staging privat, permission `0600` dan penggantian atomik. Jangan commit manifest privat, OCR, hasil atau dokumen uji. Dokumen sumber, split dan izin tidak dibuktikan otomatis hanya karena flag manifest bernilai true; penanggung jawab penelitian tetap harus memverifikasinya.

[Catatan evaluasi historis](../docs/TRAINING_EVALUATION.md) dipertahankan terpisah. Perubahan evaluator diverifikasi dengan fixture sintetis dan mock; hasil tersebut adalah hasil pengujian perangkat lunak, bukan benchmark model, UAT petugas, pengukuran kecepatan produksi atau bukti akurasi 50–100 hardfile. Jalankan benchmark aktual hanya setelah dataset, anotasi, izin, hardware dan pemisahan lingkungan siap.

Referensi API: [Ollama chat](https://docs.ollama.com/api/chat), [structured output](https://docs.ollama.com/capabilities/structured-outputs), [Gemma 4 E4B](https://ollama.com/library/gemma4:e4b).
