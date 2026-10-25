# A real midnight integration failure

During AI-assisted implementation, the first live Order review run on 9 October 2026 created synthetic COD order **20** at **00:05:07 Asia/Kolkata**. WooCommerce displayed it, but the gateway's today-orders tool returned an empty page. The unit tests had passed because their mock transport returned fixtures without reproducing WordPress's SQL date conversion.

The declared store day was `[2026-10-08T18:30:00Z, 2026-10-09T18:30:00Z)`. The order's `date_created_gmt` was `2026-10-08T18:35:07`, so it should have been included.

Three read-only queries isolated the cause on the real store:

- Unfiltered order listing included order 20.
- `dates_are_gmt=true` with offset-bearing UTC filter strings returned zero rows.
- The same GMT-column query with bare UTC clock components returned order 20.

The installed WordPress `WP_Date_Query::build_mysql_datetime` converts an offset-bearing string to the site's timezone before formatting the SQL comparison, even when WooCommerce selected `post_date_gmt`. This applied an unintended second shift. WooCommerce's `dates_are_gmt` selects the column; it does not stop this string conversion.

The adapter now computes boundaries using the store's IANA timezone, converts them to UTC, and sends bare UTC clock components with `dates_are_gmt=true`. Public tool inputs still require offsets, and returned evidence still contains explicit UTC bounds. Local half-open filtering remains in place to handle inclusive variants. A regression models the observed WordPress behavior and requires the newly created midnight order while excluding the previous store-day order.

This is a compatibility correction for the verified WordPress/WooCommerce setup, not a claim that all third-party store extensions have identical query semantics. High-performance order storage and other version upgrades need the same real boundary checks. It is a useful interview example of why mocked HTTP success is insufficient evidence for a stateful integration.
