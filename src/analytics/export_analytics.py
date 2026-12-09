"""Validasi warehouse LDA lalu terbitkan data Tableau dari Gold aktual."""
import json
from pathlib import Path
from config.database import get_connection

OUTPUT_DIR = Path(__file__).resolve().parents[2] / 'data/processed'
QUERIES = {
    'nusantaratv_lda_news.csv': 'SELECT * FROM gold.analytics_news ORDER BY model_version,news_id',
    'nusantaratv_document_topics.csv': 'SELECT * FROM gold.analytics_document_topics ORDER BY model_version,news_id,distribution_topic_index',
    'nusantaratv_topic_keywords.csv': 'SELECT * FROM gold.analytics_topic_keywords ORDER BY model_version,topic_index,word_rank',
    'nusantaratv_topics.csv': 'SELECT * FROM gold.analytics_topic_summary ORDER BY model_version,topic_index',
    'nusantaratv_model_evaluations.csv': 'SELECT * FROM gold.model_evaluations ORDER BY model_version,experiment,n_topics',

}
CHECKS = {
    'non_news': """SELECT COUNT(*) FROM gold.fact_news f JOIN silver.articles s ON s.article_id=f.news_id
        WHERE lower(s.category)<>'news' OR s.article_url NOT LIKE 'https://www.nusantaratv.com/news/%'""",
    'empty_corpus': 'SELECT COUNT(*) FROM gold.fact_news WHERE cleaned_word_count<=0',
    'probability_sum': """SELECT COUNT(*) FROM (
        SELECT f.news_id,f.model_version FROM gold.fact_news f JOIN gold.model_runs m USING(model_version)
        LEFT JOIN gold.bridge_news_topic b ON b.news_id=f.news_id AND b.model_version=f.model_version
        GROUP BY f.news_id,f.model_version,m.n_topics
        HAVING COUNT(b.topic_id)<>m.n_topics OR ABS(COALESCE(SUM(b.probability),0)-1)>1e-8) x""",
    'dominant_mismatch': """SELECT COUNT(*) FROM gold.fact_news f JOIN gold.bridge_news_topic b
        ON b.news_id=f.news_id AND b.model_version=f.model_version AND b.topic_id=f.dominant_topic_id
        WHERE ABS(f.dominant_topic_probability-b.probability)>1e-8 OR b.probability < (
            SELECT MAX(x.probability) FROM gold.bridge_news_topic x WHERE x.news_id=f.news_id AND x.model_version=f.model_version)""",
    'duplicate_url': """SELECT COUNT(*) FROM (SELECT s.article_url,f.model_version FROM gold.fact_news f
        JOIN silver.articles s ON s.article_id=f.news_id GROUP BY s.article_url,f.model_version HAVING COUNT(*)>1) x""",
    'topic_word_weights': """SELECT COUNT(*) FROM (SELECT topic_id FROM gold.bridge_topic_keyword
        GROUP BY topic_id HAVING SUM(word_probability)>1.00000001 OR COUNT(*)>15) x""",
}


# Semua pemeriksaan harus lolos sebelum CSV tujuan diganti.
def validate(cursor):
    cursor.execute('SELECT COUNT(*) FROM gold.fact_news')
    if cursor.fetchone()[0] == 0:
        raise ValueError('Gold LDA kosong; jalankan modeling')
    for name, query in CHECKS.items():
        cursor.execute(query)
        if cursor.fetchone()[0]:
            raise ValueError('Validasi gagal: ' + name)
    cursor.execute('SELECT model_version FROM gold.model_activation')
    row = cursor.fetchone()
    if not row:
        raise ValueError('Model aktif belum tersedia')
    active = row[0]
    cursor.execute('SELECT COUNT(*) FROM gold.fact_news WHERE model_version=%s',(active,))
    count = cursor.fetchone()[0]
    if count == 0:
        raise ValueError('Model aktif belum memiliki artikel')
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
    return active, count, topics, pending


# Gunakan satu snapshot ekspor dan simpan manifest versi model aktif.
def main():
    conn = get_connection()
    pending = []
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cursor:
            active, _, _, _ = validate(cursor)
            OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
            for filename, query in QUERIES.items():
                target = OUTPUT_DIR / filename
                temp = target.with_suffix('.csv.tmp')
                pending.append((temp, target))
                with temp.open('w', encoding='utf-8', newline='') as output:
                    cursor.copy_expert(f'COPY ({query}) TO STDOUT WITH CSV HEADER', output)
        conn.commit()
        for temp, target in pending:
            temp.replace(target)
            print('Exported:', target)
        manifest = OUTPUT_DIR / 'manifest.json'
        temp = manifest.with_suffix('.json.tmp')
        temp.write_text(json.dumps({'active_model_version': active, 'files': list(QUERIES)}, indent=2), encoding='utf-8')
        temp.replace(manifest)
    except Exception:
        conn.rollback()
        raise
    finally:
        for temp, _ in pending:
            temp.unlink(missing_ok=True)
        conn.close()


# Periksa Gold dan cakupan corpus tanpa memperbarui baris.
def validate_warehouse():
    conn = get_connection()
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cursor:
            active, count, topics, pending = validate(cursor)
            print(f'VALID: model={active}, artikel={count}, topik={topics}, artikel belum dipetakan={pending}')
    finally:
        conn.close()


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Memeriksa warehouse atau mengekspor CSV Tableau.')
    parser.add_argument('--check', action='store_true', help='Hanya memeriksa warehouse tanpa ekspor.')
    args = parser.parse_args()
    if args.check:
        validate_warehouse()
    else:
        main()
