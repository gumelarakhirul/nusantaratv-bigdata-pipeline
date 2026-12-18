"""Offline checks for article identity and news selection."""
import unittest

from src.article_urls import canonical_url, is_news


class ArticleIdentityTests(unittest.TestCase):
    def test_tracking_variants_share_one_identity(self):
        expected = "https://www.nusantaratv.com/news/article-1"
        variants = [
            "http://nusantaratv.com/news/article-1/?source=feed",
            " https://WWW.NUSANTARATV.COM:443/news/article-1#section ",
            "http://www.nusantaratv.com:80/news/article-1",
        ]
        for url in variants:
            with self.subTest(url=url):
                self.assertEqual(canonical_url(url), expected)
        self.assertEqual(canonical_url(expected), expected)

    def test_rejects_non_article_paths(self):
        for path in ("news", "news/", "news/file.pdf", "news/a/b", "news//b"):
            with self.subTest(path=path), self.assertRaises(ValueError):
                canonical_url("https://nusantaratv.com/" + path)

    def test_bad_source_is_filtered_without_stopping_the_batch(self):
        for value in (None, "", "https://example.org/news/story",
                      "https://nusantaratv.com:invalid/news/story"):
            with self.subTest(value=value):
                self.assertFalse(is_news(value))

    def test_both_url_and_metadata_must_identify_news(self):
        url = "https://nusantaratv.com/news/story"
        self.assertTrue(is_news(url, " News "))
        self.assertFalse(is_news(url, "sports"))
        self.assertFalse(is_news("https://nusantaratv.com/sports/story", "news"))


if __name__ == "__main__":
    unittest.main()
