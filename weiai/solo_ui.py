"""Independent full-match comparison for the pinned solo season."""
import json

from PySide6.QtCore import QThread
from PySide6.QtWidgets import (QComboBox, QDialog, QHBoxLayout, QLabel, QPushButton,
                               QSpinBox, QTextBrowser, QVBoxLayout)

from .solo import paired, paths, MODE
from .horizon import STYLES


class MatchWorker(QThread):
    def __init__(self, seed, line):
        super().__init__()
        self.seed, self.error, self.games = seed, "", []
        self.line = line

    def run(self):
        try:
            self.games = paired([self.seed], desktop=True, line=self.line,
                                baseline="pivot" if self.line in STYLES else True)
            self.tables = {key: json.loads((paths()[1]/"season"/(key+".json")).read_bytes())
                           for key in ("bosses", "enemies", "chess", "items", "stages", "bands", "bonds")}
        except Exception as exc:
            self.error = str(exc)


def detail(game, wave, tables):
    names = tables["chess"] | tables["items"]
    def describe(p):
        row = names.get(p["id"], {})
        gear = [describe(i) for i in p["items"] if i]
        return (row.get("name", p["id"]) + ("★" if row.get("isGolden") else "")
                + ("〔" + "、".join(gear) + "〕" if gear else ""))

    stats = wave["stats"]
    counters = wave["counters"]
    lines = [f"第 {wave['round']} 轮    {tables['stages'][game['stage']]['name']}    {wave['template']}",
             f"生命 {wave['lp']:.0f} → {wave['lpAfter']:.0f}    击杀 {stats['kills']:.0f}    "
             f"漏怪 {stats['leaks']:.0f}    伤害 {stats['dmgDealt']:,.0f}    余款 {wave['funds']:.0f}"]
    if wave["boss"]:
        pool = wave["pool"] or {"hp": 0, "maxHp": tables["bosses"][wave["boss"]]["bloodByMode"][MODE]}
        lines.append(f"{tables['bosses'][wave['boss']]['name']}    造成 Boss 伤害 {stats['bossDamage']:,.0f}"
                     f"    剩余血量 {pool.get('hp', 0):,.0f} / {pool.get('maxHp', 0):,.0f}")
        if "control" in wave:
            other = {"roster": "M4.3", "pivot": "看层升店"}.get(wave["control"]["policy"], "候选策略")
            lines.append(f"从同一 Boss 准备阶段改用{other}，造成 Boss 伤害 {wave['control']['damage']:,.0f}")
    band = game["result"]["players"][0]["bandId"]
    lines.append(f"开局 {tables['bands'][band]['name']}    调度中心 {wave['shopLevel']} 级")
    op = wave.get("operation")
    if op:
        core = tables["bonds"][op["core"]]["name"]
        lines.append(f"主盟约 {core}    场上不同卡牌 {op['members']}    休整结束前 {op['layers']:.0f} 层")
        if "tier" in op:
            lines.append(f"引擎判定 {op['tier']} 档    场上已配装 {op['equipped']} 名")
        if "changes" in op:
            lines.append("本轮思路    " + " → ".join(op["changes"]))
            labels = dict(levelUp="升店", refresh="刷新", buy="买入")
            if op["forecast"]:
                lines.append("预算估值（相对分）    " + "    ".join(
                    f"{labels[k]} {v:.2f}" for k,v in op["forecast"].items()))
        if op["target"]:
            lines.append("Boss 重点覆盖格    " + "、".join(str(tuple(t)) for t in op["target"]))
        elif op["line"] == "pivot":
            if op["level"] < 4:
                tip = "先补场保血，保留维多利亚对子，争取开出三人效果。"
            elif op["level"] == 4:
                tip = "优先涤火杰西卡，装备尽量分给不同干员。第 10–11 轮层数不足 75 时暂缓升五级。"
            else:
                tip = "补维娜或酒神，保留已成型的叠层核心。最后一轮把余额用于即战力。"
            lines.append("运营思路    " + tip)
    verbs = dict(levelUp="升店", refresh="刷新", freeze="锁店", sell="出售", pickReward="领奖",
                 useItem="使用道具", repeatTrait="重复特质")
    trades = [names.get(t["card"], {}).get("name", "购入") if t["cmd"]=="buy" else verbs[t["cmd"]]
              for t in wave["trades"]]
    lines.append("本轮运营    " + (" → ".join(trades) or "维持"))
    lines += [f"累计干员合成 {counters['merges']:.0f}    装备合成 {counters['itemMerges']:.0f}    "
              f"穿戴 {counters['itemsEquipped']:.0f}    ★ 表示进阶",
              "", "上场阵容"]
    arrows = dict(LEFT="←", RIGHT="→", UP="↑", DOWN="↓")
    lines.extend(f"  {tile}  {arrows.get(p.get('dir'), '·')}  {describe(p)}"
                 for tile, p in wave["board"].items() if p)
    for key, label in (("bench", "备战席"), ("temp", "临时区")):
        held = [describe(p) for p in wave[key] if p]
        lines.append(f"{label} {len(held)}/{len(wave[key])}    " + "、".join(held))
    lines.extend(["", "生成的出怪计划 · 引擎时间"])
    for spawn in sorted(wave["spawns"], key=lambda x: x["time"]):
        name = tables["enemies"].get(spawn["enemyKey"], {}).get("name", spawn["enemyKey"])
        start = spawn.get("preview", {}).get("start", "—")
        lines.append(f"{spawn['time']:6.1f}    {name} × {spawn['count']}    "
                     f"间隔 {spawn['interval']:g}    入口 {start}")
    return "\n".join(lines)


class SoloDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("独立规程 20 · 整局复盘")
        self.resize(850, 710)
        layout = QVBoxLayout(self)
        layout.addWidget(QLabel("固定国服 2.8.01 · 从开局按种子生成商店、地图与敌情。此模式独立于手动单波编辑器。"))
        row = QHBoxLayout()
        layout.addLayout(row)
        row.addWidget(QLabel("对局种子"))
        self.seed = QSpinBox()
        self.seed.setRange(1, 2147483647)
        self.seed.setValue(182925)
        row.addWidget(self.seed)
        self.line = QComboBox()
        for key, title in [("capital", "滚动运营 · 补核理财"), ("boost", "滚动运营 · 调位"),
                           ("carry", "滚动运营 · 追核"), ("repeat", "滚动运营 · 重复特质"),
                           ("stack", "维多利亚 · 四级追牌"), ("supply", "维多利亚 · 优先配装"),
                           ("pivot", "维多利亚 · 看层升店"), ("hammer", "维多利亚 · 均衡升级"),
                           ("low", "叙拉古 · 二级追牌"), ("snow", "谢拉格 · 折扣"),
                           ("sea", "伊比利亚 · 弱点"), ("rush", "谢拉格 · 速升")]:
            self.line.addItem(title, key)
        row.addWidget(self.line)
        self.line.setCurrentIndex(self.line.findData("capital"))
        self.play = QPushButton("运行两套策略")
        self.play.setObjectName("save")
        self.play.clicked.connect(self.simulate)
        row.addWidget(self.play)
        self.game = QComboBox()
        self.game.addItems(["看层升店 M5.1", "候选策略"])
        self.game.setCurrentIndex(1)
        self.game.currentIndexChanged.connect(self.populate)
        row.addWidget(self.game, 1)
        self.wave = QComboBox()
        self.wave.currentIndexChanged.connect(self.refresh)
        row.addWidget(self.wave, 1)
        self.header = QLabel("示例种子 182925，可对照看层升店和补核理财，复盘第 12 轮后的差异。")
        self.header.setWordWrap(True)
        layout.addWidget(self.header)
        self.report = QTextBrowser()
        layout.addWidget(self.report)
        layout.addWidget(QLabel("整局模拟结果仅供研究。部分攻击与技能时序使用估计值，出怪计划可能因提前结束未全部执行。"))
        self.worker = None

    def simulate(self):
        for widget in (self.play, self.game, self.wave, self.seed, self.line):
            widget.setEnabled(False)
        self.header.setText("正在配对推演…")
        self.report.clear()
        self.worker = MatchWorker(self.seed.value(), self.line.currentData())
        self.worker.finished.connect(self.complete)
        self.worker.start()

    def complete(self):
        for widget in (self.play, self.game, self.wave, self.seed, self.line):
            widget.setEnabled(True)
        if self.worker.error:
            self.header.setText(self.worker.error)
            return
        lines = []
        self.game.setItemText(0, "看层升店 M5.1" if self.worker.line in STYLES else "原策略 M4.3")
        for i, game in enumerate(self.worker.games):
            name = self.line.currentText() if i else self.game.itemText(0)
            outcome = "通关" if game["result"]["victory"] else "未通关"
            if game["result"].get("hiddenReached"):
                outcome += " · 隐藏" + ("通过" if game["result"].get("hiddenCleared") else "未过")
            lines.append(f"{name}    通过 {game['result']['roundsPassed']} 轮    "
                         f"无漏 {game['stats']['perfectRounds']:.0f} 轮    {outcome}")
        self.header.setText(f"种子 {self.worker.seed}    " + "     /     ".join(lines))
        self.populate()

    def populate(self):
        if not self.worker or not self.worker.games or self.worker.error:
            return
        self.wave.clear()
        for w in self.worker.games[self.game.currentIndex()]["rounds"]:
            self.wave.addItem(f"第 {w['round']} 轮" + (" · Boss" if w["boss"] else ""))
        self.wave.setCurrentIndex(min(13, self.wave.count()-1))

    def refresh(self):
        if self.wave.currentIndex() >= 0 and self.worker and self.worker.games:
            game = self.worker.games[self.game.currentIndex()]
            self.report.setPlainText(detail(game, game["rounds"][self.wave.currentIndex()], self.worker.tables))

    def reject(self):
        if self.play.isEnabled():
            super().reject()
