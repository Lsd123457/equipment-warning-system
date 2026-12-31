# -*- coding: utf-8 -*-
"""Flask 层公共工具：登录与权限、分页、URL 构造。"""
from functools import wraps
from urllib.parse import urlencode

from flask import g, request, redirect, session, flash, url_for

import core


def has_perm(perm):
    if perm is None:
        return True
    perms = getattr(g, 'perms', set()) or set()
    return '__admin__' in perms or perm in perms


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not g.get('user'):
            nxt = request.full_path if request.query_string else request.path
            return redirect('/login?next=' + nxt)
        return fn(*a, **kw)
    return wrapper


def perm_required(perm):
    def deco(fn):
        @wraps(fn)
        def wrapper(*a, **kw):
            if not g.get('user'):
                nxt = request.full_path if request.query_string else request.path
                return redirect('/login?next=' + nxt)
            if not has_perm(perm):
                return forbidden()
            return fn(*a, **kw)
        return wrapper
    return deco


def forbidden():
    return '<h3 style=\'font-family:sans-serif\'>403 无权限访问</h3>', 403


def paginate(total, page, per_page):
    per_page = per_page if per_page in (10, 20, 50, 100, 200) else 50
    try:
        page = int(page or 1)
    except Exception:
        page = 1
    pages = max(1, (total + per_page - 1) // per_page)
    page = max(1, min(page, pages))
    return page, pages, (page - 1) * per_page, per_page


def url_with(**over):
    """基于当前查询参数生成 URL；值为 None 表示删除该参数。"""
    args = request.args.to_dict(flat=True)
    for k, v in over.items():
        if v is None:
            args.pop(k, None)
        else:
            args[k] = str(v)
    q = urlencode([(k, v) for k, v in args.items() if v != ''])
    base = request.path
    return base + ('?' + q if q else '')


def flash_ok(msg):
    flash(msg, 'ok')


def flash_err(msg):
    flash(msg, 'err')


def client_ip():
    xff = request.headers.get('X-Forwarded-For', '')
    if xff:
        return xff.split(',')[0].strip()
    return request.remote_addr or ''
