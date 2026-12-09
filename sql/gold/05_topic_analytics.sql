-- Satu baris per artikel dan versi model untuk Tableau.
CREATE OR REPLACE VIEW gold.analytics_news AS
SELECT f.news_id,s.title,s.article_url,s.category AS source_category,
       d.full_date AS publication_date,d.day_name,d.month_name,d.quarter,d.year,
       a.author_name AS author,t.topic_id,t.topic_index,
       COALESCE(t.topic_name,'Topic '||t.topic_index) AS topic_name,
       f.dominant_topic_probability,f.word_count,f.cleaned_word_count,
       CASE WHEN s.published_time_known THEN EXTRACT(HOUR FROM s.published_at AT TIME ZONE 'Asia/Jakarta')::integer END AS published_hour,
       1 AS article_count,f.model_version,f.modeled_at
FROM gold.fact_news f JOIN silver.articles s ON s.article_id=f.news_id
JOIN gold.dim_date d USING(date_id) JOIN gold.dim_author a USING(author_id)
JOIN gold.dim_topic t ON t.topic_id=f.dominant_topic_id;

-- Distribusi lengkap probabilitas topik setiap artikel.
CREATE OR REPLACE VIEW gold.analytics_document_topics AS
SELECT n.*,b.topic_id AS distribution_topic_id,t.topic_index AS distribution_topic_index,
       COALESCE(t.topic_name,'Topic '||t.topic_index) AS distribution_topic_name,b.probability
FROM gold.analytics_news n JOIN gold.bridge_news_topic b ON b.news_id=n.news_id AND b.model_version=n.model_version
JOIN gold.dim_topic t ON t.topic_id=b.topic_id;

-- Keyword dan bobotnya untuk grafik topik.
CREATE OR REPLACE VIEW gold.analytics_topic_keywords AS
SELECT t.model_version,t.topic_id,t.topic_index,
       COALESCE(t.topic_name,'Topic '||t.topic_index) AS topic_name,
       k.keyword,b.word_probability,b.word_rank,b.is_noun
FROM gold.dim_topic t JOIN gold.bridge_topic_keyword b USING(topic_id)
JOIN gold.dim_keyword k USING(keyword_id);

-- Jumlah dan proporsi artikel pada setiap topik.
CREATE OR REPLACE VIEW gold.analytics_topic_summary AS
SELECT t.model_version,t.topic_id,t.topic_index,
       COALESCE(t.topic_name,'Topic '||t.topic_index) AS topic_name,
       COUNT(f.news_id) AS article_count,
       COUNT(f.news_id)::double precision/NULLIF(SUM(COUNT(f.news_id)) OVER(PARTITION BY t.model_version),0) AS article_share
FROM gold.dim_topic t LEFT JOIN gold.fact_news f ON f.dominant_topic_id=t.topic_id
GROUP BY t.model_version,t.topic_id,t.topic_index,t.topic_name;
