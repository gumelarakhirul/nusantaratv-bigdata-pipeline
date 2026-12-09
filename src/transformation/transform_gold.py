"""Menyimpan model, dimensi, fakta, dan seluruh distribusi topik dalam satu transaksi."""
from datetime import datetime
from zoneinfo import ZoneInfo
from psycopg2.extras import Json, execute_values
from config.database import get_connection


# Gunakan waktu Jakarta untuk dimensi tanggal dan jam publikasi.
def to_jakarta(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value.replace('Z', '+00:00'))
    if value.utcoffset() is None:
        raise ValueError('Tanggal tidak memiliki timezone')
    return value.astimezone(ZoneInfo('Asia/Jakarta'))


# Identitas topik mengandung versi sehingga indeks yang sama tidak bertabrakan.
def topic_id(version, index):
    return f'{version}:{index}'


# Aktifkan versi model hanya setelah seluruh pemetaan selesai dan valid.
def load_gold(corpus, distribution, terms, metadata):
    from src.analytics.topic_modeling import validate_probabilities
    validate_probabilities(distribution)
    version = metadata['model_version']
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute("SET LOCAL lock_timeout='30s'")
            cursor.execute('LOCK TABLE silver.articles,silver.article_processing IN SHARE MODE')
            cursor.execute('LOCK TABLE gold.model_activation IN EXCLUSIVE MODE')
            cursor.execute('SELECT article_id,content_hash,nlp_signature FROM silver.article_processing WHERE article_id=ANY(%s)',
                           ([row['article_id'] for row in corpus],))
            current = {row[0]: row[1:] for row in cursor.fetchall()}
            if any(current.get(row['article_id']) != (row['content_hash'], metadata['preprocessing_signature']) for row in corpus):
                raise RuntimeError('Corpus berubah selama modeling; ulangi proses')
            cursor.execute("""INSERT INTO gold.model_runs
                (model_version,n_topics,corpus_hash,preprocessing_signature,trained_at,metadata)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT(model_version) DO NOTHING""",
                (version,metadata['n_topics'],metadata['corpus_hash'],metadata['preprocessing_signature'],metadata['trained_at'],Json(metadata)))
            execute_values(cursor, """INSERT INTO gold.dim_topic(topic_id,topic_index,top_words,model_version)
                VALUES %s ON CONFLICT(topic_id) DO NOTHING""",
                [(topic_id(version,index),index,Json([word for word,_ in topic]),version) for index,topic in enumerate(terms)])
            keywords = sorted({word for topic in terms for word,_ in topic})
            execute_values(cursor, 'INSERT INTO gold.dim_keyword(keyword) VALUES %s ON CONFLICT(keyword) DO NOTHING',
                           [(word,) for word in keywords])
            cursor.execute('SELECT keyword,keyword_id FROM gold.dim_keyword WHERE keyword=ANY(%s)',(keywords,))
            keyword_ids = dict(cursor.fetchall())
            execute_values(cursor, """INSERT INTO gold.bridge_topic_keyword
                (topic_id,keyword_id,word_probability,word_rank,is_noun)
                VALUES %s ON CONFLICT(topic_id,keyword_id) DO NOTHING""",
                [(topic_id(version,index),keyword_ids[word],probability,rank,
                  metadata.get('noun_keywords',{}).get(word,False))
                 for index,topic in enumerate(terms) for rank,(word,probability) in enumerate(topic,1)])
            execute_values(cursor, """INSERT INTO gold.model_evaluations
                (model_version,experiment,n_topics,coherence_cv,perplexity,topic_diversity,
                 occupied_topics,document_counts,selection_score,selected)
                VALUES %s ON CONFLICT(model_version,experiment,n_topics) DO NOTHING""",
                [(version,item['experiment'],item['n_topics'],item['coherence_cv'],item['perplexity'],
                  item['topic_diversity'],item['occupied_topics'],Json(item['document_counts']),
                  item['selection_score'],item['selected']) for item in metadata['evaluations']])
            dates = {}
            for article in corpus:
                published = to_jakarta(article['published_at'])
                date = published.date()
                date_id = int(date.strftime('%Y%m%d'))
                dates[date_id] = (date_id,date,date.day,date.month,date.year,published.strftime('%A'),
                                  published.strftime('%B'),(date.month-1)//3+1)
            execute_values(cursor, """INSERT INTO gold.dim_date
                (date_id,full_date,day,month,year,day_name,month_name,quarter)
                VALUES %s ON CONFLICT(date_id) DO UPDATE SET quarter=EXCLUDED.quarter""",list(dates.values()))
            authors = sorted({article['author'] or 'Tidak diketahui' for article in corpus})
            execute_values(cursor, 'INSERT INTO gold.dim_author(author_name) VALUES %s ON CONFLICT(author_name) DO NOTHING',
                           [(author,) for author in authors])
            cursor.execute('SELECT author_name,author_id FROM gold.dim_author WHERE author_name=ANY(%s)',(authors,))
            author_ids = dict(cursor.fetchall())
            fact_rows, bridge_rows = [], []
            for article, probabilities in zip(corpus, distribution):
                published = to_jakarta(article['published_at'])
                dominant = int(probabilities.argmax())
                fact_rows.append((article['article_id'],version,int(published.strftime('%Y%m%d')),
                                  author_ids[article['author'] or 'Tidak diketahui'],topic_id(version,dominant),
                                  float(probabilities[dominant]),article['word_count'],article['cleaned_word_count'],article['content_hash']))
                bridge_rows.extend((article['article_id'],version,topic_id(version,i),float(probability))
                                   for i,probability in enumerate(probabilities))
            execute_values(cursor, """INSERT INTO gold.fact_news
                (news_id,model_version,date_id,author_id,dominant_topic_id,
                 dominant_topic_probability,word_count,cleaned_word_count,content_hash)
                VALUES %s ON CONFLICT(news_id,model_version) DO UPDATE SET date_id=EXCLUDED.date_id,
                author_id=EXCLUDED.author_id,dominant_topic_id=EXCLUDED.dominant_topic_id,
                dominant_topic_probability=EXCLUDED.dominant_topic_probability,
                word_count=EXCLUDED.word_count,cleaned_word_count=EXCLUDED.cleaned_word_count,
                content_hash=EXCLUDED.content_hash,modeled_at=CURRENT_TIMESTAMP""",fact_rows,page_size=1000)
            execute_values(cursor, """INSERT INTO gold.bridge_news_topic(news_id,model_version,topic_id,probability)
                VALUES %s ON CONFLICT(news_id,model_version,topic_id)
                DO UPDATE SET probability=EXCLUDED.probability""",bridge_rows,page_size=1000)
            cursor.execute("""INSERT INTO gold.model_activation(singleton,model_version) VALUES (TRUE,%s)
                ON CONFLICT(singleton) DO UPDATE SET model_version=EXCLUDED.model_version""",(version,))
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
