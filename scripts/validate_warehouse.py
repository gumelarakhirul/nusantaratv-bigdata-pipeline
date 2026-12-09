"""Pemeriksaan database hanya-baca untuk pipeline topik."""
from config.database import get_connection
from src.analytics.export_analytics import validate


# Periksa Gold dan cakupan corpus tanpa memperbarui baris.
def main():
    conn = get_connection()
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cursor:
            validate(cursor)
            cursor.execute('SELECT model_version FROM gold.model_activation')
            active = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM gold.fact_news WHERE model_version=%s',(active,))
            count = cursor.fetchone()[0]
            cursor.execute('SELECT COUNT(*) FROM gold.dim_topic WHERE model_version=%s',(active,))
            topics = cursor.fetchone()[0]
            cursor.execute("""SELECT COUNT(*) FROM silver.articles s JOIN silver.article_processing p USING(article_id)
                JOIN gold.model_runs m ON m.preprocessing_signature=p.nlp_signature
                WHERE m.model_version=%s AND lower(s.category)='news' AND s.cleaned_word_count>0
                AND NOT EXISTS (SELECT 1 FROM gold.fact_news f WHERE f.news_id=s.article_id AND f.model_version=m.model_version
                                AND f.content_hash=p.content_hash)""",(active,))
            pending = cursor.fetchone()[0]
            if pending:
                raise ValueError(f'{pending} artikel belum dipetakan pada model aktif')
            print(f'VALID: model={active}, artikel={count}, topik={topics}, artikel belum dipetakan={pending}')
    finally:
        conn.close()


if __name__ == '__main__':
    main()
