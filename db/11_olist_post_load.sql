-- Run in database "olist" as olist_owner, after COPY has loaded the CSVs.

-- 1. Denormalise customer_state onto fact tables (used by RLS).
UPDATE olist.orders o
   SET customer_state = c.customer_state
  FROM olist.customers c
 WHERE c.customer_id = o.customer_id;

UPDATE olist.order_items t
   SET customer_state = o.customer_state
  FROM olist.orders o
 WHERE o.order_id = t.order_id;

UPDATE olist.order_payments t
   SET customer_state = o.customer_state
  FROM olist.orders o
 WHERE o.order_id = t.order_id;

UPDATE olist.order_reviews t
   SET customer_state = o.customer_state
  FROM olist.orders o
 WHERE o.order_id = t.order_id;

-- Fails loudly if any fact row could not be mapped to a customer.
ALTER TABLE olist.orders         ALTER COLUMN customer_state SET NOT NULL;
ALTER TABLE olist.order_items    ALTER COLUMN customer_state SET NOT NULL;
ALTER TABLE olist.order_payments ALTER COLUMN customer_state SET NOT NULL;
ALTER TABLE olist.order_reviews  ALTER COLUMN customer_state SET NOT NULL;

-- 2. Foreign keys (validated against the loaded data).
--    products.product_category_name -> translation is NOT enforced: two upstream
--    categories (pc_gamer, portateis_cozinha_e_preparadores_de_alimentos) have no translation.
ALTER TABLE olist.orders         ADD CONSTRAINT orders_customer_fk   FOREIGN KEY (customer_id) REFERENCES olist.customers;
ALTER TABLE olist.order_items    ADD CONSTRAINT items_order_fk       FOREIGN KEY (order_id)    REFERENCES olist.orders;
ALTER TABLE olist.order_items    ADD CONSTRAINT items_product_fk     FOREIGN KEY (product_id)  REFERENCES olist.products;
ALTER TABLE olist.order_items    ADD CONSTRAINT items_seller_fk      FOREIGN KEY (seller_id)   REFERENCES olist.sellers;
ALTER TABLE olist.order_payments ADD CONSTRAINT payments_order_fk    FOREIGN KEY (order_id)    REFERENCES olist.orders;
ALTER TABLE olist.order_reviews  ADD CONSTRAINT reviews_order_fk     FOREIGN KEY (order_id)    REFERENCES olist.orders;

-- 3. Indexes for joins, RLS predicates and common filters.
CREATE INDEX customers_state_idx       ON olist.customers (customer_state);
CREATE INDEX customers_unique_idx      ON olist.customers (customer_unique_id);
CREATE INDEX orders_customer_idx       ON olist.orders (customer_id);
CREATE INDEX orders_state_idx          ON olist.orders (customer_state);
CREATE INDEX orders_purchase_ts_idx    ON olist.orders (order_purchase_timestamp);
CREATE INDEX items_product_idx         ON olist.order_items (product_id);
CREATE INDEX items_seller_idx          ON olist.order_items (seller_id);
CREATE INDEX items_state_idx           ON olist.order_items (customer_state);
CREATE INDEX payments_state_idx        ON olist.order_payments (customer_state);
CREATE INDEX reviews_order_idx         ON olist.order_reviews (order_id);
CREATE INDEX reviews_state_idx         ON olist.order_reviews (customer_state);
CREATE INDEX geolocation_zip_idx       ON olist.geolocation (geolocation_zip_code_prefix);

ANALYZE olist.customers, olist.geolocation, olist.orders, olist.order_items,
        olist.order_payments, olist.order_reviews, olist.products, olist.sellers,
        olist.product_category_name_translation;
