# 观点棱镜 · 后端接口 v0.2

本版用于前端联调。原型的三道预设题均可直接作为 question。界面用 `label`、`conclusion`、`premises[0]` 填充现有观点槽，隐藏多出的空槽。坐标轴来自本次分析，不能解释为赞同率。仅绘制 x、y 都非 null 的观点。

## 发起请求与接收事件

两个 POST 均要求 UTF-8 JSON，Content-Type 为 application/json，请求体最多 8192 字节。未知字段或类型不符返回 422。字符串会去首尾空白。开流前的错误返回 JSON `{code,message,retryable}`。成功建立的流使用 `text/event-stream; charset=utf-8`，帧与帧之间有空行，行分隔符为 LF。

```text
event: status
data: {"request_id":"00000000-0000-4000-8000-000000000001","seq":1,"stage":"retrieving","mode":"test"}

```

每次请求的 UUID 独立，seq 从 1 逐帧加 1。完整传输以唯一的 done 结束。收到 error 时保留前面已经呈现的内容，随后读取 `done.ok=false`。连接结束却没有 done 时，提示用户断流并提供重试。客户端切题时先 abort 旧请求，再启动新请求。用 textContent 展示资料与模型文本。

[浏览器 fetch 解析器](backend/client.mjs)处理跨网络块的 UTF-8、逐帧追加、序号检查、AbortSignal 和缺失 done。[JSON Schema](backend/contract.schema.json) 使用 Draft 2020-12，校验时把 SSE 的事件名和 data 组为 `{event,data}`。普通 HTTP 请求或错误也可以用 `analyze_request`、`roundtable_request`、`http_error` 作为校验标签。线上的 POST 请求体只发送 data 本身。跨字段约束由服务端模型执行。

## POST /api/analyze

```json
{"question":"AI 会取代初级程序员吗？","mode":"test"}
```

question 为 4–120 个字符，mode 必填。

| mode | 来源与界面标签 | 服务行为 |
| --- | --- | --- |
| test | 人工测试材料 | 离线读取合成夹具，来源 url 为 null，不生成来源超链接 |
| demo | 演示快照 | 预留给经核验的历史来源。当前三题尚无真实快照，登记题返回 SOURCE_UNAVAILABLE |
| live | 实时检索 | 使用已配置的官方 CLI 与模型，配置不全时显式失败 |

test/demo 仅匹配 `hong-kong`、`ai-juniors`、`career-35` 或夹具登记的原型问题与短标题。匹配时忽略大小写、空白和末尾问号。未知离线题目返回 HTTP 404 DEMO_TOPIC_NOT_FOUND。test 返回登记的问题文本。status 从首帧起携带实际模式，界面用此显示标签。

成功序列为 status(retrieving) → status(synthesizing) → analysis → done。analysis 带 analysis_id、question、mode、captured_at（UTC）、evidence_status、axes、sources 和 viewpoints。test 的时间为夹具编写日期。来源含 id、title、url、excerpt，live 保留检索返回的首个原始 HTTPS 链接。每个观点含 id、label、conclusion、premises、blind_spots、x、y 和非空 source_ids。服务端拒绝越界或非有限坐标、重复 ID 和来源白名单之外的引用。每题最多 10 条来源、4 个观点。每轴含 label、low_label、high_label。前提与盲区是模型整理的判断。

不足 4 个有依据的观点，或引用覆盖不足 2 条来源时，evidence_status 为 limited。允许空观点列表。没有任何可用摘要时，live 返回 INSUFFICIENT_EVIDENCE。sufficient 表示达到首版展示门槛，不衡量事实准确度。

live 检索已得到来源、但模型输出未通过验证时，analysis 携带 `generation_status="sources_only"`、原始来源、空 viewpoints 和 limited。轴标签为「未生成」，不能绘点。页面标记「仅知乎搜索：生成未完成」，提供来源链接并禁用圆桌。done.ok=true 表示这份仅来源结果已交付。常规结果为 complete，旧版本缺少 generation_status 时按 complete 处理。

## POST /api/roundtable

```json
{"analysis_id":"00000000-0000-4000-8000-000000000001","challenge":"如果公司仍需要培养新人呢？"}
```

analysis_id 使用上一接口返回的 UUID，challenge 为 4–240 个字符。模式继承快照。快照只在同一服务进程内有效，15 分钟过期，最多保留 256 条。过期、被容量限制移除、重启后或未知的 ID 均返回 HTTP 404 ANALYSIS_NOT_FOUND，请重新分析。

成功序列为 status(roundtable) → speaker × 3 → summary → done。每帧是完整发言；顺序为 practice、measurement、counterexample。speaker 含 persona_id、display_name、is_simulated（恒为 true）、text、viewpoint_id、premise、basis 和 source_ids。premise 逐字对应快照观点中的一条前提。basis 为 source 时至少给一条已知引用；无直接依据时为「推演（无直接来源）」且引用为空。summary 含 assumptions_challenged、revised_takeaway、next_question。空观点快照返回 INSUFFICIENT_EVIDENCE。

## 错误与健康状态

| 时机 | 错误 | 前端行为 |
| --- | --- | --- |
| 开流前 | INVALID_INPUT（413/415/422）、DEMO_TOPIC_NOT_FOUND、ANALYSIS_NOT_FOUND（404） | 调整输入、选择登记题或重新分析 |
| 开流前或流中 | RATE_LIMITED（开流前 429） | 保留已有内容，稍后再试 |
| 流中 | SOURCE_UNAVAILABLE、INSUFFICIENT_EVIDENCE、MODEL_UNAVAILABLE | 显示原因，可手动选择人工测试题 |
| 流中 | MODEL_TIMEOUT、INVALID_MODEL_OUTPUT、INTERNAL_ERROR | 保留已到达的帧并提示重试 |

`GET /healthz` 返回 `{"ok":true}`，只表示本服务可响应。默认流处理总预算 15 秒，最多 4 条并发流。流中的错误仍使用 HTTP 200，携带与 HTTP 错误一致的三个字段及 request_id、seq。流从首帧到结束都使用相同请求 ID。运行与 CORS 设置见 [backend/README.md](backend/README.md)。
