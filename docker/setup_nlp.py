"""Siapkan resource NLP saat build, bukan saat DAG diimpor."""
import os

import nltk
from nlp_id.lemmatizer import Lemmatizer
from nlp_id.stopword import StopWord
from nlp_id.postag import PosTag


# Gagalkan build bila resource lemmatizer atau POS tidak dapat digunakan.
def main():
    if not nltk.download('punkt_tab', download_dir=os.getenv('NLTK_DATA'), quiet=True):
        raise RuntimeError('Resource punkt_tab tidak dapat diunduh')
    print(Lemmatizer().lemmatize('pemerintah membangun jembatan'))
    print(StopWord().remove_stopword('ini adalah berita'))
    print(PosTag().get_pos_tag('presiden pemerintah'))


if __name__ == '__main__':
    main()
