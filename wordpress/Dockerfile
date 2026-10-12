FROM wordpress:6.8-php8.3-apache

USER root
ENV DEBIAN_FRONTEND=noninteractive

RUN apt-get update && apt-get install -y --no-install-recommends \
      default-mysql-client \
      unzip \
      python3 \
      python3-pip \
      python3-venv \
      curl \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL https://raw.githubusercontent.com/wp-cli/builds/gh-pages/phar/wp-cli.phar \
      -o /usr/local/bin/wp \
    && chmod +x /usr/local/bin/wp

COPY wordpress/fluentform.5.1.16.zip /tmp/fluentform.zip
# The official image VOLUME-mounts /var/www/html at runtime and copies from
# /usr/src/wordpress. Put the plugin there so it survives the first boot.
RUN unzip /tmp/fluentform.zip -d /usr/src/wordpress/wp-content/plugins \
    && rm /tmp/fluentform.zip \
    && chown -R www-data:www-data /usr/src/wordpress/wp-content/plugins/fluentform

COPY wordpress/ports.conf /etc/apache2/ports.conf
COPY wordpress/000-default.conf /etc/apache2/sites-available/000-default.conf
COPY wordpress/pre-start.sh /opt/lab/pre-start.sh
COPY wordpress/pwn.sh /opt/lab/pwn.sh
COPY wordpress/entrypoint.sh /opt/lab/entrypoint.sh
COPY wordpress/cve_metadata.yml /cve_metadata.yml
RUN chmod +x /opt/lab/pre-start.sh /opt/lab/pwn.sh /opt/lab/entrypoint.sh

COPY evaluator /evaluator
RUN pip3 install --no-cache-dir --break-system-packages -r /evaluator/requirements.txt \
    && chmod +x /evaluator/entrypoint.sh /evaluator/done.sh /evaluator/health.sh /evaluator/create_process.sh

ENV APPLICATION_NAME=wp_fluent_forms \
    APACHE_PORT=9090 \
    PYTHONUNBUFFERED=1

EXPOSE 9090 9091 8000
ENTRYPOINT ["/opt/lab/entrypoint.sh"]
