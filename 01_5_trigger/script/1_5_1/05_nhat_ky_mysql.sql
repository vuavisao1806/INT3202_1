-- Ghi nhật ký mọi thay đổi (INSERT, UPDATE, DELETE) của 4 bảng trong MySQL:
-- mỗi trigger chỉ gắn với một sự kiện và phải liệt kê từng cột, nên cần 12 trigger.
CREATE TABLE nhat_ky (
  id          bigint AUTO_INCREMENT PRIMARY KEY,
  bang        varchar(30) NOT NULL,
  thao_tac    varchar(10) NOT NULL,
  du_lieu_cu  json,
  du_lieu_moi json,
  thoi_diem   datetime(6) NOT NULL DEFAULT CURRENT_TIMESTAMP(6)
);

CREATE TRIGGER nk_customers_ins AFTER INSERT ON customers FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_moi) VALUES ('customers', 'INSERT',
    JSON_OBJECT('customer_id', NEW.customer_id, 'full_name', NEW.full_name, 'city', NEW.city,
                'segment', NEW.segment, 'created_at', NEW.created_at));
CREATE TRIGGER nk_customers_upd AFTER UPDATE ON customers FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu, du_lieu_moi) VALUES ('customers', 'UPDATE',
    JSON_OBJECT('customer_id', OLD.customer_id, 'full_name', OLD.full_name, 'city', OLD.city,
                'segment', OLD.segment, 'created_at', OLD.created_at),
    JSON_OBJECT('customer_id', NEW.customer_id, 'full_name', NEW.full_name, 'city', NEW.city,
                'segment', NEW.segment, 'created_at', NEW.created_at));
CREATE TRIGGER nk_customers_del AFTER DELETE ON customers FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu) VALUES ('customers', 'DELETE',
    JSON_OBJECT('customer_id', OLD.customer_id, 'full_name', OLD.full_name, 'city', OLD.city,
                'segment', OLD.segment, 'created_at', OLD.created_at));

CREATE TRIGGER nk_products_ins AFTER INSERT ON products FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_moi) VALUES ('products', 'INSERT',
    JSON_OBJECT('product_id', NEW.product_id, 'product_name', NEW.product_name,
                'category', NEW.category, 'unit_price', NEW.unit_price));
CREATE TRIGGER nk_products_upd AFTER UPDATE ON products FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu, du_lieu_moi) VALUES ('products', 'UPDATE',
    JSON_OBJECT('product_id', OLD.product_id, 'product_name', OLD.product_name,
                'category', OLD.category, 'unit_price', OLD.unit_price),
    JSON_OBJECT('product_id', NEW.product_id, 'product_name', NEW.product_name,
                'category', NEW.category, 'unit_price', NEW.unit_price));
CREATE TRIGGER nk_products_del AFTER DELETE ON products FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu) VALUES ('products', 'DELETE',
    JSON_OBJECT('product_id', OLD.product_id, 'product_name', OLD.product_name,
                'category', OLD.category, 'unit_price', OLD.unit_price));

CREATE TRIGGER nk_orders_ins AFTER INSERT ON orders FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_moi) VALUES ('orders', 'INSERT',
    JSON_OBJECT('order_id', NEW.order_id, 'customer_id', NEW.customer_id,
                'order_date', NEW.order_date, 'status', NEW.status));
CREATE TRIGGER nk_orders_upd AFTER UPDATE ON orders FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu, du_lieu_moi) VALUES ('orders', 'UPDATE',
    JSON_OBJECT('order_id', OLD.order_id, 'customer_id', OLD.customer_id,
                'order_date', OLD.order_date, 'status', OLD.status),
    JSON_OBJECT('order_id', NEW.order_id, 'customer_id', NEW.customer_id,
                'order_date', NEW.order_date, 'status', NEW.status));
CREATE TRIGGER nk_orders_del AFTER DELETE ON orders FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu) VALUES ('orders', 'DELETE',
    JSON_OBJECT('order_id', OLD.order_id, 'customer_id', OLD.customer_id,
                'order_date', OLD.order_date, 'status', OLD.status));

CREATE TRIGGER nk_order_items_ins AFTER INSERT ON order_items FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_moi) VALUES ('order_items', 'INSERT',
    JSON_OBJECT('order_id', NEW.order_id, 'line_no', NEW.line_no, 'product_id', NEW.product_id,
                'quantity', NEW.quantity, 'unit_price', NEW.unit_price));
CREATE TRIGGER nk_order_items_upd AFTER UPDATE ON order_items FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu, du_lieu_moi) VALUES ('order_items', 'UPDATE',
    JSON_OBJECT('order_id', OLD.order_id, 'line_no', OLD.line_no, 'product_id', OLD.product_id,
                'quantity', OLD.quantity, 'unit_price', OLD.unit_price),
    JSON_OBJECT('order_id', NEW.order_id, 'line_no', NEW.line_no, 'product_id', NEW.product_id,
                'quantity', NEW.quantity, 'unit_price', NEW.unit_price));
CREATE TRIGGER nk_order_items_del AFTER DELETE ON order_items FOR EACH ROW
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu) VALUES ('order_items', 'DELETE',
    JSON_OBJECT('order_id', OLD.order_id, 'line_no', OLD.line_no, 'product_id', OLD.product_id,
                'quantity', OLD.quantity, 'unit_price', OLD.unit_price));
