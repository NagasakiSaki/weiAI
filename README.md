# weiAI · 卫戍协议决策研究室

**M8.1 支持独立规程 1–20，默认 13 级、上游拟合规则。** 在工作台首页选择难度，或使用命令行参数 `--difficulty 13`。同一服务同时只训练一个任务，暂停或结束后可切换难度。各难度与规则分别保存策略、成绩和进度。新版本使用独立训练库，保留旧库但不自动导入。

[交给 Dot 训练](docs/DOT_TRAINING.md) · 包含快速试跑、深入训练和报告导出命令。

在本机模拟《明日方舟》卫戍协议独立规程，比较运营策略、回看失败局面，训练与验证候选打法。当前研究数据包为 `act3autochess@V3_1_1`。项目不连接游戏客户端，不需要大模型账号。

**M8 的目标是让不同规则下的结果可以复查。** 默认模拟器采用上游拟合倍率，另有原表倍率可供对照。两者在中期存活上存在明显差异，尚无实机录像确认哪一种更准确。模拟成绩不能直接当作游戏通关率。

[验证数据与限制](docs/M8_VALIDATION.md) · [工作台](docs/WEBUI.md) · [Agent API](docs/AGENT_API.md) · [第三方说明](THIRD_PARTY.md)

## 从源码启动

已在 Windows 11 x64、Python 3.13 和 Rust GNU 工具链验证。准备 Git、Python 3.13、支持 Rust 2024 的 Rust 1.88 或更新版本及对应链接工具。首次安装需联网。以下命令在 PowerShell 项目根目录运行。

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m simulator.setup
.\.venv\Scripts\python.exe -m scripts.build_scenario
.\.venv\Scripts\python.exe -m scripts.webui
```

安装脚本按固定提交下载并构建上游 Rust 引擎，单独下载并校验上游赛季数据。研究构建在独立副本中加入多未来分叉与批量推演接口。安装完毕后可双击 `weiAI-Web.cmd` 启动。

打开 http://127.0.0.1:8765/ ，第一次建议选择「快速试跑」确认 18 局流程。关闭网页后需保留本地服务窗口。训练历史、凭据和模型保存在本机的 `runs/webui`，请勿提交。仅在可信本机使用。

## 对照与训练

```powershell
# 另开原表倍率工作台，使用独立端口和数据库
.\.venv\Scripts\python.exe -m scripts.webui --rules shipped --port 8766
# 运行一次默认倍率快速训练
.\.venv\Scripts\python.exe -m scripts.webui train --difficulty 13 --preset quick --cycles 1 --wait
# 跑集成测试
.\.venv\Scripts\python.exe -m unittest discover -s tests -q
```

每轮快速、标准、深入训练分别为 18、208、480 局，不含内部推演。快速模式用于检查流程。M6 和 M7 的参考数据来自旧引擎，请勿与 M8 跨规则排名。历史版本无法直接继承到新引擎。

## Windows 本地打包

```powershell
.\.venv\Scripts\python.exe -m pip install -r weiai/requirements.txt
.\.venv\Scripts\python.exe -m scripts.build_webui
```

双击 `dist/weiAI-Web.exe`，保留同级 `engine` 目录。公开版本提供源码与构建流程，不附带游戏数据、客户端资源、个人模型或可执行文件。

## 研发入口

- `environments/weigym.py` 提供 Gymnasium 单步交互、合法动作掩码、重采样分叉和 Rust 批量战术探测。
- `weiai/engine.py` 记录规则、程序和数据指纹，阻止不兼容的任务恢复与模型混用。
- `scripts/m8_compare.py` 对照两套冻结策略，`scripts/m8_parity.py` 比较 JS 与 Rust 的受控战斗。
- `scripts/webui.py` 提供本机 WebUI、CLI 与 HTTP API。
