# M8 · 引擎迁移与验证

2026-12-13，Windows 11 x64，Python 3.13，独立规程 20，数据包 act3autochess@V3_1_1。M8 迁移模拟器与实验接口，未训练新的决策网络。

## 对照结果

固定历史面板的前 16 个种子，分别重跑 M6.5 Future 和未加载用户检查点的 M7 AdaptiveFuture。每行 32 局，使用相同策略代码和赛季数据。这是开发回归样本，已在历史实验中使用。没有据此选择或晋级模型。

| 引擎与规则 | M6.5 到达 Boss | M6.5 通关 | M7 到达 Boss | M7 通关 | M7 平均通过轮数 |
|---|---:|---:|---:|---:|---:|
| [v0.2.0](../reports/M8-old.json) | 8 | 5 | 8 | 3 | 11.13 |
| [v0.2.2 默认拟合](../reports/M8-new.json) | 0 | 0 | 0 | 0 | 7.69 |
| [v0.2.2 原表](../reports/M8-shipped.json) | 7 | 2 | 7 | 3 | 10.88 |

上游对重复的单人 15–20 难度表采用多人锚点插值。只切换倍率就显著改变本批样本的中期存活表现。不能据此判定实机倍率，也不能把 0/16 外推为总体胜率。另对前 4 个种子设置 [统一 2 倍时钟](../reports/M8-clock.json)，两套策略均未到 Boss，无法验证 Boss 计时是否准确。

### 复查命令

```powershell
.\.venv\Scripts\python.exe -m scripts.m8_compare runs/fitted.json
$env:SIMCORE_SOLO_SCALE = "shipped"
.\.venv\Scripts\python.exe -m scripts.m8_compare runs/shipped.json
Remove-Item Env:SIMCORE_SOLO_SCALE
```

旧版对照需另备 v0.2.0 且带研究补丁的 simcore，使用 `--binary` 指定。另用 `-m scripts.m8_preflight` 核查源码、发布目录和历史面板。

## 精度边界

- [上游 v0.2.2](https://github.com/134820134820/Arknights-Stronghold-Rust/releases/tag/v0.2.2) 提交 b3b701de4012a761846a9f2ee6a571d3b516fc54，赛季表继续使用 v0.2.0 数据。attackTiming、skillBegin、skillLayers、bornDelay 均缺失，程序保留上游默认值或估算。未伪造缺失数据。
- [受控战斗明细](../reports/M8-parity.json) 使用 JS 0.4.2 和 Rust 在同一示例波次上对比 4 个方案、3 个种子。12 组通关判定均相同，11 组漏怪一致。方案 1、种子 1 中 JS 漏 6、Rust 漏 5。该样本不代表全地图精度。
- 若要复查 JS 对照，另行将 [Stronghold-Protocol](https://github.com/sganggs/Stronghold-Protocol/tree/8c3c6696019b86a3c2340ff0382a557762913ea2) 放在 `.upstreams/Stronghold-Protocol`，安装 Node 和 weiai/requirements.txt 后运行 `python -m scripts.m8_parity`。常规 WebUI 无需 JS 对照引擎。
- 后续需用实机同阵容录像记录中期敌人血量、首个漏怪帧与 Boss 计时。校准后再冻结新样本进行独立验收。

## 工程验证

- Rust 上游工作区 136 项测试通过。发布源码目录下 84 项 Python 测试通过。集成测试使用本地构建的两套 Rust 程序。
- 5 个历史测试受规则影响。四人胜局用新版本重新生成，覆盖两个测试。R14 分叉和反事实站位测试明确使用原表配置。原种子 40 的 hammer 策略在新版原表下未通关，改为校验该 Boss 的剩余生命与伤害，并在种子 1871685080 增加真实通关断言。
- 打包版通过浏览器发起、关页续跑、报告指纹核对、未授权请求拒绝和 390 像素视口检查。两种倍率分别完成 18 局试跑，强制混用训练库被拒绝。
- 数据库标识覆盖普通和研究二进制、核心数据、四个可选表、规则覆盖参数。改动后使用新的 `--db` 路径。先保留旧库及匹配程序再升级。
- WeiGym 的 `reset`、`step` 兼容 Gymnasium。仅向策略提供观测与动作掩码。整备期用 `with env.scenario(world) as branch` 采样独立未来，离开上下文释放分支。`env.probes(worlds, indices)` 在一次请求中按未来和候选排列返回生命、漏怪、Boss 伤害、击杀及胜负标记。候选限当前菜单中的结束、移动或装备，单次最多 4096 个组合。world 由评估器独立生成，不能取真实局种子。