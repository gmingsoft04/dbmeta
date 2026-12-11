-- dbmeta 演示数据 (MySQL): 一个小型电商库
-- 特点：有僵尸表(很久未更新)、有无主键表、有大表、有索引偏重的表 —— 便于演示体检能力

CREATE TABLE IF NOT EXISTS customers (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  name VARCHAR(64) NOT NULL,
  email VARCHAR(128) NOT NULL,
  country VARCHAR(32),
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  KEY idx_email (email),
  KEY idx_country_created (country, created_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS products (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  sku VARCHAR(32) NOT NULL,
  title VARCHAR(255) NOT NULL,
  category VARCHAR(64),
  price DECIMAL(12,2) NOT NULL,
  stock INT NOT NULL DEFAULT 0,
  created_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  UNIQUE KEY uk_sku (sku),
  KEY idx_category_price (category, price)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS orders (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  customer_id BIGINT NOT NULL,
  total_amount DECIMAL(14,2) NOT NULL,
  status VARCHAR(16) NOT NULL,
  placed_at DATETIME NOT NULL,
  updated_at DATETIME NOT NULL,
  KEY idx_customer (customer_id),
  KEY idx_status_placed (status, placed_at)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

CREATE TABLE IF NOT EXISTS order_items (
  id BIGINT PRIMARY KEY AUTO_INCREMENT,
  order_id BIGINT NOT NULL,
  product_id BIGINT NOT NULL,
  quantity INT NOT NULL,
  unit_price DECIMAL(12,2) NOT NULL,
  created_at DATETIME NOT NULL,
  KEY idx_order (order_id),
  KEY idx_product (product_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 无主键表（体检应点出主键缺失）
CREATE TABLE IF NOT EXISTS audit_log (
  id BIGINT NOT NULL,
  action VARCHAR(64),
  payload TEXT,
  created_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

-- 僵尸表：只建表不写入 -> update_time 长期为 NULL/陈旧
CREATE TABLE IF NOT EXISTS legacy_shipping (
  id BIGINT PRIMARY KEY,
  carrier VARCHAR(64),
  tracking_no VARCHAR(64),
  created_at DATETIME NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;

INSERT INTO customers (name, email, country, created_at, updated_at) VALUES
  ('张伟', 'zhangwei@example.com', 'CN', NOW(), NOW()),
  ('Alice Chen', 'alice@example.com', 'SG', NOW(), NOW()),
  ('Bob Lee', 'bob@example.com', 'US', NOW(), NOW());

INSERT INTO products (sku, title, category, price, stock, created_at, updated_at) VALUES
  ('SKU-1001', '无线机械键盘', '外设', 399.00, 120, NOW(), NOW()),
  ('SKU-1002', '人体工学椅', '家具', 1899.00, 35, NOW(), NOW()),
  ('SKU-1003', '4K 显示器', '显示', 2299.00, 18, NOW(), NOW());

INSERT INTO orders (customer_id, total_amount, status, placed_at, updated_at) VALUES
  (1, 399.00, 'paid', NOW(), NOW()),
  (2, 1899.00, 'shipped', NOW(), NOW()),
  (3, 2299.00, 'pending', NOW(), NOW());

INSERT INTO order_items (order_id, product_id, quantity, unit_price, created_at) VALUES
  (1, 1, 1, 399.00, NOW()),
  (2, 2, 1, 1899.00, NOW()),
  (3, 3, 1, 2299.00, NOW());

INSERT INTO audit_log (id, action, payload, created_at) VALUES
  (1, 'user.login', '{"uid": 1}', NOW()),
  (2, 'order.create', '{"order_id": 1}', NOW());
