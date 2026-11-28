# 微页典藏·馆藏征集号整理

按内存预算生成磁盘 runs，多轮有界归并并记录 I/O 与稳定顺序。面向演示数据和本地复现，场景、操作剧本和业务边界见 [BUSINESS.md](BUSINESS.md)。

## 业务模块

- 登录批次
- 内存预算
- 有界归并
- 上架顺序单

## 清退与下载凭据

- 编目员可在「登录批次」工作台清退整批；清退与复核签署互斥，签署先成就则整批保留，清退先成就则拒签并撤下整批。
- 批次撤下后不再出单：拒入队、工作进程不调度、在跑执行收尾时不发布顺序单（记为 `aborted`）。
- 导出走限时下载凭据：清退后停发，已发凭据到期前仍可取完整原单，过期作废。
- 清理进程在凭据全部到期后，按「凭据 → 顺序单 → 执行 → 批次」逆序物理删除，中断后可恢复重跑。
- 规则细节见 [BUSINESS.md](BUSINESS.md) 的「清退、签署互斥与下载凭据」。

## 本地运行

```sh
cp -n .env.example .env
docker compose up -d --build --wait
```

- 工作台 `http://127.0.0.1:18296`
- FastAPI 文档 `http://127.0.0.1:19296/docs`
- PostgreSQL 16 端口 `127.0.0.1:17796`，账号 `app`，演示库 `workflow`
- `docker compose exec -T backend python -m scripts.seed_demo` 手动重跑演示数据
- `docker compose logs -f backend worker` 查看运行情况
- `docker compose down` 停容器并保留演示卷

### 演示账号

统一密码 `Demo-Walkthrough-2026`。

| 账号 | 角色 | 能执行的操作 |
|---|---|---|
| `operator` | 经办员 | 读取档案、创建实验输入、提交执行、导出结果 |
| `reviewer` | 复核员 | 读取、导出和签署结果 |
| `viewer` | 观察员 | 读取、导出已有结果 |

`SEED_DEMO=true` 启动时生成账号与一个业务样例。工作台新建档案会预填样例。可编辑表单中的数值、文本和结构化 JSON 后提交。业务说明中的原始文件是上游示例，演示数据通过表单录入。角色枚举位于后端 `src/constants/workflow.py` 与前端 `src/constants/workflow.js`。执行状态枚举也位于这两个文件，使用于队列、列表和执行详情。证据校验码是报告 JSON 按 UTF-8、键排序且省略多余空格序列化后的 SHA-256。

### 后端测试

测试用内存 SQLite 与 FastAPI TestClient 覆盖清退/签署互斥、出单拦截、下载凭据生命周期与可恢复清理，无需启动容器：

```sh
cd backend && python -m pytest tests/ -q
```

生产数据库为 PostgreSQL，互斥语义依赖 `SELECT ... FOR UPDATE` 行锁；SQLite 不支持该子句，测试中的并发用例以应用锁等价模拟，两种线性化先后另由确定性用例覆盖。

### 可调参数

`CREDENTIAL_TTL_SECONDS`（默认 43200，下载凭据有效期秒数）与 `PURGE_INTERVAL_SECONDS`（默认 300，撤下批次清理扫描间隔）可经环境变量覆盖，见 `.env.example`。

## 工程结构

| 服务 | 实现 |
|---|---|
| frontend | Nginx 与原生 HTML、CSS、JavaScript |
| backend | Python 3.11、FastAPI、SQLAlchemy |
| worker | Python 持久队列执行与 Redis 唤醒信号 |
| db | PostgreSQL 16，持久卷保存档案、执行、证据及审计 |
| redis | Redis 7，追加日志卷保存队列唤醒信号 |

编辑 `backend/src/services/domain.py` 可修改试算方法与业务表单说明。API 路由、数据定义和页面位于 `backend/src/routes/`、`backend/src/models/` 与 `frontend/src/pages/`。开发时更新源文件后重新构建对应服务。

`.env.example` 提供 `FRONTEND_PORT`、`BACKEND_PORT`、`DB_PORT`、`DB_PASSWORD`、`AUTH_KEY` 、`SEED_DEMO` 与 `NETWORK_SUBNET`。修改 `NETWORK_SUBNET` 可避开本机现有容器网段。所有发布的端口绑定本机回环地址。接入独立部署前需配置自己的凭据并按业务范围做独立验收。

[MIT License](LICENSE)
