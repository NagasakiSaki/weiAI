# Dot 本机训练指南 · M8.1

使用普通命令行即可独立训练。Dot 无需调用 Codex，也无需上传本机数据库。只对本地模拟器运行。默认独立规程 13，支持 1 至 20。不同难度、原表与拟合分库，模型不会跨库继承。

## 选择环境

已有 Windows 打包版时在项目目录使用 `.\dist\weiAI-Web.exe`。从 GitHub 新建环境时，请先按 README 执行依赖安装、`simulator.setup` 与 `scripts.build_scenario`。以下示例为 Windows PowerShell 源码版。其他平台可将解释器路径替换为虚拟环境内的 python，使用同样的模块命令，尚未做其他平台的打包验证。

## 可以直接交给 Dot 的任务

在项目根目录运行以下代码。保持默认拟合规则，先验证所选难度，试跑完成后执行一轮深入训练，保存返回的 JSON 以及训练报告。不要自动重复提交失败任务。

```powershell
$level = 13
$python = ".\.venv\Scripts\python.exe"
$common = @("-m","scripts.webui")
$smoke = & $python @common train --difficulty $level --preset quick --cycles 1 --resource-mode balanced --wait | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $smoke.state -ne "done" -or $smoke.difficulty -ne $level -or $smoke.done -ne 18) {
    throw "快速训练未通过，请检查状态和错误信息"
}
$job = & $python @common train --difficulty $level --preset deep --cycles 1 --resource-mode balanced --wait | ConvertFrom-Json
if ($LASTEXITCODE -ne 0 -or $job.state -ne "done" -or $job.difficulty -ne $level) {
    throw "训练未正常完成，请检查任务状态"
}
$job | ConvertTo-Json -Depth 40 | Set-Content -Encoding utf8 "runs/dot-$($job.id).json"
& $python @common report $job.id --difficulty $level | Set-Content -Encoding utf8 "runs/dot-$($job.id)-report.json"
```

快速训练也会积累经验。如需严格隔离验收数据，可对快速训练额外指定独立的 `--db runs/smoke.sqlite --port 8767`。首次构建后需要本地 Rust 引擎与匹配的赛季数据，训练无需外部大模型。

## 日常操作

- 只调整 `$level` 即可修改目标难度。检查 `difficulty` 字段以及报告中的 `engine.mode`。同难度快速、标准、深入分别为每轮 18、208、480 局，内部战斗分支另计。
- 临时服务在命令完成后退出。长期提供 HTTP 接口时先运行 `python -m scripts.webui --no-open`。若已有常驻工作台，命令会复用它。一次只跑一个任务。暂停或停止后可切换难度。
- 中断后，先用 `python -m scripts.webui status --difficulty 13` 确认状态，再用 `python -m scripts.webui resume <id> --difficulty 13 --wait` 恢复。跨进程查询、报告、回滚、续训均建议带原难度、规则、端口和数据库参数。
- HTTP 创建任务可直接传 `{"difficulty":13,"preset":"deep","cycles":1,"resourceMode":"balanced"}`。查询可附 `?difficulty=13` 或 `X-Difficulty: 13`。凭据保留在本机。详见 [Agent API](AGENT_API.md)。
- 最终汇报训练难度、规则、用时、验证种子数、新旧通关数、挽回与退步、是否晋级。不要将训练集表现或小样本最高成绩当作实机通关率。