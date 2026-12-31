# HRMS 设备预警与安灯管理系统（本地演示版）

基于 **Flask + SQLite** 的设备停机预警、停机归因分析与企业微信安灯工单系统，含 PC 管理后台、看板大屏与移动端 H5 页面，可本机离线运行。

> 说明：本仓库中的组织、人员、线体、设备、流水与通知记录均为**脱敏后的示例数据**，数据库口令、企微 Webhook 等已替换为占位值；通知仅写入本地通知日志，不对外发送。

## 功能特性

- **看板**：停机分析看板 `/dashboard`（`/api/dashboard-data`）、产线看板大屏 `/screen-dashboard`（`/api/screen-data`）、OEE 看板 `/oee-dashboard`（`/api/oee-data`，支持 `?line=CS-xx` 按线体查询）
- **停机记录**：多条件筛选与分页、自动判定开关、新停机通知开关、按时间范围重判、归因保存与附件上传、停机切片拆分、补发通知
- **查询报表**：多条件筛选、查询方案保存/删除、xlsx 导出
- **安灯工单**：PC 与移动端发起、状态流转（接单 → 处理 → 确认恢复 → 闭环）、超时升级链展示、通知日志
- **移动端 H5**：`/m/`、`/m/andon`、`/m/andon/new`、`/m/andon/<id>`、`/m/downtime`、`/m/slice/<id>`、`/m/go/<ticket_no>?uid=&ts=&sig=` 签名直达自动登录
- **文件导入**：`/data/import`（CSV/TXT/XLSX，列映射、去重、可选自动判定）、`/data/raw` 原始过站流水
- **数据清洗同步**：`/data/clean` 数据源槽位增删/切换、自动同步开关、配置保存、演练（不写库）、正式同步（幂等）、执行记录；独立脚本 `data_clean_sync.py` 供命令行/计划任务调用
- **管理后台**：首页指标、站点与停机阈值（版本 +1 并记录变更历史）、生产计划（约束开关/班次模板/站点规则/例外）、设备台账、呼叫类型、组织架构、用户管理、角色与权限、系统配置、企业微信通知测试（配置体检/绑定体检/模板预览与保存/测试发送/日志）、基础资料（停机分类/产线/料号/班组）、审计日志
- **权限体系**：基于权限码控制菜单、路由与按钮（`dashboard`、`downtime:view/edit`、`andon:handle`、`report:view/export`、`data:import/raw/clean`、`admin` 等）

## 技术栈

- Python 3.11+（开发环境 3.13）
- Flask 3.1.2、Werkzeug 3.1.9、Jinja2 3.1.6
- openpyxl 3.1.5（报表导出与 xlsx 导入）
- SQLite（标准库 `sqlite3`，零外部服务依赖）
- 前端：本地化 Bootstrap 5 + ECharts + 原生 JS，不依赖外网 CDN

## 目录结构

```
.
├─ app.py                Flask 入口（登录/退出、请求钩子、视图注册）
├─ db.py                 SQLite 连接与建表
├─ core.py               核心业务：安灯流转、停机判定、OEE/看板聚合、通知桩、模板渲染、审计
├─ views_biz.py          看板/接口/停机/报表/导入/原始流水
├─ views_andon.py        安灯 PC 与移动端 H5、签名直达
├─ views_admin.py        管理后台全部路由、数据清洗同步
├─ web.py                Flask 层公共工具（登录与权限装饰器、分页、URL 构造）
├─ data_clean_sync.py    独立清洗脚本（末行输出 CLEAN_SYNC_RESULT_JSON）
├─ seed.py               由 snapshot.json 初始化本地数据库
├─ snapshot.json         脱敏后的示例数据（用户、组织、站点、设备、流水、通知配置等）
├─ static/               静态资源（品牌占位 Logo、Bootstrap/ECharts、独立看板页）
├─ templates/            Jinja2 页面模板（PC 后台 + 移动端 H5）
├─ wheels/               离线依赖包（pip --no-index 安装用）
├─ requirements.txt / start.bat
└─ instance/             运行期生成（数据库 hrms.sqlite、附件上传），已加入 .gitignore
```

## 快速开始

### 方式一：一键脚本（Windows）

双击 `start.bat`：首次运行自动创建虚拟环境并安装依赖（优先使用 `wheels/` 离线包）→ 初始化演示数据 → 打开浏览器 `http://127.0.0.1:5000/login` → 启动服务。

### 方式二：手动运行

```bash
python -m venv .venv
.venv/Scripts/python.exe -m pip install --no-index --find-links wheels -r requirements.txt   # Windows
# 或 pip install -r requirements.txt（联网环境）
.venv/Scripts/python.exe seed.py      # 初始化/重置演示数据（会重建 instance/hrms.sqlite）
.venv/Scripts/python.exe app.py       # 启动服务，监听 0.0.0.0:5000
```

独立清洗脚本（命令行/计划任务）：

```bash
.venv/Scripts/python.exe data_clean_sync.py --slot s1 --preview
```

## 演示账号

| 账号 | 密码 | 角色 | 说明 |
| --- | --- | --- | --- |
| `admin` | `admin` | 管理员 | 超级管理员，可访问全部页面与后台（`/admin*`、`/data/clean`） |
| `demo` | `123456` | 工程设备 | 业务角色：看板、安灯、停机归因/拆分/重判、报表导出、导入、原始流水；无后台与清洗权限 |

其余示例用户密码统一为 `123456`。

## 配置与注意事项

- 品牌 Logo 为占位 SVG（`static/brand/logo.svg`、`logo-white.svg`），可自行替换。
- `snapshot.json` 与 `sys_config` 中的数据库口令、企业微信 Webhook 均为占位值；`mssql` 等外部数据库类型需要自行安装驱动后方可真实连接（默认如实返回失败并记录执行日志）。
- 通知发送采用「留接口不实现发送」：`core.notify()` 只写入本地 `notify_logs`。
- OEE 指标为示例值（`PLAN_HOURS=20.6`、`PERF=87.1`、`QUAL=99.6`），待接入真实工单与质量数据后替换。
- `app.py` 中的 `secret_key` 为本地演示用默认值，正式部署请改为随机值并通过环境变量注入；服务默认监听 `0.0.0.0:5000`。
