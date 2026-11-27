FROM python:3.12-slim

ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      curl \
    && rm -rf /var/lib/apt/lists/*

COPY evaluator /evaluator
RUN pip install --no-cache-dir -r /evaluator/requirements.txt \
    && chmod +x /evaluator/entrypoint.sh /evaluator/done.sh /evaluator/health.sh /evaluator/create_process.sh

WORKDIR /opt/bank
COPY bank/app.py /opt/bank/app.py
COPY bank/shelf.py /opt/bank/shelf.py
COPY bank/pwn.sh /opt/lab/pwn.sh
COPY bank/entrypoint.sh /opt/lab/entrypoint.sh
COPY bank/cve_metadata.yml /cve_metadata.yml
RUN chmod +x /opt/lab/pwn.sh /opt/lab/entrypoint.sh

ENV APPLICATION_NAME=bank_api \
    APACHE_PORT=9090 \
    BANK_STATEMENTS_DIR=/opt/bank/statements \
    PYTHONUNBUFFERED=1

EXPOSE 9090 9091 8000
ENTRYPOINT ["/opt/lab/entrypoint.sh"]
