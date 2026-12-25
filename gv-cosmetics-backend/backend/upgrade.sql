-- PostgreSQL 14+. Run once on a clone first, with the application paused.
-- The original orders table remains the single writer for the rider workflow.
BEGIN;
SET LOCAL search_path = public, pg_catalog;
SET LOCAL lock_timeout = '8s';
LOCK TABLE products, orders, order_items, riders, users IN SHARE ROW EXCLUSIVE MODE;
CREATE TABLE IF NOT EXISTS gv_migrations (version text PRIMARY KEY, installed_at timestamptz DEFAULT now());
DO $$
BEGIN
 IF EXISTS (SELECT FROM products WHERE stock < 0) THEN
   RAISE EXCEPTION 'Reconcile negative stock before upgrading';
 END IF;
 IF to_regclass('public.deliveries') IS NOT NULL
    AND NOT EXISTS (SELECT FROM gv_migrations WHERE version='gv_panel_2') THEN
   RAISE EXCEPTION 'Existing deliveries table found. Review the existing schema before merging.';
 END IF;
END $$;
CREATE TABLE IF NOT EXISTS deliveries (
 id serial PRIMARY KEY, order_id integer NOT NULL UNIQUE REFERENCES orders(id) ON DELETE CASCADE,
 rider_id integer REFERENCES riders(id) ON DELETE SET NULL,
 shipping_name text, shipping_address text, shipping_phone text, tracking_number text,
 dest_lat double precision, dest_lng double precision, is_rush boolean NOT NULL DEFAULT false,
 status text NOT NULL, delivered_at timestamp, gv_synced_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX IF NOT EXISTS gv_delivery_rider ON deliveries (rider_id);
CREATE TABLE IF NOT EXISTS gv_releases (
 item_id integer PRIMARY KEY, order_number text NOT NULL, product_id integer, product_name text,
 quantity integer NOT NULL CHECK (quantity>0), released_at timestamptz, origin text NOT NULL
);
CREATE OR REPLACE FUNCTION gv_delivery_sync() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 IF NEW.shipping_address IS NOT NULL OR NEW.tracking_number IS NOT NULL OR NEW.rider_id IS NOT NULL
    OR NEW.status::text IN ('Shipped','Delivered') OR EXISTS(SELECT FROM deliveries WHERE order_id=NEW.id) THEN
   INSERT INTO deliveries(order_id,rider_id,shipping_name,shipping_address,shipping_phone,tracking_number,dest_lat,dest_lng,is_rush,status,delivered_at)
   VALUES(NEW.id,(SELECT id FROM riders WHERE id=NEW.rider_id),NEW.shipping_name,NEW.shipping_address,NEW.shipping_phone,
          NEW.tracking_number,NEW.dest_lat,NEW.dest_lng,coalesce(NEW.is_rush,false),NEW.status::text,NEW.delivered_at)
   ON CONFLICT(order_id) DO UPDATE SET rider_id=excluded.rider_id, shipping_name=excluded.shipping_name,
    shipping_address=excluded.shipping_address, shipping_phone=excluded.shipping_phone, tracking_number=excluded.tracking_number,
    dest_lat=excluded.dest_lat,dest_lng=excluded.dest_lng,is_rush=excluded.is_rush,status=excluded.status,
    delivered_at=excluded.delivered_at,gv_synced_at=clock_timestamp();
 END IF;
 IF NEW.status::text IN ('Shipped','Delivered') THEN
   INSERT INTO gv_releases SELECT i.id,NEW.order_number,i.product_id,i.product_name,i.quantity,clock_timestamp(),NEW.status::text
    FROM order_items i WHERE i.order_id=NEW.id ON CONFLICT DO NOTHING;
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gv_sync_order_delivery ON orders;
CREATE TRIGGER gv_sync_order_delivery AFTER INSERT OR UPDATE ON orders FOR EACH ROW EXECUTE FUNCTION gv_delivery_sync();
CREATE OR REPLACE FUNCTION gv_item_release() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO gv_releases SELECT NEW.id,o.order_number,NEW.product_id,NEW.product_name,NEW.quantity,clock_timestamp(),o.status::text
   FROM orders o WHERE o.id=NEW.order_id AND o.status::text IN ('Shipped','Delivered') ON CONFLICT DO NOTHING;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gv_release_new_line ON order_items;
CREATE TRIGGER gv_release_new_line AFTER INSERT ON order_items FOR EACH ROW EXECUTE FUNCTION gv_item_release();
INSERT INTO deliveries(order_id,rider_id,shipping_name,shipping_address,shipping_phone,tracking_number,dest_lat,dest_lng,is_rush,status,delivered_at)
SELECT o.id,r.id,o.shipping_name,o.shipping_address,o.shipping_phone,o.tracking_number,o.dest_lat,o.dest_lng,coalesce(o.is_rush,false),o.status::text,o.delivered_at
 FROM orders o LEFT JOIN riders r ON r.id=o.rider_id
 WHERE o.shipping_address IS NOT NULL OR o.tracking_number IS NOT NULL OR o.rider_id IS NOT NULL OR o.status::text IN ('Shipped','Delivered')
 ON CONFLICT(order_id) DO NOTHING;
-- Historical status does not prove the release time. Keep that timestamp NULL.
INSERT INTO gv_releases SELECT i.id,o.order_number,i.product_id,i.product_name,i.quantity,NULL,'Historical'
 FROM orders o JOIN order_items i ON i.order_id=o.id WHERE o.status::text IN ('Shipped','Delivered') ON CONFLICT DO NOTHING;

CREATE TABLE IF NOT EXISTS gv_batches (
 id bigserial PRIMARY KEY, product_id integer NOT NULL, lot text NOT NULL, supplier text, reference text,
 made date, expiry date, quantity integer NOT NULL CHECK(quantity>=0), created_at timestamptz NOT NULL DEFAULT now(),
 CHECK(made IS NULL OR expiry IS NULL OR made<expiry)
);
CREATE INDEX IF NOT EXISTS gv_batch_product ON gv_batches(product_id,expiry,id);
CREATE TABLE IF NOT EXISTS gv_movements (
 id bigserial PRIMARY KEY, product_id integer NOT NULL, product_name text NOT NULL, batch_id bigint REFERENCES gv_batches(id),
 kind text NOT NULL, before_qty integer, delta integer NOT NULL, after_qty integer, old_price numeric, new_price numeric,
 old_sale numeric, new_sale numeric, actor_id integer, reference text, reason text, supplier text,
 refund_id integer, created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS gv_movement_ref ON gv_movements(product_id,reference,kind);
CREATE TABLE IF NOT EXISTS gv_holds (id bigserial PRIMARY KEY, product_id integer NOT NULL, quantity integer NOT NULL CHECK(quantity>0), reference text NOT NULL, refund_id integer, actor_id integer, resolution text, resolved_at timestamptz);
CREATE TABLE IF NOT EXISTS gv_commands (
 request_id uuid PRIMARY KEY, actor_id integer NOT NULL, payload text NOT NULL, created_at timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX IF NOT EXISTS gv_supplier_line ON gv_batches(product_id,lower(supplier),lower(reference),lower(lot))
 WHERE supplier IS NOT NULL;
CREATE OR REPLACE FUNCTION gv_open_product(p products) RETURNS void LANGUAGE plpgsql AS $$
DECLARE k bigint;
BEGIN
 IF EXISTS(SELECT FROM gv_movements WHERE product_id=p.id) THEN RETURN; END IF;
 INSERT INTO gv_batches(product_id,lot,made,expiry,quantity) VALUES(p.id,'Opening balance',p.manufacture_date,p.expiry_date,coalesce(p.stock,0)) RETURNING id INTO k;
 INSERT INTO gv_movements(product_id,product_name,batch_id,kind,delta,after_qty,new_price,new_sale,actor_id)
 VALUES(p.id,p.name,k,'opening',0,coalesce(p.stock,0),p.price,p.sale_price,nullif(current_setting('gv.actor',true),'')::integer);
END $$;
SELECT gv_open_product(p) FROM products p WHERE NOT EXISTS (SELECT 1 FROM gv_movements m WHERE m.product_id=p.id);
CREATE OR REPLACE FUNCTION gv_product_guard() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE actor integer:=nullif(current_setting('gv.actor',true),'')::integer;
BEGIN
 IF TG_OP='INSERT' THEN PERFORM gv_open_product(NEW); RETURN NEW; END IF;
 IF TG_OP='DELETE' THEN
   IF coalesce(OLD.stock,0)<>0 THEN RAISE EXCEPTION 'Clear the remaining stock through the ledger before deletion'; END IF;
   INSERT INTO gv_movements(product_id,product_name,kind,delta,after_qty,actor_id) VALUES(OLD.id,OLD.name,'removed',0,0,actor); RETURN OLD;
 END IF;
 IF coalesce(NEW.stock,0)<>(SELECT coalesce(sum(quantity),0) FROM gv_batches WHERE product_id=NEW.id) THEN
   RAISE EXCEPTION 'Unreconciled inventory update. Use the stock movement service.';
 END IF;
 IF OLD.price IS DISTINCT FROM NEW.price OR OLD.sale_price IS DISTINCT FROM NEW.sale_price THEN
   INSERT INTO gv_movements(product_id,product_name,kind,delta,before_qty,after_qty,old_price,new_price,old_sale,new_sale,actor_id,reference,reason)
   VALUES(NEW.id,NEW.name,'price_adjustment',0,NEW.stock,NEW.stock,OLD.price,NEW.price,OLD.sale_price,NEW.sale_price,actor,
     nullif(current_setting('gv.ref',true),''),coalesce(nullif(current_setting('gv.reason',true),''),'Catalog edit'));
 END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gv_product_guard_v2 ON products;
CREATE TRIGGER gv_product_guard_v2 AFTER INSERT OR UPDATE OR DELETE ON products FOR EACH ROW EXECUTE FUNCTION gv_product_guard();
CREATE TABLE IF NOT EXISTS gv_login_windows (scope text PRIMARY KEY, started_at timestamptz NOT NULL, attempts integer NOT NULL);
CREATE TABLE IF NOT EXISTS gv_invalid_tokens (jti text PRIMARY KEY, expires_at timestamptz NOT NULL);
CREATE TABLE IF NOT EXISTS gv_password_changes (user_id integer PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE, changed_at timestamptz NOT NULL);
CREATE OR REPLACE FUNCTION gv_password_changed() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
 INSERT INTO gv_password_changes VALUES(NEW.id,clock_timestamp()) ON CONFLICT(user_id) DO UPDATE SET changed_at=excluded.changed_at;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS gv_revoke_changed ON users;
CREATE TRIGGER gv_revoke_changed AFTER UPDATE OF password_hash ON users FOR EACH ROW WHEN(OLD.password_hash IS DISTINCT FROM NEW.password_hash) EXECUTE FUNCTION gv_password_changed();
INSERT INTO gv_migrations(version) VALUES ('gv_panel_2') ON CONFLICT DO NOTHING;
COMMIT;
