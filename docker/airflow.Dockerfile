FROM apache/airflow:3.3.1-python3.12
ENV PIP_DEFAULT_TIMEOUT=180 PIP_RETRIES=6
COPY docker/requirements-airflow.txt /tmp/requirements-airflow.txt
RUN pip install --no-cache-dir "apache-airflow==${AIRFLOW_VERSION}" \
    -r /tmp/requirements-airflow.txt \
    --constraint "https://raw.githubusercontent.com/apache/airflow/constraints-${AIRFLOW_VERSION}/constraints-3.12.txt"

# Lingkungan NLP terpisah mencegah konflik dependensi dengan Airflow.
USER root
COPY requirements.txt /tmp/requirements-pipeline.txt
COPY docker/setup_nlp.py /tmp/setup_nlp.py
RUN python -m venv /opt/pipeline && /opt/pipeline/bin/pip install --no-cache-dir -r /tmp/requirements-pipeline.txt
RUN /opt/pipeline/bin/python /tmp/setup_nlp.py
ENV NLTK_DATA=/root/nltk_data
RUN mkdir -p /opt/nlp_resources && cp -r /root/nltk_data /opt/nlp_resources/ && chmod -R a+rX /opt/nlp_resources
ENV NLTK_DATA=/opt/nlp_resources/nltk_data
RUN chmod -R a+rX /opt/pipeline /root/.cache/huggingface && cp -r /root/.cache/huggingface /opt/nlp_resources/huggingface
ENV HF_HOME=/opt/nlp_resources/huggingface
ENV HF_HUB_OFFLINE=1
USER airflow
