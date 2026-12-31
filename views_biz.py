# -*- coding: utf-8 -*-
"""业务页面与接口：看板、大屏、OEE、停机记录、查询报表、文件导入、原始流水。"""
import csv
import io
import json
import os
import re
import uuid
from datetime import date, datetime, timedelta
from urllib.parse import quote

from flask import (g, request, redirect, render_template, jsonify, flash, Response,
                   send_file, current_app)

import core
import db
from web import (login_required, perm_required, has_perm, paginate, url_with, client_ip,
                 flash_ok, flash_err)

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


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


def _date_range(conn, allow_default=True):
    """读取 start_date / end_date / all，返回 (start, end, all_flag, label)。"""
    today = date.today()
    all_flag = request.args.get('all', '')
    start = (request.args.get('start_date') or '').strip()
    end = (request.args.get('end_date') or '').strip()
    if all_flag == '1':
        return '', '', '1', '全部时间'
    if not start and not end and allow_default:
        start = (today - timedelta(days=6)).isoformat()
        end = today.isoformat()
    label = ''
    if start and end:
        label = '%s ~ %s' % (start, end)
    elif start:
        label = '%s 起' % start
    elif end:
        label = '截至 %s' % end
    return start, end, '', label


def _range_links(path, start, end, all_flag):
    today = date.today()
    d0 = today.isoformat()
    d6 = (today - timedelta(days=6)).isoformat()
    d30 = (today - timedelta(days=29)).isoformat()
    return {
        'today': '%s?start_date=%s&end_date=%s' % (path, d0, d0),
        'd7': '%s?start_date=%s&end_date=%s' % (path, d6, d0),
        'd30': '%s?start_date=%s&end_date=%s' % (path, d30, d0),
        'all': '%s?all=1' % path,
    }


def _stations(conn):
    return conn.execute('SELECT * FROM stations ORDER BY id').fetchall()


def register(app):

    # ============================================================ 看板
    @app.route('/dashboard')
    @perm_required('dashboard')
    def dashboard():
        conn = g.db
        today = date.today()
        t0 = today.isoformat()
        day_rows = conn.execute('''SELECT station_code, start_time, end_time, duration_min FROM downtime_slices
                                   WHERE is_parent=0 AND start_time>=? AND start_time<=?''',
                                (t0 + ' 00:00:00', t0 + ' 23:59:59')).fetchall()
        today_cnt = len(day_rows)
        today_min = '%.1f' % sum(float(r['duration_min'] or 0) for r in day_rows)
        online_cnt = conn.execute("SELECT COUNT(*) AS n FROM andon_tickets WHERE status!='closed'").fetchone()['n']
        overdue_cnt = conn.execute("SELECT COUNT(*) AS n FROM andon_tickets WHERE status!='closed' AND priority!='low'").fetchone()['n'] if False else 0
        open_tickets = conn.execute("SELECT * FROM andon_tickets WHERE status!='closed' ORDER BY created_at DESC").fetchall()
        devices = conn.execute('''SELECT d.*, l.name AS line_name, u.real_name AS owner_name FROM devices d
                                  LEFT JOIN prod_lines l ON l.id=d.line_id LEFT JOIN users u ON u.id=d.owner_user_id
                                  WHERE d.active=1 ORDER BY d.code''').fetchall()
        return render_template('dashboard.html', today=t0, today_cnt=today_cnt, today_min=today_min,
                               online_cnt=online_cnt, overdue_cnt=overdue_cnt, open_tickets=open_tickets,
                               devices=devices)

    @app.route('/api/dashboard-data')
    @perm_required('dashboard')
    def api_dashboard_data():
        return jsonify(core.dashboard_data(g.db))

    # ============================================================ 大屏 / OEE（独立页面）
    @app.route('/screen-dashboard')
    @perm_required('screen:view')
    def screen_dashboard():
        path = os.path.join(BASE_DIR, 'static', 'standalone', 'screen-dashboard.html')
        return Response(open(path, encoding='utf-8').read(), mimetype='text/html; charset=utf-8')

    @app.route('/api/screen-data')
    @perm_required('screen:view')
    def api_screen_data():
        raw = core.state_get(g.db, 'screen_data', '{}')
        return Response(raw, mimetype='application/json; charset=utf-8')

    @app.route('/oee-dashboard')
    @perm_required('oee:view')
    def oee_dashboard():
        path = os.path.join(BASE_DIR, 'static', 'standalone', 'oee-dashboard.html')
        return Response(open(path, encoding='utf-8').read(), mimetype='text/html; charset=utf-8')

    @app.route('/api/oee-data')
    @perm_required('oee:view')
    def api_oee_data():
        return jsonify(core.oee_data(g.db, request.args.get('line')))

    # ============================================================ 停机记录
    @app.route('/downtime')
    @perm_required('downtime:view')
    def downtime_list():
        conn = g.db
        start, end, all_flag, label = _date_range(conn)
        station = request.args.get('station', '')
        status = request.args.get('status', '')
        source = request.args.get('source', '')
        reason = request.args.get('reason', '')
        leaf = request.args.get('leaf', '')
        where = ['is_parent=0']
        args = []
        if start:
            where.append('start_time>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('start_time<=?'); args.append(end + ' 23:59:59')
        if station:
            where.append('station_code=?'); args.append(station)
        if status:
            where.append('status=?'); args.append(status)
        if source:
            where.append('source=?'); args.append(source)
        if reason:
            where.append('reason LIKE ?'); args.append('%' + reason + '%')
        if leaf == '1':
            where.append('parent_id IS NULL')
        wsql = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) AS n FROM downtime_slices WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM downtime_slices WHERE ' + wsql + ' ORDER BY start_time DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        cats = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}
        auto_on = core.cfg_get(conn, 'auto_analyze_on_import', '1') == '1'
        notify_on = core.cfg_get(conn, 'notify_downtime_wecom', '1') == '1'
        last_auto = core.cfg_get(conn, 'last_auto_analyze_at', '')
        return render_template('downtime.html', rows=rows, cats=cats, total=total, page=page, pages=pages,
                               per_page=per_page, page_items=page_window(page, pages), start=start, end=end,
                               all_flag=all_flag, label=label, station=station, status=status, source=source,
                               reason=reason, leaf=leaf, stations=_stations(conn), auto_on=auto_on,
                               notify_on=notify_on, last_auto=last_auto,
                               range_links=_range_links('/downtime', start, end, all_flag),
                               url=url_with, now=datetime.now())

    @app.route('/downtime/auto-analyze-toggle', methods=['POST'])
    @perm_required('downtime:edit')
    def downtime_auto_toggle():
        enabled = request.form.get('enabled', '0')
        core.cfg_set(g.db, 'auto_analyze_on_import', '1' if enabled == '1' else '0')
        core.audit(g.db, g.user['username'], '开启自动判定' if enabled == '1' else '关闭自动判定', '-', '-', client_ip())
        g.db.commit()
        flash_ok('已开启导入后自动判定' if enabled == '1' else '已关闭导入后自动判定')
        return redirect(request.referrer or '/downtime')

    @app.route('/downtime/notify-toggle', methods=['POST'])
    @perm_required('downtime:edit')
    def downtime_notify_toggle():
        enabled = request.form.get('enabled', '0')
        core.cfg_set(g.db, 'notify_downtime_wecom', '1' if enabled == '1' else '0')
        core.audit(g.db, g.user['username'], '开启新停机通知' if enabled == '1' else '关闭新停机通知', '-', '-', client_ip())
        g.db.commit()
        flash_ok('已开启新停机记录企微通知' if enabled == '1' else '已关闭新停机记录企微通知')
        return redirect(request.referrer or '/downtime')

    @app.route('/downtime/reanalyze', methods=['POST'])
    @perm_required('downtime:edit')
    def downtime_reanalyze():
        conn = g.db
        station_code = (request.form.get('station') or '').strip()
        time_from = (request.form.get('time_from') or '').strip().replace('T', ' ')
        time_to = (request.form.get('time_to') or '').strip().replace('T', ' ')
        if len(time_from) == 16:
            time_from += ':00'
        if len(time_to) == 16:
            time_to += ':00'
        if not time_from or not time_to:
            flash_err('请填写开始时间与结束时间')
            return redirect('/downtime')
        if station_code:
            sts = conn.execute('SELECT * FROM stations WHERE code=?', (station_code,)).fetchall()
        else:
            sts = conn.execute('SELECT * FROM stations WHERE active=1 AND auto_detect=1').fetchall()
        usable = [s for s in sts if s['active'] and s['auto_detect']]
        if not usable:
            flash_err('所选站点未启用自动判定（或不存在），未执行重判')
            return redirect('/downtime')
        added = core.auto_analyze_flows(conn, usable, time_from, time_to, g.user['username'], client_ip())
        core.audit(conn, g.user['username'], '按范围重判停机',
                   station_code or '全部启用站点', '%s ~ %s，新增 %d 条' % (time_from, time_to, added), client_ip())
        g.db.commit()
        flash_ok('重判完成：%s ~ %s，新增 %d 条停机切片' % (time_from, time_to, added))
        return redirect('/downtime')

    @app.route('/downtime/<int:sid>', methods=['GET', 'POST'])
    @perm_required('downtime:view')
    def downtime_detail(sid):
        conn = g.db
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (sid,)).fetchone()
        if d is None:
            return '<h3 style=\'font-family:sans-serif\'>404 停机记录不存在</h3>', 404
        is_admin = has_perm('admin')
        editable = (d['status'] != 'closed') or is_admin
        if request.method == 'POST':
            action = request.form.get('action', 'save')
            if action != 'save' and not has_perm('downtime:edit') and not is_admin:
                return '<h3 style=\'font-family:sans-serif\'>403 无权限访问</h3>', 403
            if not editable:
                flash_err('该停机记录已关闭，除管理员外不可修改')
                return redirect('/downtime/%d' % sid)
            if not (has_perm('downtime:edit') or is_admin):
                return '<h3 style=\'font-family:sans-serif\'>403 无权限访问</h3>', 403
            category_id = request.form.get('category_id') or None
            reason = (request.form.get('reason') or '').strip()
            loss_qty = request.form.get('loss_qty') or '0'
            try:
                loss_qty_v = float(loss_qty)
            except Exception:
                loss_qty_v = 0.0
            team = (request.form.get('responsible_team') or '').strip()
            remark = (request.form.get('remark') or '').strip()
            improvement = (request.form.get('improvement') or '').strip()
            status = d['status']
            if is_admin and request.form.get('status') in core.SLICE_STATUS:
                status = request.form.get('status')
            elif d['status'] == 'pending' and (category_id or reason or remark):
                status = 'attributed'
            conn.execute('''UPDATE downtime_slices SET category_id=?, reason=?, loss_qty=?, responsible_team=?,
                            remark=?, improvement=?, status=?, updated_at=? WHERE id=?''',
                         (int(category_id) if category_id else None, reason, loss_qty_v, team, remark, improvement,
                          status, core.now_str(), sid))
            f = request.files.get('attachment')
            if f and f.filename:
                ext = os.path.splitext(f.filename)[1]
                stored = uuid.uuid4().hex + ext
                up_dir = os.path.join(BASE_DIR, 'instance', 'uploads')
                os.makedirs(up_dir, exist_ok=True)
                f.save(os.path.join(up_dir, stored))
                conn.execute('INSERT INTO attachments(downtime_id,filename,stored_name,size,uploaded_by,created_at) VALUES(?,?,?,?,?,?)',
                             (sid, f.filename, stored, os.path.getsize(os.path.join(up_dir, stored)),
                              g.user['real_name'], core.now_str()))
            core.audit(conn, g.user['username'], '保存停机归因', d['slice_code'], '状态 %s' % core.SLICE_STATUS.get(status, status), client_ip())
            conn.commit()
            flash_ok('归因信息已保存')
            return redirect('/downtime/%d' % sid)
        children = conn.execute('SELECT * FROM downtime_slices WHERE parent_id=? ORDER BY start_time, id', (sid,)).fetchall()
        cats = conn.execute("SELECT * FROM downtime_categories ORDER BY CASE big_class WHEN '计划停机' THEN 0 ELSE 1 END, sort_order, id").fetchall()
        atts = conn.execute('SELECT * FROM attachments WHERE downtime_id=? ORDER BY id DESC', (sid,)).fetchall()
        cats_map = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}
        teams = conn.execute('SELECT * FROM teams ORDER BY id').fetchall()
        title = '停机详情' if is_admin else '停机切片详情'
        now_dt = datetime.now()
        default_seg = '%s|%s|' % (d['start_time'], d['end_time'])
        return render_template('downtime_detail.html', d=d, children=children, cats=cats, cats_map=cats_map,
                               atts=atts, teams=teams, is_admin=is_admin, editable=editable, title=title,
                               default_seg=default_seg, now=now_dt)

    @app.route('/downtime/<int:sid>/split', methods=['POST'])
    @perm_required('downtime:view')
    def downtime_split(sid):
        conn = g.db
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (sid,)).fetchone()
        if d is None:
            return '<h3 style=\'font-family:sans-serif\'>404 停机记录不存在</h3>', 404
        is_admin = has_perm('admin')
        if not (is_admin or has_perm('downtime:edit')):
            return '<h3 style=\'font-family:sans-serif\'>403 无权限访问</h3>', 403
        if d['status'] == 'closed' and not is_admin:
            flash_err('该停机记录已关闭，除管理员外不可拆分')
            return redirect('/downtime/%d' % sid)
        raw = request.form.get('segments') or ''
        segs = []
        for line in raw.splitlines():
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split('|')]
            if len(parts) < 2:
                continue
            a, b = core.parse_dt(parts[0]), core.parse_dt(parts[1])
            if not a or not b or b <= a:
                continue
            segs.append((a, b, parts[2] if len(parts) > 2 else ''))
        if not segs:
            flash_err('未解析到有效分段，格式：开始时间|结束时间|备注')
            return redirect('/downtime/%d' % sid)
        existing = conn.execute('SELECT COUNT(*) AS n FROM downtime_slices WHERE parent_id=?', (sid,)).fetchone()['n']
        st = conn.execute('SELECT * FROM stations WHERE code=?', (d['station_code'],)).fetchone()
        for i, (a, b, note) in enumerate(segs):
            code = core.next_slice_code(conn, st['id'] if st else 0, d['station_code'], 'manual') + '-C%d' % (existing + i + 1)
            conn.execute('''INSERT INTO downtime_slices(slice_code,station_code,line_name,start_time,end_time,duration_min,
                            source,threshold_version,parent_id,flow_ids,initiator,handler,status,reason,loss_qty,
                            remark,notified,created_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                         (code, d['station_code'], d['line_name'], core.fmt_dt(a), core.fmt_dt(b),
                          round((b - a).total_seconds() / 60.0, 4), d['source'], d['threshold_version'], sid, '-',
                          g.user['real_name'], d['handler'], 'pending', note, 0, note, 0, core.now_str(), core.now_str()))
        conn.execute('UPDATE downtime_slices SET is_parent=1, updated_at=? WHERE id=?', (core.now_str(), sid))
        core.audit(conn, g.user['username'], '拆分停机记录', d['slice_code'], '拆分为 %d 段' % len(segs), client_ip())
        conn.commit()
        flash_ok('已拆分为 %d 段' % len(segs))
        return redirect('/downtime/%d' % sid)

    @app.route('/downtime/<int:sid>/notify', methods=['POST'])
    @perm_required('downtime:view')
    def downtime_notify(sid):
        conn = g.db
        d = conn.execute('SELECT * FROM downtime_slices WHERE id=?', (sid,)).fetchone()
        if d is None:
            return '<h3 style=\'font-family:sans-serif\'>404 停机记录不存在</h3>', 404
        st = conn.execute('SELECT * FROM stations WHERE code=?', (d['station_code'],)).fetchone()
        owner = None
        if st and st['owner_user_id']:
            owner = conn.execute('SELECT * FROM users WHERE id=?', (st['owner_user_id'],)).fetchone()
        receiver = owner['real_name'] if owner else (core.cfg_get(conn, 'notify_default', '') or '站点负责人')
        content = ('### 🔧 新停机记录待归因\n> 记录号：%s\n> 站点：%s　线体：%s\n> 起止：%s → %s\n> 时长：%s 分钟\n> 原因：%s'
                   % (d['slice_code'], d['station_code'], d['line_name'], d['start_time'], d['end_time'],
                      core.fmt_min1(d['duration_min']), d['reason'] or '-'))
        core.notify(conn, 'downtime_new', receiver, content, downtime_id=sid)
        conn.execute('UPDATE downtime_slices SET notified=1 WHERE id=?', (sid,))
        core.audit(conn, g.user['username'], '补发停机通知', d['slice_code'], '通知对象 %s（本地通知桩，未真实外发）' % receiver, client_ip())
        conn.commit()
        flash_ok('已补发通知给 %s（本地通知桩：仅写入通知日志，未真实外发）' % receiver)
        return redirect(request.referrer or '/downtime')

    # ============================================================ 查询报表
    def _report_query(conn):
        start, end, all_flag, label = _date_range(conn)
        station = request.args.get('station', '')
        source = request.args.get('source', '')
        status = request.args.get('status', '')
        product_code = request.args.get('product_code', '')
        reason = request.args.get('reason', '')
        where = ['is_parent=0']
        args = []
        if start:
            where.append('start_time>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('start_time<=?'); args.append(end + ' 23:59:59')
        if station:
            where.append('station_code=?'); args.append(station)
        if source:
            where.append('source=?'); args.append(source)
        if status:
            where.append('status=?'); args.append(status)
        if reason:
            where.append('reason LIKE ?'); args.append('%' + reason + '%')
        if product_code:
            where.append("(product_code LIKE ? OR EXISTS (SELECT 1 FROM prod_flow_raw f WHERE ','||replace(COALESCE(flow_ids,'-'),' ','')||',' LIKE '%,'||f.id||',%' AND f.product_code LIKE ?))")
            args.extend(['%' + product_code + '%', '%' + product_code + '%'])
        return ' AND '.join(where), args, dict(start=start, end=end, all_flag=all_flag, label=label,
                                               station=station, source=source, status=status,
                                               product_code=product_code, reason=reason)

    @app.route('/report')
    @perm_required('report:view')
    def report():
        conn = g.db
        wsql, args, f = _report_query(conn)
        total = conn.execute('SELECT COUNT(*) AS n FROM downtime_slices WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM downtime_slices WHERE ' + wsql + ' ORDER BY start_time DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        cats = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}
        schemes = conn.execute('SELECT * FROM report_schemes ORDER BY id DESC').fetchall()
        # 料号/安灯单号/父切片/子切片数
        extra = {}
        for r in rows:
            pc = r['product_code'] or ''
            tno = ''
            if r['andon_id']:
                tk = conn.execute('SELECT ticket_no FROM andon_tickets WHERE id=?', (r['andon_id'],)).fetchone()
                tno = tk['ticket_no'] if tk else ''
            child_cnt = conn.execute('SELECT COUNT(*) AS n FROM downtime_slices WHERE parent_id=?', (r['id'],)).fetchone()['n']
            parent_code = ''
            if r['parent_id']:
                pr = conn.execute('SELECT slice_code FROM downtime_slices WHERE id=?', (r['parent_id'],)).fetchone()
                parent_code = pr['slice_code'] if pr else ('#%s' % r['parent_id'])
            extra[r['id']] = {'product_code': pc, 'ticket_no': tno, 'child_cnt': child_cnt, 'parent_code': parent_code}
        export_qs = '&'.join('%s=%s' % (k, quote(str(request.args.get(k, '') or ''), safe='')) for k in
                             ('start_date', 'end_date', 'station', 'source', 'status', 'reason', 'product_code', 'all'))
        return render_template('report.html', rows=rows, cats=cats, extra=extra, schemes=schemes, total=total,
                               page=page, pages=pages, per_page=per_page, page_items=page_window(page, pages),
                               f=f, stations=_stations(conn), export_qs=export_qs,
                               range_links=_range_links('/report', f['start'], f['end'], f['all_flag']), url=url_with)

    @app.route('/report/export')
    @perm_required('report:export')
    def report_export():
        conn = g.db
        wsql, args, f = _report_query(conn)
        rows = conn.execute('SELECT * FROM downtime_slices WHERE ' + wsql + ' ORDER BY start_time DESC, id DESC', args).fetchall()
        cats = {c['id']: c for c in conn.execute('SELECT * FROM downtime_categories').fetchall()}
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill, Alignment
        wb = Workbook()
        ws = wb.active
        ws.title = '停机明细'
        headers = ['切片ID', '层级', '父切片ID', '站点', '线体', '料号', '归属日期', '开始时间', '结束时间', '停机分钟',
                   '判定来源', '阈值版本', '状态', '发起人', '设备处理人', '停机分类', '停机原因', '损失数量', '责任班组',
                   '详细备注', '改善对策', '安灯单号', '来源流水ID']
        ws.append(headers)
        for c in ws[1]:
            c.font = Font(bold=True)
            c.fill = PatternFill('solid', fgColor='EEF2F7')
            c.alignment = Alignment(horizontal='center')
        for r in rows:
            cat = cats.get(r['category_id'])
            tno = ''
            if r['andon_id']:
                tk = conn.execute('SELECT ticket_no FROM andon_tickets WHERE id=?', (r['andon_id'],)).fetchone()
                tno = tk['ticket_no'] if tk else ''
            ws.append([r['slice_code'], '子' if r['parent_id'] else '原始', r['parent_id'] or '', r['station_code'],
                       r['line_name'], r['product_code'] or '', str(r['start_time'])[:10], r['start_time'], r['end_time'],
                       float(r['duration_min'] or 0), core.SOURCE_LABEL.get(r['source'], r['source']),
                       r['threshold_version'] or '', core.SLICE_STATUS.get(r['status'], r['status']),
                       r['initiator'] or '', r['handler'] or '',
                       ('%s / %s' % (cat['big_class'], cat['name'])) if cat else '',
                       r['reason'] or '', r['loss_qty'] if r['loss_qty'] not in (None, '') else '',
                       r['responsible_team'] or '', r['remark'] or '', r['improvement'] or '', tno, r['flow_ids'] or ''])
        widths = [24, 7, 24, 14, 16, 16, 12, 20, 20, 10, 10, 8, 9, 10, 11, 22, 16, 9, 12, 28, 28, 20, 14]
        for i, w in enumerate(widths, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = w
        buf = io.BytesIO()
        wb.save(buf)
        buf.seek(0)
        core.audit(conn, g.user['username'], '导出停机报表', '停机明细', '导出 %d 条' % len(rows), client_ip())
        conn.commit()
        return send_file(buf, as_attachment=True, download_name='hrms_downtime_report.xlsx',
                         mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet')

    @app.route('/report/save', methods=['POST'])
    @perm_required('report:view')
    def report_save():
        name = (request.form.get('name') or '').strip()
        if not name:
            flash_err('请填写方案名称')
            return redirect('/report')
        g.db.execute('''INSERT INTO report_schemes(name,start_date,end_date,station,source,status,reason,product_code,
                        all_flag,created_by,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                     (name, request.form.get('start_date', ''), request.form.get('end_date', ''),
                      request.form.get('station', ''), request.form.get('source', ''), request.form.get('status', ''),
                      request.form.get('reason', ''), request.form.get('product_code', ''), request.form.get('all', ''),
                      g.user['username'], core.now_str()))
        core.audit(g.db, g.user['username'], '保存查询方案', name, '-', client_ip())
        g.db.commit()
        flash_ok('查询方案「%s」已保存' % name)
        return redirect(request.referrer or '/report')

    @app.route('/report/scheme/<int:sid>/delete', methods=['POST'])
    @perm_required('report:view')
    def report_scheme_delete(sid):
        row = g.db.execute('SELECT * FROM report_schemes WHERE id=?', (sid,)).fetchone()
        if row:
            g.db.execute('DELETE FROM report_schemes WHERE id=?', (sid,))
            core.audit(g.db, g.user['username'], '删除查询方案', row['name'], '-', client_ip())
            g.db.commit()
            flash_ok('查询方案已删除')
        return redirect('/report')

    # ============================================================ 文件导入
    def _parse_time(v):
        if v is None:
            return None
        if isinstance(v, datetime):
            return v.strftime('%Y-%m-%d %H:%M:%S')
        s = str(v).strip()
        if not s:
            return None
        s = s.replace('T', ' ').replace('/', '-')
        if '.' in s:
            s = s.split('.')[0]
        for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
            try:
                return datetime.strptime(s, fmt).strftime('%Y-%m-%d %H:%M:%S')
            except ValueError:
                continue
        return None

    @app.route('/data/import', methods=['GET', 'POST'])
    @perm_required('data:import')
    def data_import():
        conn = g.db
        stations = conn.execute('SELECT * FROM stations WHERE active=1 ORDER BY id').fetchall()
        result = None
        if request.method == 'POST':
            f = request.files.get('file')
            if not f or not f.filename:
                flash_err('请选择要导入的文件')
                return redirect('/data/import')
            ext = os.path.splitext(f.filename)[1].lower()
            if ext not in ('.csv', '.txt', '.xlsx'):
                flash_err('仅支持 .csv / .txt / .xlsx 文件')
                return redirect('/data/import')
            maps = {k: (request.form.get('map_' + k) or '').strip() for k in
                    ('station_code', 'event_time', 'barcode', 'status_code', 'device_no', 'work_order', 'product_code')}
            if not maps['station_code'] or not maps['event_time']:
                flash_err('至少需映射“站点编码”和“过站时间”')
                return redirect('/data/import')
            table = []  # list of dict
            try:
                if ext in ('.csv', '.txt'):
                    raw = f.read()
                    text = None
                    for enc in ('utf-8-sig', 'utf-8', 'gbk', 'gb18030'):
                        try:
                            text = raw.decode(enc)
                            break
                        except UnicodeDecodeError:
                            continue
                    if text is None:
                        text = raw.decode('utf-8', errors='replace')
                    sep = request.form.get('sep') or ','
                    if sep in ('\\t', 'TAB', 'tab', '制表符'):
                        sep = '\t'
                    reader = csv.reader(io.StringIO(text), delimiter=sep[0])
                    for row in reader:
                        if any((c or '').strip() for c in row):
                            table.append(row)
                else:
                    from openpyxl import load_workbook
                    wb = load_workbook(io.BytesIO(f.read()), read_only=True, data_only=True)
                    ws = wb.active
                    for row in ws.iter_rows(values_only=True):
                        vals = ['' if v is None else v for v in row]
                        if any(str(v).strip() for v in vals):
                            table.append(vals)
            except Exception as e:
                flash_err('文件解析失败：%s' % e)
                return redirect('/data/import')
            if len(table) < 2:
                flash_err('文件内容为空或缺少数据行')
                return redirect('/data/import')
            header = [(str(h).strip() if h is not None else '') for h in table[0]]
            idx = {}
            for key, col in maps.items():
                if col and col in header:
                    idx[key] = header.index(col)
            if 'station_code' not in idx or 'event_time' not in idx:
                flash_err('未在文件表头中找到映射列：%s（表头：%s）' % (
                    '、'.join([c for k, c in (('station_code', maps['station_code']), ('event_time', maps['event_time'])) if k not in idx]),
                    ','.join(header[:12])))
                return redirect('/data/import')
            station_codes = {s['code'] for s in stations}
            seen = set()
            new_rows = []
            skipped = invalid = 0
            for row in table[1:]:
                def cell(k):
                    i = idx.get(k)
                    if i is None or i >= len(row):
                        return ''
                    v = row[i]
                    if isinstance(v, float) and v.is_integer():
                        v = int(v)
                    return str(v).strip()
                code = cell('station_code')
                et = _parse_time(row[idx['event_time']] if idx['event_time'] < len(row) else '')
                if not code or not et or code not in station_codes:
                    invalid += 1
                    continue
                bc = cell('barcode')
                key = (code, bc, et)
                if key in seen:
                    skipped += 1
                    continue
                exists = conn.execute('SELECT 1 FROM prod_flow_raw WHERE station_code=? AND barcode=? AND event_time=?',
                                      key).fetchone()
                if exists:
                    skipped += 1
                    continue
                seen.add(key)
                new_rows.append((code, bc, et, cell('status_code') or 'OK', cell('device_no') or '-',
                                 cell('work_order'), cell('work_order_start_id') or '-', cell('product_code'), '文件导入'))
            if new_rows:
                conn.executemany('''INSERT INTO prod_flow_raw(station_code,barcode,event_time,status,device_no,work_order,
                                    work_order_start_id,product_code,source,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)''',
                                 [r + (core.now_str(),) for r in new_rows])
                added_slices = 0
                if core.cfg_get(conn, 'auto_analyze_on_import', '1') == '1':
                    tmin = min(r[2] for r in new_rows); tmax = max(r[2] for r in new_rows)
                    codes = sorted({r[0] for r in new_rows})
                    sts = [s for s in stations if s['code'] in codes and s['auto_detect']]
                    added_slices = core.auto_analyze_flows(conn, sts, tmin, tmax, g.user['username'], client_ip())
            else:
                added_slices = 0
            result = {'total': len(table) - 1, 'added': len(new_rows), 'skipped': skipped, 'invalid': invalid,
                      'slices': added_slices}
            core.audit(conn, g.user['username'], '文件导入', f.filename,
                       '有效 %d / 新增 %d / 跳过 %d / 无效 %d' % (len(new_rows), len(new_rows), skipped, invalid), client_ip())
            conn.commit()
            flash_ok('导入完成：读取 %d 行，新增 %d 条，跳过重复 %d 条，无效 %d 条；自动判定新增停机 %d 条'
                     % (result['total'], result['added'], result['skipped'], result['invalid'], added_slices))
        return render_template('data_import.html', stations=stations, result=result)

    # ============================================================ 原始流水
    @app.route('/data/raw')
    @perm_required('data:raw')
    def data_raw():
        conn = g.db
        start, end, all_flag, label = _date_range(conn)
        station = request.args.get('station', '')
        where = ['1=1']
        args = []
        if start:
            where.append('event_time>=?'); args.append(start + ' 00:00:00')
        if end:
            where.append('event_time<=?'); args.append(end + ' 23:59:59')
        if station:
            where.append('station_code=?'); args.append(station)
        wsql = ' AND '.join(where)
        total = conn.execute('SELECT COUNT(*) AS n FROM prod_flow_raw WHERE ' + wsql, args).fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        rows = conn.execute('SELECT * FROM prod_flow_raw WHERE ' + wsql + ' ORDER BY event_time DESC, id DESC LIMIT ? OFFSET ?',
                            args + [per_page, offset]).fetchall()
        return render_template('data_raw.html', rows=rows, total=total, page=page, pages=pages, per_page=per_page,
                               page_items=page_window(page, pages), start=start, end=end, all_flag=all_flag,
                               label=label, station=station, stations=_stations(conn),
                               range_links=_range_links('/data/raw', start, end, all_flag), url=url_with)
