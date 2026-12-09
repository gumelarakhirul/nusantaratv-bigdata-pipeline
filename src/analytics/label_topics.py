"""Nama topik diisi analis sesudah melihat keyword dan contoh artikel."""
import argparse
from config.database import get_connection


# Perubahan nama tidak melatih ulang model atau mengganti probabilitasnya.
def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--version', required=True)
    parser.add_argument('--index', type=int, required=True)
    parser.add_argument('--name', required=True)
    args = parser.parse_args()
    name = args.name.strip()
    if not name or len(name) > 120 or any(ord(char) < 32 for char in name):
        raise ValueError('Nama topik harus berupa teks 1-120 karakter')
    conn = get_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute('UPDATE gold.dim_topic SET topic_name=%s WHERE model_version=%s AND topic_index=%s RETURNING topic_id',
                           (name, args.version, args.index))
            if not cursor.fetchone():
                raise ValueError('Versi atau indeks topik tidak ditemukan')
        conn.commit()
        print('Nama topik disimpan. Jalankan ekspor analytics untuk memperbarui CSV.')
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == '__main__':
    main()
