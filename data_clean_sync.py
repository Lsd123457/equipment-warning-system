# -*- coding: utf-8 -*-
"""独立数据清洗同步脚本（本地复刻版）。

用法：
    python data_clean_sync.py [--slot s1] [--limit N] [--days N] [--preview]

读取 instance/hrms.sqlite 中 sys_config.clean_sources 的指定数据源配置：
  - db_type=sqlite：直连外部 sqlite 文件，按时间列拉取窗口内过站记录 → 别名归一/站点白名单/时间校验/去重
    → 幂等写入 prod_flow_raw（--preview 时只统计不写库）。
  - 其他数据库类型：本地复刻版未安装对应驱动，直接返回失败结果，不伪造成功。

最后一行固定输出：CLEAN_SYNC_RESULT_JSON: {...}
本脚本供命令行/计划任务独立执行；Web 端「演练/正式同步」按钮在进程内走同一套清洗口径。
"""
import argparse
import json
import os
import sqlite3
from datetime import datetime, timedelta

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'instance', 'hrms.sqlite')


def _parse_map(s):
    out = {}
    for part in str(s or '').split(','):
        if '=' in part:
            a, b = part.split('=', 1)
            out[a.strip()] = b.strip()
    return out


def sync(conn, slot, limit, days, preview):
    cfg = slot.get('config') or {}
    dtype = (cfg.get('db_type') or '').lower()
    if dtype != 'sqlite':
        return {'ok': False, 'fetched': 0, 'valid': 0, 'added': 0, 'skipped': 0,
                'error': '本地复刻版未安装 %s 数据库驱动，无法连接外部数据源' % (dtype or '外部')}
    path = (cfg.get('db_name') or '').strip()
    if not path and (cfg.get('db_url') or '').startswith('sqlite:///'):
        path = cfg['db_url'][len('sqlite:///'):]
    if path and not os.path.isabs(path):
        path = os.path.join(BASE_DIR, path)
    if not path or not os.path.exists(path):
        return {'ok': False, 'fetched': 0, 'valid': 0, 'added': 0, 'skipped': 0,
                'error': '外部 sqlite 数据源文件不存在：%s' % (path or '(未配置 db_name)')}
    table = (cfg.get('db_table') or '').strip()
    tcol = (cfg.get('db_time_col') or '').strip()
    if not table or not tcol:
        return {'ok': False, 'fetched': 0, 'valid': 0, 'added': 0, 'skipped': 0, 'error': '缺少表名称或时间列'}
    interval = int(float(cfg.get('sync_interval_min') or 10))
    wdays = int(days or cfg.get('window_days') or 0)
    now = datetime.now()
    since = now - (timedelta(days=wdays) if wdays > 0 else timedelta(minutes=interval * 2))
    try:
        src = sqlite3.connect(path)
        src.row_factory = sqlite3.Row
        rows = src.execute('SELECT * FROM %s WHERE %s>=? AND %s<=?' % (table, tcol, tcol),
                           (since.strftime('%Y-%m-%d %H:%M:%S'), now.strftime('%Y-%m-%d %H:%M:%S'))).fetchall()
        src.close()
    except Exception as e:
        return {'ok': False, 'fetched': 0, 'valid': 0, 'added': 0, 'skipped': 0, 'error': '查询外部 sqlite 失败：%s' % e}
    if limit and limit > 0:
        rows = rows[:limit]
    smap, stmap = _parse_map(cfg.get('station_map')), _parse_map(cfg.get('status_map'))
    valid = added = skipped = 0
    for r in rows:
        d = dict(r)
        low = {k.lower(): v for k, v in d.items()}
        raw_st = str(low.get('workstationid', low.get('station_code', low.get('workstation_id', ''))) or '')
        code = smap.get(raw_st, raw_st) or (cfg.get('db_station_code') or '')
        barcode = str(low.get('barcodeno', low.get('barcode', '')) or '')
        et = low.get('event_time') or d.get(tcol) or ''
        if isinstance(et, datetime):
            et = et.strftime('%Y-%m-%d %H:%M:%S')
        et = str(et)[:19]
        if not code or not et:
            continue
        if not conn.execute('SELECT 1 FROM stations WHERE code=?', (code,)).fetchone():
            continue
        valid += 1
        if conn.execute('SELECT 1 FROM prod_flow_raw WHERE station_code=? AND barcode=? AND event_time=?',
                        (code, barcode, et)).fetchone():
            skipped += 1
            continue
        if preview:
            added += 1
            continue
        raw_status = str(low.get('inputtype', low.get('status_code', '')) or '')
        status = stmap.get(raw_status, raw_status) or 'OK'
        conn.execute('''INSERT INTO prod_flow_raw(station_code,barcode,event_time,status,device_no,work_order,
                        work_order_start_id,product_code,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                     (code, barcode, et, status, '-', str(low.get('workorder', '') or ''),
                      str(low.get('workorderstartid', '') or '-'), str(low.get('itemno', low.get('product_code', '')) or ''),
                      '清洗同步', now.strftime('%Y-%m-%d %H:%M:%S')))
        added += 1
    if not preview:
        conn.commit()
    return {'ok': True, 'fetched': len(rows), 'valid': valid, 'added': added, 'skipped': skipped, 'preview': bool(preview)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--slot', default='')
    ap.add_argument('--limit', type=int, default=0)
    ap.add_argument('--days', type=int, default=0)
    ap.add_argument('--preview', action='store_true')
    a = ap.parse_args()
    result = {'ok': False, 'fetched': 0, 'valid': 0, 'added': 0, 'skipped': 0}
    try:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        row = conn.execute("SELECT value FROM sys_config WHERE key='clean_sources'").fetchone()
        data = json.loads(row['value'] if row else '{}') or {}
        slots = data.get('slots') or []
        slot = next((s for s in slots if s.get('id') == (a.slot or data.get('active'))), None)
        if slot is None and slots:
            slot = slots[0]
        if slot is None:
            result['error'] = '未配置数据源'
        else:
            result = sync(conn, slot, a.limit, a.days, a.preview)
        conn.close()
    except Exception as e:
        result['error'] = str(e)
    print('CLEAN_SYNC_RESULT_JSON: ' + json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    main()
