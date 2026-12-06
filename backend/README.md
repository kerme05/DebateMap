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

前端原型当前用静态数组。适配时从 [client.mjs](client.mjs) 导入 events，在页面已有的输入处理函数中使用 `for await (const {event,data} of events(base, "/api/analyze", body, controller.signal))`。首帧更新模式标签，analysis 根据实际观点数量填槽；圆桌逐个追加 speaker。浏览器从 HTTP 源载入，DEBATEMAP_CORS_ORIGINS 以逗号分隔精确源（含端口）。默认只允许同源浏览器请求。API 契约与所有字段见 [CONTRACT.md](../CONTRACT.md)。

## 来源和模型接入

[赛方官方 CLI 包](https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/skill/zhihu-cli-skill.zip) 的 skill 版本为 0.8.0。[官方发布清单](https://developer-cdn.zhihu.com/zhihu-cli/releases/stable/manifest.json)对应 CLI 0.7.0；开发时已按 SHA-256 校验 Linux amd64 包，并离线运行 `search zhihu --help`。CLI 的 `references/cli.md` 与 `references/http-api.md` 定义搜索命令、官方结果字段和退出码。证据检索只执行已指定的 CLI 站内搜索，按原顺序保留前 10 条，以 URL 去重，移除摘要标签并限制长度；来源链接保留溯源参数。CLI 标准错误丢弃，授权信息仅注入子进程环境。

| 环境配置 | 用途 |
| --- | --- |
| DEBATEMAP_MODEL_PROVIDER | generic（默认）或 zhida；zhida 使用 CLI 0.7.0 的 http request 和固定模型 zhida-fast-1p5 |
| DEBATEMAP_ZHIHU_CLI | 已核验官方 CLI 的绝对可执行路径 |
| ZHIHU_ACCESS_SECRET | 由服务端 secret store 注入 CLI |
| DEBATEMAP_MODEL_URL | 运营方批准的完整 HTTPS Chat Completions 地址 |
| DEBATEMAP_MODEL_NAME | 支持 JSON 对象输出的模型名 |
| DEBATEMAP_MODEL_KEY | 由服务端 secret store 注入的模型认证信息 |

通用模型的 URL、名称和独立密钥仅在 generic 模式需要。zhida 模式仅需官方 CLI 和其 Access Secret。

启动前设置进程环境，示例见 [.env.example](.env.example)。服务不会加载 .env 文件。未配置任一提供方时，live 在外呼前失败。上游限流不自动重试。模型材料与系统指令分开传递，结构或引用校验失败最多修复一次，受同一个请求总时限约束。模型仅接收有界摘要、问题及圆桌必要上下文。官方 CLI 返回的链接通过域名和协议校验，真实内容是否支持观点仍需验收。不要把受保护的配置放入请求、提示词或仓库。

## 离线验收

```bash
python -B -m unittest discover -s backend/tests -v
python -B -m backend.schema
```

测试在回环地址启动真实 HTTP 服务，覆盖三题分析、三轮圆桌、无外呼、首帧到达、超时、切断客户端后释放并发名额、过期与未知快照、CORS、长度与引用校验。schema 的生成结果应与 [contract.schema.json](contract.schema.json) 一致。

三题 [人工夹具](fixtures/topics.json) 只在 test 模式展示，包含不同数量的观点和无 URL 的情境资料。真实知乎来源、模型调用和正式离线快照仍待具备授权配置后验收。直接连接 Uvicorn 的测时无法代表公网代理、实际模型或部署平台的时延。上代理时需关闭 SSE 缓冲并重新测量首帧和取消行为。

## Windows PowerShell 联调

使用 Python 3.11+ 和官方 Windows 版 zhihu-cli.exe（0.7.0）。从仓库根目录启动，先选择 test 验证本地传输，再选择 live。在运行服务的 PowerShell 进程中通过受保护配置注入 ZHIHU_ACCESS_SECRET。以下命令只检查配置是否存在。

```powershell
py -3 -m venv backend/.venv
$py = ".\backend\.venv\Scripts\python.exe"
& $py -m pip install -r backend/requirements.txt
$env:DEBATEMAP_ZHIHU_CLI = (Get-Command zhihu-cli.exe -ErrorAction Stop).Source
$env:DEBATEMAP_MODEL_PROVIDER = "zhida"
if (-not (Test-Path Env:ZHIHU_ACCESS_SECRET)) { throw "请在服务进程中注入知乎 Access Secret" }
& $py -m uvicorn backend.app:app --host 127.0.0.1 --port 8000 --workers 1 --no-access-log
```

若 CLI 未加入 PATH，将 DEBATEMAP_ZHIHU_CLI 设为已核验 exe 的绝对路径。使用单 worker，关闭 reload，以便 Uvicorn 在 Windows 使用支持异步子进程的 Proactor 事件循环。

在第二个 PowerShell 窗口运行以下命令。curl.exe -N 即时显示 SSE；用 UTF-8 无 BOM 文件传递中文 JSON，兼容 Windows PowerShell 5.1。把模式改成 live 可验证真实整链路，会消耗搜索和直答额度。

```powershell
$api = "http://127.0.0.1:8000"
Invoke-RestMethod "$api/healthz"
function Send-DebateStream($route, $body) {
    $file = [IO.Path]::GetTempFileName()
    try {
        [IO.File]::WriteAllText($file, ($body | ConvertTo-Json -Compress), [Text.UTF8Encoding]::new($false))
        curl.exe -sS -N -H "Content-Type: application/json" --data-binary "@$file" "$api/api/$route"
    } finally { Remove-Item -LiteralPath $file }
}
Send-DebateStream analyze @{question="AI 会取代初级程序员吗？"; mode="test"}
$id = Read-Host "输入刚才 analysis 帧中的 analysis_id"
Send-DebateStream roundtable @{analysis_id=$id; challenge="如果团队仍然需要培养新人呢？"}
```

赛方 CLI skill 的 references/hackathon.md 将直答列为可用能力，references/http-api.md 确认了[直答请求协议](https://developer.zhihu.com/docs?key=zhida)。搜索结果仍是唯一证据池。直答生成仅向固定官方 HTTPS 地址提交 model、messages、stream，由官方 CLI 添加 Bearer 和秒级时间戳并拒绝重定向。每次请求使用单独的临时目录保存不含凭据的 JSON，请求结束或取消时清理。结构或引用无效时最多重新生成一次，鉴权、网络和限流错误直接返回。若失败，先查看服务端返回的结构化错误并确认 CLI 版本、模型选择、额度与 15 秒总预算。
