"""Mengambil detail artikel dan menyimpan kemajuan ke JSON Bronze."""
import hashlib
import json
import logging
import random
import re
import time
from datetime import datetime, timezone, timedelta
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup
from src.article_urls import canonical_url, is_news
from src.crawling.crawler import BASE_DIR, TARGET_ARTICLES, URL_REQUEST_DELAY, create_session

WIB = timezone(timedelta(hours=7))

MONTHS = {
    "januari": 1,
    "februari": 2,
    "maret": 3,
    "april": 4,
    "mei": 5,
    "juni": 6,
    "juli": 7,
    "agustus": 8,
    "september": 9,
    "oktober": 10,
    "november": 11,
    "desember": 12
}


# Mengambil nilai metadata HTML jika tersedia.
def get_meta(soup, selector):
    tag = soup.select_one(selector)
    if not tag:
        return None
    value = tag.get('content')
    return value.strip() if value else None


# Mengubah tanggal berbahasa Indonesia ke ISO dengan zona WIB.
def parse_date(text):
    pattern = r"(\d{1,2})\s+([A-Za-z]+)\s+(\d{4})(?:\s+(\d{1,2}):(\d{2}))?"
    match = re.search(pattern, text)
    if not match:
        return None
    day, month, year, hour, minute = match.groups()
    month_number = MONTHS.get(month.lower())
    if not month_number:
        return None
    try:
        date = datetime(int(year), month_number, int(day), int(hour or 0), int(minute or 0), tzinfo=WIB)
        return date.isoformat()
    except ValueError:
        return None


# Mencari penulis dari link profil atau label pada artikel.
def extract_author(soup):
    content_section = soup.select_one("section#content")
    if not content_section:
        return None
    for link in content_section.select("a[href]"):
        if "/penulis/" in link.get("href", ""):
            name = link.get_text(" ", strip=True)
            if name:
                return name

    # Gunakan label penulis jika link profil tidak tersedia.
    for paragraph in content_section.find_all("p"):
        text = paragraph.get_text(" ", strip=True)
        if text.lower().startswith("penulis:"):
            name = text.split(":", 1)[1].strip()
            if name:
                return name
    return None


# Mengambil paragraf utama tanpa elemen rekomendasi.
def extract_content(soup):
    content_tag = soup.select_one(
        "section#content .post-body"
    )
    if not content_tag:
        return ''

    # Hindari memasukkan artikel rekomendasi
    for unwanted in content_tag.select(
        ".bacajuga, script, style"
    ):
        unwanted.decompose()
    paragraphs = []
    for p in content_tag.find_all("p"):
        text = p.get_text(' ', strip=True)
        if text:
            paragraphs.append(text)
    return '\n'.join(paragraphs)


# Menyusun isi dan metadata halaman menjadi satu artikel.
def parse_article(soup, url):
    url = canonical_url(url)
    if not is_news(url):
        raise ValueError('Kategori URL detail bukan news')
    canonical = soup.select_one('link[rel=canonical]')
    if canonical and canonical.get('href') and not is_news(canonical_url(urljoin(url, canonical['href']))):
        raise ValueError('Canonical halaman detail bukan news')
    section = get_meta(soup, 'meta[property="article:section"]')
    if section and section.strip().lower() != 'news':
        raise ValueError('Metadata kategori detail bukan news')
    # 1. Judul
    title_tag = soup.select_one('h1.post-title')
    title = title_tag.get_text(' ', strip=True) if title_tag else None
    if not title:
        title = get_meta(soup, 'meta[property="og:title"]')

    # 2. Tanggal dan jam publikasi
    date_tag = soup.select_one('h2.post-title, h2.ke-29, time')
    date_text = date_tag.get_text(' ', strip=True) if date_tag else ''
    published_at = parse_date(date_text)
    time_known = bool(re.search(r'\d{1,2}:\d{2}', date_text))
    for candidate in [get_meta(soup, 'meta[property="article:published_time"]'),
                      get_meta(soup, 'meta[itemprop="datePublished"]'),
                      date_tag.get('datetime') if date_tag else None]:
        if candidate:
            try:
                stamp = datetime.fromisoformat(candidate.replace('Z', '+00:00'))
                if stamp.utcoffset() is not None:
                    published_at = stamp.isoformat()
                    time_known = True
                    break
            except ValueError:
                pass
    if published_at and not time_known:
        logging.info('Sumber hanya menampilkan tanggal, jam publikasi tidak diketahui: %s', url)

    # 3. Konten utama
    content = extract_content(soup)

    # 4. Penulis asli
    author = extract_author(soup)

    # 5. Ringkasan
    description = get_meta(soup, 'meta[name="description"]')

    # Kategori detail sudah divalidasi sebagai news.
    category = 'news'

    # 7. Jumlah kata
    word_count = len(content.split())
    return {
        "title": title,
        "content": content,
        "category": category,
        "author": author,
        "description": description,
        "published_at": published_at,
        "published_time_known": time_known,
        "article_url": url,
        "word_count": word_count
    }


BRONZE_DIR = BASE_DIR / 'data' / 'bronze'
INPUT_FILE = BRONZE_DIR / 'bronze_article_urls.json'
OUTPUT_FILE = BRONZE_DIR / 'bronze_articles.json'
ERROR_FILE = BRONZE_DIR / 'scraping_errors.json'

MAX_ARTICLES = TARGET_ARTICLES
REQUEST_DELAY = URL_REQUEST_DELAY
CHECKPOINT_EVERY = 5


# UTILITAS JSON

# Membaca JSON atau memakai nilai awal jika file belum ada.
def load_json(path, default):
    if not path.exists():
        return default
    with open(path, encoding="utf-8") as file:
        return json.load(file)


# Mengganti file JSON melalui file sementara.
def save_json(path, data):
    temp_file = path.with_suffix(path.suffix + '.tmp')
    temp_file.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
    temp_file.replace(path)


# Menyimpan titik simpan artikel dan error.
def save_checkpoint(results, errors):
    save_json(OUTPUT_FILE, list(results.values()))
    save_json(ERROR_FILE, list(errors.values()))


# Mengambil detail artikel sambil melanjutkan titik simpan sebelumnya.
def scrape_details():
    OUTPUT_FILE.parent.mkdir(parents=True, exist_ok=True)
    if not INPUT_FILE.exists():
        raise FileNotFoundError(f'File URL Bronze tidak ditemukan: {INPUT_FILE}')
    articles = load_json(INPUT_FILE, [])
    existing = load_json(OUTPUT_FILE, [])
    if OUTPUT_FILE.exists():
        raw = OUTPUT_FILE.read_bytes()
        archive = BRONZE_DIR / 'archive' / (hashlib.sha256(raw).hexdigest() + '.json')
        archive.parent.mkdir(parents=True, exist_ok=True)
        if not archive.exists():
            archive.write_bytes(raw)
    results = {}
    stored_urls = set()
    for item in existing:
        if item.get('article_id'):
            url = canonical_url(item['article_url'])
            if url not in stored_urls:
                results[item['article_id']] = item
                stored_urls.add(url)
    previous_errors = load_json(ERROR_FILE, [])
    errors = {item['article_id']: item for item in previous_errors if item.get('article_id')}
    articles = [article for article in articles if is_news(article.get('article_url'), article.get('category'))]
    if not articles:
        if not results:
            raise ValueError('Tidak ada artikel untuk diproses')
        print('Tidak ada URL baru; data sebelumnya tetap digunakan.')
        return
    session = create_session()
    target_articles = articles[:MAX_ARTICLES]
    print('SCRAPING DETAIL NUSANTARA TV')
    print('Target URL:', len(target_articles))
    print('Data sebelumnya:', len(results))
    try:
        for index, article in enumerate(target_articles, 1):
            article_id = article['article_id']
            url = article['article_url']
            if any(canonical_url(value['article_url']) == canonical_url(url) for value in results.values()):
                print(f'[{index}/{len(target_articles)}] SKIP - sudah tersimpan')
                continue
            print(f'\n[{index}/{len(target_articles)}] {url}')
            try:
                response = session.get(url, timeout=(10, 30))
                response.raise_for_status()
                soup = BeautifulSoup(response.text, 'html.parser')
                parsed = parse_article(soup, response.url)
                parsed['article_id'] = article_id
                parsed['crawled_at'] = datetime.now(timezone.utc).isoformat()

                # Validasi data utama
                if not parsed["title"]:
                    raise ValueError('Judul artikel kosong')
                if not parsed["content"]:
                    raise ValueError('Konten artikel kosong')
                if not parsed["published_at"]:
                    raise ValueError('Tanggal publikasi kosong')
                if not is_news(parsed['article_url'], parsed['category']):
                    raise ValueError('Kategori detail bukan news')
                results[article_id] = parsed

                # Hapus error jika sudah berhasil
                errors.pop(article_id, None)
                print(f"   OK | {parsed['category']} | {parsed['word_count']} kata | "
                      f"Penulis: {parsed['author'] or 'Tidak tersedia'}")
            except (requests.RequestException, ValueError) as error:
                logging.warning('Detail gagal %s: %s', url, error)
                errors[article_id] = {'article_id': article_id, 'article_url': url, 'error': str(error)}
                print('   ERROR:', error)

            # Penyimpanan kemajuan
            if index % CHECKPOINT_EVERY == 0:
                save_checkpoint(results, errors)
                print('   [CHECKPOINT] Data disimpan')

            # Jeda antarpermintaan
            time.sleep(REQUEST_DELAY + random.uniform(0, 1))
    except KeyboardInterrupt:
        print('\n[INFO] Scraping dihentikan pengguna')
    finally:
        save_checkpoint(results, errors)
        session.close()
        target_urls = {canonical_url(item['article_url']) for item in target_articles}
        stored_urls = {canonical_url(item['article_url']) for item in results.values()}
        successful = len(target_urls.intersection(stored_urls))
        print('SCRAPING DETAIL SELESAI')
        print('Target:', len(target_articles))
        print('Berhasil:', successful)
        print('Gagal / belum diproses:', len(target_articles) - successful)
        print('Total tersimpan:', len(results))
        print('Output:', OUTPUT_FILE)
    if successful != len(target_articles):
        raise RuntimeError('Scraping belum lengkap; retry akan melanjutkan checkpoint')


if __name__ == '__main__':
    scrape_details()
