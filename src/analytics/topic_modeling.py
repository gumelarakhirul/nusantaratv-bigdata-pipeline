"""Training LDA berversi, evaluasi held-out, dan inference artikel news."""
import hashlib
import json
import logging
import os
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import joblib
import numpy as np
from sklearn import __version__ as SKLEARN_VERSION
from gensim.corpora import Dictionary
from gensim.models import CoherenceModel
from sklearn.decomposition import LatentDirichletAllocation
from sklearn.feature_extraction.text import CountVectorizer
from sklearn.model_selection import train_test_split

from config.database import get_connection
from src.transformation.nlp_preprocessing import signature, noun_phrase, pos_tagger

MODEL_ROOT = Path(os.getenv('LDA_MODEL_DIR', str(Path(__file__).resolve().parents[2] / 'data/models')))
TOPIC_CANDIDATES = [3, 5, 7, 10, 12, 15]
TOP_WORDS = 15
SEED = 42
CORPUS_QUERY = """SELECT s.article_id,s.title,s.content,s.cleaned_content,s.tokens,
    s.author,s.published_at,s.word_count,s.cleaned_word_count,s.article_url,p.content_hash
    FROM silver.articles s JOIN silver.article_processing p USING(article_id)
    WHERE lower(s.category)='news' AND s.article_url LIKE 'https://www.nusantaratv.com/news/%%'
    AND s.cleaned_word_count>0 AND s.cleaned_content<>'' AND p.nlp_signature=%s
    ORDER BY s.article_id"""


# Baca corpus tanpa mempertahankan koneksi saat model dilatih.
def load_corpus():
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(CORPUS_QUERY, (signature(),))
            columns = [column.name for column in cursor.description]
            return [dict(zip(columns, row)) for row in cursor.fetchall()]
    finally:
        conn.close()


# Semua probabilitas wajib hingga dan berjumlah satu untuk setiap dokumen.
def validate_probabilities(distribution):
    if not np.isfinite(distribution).all() or (distribution < 0).any():
        raise ValueError('Distribusi topik tidak valid')
    if not np.allclose(distribution.sum(axis=1), 1.0, atol=1e-8):
        raise ValueError('Probabilitas setiap artikel tidak berjumlah satu')


# Probabilitas kata dinormalisasi atas seluruh vocabulary, bukan hanya 15 kata.
def topic_terms(model, vectorizer):
    names = vectorizer.get_feature_names_out()
    probabilities = model.components_ / model.components_.sum(axis=1, keepdims=True)
    return [[(str(names[i]), float(weights[i])) for i in weights.argsort()[::-1][:TOP_WORDS]]
            for weights in probabilities]


# Gabungkan peringkat beberapa metrik; hasil tetap memerlukan tinjauan analis.
def select_candidate(evaluations):
    for item in evaluations:
        item['selection_score'] = 0.0
    for field, weight, reverse in [('coherence_cv', .4, True), ('perplexity', .25, False),
                                    ('topic_diversity', .2, True), ('coverage', .15, True)]:
        values = sorted({item[field] for item in evaluations}, reverse=reverse)
        for item in evaluations:
            item['selection_score'] += weight * (1 - values.index(item[field]) / max(1, len(values) - 1))
    return max(evaluations, key=lambda item: (item['selection_score'], -item['n_topics']))


# Gunakan pengaturan LDA yang sama saat eksperimen dan training final.
def create_model(n_topics):
    return LatentDirichletAllocation(
        n_components=n_topics, random_state=SEED,
        max_iter=int(os.getenv('LDA_MAX_ITER', '10')), n_jobs=1,
    )


# Eksperimen memakai split tetap; vocabulary hanya dipelajari dari data training.
def train(corpus):
    logging.getLogger('gensim').setLevel(logging.WARNING)
    if len(corpus) < 20:
        raise ValueError('Training/evaluasi LDA memerlukan minimal 20 artikel news tidak kosong')
    ids = np.arange(len(corpus))
    train_ids, eval_ids = train_test_split(ids, test_size=.2, random_state=SEED)
    documents = [row['cleaned_content'] for row in corpus]
    train_docs, eval_docs = [[documents[i] for i in indexes] for indexes in (train_ids, eval_ids)]
    grids = [(1, .95)]
    if len(corpus) >= 200 and os.getenv('LDA_DF_EXPERIMENT', '1') == '1':
        grids.append((2, .90))
    candidates = [int(value) for value in os.getenv('LDA_TOPIC_CANDIDATES', ','.join(map(str, TOPIC_CANDIDATES))).split(',')]
    if not candidates or any(value < 2 for value in candidates):
        raise ValueError('Jumlah topik kandidat harus minimal dua')
    evaluations = []
    for min_df, max_df in grids:
        vectorizer = CountVectorizer(ngram_range=(1, 2), min_df=min_df, max_df=max_df)
        x_train = vectorizer.fit_transform(train_docs)
        x_eval = vectorizer.transform(eval_docs)
        nonempty = np.asarray(x_eval.sum(axis=1)).ravel() > 0
        if not nonempty.any():
            raise ValueError('Data evaluasi seluruhnya di luar vocabulary training')
        features = set(vectorizer.get_feature_names_out())
        analyzer = vectorizer.build_analyzer()
        texts = [[token for token in analyzer(doc) if token in features] for doc in train_docs]
        texts = [tokens for tokens in texts if tokens]
        dictionary = Dictionary([sorted(features)])
        for n_topics in candidates:
            if n_topics > min(x_train.shape):
                logging.warning('Lewati K=%s: corpus/vocabulary terlalu kecil', n_topics)
                continue
            model = create_model(n_topics)
            model.fit(x_train)
            terms = topic_terms(model, vectorizer)
            topics = [[word for word, _ in topic] for topic in terms]
            coherence = float(CoherenceModel(topics=topics, texts=texts, dictionary=dictionary,
                                             coherence='c_v', processes=1, topn=TOP_WORDS).get_coherence())
            perplexity = float(model.perplexity(x_eval[nonempty]))
            counts = np.bincount(model.transform(x_eval[nonempty]).argmax(axis=1), minlength=n_topics).tolist()
            diversity = len({word for topic in topics for word in topic}) / sum(map(len, topics))
            if not np.isfinite([coherence, perplexity, diversity]).all():
                raise ValueError('Evaluasi menghasilkan nilai tidak hingga')
            item = dict(experiment=f'min_df={min_df};max_df={max_df}', n_topics=n_topics,
                        min_df=min_df, max_df=max_df, coherence_cv=coherence, perplexity=perplexity,
                        topic_diversity=diversity, occupied_topics=sum(count > 0 for count in counts),
                        coverage=sum(count > 0 for count in counts)/n_topics, document_counts=counts,
                        evaluation_documents=int(nonempty.sum()), zero_vocabulary_evaluation=int((~nonempty).sum()))
            evaluations.append(item)
            logging.info('Evaluasi %s', item)
    if not evaluations:
        raise ValueError('Tidak ada kandidat model yang dapat dievaluasi')
    best = select_candidate(evaluations)
    # Latih model final pada corpus lengkap setelah pemilihan; metrik tetap dari held-out.
    vectorizer = CountVectorizer(ngram_range=(1, 2), min_df=best['min_df'], max_df=best['max_df'])
    matrix = vectorizer.fit_transform(documents)
    model = create_model(best['n_topics']).fit(matrix)
    version = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '-' + uuid4().hex[:8]
    metadata = dict(model_version=version, n_topics=best['n_topics'], coherence_corpus='training split',
                    trained_at=datetime.now(timezone.utc).isoformat(), preprocessing_signature=signature(),
                    corpus_hash=hashlib.sha256(''.join(row['article_id']+row['content_hash'] for row in corpus).encode()).hexdigest(),
                    train_ids=[corpus[i]['article_id'] for i in train_ids],
                    evaluation_ids=[corpus[i]['article_id'] for i in eval_ids], evaluations=evaluations,
                    selection='Peringkat gabungan C_v 40%, perplexity 25%, diversity 20%, coverage 15%; tinjauan analis diperlukan',
                    selected_experiment=best['experiment'], random_state=SEED, corpus_size=len(corpus),
                    max_iter=int(os.getenv('LDA_MAX_ITER', '10')), ngram_range=[1,2], coherence_window_size=110,
                    sklearn_version=SKLEARN_VERSION)
    for item in evaluations:
        item['selected'] = item is best
    folder = MODEL_ROOT / version
    folder.mkdir(parents=True, exist_ok=False)
    joblib.dump(model, folder / 'model.joblib')
    joblib.dump(vectorizer, folder / 'vectorizer.joblib')
    (folder / 'metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    return model, vectorizer, metadata


# Model aktif berasal dari registry database, bukan file pointer lokal yang mudah usang.
def load_active():
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute('SELECT r.metadata FROM gold.model_runs r JOIN gold.model_activation a USING(model_version)')
            row = cursor.fetchone()
    finally:
        conn.close()
    if not row:
        return None
    metadata = row[0]
    if metadata.get('sklearn_version') != SKLEARN_VERSION:
        raise RuntimeError('Versi scikit-learn berbeda dari artifact; gunakan dependency yang sama atau --retrain')
    folder = MODEL_ROOT / metadata['model_version']
    if not (folder / 'model.joblib').exists() or not (folder / 'vectorizer.joblib').exists():
        raise FileNotFoundError(f'Artifact model {folder} belum tersedia; salin artifact atau jalankan --retrain')
    return joblib.load(folder / 'model.joblib'), joblib.load(folder / 'vectorizer.joblib'), metadata


# Training hanya saat awal, permintaan eksplisit, perubahan NLP, atau umur model melewati batas.
def main(retrain=False):
    from src.transformation.transform_gold import load_gold
    corpus = load_corpus()
    if not corpus:
        raise ValueError('Corpus LDA kosong; jalankan preprocessing news terlebih dahulu')
    active = None if retrain else load_active()
    age_limit = int(os.getenv('LDA_RETRAIN_DAYS', '30'))
    needs_training = active is None
    if active:
        metadata = active[2]
        trained_at = datetime.fromisoformat(metadata['trained_at'])
        age_days = (datetime.now(timezone.utc) - trained_at).days
        expired = age_limit > 0 and age_days >= age_limit
        rules_changed = metadata['preprocessing_signature'] != signature()
        needs_training = expired or rules_changed
    if needs_training:
        model, vectorizer, metadata = train(corpus)
    else:
        model, vectorizer, metadata = active
    if not needs_training:
        conn = get_connection()
        try:
            with conn.cursor() as cursor:
                cursor.execute('SELECT news_id,content_hash FROM gold.fact_news WHERE model_version=%s', (metadata['model_version'],))
                existing = dict(cursor.fetchall())
            corpus = [row for row in corpus if existing.get(row['article_id']) != row['content_hash']]
        finally:
            conn.close()
    if not corpus:
        print('Inference: tidak ada artikel baru/berubah', flush=True)
        return
    matrix = vectorizer.transform([row['cleaned_content'] for row in corpus])
    if (np.asarray(matrix.sum(axis=1)).ravel() == 0).any():
        raise ValueError('Artikel di luar vocabulary model; jalankan retraining agar tidak memberi topik semu')
    distribution = model.transform(matrix)
    validate_probabilities(distribution)
    terms = topic_terms(model, vectorizer)
    if needs_training:
        metadata['noun_keywords'] = {word: noun_phrase(word) for topic in terms for word, _ in topic}
        metadata['pos_compatibility_warnings'] = pos_tagger().compatibility_warnings
        (MODEL_ROOT / metadata['model_version'] / 'metadata.json').write_text(json.dumps(metadata, indent=2), encoding='utf-8')
    load_gold(corpus, distribution, terms, metadata)
    print(f"LDA {'training' if needs_training else 'inference'}: {len(corpus)} artikel, {model.n_components} topik, versi {metadata['model_version']}", flush=True)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument('--retrain', action='store_true')
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO)
    main(args.retrain)
