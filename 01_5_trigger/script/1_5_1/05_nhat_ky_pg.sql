-- Ghi nhật ký mọi thay đổi (INSERT, UPDATE, DELETE) của 4 bảng trong PostgreSQL:
-- một hàm trigger dùng chung và một trigger cho mỗi bảng.
CREATE TABLE nhat_ky (
  id          bigserial PRIMARY KEY,
  bang        text NOT NULL,
  thao_tac    text NOT NULL,
  du_lieu_cu  jsonb,
  du_lieu_moi jsonb,
  thoi_diem   timestamptz NOT NULL DEFAULT now()
);

CREATE FUNCTION ghi_nhat_ky() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  INSERT INTO nhat_ky (bang, thao_tac, du_lieu_cu, du_lieu_moi)
  VALUES (TG_TABLE_NAME, TG_OP,
          CASE WHEN TG_OP <> 'INSERT' THEN to_jsonb(OLD) END,
          CASE WHEN TG_OP <> 'DELETE' THEN to_jsonb(NEW) END);
  RETURN NULL;
END $$;

CREATE TRIGGER nk_customers AFTER INSERT OR UPDATE OR DELETE ON customers
  FOR EACH ROW EXECUTE FUNCTION ghi_nhat_ky();
CREATE TRIGGER nk_products AFTER INSERT OR UPDATE OR DELETE ON products
  FOR EACH ROW EXECUTE FUNCTION ghi_nhat_ky();
CREATE TRIGGER nk_orders AFTER INSERT OR UPDATE OR DELETE ON orders
  FOR EACH ROW EXECUTE FUNCTION ghi_nhat_ky();
CREATE TRIGGER nk_order_items AFTER INSERT OR UPDATE OR DELETE ON order_items
  FOR EACH ROW EXECUTE FUNCTION ghi_nhat_ky();
