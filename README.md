# 观点棱镜 / DebateMap · 参赛候选版

Windows PowerShell 需要 Git 和带 py 启动器的 Python 3.11+。在空闲的父目录执行：

```powershell
git clone --single-branch --branch codex/debatemap-demo https://github.com/kerme05/DebateMap.git DebateMap-demo; if ($LASTEXITCODE -eq 0) { & .\DebateMap-demo\Start-DebateMap.ps1 }
```

已有本分支时，在仓库根目录运行 `.\Start-DebateMap.ps1`。首次运行会安装后端依赖。脚本沿用已有的知乎 CLI 路径、官方安装目录或 PATH，均未找到时提示指定；也可传入 `-CliPath 'C:\实际目录\zhihu-cli.exe'`。请使用已核验的官方 CLI 0.7.0。没有继承 Access Secret 时在本机隐藏输入。若 PowerShell 的组织策略禁止运行脚本，请使用已批准的脚本运行方式。

看到 Uvicorn 启动成功后打开 http://127.0.0.1:8000/ 。**点击「实时检索」再选题**，检查来源原链接；点击「模拟圆桌」，输入反例并确认收到三次发言和总结。页面初始选择「人工测试」。仅体验人工材料时可运行 `.\Start-DebateMap.ps1 -Offline`，无需 CLI 或密钥。真实历史快照尚未提供。Ctrl+C 停止服务。

此入口只监听回环地址，同源提供首页、客户端模块和应用 API。公网演示前还需验证 Windows 凭据整链路、实际用时，并为 live 设置访问控制、按用户限额及总预算，在受保护的服务端注入密钥，验证 HTTPS 代理的 SSE 刷新与断流。当前版本仅供本机运行。

[接口契约](CONTRACT.md) · [后端开发说明](backend/README.md)
