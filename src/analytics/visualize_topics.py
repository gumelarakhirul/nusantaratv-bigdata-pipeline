"""Visualisasi evaluasi, word cloud, dan peta jarak topik dari model aktual."""

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
import numpy as np
import pyLDAvis

from config.database import get_connection
from src.analytics.topic_modeling import load_active, load_corpus, MODEL_ROOT, validate_probabilities


# Gunakan artifact lokal dari model aktif; tidak ada training dalam visualisasi.
def main():
    active = load_active()
    if not active:
        raise ValueError('Model aktif belum tersedia')
    model, vectorizer, metadata = active
    conn = get_connection()
    try:
        conn.set_session(readonly=True, isolation_level='REPEATABLE READ')
        with conn.cursor() as cursor:
            cursor.execute('SELECT news_id,content_hash FROM gold.fact_news WHERE model_version=%s',
                           (metadata['model_version'],))
            modeled = dict(cursor.fetchall())
            cursor.execute("""SELECT b.news_id,t.topic_index,b.probability FROM gold.bridge_news_topic b
                JOIN gold.dim_topic t USING(topic_id) WHERE b.model_version=%s ORDER BY b.news_id,t.topic_index""",
                (metadata['model_version'],))
            distributions = {}
            for news_id,index,probability in cursor.fetchall():
                distributions.setdefault(news_id, [0.0]*model.n_components)[index] = probability
            cursor.execute('SELECT topic_index,keyword,word_probability FROM gold.analytics_topic_keywords WHERE model_version=%s ORDER BY topic_index,word_rank',
                           (metadata['model_version'],))
            keyword_weights = {}
            for index,word,probability in cursor.fetchall():
                keyword_weights.setdefault(index,{})[word] = probability
    finally:
        conn.close()
    corpus = [row for row in load_corpus() if modeled.get(row['article_id']) == row['content_hash']]
    if not corpus:
        raise ValueError('Tidak ada corpus yang sesuai dengan snapshot Gold')
    matrix = vectorizer.transform([row['cleaned_content'] for row in corpus])
    distribution = np.array([distributions[row['article_id']] for row in corpus])
    validate_probabilities(distribution)
    folder = MODEL_ROOT / metadata['model_version'] / 'visualizations'
    folder.mkdir(parents=True, exist_ok=True)
    weights = model.components_ / model.components_.sum(axis=1, keepdims=True)
    prepared = pyLDAvis.prepare(weights, distribution,
                               np.asarray(matrix.sum(axis=1)).ravel(),
                               vectorizer.get_feature_names_out().tolist(),
                               np.asarray(matrix.sum(axis=0)).ravel(),
                               sort_topics=False, n_jobs=1)
    pyLDAvis.save_html(prepared, str(folder / 'intertopic_distance.html'))
    fig, axes = plt.subplots(1, 3, figsize=(15, 4))
    for experiment in sorted({item['experiment'] for item in metadata['evaluations']}):
        rows = sorted([item for item in metadata['evaluations'] if item['experiment'] == experiment], key=lambda item: item['n_topics'])
        for axis, metric in zip(axes, ['coherence_cv', 'perplexity', 'topic_diversity']):
            axis.plot([item['n_topics'] for item in rows], [item[metric] for item in rows], marker='o', label=experiment)
            axis.set(title=metric, xlabel='Jumlah topik')
    axes[0].set_title('C_v (training)')
    axes[1].set_title('Perplexity hold-out (log)')
    axes[1].set_yscale('log')
    axes[2].set_ylim(0, 1)
    axes[0].legend(fontsize=7)
    fig.tight_layout()
    fig.savefig(folder / 'model_evaluation.png', dpi=160)
    plt.close(fig)
    from wordcloud import WordCloud
    for index, words in sorted(keyword_weights.items()):
        cloud = WordCloud(width=1000, height=600, background_color='white', random_state=42,
                          collocations=False).generate_from_frequencies(words)
        cloud.to_file(str(folder / f'topic_{index}_wordcloud.png'))
    print('Visualisasi model:', folder)


if __name__ == '__main__':
    main()
