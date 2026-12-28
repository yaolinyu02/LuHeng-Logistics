# 路衡 · 物流调度管理系统

面向中小型物流企业的 Windows 桌面应用。调度员可以在一个工作台里登记客户订单、安排多车运输、跟踪进度，并查看每单的收入、司机成本和毛利。

**版本** 1.0.1-rc.2  ·  **技术栈** Python / SQLite / JavaScript / Electron

## 业务流程

1. 总经理维护工厂、司机和车辆档案，分配工厂负责人。
2. 调度员登记货物、装货时间窗、送达期限及运费，可将一张订单拆成多车任务。
3. 系统按载重、容积、车长、特殊运输要求和预约冲突筛选候选组合，调度员确认派车。
4. 人工登记司机响应和运输节点。若预计到达时间延后导致预约重叠，系统提示协调改派。
5. 按有效车次汇总运费、司机成本与毛利，保留订单时间线及操作日志。

## 本机快速体验

建议使用 Python 3.13 或更新版本。后端仅依赖标准库，在仓库根目录运行：

```powershell
python -X utf8 server.py --host 127.0.0.1 --port 8765 --data-dir ./data
```

打开 [本机工作台](http://127.0.0.1:8765)，首次使用按提示创建管理员。按 Ctrl+C 停止服务。

如需演示数据，请在独立空目录初始化。演示账号及密码公开，仅限本机测试。

```powershell
python -X utf8 demo_seed.py --data-dir ./demo-data
python -X utf8 server.py --host 127.0.0.1 --port 8765 --data-dir ./demo-data
```

## 项目结构

| 路径 | 职责 |
| --- | --- |
| server.py | HTTP 接口与前端静态资源 |
| services.py | 权限、调度、订单、报表及业务校验 |
| database.py | SQLite 表结构、事务、迁移及备份恢复 |
| demo_seed.py | 隔离演示数据初始化 |
| static/ | 原生 HTML、CSS 和 JavaScript 界面 |
| desktop/ | Electron 桌面壳、Windows 启动与打包配置 |
| tests/ | 后端及 HTTP 自动化测试 |

## 开发与测试

```powershell
python -X utf8 -m unittest discover -s tests -v
```

桌面开发使用 Node.js 和 pnpm。进入 desktop 目录，运行 pnpm install --frozen-lockfile 后执行 pnpm start。Windows 打包前需将独立 Python 运行环境放到 desktop/runtime/python/，确保包含 python.exe 和标准库，然后在 desktop 目录运行 pnpm dist。

## 使用边界

本仓库仅提供源码，不包含正式业务数据、第三方依赖目录、运行时或安装包。局域网模式由主机集中保存数据，客户端通过 HTTP 访问，仅适用于可信内网。候选版本尚未完成实体双机和安装升级验收。开发过程中使用了 AI 编程助手。
