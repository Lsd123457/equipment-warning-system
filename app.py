# -*- coding: utf-8 -*-
"""HRMS 停机分析与安灯管理系统 —— 本地复刻版（Flask + SQLite）。"""
import os

from flask import Flask, g, request, session, redirect, render_template, flash
from werkzeug.security import check_password_hash

import core
import db
from web import has_perm, client_ip

BASE_DIR = os.path.dirname(os.path.abspath(__file__))


def create_app(db_path=None):
    app = Flask(__name__, template_folder='templates', static_folder='static')
    app.secret_key = 'hrms-local-replica-8f2c1d9a6b3e4f70'
    app.config['MAX_CONTENT_LENGTH'] = 64 * 1024 * 1024
    app.config['DB_PATH'] = db_path or db.DB_PATH
    app.jinja_env.trim_blocks = False
    app.jinja_env.lstrip_blocks = False

    # ------------------------------------------------------------ 请求钩子
    @app.before_request
    def _load_user():
        g.db = db.connect(app.config['DB_PATH'])
        g.user = None
        g.perms = set()
        uid = session.get('uid')
        if uid:
            u = g.db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
            if u is not None and u['active']:
                g.user = u
                g.perms = core.role_permissions(g.db, u['id'])
            else:
                session.clear()
        if request.endpoint in ('static', 'login', 'logout', 'm_go'):
            return None
        if request.endpoint is None:
            return None
        if g.user is None:
            nxt = request.full_path if request.query_string else request.path
            return redirect('/login?next=' + nxt)
        return None

    @app.teardown_request
    def _close_db(exc):
        conn = g.pop('db', None)
        if conn is not None:
            try:
                conn.commit()
            except Exception:
                pass
            conn.close()

    # ------------------------------------------------------------ 模板上下文与过滤器
    @app.context_processor
    def _inject():
        return {
            'user': g.get('user'),
            'perms': g.get('perms', set()),
            'can': has_perm,
            'SLICE_STATUS': core.SLICE_STATUS,
            'SLICE_STATUS_BADGE': core.SLICE_STATUS_BADGE,
            'SOURCE_LABEL': core.SOURCE_LABEL,
            'ANDON_STATUS': core.ANDON_STATUS,
            'ANDON_BADGE': core.ANDON_BADGE,
            'PRIORITY_LABEL': core.PRIORITY_LABEL,
        }

    app.add_template_filter(core.fmt_min1, 'min1')
    app.add_template_filter(core.fmt_min2, 'min2')

    # ------------------------------------------------------------ 登录 / 退出
    @app.route('/login', methods=['GET', 'POST'])
    def login():
        err = ''
        nxt = request.args.get('next') or request.form.get('next') or ''
        if request.method == 'POST':
            username = (request.form.get('username') or '').strip()
            password = request.form.get('password') or ''
            u = g.db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
            if u is None or not u['active'] or not check_password_hash(u['password_hash'], password):
                err = '账号或密码错误'
            else:
                session.clear()
                session['uid'] = u['id']
                core.audit(g.db, 'system', '登录', username, '-', client_ip())
                g.db.commit()
                target = nxt if (nxt and nxt.startswith('/') and not nxt.startswith('//')) else '/dashboard'
                return redirect(target)
        return render_template('login.html', err=err, nxt=nxt)

    @app.route('/logout')
    def logout():
        if g.user is not None:
            core.audit(g.db, g.user['username'], '退出登录', g.user['username'], '-', client_ip())
            g.db.commit()
        session.clear()
        return redirect('/login')

    @app.route('/')
    def index():
        return redirect('/dashboard')

    # ------------------------------------------------------------ 业务视图注册
    import views_biz
    import views_andon
    import views_admin
    views_biz.register(app)
    views_andon.register(app)
    views_admin.register(app)

    @app.errorhandler(404)
    def _404(e):
        return '<h3 style=\'font-family:sans-serif\'>404 页面不存在</h3>', 404

    return app


app = create_app()

if __name__ == '__main__':
    app.run(host='0.0.0.0', port=5000, debug=False)
