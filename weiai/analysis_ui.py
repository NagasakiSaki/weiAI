"""Scenario editor, deployment diagram and asynchronous comparison of battle results."""
from dataclasses import replace
from statistics import mean

from PySide6.QtCore import Qt, QThread
from PySide6.QtWidgets import (
    QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTextBrowser,
    QVBoxLayout, QWidget,
)

from .battle import validate_pack
from .pool import BattlePool
from .search import search, compare, SEEDS, rank
from .combat import skill_uptime


def select_scenario(parent, pack, pos):
    dialog = QDialog(parent)
    dialog.setWindowTitle("战场与装备")
    dialog.resize(610, 580)
    layout = QVBoxLayout(dialog)
    form = QFormLayout()
    layout.addLayout(form)
    lanes = QComboBox()
    lanes.addItem("仅比较面板", "")
    for key, lane in pack.lanes.items():
        lanes.addItem(lane.name, key)
    lanes.setCurrentIndex(lanes.findData(pos.lane))
    form.addRow("普通地图 · 路线", lanes)
    wave = QSpinBox()
    wave.setRange(1, 24)
    wave.setValue(pos.wave_size)
    form.addRow("同种敌人数", wave)
    equipment = []
    for i in range(2):
        choice = QComboBox()
        choice.addItem("无", "")
        for key, gear in pack.gear.items():
            choice.addItem(gear.name, key)
            choice.setItemData(choice.count() - 1, gear.description, Qt.ItemDataRole.ToolTipRole)
        if i < len(pos.equipment):
            choice.setCurrentIndex(choice.findData(pos.equipment[i]))
        form.addRow(f"可分配装备 {i + 1}", choice)
        equipment.append(choice)
    hint = QLabel("装备按已持有且尚未穿戴处理，求解器自动分配。层数填写战斗开始时的累计值，"
                  "与激活人数分开计算。")
    hint.setWordWrap(True)
    layout.addWidget(hint)
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    layout.addWidget(scroll)
    group = QGroupBox("盟约层数")
    scroll.setWidget(group)
    grid = QGridLayout(group)
    layers = {}
    for i, (key, bond) in enumerate(pack.bonds.items()):
        n = QSpinBox()
        n.setRange(0, 999)
        n.setValue(dict(pos.layers).get(key, 0))
        title = QLabel(bond.name)
        title.setToolTip(bond.description)
        grid.addWidget(title, i // 3, (i % 3) * 2)
        grid.addWidget(n, i // 3, (i % 3) * 2 + 1)
        layers[key] = n
    buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
    buttons.button(QDialogButtonBox.StandardButton.Ok).setText("应用")
    buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("取消")
    buttons.accepted.connect(dialog.accept)
    buttons.rejected.connect(dialog.reject)
    layout.addWidget(buttons)
    while dialog.exec():
        updated = replace(pos, lane=lanes.currentData(), wave_size=wave.value(),
                          equipment=tuple(c.currentData() for c in equipment if c.currentData()),
                          layers=tuple((key, n.value()) for key, n in layers.items() if n.value()))
        try:
            updated.validate(pack)
            return updated
        except ValueError as err:
            QMessageBox.warning(parent, "请调整局面", str(err))
    return pos


ARROWS = {"RIGHT": "→", "LEFT": "←", "UP": "↑", "DOWN": "↓"}


def draw_board(grid, pack, pos, plan):
    lane = pack.lanes[pos.lane]
    path = lane.route(pack.enemies[pos.enemy].flying)
    occupied = {point.tile: key for key, point in plan.places.items()}
    for row in range(9, 13):
        for col in range(2, 11):
            tile = (row, col)
            text = ""
            bg, fg = "#e6ebed", "#708188"
            if tile in lane.tiles or tile in lane.high:
                text = "高台" if tile in lane.high else "·"
                bg = "#f5f8f9"
            if tile in path:
                bg, fg = "#ffebbe", "#89500b"
                text = str(path.index(tile) + 1)
            if tile == path[0]:
                text = "入口"
            elif tile == path[-1]:
                text = "目标"
            if tile in occupied:
                key = occupied[tile]
                text = pack.units[key].name + "\n" + ARROWS[plan.places[key].direction]
                bg, fg = ("#885408" if tile in path else "#12675f"), "white"
            cell = QLabel(text)
            cell.setAlignment(Qt.AlignmentFlag.AlignCenter)
            cell.setMinimumHeight(42)
            cell.setStyleSheet(f"background:{bg};color:{fg};border-radius:4px;font-size:12px")
            cell.setToolTip(f"行 {row} · 列 {col}")
            grid.addWidget(cell, 12 - row, col - 2)


class BattleWorker(QThread):
    def __init__(self, pack, pos, plans, pool=None, seconds=None):
        super().__init__()
        self.inputs = pack, pos, plans
        self.pool = pool
        self.seconds = seconds
        self.found = None
        self.results = []
        self.errors = []

    def run(self):
        pack, pos, plans = self.inputs
        try:
            if self.pool is None:
                self.pool = BattlePool(pack, pos)
            else:
                validate_pack(pack, pos)
            if self.seconds:
                self.found = search(self.pool, plans, budget=self.seconds * 400, seconds=self.seconds)
                return
            cases = [(0, next(p for p in plans if not p.buy))]
            cases.extend((i, p) for i, p in enumerate(plans[:3], 1) if p.buy)
            self.results.extend(self.pool.run(cases, SEEDS))
            if self.pool.paths:
                self.results.extend(self.pool.run(cases, SEEDS, "Rust"))
            elif self.pool.note:
                self.errors.append(self.pool.note)
        except Exception as exc:
            self.errors.append("推演失败 · " + str(exc))


def drift_text(data):
    if not data:
        return ""
    return (f"JS / Rust 配对 {data['n']} 场，结局、漏怪或击杀不同 {data['outcome_diff']} 场，"
            f"无漏判定不同 {data['clear_diff']} 场。平均绝对差：漏怪 {data['leak_mae']:.2f}，"
            f"伤害 {data['damage_mae']:.0f}，时间 {data['time_mae']:.2f} 秒。")


def search_text(pack, plans, result, workers):
    p = result.plan
    origin = plans[result.origin]
    names = lambda keys: "、".join(pack.units[k].name for k in keys) or "无"
    def summary(rows):
        return f"无漏 {sum(r.cleared for r in rows)}/{len(rows)}，平均漏 {mean(r.leaks for r in rows):.2f}"
    lines = [f"静态首选 → 搜索推荐（JS 复核）    {summary(result.before)} → {summary(result.after)}",
             f"购入 {names(p.buy)}    换下 {names(p.bench)}    花费 {p.cost} 金币",
             f"相对静态第 {result.origin + 1} 套的调整"]
    for k, point in p.places.items():
        old = origin.places[k]
        if old != point:
            lines.append(f"{pack.units[k].name}  {old.tile}{ARROWS[old.direction]}  改为  "
                         f"{point.tile}{ARROWS[point.direction]}")
    for item in sorted(set(sum(p.items.values(), ()) + sum(origin.items.values(), ()))):
        def owner(plan):
            return next((pack.units[k].name for k, v in plan.items.items() if item in v), "未穿戴")
        if owner(p) != owner(origin):
            lines.append(f"{pack.gear[item].name}  {owner(origin)} → {owner(p)}")
    if len(lines) == 3:
        lines[-1] += "：保持原部署"
    lines.extend([f"{workers} 进程 · {result.engine} 初筛 {result.count} 套 · JS 复核 {result.finalists} 套"
                  f" · 耗时 {result.elapsed:.2f} 秒 · 种子 1、7、19",
                  drift_text(result.calibration), result.note])
    return "\n".join(lines)


def results_text(results):
    lines = []
    for engine in dict.fromkeys(row.engine for row in results):
        rows = [row for row in results if row.engine == engine]
        lines.append(engine + "    无漏过关    平均漏怪    平均击杀    平均伤害    耗时    超时")
        rankings = {}
        for i in sorted({row.index for row in rows}):
            subset = [row for row in rows if row.index == i]
            label = f"方案 {i}" if i else "原阵容"
            wins = sum(row.cleared for row in subset)
            leaks = mean(row.leaks for row in subset)
            kills = mean(row.killed for row in subset)
            damage = mean(row.damage for row in subset)
            time = mean(row.seconds for row in subset)
            timeouts = sum(row.reason == "timeout" for row in subset)
            lines.append(f"{label}     {wins}/{len(subset)}         {leaks:.2f}          {kills:.2f}"
                         f"          {damage:.0f}       {time:.1f} 秒     {timeouts}")
            # Fast leaks must never win a tie on completion time.
            rankings[label] = rank(subset)
        best = min(rankings.values())
        lines.append("本波表现最佳    " + "、".join(k for k, v in rankings.items() if v == best) + "\n")
    js = [r for r in results if r.engine == "JS"]
    rust = [r for r in results if r.engine == "Rust"]
    if js and rust:
        lines.append(drift_text(compare(js, rust)))
    return "\n".join(lines)


class Analysis(QDialog):
    def __init__(self, parent, index):
        super().__init__(parent)
        self.pack, self.pos, self.plans = parent.pack, parent.pos, parent.plans
        self.worker = None
        self.pool = self.found = None
        self.finished.connect(self.cleanup)
        self.setWindowTitle("方案推演 · 站位与战斗验证")
        self.resize(880, 790)
        layout = QVBoxLayout(self)
        head = QHBoxLayout()
        layout.addLayout(head)
        self.selector = QComboBox()
        self.selector.addItem("原阵容 · 同样优化装备与站位")
        for i, plan in enumerate(self.plans[:3], 1):
            self.selector.addItem(f"方案 {i}    {parent.names(plan.buy) or '维持阵容'}")
        self.selector.setCurrentIndex(index + 1)
        head.addWidget(self.selector, 1)
        self.run_button = QPushButton("验证原阵容和前三方案")
        self.run_button.setObjectName("save")
        self.run_button.clicked.connect(lambda: self.simulate())
        head.addWidget(self.run_button)
        self.duration = QComboBox()
        for seconds in (1, 5, 30):
            self.duration.addItem(f"初筛 {seconds} 秒", seconds)
        self.duration.setCurrentIndex(1)
        head.addWidget(self.duration)
        self.optimize = QPushButton("搜索布阵")
        self.optimize.clicked.connect(lambda: self.simulate(self.duration.currentData()))
        head.addWidget(self.optimize)
        lane = self.pack.lanes[self.pos.lane]
        enemy = self.pack.enemies[self.pos.enemy]
        layout.addWidget(QLabel(f"{lane.name}    /    {enemy.name} × {self.pos.wave_size}    /    "
                                "路径数字为行进顺序，棕色为路径上的干员"))
        self.grid = QGridLayout()
        self.grid.setSpacing(4)
        layout.addLayout(self.grid)
        self.info = QTextBrowser()
        self.info.setMinimumHeight(105)
        layout.addWidget(self.info)
        self.report = QTextBrowser()
        self.report.setMinimumHeight(145)
        layout.addWidget(self.report)
        self.report.setPlainText("点击验证以运行受控单波战斗。首名敌人在第 1 秒出现，间隔 2 秒，"
                                 "每场上限 60 秒。种子 1、7、19 用于配对比较。\n"
                                 "搜索布阵会尝试移动、转向、交换与装备重分配。初筛按批次停止，"
                                 "另需时间复核。优先无漏，其次减少超时和漏怪。")
        note = QLabel("单波模拟仅验证当前部署。不同引擎的技能实现和时序可能存在差异，结果不代表整局胜率。")
        note.setObjectName("muted")
        note.setWordWrap(True)
        layout.addWidget(note)
        self.selector.currentIndexChanged.connect(self.refresh)
        self.refresh()

    def refresh(self):
        i = self.selector.currentIndex()
        if i > min(3, len(self.plans)):
            plan = self.found.plan
        else:
            plan = self.plans[i - 1] if i else next(p for p in self.plans if not p.buy)
        while self.grid.count():
            self.grid.takeAt(0).widget().deleteLater()
        draw_board(self.grid, self.pack, self.pos, plan)
        lines = []
        for key, point in plan.places.items():
            unit = self.pack.units[key]
            skill = unit.skill.name if unit.skill else "无技能"
            items = "、".join(self.pack.gear[k].name for k in plan.items.get(key, ())) or "无装备"
            lines.append(f"{unit.name}   {point.tile} {ARROWS[point.direction]}    {skill} · 估计占空比 "
                         f"{skill_uptime(unit):.0%}    射程覆盖 {point.covered} 格    {items}")
        for key, state in plan.bonds.items():
            if state["active"]:
                bond = self.pack.bonds[key]
                lines.append(f"\n{bond.name} · {state['tier']} 档 · {state['layers']} 层    {bond.description}")
        self.info.setPlainText("\n".join(lines) or "空阵容")

    def cleanup(self):
        if self.pool:
            self.pool.close()
            self.pool = None

    def simulate(self, seconds=None):
        self.run_button.setEnabled(False)
        self.optimize.setEnabled(False)
        self.report.setPlainText("正在搜索并复核候选部署…" if seconds else "正在按相同种子验证各套部署…")
        self.worker = BattleWorker(self.pack, self.pos, self.plans, self.pool, seconds)
        self.worker.finished.connect(self.complete)
        self.worker.start()

    def complete(self):
        self.pool = self.worker.pool
        self.optimize.setEnabled(True)
        self.run_button.setEnabled(True)
        if self.worker.found:
            if self.found is None:
                self.found = self.worker.found
                self.selector.addItem("搜索推荐 · JS 复核")
            self.found = self.worker.found
            self.selector.setCurrentIndex(self.selector.count() - 1)
            self.refresh()
            self.report.setPlainText(search_text(self.pack, self.plans, self.found, self.pool.workers))
            return
        self.report.setPlainText(results_text(self.worker.results) + "\n".join(self.worker.errors)
                                 + "\n种子 1、7、19 · 上限 60 秒 · 超时计失败 · "
                                 "依次比较无漏次数、超时、漏怪、击杀、无漏用时和伤害")

    def reject(self):
        if not self.run_button.isEnabled():
            self.report.setPlainText("战斗仍在运行，结算完成后可关闭。")
            return
        super().reject()
