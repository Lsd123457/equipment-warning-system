# -*- coding: utf-8 -*-
"""业务服务层：配置、审计、通知桩、安灯流转、自动判定、看板与 OEE 取数。"""
import hashlib
import json
import random
import re
from datetime import datetime, date, timedelta

# ---------------------------------------------------------------- 常量映射
SLICE_STATUS = {'pending': '待归因', 'attributed': '已归因', 'improved': '已改善', 'closed': '已关闭'}
SLICE_STATUS_BADGE = {'pending': 'bg-danger', 'attributed': 'bg-warning text-dark',
                      'improved': 'bg-info text-dark', 'closed': 'bg-secondary'}
SOURCE_LABEL = {'auto': '自动识别', 'andon': '安灯触发', 'manual': '人工新增'}
ANDON_STATUS = {'calling': '呼叫中', 'accepted': '已接单', 'processing': '处理中',
                'recovered': '确认恢复', 'closed': '已闭环'}
ANDON_BADGE = {'calling': 'bg-danger', 'accepted': 'bg-warning text-dark', 'processing': 'bg-warning text-dark',
               'recovered': 'bg-info text-dark', 'closed': 'bg-success'}
PRIORITY_LABEL = {'normal': '普通', 'high': '较高', 'urgent': '紧急', 'low': '较低'}
BASE_LIMITS = {'accept_overdue': 10.0, 'handle_overdue': 30.0, 'close_overdue': 60.0}
PRIORITY_FACTORS = {'normal': 1.0, 'high': 0.75, 'urgent': 0.5, 'low': 1.0}


def now_str():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


def parse_dt(s):
    if not s:
        return None
    s = str(s).strip().replace('T', ' ')
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y/%m/%d %H:%M:%S', '%Y-%m-%d'):
        try:
            return datetime.strptime(s[:19] if fmt.endswith('%S') else s, fmt)
        except ValueError:
            continue
    return None


def fmt_dt(dt):
    return dt.strftime('%Y-%m-%d %H:%M:%S') if dt else ''


def fmt_min1(v):
    try:
        return '%.1f' % float(v)
    except Exception:
        return '0.0'


def fmt_min2(v):
    """详情页分钟：最多两位小数，至少保留一位（0.57 / 115.08 / 719.0）。"""
    try:
        s = ('%.2f' % float(v)).rstrip('0')
        if s.endswith('.'):
            s += '0'
        return s
    except Exception:
        return '0.0'


# ---------------------------------------------------------------- 配置
def cfg_get(conn, key, default=''):
    row = conn.execute('SELECT value FROM sys_config WHERE key=?', (key,)).fetchone()
    return row['value'] if row is not None else default


def cfg_set(conn, key, value):
    conn.execute('INSERT OR REPLACE INTO sys_config(key,value) VALUES(?,?)', (key, str(value)))


def cfg_float(conn, key, default):
    try:
        v = cfg_get(conn, key, '')
        return float(v) if str(v).strip() != '' else float(default)
    except Exception:
        return float(default)


def state_get(conn, key, default=''):
    row = conn.execute('SELECT value FROM app_state WHERE key=?', (key,)).fetchone()
    return row['value'] if row is not None else default


def state_set(conn, key, value):
    conn.execute('INSERT OR REPLACE INTO app_state(key,value) VALUES(?,?)', (key, str(value)))


def audit(conn, username, action, target='', detail='-', ip=''):
    conn.execute('INSERT INTO audit_logs(created_at,username,action,target,detail,ip) VALUES(?,?,?,?,?,?)',
                 (now_str(), username or '', action, target or '', detail or '-', ip or ''))


# ---------------------------------------------------------------- 权限
def role_permissions(conn, user_id):
    rows = conn.execute('''SELECT r.permissions FROM roles r JOIN user_roles ur ON ur.role_id=r.id
                           WHERE ur.user_id=?''', (user_id,)).fetchall()
    perms = set()
    for r in rows:
        for p in (r['permissions'] or '').split(','):
            if p.strip():
                perms.add(p.strip())
    if 'admin' in perms:
        perms.add('__admin__')
    return perms


# ---------------------------------------------------------------- 组织与升级链
def org_leader(conn, user):
    if user is None:
        return None
    oid = user['org_unit_id']
    if oid:
        org = conn.execute('SELECT * FROM org_units WHERE id=?', (oid,)).fetchone()
        if org and org['leader_user_id']:
            lu = conn.execute('SELECT * FROM users WHERE id=?', (org['leader_user_id'],)).fetchone()
            if lu:
                return lu
    if user['leader_id']:
        lu = conn.execute('SELECT * FROM users WHERE id=?', (user['leader_id'],)).fetchone()
        if lu:
            return lu
    return None


def priority_factor(conn, priority):
    f = PRIORITY_FACTORS.get(priority, 1.0)
    if priority == 'high':
        return cfg_float(conn, 'priority_factor_high', 0.75)
    if priority == 'urgent':
        return cfg_float(conn, 'priority_factor_urgent', 0.5)
    return f


def base_limits(conn):
    return {
        'accept_overdue': cfg_float(conn, 'overdue_accept', 10.0),
        'handle_overdue': cfg_float(conn, 'overdue_handle', 30.0),
        'close_overdue': cfg_float(conn, 'overdue_close', 60.0),
    }


def escalation_rows(conn, callee_id, priority):
    base = base_limits(conn)
    f = priority_factor(conn, priority)
    callee = conn.execute('SELECT * FROM users WHERE id=?', (callee_id,)).fetchone() if callee_id else None
    leader = org_leader(conn, callee) if callee else None
    acc = []
    if leader:
        acc.append(leader['real_name'])
    if callee and callee['real_name'] and callee['real_name'] not in acc:
        acc.append(callee['real_name'])
    handle = leader['real_name'] if leader else ''
    top = conn.execute('SELECT * FROM org_units WHERE parent_id IS NULL ORDER BY id LIMIT 1').fetchone()
    close = '管理员'
    if top and top['leader_user_id']:
        u = conn.execute('SELECT real_name FROM users WHERE id=?', (top['leader_user_id'],)).fetchone()
        if u and u['real_name']:
            close = u['real_name']
    return [
        ['响应（接单超时）', '%.1f' % (base['accept_overdue'] * f), '、'.join(acc)],
        ['处理升级', '%.1f' % (base['handle_overdue'] * f), handle or '-'],
        ['闭环升级', '%.1f' % (base['close_overdue'] * f), close],
    ]


def ticket_escalation(conn, ticket):
    """已落库的升级链优先（保证种子工单与原系统一致），否则按当前组织实时计算。"""
    raw = ticket['escalation'] if ticket is not None else ''
    if raw:
        try:
            rows = json.loads(raw)
            if rows:
                return rows
        except Exception:
            pass
    return escalation_rows(conn, ticket['callee_id'], ticket['priority'])


# ---------------------------------------------------------------- 通知桩
def render_tpl(tpl, ctx):
    out = tpl or ''
    for k, v in ctx.items():
        out = out.replace('{' + k + '}', str(v))
    return out


def tpl_get(conn, key, default=''):
    row = conn.execute('SELECT value FROM notify_templates WHERE key=?', (key,)).fetchone()
    return row['value'] if row is not None else default


def notify(conn, scene, receiver, content, andon_id=None, downtime_id=None, channel='wecom', result='成功'):
    """通知桩：只写本地通知日志，不发起任何真实外发。"""
    conn.execute('''INSERT INTO notify_logs(created_at,channel,scene,receiver,result,content,andon_id,downtime_id)
                    VALUES(?,?,?,?,?,?,?,?)''',
                 (now_str(), channel, scene, receiver or '', result, content or '', andon_id, downtime_id))


# ---------------------------------------------------------------- 停机切片
def next_slice_code(conn, station_id, station_code, source):
    h = hashlib.md5(('%s|%s|%s' % (station_code, source, now_str())).encode('utf-8') + str(random.random()).encode()).hexdigest()[:16]
    if source == 'andon':
        n = conn.execute("SELECT COUNT(*) FROM downtime_slices WHERE station_code=? AND source='andon'", (station_code,)).fetchone()[0]
        return 'S%d-%s-A%d' % (station_id, h, n + 1)
    return 'S%d-%s' % (station_id, h)


def calc_duration_min(start, end):
    a, b = parse_dt(start), parse_dt(end)
    if not a or not b:
        return 0.0
    return round(max(0.0, (b - a).total_seconds() / 60.0), 4)


# ---------------------------------------------------------------- 安灯流转
def make_ticket_no(conn, dt):
    while True:
        no = 'AND' + dt.strftime('%Y%m%d') + '%06d' % random.randint(100000, 999999)
        if not conn.execute('SELECT 1 FROM andon_tickets WHERE ticket_no=?', (no,)).fetchone():
            return no


def line_station(conn, line_code):
    line = conn.execute('SELECT * FROM prod_lines WHERE code=?', (line_code,)).fetchone()
    if not line:
        return None, None
    st = conn.execute('SELECT * FROM stations WHERE line_id=? ORDER BY id LIMIT 1', (line['id'],)).fetchone()
    return line, st


def create_andon(conn, data, current_user, ip=''):
    """发起安灯：写工单 + 生成关联停机切片 + 通知日志（本地）。返回工单 id。"""
    now = datetime.now()
    now_s = now.strftime('%Y-%m-%d %H:%M:%S')
    line_code = (data.get('line_code') or '').strip()
    device_code = (data.get('device_code') or '').strip()
    line, st = line_station(conn, line_code)
    if not line:
        raise ValueError('请选择有效的线体')
    device = conn.execute('SELECT * FROM devices WHERE code=?', (device_code,)).fetchone() if device_code else None
    callee_id = data.get('callee_id')
    callee = None
    if callee_id:
        callee = conn.execute('SELECT * FROM users WHERE id=?', (int(callee_id),)).fetchone()
    if callee is None and device and device['owner_user_id']:
        callee = conn.execute('SELECT * FROM users WHERE id=?', (device['owner_user_id'],)).fetchone()
    handler_name = (data.get('handler') or '').strip() or (callee['real_name'] if callee else '')
    caller_raw = (data.get('caller') or '').strip()
    if caller_raw:
        cu = conn.execute('SELECT * FROM users WHERE username=?', (caller_raw,)).fetchone()
        caller_display = cu['real_name'] if cu else caller_raw
    else:
        caller_display = current_user['real_name'] or current_user['username']
    caller_field = caller_raw or current_user['real_name'] or current_user['username']
    priority = data.get('priority') or 'normal'
    if priority not in PRIORITY_LABEL:
        priority = 'normal'
    call_type = (data.get('call_type') or '').strip()
    desc = (data.get('description') or '').strip()

    station_code = st['code'] if st else line_code
    station_id = st['id'] if st else 0
    version = st['version'] if st else ''
    slice_code = next_slice_code(conn, station_id, station_code, 'andon')
    cur = conn.execute('''INSERT INTO downtime_slices(slice_code,station_code,line_name,start_time,end_time,duration_min,
                          source,threshold_version,parent_id,flow_ids,initiator,handler,status,reason,loss_qty,
                          notified,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (slice_code, station_code, line['name'], now_s, now_s, 0.0, 'andon', version, None, '-',
                        caller_display, handler_name, 'pending', call_type, 0, 0, now_s, now_s))
    slice_id = cur.lastrowid

    ticket_no = make_ticket_no(conn, now)
    esc = json.dumps(escalation_rows(conn, callee['id'] if callee else None, priority), ensure_ascii=False)
    cur = conn.execute('''INSERT INTO andon_tickets(ticket_no,line_code,device_code,call_type,priority,caller,callee_id,
                          callee_name,handler_name,description,created_at,status,downtime_id,notify_group,escalation)
                          VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (ticket_no, line_code, device_code, call_type, priority, caller_field,
                        callee['id'] if callee else None, callee['real_name'] if callee else '', handler_name, desc,
                        now_s, 'calling', slice_id, (data.get('notify_group') or '').strip(), esc))
    ticket_id = cur.lastrowid
    conn.execute('UPDATE downtime_slices SET andon_id=? WHERE id=?', (ticket_id, slice_id))

    # 通知：呼叫对象 + 设备负责人（仅写本地日志）
    receivers = []
    if callee:
        receivers.append(callee['real_name'])
    if device and device['owner_user_id']:
        ow = conn.execute('SELECT * FROM users WHERE id=?', (device['owner_user_id'],)).fetchone()
        if ow and ow['real_name'] not in receivers:
            receivers.append(ow['real_name'])
    ctx = {'ticket_no': ticket_no, 'station': line_code, 'device': device_code or '-', 'call_type': call_type,
           'description': desc, 'caller': caller_display, 'callee': callee['real_name'] if callee else '',
           'handler': handler_name, 'priority_cn': PRIORITY_LABEL[priority], 'status_cn': '呼叫中',
           'created_at': now_s, 'minutes': '0', 'limit': '%.1f' % (base_limits(conn)['accept_overdue'] * priority_factor(conn, priority)),
           'link': '', 'pc_link': '', 'mention': ''}
    tpl = tpl_get(conn, 'wecom_tpl_new', '') or tpl_get(conn, 'tpl_new', '')
    content = render_tpl(tpl, ctx) if tpl else ('### 【安灯呼叫·%s】%s\n> 线体：%s　设备：%s\n> 异常原因：%s　发起：%s'
                                                   % (ctx['priority_cn'], ticket_no, line_code, device_code or '-', call_type, caller_display))
    for r in receivers:
        notify(conn, '安灯呼叫', r, content, andon_id=ticket_id, downtime_id=slice_id)
    if priorities_notify_group := (data.get('notify_group') or '').strip():
        for r in re.split(r'[,，;；\s]+', priorities_notify_group):
            if r and r not in receivers:
                notify(conn, '安灯呼叫', r, content, andon_id=ticket_id, downtime_id=slice_id)
    audit(conn, current_user['username'], '发起安灯', ticket_no, '线体 %s 设备 %s 类型 %s' % (line_code, device_code or '-', call_type), ip)
    return ticket_id


def andon_action(conn, ticket_id, action, current_user, ip='', note=''):
    """工单状态流转：accept / process / recover / close。"""
    t = conn.execute('SELECT * FROM andon_tickets WHERE id=?', (ticket_id,)).fetchone()
    if not t:
        raise ValueError('工单不存在')
    now = datetime.now()
    now_s = now.strftime('%Y-%m-%d %H:%M:%S')
    st = t['status']
    if st == 'closed':
        raise ValueError('工单已闭环，无可用操作')
    act_actions = {'accept': '接单', 'process': '开始处理', 'recover': '确认恢复', 'close': '闭环'}
    if action not in act_actions:
        raise ValueError('不支持的操作')
    if action == 'accept':
        if st != 'calling':
            raise ValueError('当前状态不可接单')
        conn.execute("UPDATE andon_tickets SET status='accepted', accepted_at=? WHERE id=?", (now_s, ticket_id))
    elif action == 'process':
        if st not in ('accepted',):
            raise ValueError('当前状态不可开始处理')
        conn.execute("UPDATE andon_tickets SET status='processing', processing_at=? WHERE id=?", (now_s, ticket_id))
    elif action == 'recover':
        if st not in ('processing', 'accepted'):
            raise ValueError('当前状态不可确认恢复')
        dur = calc_duration_min(t['created_at'], now_s)
        conn.execute("UPDATE andon_tickets SET status='recovered', recovered_at=? WHERE id=?", (now_s, ticket_id))
        if t['downtime_id']:
            conn.execute('''UPDATE downtime_slices SET end_time=?, duration_min=?, updated_at=?,
                            handler=COALESCE(NULLIF(handler,''), ?) WHERE id=?''',
                         (now_s, dur, now_s, t['handler_name'] or '', t['downtime_id']))
    elif action == 'close':
        if st not in ('recovered', 'processing'):
            raise ValueError('请先确认恢复后再闭环')
        conn.execute("UPDATE andon_tickets SET status='closed', closed_at=?, closer=? WHERE id=?",
                     (now_s, str(current_user['id']), ticket_id))
        if t['downtime_id']:
            conn.execute("UPDATE downtime_slices SET status='closed', updated_at=? WHERE id=? AND status!='closed'",
                         (now_s, t['downtime_id']))
    audit(conn, current_user['username'], '安灯' + act_actions[action], t['ticket_no'], note or '', ip)


def andon_steps(conn, t):
    steps = [('呼叫发起', t['created_at'], True)]
    for key, label in (('accepted_at', '已接单'), ('processing_at', '处理中'), ('recovered_at', '确认恢复'),
                       ('closed_at', '已闭环')):
        if t[key]:
            steps.append((label, t[key], True))
    return steps


# ---------------------------------------------------------------- 生产计划
def _tm(s):
    h, m = str(s).split(':')[:2]
    return int(h) * 60 + int(m)


def shift_template_periods(conn, code):
    row = conn.execute('SELECT * FROM shift_templates WHERE code=?', (code,)).fetchone()
    if not row:
        return []
    try:
        return json.loads(row['periods'] or '[]')
    except Exception:
        return []


def station_weekdays(conn, station_code, d):
    """返回某站点某日的班次模板 code 列表（7 天循环）与规则有效期判断。"""
    rows = conn.execute('SELECT * FROM shift_rules WHERE station_code=? ORDER BY effective_from DESC, id DESC',
                        (station_code,)).fetchall()
    rule = None
    for r in rows:
        if not r['effective_from'] or str(r['effective_from'])[:10] <= d.isoformat():
            rule = r
            break
    if rule is None and rows:
        rule = rows[0]
    if rule is None:
        # 未配置时按默认：周一至周五 DAY，周末 OFF
        return ['DAY'] if d.weekday() < 5 else ['OFF']
    return [x or 'OFF' for x in [rule['wd_%d' % d.weekday()]]]


def plan_intervals(conn, station_code, d0, d1):
    """返回 [d0, d1] 内站点的生产时段列表 [(start_dt, end_dt), ...]。"""
    intervals = []
    cur = d0.date() - timedelta(days=1)
    last = d1.date() + timedelta(days=1)
    enabled = state_get(conn, 'prod_plan_enabled', '1') != '0'
    if not enabled:
        return [(d0, d1)]
    while cur <= last:
        wd = station_weekdays(conn, station_code, cur)
        ex = conn.execute('SELECT * FROM shift_exceptions WHERE plan_date=? AND station_code=?', (cur.isoformat(), station_code)).fetchone()
        periods_src = []
        if ex:
            try:
                periods_src = json.loads(ex['periods'] or '[]')
            except Exception:
                periods_src = []
        else:
            for code in wd:
                if code == 'OFF':
                    continue
                periods_src.extend(shift_template_periods(conn, code))
        for p in periods_src:
            if not p or len(p) < 2:
                continue
            s = _tm(p[0]); e = _tm(p[1])
            cross = (len(p) > 2 and p[2]) or e <= s
            sdt = datetime.combine(cur, datetime.min.time()) + timedelta(minutes=s)
            edt = datetime.combine(cur, datetime.min.time()) + timedelta(minutes=e)
            if cross:
                edt += timedelta(days=1)
            intervals.append((sdt, edt))
        cur += timedelta(days=1)
    intervals.sort()
    merged = []
    for s, e in intervals:
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


def _clip(a_start, a_end, b_start, b_end):
    s = max(a_start, b_start); e = min(a_end, b_end)
    return (s, e) if s < e else None


# ---------------------------------------------------------------- 自动判定
def analyze_station(conn, station, time_from, time_to, triggered_by='system', ip=''):
    """对单站点 [time_from, time_to] 内流水做停机判定：间隔 > threshold_sec 视为停机，
    再按生产计划切分（生产时段保留待归因、非生产时段归为休息时长）。返回新增切片数。"""
    if not station or not station['auto_detect'] or not station['active']:
        return 0
    code = station['code']
    thr = int(station['threshold_sec'] or 300)
    tf, tt = parse_dt(time_from), parse_dt(time_to)
    if not tf or not tt or tt <= tf:
        return 0
    # 取区间前一条流水作为边界
    prev = conn.execute('''SELECT * FROM prod_flow_raw WHERE station_code=? AND event_time<?
                           ORDER BY event_time DESC LIMIT 1''', (code, fmt_dt(tf))).fetchone()
    flows = conn.execute('''SELECT * FROM prod_flow_raw WHERE station_code=? AND event_time>=? AND event_time<=?
                            ORDER BY event_time, id''', (code, fmt_dt(tf), fmt_dt(tt))).fetchall()
    seq = ([prev] if prev else []) + list(flows)
    added = 0
    line = conn.execute('SELECT * FROM prod_lines WHERE id=?', (station['line_id'],)).fetchone()
    line_name = line['name'] if line else ''
    for i in range(1, len(seq)):
        a, b = seq[i - 1], seq[i]
        ta, tb = parse_dt(a['event_time']), parse_dt(b['event_time'])
        if not ta or not tb:
            continue
        gap = (tb - ta).total_seconds()
        if gap <= thr:
            continue
        if not (tf <= ta < tt):  # 只处理开始时间落在范围内的停机
            continue
        # 去重：同站点同开始时间同来源的自动判定已存在
        dup = conn.execute("SELECT 1 FROM downtime_slices WHERE station_code=? AND start_time=? AND source='auto'",
                           (code, a['event_time'])).fetchone()
        if dup:
            continue
        gap_min = gap / 60.0
        parent_code = next_slice_code(conn, station['id'], code, 'auto')
        flow_ids = '%s,%s' % (b['id'], a['id'])
        # 生产计划切分
        prod = plan_intervals(conn, code, ta, tb)
        segments = []  # (start, end, is_prod)
        cursor = ta
        for s, e in prod:
            c = _clip(cursor, tb, s, e)
            if c:
                if c[0] > cursor:
                    segments.append((cursor, c[0], False))
                segments.append((c[0], c[1], True))
                cursor = c[1]
        if cursor < tb:
            segments.append((cursor, tb, False))
        if not segments:
            segments = [(ta, tb, True)]
        cur = conn.execute('''INSERT INTO downtime_slices(slice_code,station_code,line_name,start_time,end_time,duration_min,
                              source,threshold_version,parent_id,flow_ids,initiator,handler,status,reason,loss_qty,
                              remark,improvement,is_parent,notified,created_at,updated_at)
                              VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                           (parent_code, code, line_name, a['event_time'], b['event_time'], round(gap_min, 4), 'auto',
                            station['version'], None, flow_ids, triggered_by, '', 'pending', '', 0,
                            '自动判定（间隔 %d 秒 > 阈值 %d 秒）' % (int(gap), thr), '', 0, 0, now_str(), now_str()))
        parent_id = cur.lastrowid
        if len(segments) == 1 and segments[0][2]:
            added += 1
            continue
        conn.execute('UPDATE downtime_slices SET is_parent=1 WHERE id=?', (parent_id,))
        for (s, e, is_prod) in segments:
            dur = round((e - s).total_seconds() / 60.0, 4)
            sub_code = next_slice_code(conn, station['id'], code, 'auto')
            remark = '由原记录 %s 按生产计划重算切分' % parent_code
            cur2 = conn.execute('''INSERT INTO downtime_slices(slice_code,station_code,line_name,start_time,end_time,duration_min,
                                   source,threshold_version,parent_id,flow_ids,initiator,handler,status,category_id,reason,
                                   loss_qty,remark,improvement,notified,created_at,updated_at)
                                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                                (sub_code, code, line_name, fmt_dt(s), fmt_dt(e), dur, 'auto', station['version'],
                                 parent_id, flow_ids, triggered_by, '', 'closed' if not is_prod else 'pending',
                                 9 if not is_prod else None, '休息' if not is_prod else '', 0, remark,
                                 '休息' if not is_prod else '', 0, now_str(), now_str()))
            added += 1
            if not is_prod:
                # 仍向站点负责人发新停机通知（仅本地日志）
                owner = None
                if station['owner_user_id']:
                    owner = conn.execute('SELECT * FROM users WHERE id=?', (station['owner_user_id'],)).fetchone()
                if owner and cfg_get(conn, 'notify_downtime_wecom', '1') == '1':
                    notify(conn, 'downtime_new', owner['real_name'],
                           '### 🔧 新停机记录待归因\n> 记录号：%s\n> 站点：%s\n> 起止：%s → %s\n> 时长：%s 分钟'
                           % (sub_code, code, fmt_dt(s), fmt_dt(e), fmt_min1(dur)), downtime_id=cur2.lastrowid)
        conn.execute('UPDATE downtime_slices SET remark=? WHERE id=?', (remark, parent_id))
    if added:
        cfg_set(conn, 'last_auto_analyze_at', now_str())
    return added


def auto_analyze_flows(conn, stations, time_from, time_to, triggered_by='系统自动', ip=''):
    total = 0
    for st in stations:
        total += analyze_station(conn, st, time_from, time_to, triggered_by, ip)
    return total


# ---------------------------------------------------------------- 看板 / OEE 取数
def _to_dt(s):
    return parse_dt(s) or datetime.now()


def dashboard_data(conn):
    today = date.today()
    days = [(today - timedelta(days=6 - i)) for i in range(7)]
    day_keys = [d.isoformat() for d in days]
    rows = conn.execute('SELECT * FROM downtime_slices WHERE is_parent=0').fetchall()
    in_window = [r for r in rows if str(r['start_time'])[:10] in day_keys]
    trend = []
    for k in day_keys:
        trend.append(round(sum(float(r['duration_min'] or 0) for r in in_window if str(r['start_time'])[:10] == k), 1))
    cats = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}

    def cat_name(r):
        c = cats.get(r['category_id'])
        return c['name'] if c else '未分类'

    def big_class(r):
        c = cats.get(r['category_id'])
        return c['big_class'] if c else '未分类'

    # 大类占比（顺序：非计划、计划）
    big_sum = {}
    for r in in_window:
        bc = big_class(r)
        big_sum[bc] = big_sum.get(bc, 0.0) + float(r['duration_min'] or 0)
    pie = []
    for name in ('非计划停机', '计划停机'):
        if big_sum.get(name, 0) > 0:
            pie.append({'name': name, 'value': round(big_sum[name], 1)})
    # 帕累托
    pmap = {}
    for r in in_window:
        nm = cat_name(r)
        e = pmap.setdefault(nm, {'name': nm, 'value': 0.0, 'count': 0})
        e['value'] += float(r['duration_min'] or 0); e['count'] += 1
    pareto = sorted(pmap.values(), key=lambda x: -x['value'])[:10]
    for x in pareto:
        x['value'] = round(x['value'], 1)
    # 各站点
    bmap = {}
    for r in in_window:
        bmap[r['station_code']] = bmap.get(r['station_code'], 0.0) + float(r['duration_min'] or 0)
    bar = [{'name': k, 'value': round(v, 1)} for k, v in sorted(bmap.items(), key=lambda kv: -kv[1])]
    # 安灯原因（近30天）
    start30 = fmt_dt(datetime.combine(today - timedelta(days=29), datetime.min.time()))
    tks = conn.execute('SELECT * FROM andon_tickets WHERE created_at>=? ORDER BY created_at DESC', (start30,)).fetchall()
    amap = {}
    for t in tks:
        e = amap.setdefault(t['call_type'], {'name': t['call_type'], 'value': 0.0, 'count': 0})
        dur = calc_duration_min(t['created_at'], t['recovered_at']) if t['recovered_at'] else 0.0
        e['value'] += dur
        e['count'] += 1
    andon_reason = [{'name': k, 'value': round(v['value'], 1), 'count': v['count']} for k, v in amap.items()]
    # 时间轴：耗时最长的子切片站点
    subs = [r for r in in_window if r['parent_id'] is not None]
    timeline = []
    tl_station = ''
    if subs:
        smap = {}
        for r in subs:
            smap[r['station_code']] = smap.get(r['station_code'], 0.0) + float(r['duration_min'] or 0)
        tl_station = sorted(smap.items(), key=lambda kv: -kv[1])[0][0]
        for r in sorted([x for x in subs if x['station_code'] == tl_station], key=lambda x: x['start_time']):
            timeline.append({'name': '子切片 #%d' % r['id'], 'start': r['start_time'], 'end': r['end_time'],
                             'reason': r['reason'] or (cat_name(r) if r['category_id'] else ''), 'source': r['source']})
    return {'days': [d.strftime('%m-%d') for d in days], 'trend': trend, 'pie': pie, 'pareto': pareto,
            'bar': bar, 'andon_reason': andon_reason, 'timeline': timeline, 'timeline_station': tl_station}


PLAN_HOURS = 20.6
PERF = 87.1
QUAL = 99.6
OEE_NOTES = ('损失时间取安灯停机数据（真实）；计划产量/实际产量/良品数/节拍/性能效率/质量率为预留字段（示例值），'
             '待接入工单与质量数据后自动替换。')


def _oee_value(avail_pct):
    return round(avail_pct / 100.0 * PERF / 100.0 * QUAL / 100.0 * 100.0, 1)


def oee_data(conn, line_code=None):
    lines = conn.execute('SELECT * FROM prod_lines ORDER BY code').fetchall()
    line_list = [{'code': l['code'], 'name': l['name'], 'workshop': l['workshop']} for l in lines]
    line = None
    if line_code:
        line = conn.execute('SELECT * FROM prod_lines WHERE code=?', (line_code,)).fetchone()
    if line is None:
        line = conn.execute("SELECT * FROM prod_lines WHERE code='CS-A1'").fetchone() or (lines[0] if lines else None)
    if line is None:
        return {'error': '暂无产线数据'}
    today = date.today()
    today_s = today.isoformat()
    day_start = today_s + ' 00:00:00'
    day_end = today_s + ' 23:59:59'
    st_rows = conn.execute('SELECT code FROM stations WHERE line_id=?', (line['id'],)).fetchall()
    st_codes = [r['code'] for r in st_rows]
    downs = []
    if st_codes:
        q = "SELECT * FROM downtime_slices WHERE is_parent=0 AND source='andon' AND start_time>=? AND start_time<=? AND station_code IN (%s)" % ','.join('?' * len(st_codes))
        downs = conn.execute(q, [day_start, day_end] + st_codes).fetchall()
    raw_down = sum(float(r['duration_min'] or 0) for r in downs)
    plan_min = PLAN_HOURS * 60.0
    avail_pct = round(max(0.0, 1.0 - raw_down / plan_min) * 100.0, 1)
    down_min = round(raw_down, 1)
    oee_val = _oee_value(avail_pct)
    # 停机占比 / TOP3
    share_map = {}
    for r in downs:
        nm = r['reason'] or '未分类'
        e = share_map.setdefault(nm, {'name': nm, 'value': 0.0, 'count': 0})
        e['value'] += float(r['duration_min'] or 0); e['count'] += 1
    share = [{'name': v['name'], 'value': round(v['value'], 1)} for v in sorted(share_map.values(), key=lambda x: -x['value'])]
    top3 = []
    for v in sorted(share_map.values(), key=lambda x: -x['value'])[:3]:
        minutes = round(v['value'], 1)
        top3.append({'name': v['name'], 'minutes': minutes, 'count': v['count'],
                     'pct': round(minutes / down_min * 100.0, 1) if down_min else 0.0})
    # 设备状态
    dev_cnt = conn.execute('SELECT COUNT(*) AS n FROM devices WHERE line_id=? AND active=1', (line['id'],)).fetchone()['n']
    if not dev_cnt:
        dev_cnt = conn.execute('SELECT COUNT(*) AS n FROM devices WHERE active=1').fetchone()['n']
    device_status = {'running': dev_cnt, 'down': 0, 'idle': 0, 'offline': 0, 'total': dev_cnt, 'source': 'real',
                     'note': '待机/离线为预留字段，当前无设备实时状态数据源'}
    # 未闭环安灯
    tks = conn.execute("SELECT * FROM andon_tickets WHERE line_code=? AND status!='closed' ORDER BY created_at DESC", (line['code'],)).fetchall()
    alarms = [{'time': str(t['created_at'])[5:16], 'type': t['call_type'], 'desc': t['description'], 'status': t['status']} for t in tks]
    status_txt = '停机中' if alarms else '运行中'
    # 趋势（累计可用率：到每个时间点为止）
    trend = []
    points = [0, 4, 8, 12, 16, 20, 24]
    for h in points:
        label = '%02d:00' % h
        if h == 0:
            trend.append({'time': label, 'availability': 0.0, 'oee': 0.0, 'performance': PERF, 'quality': QUAL})
            continue
        cutoff = datetime.combine(today, datetime.min.time()) + timedelta(hours=h)
        dsum = 0.0
        for r in downs:
            st = _to_dt(r['start_time']); en = _to_dt(r['end_time'])
            clipped = _clip(st, en, datetime.combine(today, datetime.min.time()), cutoff)
            if clipped:
                dsum += (clipped[1] - clipped[0]).total_seconds() / 60.0
        a = round(max(0.0, 1.0 - dsum / (h * 60.0)) * 100.0, 1)
        trend.append({'time': label, 'availability': a, 'oee': _oee_value(a), 'performance': PERF, 'quality': QUAL})
    # 班次状态（6 段，每段 4 小时）
    shift_status = []
    for i in range(6):
        bs = datetime.combine(today, datetime.min.time()) + timedelta(hours=i * 4)
        be = bs + timedelta(hours=4)
        bd = 0.0
        for r in downs:
            clipped = _clip(_to_dt(r['start_time']), _to_dt(r['end_time']), bs, be)
            if clipped:
                bd += (clipped[1] - clipped[0]).total_seconds() / 60.0
        a = round(max(0.0, 1.0 - bd / 240.0) * 100.0, 1)
        shift_status.append({'period': '%s-%s' % (bs.strftime('%H:%M'), be.strftime('%H:%M') if i < 5 else '24:00'),
                             'plan_qty': 1500, 'actual_qty': '—', 'yield': '—', 'oee': _oee_value(a), 'source': 'mixed'})
    return {
        'line': {'code': line['code'], 'name': line['name'], 'workshop': line['workshop']},
        'lines': line_list,
        'oee': {'value': oee_val, 'target': 85.0, 'source': 'mixed', 'vs_yesterday': None},
        'availability': {'value': avail_pct, 'down_min': down_min, 'plan_hours': PLAN_HOURS, 'run_hours': PLAN_HOURS, 'source': 'real'},
        'performance': {'value': PERF, 'ideal_cycle': 3.5, 'actual_cycle': 4.0, 'source': 'reserved'},
        'quality': {'value': QUAL, 'total': 8560, 'good': 8530, 'source': 'reserved'},
        'output': {'plan_qty': 9000, 'actual_qty': 8560, 'good_qty': 8530, 'ng_qty': 30, 'yield': 99.6, 'source': 'reserved'},
        'downtime_total_min': down_min,
        'downtime_share': share,
        'downtime_top3': top3,
        'device_status': device_status,
        'status': status_txt,
        'alarms': alarms,
        'shift_status': shift_status,
        'trend': trend,
        'date': today_s,
        'generated_at': now_str(),
        'notes': OEE_NOTES,
        'downtime_source': 'real（安灯停机数据）',
    }
