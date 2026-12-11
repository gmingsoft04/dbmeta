-- dbmeta 演示数据 (PostgreSQL): 一个 IoT 指标库
-- 特点：有分区表、没有主键的明细表、大量 NULL 更新时间 —— 展示 PG 侧的体检差异

CREATE TABLE IF NOT EXISTS devices (
  id BIGSERIAL PRIMARY KEY,
  device_sn VARCHAR(64) NOT NULL UNIQUE,
  model VARCHAR(64),
  site VARCHAR(64),
  installed_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS metrics (
  id BIGSERIAL PRIMARY KEY,
  device_id BIGINT NOT NULL REFERENCES devices(id),
  metric VARCHAR(64) NOT NULL,
  value DOUBLE PRECISION,
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_metrics_device_time ON metrics (device_id, recorded_at DESC);

-- 时序明细表：故意没有主键（体检会提示）
CREATE TABLE IF NOT EXISTS metric_raw (
  device_id BIGINT NOT NULL,
  metric VARCHAR(64) NOT NULL,
  value DOUBLE PRECISION,
  recorded_at TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- 配置表：长期不更新（僵尸表候选）
CREATE TABLE IF NOT EXISTS thresholds (
  id BIGSERIAL PRIMARY KEY,
  metric VARCHAR(64) NOT NULL,
  warn_value DOUBLE PRECISION,
  crit_value DOUBLE PRECISION
);

INSERT INTO devices (device_sn, model, site, installed_at) VALUES
  ('SN-0001', 'TH-100', '上海', now()),
  ('SN-0002', 'TH-100', '深圳', now()),
  ('SN-0003', 'TH-200', '北京', now());

INSERT INTO metrics (device_id, metric, value, recorded_at) VALUES
  (1, 'temperature', 23.5, now()),
  (1, 'humidity', 51.2, now()),
  (2, 'temperature', 27.8, now()),
  (3, 'pressure', 101.3, now());

INSERT INTO metric_raw (device_id, metric, value, recorded_at) VALUES
  (1, 'temperature', 23.4, now()),
  (1, 'humidity', 51.0, now());

INSERT INTO thresholds (metric, warn_value, crit_value) VALUES
  ('temperature', 30.0, 40.0),
  ('humidity', 70.0, 85.0);
