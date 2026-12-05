-- Run in database "olist" as olist_owner (setup_db.py does SET ROLE olist_owner).
-- Rebuilds the schema from scratch: the CSVs in data/raw are the source of truth.
-- Column names follow the public Olist CSVs exactly, including the upstream typos
-- product_name_lenght / product_description_lenght.
-- customer_state on fact tables is denormalised from customers (filled in 11_olist_post_load.sql)
-- so RLS policies compare one column instead of running a subquery per row.

DROP SCHEMA IF EXISTS sec CASCADE;
DROP SCHEMA IF EXISTS olist CASCADE;
CREATE SCHEMA olist;

CREATE TABLE olist.customers (
    customer_id              text PRIMARY KEY,
    customer_unique_id       text NOT NULL,
    customer_zip_code_prefix text NOT NULL,   -- as in CSV: leading zeros were dropped upstream
    customer_city            text NOT NULL,
    customer_state           text NOT NULL
);

CREATE TABLE olist.geolocation (
    geolocation_id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,  -- surrogate: CSV has duplicate rows
    geolocation_zip_code_prefix text NOT NULL,
    geolocation_lat             double precision NOT NULL,
    geolocation_lng             double precision NOT NULL,
    geolocation_city            text NOT NULL,
    geolocation_state           text NOT NULL
);

CREATE TABLE olist.orders (
    order_id                      text PRIMARY KEY,
    customer_id                   text NOT NULL,
    order_status                  text NOT NULL,
    order_purchase_timestamp      timestamp NOT NULL,
    order_approved_at             timestamp,
    order_delivered_carrier_date  timestamp,
    order_delivered_customer_date timestamp,
    order_estimated_delivery_date timestamp NOT NULL,
    customer_state                text            -- denormalised, filled after load
);

CREATE TABLE olist.order_items (
    order_id            text NOT NULL,
    order_item_id       smallint NOT NULL,
    product_id          text NOT NULL,
    seller_id           text NOT NULL,
    shipping_limit_date timestamp NOT NULL,
    price               numeric(10,2) NOT NULL,
    freight_value       numeric(10,2) NOT NULL,
    customer_state      text,
    PRIMARY KEY (order_id, order_item_id)
);

CREATE TABLE olist.order_payments (
    order_id             text NOT NULL,
    payment_sequential   smallint NOT NULL,
    payment_type         text NOT NULL,
    payment_installments smallint NOT NULL,
    payment_value        numeric(10,2) NOT NULL,
    customer_state       text,
    PRIMARY KEY (order_id, payment_sequential)
);

-- review_id alone is not unique upstream (one review can cover several orders).
CREATE TABLE olist.order_reviews (
    review_id               text NOT NULL,
    order_id                text NOT NULL,
    review_score            smallint NOT NULL,
    review_comment_title    text,
    review_comment_message  text,
    review_creation_date    timestamp NOT NULL,
    review_answer_timestamp timestamp NOT NULL,
    customer_state          text,
    PRIMARY KEY (review_id, order_id)
);

CREATE TABLE olist.products (
    product_id                 text PRIMARY KEY,
    product_category_name      text,
    product_name_lenght        integer,
    product_description_lenght integer,
    product_photos_qty         integer,
    product_weight_g           integer,
    product_length_cm          integer,
    product_height_cm          integer,
    product_width_cm           integer
);

CREATE TABLE olist.sellers (
    seller_id              text PRIMARY KEY,
    seller_zip_code_prefix text NOT NULL,
    seller_city            text NOT NULL,
    seller_state           text NOT NULL
);

CREATE TABLE olist.product_category_name_translation (
    product_category_name         text PRIMARY KEY,
    product_category_name_english text NOT NULL
);
