# 观点棱镜 · DebateMap

DebateMap 将争议性问题通过 3D 光学棱镜隐喻拆解为多维视角、成立前提、盲区与可核验依据，并提供基于分析快照的三角色 AI 模拟圆桌推演。

## 核心能力

- **3D 光学折射界面（[index.html](index.html)）**：4 阶段光路状态机与后端 SSE 帧同步，按实际返回观点数量动态渲染 0–4 路光谱光束并隐藏空槽。
- **证据与 2D 坐标抽屉**：严格校验来源引用白名单与坐标边界，仅绘制有限非空 `(x, y)` 观点（轴由议题决定，不代表赞同率）；离线测试来源（`url=null`）不生成超链接。
- **流式模拟圆桌（`POST /api/roundtable`）**：基于 15 分钟内有效的分析快照，依次流式输出「实践观察员 / 指标观察员 / 反例观察员（AI 模拟）」发言及收敛总结，逐字对齐快照前提。
- **严格契约与防护（[CONTRACT.md](CONTRACT.md)）**：Pydantic 严格模型校验 + Draft 2020-12 JSON Schema（[backend/contract.schema.json](backend/contract.schema.json)），包含并发限流、请求总预算、断连取消与显式 CORS 白名单。

## 目录结构

```text
.
├── index.html                  # 3D 棱镜前端与 SSE 流式交互页面
├── CONTRACT.md                 # 前后端接口契约 v0.2
└── backend/
    ├── app.py                  # FastAPI SSE 服务（/healthz, /api/analyze, /api/roundtable）
    ├── models.py               # Pydantic 严格数据模型与跨字段校验
    ├── live.py                 # 知乎官方 CLI 与结构化模型适配器（兼容 Linux / Windows）
    ├── fixtures.py             # 离线人工测试场景、真实演示快照加载与三角色圆桌回放
    ├── fixtures/topics.json    # 三道离线人工测试议题夹具（无外链）
    ├── fixtures/demo_snapshots.json  # 三道经官方知乎 CLI 核验的真实知乎历史快照
    ├── client.mjs              # 浏览器 SSE 解析器（UTF-8 分块、序号与断流检测）
    ├── contract.schema.json    # 契约 JSON Schema
    └── tests/
        ├── test_backend.py     # 离线契约与服务端行为测试
        ├── test_live.py        # Live CLI 子进程与模型适配器离线测试
        └── test_client.mjs     # 浏览器 SSE 解析器 Node 单测
├── Dockerfile                  # 后端单 worker 容器构建文件
└── deploy/
    └── nginx.conf.example      # 静态托管 + SSE 禁缓冲反代配置示例
```

## 快速启动（本地联调）

从仓库根目录运行（需 Python 3.11+，单 Uvicorn worker 以共享内存快照）。

### Windows (PowerShell)

```powershell
python -m venv backend\.venv
.\backend\.venv\Scripts\pip install -r backend\requirements.txt

# 终端 1：启动后端 API（允许本地静态页跨域）
$env:DEBATEMAP_CORS_ORIGINS = "http://127.0.0.1:5500"
.\backend\.venv\Scripts\python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log

# 终端 2：托管前端静态页
.\backend\.venv\Scripts\python -m http.server 5500 --bind 127.0.0.1
```

### Linux / macOS (Bash)

```bash
python -m venv backend/.venv
. backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt

# 终端 1：启动后端 API
export DEBATEMAP_CORS_ORIGINS=http://127.0.0.1:5500
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log

# 终端 2：托管前端静态页
python -m http.server 5500 --bind 127.0.0.1
```

启动后在浏览器访问 `http://127.0.0.1:5500/index.html`（若后端部署在自定义地址，可通过 `?api=https://your-api.example` 指定）。

## 运行模式

| 模式 | 界面标签 | 说明 |
| :--- | :--- | :--- |
| `demo`（默认） | 演示快照 | 离线读取 [backend/fixtures/demo_snapshots.json](backend/fixtures/demo_snapshots.json) 的三道经官方知乎 CLI 抓取核验的真实知乎历史快照（保留原始 HTTPS 知乎链接与抓取时间），零外呼可完整演示分析与圆桌。 |
| `test` | 人工测试材料 | 离线读取 [backend/fixtures/topics.json](backend/fixtures/topics.json) 的三道合成测试议题，零外呼、无来源链接。 |
| `live` | 实时检索 | 调用外部知乎官方 CLI 与结构化模型接口；需配置环境变量，详见 [backend/README.md](backend/README.md) 与 [backend/.env.example](backend/.env.example)。 |

## 部署参考

- 后端容器：使用根目录 [Dockerfile](Dockerfile) 构建单 worker Uvicorn 服务，并通过容器环境变量注入 `DEBATEMAP_CORS_ORIGINS` 及 `live` 密钥配置。
- 反向代理：参考 [deploy/nginx.conf.example](deploy/nginx.conf.example) 托管静态文件并将 `/api/` 转发至后端（务必关闭 `proxy_buffering` 与 `gzip`，确保 SSE 首帧与断连取消实时生效）。

## 离线测试

```bash
# 后端契约与 Live 适配器离线测试（无外部网络调用）
python -B -m unittest discover -s backend/tests -v

# 校验 JSON Schema 生成结果与 contract.schema.json 一致
python -B -m backend.schema

# 前端 SSE 解析器单测（Node 20+）
node --test backend/tests/test_client.mjs
```
