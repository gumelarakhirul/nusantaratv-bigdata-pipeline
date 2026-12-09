"""Preprocessing corpus berita dengan nlp-id, tanpa label kategori."""
import hashlib
import inspect
import json
import re
import warnings
import logging
from functools import lru_cache
from importlib.metadata import version

from bs4 import BeautifulSoup

CUSTOM_STOPWORDS = {
    "nusantaratv", "nusantaratvcom", "ntv", "com", "www", "baca", "artikel",
    "berita", "redaksi", "ujar", "ungkap", "tutur", "imbuh",
}


# Muat komponen sekali saat dibutuhkan, tanpa unduhan saat impor DAG.
@lru_cache(maxsize=1)
def components():
    from nlp_id.lemmatizer import Lemmatizer
    from nlp_id.stopword import StopWord
    return Lemmatizer(), StopWord()


# Simpan teks asli di database; fungsi ini hanya menghasilkan corpus turunan.
def preprocess(content):
    if not isinstance(content, str):
        raise ValueError("Isi artikel harus berupa teks")
    text = BeautifulSoup(content, "html.parser").get_text(" ").lower()
    text = re.sub(r"https?://\S+|www\.\S+", " ", text)
    text = re.sub(r"[^a-z\s]", " ", text)
    tokens = text.split()
    lemma, stopword = components()
    text = stopword.remove_stopword(" ".join(tokens))
    text = " ".join(token for token in text.split() if token not in CUSTOM_STOPWORDS)
    # Pertahankan makna pemerintah agar tidak tercampur dengan perintah.
    text = ' '.join('pemerintah' if token in {'pemerintah', 'pemerintahan'}
                    else lemma.lemmatize(token) for token in text.split())
    text = stopword.remove_stopword(text)
    return [token for token in text.split()
            if token not in CUSTOM_STOPWORDS and 3 <= len(token) <= 100 and token.isalpha()]


# Versi aturan disimpan bersama model agar inference tidak mencampur corpus berbeda.
def signature():
    payload = inspect.getsource(preprocess) + json.dumps(sorted(CUSTOM_STOPWORDS)) + version("nlp-id")
    return hashlib.sha256(payload.encode()).hexdigest()


# POS membantu peninjauan keyword; seluruh kata tetap boleh masuk training.
@lru_cache(maxsize=1)
def pos_tagger():
    from nlp_id.postag import PosTag
    from sklearn.exceptions import InconsistentVersionWarning
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter('always', InconsistentVersionWarning)
        tagger = PosTag()
    tagger.compatibility_warnings = list(dict.fromkeys(str(item.message) for item in caught))
    for message in tagger.compatibility_warnings:
        logging.warning('Resource POS nlp-id: %s', message)
    return tagger


# NN/NNP disimpan sebagai petunjuk analis, bukan filter vocabulary training.
def noun_phrase(phrase):
    tags = pos_tagger().get_pos_tag(phrase)
    return any(tag == "NN" or tag == "NNP" for _, tag in tags)
