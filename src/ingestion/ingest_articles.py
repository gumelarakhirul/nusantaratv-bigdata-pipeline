import json
import sys
from pathlib import Path
from datetime import datetime

from psycopg2.extras import execute_batch

BASE_DIR = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BASE_DIR))

from config.database import get_connection
from src.article_urls import canonical_url, is_news


INPUT_FILE = BASE_DIR / 'data' / 'bronze' / 'bronze_articles.json'

DDL_FILES = [
    "staging/01_create_schemas.sql", "staging/02_create_articles.sql",
    "silver/01_create_articles.sql", "silver/02_create_article_tokens.sql",
    "silver/03_create_article_processing.sql", "silver/04_add_news_corpus.sql",
    "gold/01_create_star_schema.sql", "gold/03_create_article_keywords.sql",
    "gold/04_create_topic_schema.sql", "gold/05_topic_analytics.sql",
]


# Membuat skema dan tabel sesuai urutan dependensinya.
def initialize_schema():
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            for name in DDL_FILES:
                cursor.execute((BASE_DIR / 'sql' / name).read_text(encoding='utf-8'))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

REQUIRED_FIELDS = ['article_id', 'title', 'content', 'article_url', 'published_at']


# Membaca daftar artikel Bronze dan memeriksa format JSON.
def load_bronze_data():
    if not INPUT_FILE.exists():
        raise FileNotFoundError(f'File Bronze tidak ditemukan: {INPUT_FILE}')

    articles = json.loads(INPUT_FILE.read_text(encoding='utf-8'))

    if not isinstance(articles, list):
        raise ValueError('Data Bronze harus berupa list artikel.')

    return articles


# Memeriksa kolom wajib, tipe, batas ukuran, dan zona waktu.
def validate_article(article):
    if not isinstance(article, dict):
        return (False, 'Format artikel bukan object')

    required = set(REQUIRED_FIELDS) | {'category'}
    limits = {'article_id': 64, 'category': 100, 'author': 255}
    for field in required | {"description", "author", "crawled_at"}:
        value = article.get(field)
        if value is None and field not in required:
            continue
        if not isinstance(value, str) or "\x00" in value:
            return (False, f'Field {field} harus berupa teks tanpa NUL')
        if field in required and not value.strip():
            return (False, f'Field {field} kosong')
        if field in limits and len(value) > limits[field]:
            return (False, f'Field {field} terlalu panjang')

    for field in ["published_at", "crawled_at"]:
        value = article.get(field)
        if value is not None:
            try:
                parsed = datetime.fromisoformat(value.replace('Z', '+00:00'))
                if parsed.utcoffset() is None:
                    return (False, f'{field} harus memiliki timezone')
            except ValueError:
                return (False, f'Format {field} tidak valid')

    if not isinstance(article.get('published_time_known', True), bool):
        return (False, 'published_time_known harus boolean')
    if not is_news(article.get('article_url'), article.get('category')):
        return (False, 'Kategori artikel bukan news')

    value = article.get('word_count')
    if value is not None and (
        isinstance(value, bool) or not isinstance(value, int)
        or not 0 <= value <= 2147483647
    ):
        return (False, 'word_count harus integer nonnegatif dalam batas PostgreSQL')

    return (True, None)


# Menyusun nilai artikel sesuai urutan kolom INSERT.
def prepare_article(article):
    return (
        article["article_id"],
        article["title"],
        article["content"],
        article.get("description"),
        article.get("category"),
        article.get("author"),
        article.get("published_at"),
        article["article_url"],
        article.get("crawled_at"),
        int(article.get("word_count") or 0),
        article.get("published_time_known", True),
    )


UPSERT_QUERY = """
INSERT INTO staging.articles (
    article_id, title, content, description, category, author,
    published_at, article_url, crawled_at, word_count, published_time_known
)
VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (article_url)
DO UPDATE SET
    title = EXCLUDED.title,
    content = EXCLUDED.content,
    description = EXCLUDED.description,
    category = EXCLUDED.category,
    author = EXCLUDED.author,
    published_at = EXCLUDED.published_at,
    article_url = EXCLUDED.article_url,
    crawled_at = EXCLUDED.crawled_at,
    word_count = EXCLUDED.word_count,
    published_time_known = EXCLUDED.published_time_known,
    ingested_at = CURRENT_TIMESTAMP
WHERE (staging.articles.title, staging.articles.content, staging.articles.description,
       staging.articles.category, staging.articles.author, staging.articles.published_at,
       staging.articles.article_url, staging.articles.crawled_at, staging.articles.word_count, staging.articles.published_time_known)
IS DISTINCT FROM
      (EXCLUDED.title, EXCLUDED.content, EXCLUDED.description, EXCLUDED.category,
       EXCLUDED.author, EXCLUDED.published_at, EXCLUDED.article_url,
       EXCLUDED.crawled_at, EXCLUDED.word_count, EXCLUDED.published_time_known);
"""


# Memvalidasi artikel unik lalu melakukan sisip atau perbarui ke staging.
def main():
    print('Ingestion: JSON Bronze -> staging Neon')

    articles = load_bronze_data()

    valid_articles = []
    rejected_articles = []
    seen_ids = set()
    seen_urls = set()

    for index, article in enumerate(articles, start=1):
        is_valid, error = validate_article(article)

        if not is_valid:
            rejected_articles.append((index, error))
            continue

        article_id = article['article_id']
        article = dict(article, article_url=canonical_url(article['article_url']), category='news')
        if article['article_url'] in seen_urls:
            continue
        seen_urls.add(article['article_url'])

        if article_id in seen_ids:
            rejected_articles.append((index, 'Duplikasi article_id dalam Bronze'))
            continue

        seen_ids.add(article_id)
        valid_articles.append(prepare_article(article))

    print(f'Total Bronze  : {len(articles)}')
    print(f'Data valid    : {len(valid_articles)}')
    print(f'Data ditolak  : {len(rejected_articles)}')

    for index, error in rejected_articles[:10]:
        print(f"[DITOLAK] Artikel #{index}: {error}")

    if not valid_articles:
        print('Tidak ada artikel news valid untuk dimasukkan; data lama dipertahankan.')
        return

    connection = get_connection()

    try:
        with connection.cursor() as cursor:
            execute_batch(cursor, UPSERT_QUERY, valid_articles, page_size=100)

        connection.commit()

        with connection.cursor() as cursor:
            cursor.execute('SELECT COUNT(*) FROM staging.articles')
            total_database = cursor.fetchone()[0]

        print('INGESTION BERHASIL')
        print(f'Data diproses : {len(valid_articles)}')
        print(f'Total staging : {total_database}')
        print('Tabel         : staging.articles')

    except Exception:
        connection.rollback()
        raise

    finally:
        connection.close()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser(description='Menyiapkan tabel atau memasukkan artikel Bronze.')
    parser.add_argument('--initialize', action='store_true', help='Hanya membuat tabel warehouse.')
    args = parser.parse_args()
    if args.initialize:
        initialize_schema()
    else:
        main()
