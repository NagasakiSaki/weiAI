# weiAI 自动训练与 Agent 接入

**M8.1 支持独立规程 1–20，默认 13 级、上游拟合规则。** 在工作台首页选择难度，或使用命令行参数 `--difficulty 13`。同一服务同时只训练一个任务，暂停或结束后可切换难度。各难度与规则分别保存策略、成绩和进度。新版本使用独立训练库，保留旧库但不自动导入。

[交给 Dot 训练](DOT_TRAINING.md) · 包含快速试跑、深入训练和报告导出命令。

适用于本仓库的独立规程数据包。无需 Codex、外部模型、联网或云端账号。自动化发生在本机模拟器内，不操作游戏客户端。

创建任务时可传整数 `difficulty`（1–20）。查询时可传 `?difficulty=7` 或请求头 `X-Difficulty: 7`。建议始终显式指定难度。同一服务共用本机令牌。7 级拟合库为 `lab-m81-fitted-d7.sqlite`。

默认训练库为 `runs/webui/lab-m81-fitted.sqlite`。使用 `--rules shipped --port 8766` 切换到原表倍率独立服务，凭据为 `lab-m81-shipped.token`。查询和控制命令须使用同一组参数。详见 [M8 验证](M8_VALIDATION.md)。

## 最短路径

在项目根目录执行下面这条命令即可启动无人值守训练（支持按时长、局数、目标胜率或早停条件运行）：

```powershell
.\dist\weiAI-Web.exe train --duration 120 --resource-mode unattended --goal target_50 --wait
```

也支持按固定轮次运行（兼容旧版）：

```powershell
.\dist\weiAI-Web.exe train --cycles 3 --wait
```

没有工作台时，`train` 或 `resume` 会在前台启动临时服务，等待本任务结束后退出。运行时可打开 http://127.0.0.1:8765/ 。若已有常驻工作台，命令会提交给它，省略 `--wait` 即提交后返回。需要持续提供 HTTP 接口时，双击桌面快捷方式或执行以下命令并保留进程：

```powershell
.\dist\weiAI-Web.exe --no-open
```

命令输出为 JSON。以下示例在另一窗口执行，按需选用。源码运行可将可执行文件替换为 `.venv\Scripts\python.exe -m scripts.webui`。

```powershell
$exe = ".\dist\weiAI-Web.exe"
$sys = & $exe system | ConvertFrom-Json
$job = & $exe status | ConvertFrom-Json
& $exe pause $job.id
# 等待 status 显示 paused 后再恢复
& $exe resume $job.id --wait
& $exe stop $job.id
& $exe report $job.id
& $exe models
& $exe rollback <version_id>
& $exe model $job.id
```

`status [id]` 查询当前任务或指定任务。`system` 查询本机 CPU、物理内存、磁盘、供电状态与动态并发推荐值。`models` 与 `rollback <version_id>` 管理已保存的策略版本。等待训练结束时 `paused` 或 `failed` 退出码为 2。一个工作台同时处理一个任务，`--port` 和 `--db` 必须与服务一致。

## HTTP v1 与 OpenAPI

默认凭据文件为项目的 `runs/webui/lab-m81-fitted.token`，首次启动服务时生成。独立移动发行包后位于可执行文件旁的 `runs/webui` 目录。自定义数据库时将 `.sqlite` 后缀替换为 `.token`。仅供本机可信程序使用，禁止将文件内容写入提示词、日志或仓库。OpenAPI 3.1 完整接口定义可通过 `GET http://127.0.0.1:8765/api/v1/openapi.json` 获取。

```powershell
$base = "http://127.0.0.1:8765/api/v1"
$token = (Get-Content -Raw .\runs\webui\lab-m81-fitted.token).Trim()
$headers = @{ Authorization = "Bearer $token" }

# 查询实时资源调度状态
Invoke-RestMethod -Uri "$base/system" -Headers $headers

# 创建 2 小时无人值守训练任务
$body = '{"difficulty":13,"goal":"target_50","durationMinutes":120,"resourceMode":"unattended","preset":"standard"}'
$job = Invoke-RestMethod -Method Post -Uri "$base/jobs" -Headers $headers -ContentType "application/json" -Body $body
$url = "$base/jobs/$($job.id)"

# 动态调整预算
Invoke-RestMethod -Method Patch -Uri "$url/budget" -Headers $headers -ContentType "application/json" -Body '{"durationMinutes":180,"resourceMode":"balanced"}'

do {
    Start-Sleep -Seconds 5
    $job = Invoke-RestMethod -Uri $url -Headers $headers
} while ($job.state -in "running","pausing","stopping")

# 获取训练报告与失败原因归因
Invoke-RestMethod -Uri "$url/report?format=markdown" -Headers $headers -OutFile "$($job.id).md"
Invoke-RestMethod -Uri "$url/failures" -Headers $headers
```

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/api/v1/openapi.json` | 获取 OpenAPI 3.1 接口文档 |
| GET | `/api/v1/system` | 查询实时 CPU、内存、磁盘、供电与动态并发路数 |
| GET | `/api/v1/jobs` | 当前运行任务或最近自动任务状态 |
| POST | `/api/v1/jobs` | 创建自动训练计划（支持 `difficulty`、`goal`、`preset`、`cycles`、`durationMinutes`、`maxGames`、`targetWinRate`、`stopNoImprove`、`resourceMode`、`workers`） |
| GET | `/api/v1/jobs/{id}` | 任务进度、经验数、质量评估（M7.4）、失败归因（M7.2）与 ETA |
| POST | `/api/v1/jobs/{id}/pause` | 结算在途对局后暂停，空请求体 |
| POST | `/api/v1/jobs/{id}/resume` | 从断点恢复任务，空请求体 |
| POST | `/api/v1/jobs/{id}/stop` | 安全停止任务并保存最佳模型与报告，空请求体 |
| PATCH | `/api/v1/jobs/{id}/budget` | 动态修改运行中或已暂停任务的时长、轮数、局数或资源模式 |
| GET | `/api/v1/jobs/{id}/model` | 完成后导出采用的偏好表、策略基因组与价值/优势模型 |
| GET | `/api/v1/jobs/{id}/report` | 获取训练分析报告（支持 `?format=json\|markdown`） |
| GET | `/api/v1/jobs/{id}/failures` | 获取失败分类统计与样本库规模 |
| GET | `/api/v1/jobs/{id}/comparison` | 获取新旧策略配对胜负、McNemar 检验与行为变化率 |
| GET | `/api/v1/models` | 列出所有已保存模型版本 |
| GET | `/api/v1/models/best` | 获取历史最佳模型版本 |
| POST | `/api/v1/models/{versionId}/rollback` | 一键回滚当前采用策略到指定版本 |
| POST | `/api/v1/candidates` | 提交候选策略配置（`name`、`params`、`table`） |
| GET | `/api/v1/recommendations` | 获取 AI 下一步训练建议（默认完全离线；显式传 `?external=1` 且配置环境变量时调用可选外部适配器） |

请求使用 `127.0.0.1` 和 Bearer 头，不带 `Origin`。错误状态包括 400 参数或状态冲突、403 凭据或来源错误、404 任务或模型不存在。

## 可选外部大模型分析适配层

系统内置离线分析器，无需任何外部模型即可完成失败归因、研究假设生成与下一轮课程规划。仅当用户主动设置环境变量 `WEIAI_LLM_ENDPOINT` 与 `WEIAI_LLM_API_KEY`（可选 `WEIAI_LLM_MODEL`）并显式请求 `?external=1` 时，才向指定 OpenAI 兼容接口发送脱敏后的统计摘要。程序永不将密钥写入代码、数据库或日志。

## 训练与判定机制

| preset | 回溯局 | 复选种子 × 候选 | 验证种子 × 2 | 计入轮数基数 |
|---|---:|---:|---:|---:|
| quick | 4 | 2 × 4 | 3 × 2 | 18 |
| standard | 32 | 12 × 4 | 64 × 2 | 208 |
| deep | 96 | 32 × 4 | 128 × 2 | 480 |

每轮训练从当前最佳策略（或首轮 `M6.5` 基线）的失败回溯中提取多决策反事实样本、失败分类标签与公开状态特征，同时更新经验偏好表、正则化状态价值/优势模型（`ValuePolicyModel`）以及课程引导进化的策略基因组（`StrategyGenome`）。第 2 轮起自动根据失败频率、可改善空间、历史学习收益和不确定性动态调度训练重点，并保留 20%–45% 随机探索。

**严格防泄漏**：训练、复选与独立验证在互斥随机种子区间抽样，验证集与冻结测试集绝不回流到训练集或失败样本库。候选须同时胜出复选、独立验证至少 32 对、净胜场增加且双侧精确 McNemar 检验 `p <= 0.05 / min(12, cycles)` 才晋级并注册新模型版本。
