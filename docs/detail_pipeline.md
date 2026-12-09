# Nusantara TV News Topic Modeling

Pipeline berita kategori **news** dari Nusantara TV menggunakan Requests,
BeautifulSoup, PostgreSQL Neon, Apache Airflow, nlp-id, scikit-learn LDA, dan Tableau.
Kategori website adalah metadata penyaringan, bukan label training.

```text
Website news -> JSON Bronze -> staging.articles
 -> Silver (teks asli + corpus nlp-id)
 -> CountVectorizer -> LDA training/inference -> Gold topik -> CSV -> Tableau
```

## Menjalankan

Siapkan Docker Desktop (Linux containers), internet, database Neon, dan `.env`
proyek. Koneksi memakai `DATABASE_URL` SSL. Kredensial tidak disertakan Git.

```powershell
git clone <URL_REPOSITORY>
cd nusantaratv-bigdata
docker compose up -d --build
```

Buka **http://localhost:18080**, login `admin` dengan `AIRFLOW_ADMIN_PASSWORD`.
Aktifkan keempat DAG, pastikan tidak ada rangkaian aktif, lalu trigger
**ntv_01_crawling** menggunakan **Single Run**. DAG berikutnya dipicu berurutan.
Jadwal otomatis **07.00 WIB** memerlukan komputer, Docker, dan internet aktif.
Task pemicu dapat berstatus Deferred saat menunggu DAG berikutnya selesai.

| DAG | Task |
|---|---|
| `ntv_01_crawling` | `collect_urls` -> `scrape_details` |
| `ntv_02_ingestion` | `initialize_schema` -> `ingest_articles` |
| `ntv_03_transformation` | `transform_silver` |
| `ntv_04_analytics` | `topic_modeling` -> `validate_and_export` -> `visualize_topics` |

Airflow memakai Python bawaannya untuk orkestrasi. Script NLP berjalan dengan
`/opt/pipeline/bin/python` di lingkungan terpisah agar dependensinya kompatibel.
Resource NLTK dan model POS disiapkan saat build image.

## Crawling dan Bronze

- Hanya URL artikel `/news/<slug>` yang diterima; tujuh kategori lain ditolak.
- URL dinormalisasi: HTTPS, host www, tanpa query/fragmen dan trailing slash.
- ID baru berasal dari hash URL; ID lama dipertahankan melalui pencocokan URL.
- URL staging dan checkpoint lokal digunakan untuk melewati artikel tersimpan.
- Session, CSRF, pagination, dan endpoint load more tetap digunakan.
- Robots.txt diperiksa, request memakai timeout, retry, logging, dan jeda.
- URL gambar tidak dikumpulkan. Kategori URL/canonical/metadata diperiksa di detail.
- Target default 100 artikel belum tersimpan, maksimal 100 batch. Target dapat
  tidak tercapai bila halaman habis, akses dibatasi, atau validasi gagal.
- `bronze_articles.json` menyimpan isi asli sebelum NLP, termasuk artikel lama.
  Snapshot checkpoint disimpan di `data/bronze/archive/` sebelum diperbarui.
- Artikel non-news tetap disimpan tetapi disaring dari ingestion/modeling.
- Jika sumber hanya mencantumkan tanggal, `published_time_known=false`; jam di
  dataset analitik menjadi NULL. Tengah malam bukan dianggap jam terbit aktual.

| Konfigurasi | Bawaan | Fungsi |
|---|---|---|
| `CRAWL_TARGET_ARTICLES` | 100 | Target URL artikel belum tersimpan per run. |
| `CRAWL_MAX_BATCHES` | 100 | Batas penelusuran load more. |
| `CRAWL_REQUEST_DELAY` | 3 | Jeda minimal detik; crawl-delay robots juga diperhatikan. |

## Ingestion dan Silver

Ingestion memvalidasi tipe, field wajib, timezone, jumlah kata, kategori news,
dan URL. Upsert berdasarkan URL mencegah duplikasi tanpa mengubah ID lama.
Inisialisasi menjalankan DDL idempoten; tidak menghapus tabel atau data lama.

Preprocessing isi lengkap artikel mengikuti urutan:

```text
Cleaning -> Case folding -> Hapus HTML/URL/angka/simbol -> Tokenisasi
 -> Stopword Indonesia -> Custom stopword -> Lemmatization -> Validasi token
```

Lemmatizer, stopword, dan POS berasal dari **nlp-id**. Kamus tambahan hanya
berisi identitas penerbit dan kata editorial umum. Kata domain ASTRAtech tidak
langsung disalin. Fungsi POS membantu peninjauan keyword NN/NNP; vocabulary
training tidak dibatasi hanya kata benda. Model POS upstream v10 dibuat dengan
scikit-learn 1.5.1, sedangkan nlp-id terbaru mensyaratkan 1.8.0. Peringatan
kompatibilitas dicatat pada metadata model dan tidak disembunyikan. Penanda POS
adalah petunjuk interpretasi yang perlu ditinjau, bukan label training atau
hasil evaluasi akurasi POS.

`silver.articles` menyimpan `content` asli serta `cleaned_content`, `tokens`,
`word_count`, `cleaned_word_count`, dan `preprocessing_at`. Token dan frekuensi
juga tersedia di `silver.article_tokens`. Artikel kosong setelah preprocessing
tetap tercatat di Silver tetapi tidak masuk model.

`silver.article_processing` menandai versi preprocessing. Artikel yang sama
dilewati; perubahan sumber/aturan diproses ulang. Koneksi database ditutup saat
NLP berlangsung, kemudian hasil disimpan dalam satu transaksi setelah snapshot
sumber diperiksa kembali.

## Feature extraction, training, dan evaluasi

Input LDA adalah **Bag of Words**, bukan TF-IDF atau kategori website.

```python
CountVectorizer(ngram_range=(1, 2), max_df=0.95, min_df=1)
LatentDirichletAllocation(n_components=10, random_state=42)
```

Sepuluh topik adalah salah satu kandidat; jumlah terpilih berasal dari eksperimen
K = **3, 5, 7, 10, 12, 15**. Untuk corpus minimal 200 dokumen, eksperimen tambahan
memakai `min_df=2`, `max_df=0.90`. Split training/evaluasi tetap 80/20 dengan seed
42. Vocabulary hanya dipelajari dari training sehingga data evaluasi tidak bocor.

Metrik aktual yang disimpan:

- **C_v coherence**, dihitung Gensim pada teks training dengan unigram/bigram.
- **Perplexity**, dihitung pada dokumen evaluasi yang memiliki vocabulary dikenal.
- **Topic diversity**, proporsi keyword unik dari 15 keyword teratas setiap topik.
- Topik terisi dan jumlah dokumen evaluasi berdasarkan topik dominan.

Rekomendasi otomatis menggabungkan peringkat C_v (40%), perplexity (25%),
diversity (20%), dan cakupan topik (15%). Ini alat bantu, bukan bukti bahwa topik
sudah bermakna secara manusia. Perplexity dari vocabulary berbeda tidak dapat
dibandingkan langsung sebagai kualitas absolut; peringkat lintas konfigurasi
ini bersifat heuristik dan harus dibaca bersama coherence, diversity, serta
interpretasi artikel. Analis perlu memeriksa keyword dan artikel
representatif sebelum memberi nama. Model final dilatih pada corpus lengkap
setelah pemilihan. Perplexity dan jumlah dokumen per topik memakai split evaluasi;
C_v memakai teks training agar kata topik yang tidak muncul di hold-out tidak
menghasilkan skor tidak terdefinisi. C_v bukan skor generalisasi held-out.

Artifact per versi disimpan di `data/models/<model_version>/`:

```text
model.joblib
vectorizer.joblib
metadata.json
visualizations/
  intertopic_distance.html
  model_evaluation.png
  topic_<index>_wordcloud.png
```

Model aktif ditentukan `gold.model_activation`. Artifact merupakan pasangan
model/vectorizer yang sama dan hanya dimuat dari penyimpanan terpercaya.
Untuk pindah laptop inference, salin folder artifact versi aktif juga.

| Konfigurasi | Bawaan | Fungsi |
|---|---|---|
| `LDA_TOPIC_CANDIDATES` | 3,5,7,10,12,15 | Kandidat jumlah topik. |
| `LDA_MAX_ITER` | 10 | Iterasi LDA per eksperimen dan model final. |
| `LDA_DF_EXPERIMENT` | 1 | Jalankan eksperimen min_df/max_df pada corpus cukup besar. |
| `LDA_RETRAIN_DAYS` | 30 | Umur model sebelum training ulang; 0 menonaktifkan batas umur. |
| `LDA_MODEL_DIR` | data/models | Lokasi artifact; gunakan jalur absolut jika diubah. |

Run biasa memakai model aktif untuk inference artikel baru/berubah. Training
terjadi saat belum ada model, aturan NLP berubah, umur model melewati batas,
atau retraining diminta eksplisit. Artikel tanpa satu pun kata dalam vocabulary
model ditolak untuk modeling sampai retraining, bukan diberi distribusi semu.

## Gold dan Star Schema

```mermaid
erDiagram
  DIM_DATE ||--o{ FACT_NEWS : tanggal
  DIM_AUTHOR ||--o{ FACT_NEWS : penulis
  MODEL_RUNS ||--o{ DIM_TOPIC : versi
  MODEL_RUNS ||--o{ FACT_NEWS : versi
  DIM_TOPIC ||--o{ FACT_NEWS : dominan
  FACT_NEWS ||--|{ BRIDGE_NEWS_TOPIC : distribusi
  DIM_TOPIC ||--o{ BRIDGE_NEWS_TOPIC : topik
  DIM_TOPIC ||--|{ BRIDGE_TOPIC_KEYWORD : kata
  DIM_KEYWORD ||--o{ BRIDGE_TOPIC_KEYWORD : keyword
```

| Tabel | Isi |
|---|---|
| `gold.fact_news` | Artikel per versi, tanggal/penulis, topik dominan, probabilitas, jumlah kata. |
| `gold.dim_date` | Tanggal, hari, bulan, nama bulan, kuartal, tahun. |
| `gold.dim_author` | Nama penulis. |
| `gold.dim_topic` | ID berversi, indeks model, nama opsional, 15 keyword teratas. |
| `gold.dim_keyword` | Keyword unik termasuk frasa bigram. |
| `gold.bridge_news_topic` | Seluruh probabilitas topik setiap artikel, bukan hanya dominan. |
| `gold.bridge_topic_keyword` | 15 keyword teratas, rank, probabilitas kata, dan penanda NN/NNP. |
| `gold.model_runs` | Versi model, corpus hash, aturan NLP, dan metadata evaluasi. |
| `gold.model_evaluations` | Hasil eksperimen per K dan konfigurasi vectorizer. |
| `gold.model_activation` | Versi yang digunakan untuk inference berikutnya. |

Kunci fakta `(news_id, model_version)` mempertahankan hasil beberapa versi.
ID topik berformat `<model_version>:<topic_index>` sehingga tidak bertabrakan.
Foreign key, unique constraint, check probabilitas, dan indeks diterapkan.
Tabel kategori/fakta lama dipertahankan sebagai data arsip dan tidak menjadi
sumber analisis LDA.

Probabilitas artikel harus berjumlah satu dengan toleransi 1e-8. Bobot kata
LDA dinormalisasi terhadap seluruh vocabulary topik; 15 kata teratas tidak
harus berjumlah 100% karena kata lain tetap memiliki probabilitas.

## Interpretasi dan penamaan

Topik awal bernama **Topic 0**, **Topic 1**, dan seterusnya. Label tidak berasal
dari kategori website dan tidak ditentukan sebelum training.

Periksa `gold.analytics_topic_keywords` (opsional filter `is_noun`) serta lima
artikel representatif melalui `sql/gold/06_tableau_queries.sql`. Setelah ditinjau:

```powershell
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.label_topics --version VERSI_MODEL --index 0 --name "NAMA_HASIL_TINJAUAN"
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.export_analytics
```

Nama dapat diubah tanpa training ulang. Selalu gunakan versi model yang benar.

## Tableau dan visualisasi

CSV baru berada di `data/processed/`:

| File | Kegunaan |
|---|---|
| `nusantaratv_lda_news.csv` | Satu artikel per versi: KPI, topik dominan, tren, penulis, daftar artikel. |
| `nusantaratv_topics.csv` | Seluruh topik termasuk yang tidak dominan pada artikel manapun. |
| `nusantaratv_topic_keywords.csv` | Word cloud dan top keyword per topik, bobot dan POS. |
| `nusantaratv_document_topics.csv` | Seluruh distribusi probabilitas artikel-topik. |
| `nusantaratv_model_evaluations.csv` | C_v, perplexity, diversity, dan distribusi dokumen evaluasi. |
| `manifest.json` | Versi model aktif pada saat ekspor. |

Buka **tableau/Nusantara TV LDA.twb**. Workbook berisi dashboard ringkasan,
keyword/penulis, eksplorasi artikel, dan evaluasi. Jika path berbeda, arahkan
koneksi ke CSV proyek pada laptop tersebut. Pilih versi model yang ingin dibaca;
filter tanggal, penulis, dan topik tersedia pada worksheet terkait. Filter tanggal/penulis
berlaku pada data artikel; judul dapat dipilih untuk membaca probabilitas artikel
dan `is_noun` membantu meninjau keyword NN/NNP. Bobot keyword merupakan properti
versi model dan
tidak dihitung ulang hanya karena filter tanggal berubah.

Gunakan COUNTD(news_id) untuk KPI artikel saat memakai distribusi bridge.
Jangan SUM(article_count) pada dataset bridge karena setiap artikel memiliki
satu baris untuk setiap topik. Gunakan dataset satu-artikel untuk tren/penulis.
Word cloud menggambarkan bobot kata model per topik, bukan frekuensi global.

Di Tableau, refresh seluruh sumber setelah exporter selesai. Refresh manual.
Word cloud membaca bobot dari Gold. pyLDAvis memakai artifact model yang
terdaftar di Gold dan distribusi dokumen dari bridge Gold. Peta jarak topik dibuka di browser melalui
`data/models/<versi>/visualizations/intertopic_distance.html`; ini artifact
pyLDAvis untuk melihat jarak antartopik. Urutannya mengikuti indeks model.
Nomor pada pyLDAvis dimulai dari 1: nomor 1 pada peta sesuai `topic_index=0` di Gold.

Workbook `Tableau Big Data.twb` dan CSV kategori lama tidak ditimpa.
Untuk membuat kembali workbook LDA pada laptop sendiri:

```powershell
python -m scripts.build_tableau_lda
```

Script ini memerlukan lima CSV LDA hasil ekspor. Workbook yang dihasilkan perlu
dibuka di Tableau untuk pemeriksaan tampilan dan penyesuaian filter dashboard.

## Perintah operasional

Inisialisasi/migrasi tanpa menghapus data:

```powershell
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.ingestion.ingest_articles --initialize
```

Training ulang eksplisit, lalu ekspor dan visualisasi:

```powershell
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.topic_modeling --retrain
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.export_analytics
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.visualize_topics
```

Ekspor saja di laptop lain yang menggunakan Neon sama:

```powershell
docker compose exec -w /opt/project airflow /opt/pipeline/bin/python -m src.analytics.export_analytics
```

Pemeriksaan layanan dan DAG:

```powershell
docker compose ps
docker compose exec airflow python /opt/project/config/start_airflow.py dags list-import-errors
docker compose exec airflow python /opt/project/config/start_airflow.py dags list
```

Setelah mengubah `.env`, jalankan `docker compose up -d` ketika tidak ada task
aktif. Untuk berhenti gunakan `docker compose stop`. Jangan menghapus volume
atau data untuk melakukan pembaruan aplikasi.

## Pengujian

Untuk Python lokal gunakan versi 3.12:

```powershell
python -m pip install -r requirements.txt
python docker/setup_nlp.py
python -B -m unittest discover -s tests -v
python -m src.analytics.export_analytics --check
```

Unit test tidak mengubah database. Validasi warehouse hanya-baca. Pengujian
migrasi, ingestion, training, dan inference harus dilakukan pada branch Neon
sementara terlebih dahulu. Jangan menunjuk pengujian mutasi ke database utama.

## Struktur file

```text
config/
  database.py                   koneksi SSL Neon
  start_airflow.py              startup dan konfigurasi Airflow
dags/
  news_pipeline.py              empat DAG berantai
docker/
  airflow.Dockerfile            image Airflow dan environment pipeline
  requirements-airflow.txt      dependensi orkestrasi
  setup_nlp.py                  resource nlp-id, NLTK, dan POS
src/
  article_urls.py               normalisasi URL dan penyaringan news
src/crawling/
  crawler.py                    URL, robots, CSRF, parsing, dan checkpoint
src/ingestion/
  ingest_articles.py            validasi dan upsert news berdasarkan URL
src/transformation/
  nlp_preprocessing.py          cleaning, stopword, lemma, dan bantuan POS
  transform_silver.py           corpus bersih dan status preprocessing
  transform_gold.py             transaksi registry, fakta, dimensi, dan bridge
src/analytics/
  topic_modeling.py              training, evaluasi, versioning, dan inference
  label_topics.py               penamaan topik oleh analis
  export_analytics.py           validasi Gold, CSV, dan manifest
  visualize_topics.py           pyLDAvis, evaluasi, dan word cloud
sql/staging/
  01_create_schemas.sql          schema database
  02_create_articles.sql        tabel artikel masuk
sql/silver/
  01_create_articles.sql         artikel sumber
  02_create_article_tokens.sql   token dan frekuensi
  03_create_article_processing.sql  penanda preprocessing
  04_add_news_corpus.sql         migrasi corpus dan identitas URL unik
sql/gold/
  01_create_star_schema.sql      dimensi bersama dan tabel kategori arsip
  02_analytics_dataset.sql       query kategori arsip
  03_create_article_keywords.sql   keyword arsip
  04_create_topic_schema.sql     registry model dan star schema topik
  05_topic_analytics.sql         view analitik LDA
  06_tableau_queries.sql         query baca untuk Tableau dan peninjauan
scripts/
  build_tableau_lda.py           pembuat workbook LDA terpisah
tests/
  test_pipeline.py              pengujian aturan pipeline
requirements.txt                dependensi environment pipeline
docker-compose.yml              layanan, port, dan volume
.env.example                    template konfigurasi
.gitignore                      pengecualian rahasia dan artifact lokal
.dockerignore                   batasan build context
data/bronze/                    JSON dan arsip raw (tidak masuk Git)
data/models/                    model berversi (tidak masuk Git)
data/processed/                 CSV dan manifest (tidak masuk Git)
tableau/
  Nusantara TV LDA.twb           dashboard topik
  Tableau Big Data.twb           workbook pengguna
```

Migrasi tambahan: `sql/silver/04_add_news_corpus.sql`,
`sql/gold/04_create_topic_schema.sql`, dan `sql/gold/05_topic_analytics.sql`.
Query Tableau terdapat di `sql/gold/06_tableau_queries.sql`.

## Dasar implementasi

Materi `LDA.pptx` menekankan pembelajaran tanpa label, distribusi kata-topik,
dan distribusi topik-dokumen. Referensi `topic_modelling_pipeline-master.zip`
memberi contoh nlp-id dan CountVectorizer unigram/bigram. Implementasi ini
menambahkan evaluasi held-out, versioning, inference, dan transaksi warehouse.
Kredensial hardcode, penghapusan tabel, dan penonaktifan verifikasi TLS dari
contoh referensi tidak digunakan.

- [nlp-id](https://github.com/kumparan/nlp-id)
- [scikit-learn LDA](https://scikit-learn.org/stable/modules/generated/sklearn.decomposition.LatentDirichletAllocation.html)
- [Gensim C_v](https://radimrehurek.com/gensim/models/coherencemodel.html)

Konten berita milik penerbitnya. Pengumpulan dilakukan untuk pendidikan dengan
memperhatikan robots.txt dan batas akses situs.

## Hasil validasi aktual - 9 Desember 2026

Model `20261209T023445Z-f5ea4201` dilatih dari 743 artikel news: 594 untuk training dan 149 untuk evaluasi. Model final direfit pada 743 artikel. Setelah uji Airflow, 747 artikel sudah dipetakan menggunakan model yang sama.

Rekomendasi gabungan: **5 topik**, `min_df=2;max_df=0.9`. C_v training **0.559742**, perplexity hold-out **12501.39**, diversity **0.76**. Angka ini bukan akurasi klasifikasi.

| Vectorizer | K | C_v training | Perplexity hold-out | Diversity | Dokumen evaluasi per topik | Dipilih |
|---|---:|---:|---:|---:|---|---|
| min_df=1;max_df=0.95 | 3 | 0.637748 | 116000.42 | 0.5333 | [80, 15, 54] | - |
| min_df=1;max_df=0.95 | 5 | 0.646789 | 300932.68 | 0.4933 | [34, 10, 28, 55, 22] | - |
| min_df=1;max_df=0.95 | 7 | 0.617397 | 614943.82 | 0.5619 | [35, 6, 21, 42, 18, 23, 4] | - |
| min_df=1;max_df=0.95 | 10 | 0.599069 | 1398815.85 | 0.5933 | [25, 6, 16, 29, 13, 9, 2, 5, 27, 17] | - |
| min_df=1;max_df=0.95 | 12 | 0.608530 | 2186672.33 | 0.5833 | [19, 3, 17, 20, 14, 6, 3, 5, 23, 23, 4, 12] | - |
| min_df=1;max_df=0.95 | 15 | 0.616676 | 3857881.22 | 0.5867 | [16, 4, 15, 8, 12, 7, 2, 5, 23, 21, 8, 11, 8, 5, 4] | - |
| min_df=2;max_df=0.9 | 3 | 0.485706 | 8708.06 | 0.8000 | [40, 43, 66] | - |
| min_df=2;max_df=0.9 | 5 | 0.559742 | 12501.39 | 0.7600 | [37, 23, 30, 19, 40] | Ya |
| min_df=2;max_df=0.9 | 7 | 0.534579 | 16883.29 | 0.7333 | [22, 23, 31, 21, 37, 5, 10] | - |
| min_df=2;max_df=0.9 | 10 | 0.524458 | 23572.86 | 0.7267 | [18, 20, 32, 15, 30, 5, 9, 7, 3, 10] | - |
| min_df=2;max_df=0.9 | 12 | 0.519156 | 29007.39 | 0.6944 | [19, 20, 27, 12, 13, 5, 7, 6, 3, 9, 2, 26] | - |
| min_df=2;max_df=0.9 | 15 | 0.538563 | 37374.44 | 0.6400 | [12, 18, 20, 11, 7, 7, 3, 1, 3, 12, 2, 21, 26, 3, 3] | - |

Keyword model final (probabilitas kata dinormalisasi atas seluruh vocabulary):

| Topic ID | Artikel dominan | 15 keyword teratas dan probabilitas |
|---|---:|---|
| Topic 0 | 149 | presiden (1.19%), gibran (1.07%), hukum (0.82%), wakil (0.82%), dpr (0.74%), undang (0.71%), jokowi (0.67%), ijazah (0.61%), wakil presiden (0.61%), nusantara (0.58%), indonesia (0.54%), politik (0.52%), sidang (0.47%), partai (0.46%), ketua (0.46%) |
| Topic 1 | 188 | prabowo (1.30%), presiden (0.94%), sadap (0.70%), negara (0.69%), duga (0.69%), polri (0.60%), polisi (0.57%), kapolri (0.57%), hukum (0.55%), presiden prabowo (0.52%), nusantara (0.48%), pimpin (0.46%), sangka (0.46%), indonesia (0.46%), tindak (0.45%) |
| Topic 2 | 197 | program (0.81%), masyarakat (0.69%), anak (0.67%), pemerintah (0.66%), indonesia (0.59%), menteri (0.55%), tingkat (0.54%), bangun (0.52%), kuat (0.51%), layan (0.50%), hingga (0.47%), kerja (0.46%), jalan (0.42%), sekolah (0.42%), manfaat (0.42%) |
| Topic 3 | 104 | daerah (0.98%), pemerintah (0.63%), menteri (0.60%), kepala (0.44%), masyarakat (0.43%), duga (0.42%), nusantara (0.42%), kota (0.38%), tito (0.33%), jalan (0.33%), polisi (0.33%), hingga (0.32%), negeri (0.32%), tni (0.31%), pemerintah daerah (0.30%) |
| Topic 4 | 109 | presiden (1.07%), bakar (0.66%), prabowo (0.55%), jawa (0.49%), karhutla (0.48%), indonesia (0.47%), nusantara (0.45%), temu (0.44%), hutan (0.44%), gibran (0.40%), presiden prabowo (0.37%), wakil (0.34%), negara (0.32%), mpr (0.32%), barat (0.32%) |

Tinjauan awal keyword dan dua artikel paling representatif per topik menunjukkan:

- Topic 0: politik, jabatan publik, dan proses hukum (contoh sidang ijazah/Jokowi dan dukungan kepada Dasco).
- Topic 1: kepemimpinan nasional serta isu keamanan; artikel AHY juga berada dalam kelompok ini.
- Topic 2: layanan publik, kesehatan, dan pendidikan (contoh BPOM dan stunting).
- Topic 3: pemerintahan daerah dan kesiapsiagaan (contoh Kemendagri/Pemda).
- Topic 4: campuran lingkungan/karhutla dan kegiatan nasional/daerah; contoh penghargaan KPID menunjukkan kelompok ini belum sepenuhnya homogen.

Ini interpretasi awal analis, bukan nama yang dibuat LDA. `topic_name` tetap
kosong agar penamaan dilakukan setelah peninjauan. Topik masih saling tumpang
tindih; lima topik merupakan rekomendasi eksperimen ini, bukan jumlah universal
yang pasti benar.

Pemeriksaan aktual:

- 12 unit test lolos pada Python lokal dan image Linux.
- Tiga artikel news aktual diuji pada branch Neon sementara; ingestion ulang tidak menggandakan URL.
- Inference artikel baru memakai versi model yang sama; pengulangan tidak menambah fakta.
- Dokumen uji kosong tidak masuk model; kategori non-news tidak masuk Gold LDA.
- Foreign key menolak relasi rusak; penamaan topik pascatraining berhasil diuji.
- 747 fakta utama, 3,735 baris distribusi artikel-topik, dan 75 baris keyword topik.
- Seluruh jumlah probabilitas artikel memenuhi toleransi 1e-8.
- Seluruh 977 artikel awal dipertahankan. Uji Airflow menambah empat news aktual: total 981 artikel staging (747 news dan 234 kategori lainnya).
- Pengulangan Silver pada database utama memproses 0 artikel; inference memproses 0 artikel.
- Image Docker berhasil dibangun; keempat DAG diimpor dan menyelesaikan rantai aktual dengan status Success. Satu jadwal tertunda dan jadwal hari ini dijalankan dengan target uji dua artikel per run; konfigurasi kemudian dikembalikan ke 100 artikel.
- pyLDAvis, grafik evaluasi, dan lima word cloud berhasil dibuat.
- Workbook LDA memiliki 15 worksheet dan 4 dashboard; XML dan sumber CSV diperiksa, tampilan akhir belum diuji melalui GUI Tableau.

Peringatan resource POS lintas versi dicatat pada `metadata.json`. Corpus,
model/vectorizer, metrik, dan topik berasal dari eksekusi aktual; tidak ada nilai
hasil yang dibuat sebagai ilustrasi.

### Dashboard dan Story Tableau

Buka `tableau/Nusantara TV LDA.twb`, lalu pilih tab **Story Analisis Berita Nusantara TV**. Gunakan langkah bernomor atau panah untuk berpindah:

1. **Ringkasan Topik**: total berita, total topik, distribusi, persentase, dan tren.
2. **Keyword dan Penulis**: kata pembentuk topik dan produktivitas penulis.
3. **Eksplorasi Artikel**: daftar artikel serta probabilitas setiap topik.
4. **Evaluasi Model**: perbandingan coherence, perplexity, dan keragaman topik.

Setiap dashboard juga tersedia sebagai tab terpisah. Seluruhnya menggunakan CSV hasil ekspor pipeline dan versi model aktif. Setelah ekspor terbaru, refresh sumber data di Tableau. Story menyediakan navigasi antar-dashboard; pemilihan filter di worksheet berbeda tidak otomatis menjadi filter global lintas sumber CSV.
