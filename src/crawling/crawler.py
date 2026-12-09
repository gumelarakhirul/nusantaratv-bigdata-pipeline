"""Mencari URL berita baru dan menjadi pintu masuk proses crawling."""
import hashlib
import json
import logging
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.robotparser import RobotFileParser
from urllib.parse import urljoin, urlparse

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry
from bs4 import BeautifulSoup
from config.database import get_connection
from src.article_urls import canonical_url
BASE_DIR = Path(__file__).resolve().parents[2]
BASE_URL = 'https://www.nusantaratv.com'
LOADMORE_URL = BASE_URL + '/loadmore/load_data'

TARGET_ARTICLES = int(os.getenv("CRAWL_TARGET_ARTICLES", "100"))
MAX_BATCHES = int(os.getenv("CRAWL_MAX_BATCHES", "100"))
URL_REQUEST_DELAY = float(os.getenv("CRAWL_REQUEST_DELAY", "3"))
if TARGET_ARTICLES < 1 or MAX_BATCHES < 1 or URL_REQUEST_DELAY < 1:
    raise ValueError("Target/batch harus positif dan jeda minimal satu detik")
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


class PoliteSession(requests.Session):
    # Baca robots sekali per sesi; kegagalan akses tidak diabaikan.
    def __init__(self):
        super().__init__()
        self.robots = None
        self.last_request = 0.0

    # Terapkan kebijakan robots, jeda, timeout, dan redirect yang diperiksa ulang.
    def request(self, method, url, **kwargs):
        if urlparse(url).hostname not in {'www.nusantaratv.com', 'nusantaratv.com'}:
            raise ValueError('Permintaan ke host di luar Nusantara TV ditolak')
        if self.robots is None:
            response = super().request('GET', BASE_URL + '/robots.txt', timeout=(10, 30))
            if response.status_code != 404:
                response.raise_for_status()
            self.robots = RobotFileParser()
            self.robots.parse(response.text.splitlines() if response.status_code != 404 else [])
        agent = self.headers.get('User-Agent', '*')
        if not self.robots.can_fetch(agent, url):
            raise ValueError('robots.txt melarang akses: ' + url)
        delay = max(URL_REQUEST_DELAY, self.robots.crawl_delay(agent) or 0)
        time.sleep(max(0, delay - (time.monotonic() - self.last_request)))
        kwargs.setdefault('timeout', (10, 30))
        kwargs['allow_redirects'] = False
        response = super().request(method, url, **kwargs)
        self.last_request = time.monotonic()
        if response.is_redirect:
            raise ValueError('Redirect perlu diperiksa sebelum crawling: ' + response.headers.get('Location', ''))
        logging.info('%s %s -> %s', method, url, response.status_code)
        return response


# Menyiapkan sesi HTTP dengan header dan percobaan ulang.
def create_session():
    session = PoliteSession()
    session.headers.update({
        "User-Agent": "NusantaraResearchBot/1.0",
        "Accept": "text/html,application/xhtml+xml",
        "Accept-Language": "id-ID,id;q=0.9,en;q=0.8"
    })
    retry = Retry(
        total=3,
        connect=3,
        read=3,
        backoff_factor=2,
        status_forcelist=[
            429, 500, 502, 503, 504
        ],
        allowed_methods=["GET", "POST"],
        respect_retry_after_header=True
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount('https://', adapter)
    session.mount('http://', adapter)
    return session

VALID_CATEGORIES = {'news'}
OUTPUT_DIR = BASE_DIR / 'data' / 'bronze'


# Baca URL staging dan checkpoint agar artikel tersimpan tidak diambil ulang.
def load_existing_urls():
    connection = get_connection()
    try:
        with connection.cursor() as cursor:
            cursor.execute("SELECT to_regclass('staging.articles')")
            if cursor.fetchone()[0] is None:
                known_urls = set()
            else:
                cursor.execute('SELECT article_url FROM staging.articles')
                known_urls = {canonical_url(row[0]) for row in cursor.fetchall()}
    finally:
        connection.close()
    checkpoint = OUTPUT_DIR / 'bronze_articles.json'
    if checkpoint.exists():
        articles = json.loads(checkpoint.read_text(encoding='utf-8'))
        known_urls.update(canonical_url(article['article_url']) for article in articles if article.get('article_url'))
    return known_urls


# Mengambil URL news yang valid dan membuang duplikasi URL.
def extract_articles(html):
    soup = BeautifulSoup(html, 'html.parser')
    articles = {}
    for link in soup.select("a[href]"):
        url = urljoin(BASE_URL, link['href'])
        parsed = urlparse(url)
        if parsed.netloc not in {
            "www.nusantaratv.com",
            "nusantaratv.com"
        }:
            continue
        parts = parsed.path.strip('/').split('/')
        if len(parts) != 2:
            continue
        category, slug = parts
        if category not in VALID_CATEGORIES:
            continue
        title = link.get_text(' ', strip=True)
        if len(title) < 20:
            continue
        try:
            url = canonical_url(url)
        except ValueError:
            continue
        article_id = hashlib.sha256(url.encode('utf-8')).hexdigest()[:32]
        articles[url] = {
            "article_id": article_id,
            "title": title,
            "category": category,
            "article_url": url,
            "crawled_at": datetime.now(
                timezone.utc
            ).isoformat()
        }
    return articles


# Mencari cursor pagination untuk batch berikutnya.
def get_next_id(html):
    soup = BeautifulSoup(html, 'html.parser')
    button = soup.select_one("#load_more_button[data-id]")
    if button and str(button["data-id"]).isdigit():
        return str(button['data-id'])
    ids = []
    for element in soup.select("[data-id], [id]"):
        value = element.get('data-id') or element.get('id')
        if value and str(value).isdigit():
            ids.append(int(value))
    return str(ids[-1]) if ids else None


# Mencari URL news yang belum tersimpan sesuai target konfigurasi.
def collect_urls():
    OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    known_urls = load_existing_urls()
    print(f'Target: {TARGET_ARTICLES} artikel belum tersimpan | URL lama: {len(known_urls)}')
    session = create_session()
    session.headers.update({
        "User-Agent": "NusantaraResearchBot/1.0",
        "Referer": BASE_URL + "/news",
        "X-Requested-With": "XMLHttpRequest"
    })
    print('[1] Mengakses homepage...')
    homepage = session.get(BASE_URL + '/news', timeout=30)
    homepage.raise_for_status()
    soup = BeautifulSoup(homepage.text, 'html.parser')
    token_meta = soup.select_one('meta[name="csrf-token"]')
    token_input = soup.select_one('input[name="_token"]')
    token = token_meta.get('content') if token_meta else token_input.get('value') if token_input else None
    if not token:
        raise RuntimeError('CSRF token tidak ditemukan')
    print('[OK] Session dan CSRF token siap')

    # Cursor kosong meminta kelompok artikel terbaru dari endpoint AJAX situs.
    all_articles = {}
    current_id = ''
    used_ids = set()
    for batch in range(1, MAX_BATCHES + 1):
        if len(all_articles) >= TARGET_ARTICLES:
            break
        if current_id in used_ids:
            print('ID pagination berulang. Berhenti.')
            break
        used_ids.add(current_id)
        print(f'\nBatch {batch} | ID {current_id}')
        response = session.post(
            LOADMORE_URL,
            data={
                "id": current_id,
                "_token": token
            },
            headers={
                "X-CSRF-TOKEN": token
            },
            timeout=30
        )
        response.raise_for_status()
        articles = extract_articles(response.text)
        before = len(all_articles)
        all_articles.update({slug: article for slug, article in articles.items()
                             if article['article_url'] not in known_urls})
        added = len(all_articles) - before
        print('Artikel ditemukan:', len(articles))
        print('Artikel belum tersimpan:', added)
        print('Total unik:', len(all_articles))
        if not response.text.strip():
            break
        next_id = get_next_id(response.text)
        if not next_id or next_id == current_id:
            print('ID berikutnya tidak valid.')
            break
        if current_id and int(next_id) >= int(current_id):
            print('ID tidak menurun. Berhenti.')
            break
        current_id = next_id
        time.sleep(URL_REQUEST_DELAY)
    result = list(all_articles.values())[:TARGET_ARTICLES]
    output_file = OUTPUT_DIR / 'bronze_article_urls.json'
    session.close()
    if not result:
        print('Tidak ditemukan artikel yang belum tersimpan dalam batas pencarian.')
    elif len(result) < TARGET_ARTICLES:
        print('Target belum tercapai: batas halaman atau akhir pagination telah dicapai.')
    temp_file = output_file.with_suffix('.json.tmp')
    temp_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    temp_file.replace(output_file)
    print('CRAWLING SELESAI')
    print('Total artikel:', len(result))
    print('Output:', output_file)


# Jalankan tahap yang diminta Airflow atau seluruh crawling dari terminal.
def main():
    from src.crawling.scraper import scrape_details
    if len(sys.argv) == 1:
        collect_urls()
        scrape_details()
    elif sys.argv[1:] == ['collect_urls']:
        collect_urls()
    elif sys.argv[1:] == ['scrape_details']:
        scrape_details()
    else:
        raise ValueError('Pilihan tahap: collect_urls atau scrape_details')


if __name__ == "__main__":
    main()
