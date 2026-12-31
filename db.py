# -*- coding: utf-8 -*-
"""SQLite 仓储层：连接、建表与通用查询辅助。"""
import os
import sqlite3

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'instance', 'hrms.sqlite')

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(
  id INTEGER PRIMARY KEY,
  username TEXT UNIQUE NOT NULL,
  password_hash TEXT NOT NULL,
  real_name TEXT DEFAULT '',
  dept TEXT DEFAULT '',
  phone TEXT DEFAULT '',
  email TEXT DEFAULT '',
  wecom_account TEXT DEFAULT '',
  org_unit_id INTEGER,
  leader_id INTEGER,
  active INTEGER DEFAULT 1,
  created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS roles(
  id INTEGER PRIMARY KEY, name TEXT, description TEXT, permissions TEXT
);
CREATE TABLE IF NOT EXISTS user_roles(
  user_id INTEGER, role_id INTEGER, PRIMARY KEY(user_id, role_id)
);
CREATE TABLE IF NOT EXISTS org_units(
  id INTEGER PRIMARY KEY, name TEXT, code TEXT, parent_id INTEGER,
  leader_user_id INTEGER, sort_order INTEGER DEFAULT 0, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS prod_lines(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, workshop TEXT,
  owner_user_id INTEGER, owner TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS stations(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, line_id INTEGER,
  owner_user_id INTEGER, owner TEXT DEFAULT '', threshold_sec INTEGER DEFAULT 300,
  min_downtime_sec INTEGER DEFAULT 3600, version TEXT DEFAULT 'v1',
  auto_detect INTEGER DEFAULT 0, active INTEGER DEFAULT 1, note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS devices(
  id INTEGER PRIMARY KEY, code TEXT UNIQUE, name TEXT, line_id INTEGER,
  station_code TEXT, owner_user_id INTEGER, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS call_types(
  id INTEGER PRIMARY KEY, name TEXT, sort_order INTEGER DEFAULT 0, active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS downtime_categories(
  id INTEGER PRIMARY KEY, big_class TEXT, name TEXT, sort_order INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS products(
  id INTEGER PRIMARY KEY AUTOINCREMENT, code TEXT, name TEXT, work_order TEXT
);
CREATE TABLE IF NOT EXISTS teams(
  id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, dept TEXT
);
CREATE TABLE IF NOT EXISTS prod_flow_raw(
  id INTEGER PRIMARY KEY, station_code TEXT, barcode TEXT, event_time TEXT,
  status TEXT, device_no TEXT, work_order TEXT, work_order_start_id TEXT,
  product_code TEXT, source TEXT, created_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_flow_station_time ON prod_flow_raw(station_code, event_time);
CREATE INDEX IF NOT EXISTS idx_flow_time ON prod_flow_raw(event_time);
CREATE TABLE IF NOT EXISTS downtime_slices(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  slice_code TEXT,
  station_code TEXT,
  line_name TEXT,
  start_time TEXT,
  end_time TEXT,
  duration_min REAL DEFAULT 0,
  source TEXT DEFAULT 'manual',
  threshold_version TEXT DEFAULT '',
  parent_id INTEGER,
  flow_ids TEXT DEFAULT '-',
  initiator TEXT DEFAULT '',
  handler TEXT DEFAULT '',
  status TEXT DEFAULT 'pending',
  category_id INTEGER,
  reason TEXT DEFAULT '',
  loss_qty REAL DEFAULT 0,
  responsible_team TEXT DEFAULT '',
  remark TEXT DEFAULT '',
  improvement TEXT DEFAULT '',
  product_code TEXT DEFAULT '',
  andon_id INTEGER,
  notified INTEGER DEFAULT 0,
  is_parent INTEGER DEFAULT 0,
  created_at TEXT DEFAULT '',
  updated_at TEXT DEFAULT ''
);
CREATE INDEX IF NOT EXISTS idx_slice_start ON downtime_slices(start_time);
CREATE INDEX IF NOT EXISTS idx_slice_station ON downtime_slices(station_code);
CREATE TABLE IF NOT EXISTS andon_tickets(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  ticket_no TEXT UNIQUE,
  line_code TEXT,
  device_code TEXT,
  call_type TEXT,
  priority TEXT DEFAULT 'normal',
  caller TEXT DEFAULT '',
  callee_id INTEGER,
  callee_name TEXT DEFAULT '',
  handler_name TEXT DEFAULT '',
  closer TEXT DEFAULT '',
  description TEXT DEFAULT '',
  created_at TEXT,
  accepted_at TEXT,
  processing_at TEXT,
  recovered_at TEXT,
  closed_at TEXT,
  status TEXT DEFAULT 'calling',
  downtime_id INTEGER,
  notify_group TEXT DEFAULT '',
  escalation TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notify_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, channel TEXT DEFAULT 'wecom', scene TEXT DEFAULT '',
  receiver TEXT DEFAULT '', result TEXT DEFAULT '成功', content TEXT DEFAULT '',
  andon_id INTEGER, downtime_id INTEGER
);
CREATE TABLE IF NOT EXISTS attachments(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  downtime_id INTEGER, filename TEXT, stored_name TEXT, size INTEGER DEFAULT 0,
  uploaded_by TEXT DEFAULT '', created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS report_schemes(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  name TEXT, start_date TEXT DEFAULT '', end_date TEXT DEFAULT '',
  station TEXT DEFAULT '', source TEXT DEFAULT '', status TEXT DEFAULT '',
  reason TEXT DEFAULT '', product_code TEXT DEFAULT '', all_flag TEXT DEFAULT '',
  created_by TEXT DEFAULT '', created_at TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS sys_config(
  key TEXT PRIMARY KEY, value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS notify_templates(
  key TEXT PRIMARY KEY, value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS clean_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, operator TEXT DEFAULT '', message TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS audit_logs(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  created_at TEXT, username TEXT DEFAULT '', action TEXT DEFAULT '',
  target TEXT DEFAULT '', detail TEXT DEFAULT '-', ip TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shift_templates(
  code TEXT PRIMARY KEY, name TEXT, periods TEXT, color TEXT DEFAULT '#dbeafe', active INTEGER DEFAULT 1
);
CREATE TABLE IF NOT EXISTS shift_rules(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  station_code TEXT, effective_from TEXT,
  wd_0 TEXT, wd_1 TEXT, wd_2 TEXT, wd_3 TEXT, wd_4 TEXT, wd_5 TEXT, wd_6 TEXT,
  note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS shift_exceptions(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  plan_date TEXT, station_code TEXT, shift_code TEXT, periods TEXT, note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS app_state(
  key TEXT PRIMARY KEY, value TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS station_history(
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  station_id INTEGER, version TEXT, threshold_sec INTEGER, min_downtime_sec INTEGER,
  note TEXT DEFAULT '', username TEXT DEFAULT '', created_at TEXT DEFAULT ''
);
"""


def connect(path=None):
    """返回带 Row 工厂的 SQLite 连接。"""
    conn = sqlite3.connect(path or DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA journal_mode=WAL')
    return conn


def init_schema(conn):
    conn.executescript(SCHEMA)
    conn.commit()
