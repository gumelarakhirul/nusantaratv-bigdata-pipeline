"""Empat DAG berantai. Aktifkan semuanya; jalankan hanya ntv_01_crawling."""
import os
from datetime import timedelta
import pendulum
from airflow.sdk import DAG
from airflow.providers.standard.operators.bash import BashOperator
from airflow.providers.standard.operators.trigger_dagrun import TriggerDagRunOperator

PYTHON = os.getenv("PIPELINE_PYTHON", "/opt/pipeline/bin/python")
DEFAULT_ARGS = {
    "owner": "nusantaratv",
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}


# Membuat DAG berurutan beserta pemicu DAG berikutnya.
def make_dag(dag_id, commands, next_dag=None, schedule=None):
    with DAG(
        dag_id=dag_id,
        schedule=schedule,
        start_date=pendulum.datetime(2026, 1, 1, tz="Asia/Jakarta"),
        catchup=False,
        max_active_runs=1,
        default_args=DEFAULT_ARGS,
        tags=["nusantaratv"],
        description="Jalankan DAG crawling untuk memulai seluruh pipeline.",
    ) as dag:
        previous = None
        # Jalankan perintah satu per satu sesuai urutan daftar.
        for task_id, command in commands:
            task = BashOperator(
                task_id=task_id,
                bash_command=f"{PYTHON} -m {command}",
                cwd="/opt/project",
                execution_timeout=timedelta(hours=6),
                do_xcom_push=False,
            )
            if previous is not None:
                previous >> task
            previous = task
        # Tunggu DAG berikutnya selesai sebelum menandai DAG ini sukses.
        if next_dag:
            trigger = TriggerDagRunOperator(
                task_id="trigger_next_dag",
                trigger_dag_id=next_dag,
                trigger_run_id="chain__{{ run_id }}",
                wait_for_completion=True,
                deferrable=True,
                poke_interval=30,
                retries=0,
                reset_dag_run=True,
            )
            previous >> trigger
    return dag


# 1. Ambil URL dan isi berita setiap pukul 07.00 WIB.
crawling = make_dag("ntv_01_crawling", [
    ("collect_urls", "src.crawling.crawler collect_urls"),
    ("scrape_details", "src.crawling.crawler scrape_details"),
], next_dag="ntv_02_ingestion", schedule="0 7 * * *")

# 2. Siapkan tabel dan masukkan artikel ke Neon.
ingestion = make_dag("ntv_02_ingestion", [
    ("initialize_schema", "src.ingestion.ingest_articles --initialize"),
    ("ingest_articles", "src.ingestion.ingest_articles"),
], next_dag="ntv_03_transformation")

# 3. Bersihkan teks dan jalankan preprocessing NLP.
transformation = make_dag("ntv_03_transformation", [
    ("transform_silver", "src.transformation.transform_silver"),
], next_dag="ntv_04_analytics")

# 4. Analisis topik LDA dan siapkan hasil visualisasi.
analytics = make_dag("ntv_04_analytics", [
    ("topic_modeling", "src.analytics.topic_modeling"),
    ("validate_and_export", "src.analytics.export_analytics"),
    ("visualize_topics", "src.analytics.visualize_topics"),
])
