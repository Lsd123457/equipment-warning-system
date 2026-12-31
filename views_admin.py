# -*- coding: utf-8 -*-
"""管理后台与数据清洗同步：站点/生产计划/设备/呼叫类型/组织/用户/角色/配置/通知测试/基础资料/审计/清洗。"""
import calendar
import html
import json
import os
import sqlite3
from datetime import date, datetime, timedelta
from urllib.parse import quote

from werkzeug.security import generate_password_hash

from flask import g, request, redirect, render_template, flash

import core
import views_andon
from web import perm_required, has_perm, paginate, url_with, client_ip, flash_ok, flash_err, forbidden

BASE_DIR = os.path.dirname(os.path.abspath(__file__))

CONFIG_DESC = {
    'base_url': '系统访问地址，用于通知链接',
    'channel_accept_overdue': '接单超时通知渠道：email / wecom',
    'channel_close_overdue': '闭环超时通知渠道：email / wecom',
    'channel_handle_overdue': '处理超时通知渠道：email / wecom',
    'channel_new': '发起通知渠道：email / wecom',
    'clean_limit': '每次同步最多处理行数，0=全部',
    'clean_script': '专用数据清洗脚本路径（相对项目根）',
    'clean_timeout': '清洗脚本执行超时(秒)',
    'db_host': '外部库地址',
    'db_interval': '采集周期(秒)，供后续定时任务使用',
    'db_name': '外部库库名；sqlite 时可填相对项目根的路径',
    'db_pass': '外部库密码（仅存本地 sys_config）',
    'db_port': '外部库端口（留空用默认）',
    'db_sql': '外部库查询 SQL（可按时间戳增量）',
    'db_station_code': '源表无站点列时的兜底站点编码',
    'db_type': '外部数据库类型：sqlite / mysql / postgresql / mssql',
    'db_url': '完整 SQLAlchemy 连接串，填写后优先于 db_type 拼装',
    'db_user': '外部库账号',
    'notify_accept_overdue': '兜底收件人：接单超时优先按被呼叫人组织图升级，链断才用此处',
    'notify_close_overdue': '兜底收件人：闭环超时优先通知接单人上一级组织负责人，链断才用此处',
    'notify_default': '默认通知接收邮箱/企微账号，逗号分隔（兜底）',
    'notify_handle_overdue': '兜底收件人：处理超时优先通知接单人所在组织负责人，链断才用此处',
    'notify_new': '兜底收件人：发起优先通知被呼叫人+设备负责人+站点负责人，都找不到才用此处',
    'overdue_accept': '基准响应时间/接单超时(分钟)，普通优先级使用；较高×0.75、紧急×0.5',
    'overdue_close': '基准闭环升级超时(分钟)，与响应时间同比例按优先级缩放',
    'overdue_handle': '基准处理升级超时(分钟)，与响应时间同比例按优先级缩放',
    'perm_modules_v2': '权限模块 v2 迁移标记（新增看板/数据模块已补齐到现有角色）',
    'priority_factor_high': '较高优先级时间系数，留空=0.75(缩减25%)',
    'priority_factor_urgent': '紧急优先级时间系数，留空=0.5(缩减50%)',
    'smtp_from': '发件人邮箱',
    'smtp_host': 'SMTP 服务器地址',
    'smtp_pass': 'SMTP 密码/授权码',
    'smtp_port': 'SMTP 端口',
    'smtp_user': 'SMTP 账号',
    'wecom_agent_id': '自建应用 AgentID（app 模式必填）',
    'wecom_btn_txt': '企微卡片按钮文案',
    'wecom_corp_id': '企业微信 CorpID（app 模式必填）',
    'wecom_corp_secret': '自建应用 Secret（app 模式必填）',
    'wecom_entry_sign': '通知链接带签名直达（1=点开自动识别收件人并进入工单 H5）',
    'wecom_link_ttl_hours': 'H5 直达链接有效期(小时)',
    'wecom_mode': '企微发送模式：app=自建应用定向推送到联系人；webhook=群机器人@联系人',
    'wecom_oauth': '启用企微网页授权静默免登(1)，需应用配置可信域名；0=用签名直达',
    'wecom_webhook': '企业微信群机器人 Webhook',
}

PERM_GROUPS = [
    ('看板与展示', [
        ('dashboard', '安灯看板', 'PC 安灯看板及其实时数据接口'),
        ('screen:view', '数据大屏', '全屏数据大屏及 screen-data 接口'),
        ('oee:view', 'OEE 数据看板', 'OEE 看板及 oee-data 接口'),
        ('report:view', '查询报表', '报表查询页'),
        ('report:export', '报表导出', '导出停机报表 Excel'),
    ]),
    ('停机与安灯', [
        ('downtime:view', '查看停机记录', '停机记录列表与详情'),
        ('downtime:edit', '编辑停机', '停机归因、拆分、关闭等操作'),
        ('andon:handle', '处理安灯', '接单、处理、升级、归因安灯工单'),
        ('notify:receive', '接收通知', '作为企业微信通知接收人'),
    ]),
    ('数据管理', [
        ('data:import', '文件导入', '数据文件导入页及导入操作'),
        ('data:raw', '原始流水', '原始流水查询'),
        ('data:clean', '清洗同步', '数据清洗与定时任务配置'),
    ]),
    ('系统管理', [
        ('admin', '系统管理（超级权限）', '用户/角色/组织/设备/站点/配置/通知测试等全部管理功能，并自动包含以上所有权限'),
    ]),
]

PRIORITY_OPTION_LABEL = {'normal': '普通（基准时间）', 'high': '较高（时间 -25%）', 'urgent': '紧急（时间 -50%）',
                         'low': '较低（基准时间）'}
SCENE_LIST = [('new', '安灯呼叫 (new)'), ('accept_overdue', '接单超时 (accept_overdue)'),
              ('handle_overdue', '处理超时·升级主管 (handle_overdue)'), ('close_overdue', '闭环超时·升级经理 (close_overdue)')]
TEMPLATE_SCENES = [('new', '安灯呼叫（new）'), ('accept_overdue', '接单超时（accept_overdue）'),
                   ('handle_overdue', '处理超时·升级主管（handle_overdue）'), ('close_overdue', '闭环超时·升级经理（close_overdue）')]


def _int(v):
    try:
        if v is None or str(v).strip() == '':
            return None
        return int(float(str(v).strip()))
    except Exception:
        return None


def _user_opts(conn):
    return conn.execute('SELECT * FROM users ORDER BY id').fetchall()


def _line_opts(conn):
    return conn.execute('SELECT * FROM prod_lines ORDER BY id').fetchall()


def _stations(conn):
    return conn.execute('SELECT * FROM stations ORDER BY id').fetchall()


def _parse_periods(form, prefix):
    out = []
    for i in range(4):
        s = (form.get('%s_start_%d' % (prefix, i)) or '').strip()
        e = (form.get('%s_end_%d' % (prefix, i)) or '').strip()
        if not s or not e:
            continue
        off = 1 if form.get('%s_off_%d' % (prefix, i)) else 0
        out.append([s, e, 1] if (off or e <= s) else [s, e])
    return out


def _fmt_periods(periods):
    parts = []
    for p in periods or []:
        if not p or len(p) < 2:
            continue
        parts.append('%s-%s%s' % (p[0], p[1], '⁺¹' if (len(p) > 2 and p[2]) else ''))
    return '，'.join(parts) if parts else '-'


def register(app):

    # ============================================================ 管理后台首页
    @app.route('/admin')
    @perm_required('admin')
    def admin_index():
        conn = g.db
        cnt = lambda t: conn.execute('SELECT COUNT(*) AS n FROM ' + t).fetchone()['n']
        stats = {'stations': cnt('stations'), 'users': cnt('users'), 'devices': cnt('devices'),
                 'org': cnt('org_units'), 'categories': cnt('downtime_categories'),
                 'call_types': cnt('call_types'), 'config': cnt('sys_config')}
        return render_template('admin/index.html', stats=stats)

    # ============================================================ 站点与阈值
    @app.route('/admin/stations', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_stations():
        conn = g.db
        if request.method == 'POST':
            code = (request.form.get('code') or '').strip()
            name = (request.form.get('name') or '').strip()
            if not code or not name:
                flash_err('站点编码与名称必填')
                return redirect('/admin/stations')
            if conn.execute('SELECT 1 FROM stations WHERE code=?', (code,)).fetchone():
                flash_err('站点编码已存在：%s' % code)
                return redirect('/admin/stations')
            conn.execute('''INSERT INTO stations(code,name,line_id,owner_user_id,owner,threshold_sec,min_downtime_sec,
                            version,auto_detect,active,note) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                         (code, name, _int(request.form.get('line_id')), _int(request.form.get('owner_user_id')),
                          (request.form.get('owner') or '').strip(), _int(request.form.get('threshold_sec')) or 120,
                          _int(request.form.get('min_downtime_sec')) or 30, 'v1',
                          1 if request.form.get('auto_detect') else 0, 1, ''))
            core.audit(conn, g.user['username'], '新增站点', code, '-', client_ip())
            conn.commit()
            flash_ok('站点 %s 已新增' % code)
            return redirect('/admin/stations')
        rows = conn.execute('''SELECT s.*, l.name AS line_name FROM stations s LEFT JOIN prod_lines l ON l.id=s.line_id
                               ORDER BY s.id''').fetchall()
        return render_template('admin/stations.html', rows=rows, lines=_line_opts(conn), users=_user_opts(conn))

    @app.route('/admin/station/<int:sid>', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_station_edit(sid):
        conn = g.db
        s = conn.execute('SELECT * FROM stations WHERE id=?', (sid,)).fetchone()
        if s is None:
            return '<h3 style=\'font-family:sans-serif\'>404 站点不存在</h3>', 404
        if request.method == 'POST':
            thr = _int(request.form.get('threshold_sec'))
            min_d = _int(request.form.get('min_downtime_sec'))
            thr = thr if thr is not None else s['threshold_sec']
            min_d = min_d if min_d is not None else s['min_downtime_sec']
            version = s['version'] or 'v1'
            changed = (thr != s['threshold_sec'] or min_d != s['min_downtime_sec'])
            if changed:
                try:
                    num = int(str(version).lstrip('vV')) + 1
                except Exception:
                    num = 2
                version = 'v%d' % num
            conn.execute('''UPDATE stations SET name=?, line_id=?, owner_user_id=?, owner=?, threshold_sec=?,
                            min_downtime_sec=?, version=?, auto_detect=?, active=?, note=? WHERE id=?''',
                         ((request.form.get('name') or s['name']).strip(), _int(request.form.get('line_id')),
                          _int(request.form.get('owner_user_id')), (request.form.get('owner') or '').strip(),
                          thr, min_d, version, 1 if request.form.get('auto_detect') else 0,
                          1 if request.form.get('active') else 0, (request.form.get('note') or '').strip(), sid))
            if changed:
                conn.execute('''INSERT INTO station_history(station_id,version,threshold_sec,min_downtime_sec,note,username,created_at)
                                VALUES(?,?,?,?,?,?,?)''',
                             (sid, version, thr, min_d, (request.form.get('note') or '').strip(), g.user['username'], core.now_str()))
            core.audit(conn, g.user['username'], '保存站点', s['code'],
                       ('阈值 %ss / 最小 %ss，版本 %s' % (thr, min_d, version)) if changed else '基础信息', client_ip())
            conn.commit()
            flash_ok('站点已保存' + ('，阈值变更后版本升级为 %s' % version if changed else ''))
            return redirect('/admin/station/%d' % sid)
        hist = conn.execute('SELECT * FROM station_history WHERE station_id=? ORDER BY id DESC', (sid,)).fetchall()
        return render_template('admin/station_edit.html', s=s, hist=hist, lines=_line_opts(conn), users=_user_opts(conn))

    # ============================================================ 生产计划
    def _rule_for(conn, rules_by_station, station_code, d):
        best = None
        for r in rules_by_station.get(station_code, []):
            eff = str(r['effective_from'] or '')[:10]
            if not eff or eff <= d.isoformat():
                best = r
                break
        return best

    def _cell_for(conn, ex_map, rules_by_station, tpl_map, station_code, d):
        ex = ex_map.get((d.isoformat(), station_code)) or ex_map.get((d.isoformat(), ''))
        if ex:
            sc = ex['shift_code'] or ''
            if sc == 'OFF' or (not sc and not json.loads(ex['periods'] or '[]')):
                return {'code': 'OFF', 'label': '休息', 'color': '#f1f3f5'}
            if not sc:
                return {'code': 'CUSTOM', 'label': '自定义 ' + _fmt_periods(json.loads(ex['periods'] or '[]')),
                        'color': '#e2e8f0'}
            t = tpl_map.get(sc)
            return {'code': sc, 'label': t['name'] if t else sc, 'color': t['color'] if t else '#dbeafe'}
        rule = _rule_for(conn, rules_by_station, station_code, d)
        if rule is None:
            if d.weekday() >= 5:
                return {'code': 'OFF', 'label': '休息', 'color': '#f1f3f5'}
            return {'code': 'LEGACY', 'label': 'LEGACY', 'color': '#f1f3f5'}
        code = rule['wd_%d' % d.weekday()] or 'OFF'
        if code == 'OFF':
            return {'code': 'OFF', 'label': '休息', 'color': '#f1f3f5'}
        t = tpl_map.get(code)
        return {'code': code, 'label': t['name'] if t else code, 'color': t['color'] if t else '#dbeafe'}

    @app.route('/admin/prod-plan', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_prod_plan():
        conn = g.db
        today = date.today()
        if request.method == 'POST':
            action = request.form.get('action', '')
            if action == 'enabled':
                on = request.form.get('on', '0')
                core.state_set(conn, 'prod_plan_enabled', '1' if on == '1' else '0')
                core.audit(conn, g.user['username'], '启用生产计划约束' if on == '1' else '停用生产计划约束', '生产计划', '-', client_ip())
                conn.commit()
                flash_ok('生产计划约束已' + ('启用' if on == '1' else '停用'))
            elif action == 'template_save':
                code = (request.form.get('code') or '').strip()
                name = (request.form.get('name') or '').strip()
                if not code or not name:
                    flash_err('班次模板编码与名称必填')
                else:
                    periods = _parse_periods(request.form, 't')
                    color = (request.form.get('color') or '#dbeafe').strip()
                    active = 1 if request.form.get('active') else 0
                    conn.execute('INSERT OR REPLACE INTO shift_templates(code,name,periods,color,active) VALUES(?,?,?,?,?)',
                                 (code, name, json.dumps(periods, ensure_ascii=False), color, active))
                    core.audit(conn, g.user['username'], '保存班次模板', code, '-', client_ip())
                    conn.commit()
                    flash_ok('班次模板 %s 已保存' % code)
            elif action == 'template_del':
                code = (request.form.get('code') or '').strip()
                conn.execute('DELETE FROM shift_templates WHERE code=?', (code,))
                core.audit(conn, g.user['username'], '删除班次模板', code, '-', client_ip())
                conn.commit()
                flash_ok('班次模板 %s 已删除' % code)
            elif action == 'rule_save':
                sc = (request.form.get('station_code') or '').strip()
                eff = (request.form.get('effective_from') or '').strip() or today.isoformat()
                if not sc:
                    flash_err('请选择站点')
                else:
                    wds = [(request.form.get('wd_%d' % i) or 'OFF').strip() or 'OFF' for i in range(7)]
                    conn.execute('''INSERT INTO shift_rules(station_code,effective_from,wd_0,wd_1,wd_2,wd_3,wd_4,wd_5,wd_6,note)
                                    VALUES(?,?,?,?,?,?,?,?,?,?)''',
                                 (sc, eff, wds[0], wds[1], wds[2], wds[3], wds[4], wds[5], wds[6],
                                  (request.form.get('rule_note') or '').strip()))
                    core.audit(conn, g.user['username'], '保存站点班次规则', sc, eff, client_ip())
                    conn.commit()
                    flash_ok('站点 %s 班次规则已保存（%s 起生效）' % (sc, eff))
            elif action == 'rule_del':
                rid = _int(request.form.get('rid'))
                if rid:
                    conn.execute('DELETE FROM shift_rules WHERE id=?', (rid,))
                    core.audit(conn, g.user['username'], '删除站点班次规则', '规则 #%d' % rid, '-', client_ip())
                    conn.commit()
                    flash_ok('班次规则已删除')
            elif action == 'exception_save':
                plan_date = (request.form.get('plan_date') or '').strip()
                sc = (request.form.get('station_code') or '').strip()
                shift_code = (request.form.get('shift_code') or '').strip()
                note = (request.form.get('note') or '').strip()
                if not plan_date:
                    flash_err('请选择日期')
                else:
                    if shift_code == 'OFF':
                        periods = []
                    elif shift_code == '':
                        periods = _parse_periods(request.form, 'x')
                    else:
                        periods = core.shift_template_periods(conn, shift_code)
                    conn.execute('INSERT INTO shift_exceptions(plan_date,station_code,shift_code,periods,note) VALUES(?,?,?,?,?)',
                                 (plan_date, sc, shift_code, json.dumps(periods, ensure_ascii=False), note))
                    core.audit(conn, g.user['username'], '保存班次例外', (sc or '全厂'), '%s %s' % (plan_date, shift_code or '自定义'), client_ip())
                    conn.commit()
                    flash_ok('例外已保存：%s %s' % (plan_date, sc or '全厂'))
            y = _int(request.form.get('year')) or today.year
            m = _int(request.form.get('month')) or today.month
            return redirect('/admin/prod-plan?year=%d&month=%d' % (y, m))

        year = _int(request.args.get('year')) or today.year
        month = _int(request.args.get('month')) or today.month
        year = max(2000, min(2100, year))
        month = max(1, min(12, month))
        ndays = calendar.monthrange(year, month)[1]
        stations = conn.execute('SELECT * FROM stations ORDER BY code').fetchall()
        tpls = conn.execute('SELECT * FROM shift_templates ORDER BY code').fetchall()
        tpl_map = {t['code']: {'name': t['name'], 'color': t['color'] or '#dbeafe', 'periods': json.loads(t['periods'] or '[]')}
                   for t in tpls}
        rules = conn.execute('SELECT * FROM shift_rules ORDER BY station_code, effective_from DESC, id DESC').fetchall()
        rules_by_station = {}
        for r in rules:
            rules_by_station.setdefault(r['station_code'], []).append(r)
        exs = conn.execute('SELECT * FROM shift_exceptions ORDER BY plan_date DESC, id DESC').fetchall()
        ex_map = {}
        for e in exs:
            ex_map.setdefault((e['plan_date'], e['station_code'] or ''), e)
        days = []
        for dd in range(1, ndays + 1):
            d = date(year, month, dd)
            days.append({'day': dd, 'date': d.isoformat(), 'wk': '一二三四五六日'[d.weekday()],
                         'weekend': d.weekday() >= 5, 'today': d == today})
        rows = []
        for st in stations:
            cells = [_cell_for(conn, ex_map, rules_by_station, tpl_map, st['code'], date(year, month, dd))
                     for dd in range(1, ndays + 1)]
            rows.append({'code': st['code'], 'name': st['name'], 'cells': cells})
        rules_v = []
        tpl_names = ['DAY', 'DAY_SHORT', 'NIGHT', 'NIGHT_SHORT']
        for r in rules:
            wds = ['休息' if (r['wd_%d' % i] or 'OFF') == 'OFF' else (r['wd_%d' % i]) for i in range(7)]
            rules_v.append({'id': r['id'], 'station_code': r['station_code'], 'effective_from': r['effective_from'], 'wds': wds})
        prev_m = month - 1 if month > 1 else 12
        prev_y = year if month > 1 else year - 1
        next_m = month + 1 if month < 12 else 1
        next_y = year if month < 12 else year + 1
        exs_v = []
        for e in exs[:200]:
            try:
                pv = _fmt_periods(json.loads(e['periods'] or '[]'))
            except Exception:
                pv = '-'
            exs_v.append({'plan_date': e['plan_date'], 'station_code': e['station_code'] or '全厂',
                          'shift': e['shift_code'] or ('自定义 ' + pv if pv != '-' else '停产'), 'note': e['note'] or ''})
        plan_on = core.state_get(conn, 'prod_plan_enabled', '1') != '0'
        tpls_v = [{'code': t['code'], 'name': t['name'], 'periods': tpl_map[t['code']]['periods'],
                   'periods_txt': _fmt_periods(tpl_map[t['code']]['periods']), 'color': t['color'] or '#dbeafe',
                   'active': t['active']} for t in tpls]
        return render_template('admin/prod_plan.html', year=year, month=month, days=days, rows=rows, tpls=tpls_v,
                               legend=[{'code': t['code'], 'name': t['name'], 'color': t['color']} for t in tpls_v],
                               tpls_json=json.dumps([{'code': t['code'], 'periods': t['periods']} for t in tpls_v], ensure_ascii=False),
                               rules=rules_v, exs=exs_v, plan_on=plan_on, stations=stations,
                               template_codes=tpl_names, prev=(prev_y, prev_m), next=(next_y, next_m),
                               today=today.isoformat())

    # ============================================================ 设备台账
    @app.route('/admin/devices', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_devices():
        conn = g.db
        if request.method == 'POST':
            code = (request.form.get('code') or '').strip()
            if not code:
                flash_err('设备编号必填')
                return redirect('/admin/devices')
            if conn.execute('SELECT 1 FROM devices WHERE code=?', (code,)).fetchone():
                flash_err('设备编号已存在：%s' % code)
                return redirect('/admin/devices')
            line_id = _int(request.form.get('line_id'))
            st_code = ''
            if line_id:
                st = conn.execute('SELECT code FROM stations WHERE line_id=? ORDER BY id LIMIT 1', (line_id,)).fetchone()
                st_code = st['code'] if st else ''
            conn.execute('INSERT INTO devices(code,name,line_id,station_code,owner_user_id,active) VALUES(?,?,?,?,?,?)',
                         (code, (request.form.get('name') or '').strip(), line_id, st_code,
                          _int(request.form.get('owner_user_id')), 1 if request.form.get('active') else 0))
            core.audit(conn, g.user['username'], '新增设备', code, '-', client_ip())
            conn.commit()
            flash_ok('设备 %s 已新增' % code)
            return redirect('/admin/devices')
        rows = conn.execute('''SELECT d.*, l.code AS line_code, l.name AS line_name, u.real_name AS owner_name
                               FROM devices d LEFT JOIN prod_lines l ON l.id=d.line_id LEFT JOIN users u ON u.id=d.owner_user_id
                               ORDER BY d.id''').fetchall()
        return render_template('admin/devices.html', rows=rows, lines=_line_opts(conn), users=_user_opts(conn))

    @app.route('/admin/device/<int:did>', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_device_edit(did):
        conn = g.db
        dv = conn.execute('SELECT * FROM devices WHERE id=?', (did,)).fetchone()
        if dv is None:
            return '<h3 style=\'font-family:sans-serif\'>404 设备不存在</h3>', 404
        if request.method == 'POST':
            conn.execute('UPDATE devices SET name=?, line_id=?, station_code=?, owner_user_id=?, active=? WHERE id=?',
                         ((request.form.get('name') or '').strip(), _int(request.form.get('line_id')),
                          (request.form.get('station_code') or '').strip(), _int(request.form.get('owner_user_id')),
                          1 if request.form.get('active') else 0, did))
            core.audit(conn, g.user['username'], '保存设备', dv['code'], '-', client_ip())
            conn.commit()
            flash_ok('设备已保存')
            return redirect('/admin/devices')
        return render_template('admin/device_edit.html', dv=dv, lines=_line_opts(conn), users=_user_opts(conn),
                               stations=conn.execute('SELECT * FROM stations ORDER BY line_id, id').fetchall())

    @app.route('/admin/device/<int:did>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_device_delete(did):
        conn = g.db
        dv = conn.execute('SELECT * FROM devices WHERE id=?', (did,)).fetchone()
        if dv:
            conn.execute('DELETE FROM devices WHERE id=?', (did,))
            core.audit(conn, g.user['username'], '删除设备', dv['code'], '-', client_ip())
            conn.commit()
            flash_ok('设备 %s 已删除' % dv['code'])
        return redirect('/admin/devices')

    # ============================================================ 呼叫类型
    @app.route('/admin/call-types', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_call_types():
        conn = g.db
        if request.method == 'POST':
            action = request.form.get('action', 'add')
            if action == 'add':
                name = (request.form.get('name') or '').strip()
                if name:
                    conn.execute('INSERT INTO call_types(name,sort_order,active) VALUES(?,?,?)',
                                 (name, _int(request.form.get('sort_order')) or 0, 1 if request.form.get('active') else 0))
                    core.audit(conn, g.user['username'], '新增呼叫类型', name, '-', client_ip())
                    conn.commit()
                    flash_ok('呼叫类型「%s」已新增' % name)
            elif action == 'update':
                cid = _int(request.form.get('id'))
                name = (request.form.get('name') or '').strip()
                old = conn.execute('SELECT * FROM call_types WHERE id=?', (cid,)).fetchone() if cid else None
                if cid and old and name:
                    conn.execute('UPDATE call_types SET name=?, sort_order=?, active=? WHERE id=?',
                                 (name, _int(request.form.get('sort_order')) or 0, 1 if request.form.get('active') else 0, cid))
                    if old['name'] != name:
                        conn.execute('UPDATE andon_tickets SET call_type=? WHERE call_type=?', (name, old['name']))
                        conn.execute('UPDATE downtime_slices SET reason=? WHERE source=? AND reason=?', (name, 'andon', old['name']))
                    core.audit(conn, g.user['username'], '保存呼叫类型', name, '-', client_ip())
                    conn.commit()
                    flash_ok('呼叫类型「%s」已保存' % name)
            elif action == 'delete':
                cid = _int(request.form.get('id'))
                row = conn.execute('SELECT * FROM call_types WHERE id=?', (cid,)).fetchone() if cid else None
                if row:
                    used = conn.execute('SELECT COUNT(*) AS n FROM andon_tickets WHERE call_type=?', (row['name'],)).fetchone()['n']
                    if used:
                        conn.execute('UPDATE call_types SET active=0 WHERE id=?', (cid,))
                        msg = '该类型已被 %d 个工单使用，已改为停用' % used
                        act = '停用呼叫类型'
                    else:
                        conn.execute('DELETE FROM call_types WHERE id=?', (cid,))
                        msg = '呼叫类型「%s」已删除' % row['name']
                        act = '删除呼叫类型'
                    core.audit(conn, g.user['username'], act, row['name'], '-', client_ip())
                    conn.commit()
                    flash_ok(msg)
            return redirect('/admin/call-types')
        rows = conn.execute('SELECT * FROM call_types ORDER BY sort_order, id').fetchall()
        return render_template('admin/call_types.html', rows=rows)

    # ============================================================ 组织架构
    def _org_tree(conn):
        rows = conn.execute('SELECT * FROM org_units').fetchall()
        users = {u['id']: u for u in conn.execute('SELECT * FROM users').fetchall()}
        children = {}
        ids = set()
        for o in rows:
            ids.add(o['id'])
        for o in rows:
            pid = o['parent_id'] if o['parent_id'] in ids else None
            children.setdefault(pid, []).append(o)
        for lst in children.values():
            lst.sort(key=lambda r: ((r['sort_order'] or 0), r['id']))
        out = []

        def walk(pid, depth):
            for o in children.get(pid, []):
                leader = users.get(o['leader_user_id'])
                depth_pad = 18 * depth
                prefix = '└ ' if depth > 0 else ''
                out.append({'id': o['id'], 'name': prefix + o['name'], 'code': o['code'],
                            'label': (prefix + o['name']) if depth else o['name'],
                            'leader_name': leader['real_name'] if leader else '-',
                            'members': 0, 'active': o['active'], 'depth': depth,
                            'left_plain': depth_pad, 'left': depth_pad + (14 if depth > 0 else 0)})
                walk(o['id'], depth + 1)
        walk(None, 0)
        # 成员数
        for item in out:
            item['members'] = conn.execute('SELECT COUNT(*) AS n FROM users WHERE org_unit_id=?', (item['id'],)).fetchone()['n']
        return out

    def _org_select(conn, exclude_id=None):
        rows = conn.execute('SELECT * FROM org_units ORDER BY id').fetchall()
        by_id = {r['id']: r for r in rows}
        out = []
        for r in rows:
            if exclude_id and r['id'] == exclude_id:
                continue
            depth = 0
            pid = r['parent_id']
            while pid and pid in by_id and depth < 20:
                depth += 1
                pid = by_id[pid]['parent_id']
            out.append({'id': r['id'], 'name': r['name'], 'depth': depth})
        return out

    @app.route('/admin/org', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_org():
        conn = g.db
        if request.method == 'POST':
            name = (request.form.get('name') or '').strip()
            if not name:
                flash_err('组织名称必填')
                return redirect('/admin/org')
            conn.execute('INSERT INTO org_units(name,code,parent_id,leader_user_id,sort_order,active) VALUES(?,?,?,?,?,?)',
                         (name, (request.form.get('code') or '').strip(), _int(request.form.get('parent_id')),
                          _int(request.form.get('leader_user_id')), _int(request.form.get('sort_order')) or 0,
                          1 if request.form.get('active') else 0))
            core.audit(conn, g.user['username'], '新增组织', name, '-', client_ip())
            conn.commit()
            flash_ok('组织「%s」已新增' % name)
            return redirect('/admin/org')
        tree = _org_tree(conn)
        # 新增组织表单的「上级组织」按组织树顺序展示（根 → 子），并带层级缩进
        orgs_tree = [{'id': it['id'], 'name': (it['name'][2:] if it['name'].startswith('└ ') else it['name']),
                      'depth': it['depth']} for it in tree]
        return render_template('admin/org.html', tree=tree, orgs=orgs_tree, users=_user_opts(conn))

    @app.route('/admin/org/<int:oid>/edit', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_org_edit(oid):
        conn = g.db
        o = conn.execute('SELECT * FROM org_units WHERE id=?', (oid,)).fetchone()
        if o is None:
            return '<h3 style=\'font-family:sans-serif\'>404 组织不存在</h3>', 404
        if request.method == 'POST':
            conn.execute('UPDATE org_units SET name=?, code=?, parent_id=?, leader_user_id=?, sort_order=?, active=? WHERE id=?',
                         ((request.form.get('name') or o['name']).strip(), (request.form.get('code') or '').strip(),
                          _int(request.form.get('parent_id')), _int(request.form.get('leader_user_id')),
                          _int(request.form.get('sort_order')) or 0, 1 if request.form.get('active') else 0, oid))
            core.audit(conn, g.user['username'], '保存组织', o['name'], '-', client_ip())
            conn.commit()
            flash_ok('组织已保存')
            return redirect('/admin/org')
        # 路径
        by_id = {r['id']: r for r in conn.execute('SELECT * FROM org_units').fetchall()}
        path = []
        cur = o
        seen = set()
        while cur is not None and cur['id'] not in seen:
            seen.add(cur['id'])
            path.append(cur['name'])
            cur = by_id.get(cur['parent_id'])
        path_txt = ' / '.join(reversed(path))
        return render_template('admin/org_edit.html', o=o, orgs=_org_select(conn, exclude_id=oid), users=_user_opts(conn),
                               path_txt=path_txt)

    @app.route('/admin/org/<int:oid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_org_delete(oid):
        conn = g.db
        o = conn.execute('SELECT * FROM org_units WHERE id=?', (oid,)).fetchone()
        if o:
            conn.execute('UPDATE org_units SET parent_id=NULL WHERE parent_id=?', (oid,))
            conn.execute('UPDATE users SET org_unit_id=NULL WHERE org_unit_id=?', (oid,))
            conn.execute('DELETE FROM org_units WHERE id=?', (oid,))
            core.audit(conn, g.user['username'], '删除组织', o['name'], '-', client_ip())
            conn.commit()
            flash_ok('组织「%s」已删除' % o['name'])
        return redirect('/admin/org')

    # ============================================================ 用户管理
    @app.route('/admin/users', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_users():
        conn = g.db
        if request.method == 'POST':
            username = (request.form.get('username') or '').strip()
            if not username:
                flash_err('账号必填')
                return redirect('/admin/users')
            if conn.execute('SELECT 1 FROM users WHERE username=?', (username,)).fetchone():
                flash_err('账号已存在：%s' % username)
                return redirect('/admin/users')
            pwd = (request.form.get('password') or '').strip() or '123456'
            cur = conn.execute('''INSERT INTO users(username,password_hash,real_name,dept,phone,email,wecom_account,
                                  org_unit_id,leader_id,active,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)''',
                               (username, generate_password_hash(pwd), (request.form.get('real_name') or '').strip(),
                                (request.form.get('dept') or '').strip(), (request.form.get('phone') or '').strip(),
                                (request.form.get('email') or '').strip(), (request.form.get('wecom_account') or '').strip(),
                                _int(request.form.get('org_unit_id')), _int(request.form.get('leader_id')),
                                1 if request.form.get('active') else 0, core.now_str()))
            uid = cur.lastrowid
            for rid in request.form.getlist('role_ids'):
                rid_i = _int(rid)
                if rid_i:
                    conn.execute('INSERT OR IGNORE INTO user_roles(user_id,role_id) VALUES(?,?)', (uid, rid_i))
            core.audit(conn, g.user['username'], '新增用户', username, '-', client_ip())
            conn.commit()
            flash_ok('用户「%s」已新增（初始密码：%s）' % (username, pwd))
            return redirect('/admin/users')
        rows = conn.execute('''SELECT u.*, o.name AS org_name FROM users u LEFT JOIN org_units o ON o.id=u.org_unit_id
                               ORDER BY u.id''').fetchall()
        roles = {r['id']: r for r in conn.execute('SELECT * FROM roles').fetchall()}
        ur = {}
        for r in conn.execute('SELECT ur.user_id, ur.role_id FROM user_roles ur').fetchall():
            ur.setdefault(r['user_id'], []).append(r['role_id'])
        users_v = []
        for u in rows:
            d = dict(u)
            d['org_label'] = u['org_name'] or u['dept'] or ''
            d['roles'] = [roles[rid]['name'] for rid in ur.get(u['id'], []) if rid in roles]
            users_v.append(d)
        return render_template('admin/users.html', users=users_v, orgs=_org_select(conn), user_opts=_user_opts(conn),
                               roles=conn.execute('SELECT * FROM roles ORDER BY id').fetchall())

    @app.route('/admin/user/<int:uid>', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_user_edit(uid):
        conn = g.db
        u = conn.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
        if u is None:
            return '<h3 style=\'font-family:sans-serif\'>404 用户不存在</h3>', 404
        if request.method == 'POST':
            sets = ['real_name=?', 'dept=?', 'phone=?', 'email=?', 'wecom_account=?', 'org_unit_id=?', 'leader_id=?', 'active=?']
            args = [(request.form.get('real_name') or '').strip(), (request.form.get('dept') or '').strip(),
                    (request.form.get('phone') or '').strip(), (request.form.get('email') or '').strip(),
                    (request.form.get('wecom_account') or '').strip(), _int(request.form.get('org_unit_id')),
                    _int(request.form.get('leader_id')), 1 if request.form.get('active') else 0]
            pwd = (request.form.get('password') or '').strip()
            if pwd:
                sets.append('password_hash=?')
                args.append(generate_password_hash(pwd))
            args.append(uid)
            conn.execute('UPDATE users SET ' + ', '.join(sets) + ' WHERE id=?', args)
            conn.execute('DELETE FROM user_roles WHERE user_id=?', (uid,))
            for rid in request.form.getlist('role_ids'):
                rid_i = _int(rid)
                if rid_i:
                    conn.execute('INSERT OR IGNORE INTO user_roles(user_id,role_id) VALUES(?,?)', (uid, rid_i))
            core.audit(conn, g.user['username'], '保存用户', u['username'], '-', client_ip())
            conn.commit()
            flash_ok('用户「%s」已保存' % u['username'])
            return redirect('/admin/users')
        my_roles = {r['role_id'] for r in conn.execute('SELECT role_id FROM user_roles WHERE user_id=?', (uid,)).fetchall()}
        return render_template('admin/user_edit.html', u=u, orgs=_org_select(conn),
                               user_opts=[x for x in _user_opts(conn) if x['id'] != uid],
                               roles=conn.execute('SELECT * FROM roles ORDER BY id').fetchall(), my_roles=my_roles)

    # ============================================================ 角色与权限
    @app.route('/admin/roles', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_roles():
        conn = g.db
        if request.method == 'POST':
            name = (request.form.get('name') or '').strip()
            desc = (request.form.get('description') or '').strip()
            perms = request.form.getlist('permissions')
            if not name:
                flash_err('角色名称必填')
                return redirect('/admin/roles')
            nid = (conn.execute('SELECT COALESCE(MAX(id), 0) AS n FROM roles').fetchone()['n']) + 1
            conn.execute('INSERT INTO roles(id,name,description,permissions) VALUES(?,?,?,?)',
                         (nid, name, desc, ','.join(perms)))
            core.audit(conn, g.user['username'], '新增角色', name, ','.join(perms), client_ip())
            conn.commit()
            flash_ok('角色「%s」已创建' % name)
            return redirect('/admin/roles')
        roles = conn.execute('SELECT * FROM roles ORDER BY id').fetchall()
        flat_perms = []
        for gi, (gname, items) in enumerate(PERM_GROUPS):
            for p in items:
                flat_perms.append({'perm': p[0], 'name': p[1], 'desc': p[2], 'group': gi, 'super': p[0] == 'admin'})
        return render_template('admin/roles.html', roles=roles, perm_groups=PERM_GROUPS, flat_perms=flat_perms)

    @app.route('/admin/role/<int:rid>', methods=['POST'])
    @perm_required('admin')
    def admin_role_save(rid):
        conn = g.db
        role = conn.execute('SELECT * FROM roles WHERE id=?', (rid,)).fetchone()
        if role is None:
            return '<h3 style=\'font-family:sans-serif\'>404 角色不存在</h3>', 404
        perms = request.form.getlist('permissions')
        desc = (request.form.get('description') or '').strip()
        conn.execute('UPDATE roles SET permissions=?, description=? WHERE id=?', (','.join(perms), desc, rid))
        core.audit(conn, g.user['username'], '保存角色权限', role['name'], ','.join(perms) or '-', client_ip())
        conn.commit()
        return ('', 200)

    @app.route('/admin/role/<int:rid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_role_delete(rid):
        conn = g.db
        role = conn.execute('SELECT * FROM roles WHERE id=?', (rid,)).fetchone()
        if role:
            conn.execute('DELETE FROM roles WHERE id=?', (rid,))
            conn.execute('DELETE FROM user_roles WHERE role_id=?', (rid,))
            core.audit(conn, g.user['username'], '删除角色', role['name'], '-', client_ip())
            conn.commit()
            return ('', 200)
        return ('', 404)

    # ============================================================ 系统配置
    @app.route('/admin/config', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_config():
        conn = g.db
        if request.method == 'POST':
            n = 0
            for k in list(request.form.keys()):
                if k.startswith('cfg_'):
                    core.cfg_set(conn, k[4:], request.form.get(k, ''))
                    n += 1
            nk = (request.form.get('new_key') or '').strip()
            if nk:
                core.cfg_set(conn, nk, request.form.get('new_value', ''))
                n += 1
            core.audit(conn, g.user['username'], '保存系统配置', '%d 项参数' % n, '-', client_ip())
            conn.commit()
            flash_ok('系统配置已保存（%d 项）' % n)
            return redirect('/admin/config')
        rows = conn.execute('SELECT key, value FROM sys_config ORDER BY key').fetchall()
        cfg = [{'key': r['key'], 'value': r['value'], 'desc': CONFIG_DESC.get(r['key'], '')} for r in rows]
        return render_template('admin/config.html', cfg=cfg)

    # ============================================================ 通知测试
    def _notify_ctx(conn, t, scene, receiver):
        d = conn.execute('SELECT * FROM devices WHERE code=?', (t['device_code'],)).fetchone() if t['device_code'] else None
        base = core.base_limits(conn)
        f = core.priority_factor(conn, t['priority'])
        lim_key = {'new': 'accept_overdue', 'accept_overdue': 'accept_overdue',
                   'handle_overdue': 'handle_overdue', 'close_overdue': 'close_overdue'}.get(scene, 'accept_overdue')
        lim = base[lim_key] * f
        base_url = core.cfg_get(conn, 'base_url', '') or request.host_url.rstrip('/')
        if core.cfg_get(conn, 'wecom_entry_sign', '1') == '1':
            link = views_andon.build_go_link(conn, t['ticket_no'], receiver)
        else:
            link = '%s/m/andon/%d' % (base_url.rstrip('/'), t['id'])
        mins = int(round(views_andon.ticket_minutes(t)))
        mode = core.cfg_get(conn, 'wecom_mode', 'webhook')
        mention = ('<@%s>' % receiver) if (mode == 'webhook' and receiver) else ''
        return {
            'ticket_no': t['ticket_no'], 'station': t['line_code'], 'device': t['device_code'] or '-',
            'call_type': t['call_type'], 'description': t['description'], 'caller': t['caller'],
            'callee': t['callee_name'], 'handler': t['handler_name'] or t['callee_name'],
            'priority_cn': core.PRIORITY_LABEL.get(t['priority'], t['priority']),
            'status_cn': core.ANDON_STATUS.get(t['status'], t['status']),
            'created_at': (t['created_at'] or '')[:16], 'minutes': mins, 'limit': '%g' % lim,
            'link': link, 'pc_link': '%s/andon/%d' % (base_url.rstrip('/'), t['id']), 'mention': mention,
        }

    def _tpl_for(conn, scene):
        tpl = core.tpl_get(conn, 'wecom_tpl_' + scene, '') or core.tpl_get(conn, 'tpl_' + scene, '')
        title = core.tpl_get(conn, 'wecom_title_' + scene, '')
        return tpl, title

    @app.route('/admin/notify-test', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_notify_test():
        conn = g.db
        tickets = conn.execute('SELECT * FROM andon_tickets ORDER BY created_at DESC, id DESC').fetchall()
        users = conn.execute('SELECT * FROM users ORDER BY username').fetchall()
        action = request.form.get('action', '') if request.method == 'POST' else ''
        scene = request.form.get('scene') or (request.values.get('scene') or 'new')
        if scene not in dict(SCENE_LIST):
            scene = 'new'
        tid = _int(request.values.get('ticket_id'))
        if not tid and tickets:
            tid = tickets[0]['id']
        t = conn.execute('SELECT * FROM andon_tickets WHERE id=?', (tid,)).fetchone() if tid else None
        receiver = request.values.get('receiver')
        if receiver is None:
            receiver = (t['callee_name'] if t else '') or ''
        info_msg = ''
        payload = None
        if action == 'save_tpl':
            saved = 0
            for key in request.form.keys():
                if key.startswith('tpl_') or key.startswith('wecom_tpl_') or key.startswith('wecom_title_'):
                    conn.execute('INSERT OR REPLACE INTO notify_templates(key,value) VALUES(?,?)', (key, request.form.get(key, '')))
                    saved += 1
            core.audit(conn, g.user['username'], '保存通知模板', '%d 项' % saved, '-', client_ip())
            conn.commit()
            flash_ok('通知模板已保存（%d 项），立即生效' % saved)
            return redirect('/admin/notify-test?scene=%s&ticket_id=%s&receiver=%s' % (scene, tid or '', quote(receiver or '')))
        ctx = _notify_ctx(conn, t, scene, receiver) if t else {}
        tpl, title = _tpl_for(conn, scene)
        content = core.render_tpl(tpl, ctx) if (tpl and t) else ''
        if action == 'send':
            scene_cn = dict(SCENE_LIST)[scene].split(' (')[0]
            core.notify(conn, '通知测试·' + scene_cn, receiver, content, andon_id=t['id'] if t else None)
            core.audit(conn, g.user['username'], '发送通知测试', t['ticket_no'] if t else '-',
                       '收件人 %s（本地通知桩，仅写通知日志，未真实外发）' % receiver, client_ip())
            conn.commit()
            info_msg = '已生成测试通知并写入本地通知日志（收件人 %s）。本地复刻版为通知桩：不发起任何真实企微/邮件外发。' % (receiver or '-')
            flash_ok(info_msg)
        elif action == 'check':
            info_msg = ('本地通知桩模式：当前配置 wecom_mode=%s、base_url=%s，发送动作仅写入本地通知日志，不请求企业微信或 SMTP 服务器。'
                        % (core.cfg_get(conn, 'wecom_mode', ''), core.cfg_get(conn, 'base_url', '')))
            flash_ok(info_msg)
        elif action == 'payload':
            payload = json.dumps({'scene': scene, 'template_title': title, 'receiver': receiver,
                                  'context': ctx, 'content': content, 'delivery': 'local_stub（不真实外发）'},
                                 ensure_ascii=False, indent=2)
        # 配置体检
        mode = core.cfg_get(conn, 'wecom_mode', 'webhook')
        checks = []
        for label, key, disp in [('发送模式 wecom_mode', 'wecom_mode', None), ('系统访问地址 base_url', 'base_url', None),
                                 ('H5 签名直达 wecom_entry_sign', 'wecom_entry_sign', None),
                                 ('链接有效期(小时) wecom_link_ttl_hours', 'wecom_link_ttl_hours', None),
                                 ('发起通道 channel_new', 'channel_new', None),
                                 ('群机器人 Webhook wecom_webhook', 'wecom_webhook', 'mask')]:
            v = core.cfg_get(conn, key, '')
            if disp == 'mask':
                shown = '已配置' if v else '未配置'
                ok = bool(v) or mode != 'webhook'
            else:
                shown = v
                ok = bool(v)
            checks.append({'label': label, 'value': shown, 'ok': ok})
        # 绑定体检
        bound = 0
        demo = 0
        unbound = 0
        bind_rows = []
        names = {}
        for u in users:
            wa = (u['wecom_account'] or '').strip()
            if not wa:
                st = '未绑定'; unbound += 1
            elif u['username'] == 'admin' or wa == 'admin_hrms':
                st = '演示值'; demo += 1
                names[u['real_name']] = names.get(u['real_name'], 0) + 1
            else:
                st = '已绑定'; bound += 1
                names[u['real_name']] = names.get(u['real_name'], 0) + 1
            bind_rows.append({'id': u['id'], 'username': u['username'], 'real_name': u['real_name'],
                              'dept': u['dept'], 'wecom_account': wa, 'status': st})
        dup_groups = sum(1 for v in names.values() if v > 1)
        tpls = {k: core.tpl_get(conn, k, '') for k in
                ['tpl_new', 'tpl_accept_overdue', 'tpl_handle_overdue', 'tpl_close_overdue',
                 'wecom_tpl_new', 'wecom_tpl_accept_overdue', 'wecom_tpl_handle_overdue', 'wecom_tpl_close_overdue',
                 'wecom_title_new', 'wecom_title_accept_overdue', 'wecom_title_handle_overdue', 'wecom_title_close_overdue']}
        logs = conn.execute('SELECT * FROM notify_logs ORDER BY created_at DESC, id ASC LIMIT 8').fetchall()
        scene_cn = dict(SCENE_LIST)[scene].split(' (')[0]
        return render_template('admin/notify_test.html', tickets=tickets, users=users, scenes=SCENE_LIST,
                               template_scenes=TEMPLATE_SCENES, scene=scene, scene_cn=scene_cn, tid=tid, t=t,
                               receiver=receiver, content=content, checks=checks, mode_cn=('群机器人（发群 + @ 联系人）' if mode == 'webhook' else '自建应用（定向推送）'),
                               bind_rows=bind_rows, bound=bound, demo=demo, unbound=unbound, dup_groups=dup_groups,
                               total_users=len(users), link=ctx.get('link', '') if ctx else '', payload=payload,
                               tpls=tpls, logs=[{'time': (l['created_at'] or '')[5:16], 'channel': l['channel'], 'scene': l['scene'],
                                                 'receiver': l['receiver'], 'result': l['result'],
                                                 'content': l['content'] or ''}
                                                for l in logs],
                               base_url=core.cfg_get(conn, 'base_url', ''))

    # ============================================================ 基础资料：停机分类 / 产线 / 料号 / 班组
    @app.route('/admin/basic/categories', methods=['GET', 'POST'])
    @app.route('/admin/basic/categories/<int:cid>/edit', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_basic_categories(cid=None):
        conn = g.db
        edit_row = None
        if cid is not None:
            edit_row = conn.execute('SELECT * FROM downtime_categories WHERE id=?', (cid,)).fetchone()
            if edit_row is None:
                return '<h3 style=\'font-family:sans-serif\'>404 分类不存在</h3>', 404
        if request.method == 'POST':
            big = (request.form.get('big_class') or '').strip()
            name = (request.form.get('name') or '').strip()
            sort_order = _int(request.form.get('sort_order')) or 0
            if not name:
                flash_err('小类名称必填')
                return redirect(request.full_path)
            if cid is not None:
                conn.execute('UPDATE downtime_categories SET big_class=?, name=?, sort_order=? WHERE id=?', (big, name, sort_order, cid))
                core.audit(conn, g.user['username'], '保存停机分类', name, big, client_ip())
                conn.commit()
                flash_ok('停机分类已保存')
                return redirect('/admin/basic/categories')
            conn.execute('INSERT INTO downtime_categories(big_class,name,sort_order) VALUES(?,?,?)', (big, name, sort_order))
            core.audit(conn, g.user['username'], '新增停机分类', name, big, client_ip())
            conn.commit()
            flash_ok('停机分类「%s」已新增' % name)
            return redirect('/admin/basic/categories')
        rows = conn.execute('SELECT * FROM downtime_categories ORDER BY id DESC').fetchall()
        return render_template('admin/basic_categories.html', rows=rows, edit_row=edit_row)

    @app.route('/admin/basic/categories/<int:cid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_basic_categories_delete(cid):
        conn = g.db
        row = conn.execute('SELECT * FROM downtime_categories WHERE id=?', (cid,)).fetchone()
        if row:
            conn.execute('DELETE FROM downtime_categories WHERE id=?', (cid,))
            core.audit(conn, g.user['username'], '删除停机分类', row['name'], row['big_class'], client_ip())
            conn.commit()
            flash_ok('停机分类已删除')
        return redirect('/admin/basic/categories')

    @app.route('/admin/basic/lines', methods=['GET', 'POST'])
    @app.route('/admin/basic/lines/<int:lid>/edit', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_basic_lines(lid=None):
        conn = g.db
        edit_row = None
        if lid is not None:
            edit_row = conn.execute('SELECT * FROM prod_lines WHERE id=?', (lid,)).fetchone()
            if edit_row is None:
                return '<h3 style=\'font-family:sans-serif\'>404 产线不存在</h3>', 404
        if request.method == 'POST':
            code = (request.form.get('code') or '').strip()
            name = (request.form.get('name') or '').strip()
            if not code or not name:
                flash_err('产线编码与名称必填')
                return redirect(request.full_path)
            dup = conn.execute('SELECT 1 FROM prod_lines WHERE code=? AND id!=?', (code, lid or 0)).fetchone()
            if dup:
                flash_err('产线编码已存在：%s' % code)
                return redirect(request.full_path)
            args = (code, name, (request.form.get('workshop') or '').strip(), _int(request.form.get('owner_user_id')),
                    (request.form.get('owner') or '').strip())
            if lid is not None:
                conn.execute('UPDATE prod_lines SET code=?, name=?, workshop=?, owner_user_id=?, owner=? WHERE id=?', args + (lid,))
                core.audit(conn, g.user['username'], '保存产线', name, code, client_ip())
                conn.commit()
                flash_ok('产线已保存')
                return redirect('/admin/basic/lines')
            conn.execute('INSERT INTO prod_lines(code,name,workshop,owner_user_id,owner) VALUES(?,?,?,?,?)', args)
            core.audit(conn, g.user['username'], '新增产线', name, code, client_ip())
            conn.commit()
            flash_ok('产线「%s」已新增' % name)
            return redirect('/admin/basic/lines')
        rows = conn.execute('SELECT * FROM prod_lines ORDER BY id DESC').fetchall()
        users = {u['id']: u for u in _user_opts(conn)}
        return render_template('admin/basic_lines.html', rows=rows, edit_row=edit_row, users=users, user_opts=list(users.values()))

    @app.route('/admin/basic/lines/<int:lid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_basic_lines_delete(lid):
        conn = g.db
        row = conn.execute('SELECT * FROM prod_lines WHERE id=?', (lid,)).fetchone()
        if row:
            conn.execute('DELETE FROM prod_lines WHERE id=?', (lid,))
            core.audit(conn, g.user['username'], '删除产线', row['name'], row['code'], client_ip())
            conn.commit()
            flash_ok('产线已删除')
        return redirect('/admin/basic/lines')

    @app.route('/admin/basic/products', methods=['GET', 'POST'])
    @app.route('/admin/basic/products/<int:pid>/edit', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_basic_products(pid=None):
        conn = g.db
        edit_row = None
        if pid is not None:
            edit_row = conn.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
            if edit_row is None:
                return '<h3 style=\'font-family:sans-serif\'>404 料号不存在</h3>', 404
        if request.method == 'POST':
            code = (request.form.get('code') or '').strip()
            name = (request.form.get('name') or '').strip()
            wo = (request.form.get('work_order') or '').strip()
            if not code and not name:
                flash_err('料号与产品名称至少填写一项')
                return redirect(request.full_path)
            if pid is not None:
                conn.execute('UPDATE products SET code=?, name=?, work_order=? WHERE id=?', (code, name, wo, pid))
                core.audit(conn, g.user['username'], '保存料号', code or name, wo, client_ip())
                conn.commit()
                flash_ok('料号已保存')
                return redirect('/admin/basic/products')
            conn.execute('INSERT INTO products(code,name,work_order) VALUES(?,?,?)', (code, name, wo))
            core.audit(conn, g.user['username'], '新增料号', code or name, wo, client_ip())
            conn.commit()
            flash_ok('料号「%s」已新增' % (code or name))
            return redirect('/admin/basic/products')
        rows = conn.execute('SELECT * FROM products ORDER BY id DESC').fetchall()
        return render_template('admin/basic_products.html', rows=rows, edit_row=edit_row)

    @app.route('/admin/basic/products/<int:pid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_basic_products_delete(pid):
        conn = g.db
        row = conn.execute('SELECT * FROM products WHERE id=?', (pid,)).fetchone()
        if row:
            conn.execute('DELETE FROM products WHERE id=?', (pid,))
            core.audit(conn, g.user['username'], '删除料号', row['code'] or row['name'], '-', client_ip())
            conn.commit()
            flash_ok('料号已删除')
        return redirect('/admin/basic/products')

    @app.route('/admin/basic/teams', methods=['GET', 'POST'])
    @app.route('/admin/basic/teams/<int:tid>/edit', methods=['GET', 'POST'])
    @perm_required('admin')
    def admin_basic_teams(tid=None):
        conn = g.db
        edit_row = None
        if tid is not None:
            edit_row = conn.execute('SELECT * FROM teams WHERE id=?', (tid,)).fetchone()
            if edit_row is None:
                return '<h3 style=\'font-family:sans-serif\'>404 班组不存在</h3>', 404
        if request.method == 'POST':
            name = (request.form.get('name') or '').strip()
            dept = (request.form.get('dept') or '').strip()
            if not name:
                flash_err('班组名称必填')
                return redirect(request.full_path)
            if tid is not None:
                conn.execute('UPDATE teams SET name=?, dept=? WHERE id=?', (name, dept, tid))
                core.audit(conn, g.user['username'], '保存班组', name, dept, client_ip())
                conn.commit()
                flash_ok('班组已保存')
                return redirect('/admin/basic/teams')
            conn.execute('INSERT INTO teams(name,dept) VALUES(?,?)', (name, dept))
            core.audit(conn, g.user['username'], '新增班组', name, dept, client_ip())
            conn.commit()
            flash_ok('班组「%s」已新增' % name)
            return redirect('/admin/basic/teams')
        rows = conn.execute('SELECT * FROM teams ORDER BY id DESC').fetchall()
        return render_template('admin/basic_teams.html', rows=rows, edit_row=edit_row)

    @app.route('/admin/basic/teams/<int:tid>/delete', methods=['POST'])
    @perm_required('admin')
    def admin_basic_teams_delete(tid):
        conn = g.db
        row = conn.execute('SELECT * FROM teams WHERE id=?', (tid,)).fetchone()
        if row:
            conn.execute('DELETE FROM teams WHERE id=?', (tid,))
            core.audit(conn, g.user['username'], '删除班组', row['name'], '-', client_ip())
            conn.commit()
            flash_ok('班组已删除')
        return redirect('/admin/basic/teams')

    # ============================================================ 操作审计
    @app.route('/admin/logs')
    @perm_required('admin')
    def admin_logs():
        rows = g.db.execute('SELECT * FROM audit_logs ORDER BY created_at DESC, id DESC LIMIT 500').fetchall()
        return render_template('admin/logs.html', rows=rows)

    # ============================================================ 数据清洗同步
    def _load_sources(conn):
        try:
            data = json.loads(core.cfg_get(conn, 'clean_sources', '{}') or '{}')
        except Exception:
            data = {}
        if not isinstance(data, dict):
            data = {}
        data.setdefault('active', '')
        data.setdefault('slots', [])
        return data

    def _save_sources(conn, data):
        core.cfg_set(conn, 'clean_sources', json.dumps(data, ensure_ascii=False))

    def _get_slot(data, slot_id):
        for s in data['slots']:
            if s.get('id') == slot_id:
                return s
        return data['slots'][0] if data['slots'] else None

    SLOT_FIELDS = ['db_type', 'db_host', 'db_port', 'db_user', 'db_pass', 'db_name', 'db_url', 'slot_name', 'db_table',
                   'db_time_col', 'sync_interval_min', 'window_days', 'end_time_col', 'db_sql', 'station_map',
                   'status_map', 'db_station_code', 'odbc_driver', 'join_workorder', 'wo_start_table', 'wo_info_table',
                   'wo_start_key', 'wo_info_key', 'wo_order_col', 'wo_item_col', 'wo_order_source', 'max_fetch_rows',
                   'query_timeout_sec', 'nolock']

    def _sync_via_sqlite(conn, slot, limit, days, preview=False):
        cfg = slot.get('config') or {}
        path = (cfg.get('db_name') or '').strip()
        if not path and (cfg.get('db_url') or '').startswith('sqlite:///'):
            path = cfg['db_url'][len('sqlite:///'):]
        if path and not os.path.isabs(path):
            path = os.path.join(BASE_DIR, path)
        if not path or not os.path.exists(path):
            return None, '外部 sqlite 数据源文件不存在：%s' % (path or '(未配置 db_name)')
        table = (cfg.get('db_table') or '').strip()
        tcol = (cfg.get('db_time_col') or '').strip()
        if not table or not tcol:
            return None, '缺少表名称或时间列'
        try:
            interval = _int(cfg.get('sync_interval_min')) or 10
            wdays = _int(days) or _int(cfg.get('window_days')) or 0
            now = datetime.now()
            since = now - (timedelta(days=wdays) if wdays > 0 else timedelta(minutes=interval * 2))
            src = sqlite3.connect(path)
            src.row_factory = sqlite3.Row
            rows = src.execute('SELECT * FROM %s WHERE %s>=? AND %s<=?' % (table, tcol, tcol),
                               (since.strftime('%Y-%m-%d %H:%M:%S'), now.strftime('%Y-%m-%d %H:%M:%S'))).fetchall()
            src.close()
        except Exception as e:
            return None, '查询外部 sqlite 失败：%s' % e
        if limit and limit > 0:
            rows = rows[:limit]
        smap = {}
        for part in str(cfg.get('station_map') or '').split(','):
            if '=' in part:
                a, b = part.split('=', 1)
                smap[a.strip()] = b.strip()
        stmap = {}
        for part in str(cfg.get('status_map') or '').split(','):
            if '=' in part:
                a, b = part.split('=', 1)
                stmap[a.strip()] = b.strip()
        valid = added = skipped = 0
        for r in rows:
            d = dict(r)
            low = {k.lower(): v for k, v in d.items()}
            raw_st = str(low.get('workstationid', low.get('station_code', '')) or '')
            code = smap.get(raw_st, raw_st) or (cfg.get('db_station_code') or '')
            barcode = str(low.get('barcodeno', low.get('barcode', '')) or '')
            et = low.get('event_time') or d.get(tcol) or ''
            if isinstance(et, datetime):
                et = et.strftime('%Y-%m-%d %H:%M:%S')
            et = str(et)[:19]
            if not code or not et or not conn.execute('SELECT 1 FROM stations WHERE code=?', (code,)).fetchone():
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
                          '清洗同步', core.now_str()))
            added += 1
        return {'fetched': len(rows), 'valid': valid, 'added': added, 'skipped': skipped}, None

    @app.route('/data/clean', methods=['GET', 'POST'])
    @perm_required('data:clean')
    def data_clean():
        conn = g.db
        data = _load_sources(conn)
        if request.method == 'POST':
            action = request.form.get('action', '')
            slot_id = request.form.get('slot') or data.get('active') or (data['slots'][0]['id'] if data['slots'] else '')
            slot = _get_slot(data, slot_id)
            if action == 'add_slot':
                new_name = (request.form.get('new_name') or '').strip() or '新数据源'
                existing = {s.get('id') for s in data['slots']}
                n = 1
                while ('s%d' % n) in existing:
                    n += 1
                sid = 's%d' % n
                data['slots'].append({'id': sid, 'name': new_name, 'auto': False, 'last_sync_at': '',
                                      'config': {'db_type': 'mssql', 'db_port': '1433', 'sync_interval_min': '10',
                                                 'window_days': '0', 'max_fetch_rows': '50000', 'query_timeout_sec': '60',
                                                 'nolock': '1', 'join_workorder': '0'}})
                if not data.get('active'):
                    data['active'] = sid
                _save_sources(conn, data)
                core.audit(conn, g.user['username'], '新增清洗数据源', new_name, sid, client_ip())
                conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                             (core.now_str(), g.user['username'], '%s 新增数据源：%s' % (sid, new_name)))
                conn.commit()
                flash_ok('数据源「%s」已新增' % new_name)
                return redirect('/data/clean?slot=' + sid)
            if not slot:
                flash_err('当前没有可用的数据源')
                return redirect('/data/clean')
            if action == 'delete_slot':
                if len(data['slots']) <= 1:
                    flash_err('至少保留一个数据源')
                    return redirect('/data/clean?slot=' + slot['id'])
                data['slots'] = [s for s in data['slots'] if s.get('id') != slot['id']]
                if data.get('active') == slot['id']:
                    data['active'] = data['slots'][0]['id']
                _save_sources(conn, data)
                core.audit(conn, g.user['username'], '删除清洗数据源', slot['name'], slot['id'], client_ip())
                conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                             (core.now_str(), g.user['username'], '%s %s 已删除' % (slot['id'], slot['name'])))
                conn.commit()
                flash_ok('数据源「%s」已删除' % slot['name'])
                return redirect('/data/clean')
            if action == 'toggle_auto':
                slot['auto'] = not bool(slot.get('auto'))
                _save_sources(conn, data)
                state = '开启' if slot['auto'] else '关闭'
                core.audit(conn, g.user['username'], '切换自动同步', slot['id'], state, client_ip())
                conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                             (core.now_str(), g.user['username'], '%s %s' % (slot['id'], state)))
                conn.commit()
                flash_ok('数据源「%s」自动同步已%s' % (slot['name'], state))
                return redirect('/data/clean?slot=' + slot['id'])
            if action == 'save_config':
                cfg = slot.get('config') or {}
                for k in SLOT_FIELDS:
                    if k in ('join_workorder', 'nolock'):
                        cfg[k] = '1' if request.form.get(k) else '0'
                    else:
                        cfg[k] = (request.form.get(k) or '').strip()
                slot['config'] = cfg
                slot['name'] = cfg.get('slot_name') or slot.get('name') or '数据源'
                slot['auto'] = bool(request.form.get('auto'))
                _save_sources(conn, data)
                msg = '%s %s；自动同步%s' % (slot['id'], slot['name'], '开启' if slot['auto'] else '关闭')
                core.audit(conn, g.user['username'], '保存清洗数据源配置', slot['name'], msg, client_ip())
                conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                             (core.now_str(), g.user['username'], msg))
                conn.commit()
                flash_ok('数据源配置已保存')
                return redirect('/data/clean?slot=' + slot['id'])
            if action in ('preview', 'apply'):
                limit = _int(request.form.get('limit')) or 0
                days = _int(request.form.get('days')) or 0
                kind = '演练' if action == 'preview' else '正式同步'
                cfg = slot.get('config') or {}
                if (cfg.get('db_type') or '').lower() == 'sqlite':
                    res, err = _sync_via_sqlite(conn, slot, limit, days, preview=(action == 'preview'))
                else:
                    res, err = None, ('本地复刻版未安装 %s 数据库驱动（未包含独立脚本 data_clean_sync.py），无法连接外部数据源 %s:%s/%s'
                                      % (cfg.get('db_type') or '外部', cfg.get('db_host') or '-', cfg.get('db_port') or '-', cfg.get('db_name') or '-'))
                if err:
                    msg = '%s：拉取 0 / 有效 0 / 新增 0 / 跳过重复 0 / 失败：%s' % (kind, err)
                    conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                                 (core.now_str(), g.user['username'], msg))
                    core.audit(conn, g.user['username'], '数据清洗同步', slot['name'], msg, client_ip())
                    conn.commit()
                    flash_err(msg)
                    return redirect('/data/clean?slot=' + slot['id'])
                msg = '%s：拉取 %d / 有效 %d / 新增 %d / 跳过重复 %d' % (kind, res['fetched'], res['valid'], res['added'], res['skipped'])
                if action == 'apply':
                    slot['last_sync_at'] = core.now_str()
                    _save_sources(conn, data)
                    if res['added'] and core.cfg_get(conn, 'auto_analyze_on_import', '1') == '1':
                        sts = conn.execute('SELECT * FROM stations WHERE active=1 AND auto_detect=1').fetchall()
                        tmin = conn.execute('SELECT MIN(event_time) AS t FROM prod_flow_raw ORDER BY id DESC LIMIT 1').fetchone()
                        tr = conn.execute('SELECT event_time FROM prod_flow_raw ORDER BY id DESC LIMIT ?', (res['added'],)).fetchall()
                        if tr:
                            tmin = min(r['event_time'] for r in tr); tmax = max(r['event_time'] for r in tr)
                            n = core.auto_analyze_flows(conn, sts, tmin, tmax, '清洗同步', client_ip())
                            if n:
                                msg += ' / 自动停机 %d 条' % n
                conn.execute('INSERT INTO clean_logs(created_at,operator,message) VALUES(?,?,?)',
                             (core.now_str(), g.user['username'], msg))
                core.audit(conn, g.user['username'], '数据清洗同步', slot['name'], msg, client_ip())
                conn.commit()
                flash_ok(msg)
                return redirect('/data/clean?slot=' + slot['id'])
            return redirect('/data/clean')

        slot_id = request.args.get('slot') or data.get('active') or (data['slots'][0]['id'] if data['slots'] else '')
        slot = _get_slot(data, slot_id)
        if slot is None:
            return render_template('admin/data_clean.html', slot=None, slots=[])
        cfg = slot.get('config') or {}
        interval = _int(cfg.get('sync_interval_min')) or 10
        script = core.cfg_get(conn, 'clean_script', 'data_clean_sync.py')
        script_abs = os.path.join(BASE_DIR, script)
        script_ok = os.path.exists(script_abs)
        last_sync = slot.get('last_sync_at') or ''
        now = datetime.now()
        next_txt = '已开启，已到期，下次心跳立即执行'
        if last_sync:
            try:
                nxt = datetime.strptime(last_sync, '%Y-%m-%d %H:%M:%S') + timedelta(minutes=interval)
                if nxt > now:
                    next_txt = '预计 %s' % nxt.strftime('%Y-%m-%d %H:%M:%S')
            except Exception:
                pass
        else:
            next_txt = '等待首次心跳执行'
        wdays = _int(cfg.get('window_days')) or 0
        pull_txt = ('窗口覆盖 %d 天' % wdays) if wdays > 0 else ('同步频率 %d 分钟 × 2 = %d 分钟' % (interval, interval * 2))
        clean_limit = core.cfg_get(conn, 'clean_limit', '0')
        limit_txt = '不限' if clean_limit in ('', '0') else clean_limit + ' 行'
        total = conn.execute('SELECT COUNT(*) AS n FROM clean_logs').fetchone()['n']
        page, pages, offset, per_page = paginate(total, request.args.get('page'), request.args.get('per_page'))
        logs = conn.execute('SELECT * FROM clean_logs ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?',
                            (per_page, offset)).fetchall()
        return render_template('admin/data_clean.html', slot=slot, slots=data['slots'], cfg=cfg, interval=interval,
                               script=script, script_abs=script_abs, script_ok=script_ok, last_sync=last_sync,
                               next_txt=next_txt, pull_txt=pull_txt, limit_txt=limit_txt, clean_limit=clean_limit,
                               target_db=os.path.join(BASE_DIR, 'instance', 'hrms.sqlite'),
                               timeout=core.cfg_get(conn, 'clean_timeout', '120'),
                               total=total, page=page, pages=pages, per_page=per_page,
                               page_items=views_andon.page_window(page, pages), logs=logs, url=url_with)
