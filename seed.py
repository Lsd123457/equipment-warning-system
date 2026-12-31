# -*- coding: utf-8 -*-
"""从 snapshot.json 初始化本地 SQLite（种子数据与线上只读快照一致）。"""
import json
import os
import sys
from datetime import datetime

from werkzeug.security import generate_password_hash

import db

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
SNAPSHOT = os.path.join(BASE_DIR, 'snapshot.json')

PRIORITY_MAP = {'普通': 'normal', '较高': 'high', '紧急': 'urgent', '较低': 'low'}
SOURCE_MAP = {'安灯触发': 'andon', '自动识别': 'auto', '人工新增': 'manual'}
STATUS_MAP = {'待归因': 'pending', '已归因': 'attributed', '已改善': 'improved', '已关闭': 'closed'}
STEP_MAP = {
    '呼叫发起': 'created', '已接单': 'accepted', '处理中': 'processing',
    '确认恢复': 'recovered', '已闭环': 'closed',
}
# 线上库 downtime_slices.duration_min 保留浮点原值（快照里已四舍五入到 2 位）；
# 移动端卡片直接展示该原值，这里按原始页面回填，保证逐位一致。
SLICE_RAW_DURATION = {
    5: 0.5733333333333334, 6: 0.7878333333333334, 8: 202.40433333333334,
    9: 719.0, 10: 3.5564999999999998, 11: 554.8601666666667, 12: 719.0, 13: 115.08,
}


def _int(v):
    try:
        if v is None or str(v).strip() == '':
            return None
        return int(str(v).strip())
    except Exception:
        return None


def _float(v, default=None):
    try:
        if v is None or str(v).strip() == '':
            return default
        return float(v)
    except Exception:
        return default


def seed(db_path=None):
    path = db_path or db.DB_PATH
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        os.remove(path)
    for suffix in ('-wal', '-shm'):
        if os.path.exists(path + suffix):
            os.remove(path + suffix)
    snap = json.load(open(SNAPSHOT, encoding='utf-8'))
    conn = db.connect(path)
    db.init_schema(conn)
    c = conn.cursor()
    now = datetime.now().strftime('%Y-%m-%d %H:%M:%S')

    # 角色
    for r in snap['roles']:
        c.execute('INSERT INTO roles(id,name,description,permissions) VALUES(?,?,?,?)',
                  (r['id'], r['name'], r.get('description', ''), r.get('permissions', '')))

    # 用户
    for u in snap['users']:
        pwd = 'admin' if u['username'] == 'admin' else '123456'
        c.execute('''INSERT INTO users(id,username,password_hash,real_name,dept,phone,email,wecom_account,
                     org_unit_id,leader_id,active,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (u['id'], u['username'], generate_password_hash(pwd), u.get('real_name', ''),
                   u.get('dept', ''), u.get('phone', ''), u.get('email', ''), u.get('wecom_account', ''),
                   _int(u.get('org_unit_id')), _int(u.get('leader_id')), 1 if u.get('active', True) else 0, now))
        for rid in (u.get('role_ids') or []):
            c.execute('INSERT OR IGNORE INTO user_roles(user_id,role_id) VALUES(?,?)', (u['id'], rid))

    # 组织
    for o in snap['orgs']:
        c.execute('INSERT INTO org_units(id,name,code,parent_id,leader_user_id,sort_order,active) VALUES(?,?,?,?,?,?,?)',
                  (o['id'], o['name'], o.get('code', ''), _int(o.get('parent_id')),
                   _int(o.get('leader_user_id')), o.get('sort_order', 0) or 0, 1 if o.get('active', True) else 0))

    # 产线
    for l in snap['lines']:
        c.execute('INSERT INTO prod_lines(id,code,name,workshop,owner_user_id,owner) VALUES(?,?,?,?,?,?)',
                  (l['id'], l['code'], l['name'], l.get('workshop', ''), _int(l.get('owner_user_id')), l.get('owner', '')))

    # 站点
    for s in snap['stations']:
        c.execute('''INSERT INTO stations(id,code,name,line_id,owner_user_id,owner,threshold_sec,min_downtime_sec,
                     version,auto_detect,active,note) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (s['id'], s['code'], s['name'], _int(s.get('line_id')), _int(s.get('owner_user_id')),
                   s.get('owner', ''), int(s.get('threshold_sec') or 300), int(s.get('min_downtime_sec') or 3600),
                   s.get('version', 'v1'), 1 if s.get('auto_detect') else 0, 1 if s.get('active', True) else 0, ''))

    # 站点阈值变更历史（与快照站点编辑页展示的历史一致：CS-M1 v2 → v3）
    c.execute('''INSERT INTO station_history(station_id,version,threshold_sec,min_downtime_sec,note,username,created_at)
                 VALUES(?,?,?,?,?,?,?)''', (6, 'v2', 300, 1800, '', 'admin', '2026-12-16 15:07:00'))
    c.execute('''INSERT INTO station_history(station_id,version,threshold_sec,min_downtime_sec,note,username,created_at)
                 VALUES(?,?,?,?,?,?,?)''', (6, 'v3', 300, 3600, '', 'mgr01', '2026-12-17 16:23:00'))

    # 设备
    for d in snap['devices']:
        c.execute('INSERT INTO devices(id,code,name,line_id,station_code,owner_user_id,active) VALUES(?,?,?,?,?,?,?)',
                  (d['id'], d['code'], d['name'], _int(d.get('line_id')), d.get('station_code', ''),
                   _int(d.get('owner_user_id')), 1 if d.get('active', True) else 0))

    # 呼叫类型 / 停机分类
    for t in snap['call_types']:
        c.execute('INSERT INTO call_types(id,name,sort_order,active) VALUES(?,?,?,?)',
                  (t['id'], t['name'], t.get('sort_order', 0), 1 if t.get('active', True) else 0))
    for k in snap['categories']:
        c.execute('INSERT INTO downtime_categories(id,big_class,name,sort_order) VALUES(?,?,?,?)',
                  (k['id'], k['big_class'], k['name'], k.get('sort_order', 0)))

    # 原始流水
    for f in snap['flows']:
        c.execute('''INSERT INTO prod_flow_raw(id,station_code,barcode,event_time,status,device_no,work_order,
                     work_order_start_id,product_code,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                  (f['id'], f['station_code'], f.get('barcode', ''), f['event_time'], f.get('status', ''),
                   f.get('device_no', ''), f.get('work_order', ''), str(f.get('work_order_start_id', '')),
                   f.get('product_code', ''), f.get('source', ''), now))

    # 安灯工单（含事件）
    andon_by_ticket = {}
    for a in snap['andons']:
        pr = PRIORITY_MAP.get(a.get('priority_cn', '普通'), 'normal')
        callee_id = None
        for u in snap['users']:
            if u.get('real_name') == a.get('callee_name'):
                callee_id = u['id']
                break
        status = 'closed' if a.get('status_cn') == '已闭环' else 'calling'
        c.execute('''INSERT INTO andon_tickets(id,ticket_no,line_code,device_code,call_type,priority,caller,callee_id,
                     callee_name,handler_name,closer,description,created_at,recovered_at,status,downtime_id,
                     notify_group,escalation) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (a['id'], a['ticket_no'], a.get('line_code', ''), a.get('device_code', ''), a.get('call_type', ''),
                   pr, a.get('caller', ''), callee_id, a.get('callee_name', ''), a.get('handler_name', ''),
                   a.get('closer', ''), a.get('description', ''), a.get('created_at'), a.get('recovered_at'),
                   status, _int(a.get('downtime_id')), '',
                   json.dumps(a.get('escalation') or [], ensure_ascii=False)))
        andon_by_ticket[a['ticket_no']] = a['id']
        for label, tm in (a.get('steps') or []):
            ev = STEP_MAP.get(label, label)
            full = tm if len(tm) > 5 and tm[:2] == '20' else ('2026-' + tm if len(tm) > 8 else tm)
            if ev == 'accepted':
                c.execute('UPDATE andon_tickets SET accepted_at=? WHERE id=?', (full, a['id']))
            elif ev == 'processing':
                c.execute('UPDATE andon_tickets SET processing_at=? WHERE id=?', (full, a['id']))
            elif ev == 'closed':
                c.execute('UPDATE andon_tickets SET closed_at=? WHERE id=?', (full, a['id']))

    # 停机切片
    for d in snap['downtimes']:
        src = SOURCE_MAP.get(d.get('source_cn', ''), 'auto')
        st = STATUS_MAP.get(d.get('status_cn', '待归因'), 'pending')
        andon_id = None
        for a in snap['andons']:
            if a.get('downtime_id') == d['id']:
                andon_id = a['id']
        c.execute('''INSERT INTO downtime_slices(id,slice_code,station_code,line_name,start_time,end_time,duration_min,
                     source,threshold_version,parent_id,flow_ids,initiator,handler,status,category_id,reason,loss_qty,
                     responsible_team,remark,improvement,product_code,andon_id,notified,created_at,updated_at)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                  (d['id'], d['slice_code'], d['station_code'], d.get('line_name', ''), d['start_time'], d['end_time'],
                   SLICE_RAW_DURATION.get(d['id'], _float(d.get('duration_min'), 0.0)), src, d.get('threshold_version', '') or '', _int(d.get('parent_id')),
                   d.get('flow_ids', '-') or '-', d.get('initiator', '') or '', d.get('handler', '') or '', st,
                   _int(d.get('category_id')), d.get('reason', '') or '', _float(d.get('loss_qty'), 0.0) or 0.0,
                   '', d.get('remark', '') or '', d.get('improvement', '') or '', '', andon_id, 0, now, now))

    # 系统配置 / 通知模板
    for k, v in snap['config'].items():
        c.execute('INSERT OR REPLACE INTO sys_config(key,value) VALUES(?,?)', (k, str(v)))
    c.execute('INSERT OR REPLACE INTO app_state(key,value) VALUES(?,?)',
              ('prod_plan_enabled', '1' if snap.get('prod_plan_enabled', True) else '0'))
    for k, v in snap['notify_templates'].items():
        c.execute('INSERT OR REPLACE INTO notify_templates(key,value) VALUES(?,?)', (k, str(v)))

    # 班次模板 / 规则 / 例外
    for t in snap['shift_templates']:
        c.execute('INSERT INTO shift_templates(code,name,periods,color,active) VALUES(?,?,?,?,?)',
                  (t['code'], t.get('name', ''), json.dumps(t.get('periods') or [], ensure_ascii=False),
                   t.get('color', '#dbeafe'), 1 if t.get('active', True) else 0))
    for r in snap['shift_rules']:
        wd = (r.get('weekdays') or []) + ['OFF'] * 7
        c.execute('''INSERT INTO shift_rules(id,station_code,effective_from,wd_0,wd_1,wd_2,wd_3,wd_4,wd_5,wd_6,note)
                     VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                  (r.get('id'), r['station_code'], r.get('effective_from', ''), wd[0], wd[1], wd[2], wd[3], wd[4],
                   wd[5], wd[6], r.get('note', '') or ''))
    for e in snap.get('shift_exceptions') or []:
        c.execute('INSERT INTO shift_exceptions(plan_date,station_code,shift_code,periods,note) VALUES(?,?,?,?,?)',
                  (e.get('plan_date', ''), e.get('station_code', ''), e.get('shift_code', ''),
                   json.dumps(e.get('periods') or [], ensure_ascii=False), e.get('note', '') or ''))

    # 通知日志
    ticket_nos = list(andon_by_ticket.keys())
    for n in snap['notify_logs']:
        content = n.get('content', '') or ''
        aid = None
        for tn in ticket_nos:
            if tn in content:
                aid = andon_by_ticket[tn]
                break
        c.execute('''INSERT INTO notify_logs(created_at,channel,scene,receiver,result,content,andon_id,downtime_id)
                     VALUES(?,?,?,?,?,?,?,?)''',
                  ('2026-' + n['time'] + ':00' if len(n['time']) <= 11 else n['time'], n.get('channel', 'wecom'),
                   n.get('scene', ''), n.get('receiver', ''), n.get('result', '成功'), content, aid, None))

    # 清洗执行记录（倒序抓取，入库后按 id 升序时间顺序）
    for lg in reversed(snap['clean_logs']):
        c.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                  ('2026-' + lg['time'], lg.get('operator', ''), lg.get('message', '')))

    # 审计日志
    for lg in reversed(snap['audit_logs']):
        c.execute('INSERT INTO audit_logs(created_at,username,action,target,detail,ip) VALUES(?,?,?,?,?,?)',
                  (lg.get('created_at', ''), lg.get('username', ''), lg.get('action', ''),
                   lg.get('target', '') or '', lg.get('detail', '-') or '-', lg.get('ip', '') or ''))

    # 大屏静态示例数据
    c.execute('INSERT OR REPLACE INTO app_state(key,value) VALUES(?,?)',
              ('screen_data', json.dumps(snap['screen_data'], ensure_ascii=False)))

    conn.commit()
    conn.close()
    return path


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8')
    p = seed()
    conn = db.connect(p)
    print('seeded:', p)
    for t in ['users', 'roles', 'org_units', 'prod_lines', 'stations', 'devices', 'call_types',
              'downtime_categories', 'prod_flow_raw', 'downtime_slices', 'andon_tickets', 'notify_logs',
              'sys_config', 'notify_templates', 'clean_logs', 'audit_logs', 'shift_templates', 'shift_rules']:
        print(t, conn.execute('SELECT COUNT(*) FROM ' + t).fetchone()[0])
    conn.close()
