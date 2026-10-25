<?php
// Runs only through WP-CLI. Reruns reconcile settings and the same API key.
if (!defined('WP_CLI') || !WP_CLI) { exit(1); }
WC_Install::create_pages();
update_option('woocommerce_currency', 'INR');
update_option('woocommerce_default_country', 'IN:DL');
update_option('woocommerce_store_address', 'Demo store');
update_option('woocommerce_store_city', 'New Delhi');
update_option('woocommerce_store_postcode', '110001');
update_option('woocommerce_calc_taxes', 'no');
update_option('woocommerce_enable_guest_checkout', 'yes');
update_option('woocommerce_cod_settings', ['enabled' => 'yes', 'enable_for_virtual' => 'yes', 'title' => 'Cash on delivery', 'description' => 'Demo checkout; no payment is collected.', 'instructions' => 'Demo order only.']);
$zones = WC_Shipping_Zones::get_zones();
$zone = new WC_Shipping_Zone(0);
$has_free = false;
foreach ($zone->get_shipping_methods() as $method) { if ($method->id === 'free_shipping') { $has_free = true; } }
if (!$has_free) { $zone->add_shipping_method('free_shipping'); }
global $wpdb;
$raw_key = getenv('WOO_CONSUMER_KEY');
$raw_secret = getenv('WOO_CONSUMER_SECRET');
if (!$raw_key || !$raw_secret) { throw new RuntimeException('Missing REST credential'); }
$table = $wpdb->prefix . 'woocommerce_api_keys';
$hashed = wc_api_hash($raw_key);
$admin = get_user_by('login', getenv('WP_ADMIN_USER'));
if (!$admin) { throw new RuntimeException('Store admin missing'); }
$exists = $wpdb->get_var($wpdb->prepare("SELECT key_id FROM {$table} WHERE consumer_key = %s", $hashed));
if (!$exists) {
  $ok = $wpdb->insert($table, ['user_id' => $admin->ID, 'description' => 'Commerce gateway adapter', 'permissions' => 'read_write', 'consumer_key' => $hashed, 'consumer_secret' => $raw_secret, 'truncated_key' => substr($raw_key, -7)], ['%d', '%s', '%s', '%s', '%s', '%s']);
  if (!$ok) { throw new RuntimeException('REST credential creation failed'); }
}
if (!get_page_by_path('commerce-demo-product', OBJECT, 'product')) {
  $product = new WC_Product_Simple();
  $product->set_name('Commerce Demo Product');
  $product->set_slug('commerce-demo-product');
  $product->set_regular_price('299.00');
  $product->set_virtual(true);
  $product->set_status('publish');
  $product->save();
}
