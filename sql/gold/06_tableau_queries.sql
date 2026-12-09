-- Query hanya-baca. Tambahkan filter model_version untuk membandingkan versi tertentu.
-- Model aktif:
SELECT model_version FROM gold.model_activation;

-- Total artikel dan topik model aktif.
SELECT COUNT(*) AS total_articles,COUNT(DISTINCT dominant_topic_id) AS occupied_topics
FROM gold.fact_news WHERE model_version=(SELECT model_version FROM gold.model_activation);
SELECT COUNT(*) AS total_model_topics FROM gold.dim_topic
WHERE model_version=(SELECT model_version FROM gold.model_activation);

-- Jumlah dan persentase artikel per topik, termasuk topik tanpa topik dominan.
SELECT * FROM gold.analytics_topic_summary
WHERE model_version=(SELECT model_version FROM gold.model_activation) ORDER BY article_count DESC;

-- Tren topik; gunakan tanggal, author, topic_name, dan model_version sebagai filter Tableau.
SELECT publication_date,topic_name,model_version,COUNT(*) AS article_count
FROM gold.analytics_news GROUP BY publication_date,topic_name,model_version ORDER BY publication_date;

-- Lima belas keyword dengan probabilitas terhadap seluruh vocabulary topik.
SELECT * FROM gold.analytics_topic_keywords ORDER BY model_version,topic_index,word_rank;

-- Kata benda sebagai petunjuk tambahan untuk interpretasi, bukan batas vocabulary training.
SELECT * FROM gold.analytics_topic_keywords WHERE is_noun ORDER BY model_version,topic_index,word_rank;

-- Seluruh probabilitas artikel; jangan menjumlahkan article_count dari bridge untuk KPI.
SELECT * FROM gold.analytics_document_topics ORDER BY model_version,news_id,probability DESC;

-- Penulis dan distribusi topik dominannya.
SELECT author,topic_name,model_version,COUNT(*) AS article_count
FROM gold.analytics_news GROUP BY author,topic_name,model_version ORDER BY article_count DESC;

-- Artikel paling representatif untuk ditinjau sebelum pemberian nama topik.
SELECT * FROM (
    SELECT n.*,ROW_NUMBER() OVER(PARTITION BY model_version,topic_id
        ORDER BY dominant_topic_probability DESC,news_id) AS representative_rank
    FROM gold.analytics_news n
) r WHERE representative_rank<=5 ORDER BY model_version,topic_index,representative_rank;

-- C_v dari training; perplexity/jumlah dokumen dari hold-out. Model final memakai corpus lengkap.
SELECT * FROM gold.model_evaluations ORDER BY model_version,experiment,n_topics;
