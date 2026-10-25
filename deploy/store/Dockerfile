FROM wordpress:cli-2.12.0-php8.3@sha256:36243da432a0f0a3b56dc3240ecee9b159108d71305e7c064d987a20a465bfde AS cli
FROM wordpress:7.1.3-php8.3-apache@sha256:8ecd8d8e374167ea22235acf30f80d1165b82f07ffa5bcef90c1cad8f7be251f
ARG WOO_VERSION=11.2.0
ARG WOO_SHA256=14e7539a4988c3654c637804301b430b30530d3421558313949cd2998d57cfa5
COPY --from=cli /usr/local/bin/wp /usr/local/bin/wp
RUN apt-get update && apt-get install -y --no-install-recommends unzip ca-certificates \
    && curl -fsSL "https://github.com/woocommerce/woocommerce/releases/download/${WOO_VERSION}/woocommerce.zip" -o /tmp/woocommerce.zip \
    && echo "${WOO_SHA256}  /tmp/woocommerce.zip" | sha256sum -c - \
    && unzip -q /tmp/woocommerce.zip -d /usr/src/wordpress/wp-content/plugins \
    && chown -R www-data:www-data /usr/src/wordpress/wp-content/plugins/woocommerce \
    && rm /tmp/woocommerce.zip && rm -rf /var/lib/apt/lists/*
COPY deploy/store/bootstrap.sh deploy/store/configure.php /opt/commerce/
