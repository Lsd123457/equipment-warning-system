# -*- coding: utf-8 -*-
"""安灯工单（PC + 移动端 H5）视图：发灯、流转、H5 直达。"""
import hashlib
import json
import os
import time
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import (g, request, redirect, render_template, session, current_app)

import core
from web import (perm_required, has_perm, paginate, url_with, client_ip, flash_ok, flash_err,
                 forbidden)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
GO_SECRET = 'hrms-local-go-link-secret'
SCENE_DISPLAY = {'安灯呼叫': 'new', 'new': 'new'}
SCENE_CN = {'new': '安灯呼叫', 'accept_overdue': '接单超时', 'handle_overdue': '处理超时·升级主管',
            'close_overdue': '闭环超时·升级经理'}
PRIORITY_FACTOR_TEXT = {'normal': 1.0, 'high': 0.75, 'urgent': 0.5, 'low': 1.0}


def page_window(page, pages):
    if pages <= 9:
        return list(range(1, pages + 1))
    items = [1]
    lo, hi = max(2, page - 2), min(pages - 1, page + 2)
    if lo > 2:
        items.append('…')
    items.extend(range(lo, hi + 1))
    if hi < pages - 1:
        items.append('…')
    items.append(pages)
    return items


def ticket_minutes(t, now=None):
    """工单持续分钟：发起 → 确认恢复（未恢复则算到闭环时间或当前时间）。"""
    a = core.parse_dt(t['created_at'])
    if not a:
        return 0.0
    end_s = t['recovered_at'] or t['closed_at']
    b = core.parse_dt(end_s) if end_s else (now or datetime.now())
    if not b:
        b = now or datetime.now()
    return max(0.0, (b - a).total_seconds() / 60.0)


def ticket_duration_min(t):
    return round(ticket_minutes(t), 4)


def go_sign(ticket_no, uid, ts):
    raw = '%s|%s|%s|%s' % (ticket_no, uid, ts, GO_SECRET)
    return hashlib.md5(raw.encode('utf-8')).hexdigest()[:20]


def build_go_link(conn, ticket_no, uid):
    base = (core.cfg_get(conn, 'base_url', '') or request.host_url.rstrip('/')).rstrip('/')
    try:
        ttl_h = float(core.cfg_get(conn, 'wecom_link_ttl_hours', '72') or 72)
    except Exception:
        ttl_h = 72.0
    ts = int(time.time() + ttl_h * 3600)
    q_uid = quote(uid or '', safe='')
    return '%s/m/go/%s?uid=%s&ts=%d&sig=%s' % (base, quote(ticket_no, safe=''), q_uid, ts, go_sign(ticket_no, uid, ts))


def _date_window(default_days=7):
    today = date.today()
    all_flag = request.args.get('all', '')
    start = (request.args.get('start_date') or '').strip()
    end = (request.args.get('end_date') or '').strip()
    if all_flag == '1':
        return '', '', '1', '全部时间', today
    if not start and not end:
        start = (today - timedelta(days=default_days - 1)).isoformat()
        end = today.isoformat()
    label = ''
    if start and end:
        label = '%s ~ %s' % (start, end)
    elif start:
        label = '%s 起' % start
    elif end:
        label = '截至 %s' % end
    return start, end, '', label, today


def _range_links(path, today, days30=True):
    d0 = today.isoformat()
    d6 = (today - timedelta(days=6)).isoformat()
    d29 = (today - timedelta(days=29)).isoformat()
    out = {'today': '%s?start_date=%s&end_date=%s' % (path, d0, d0),
           'd7': '%s?start_date=%s&end_date=%s' % (path, d6, d0)}
    if days30:
        out['d30'] = '%s?start_date=%s&end_date=%s' % (path, d29, d0)
    out['all'] = '%s?all=1' % path
    return out


def _andon_counts(conn, start, end):
    """按时间范围统计各状态工单数。"""
    where = ['1=1']
    args = []
    if start:
        where.append('created_at>=?'); args.append(start + ' 00:00:00')
    if end:
        where.append('created_at<=?'); args.append(end + ' 23:59:59')
    w = ' AND '.join(where)
    total = conn.execute('SELECT COUNT(*) AS n FROM andon_tickets WHERE ' + w, args).fetchone()['n']
    counts = {}
    for r in conn.execute('SELECT status, COUNT(*) AS n FROM andon_tickets WHERE ' + w + ' GROUP BY status', args):
        counts[r['status']] = r['n']
    counts['all'] = total
    counts['open'] = total - counts.get('closed', 0)
    return counts


def _andon_reason_stats(conn):
    """近 30 天安灯异常原因统计（按呼叫类型）。"""
    today = date.today()
    start = (today - timedelta(days=29)).isoformat() + ' 00:00:00'
    rows = conn.execute('SELECT * FROM andon_tickets WHERE created_at>=? ORDER BY created_at', (start,)).fetchall()
    stat = {}
    order = []
    for t in rows:
        ct = t['call_type'] or ''
        if ct not in stat:
            stat[ct] = {'name': ct, 'count': 0, 'total': 0.0, 'open': 0}
            order.append(ct)
        e = stat[ct]
        e['count'] += 1
        e['total'] += ticket_minutes(t, datetime.now()) if t['status'] != 'closed' else ticket_minutes(t)
        if t['status'] != 'closed':
            e['open'] += 1
    out = []
    for ct in order:
        e = stat[ct]
        out.append({'name': ct, 'count': e['count'], 'total': '%.1f' % e['total'],
                    'avg': '%.1f' % (e['total'] / e['count'] if e['count'] else 0), 'open': e['open']})
    return out


def _slice_editable(d, is_admin):
    return (d['status'] != 'closed') or is_admin


def _save_slice(conn, d, form, user, is_admin, ip):
    """保存停机归因（PC 与移动端共用）。返回 (ok, msg)。"""
    if not (is_admin or has_perm('downtime:edit')):
        return False, '403'
    if not _slice_editable(d, is_admin):
        return False, '该停机记录已关闭，除管理员外不可修改'
    category_id = form.get('category_id') or None
    try:
        category_id = int(category_id) if category_id else None
    except Exception:
        category_id = None
    reason = (form.get('reason') or '').strip()
    try:
        loss_qty_v = float(form.get('loss_qty') or 0)
    except Exception:
        loss_qty_v = 0.0
    team = (form.get('responsible_team') or '').strip()
    remark = (form.get('remark') or '').strip()
    improvement = (form.get('improvement') or '').strip()
    status = d['status']
    if is_admin and form.get('status') in core.SLICE_STATUS:
        status = form.get('status')
    elif d['status'] == 'pending' and (category_id or reason or remark):
        status = 'attributed'
    conn.execute('''UPDATE downtime_slices SET category_id=?, reason=?, loss_qty=?, responsible_team=?,
                    remark=?, improvement=?, status=?, updated_at=? WHERE id=?''',
                 (category_id, reason, loss_qty_v, team, remark, improvement, status, core.now_str(), d['id']))
    core.audit(conn, user['username'], '保存停机归因', d['slice_code'],
               '状态 %s' % core.SLICE_STATUS.get(status, status), ip)
    return True, '归因信息已保存'


def _device_meta(conn):
    lines = {l['id']: l['code'] for l in conn.execute('SELECT * FROM prod_lines').fetchall()}
    users = {u['id']: u for u in conn.execute('SELECT * FROM users').fetchall()}
    meta = []
    for dv in conn.execute('SELECT * FROM devices WHERE active=1 ORDER BY code').fetchall():
        ow = users.get(dv['owner_user_id'])
        meta.append({'code': dv['code'], 'line': lines.get(dv['line_id'], ''), 'name': dv['name'],
                     'owner_id': dv['owner_user_id'], 'owner_name': ow['real_name'] if ow else '',
                     'owner_wecom': (ow['wecom_account'] if ow else '') or ''})
    return meta


def _form_ctx(conn):
    lines = conn.execute('SELECT * FROM prod_lines ORDER BY code').fetchall()
    devices = conn.execute('SELECT * FROM devices WHERE active=1 ORDER BY code').fetchall()
    users = conn.execute('SELECT * FROM users ORDER BY username').fetchall()
    umap = {u['id']: u for u in users}
    call_types = conn.execute('SELECT * FROM call_types WHERE active=1 ORDER BY sort_order, id').fetchall()
    base = core.base_limits(conn)
    factors = {'normal': 1.0, 'low': 1.0, 'high': core.priority_factor(conn, 'high'),
               'urgent': core.priority_factor(conn, 'urgent')}
    return {'lines': lines, 'devices': devices, 'users': users, 'umap': umap, 'call_types': call_types,
            'device_meta': _device_meta(conn), 'base': base, 'factors': factors,
            'device_meta_json': json.dumps(_device_meta(conn), ensure_ascii=False)}


def register(app):

    # ============================================================ PC 安灯工单列表
    @app.route('/andon')
    def andon_list():
        if not g.get('user'):
            return redirect('/login?next=' + request.full_path)
        if not (has_perm('dashboard') or has_perm('andon:handle')):
            return forbidden()
        conn = g.db
        start, end, all_flag, label, today = _date_window(7)
        status = request.args.get('status', '')
        overdue = request.args.get('overdue', '')
        where = ['1=1']
        args = []
        if start:
            where.append('created_at>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('created_at<=?'); args.append(end + ' 23:59:59')
        if status == 'open':
            where.append("status!='closed'")
        elif status:
            where.append('status=?'); args.append(status)
        if overdue == '1' and not status:
            where.append("status!='closed'")
        wsql = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) AS n FROM andon_tickets WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM andon_tickets WHERE ' + wsql + ' ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        counts = _andon_counts(conn, start, end)
        tickets = []
        now = datetime.now()
        for t in rows:
            d = dict(t)
            d['duration_min'] = ticket_duration_min(t) if t['status'] == 'recovered' or t['recovered_at'] else (
                round(ticket_minutes(t, now), 4) if t['status'] != 'closed' else ticket_duration_min(t))
            tickets.append(d)
        open_cnt = counts.get('open', 0)
        return render_template('andon.html', tickets=tickets, total=total, page=page, pages=pages,
                               per_page=per_page, page_items=page_window(page, pages), status=status,
                               overdue=overdue, all_flag=all_flag, label=label, start=start, end=end,
                               counts=counts, open_cnt=open_cnt, stats=_andon_reason_stats(conn),
                               range_links=_range_links('/andon', today), url=url_with, unit='单')

    # ============================================================ PC 发起安灯
    @app.route('/andon/new', methods=['GET', 'POST'])
    def andon_new():
        if not g.get('user'):
            return redirect('/login?next=' + request.full_path)
        if not has_perm('andon:handle'):
            return forbidden()
        conn = g.db
        if request.method == 'POST':
            try:
                tid = core.create_andon(conn, request.form, g.user, client_ip())
            except ValueError as e:
                conn.rollback()
                flash_err(str(e))
                return redirect('/andon/new')
            conn.commit()
            flash_ok('安灯呼叫已发起，已生成停机时段记录')
            return redirect('/andon/%d' % tid)
        ctx = _form_ctx(conn)
        return render_template('andon_new.html', **ctx)

    # ============================================================ PC 安灯详情与流转
    @app.route('/andon/<int:tid>', methods=['GET', 'POST'])
    def andon_detail(tid):
        if not g.get('user'):
            return redirect('/login?next=' + request.full_path)
        if not (has_perm('dashboard') or has_perm('andon:handle')):
            return forbidden()
        conn = g.db
        t = conn.execute('SELECT * FROM andon_tickets WHERE id=?', (tid,)).fetchone()
        if t is None:
            return '<h3 style=\'font-family:sans-serif\'>404 工单不存在</h3>', 404
        if request.method == 'POST':
            if not has_perm('andon:handle'):
                return forbidden()
            action = request.form.get('action', '')
            try:
                core.andon_action(conn, tid, action, g.user, client_ip(), (request.form.get('note') or '').strip())
                conn.commit()
                flash_ok('操作成功')
            except ValueError as e:
                conn.rollback()
                flash_err(str(e))
            return redirect('/andon/%d' % tid)
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (t['downtime_id'],)).fetchone() if t['downtime_id'] else None
        is_admin = has_perm('admin')
        slice_editable = bool(d) and _slice_editable(d, is_admin)
        d_dur = ticket_duration_min(t) if t['recovered_at'] else (round(ticket_minutes(t), 4) if t['status'] != 'closed' else ticket_duration_min(t))
        esc = core.ticket_escalation(conn, t)
        logs = conn.execute('SELECT * FROM notify_logs WHERE andon_id=? ORDER BY created_at DESC, id DESC', (tid,)).fetchall()
        logs_v = [{'time': (l['created_at'] or '')[5:16], 'channel': l['channel'],
                   'scene': SCENE_DISPLAY.get(l['scene'], l['scene']), 'receiver': l['receiver'],
                   'result': l['result']} for l in logs]
        factor = core.priority_factor(conn, t['priority'])
        reduce_pct = int(round((1.0 - factor) * 100))
        can_act = t['status'] != 'closed'
        return render_template('andon_detail.html', t=t, d=d, d_dur=d_dur, esc=esc, logs=logs_v,
                               factor=factor, reduce_pct=reduce_pct, slice_editable=slice_editable,
                               can_act=can_act, is_admin=is_admin,
                               prio_cn=core.PRIORITY_LABEL.get(t['priority'], t['priority']),
                               scene_cn=SCENE_CN)

    # ============================================================ 移动端
    def _m_guard(perm_any):
        if not g.get('user'):
            return redirect('/login?next=' + request.full_path)
        if not any(has_perm(p) for p in perm_any):
            return forbidden()
        return None

    @app.route('/m/')
    def m_home():
        r = _m_guard(('dashboard',))
        if r:
            return r
        conn = g.db
        today = date.today().isoformat()
        day_rows = conn.execute('''SELECT * FROM downtime_slices WHERE is_parent=0 AND start_time>=? AND start_time<=?''',
                                (today + ' 00:00:00', today + ' 23:59:59')).fetchall()
        today_cnt = len(day_rows)
        today_min = '%.1f' % sum(float(r0['duration_min'] or 0) for r0 in day_rows)
        open_tickets = conn.execute("SELECT * FROM andon_tickets WHERE status!='closed' ORDER BY created_at DESC").fetchall()
        devices = conn.execute('''SELECT d.*, l.name AS line_name, u.real_name AS owner_name FROM devices d
                                  LEFT JOIN prod_lines l ON l.id=d.line_id LEFT JOIN users u ON u.id=d.owner_user_id
                                  WHERE d.active=1 ORDER BY d.code''').fetchall()
        return render_template('m_home.html', m_title='移动看板', m_heading='安灯看板', m_active='home', today=today,
                               today_cnt=today_cnt, today_min=today_min, open_tickets=open_tickets,
                               devices=devices, online_cnt=len(open_tickets))

    @app.route('/m/andon')
    def m_andon():
        r = _m_guard(('dashboard', 'andon:handle'))
        if r:
            return r
        conn = g.db
        start, end, all_flag, label, today = _date_window(7)
        status = request.args.get('status', '')
        overdue = request.args.get('overdue', '')
        counts = _andon_counts(conn, start, end)
        where = ['1=1']
        args = []
        if start:
            where.append('created_at>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('created_at<=?'); args.append(end + ' 23:59:59')
        if status == 'open':
            where.append("status!='closed'")
        elif status:
            where.append('status=?'); args.append(status)
        if overdue == '1' and not status:
            where.append("status!='closed'")
        wsql = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) AS n FROM andon_tickets WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM andon_tickets WHERE ' + wsql + ' ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        now = datetime.now()
        tickets = []
        for t in rows:
            item = dict(t)
            item['dur'] = '%.1f' % (ticket_duration_min(t) if (t['recovered_at'] or t['status'] == 'closed') else ticket_minutes(t, now))
            tickets.append(item)
        return render_template('m_andon.html', m_title='安灯列表', m_heading='安灯工单', m_active='andon', tickets=tickets,
                               total=total, page=page, pages=pages, per_page=per_page, counts=counts,
                               page_items=page_window(page, pages),
                               status=status, overdue=overdue, start=start, end=end, all_flag=all_flag,
                               label=label, range_links=_range_links('/m/andon', today, days30=True),
                               url=url_with)

    @app.route('/m/andon/new', methods=['GET', 'POST'])
    def m_andon_new():
        r = _m_guard(('andon:handle',))
        if r:
            return r
        conn = g.db
        if request.method == 'POST':
            try:
                tid = core.create_andon(conn, request.form, g.user, client_ip())
            except ValueError as e:
                conn.rollback()
                flash_err(str(e))
                return redirect('/m/andon/new')
            conn.commit()
            flash_ok('安灯呼叫已发起，已生成停机时段记录')
            return redirect('/m/andon/%d' % tid)
        ctx = _form_ctx(conn)
        return render_template('m_andon_new.html', m_title='发起安灯', m_heading='发起安灯呼叫', m_active='new', **ctx)

    @app.route('/m/andon/<int:tid>', methods=['GET', 'POST'])
    def m_andon_detail(tid):
        r = _m_guard(('dashboard', 'andon:handle'))
        if r:
            return r
        conn = g.db
        t = conn.execute('SELECT * FROM andon_tickets WHERE id=?', (tid,)).fetchone()
        if t is None:
            return '<h3 style=\'font-family:sans-serif\'>404 工单不存在</h3>', 404
        if request.method == 'POST':
            if not has_perm('andon:handle'):
                return forbidden()
            action = request.form.get('action', '')
            try:
                core.andon_action(conn, tid, action, g.user, client_ip(), (request.form.get('note') or '').strip())
                conn.commit()
                flash_ok('操作成功')
            except ValueError as e:
                conn.rollback()
                flash_err(str(e))
            return redirect('/m/andon/%d' % tid)
        is_admin = has_perm('admin')
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (t['downtime_id'],)).fetchone() if t['downtime_id'] else None
        slice_editable = bool(d) and _slice_editable(d, is_admin)
        d_dur = '%.1f' % (ticket_duration_min(t) if (t['recovered_at'] or t['status'] == 'closed') else ticket_minutes(t, datetime.now()))
        steps = [(name, tm) for name, tm, _ok in core.andon_steps(conn, t)]
        steps_v = []
        for idx, (name, tm) in enumerate(steps):
            full = tm or ''
            short = full[5:19] if len(full) >= 19 else full
            steps_v.append({'name': name, 'time': short, 'done': True})
        # 未完成步骤（灰色提示当前阶段）
        order = [('accepted_at', '已接单'), ('processing_at', '处理中'), ('recovered_at', '确认恢复'), ('closed_at', '已闭环')]
        done_names = {s['name'] for s in steps_v}
        pending_steps = [{'name': nm, 'done': False} for _k, nm in order if nm not in done_names]
        esc = core.ticket_escalation(conn, t)
        cats = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}
        teams = conn.execute('SELECT * FROM teams ORDER BY id').fetchall()
        return render_template('m_andon_detail.html', m_title='安灯详情', m_heading='工单 ' + t['ticket_no'], m_active='andon',
                               t=t, d=d, d_dur=d_dur, steps=steps_v, pending_steps=pending_steps,
                               esc=esc, slice_editable=slice_editable, is_admin=is_admin, cats=cats,
                               teams=teams, prio_cn=core.PRIORITY_LABEL.get(t['priority'], t['priority']),
                               slice_status=core.SLICE_STATUS, source_label=core.SOURCE_LABEL)

    @app.route('/m/downtime')
    def m_downtime():
        r = _m_guard(('downtime:view',))
        if r:
            return r
        conn = g.db
        start, end, all_flag, label, today = _date_window(7)
        leaf = request.args.get('leaf', '')
        where = ['is_parent=0']
        args = []
        if start:
            where.append('start_time>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('start_time<=?'); args.append(end + ' 23:59:59')
        if leaf == '1':
            where.append('parent_id IS NULL')
        wsql = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) AS n FROM downtime_slices WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM downtime_slices WHERE ' + wsql + ' ORDER BY start_time DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        items = []
        for d in rows:
            # 与线上一致：移动端卡片直接展示落库的 duration_min 原值（不按起止时间重算、不做四舍五入）
            raw_min = float(d['duration_min'] or 0)
            items.append({'id': d['id'], 'station_code': d['station_code'], 'status': d['status'],
                          'start': (d['start_time'] or '')[5:16], 'end': (d['end_time'] or '')[5:16],
                          'raw_min': raw_min, 'reason': d['reason'], 'source': d['source'],
                          'is_child': d['parent_id'] is not None})
        return render_template('m_downtime.html', m_title='停机记录', m_active='downtime', rows=items,
                               total=total, page=page, pages=pages, per_page=per_page, leaf=leaf,
                               page_items=page_window(page, pages),
                               start=start, end=end, all_flag=all_flag, label=label,
                               range_links=_range_links('/m/downtime', today, days30=False), url=url_with)

    @app.route('/m/slice/<int:sid>', methods=['GET', 'POST'])
    def m_slice(sid):
        r = _m_guard(('downtime:view',))
        if r:
            return r
        conn = g.db
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (sid,)).fetchone()
        if d is None:
            return '<h3 style=\'font-family:sans-serif\'>404 停机记录不存在</h3>', 404
        is_admin = has_perm('admin')
        editable = _slice_editable(d, is_admin) and (is_admin or has_perm('downtime:edit'))
        if request.method == 'POST':
            ok, msg = _save_slice(conn, d, request.form, g.user, is_admin, client_ip())
            if not ok:
                if msg == '403':
                    return forbidden()
                flash_err(msg)
            else:
                conn.commit()
                flash_ok(msg)
            return redirect('/m/slice/%d' % sid)
        cats = conn.execute("SELECT * FROM downtime_categories ORDER BY CASE big_class WHEN '计划停机' THEN 0 ELSE 1 END, sort_order, id").fetchall()
        teams = conn.execute('SELECT * FROM teams ORDER BY id').fetchall()
        return render_template('m_slice.html', m_title='停机填报', m_heading='停机记录填报', m_active='downtime', d=d,
                               is_admin=is_admin, editable=editable, cats=cats, teams=teams)

    @app.route('/m/logout')
    def m_logout():
        if g.user is not None:
            core.audit(g.db, g.user['username'], '退出登录', g.user['username'], '-', client_ip())
            g.db.commit()
        session.clear()
        return redirect('/login')

    @app.route('/m/go/<ticket_no>')
    def m_go(ticket_no):
        """企微通知 H5 直达：校验签名 → 识别收件人 → 自动登录并进入工单详情。"""
        conn = g.db
        uid = request.args.get('uid', '')
        ts = request.args.get('ts', '')
        sig = request.args.get('sig', '')
        t = conn.execute('SELECT * FROM andon_tickets WHERE ticket_no=?', (ticket_no,)).fetchone()
        msg = '链接无效或已过期'
        if t and uid and ts and sig:
            try:
                ts_i = int(ts)
            except Exception:
                ts_i = 0
            now_ts = int(time.time())
            if ts_i >= now_ts - 365 * 86400 and sig == go_sign(ticket_no, uid, ts):
                u = conn.execute('SELECT * FROM users WHERE wecom_account=? OR username=? OR real_name=? ORDER BY id LIMIT 1',
                                 (uid, uid, uid)).fetchone()
                if u is not None and u['active']:
                    session.clear()
                    session['uid'] = u['id']
                    core.audit(conn, 'system', '企微通知直达', ticket_no,
                               '%s / %s' % (u['username'], u['real_name']), client_ip())
                    conn.commit()
                    return redirect('/m/andon/%d' % t['id'])
                msg = '链接对应的用户不存在或已停用'
        return '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>链接无效</title></head>' \
               '<body style="font-family:sans-serif;padding:40px 20px;text-align:center;color:#2d3748"><h3>%s</h3>' \
               '<p><a href="/login">前往登录</a></p></body></html>' % msg, 400
