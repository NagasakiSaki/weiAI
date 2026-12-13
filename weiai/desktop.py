"""Offline Qt client. All decisions are computed by weiai.planner."""
from collections import Counter
from dataclasses import replace
from pathlib import Path
import sys

from PySide6.QtCore import QIODevice, QSaveFile, Qt
from PySide6.QtGui import QIcon, QPainter, QPixmap, QColor, QPen
from PySide6.QtWidgets import (
    QApplication, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout,
    QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMainWindow,
    QMessageBox, QPushButton, QScrollArea, QSpinBox, QTextBrowser, QVBoxLayout, QWidget,
)

from weiai.packs import default_root, discover
from weiai.analysis_ui import Analysis, select_scenario
from weiai.solo_ui import SoloDialog
from simulator.runtime import GAME_VERSION
from weiai.planner import Position, explain_difference, solve


ROLES = {"PIONEER": "先锋", "WARRIOR": "近卫", "TANK": "重装", "SNIPER": "狙击",
         "CASTER": "术师", "MEDIC": "医疗", "SUPPORT": "辅助", "SPECIAL": "特种"}
STYLE = """
QWidget {color:#19353c; font: 14px "Microsoft YaHei UI";}
QMainWindow, QScrollArea, QWidget#body {background:#eff3f4; border:none;}
QFrame#panel,QDialog,QTextBrowser {background:white; border:1px solid #dce5e7;border-radius:12px;}
QFrame#header {background:#112f36;}
QLabel {background:transparent;border:none;}
QLabel#logo {font:bold 22px "Segoe UI";color:#78ead1;}
QLabel#sub {color:#c3d6d9;}
QLabel#title {font:bold 24px "Microsoft YaHei UI";}
QLabel#h {font:bold 16px "Microsoft YaHei UI";}
QLabel#muted {color:#5d727a;font-size:13px;}
QLabel#accent {color:#007965;font-weight:bold;}
QPushButton,QComboBox,QSpinBox,QLineEdit {background:white;border:1px solid #cfdcde;
 border-radius:7px; padding:7px 12px;min-height:20px;}
QPushButton:hover,QComboBox:hover,QLineEdit:focus {border-color:#139884;background:#effaf7;}
QPushButton:pressed {background:#d0efe9;}
QPushButton#nav {background:#1b3e46;color:#e2f1f1;border-color:#36565c;}
QPushButton#nav:hover {background:#2f565b;}
QPushButton#save {background:#7ae4c9;color:#103f39;border-color:#7ae4c9;font-weight:bold;}
QPushButton#save:hover {background:#a0f6df;}
QPushButton#slot,QPushButton#offer {text-align:left;background:#f6f9fa;padding:8px 10px;
 font-size:13px;border:1px solid #e1e9eb;}
QPushButton#offer {background:#fffbf2;border-color:#eee2c3;color:#73501d;}
QPushButton#slot:hover,QPushButton#offer:hover {border-color:#008f79;background:#e5f6f2;}
QPushButton#empty {color:#617c84;border:1px dashed #cddadc;background:#fcfdfd;}
QPushButton#slot,QPushButton#offer,QPushButton#empty {min-height:42px;}
QPushButton#empty:hover {color:#007860;border-color:#007860;}
QPushButton#plan {text-align:left; padding:10px 14px;background:#f6f9f9;border-color:#e2eaec;}
QPushButton#plan:checked {background:#0e5b54;color:white;border-color:#0e5b54;}
QPushButton#plan:hover {border-color:#06a28d;}
QListWidget {border:1px solid #dce6e7;outline:none;background:white;border-radius:6px;}
QListWidget::item {padding:9px;}
QListWidget::item:selected {color:#005848;background:#d7f5ec;}
QToolTip {background:#13343b;color:white;padding:5px;}
"""


def mark():
    pix = QPixmap(64, 64)
    pix.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pix)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setBrush(QColor("#11373b"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(0, 0, 64, 64, 14, 14)
    pen = QPen(QColor("#76ebcb"), 6)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    for x, y, u, v in [(11, 17, 23, 46), (23, 46, 32, 27), (32, 27, 41, 46), (41, 46, 53, 17)]:
        painter.drawLine(x, y, u, v)
    painter.end()
    return QIcon(pix)


def label(text, style=""):
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    widget.setObjectName(style)
    return widget


def button(text, action, style=""):
    widget = QPushButton(text.replace("&", "&&"))
    widget.setObjectName(style)
    widget.clicked.connect(action)
    widget.setCursor(Qt.CursorShape.PointingHandCursor)
    return widget


def box(parent, horizontal=False, style="", margin=0, gap=10):
    frame = QFrame()
    frame.setObjectName(style)
    parent.addWidget(frame)
    layout = QHBoxLayout(frame) if horizontal else QVBoxLayout(frame)
    layout.setContentsMargins(margin, margin, margin, margin)
    layout.setSpacing(gap)
    return layout


def clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget:
            widget.hide()
            widget.deleteLater()


def example(pack):
    # Stratified sample across tiers; no operator IDs are assumed stable.
    units = sorted(pack.units, key=lambda key: (pack.units[key].tier, key))
    size = min(len(units), min(5, pack.capacity) + pack.shop_size)
    sample = [units[i * len(units) // size] for i in range(size)]
    split = min(5, pack.capacity, size // 2)
    field = tuple(sample[:split])
    shop = tuple(sample[split:split + pack.shop_size])
    enemy = min(pack.enemies, key=lambda k: (pack.enemies[k].flying, abs(pack.enemies[k].defense - 500)))
    return Position(enemy, 8, field, shop, next(iter(pack.lanes), ""))


class Picker(QDialog):
    def __init__(self, parent, title, entries, removable=False):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(490, 525)
        self.choice = None
        layout = QVBoxLayout(self)
        layout.setContentsMargins(18, 18, 18, 18)
        layout.addWidget(label(title, "h"))
        search = QLineEdit()
        search.setPlaceholderText("输入名称或关键词筛选")
        layout.addWidget(search)
        items = QListWidget()
        layout.addWidget(items)
        for key, text in entries:
            item = QListWidgetItem(text)
            item.setData(Qt.ItemDataRole.UserRole, key)
            items.addItem(item)

        def filter_items(text):
            first = None
            for index in range(items.count()):
                item = items.item(index)
                item.setHidden(text.strip().casefold() not in item.text().casefold())
                if not item.isHidden() and first is None:
                    first = item
            items.setCurrentItem(first)

        def accept_choice():
            item = items.currentItem()
            if item and not item.isHidden():
                self.choice = item.data(Qt.ItemDataRole.UserRole)
                self.accept()

        search.textChanged.connect(filter_items)
        items.itemActivated.connect(accept_choice)
        filter_items("")
        actions = box(layout, True)
        if removable:
            remove = button("移除此干员", self.accept)
            remove.setAutoDefault(False)
            actions.addWidget(remove)
        actions.addStretch()
        actions.addWidget(button("取消", self.reject))
        ok = button("选用", accept_choice, "save")
        ok.setDefault(True)
        actions.addWidget(ok)


class Workbench(QMainWindow):
    def __init__(self, packs):
        super().__init__()
        self.setWindowTitle("weiAI   ·   卫戍协议决策研究室")
        self.resize(1150, 780)
        self.setMinimumSize(890, 550)
        self.drafts = {}
        main = QWidget()
        self.setCentralWidget(main)
        layout = QVBoxLayout(main)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = box(layout, True, "header", 13)
        header.addSpacing(12)
        header.addWidget(label("weiAI", "logo"))
        header.addWidget(label("   /   卫戍协议决策研究室", "sub"))
        header.addStretch()
        for title, action in [("版本对比", self.compare), ("数据目录", self.change_root), ("打开局面", self.open_file)]:
            header.addWidget(button(title, action, "nav"))
        header.addWidget(button("保存局面", self.save_file, "save"))
        header.addSpacing(10)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        layout.addWidget(scroll)
        body = QWidget()
        body.setObjectName("body")
        scroll.setWidget(body)
        content = QVBoxLayout(body)
        content.setContentsMargins(26, 18, 26, 18)
        content.setSpacing(14)
        title = box(content, True)
        title.addWidget(label("阵容推演", "title"))
        self.identity = label("", "muted")
        title.addWidget(self.identity)
        title.addStretch()
        self.solo = button("独立规程 13 · 整局复盘", self.show_solo, "save")
        title.addWidget(self.solo)
        title.addWidget(button("载入示例", self.reset_example))
        title.addWidget(button("清空阵容与商店", self.clear_units))
        controls = box(content, True, "panel", 14)
        self.versions = QComboBox()
        self.versions.currentIndexChanged.connect(self.switch)
        self.enemy = button("", self.pick_enemy)
        self.gold = QSpinBox()
        self.gold.setRange(0, 999)
        self.gold.setMinimumWidth(95)
        self.gold.valueChanged.connect(self.set_gold)
        for text, widget, stretch in [("赛季版本", self.versions, 2), ("目标敌人", self.enemy, 4), ("金币", self.gold, 0)]:
            controls.addWidget(label(text, "muted"))
            controls.addWidget(widget, stretch)
        setup = box(content, True)
        setup.addWidget(button("地图、装备与层数", self.configure))
        self.scenario = label("", "muted")
        self.scenario.setWordWrap(True)
        setup.addWidget(self.scenario, 1)
        self.analysis = button("查看布阵与战斗验证", self.show_analysis, "save")
        setup.addWidget(self.analysis)
        columns = box(content, True, gap=16)
        left = box(columns, gap=14)
        self.grids = {}
        self.counters = {}
        for key, name in (("field", "场上干员"), ("shop", "商店候选")):
            panel = box(left, style="panel", margin=16)
            head = box(panel, True)
            head.addWidget(label(name, "h"))
            self.counters[key] = label("", "accent")
            head.addWidget(self.counters[key])
            head.addStretch()
            head.addWidget(label("点击格子编辑", "muted"))
            grid = QGridLayout()
            grid.setSpacing(8)
            self.grids[key] = grid
            panel.addLayout(grid)
        bonds = box(left, style="panel", margin=16)
        bonds.addWidget(label("当前盟约", "h"))
        self.bond_text = label("", "muted")
        self.bond_text.setWordWrap(True)
        bonds.addWidget(self.bond_text)
        reason = box(left, style="panel", margin=16)
        self.why_title = label("", "h")
        reason.addWidget(self.why_title)
        self.why = label("", "muted")
        self.why.setWordWrap(True)
        reason.addWidget(self.why)
        left.addStretch()
        right = box(columns, style="panel", margin=18, gap=10)
        columns.setStretch(0, 6)
        columns.setStretch(1, 4)
        head = box(right, True)
        head.addWidget(label("推荐方案", "h"))
        head.addStretch()
        self.count = label("", "muted")
        head.addWidget(self.count)
        self.ranking = box(right)
        self.summary = label("", "accent")
        right.addWidget(self.summary)
        self.detail = label("")
        self.detail.setWordWrap(True)
        right.addWidget(self.detail)
        right.addStretch()
        right.addWidget(button("查看评分依据与限制", self.explain))
        content.addStretch()
        self.load_packs(packs)

    def load_packs(self, packs):
        self.packs = packs
        self.versions.blockSignals(True)
        self.versions.clear()
        self.versions.addItems([p.label for p in packs])
        self.versions.blockSignals(False)
        self.switch(0)

    def switch(self, index):
        self.pack = self.packs[index]
        self.solo.setVisible(self.pack.version == GAME_VERSION)
        self.pos = self.drafts.get(self.pack.digest) or example(self.pack)
        self.render()

    def set_gold(self, value):
        self.pos = replace(self.pos, gold=value)
        self.evaluate()

    def configure(self):
        self.pos = select_scenario(self, self.pack, self.pos)
        self.render()

    def show_solo(self):
        dialog = SoloDialog(self)
        dialog.exec()
        dialog.deleteLater()

    def show_analysis(self):
        dialog = Analysis(self, self.selected)
        dialog.exec()
        dialog.deleteLater()

    def reset_example(self):
        self.pos = example(self.pack)
        self.render()

    def clear_units(self):
        self.pos = replace(self.pos, field=(), shop=())
        self.render()

    def pick_enemy(self):
        entries = [(key, f"{e.name}    {'空中' if e.flying else '地面'}    防御 {e.defense}    法抗 {e.resistance}    {key}")
                   for key, e in self.pack.enemies.items()]
        picker = Picker(self, "选择目标敌人", entries)
        if picker.exec():
            self.pos = replace(self.pos, enemy=picker.choice)
            self.render()

    def edit_unit(self, area, index):
        current = list(getattr(self.pos, area))
        used = set(self.pos.field + self.pos.shop)
        entries = []
        for key, u in self.pack.units.items():
            if key in used:
                continue
            names = " · ".join(self.pack.bonds[b].name for b in u.bonds)
            entries.append((key, f"{u.name}    {ROLES.get(u.role, u.role)}    {u.tier} 阶    {u.cost} 金    {names}"))
        picker = Picker(self, "选择干员 · 仅列出未选普通干员", entries, index < len(current))
        if picker.exec():
            if picker.choice is None:
                current.pop(index)
            elif index < len(current):
                current[index] = picker.choice
            else:
                current.append(picker.choice)
            self.pos = replace(self.pos, **{area: tuple(current)})
            self.render()

    def render(self):
        pack = self.pack
        lane = pack.lanes.get(self.pos.lane)
        gear = "、".join(pack.gear[k].name for k in self.pos.equipment) or "未选装备"
        scene = f"{lane.name}  × {self.pos.wave_size}" if lane else "仅比较面板 · 选择地图后可验证"
        self.scenario.setText(f"{scene}    /    {gear}    /    {len(self.pos.layers)} 项层数设置")
        self.analysis.setEnabled(bool(lane))
        self.identity.setText(f"  {pack.version}   ·   {len(pack.units)} 名干员")
        self.identity.setToolTip(pack.digest)
        self.gold.blockSignals(True)
        self.gold.setValue(self.pos.gold)
        self.gold.blockSignals(False)
        e = pack.enemies[self.pos.enemy]
        self.enemy.setText(f"{e.name}    {'空中' if e.flying else '地面'}   /   防御 {e.defense}   法抗 {e.resistance}")
        for area, grid in self.grids.items():
            clear(grid)
            field = area == "field"
            cols = 4 if field else 3
            limit = pack.capacity if field else pack.shop_size
            keys = getattr(self.pos, area)
            self.counters[area].setText(f"{len(keys)} / {limit}")
            for i in range(limit):
                btn = button("＋ 添加", lambda checked=False, a=area, j=i: self.edit_unit(a, j), "empty")
                if i < len(keys):
                    unit = pack.units[keys[i]]
                    role = ROLES.get(unit.role, unit.role)
                    extra = f"{unit.tier} 阶" if field else f"{unit.cost} 金"
                    btn.setText(f"{unit.name}\n{role}  ·  {extra}")
                    btn.setObjectName("slot" if field else "offer")
                    tooltip = " / ".join(pack.bonds[b].name for b in unit.bonds)
                    if unit.skill:
                        tooltip += f"\n{unit.skill.name}  ·  {unit.skill.description}"
                    btn.setToolTip(tooltip)
                btn.setMinimumHeight(62)
                grid.addWidget(btn, i // cols, i % cols)
                grid.setColumnStretch(i % cols, 1)
        counts = Counter(b for key in self.pos.field for b in pack.units[key].bonds)
        lines = []
        for key, count in counts.most_common():
            bond = pack.bonds[key]
            target = next((n for n in bond.thresholds if n > count), None)
            progress = f"{count}/{target}" if target else f"{count} 人"
            if bond.thresholds and target is None:
                progress += " · 满档"
            if bond.maximum is not None and count > bond.maximum:
                progress = f"{count} 人 · 失效"
            lines.append(f"{bond.name}  {progress}")
        self.bond_text.setText("     ".join(lines) or "添加场上干员后查看盟约人数")
        self.evaluate()

    def evaluate(self):
        self.drafts[self.pack.digest] = self.pos
        self.plans = solve(self.pack, self.pos)
        self.baseline = next(p.metrics for p in self.plans if not p.buy)
        self.count.setText(f"{len(self.plans)} 种可负担组合")
        clear(self.ranking)
        self.options = []
        for i, plan in enumerate(self.plans[:3]):
            names = self.names(plan.buy) or "维持阵容"
            gain = plan.metrics.score - self.baseline.score
            text = f"{i+1}    {names}\n      花费 {plan.cost} 金     评分 {plan.metrics.score:.1f}    {gain:+.1f}"
            btn = button(text, lambda checked=False, j=i: self.inspect(j), "plan")
            btn.setCheckable(True)
            btn.setToolTip(names)
            self.ranking.addWidget(btn)
            self.options.append(btn)
        self.inspect(0)

    def names(self, keys):
        return "、".join(self.pack.units[k].name for k in keys)

    def inspect(self, index):
        self.selected = index
        for j, widget in enumerate(self.options):
            widget.setChecked(j == index)
        plan = self.plans[index]
        if len(self.plans) > 1:
            rival = index or 1
            self.why_title.setText(f"首选与方案 {rival + 1} 的差别")
            self.why.setText(explain_difference(self.plans[0], self.plans[rival]))
        else:
            self.why_title.setText("当前选择")
            self.why.setText("当前预算无法购买候选干员。" if self.pos.shop else "添加商店候选，比较不同购买组合。")
        prev, new = self.baseline, plan.metrics
        self.summary.setText(f"方案 {index + 1}  ·  余 {self.pos.gold - plan.cost} 金  ·  与原阵容对比")
        changes = []
        for key in sorted(prev.levels.keys() | new.levels.keys()):
            before, after = prev.levels.get(key, 0), new.levels.get(key, 0)
            if before != after:
                changes.append(f"{self.pack.bonds[key].name} {before}→{after} 档")
        buy = self.names(plan.buy) or "无需购买"
        bench = self.names(plan.bench) or "无需换下"
        self.detail.setText(
            f"购入    {buy}\n换下    {bench}\n\n"
            f"折算秒伤    {prev.damage:.0f}  →  {new.damage:.0f}\n"
            f"每秒治疗    {prev.healing:.0f}  →  {new.healing:.0f}\n"
            f"前排分       {prev.defense:.1f}  →  {new.defense:.1f}\n"
            f"盟约档位    {'、'.join(changes) or '无变化'}")

    def explain(self):
        unsupported = "、".join(b.name for b in self.pack.bonds.values() if not b.thresholds)
        QMessageBox.information(self, "评分依据 · 静态估算",
            "枚举当期预算内的购买组合，购入后全部上场。满员时选择换下的干员，假设备战席充足。"
            "每个普通棋子仅计一份。\n\n"
            "评分 = 折算秒伤 ÷ 100 + 每秒治疗 ÷ 160 + 前排分 + 盟约档位 × 0.5。"
            "物理扣防、法术按法抗折算，最低伤害取 5%。地面目标下，阻挡 ≥ 2 的干员贡献"
            "（生命 + 3 × 防御）÷ 3000 前排分。\n\n"
            "按 60 秒内预计技能开启时间加权常见属性，结合装备、部分盟约增益与射程覆盖。"
            "覆盖系数为路径覆盖比例，地面可阻挡且在路径上额外加 0.35，上限 1。"
            "特殊触发与召唤交由战斗模拟器处理。未计人数档位：" + (unsupported or "无") +
            "。\n\n装备按可自由分配的库存处理，最多两件。未计合成、站位冲突之外的操作成本和后续商店。"
            "通过「查看布阵与战斗验证」比较实际仿真结果。")

    def compare(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("版本对比")
        dialog.resize(685, 510)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.addWidget(label(f"对照版本 → {self.pack.label}", "h"))
        selector = QComboBox()
        selector.addItems([p.label for p in self.packs])
        layout.addWidget(selector)
        report = QTextBrowser()
        layout.addWidget(report)

        def update_report(i):
            old, new = self.packs[i], self.pack
            lines = [f"{old.version}   →   {new.version}", ""]
            for name, attribute in [("普通干员", "units"), ("敌人", "enemies"), ("盟约", "bonds")]:
                before, after = getattr(old, attribute), getattr(new, attribute)
                lines.append(f"{name}     {len(before)}  →  {len(after)}")
            lines.append(f"部署上限     {old.capacity}  →  {new.capacity}")
            lines.append(f"商店上限     {old.shop_size}  →  {new.shop_size}")
            lines.append(f"可建模装备     {len(old.gear)}  →  {len(new.gear)}")
            lines.append(f"普通战场路线     {len(old.lanes)}  →  {len(new.lanes)}")
            old_skills = {u.name: u.skill for u in old.units.values()}
            changes = [u.name for u in new.units.values() if u.name in old_skills and old_skills[u.name] != u.skill]
            lines.append(f"\n默认技能字段变化  ({len(changes)})\n" + ("、".join(sorted(changes)) or "无"))
            for name, attr in [("干员", "units"), ("盟约", "bonds")]:
                before = {o.name: o for o in getattr(old, attr).values()}
                after = {o.name: o for o in getattr(new, attr).values()}
                changed = {k for k in before.keys() & after.keys() if before[k] != after[k]}
                for title, keys in [("新增", after.keys() - before.keys()),
                                    ("移除", before.keys() - after.keys()), ("字段变化", changed)]:
                    lines.append(f"\n{name} · {title}  ({len(keys)})\n" + ("、".join(sorted(keys)) or "无"))
            lines.append("\n按名称对齐，仅对比本工具读取的字段。")
            report.setPlainText("\n".join(lines))

        selector.currentIndexChanged.connect(update_report)
        selector.setCurrentIndex((self.versions.currentIndex() + 1) % len(self.packs))
        update_report(selector.currentIndex())
        dialog.exec()

    def change_root(self):
        path = QFileDialog.getExistingDirectory(self, "选择数据根目录或单个版本目录")
        if path:
            packs, errors = discover(Path(path))
            if errors:
                QMessageBox.warning(self, "数据包检查", "\n".join(errors))
            if packs:
                self.load_packs(packs)

    def save_file(self):
        path, _ = QFileDialog.getSaveFileName(self, "保存局面", "weiAI.json", "局面 (*.json)")
        if path:
            data = self.pos.dump(self.pack).encode("utf-8")
            target = QSaveFile(path)
            if (not target.open(QIODevice.OpenModeFlag.WriteOnly) or target.write(data) != len(data)
                    or not target.commit()):
                QMessageBox.warning(self, "保存失败", target.errorString())

    def open_file(self):
        path, _ = QFileDialog.getOpenFileName(self, "打开局面", "", "局面 (*.json)")
        if path:
            try:
                pack, pos = Position.restore(Path(path).read_text(encoding="utf-8"), self.packs)
            except (ValueError, KeyError, TypeError, OSError) as exc:
                QMessageBox.warning(self, "局面加载失败", str(exc))
                return
            self.drafts[pack.digest] = pos
            self.versions.setCurrentIndex(self.packs.index(pack))
            self.pos = pos
            self.render()


def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    app.setWindowIcon(mark())
    app.setStyleSheet(STYLE)
    packs, errors = discover(default_root())
    while not packs:
        QMessageBox.warning(None, "请选择含 config.json 的数据目录", "\n".join(errors))
        path = QFileDialog.getExistingDirectory(None, "选择 Stronghold-Protocol/data 或 simcore/data/season")
        if not path:
            return
        packs, errors = discover(Path(path))
    window = Workbench(packs)
    window.show()
    if errors:
        QMessageBox.warning(window, "部分版本未载入", "\n".join(errors))
    app.exec()


if __name__ == "__main__":
    main()
