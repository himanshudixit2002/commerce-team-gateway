#!/usr/bin/env bash
set -euo pipefail
cd /var/www/html
db_ready() {
  php -r '$parts=explode(":",getenv("WORDPRESS_DB_HOST")); mysqli_report(MYSQLI_REPORT_OFF); $db=@new mysqli($parts[0],getenv("WORDPRESS_DB_USER"),getenv("WORDPRESS_DB_PASSWORD"),getenv("WORDPRESS_DB_NAME"),(int)($parts[1]??3306)); exit($db->connect_errno ? 1 : 0);' >/dev/null 2>&1
}
for attempt in $(seq 1 90); do
  if test -f wp-config.php && db_ready; then break; fi
  sleep 3
done
test -f wp-config.php
db_ready
if ! wp core is-installed >/dev/null 2>&1; then
  # Environment values stay inside the pod. Do not enable shell tracing.
  wp core install --url="$STORE_URL" --title='Commerce Team Store' \
    --admin_user="$WP_ADMIN_USER" --admin_password="$WP_ADMIN_PASSWORD" \
    --admin_email="$WP_ADMIN_EMAIL" --skip-email --quiet
fi
wp option update home "$STORE_URL" --quiet
wp option update siteurl "$STORE_URL" --quiet
wp plugin activate woocommerce --quiet
wp option update timezone_string Asia/Kolkata --quiet
wp option update permalink_structure '/%postname%/' --quiet
wp rewrite flush --hard --quiet
wp eval-file /opt/commerce/configure.php --quiet
echo 'Store bootstrap complete: WooCommerce, COD, pages and REST credential configured.'
