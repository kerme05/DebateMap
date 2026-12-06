# DebateMap 后端

从仓库根目录运行。Python 3.11+，验证环境为 Python 3.12。使用单个 Uvicorn worker，让两条端点共享内存快照。

```bash
python -m venv backend/.venv
. backend/.venv/bin/activate
python -m pip install -r backend/requirements.txt
export DEBATEMAP_CORS_ORIGINS=http://127.0.0.1:5500
python -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

另开终端，验证实际 HTTP 接口。将分析帧中返回的 analysis_id 复制到圆桌请求。

```bash
curl -sS http://127.0.0.1:8000/healthz
curl -NsS http://127.0.0.1:8000/api/analyze -H 'Content-Type: application/json' \
  -d '{"question":"AI 会取代初级程序员吗？","mode":"test"}'
curl -NsS http://127.0.0.1:8000/api/roundtable -H 'Content-Type: application/json' \
  -d '{"analysis_id":"填入上一请求的UUID","challenge":"如果公司仍需要培养新人呢？"}'
```

前端页面 [index.html](../index.html) 已通过 [client.mjs](client.mjs) 接入 `/api/analyze` 与 `/api/roundtable` 两条 SSE 流：首帧更新模式标签，按实际观点数量动态填充 0–4 个观点槽并隐藏空槽，并在侧滑抽屉中展示 2D 坐标图、引用来源与三角色圆桌逐条发言。浏览器需从 HTTP 源载入，`DEBATEMAP_CORS_ORIGINS` 以逗号分隔精确源（含端口），默认只允许同源浏览器请求。API 契约与所有字段见 [CONTRACT.md](../CONTRACT.md)。

## 来源和模型接入

[赛方官方 CLI 包](https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/skill/zhihu-cli-skill.zip) 的 skill 版本为 0.8.0。[官方发布清单](https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/manifest.json)对应 CLI 0.7.0；开发时已按 SHA-256 校验 Linux amd64 包，并离线运行 `search zhihu --help`。CLI 的 `references/cli.md` 与 `references/http-api.md` 定义搜索命令、官方结果字段和退出码。服务只执行已指定的 CLI 站内搜索，按原顺序保留前 10 条，以 URL 去重，移除摘要标签并限制长度；来源链接保留溯源参数。CLI 标准错误丢弃，授权信息仅注入子进程环境。

| 环境配置 | 用途 |
| --- | --- |
| DEBATEMAP_ZHIHU_CLI | 已核验官方 CLI 的绝对可执行路径 |
| ZHIHU_ACCESS_SECRET | 由服务端 secret store 注入 CLI |
| DEBATEMAP_MODEL_URL | 运营方批准的完整 HTTPS Chat Completions 地址 |
| DEBATEMAP_MODEL_NAME | 支持 JSON 对象输出的模型名 |
| DEBATEMAP_MODEL_KEY | 由服务端 secret store 注入的模型认证信息 |

启动前设置进程环境，示例见 [.env.example](.env.example)。服务不会加载 .env 文件。未配置任一提供方时，live 在外呼前失败。上游限流不自动重试。模型材料与系统指令分开传递，结构或引用校验失败最多修复一次，受同一个请求总时限约束。模型仅接收有界摘要、问题及圆桌必要上下文。官方 CLI 返回的链接通过域名和协议校验，真实内容是否支持观点仍需验收。不要把受保护的配置放入请求、提示词或仓库。

## 离线验收

```bash
python -B -m unittest discover -s backend/tests -v
python -B -m backend.schema
node --test backend/tests/test_client.mjs
```

测试在回环地址启动真实 HTTP 服务（零外部网络调用），覆盖三题分析、三轮圆桌、无外呼断言、首帧到达、超时、切断客户端后释放并发名额、过期与未知快照、CORS、长度与引用校验，以及 `Live` CLI 子进程隔离/错误码/强杀、模型校验失败自动修复重试和 `client.mjs` 跨块 UTF-8 解码与异常处理。`backend.schema` 的生成结果应与 [contract.schema.json](contract.schema.json) 一致。

三题 [人工夹具](fixtures/topics.json) 只在 `test` 模式展示，包含不同数量的观点和无 URL 的情境资料；三题 [真实演示快照](fixtures/demo_snapshots.json) 由官方 `zhihu-cli` 抓取并校验原始知乎 HTTPS 链接后固化，供 `demo` 模式零外呼演示。`live` 模式的实时模型端到端时延仍需在配置真实模型凭据及公网反代（关闭 SSE 缓冲）后实测验收。
