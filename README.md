# Nusantara TV News Pipeline

A Python pipeline that collects Nusantara TV news, models topics and prepares PostgreSQL data for Tableau using Apache Airflow.

## Start here

[Open `dags/news_pipeline.py`](dags/news_pipeline.py)

Follow the Airflow DAG to see task dependencies. Review [the database configuration](config/database.py) and [Tableau preparation script](scripts/build_tableau_lda.py) to trace the output.

## Local environment

Review [.env.example](.env.example) and [the Compose services](docker-compose.yml). Set local values in an untracked `.env` file before running `docker compose up -d --build`.

<details>
<summary>Original project documentation</summary>

# Nusantara TV: Analisis Topik Berita

Proyek ini mengambil berita Nusantara TV, membersihkan teks, menemukan topik
menggunakan LDA, lalu menampilkan hasilnya di Tableau.

## Alur singkat

```text
Ambil berita -> Simpan di Neon -> Bersihkan teks -> LDA -> CSV -> Tableau
```

- **Ambil berita:** crawling mencari URL, scraping mengambil judul dan isi artikel.
- **Simpan:** ingestion memasukkan artikel ke database Neon tanpa menduplikasi URL.
- **Bersihkan:** preprocessing NLP menyiapkan teks untuk dianalisis.
- **Analisis:** LDA menemukan kelompok topik berdasarkan kata-kata dalam berita.
- **Tampilkan:** hasil diekspor ke CSV untuk dashboard dan Story Tableau.

Airflow menjalankan seluruh urutan tersebut secara otomatis.

## Cara menjalankan

Buka Docker Desktop. Di terminal folder proyek, jalankan:

```powershell
docker compose up -d --build
```

Dependensi Python dipasang saat Docker melakukan build. Proyek memerlukan
internet dan file `.env` yang sudah tersedia.

1. Buka **http://localhost:18080** (atau port `AIRFLOW_UI_PORT`).
2. Login sebagai **admin**, menggunakan `AIRFLOW_ADMIN_PASSWORD`.
3. Aktifkan keempat DAG.
4. Jika tidak ada rangkaian yang sedang berjalan, trigger **ntv_01_crawling**,
   pilih **Single Run**, lalu klik **Trigger**.
5. Tunggu sampai keempat DAG berstatus **Success**.

Cukup trigger DAG pertama; DAG lainnya berjalan berurutan.
Status **Deferred** pada task pemicu berarti sedang menunggu DAG berikutnya.

| DAG | Tugas |
|---|---|
| `ntv_01_crawling` | Mencari dan mengambil artikel baru. |
| `ntv_02_ingestion` | Membuat tabel yang diperlukan dan menyimpan artikel. |
| `ntv_03_transformation` | Membersihkan teks dan menyiapkan token. |
| `ntv_04_analytics` | Menjalankan LDA, menyimpan hasil, dan mengekspor CSV. |

Jadwal otomatis berjalan **07.00 WIB**, selama komputer, Docker, dan internet
aktif. Target pengambilan adalah **100 artikel baru kategori News per run**;
hasilnya bisa lebih sedikit jika artikel yang tersedia terbatas.

## Python lokal tanpa virtual environment

Untuk menjalankan modul langsung dari terminal, gunakan Python 3.12:

```powershell
python -m pip install -r requirements.txt
python docker/setup_nlp.py
```

Paket terpasang pada Python lokal, tanpa folder `.venv`. Jika menjalankan
pipeline lewat Docker saja, pemasangan lokal ini tidak diperlukan.

## Membuka hasil di Tableau

Buka **tableau/Nusantara TV LDA.twb**, lalu pilih tab
**Story Analisis Berita Nusantara TV**. Urutannya:

1. **Ringkasan Topik**: jumlah berita, topik, dan tren.
2. **Keyword dan Penulis**: kata pembentuk topik dan penulis berita.
3. **Eksplorasi Artikel**: isi daftar artikel dan probabilitas topiknya.
4. **Evaluasi Model**: perbandingan hasil eksperimen LDA.

CSV berada di `data/processed/`. Setelah pipeline selesai, lakukan **Refresh**
pada sumber data Tableau. Jika file tidak ditemukan, arahkan koneksinya ke CSV
di folder tersebut. CSV dan file model lokal tidak ikut dibagikan melalui Git.

## Fungsi folder

| Folder | Isi |
|---|---|
| `src/crawling/` | Pengambilan URL dan isi berita. |
| `src/ingestion/` | Penyimpanan artikel ke Neon. |
| `src/transformation/` | Preprocessing teks dan penyimpanan hasil Gold. |
| `src/analytics/` | LDA, ekspor CSV, dan visualisasi model. |
| `dags/` | Urutan dan jadwal otomatis Airflow. |
| `config/` | Koneksi database dan pengaturan startup Airflow. |
| `sql/` | Struktur tabel dan query analitik. |
| `docker/` | Lingkungan Python dan dependensi. |
| `data/` | Artikel mentah, model LDA, dan CSV Tableau. |
| `tableau/` | Workbook dashboard dan Story. |
| `scripts/` | Pembuatan workbook Tableau. |

Penjelasan teknis, metode evaluasi, dan perintah tambahan tersedia di
[detail pipeline](docs/detail_pipeline.md).

</details>
