"""Cleaning dan NLP news; isi asli dan kategori lain tetap dipertahankan."""
import hashlib
import logging
from collections import Counter
from contextlib import suppress
from datetime import datetime
from psycopg2.extras import Json, execute_values
from config.database import get_connection
from config.article_urls import is_news
from src.transformation.nlp_preprocessing import preprocess, signature

SOURCE_QUERY = """SELECT article_id,title,content,description,category,author,
    published_at,article_url,crawled_at,published_time_known FROM staging.articles
    WHERE lower(trim(category))='news' AND article_url LIKE 'https://www.nusantaratv.com/news/%'
    ORDER BY article_id"""


# Tolak tanggal tanpa timezone agar tanggal dan jam analisis konsisten.
def parse_datetime(value):
    if not isinstance(value, datetime):
        value = datetime.fromisoformat(str(value).replace('Z', '+00:00'))
    if value.utcoffset() is None:
        raise ValueError('Tanggal wajib memiliki timezone')
    return value


# Rapikan metadata tanpa mengganti isi asli artikel.
def transform_article(row):
    article_id, title, content, description, category, author, published, url, crawled, time_known = row
    if not is_news(url, category) or not isinstance(content, str) or not content.strip() or not title:
        raise ValueError('Artikel news tidak valid')
    return (article_id, ' '.join(title.split()), content, description, 'news',
            author.strip() if author else None, parse_datetime(published), url,
            parse_datetime(crawled) if crawled else None, len(content.split()), time_known)


# Tutup koneksi sebelum NLP agar tidak memegang transaksi selama perhitungan.
def read_snapshot():
    conn = get_connection()
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cursor:
            cursor.execute(SOURCE_QUERY)
            rows = cursor.fetchall()
            cursor.execute('SELECT article_id,content_hash,nlp_signature FROM silver.article_processing')
            states = {row[0]: row[1:] for row in cursor.fetchall()}
            cursor.execute('SELECT article_id FROM silver.articles WHERE cleaned_content IS NOT NULL')
            completed = {row[0] for row in cursor.fetchall()}
        return rows, states, completed
    finally:
        conn.close()


# Simpan artikel, token, dan status dalam satu transaksi dengan pemeriksaan sumber.
def save_results(snapshot, rows, tokens, states):
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout='30s'")
            cursor.execute('LOCK TABLE staging.articles IN SHARE MODE')
            cursor.execute('LOCK TABLE silver.articles,silver.article_tokens,silver.article_processing IN SHARE ROW EXCLUSIVE MODE')
            cursor.execute(SOURCE_QUERY)
            if cursor.fetchall() != snapshot:
                raise RuntimeError('Sumber berubah selama NLP; ulangi task')
            execute_values(cursor, """INSERT INTO silver.articles
                (article_id,title,content,description,category,author,published_at,
                 article_url,crawled_at,word_count,published_time_known,cleaned_content,tokens,cleaned_word_count,preprocessing_at)
                VALUES %s
                ON CONFLICT(article_id) DO UPDATE SET title=EXCLUDED.title,content=EXCLUDED.content,
                description=EXCLUDED.description,category=EXCLUDED.category,author=EXCLUDED.author,
                published_at=EXCLUDED.published_at,article_url=EXCLUDED.article_url,
                crawled_at=EXCLUDED.crawled_at,word_count=EXCLUDED.word_count,
                published_time_known=EXCLUDED.published_time_known,
                cleaned_content=EXCLUDED.cleaned_content,tokens=EXCLUDED.tokens,
                cleaned_word_count=EXCLUDED.cleaned_word_count,preprocessing_at=CURRENT_TIMESTAMP,
                transformed_at=CURRENT_TIMESTAMP""", rows, template="(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,CURRENT_TIMESTAMP)", page_size=1000)
            cursor.execute('DELETE FROM silver.article_tokens WHERE article_id=ANY(%s)', ([row[0] for row in rows],))
            execute_values(cursor, 'INSERT INTO silver.article_tokens(article_id,token,frequency) VALUES %s', tokens, page_size=1000)
            execute_values(cursor, """INSERT INTO silver.article_processing(article_id,content_hash,nlp_signature)
                VALUES %s ON CONFLICT(article_id) DO UPDATE SET
                content_hash=EXCLUDED.content_hash,nlp_signature=EXCLUDED.nlp_signature,
                processed_at=CURRENT_TIMESTAMP""", states)
        conn.commit()
    except Exception:
        with suppress(Exception):
            conn.rollback()
        raise
    finally:
        conn.close()


# Artikel kosong tetap tercatat di Silver, tetapi tidak masuk corpus modeling.
def main():
    snapshot, previous, completed = read_snapshot()
    if not snapshot:
        raise ValueError('Corpus news pada staging kosong')
    nlp_signature = signature()
    rows, token_rows, states = [], [], []
    for index, source in enumerate(snapshot, 1):
        article = transform_article(source)
        source_hash = hashlib.sha256(repr(source).encode()).hexdigest()
        if previous.get(article[0]) == (source_hash, nlp_signature) and article[0] in completed:
            continue
        tokens = preprocess(article[2])
        rows.append((*article, ' '.join(tokens), Json(tokens), len(tokens)))
        token_rows.extend((article[0], token, count) for token, count in Counter(tokens).items())
        states.append((article[0], source_hash, nlp_signature))
        logging.info('NLP %s/%s: %s token', index, len(snapshot), len(tokens))
    if rows:
        save_results(snapshot, rows, token_rows, states)
    print(f'Silver news: {len(snapshot)} | Diproses: {len(rows)} | Kosong: {sum(row[-1] == 0 for row in rows)}', flush=True)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO)
    main()
