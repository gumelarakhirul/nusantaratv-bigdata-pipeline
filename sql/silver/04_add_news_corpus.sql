-- Migrasi aditif: teks asli dan seluruh artikel lama tetap dipertahankan.
ALTER TABLE silver.articles ADD COLUMN IF NOT EXISTS cleaned_content TEXT;
ALTER TABLE silver.articles ADD COLUMN IF NOT EXISTS tokens JSONB;
ALTER TABLE silver.articles ADD COLUMN IF NOT EXISTS cleaned_word_count INTEGER
    CHECK (cleaned_word_count >= 0);
ALTER TABLE silver.articles ADD COLUMN IF NOT EXISTS preprocessing_at TIMESTAMPTZ;
CREATE INDEX IF NOT EXISTS idx_silver_articles_category ON silver.articles(category);

-- Gagal dengan aman bila database lama memiliki URL ganda; tidak menghapus baris.
CREATE UNIQUE INDEX IF NOT EXISTS uq_staging_article_url ON staging.articles(article_url);
CREATE UNIQUE INDEX IF NOT EXISTS uq_silver_article_url ON silver.articles(article_url);

-- Situs dapat menampilkan tanggal saja; jangan menganggap tengah malam sebagai jam aktual.
ALTER TABLE staging.articles ADD COLUMN IF NOT EXISTS published_time_known BOOLEAN NOT NULL DEFAULT TRUE;
ALTER TABLE silver.articles ADD COLUMN IF NOT EXISTS published_time_known BOOLEAN NOT NULL DEFAULT TRUE;
