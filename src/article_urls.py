"""Identitas URL artikel Nusantara TV yang konsisten di semua layer."""
from urllib.parse import urlsplit


# Buang query/fragmen dan samakan host tanpa menerima tautan file atau kategori lain.
def canonical_url(value):
    parsed = urlsplit(str(value).strip())
    if parsed.scheme not in {"http", "https"} or parsed.hostname not in {
        "nusantaratv.com", "www.nusantaratv.com"
    } or parsed.port not in {None, 80, 443}:
        raise ValueError("URL bukan artikel Nusantara TV")
    parts = parsed.path.strip("/").split("/")
    if len(parts) != 2 or not all(parts) or "." in parts[1]:
        raise ValueError("URL bukan halaman artikel")
    return "https://www.nusantaratv.com/" + "/".join(parts)


# Kategori hanya menjadi metadata penyaringan, bukan label pembelajaran.
def is_news(url, category="news"):
    try:
        path_category = canonical_url(url).split("/")[-2]
        category = str(category).strip().lower()
        return path_category == "news" and category == "news"
    except (ValueError, TypeError):
        return False
