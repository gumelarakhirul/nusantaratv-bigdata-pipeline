"""Pengujian aturan crawling, preprocessing, dan probabilitas tanpa menyentuh database utama."""
import unittest
from unittest.mock import patch, Mock
import numpy as np
from bs4 import BeautifulSoup
from config.article_urls import canonical_url, is_news
from src.crawling import crawler
from src.analytics.topic_modeling import validate_probabilities, select_candidate
from src.transformation import nlp_preprocessing as nlp
from src.transformation.transform_gold import topic_id


class PipelineTests(unittest.TestCase):
    # URL, bukan slug atau judul, menjadi kunci deduplikasi lintas run.
    def test_url_identity(self):
        self.assertEqual(canonical_url('http://nusantaratv.com/news/contoh/?utm=x#bagian'),
                         'https://www.nusantaratv.com/news/contoh')
        for url in ['https://evil.test/news/a', 'https://www.nusantaratv.com/news/image.jpg']:
            with self.assertRaises(ValueError):
                canonical_url(url)

    # Tujuh kategori lain dan tautan gambar tidak masuk daftar kandidat.
    def test_news_links_only(self):
        html = ''.join(f'<a href="/{category}/judul-panjang">Judul artikel cukup panjang untuk validasi</a>'
                       for category in ['news','finance','sport','otomotif','tekno','showbiz','kamutau','opini'])
        rows = crawler.extract_articles(html)
        self.assertEqual(len(rows), 1)
        self.assertTrue(all(is_news(row['article_url'], row['category']) for row in rows.values()))

    # Query tracking dan fragmen tidak membuat dua artikel baru.
    def test_deduplication(self):
        html = ''.join(f'<a href="/news/a{suffix}">Judul artikel cukup panjang untuk validasi</a>'
                       for suffix in ['', '?utm=x', '#bagian'])
        self.assertEqual(len(crawler.extract_articles(html)), 1)

    # Cursor load-more dipilih dari tombol agar pagination tetap kompatibel.
    def test_pagination(self):
        self.assertEqual(crawler.get_next_id('<button id="load_more_button" data-id="123"></button>'), '123')

    # Redirect atau metadata kategori lain tidak boleh lolos sebagai news.
    def test_detail_category(self):
        soup = BeautifulSoup('<meta property="article:section" content="Finance">', 'html.parser')
        with self.assertRaises(ValueError):
            crawler.parse_article(soup,'https://www.nusantaratv.com/news/a')

    # Tanggal Indonesia mempertahankan WIB; tanggal mustahil ditolak.
    def test_date(self):
        self.assertEqual(crawler.parse_date('9 Desember 2026 08:30'), '2026-12-09T08:30:00+07:00')
        self.assertIsNone(crawler.parse_date('31 Februari 2026 08:30'))

    # Teks sumber tidak dimutasi dan domain kampus tidak menjadi stopword berita.
    def test_preprocessing_steps(self):
        lemma, stopword = Mock(), Mock()
        lemma.lemmatize.side_effect = lambda text: text.replace('membangun', 'bangun')
        stopword.remove_stopword.side_effect = lambda text: ' '.join(w for w in text.split() if w not in {'dan','yang'})
        raw = '<p>Nusantaratv Pemerintah membangun jembatan dan ASTRA.</p> https://x.test 123'
        with patch.object(nlp,'components',return_value=(lemma,stopword)):
            self.assertEqual(nlp.preprocess(raw), ['pemerintah','bangun','jembatan','astra'])
        self.assertIn('<p>', raw)

    # Tanggal tanpa jam ditandai tidak diketahui, bukan dianggap jam aktual.
    def test_date_without_time(self):
        soup = BeautifulSoup('<h1>Judul</h1><h2 class="ke-29">Nusantaratv.com - 09 Desember 2026</h2>', 'html.parser')
        result = crawler.parse_article(soup, 'https://www.nusantaratv.com/news/a')
        self.assertFalse(result['published_time_known'])
        self.assertEqual(result['published_at'], '2026-12-09T00:00:00+07:00')

    # Distribusi wajib valid termasuk total satu dan nilai hingga.
    def test_probabilities(self):
        validate_probabilities(np.array([[.75,.20,.05]]))
        for values in [[[.9,.2]], [[np.nan,0]], [[-.1,1.1]]]:
            with self.assertRaises(ValueError):
                validate_probabilities(np.array(values))

    # Satu skor tidak cukup untuk pemilihan model otomatis.
    def test_selection(self):
        rows = [dict(n_topics=3,coherence_cv=.5,perplexity=100,topic_diversity=.9,coverage=1),
                dict(n_topics=5,coherence_cv=.51,perplexity=300,topic_diversity=.4,coverage=.4)]
        self.assertEqual(select_candidate(rows)['n_topics'],3)

    # Bag of Words menyimpan hitungan integer serta frasa bigram.
    def test_count_vectorizer_and_lda(self):
        from sklearn.feature_extraction.text import CountVectorizer
        from sklearn.decomposition import LatentDirichletAllocation
        vectorizer = CountVectorizer(ngram_range=(1, 2), min_df=1, max_df=.95)
        corpus = ['presiden presiden menteri', 'polisi hukum tersangka', 'hujan banjir evakuasi']
        matrix = vectorizer.fit_transform(corpus)
        names = vectorizer.get_feature_names_out().tolist()
        self.assertEqual(matrix[0, names.index('presiden')], 2)
        self.assertIn('polisi hukum', names)
        model = LatentDirichletAllocation(n_components=2, random_state=42, max_iter=2)
        probabilities = model.fit_transform(matrix)
        validate_probabilities(probabilities)
        self.assertEqual(probabilities.shape, (3, 2))
        self.assertTrue(np.isfinite(model.perplexity(matrix)))

    # Indeks yang sama pada dua versi harus menghasilkan kunci berbeda.
    def test_versioned_topics(self):
        self.assertNotEqual(topic_id('v1',0),topic_id('v2',0))


if __name__ == '__main__':
    unittest.main()
