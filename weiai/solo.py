"""Trusted solo evaluator. Never pass a match snapshot, seed or wave ledger to a policy."""
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor
import json
from pathlib import Path
import sys
from time import perf_counter

from agents.catalog import SeasonCatalog
from agents.heuristic import HeuristicConfig
from agents.heuristic_v2 import HeuristicV2
from environments import SoloEnv
from simulator import ProtocolSimulator
from simulator.runtime import DEFAULT_BINARY, DEFAULT_DATA, GAME_VERSION, CORE_SHA256
from .roster import MODE, Roster
from .pool import worker_limit
from .operations import Operations
from .horizon import Rolling, STYLES
from .future import Future, Trials


def public_choices(state):
    m, p = state["match"], state["players"][0]
    scoped = {"round": m["round"], "bondChoice": m.get("bondChoice")}
    if m["round"] in (14, 15):
        key = "bossId" if m["round"] == 14 else "hiddenBossId"
        scoped[key] = m[key]
    return {"match": scoped, "players": [{"offers": p.get("offers"), "bonds": p["bonds"]}]}


def paths():
    if getattr(sys, "frozen", False):
        root = Path(sys.executable).parent / "engine"
        return root / "simcore.exe", root / "rust-data"
    return DEFAULT_BINARY, DEFAULT_DATA


def capture_wave(match, rules):
    number = match["round"]
    rule = rules["rounds"][str(number)]
    boss = rule["isBoss"]
    if boss:
        key = match["hiddenBossId" if rule["isHidden"] else "bossId"]
        expected = rule["bossTemplates"][key]
        wave = next(w["wave"] for w in match["bossWaves"] if "p0" in w["players"])
    else:
        key, expected, wave = None, rule["template"], match["wave"]
    if wave["templateId"] != expected or not wave["spawns"]:
        raise ValueError(f"第 {number} 轮波次与规程表不符")
    return dict(round=number, boss=key, hidden=rule["isHidden"], template=expected,
                overtime=rule.get("bossOvertimeAfter"), levelTime=rule.get("levelMaxPlayTime"),
                limit=wave["timeLimit"], spawns=wave["spawns"], routes=wave["routes"],
                extraRoutes=wave.get("extraRoutes"), overrides=wave.get("overrides"))


class Arena:
    def __init__(self, sim, mode=MODE):
        self.mode = mode
        self.env = SoloEnv(sim, mode)
        self.catalog = SeasonCatalog.load(sim.data)
        self.tables = {k: json.loads((sim.data/"season"/(k+".json")).read_bytes())
                       for k in ("config", "stages", "items", "chess", "bosses", "enemies", "waves", "bonds")}
        self.tables["soloMode"] = mode
        self.rules = self.tables["config"]["modes"][mode]

    def policy(self, stage, optimized):
        if optimized == "future":
            return Future(self.catalog,self.tables,stage)
        if optimized in STYLES:
            return Rolling(self.catalog, self.tables, stage, optimized)
        if isinstance(optimized, str):
            return Operations(self.catalog, self.tables, stage, optimized)
        return (Roster(self.catalog, self.tables, stage) if optimized else
                HeuristicV2(self.catalog, self.mode, HeuristicConfig()))

    def boss_control(self, stage, optimized, route_only=False):
        """Counterfactual only. The live policy never receives this branch or its score."""
        fork = self.env.clone()
        try:
            agent = self.policy(stage, optimized)
            fork.economy_actions = isinstance(agent, Rolling)
            initial = fork._current().state["players"][0]["stats"]["bossDamage"]
            for _ in range(100):
                view = fork.observe(0)
                if isinstance(agent, Operations):
                    agent.observe_public(public_choices(fork._current().state))
                    if route_only:
                        agent.route_only = True
                choice = agent.act(view)
                ending = view.actions[choice] == '["end"]'
                done = fork.step(view, choice)
                if ending:
                    state = fork._current().state
                    if state["match"]["simErrors"]:
                        raise ValueError("Boss 对照模拟出错")
                    return dict(policy=optimized if isinstance(optimized, str) else ("roster" if optimized else "v2"),
                                damage=state["players"][0]["stats"]["bossDamage"]-initial,
                                pool=state["match"]["bossPool"] or {})
                if done:
                    break
            raise ValueError("Boss 对照未正常结算")
        finally:
            fork.drop()

    def play(self, seed, optimized, opponent=None, ablate=False, controls=True, recorder=None, factory=None):
        env = self.env
        start = perf_counter()
        env.reset(seed)
        try:
            match = env._current().state["match"]
            if match["version"] != GAME_VERSION or match["modeId"] != self.mode or not match["isSolo"]:
                raise ValueError("规程或版本不符")
            stage = match["stageId"]
            agent = factory(stage) if factory else self.policy(stage, optimized)
            env.economy_actions = isinstance(agent, Rolling)
            trials = Trials(env) if isinstance(agent, Future) else None
            rounds, actions, trades = [], [], []
            control = None
            generic = None
            for _ in range(900):
                view = env.observe(0)
                if controls and view.state["round"] == self.rules["bossRound"] and control is None:
                    control = self.boss_control(stage, opponent if opponent is not None else not optimized)
                    if ablate and isinstance(agent, Operations):
                        generic = self.boss_control(stage, optimized, route_only=True)
                if isinstance(agent, Operations):
                    agent.observe_public(public_choices(env._current().state))
                choice = agent.decide(trials,view) if trials else agent.act(view)
                if recorder is not None:
                    recorder(view,choice,public_choices(env._current().state))
                action = json.loads(view.actions[choice])
                actions.append(action)
                if action[0] in ("buy", "refresh", "levelUp", "freeze", "sell", "pickReward", "useItem", "repeatTrait"):
                    trades.append(dict(cmd=action[0], funds=view.state["funds"],
                                       card=view.state["shop"]["slots"][action[1]]["id"]
                                       if action[0] == "buy" else None))
                state = env._current().state
                ending = action == ["end"]
                if ending:
                    wave = capture_wave(state["match"], self.rules)
                    if control and wave["boss"] and not wave["hidden"]:
                        wave["control"] = control
                        if generic:
                            wave["generic"] = generic
                    before = state["players"][0]
                    wave["shopLevel"] = view.state["shop"]["level"]
                    wave["trades"] = trades
                    trades = []
                    wave["operation"] = getattr(agent, "notes", {}).get(view.state["round"])
                    if wave["operation"]:
                        note = wave["operation"]
                        actual = before["bonds"].get(note["core"], {})
                        note["tier"] = actual.get("tier", 0)
                        note["equipped"] = sum(any(p["items"]) for p in view.state["board"].values() if p)
                    wave.update(actions=actions, board=view.state["board"], bench=view.state["hand"],
                                counters={k: before["stats"][k] for k in ("merges", "itemMerges", "itemsEquipped")},
                                temp=view.state["temp"], funds=view.state["funds"], lp=before["lp"])
                    actions = []
                done = env.step(view, choice)
                if ending:
                    after = env._current().state
                    player = after["players"][0]
                    stats = player["stats"]
                    wave.update(lpAfter=player["lp"], pool=after["match"]["bossPool"] or {},
                                stats={k: stats[k]-before["stats"][k] for k in
                                       ("kills", "leaks", "dmgDealt", "bossDamage", "lpLost")})
                    rounds.append(wave)
                if done:
                    result = env.terminal_metrics()
                    if result["simErrors"] or not rounds:
                        raise ValueError(f"战斗异常 {seed}")
                    return dict(seed=seed, mode=self.mode, version=GAME_VERSION, digest=CORE_SHA256,
                                policy=optimized if isinstance(optimized, str) else ("roster" if optimized else "v2"), stage=stage,
                                search=getattr(agent,"log",[]), elapsed=perf_counter()-start, rounds=rounds, result=result,
                                stats=env._current().state["players"][0]["stats"])
            raise ValueError(f"种子 {seed} 超出整局动作预算")
        finally:
            env.drop()


def chunk(jobs):
    binary, data = paths()
    with ProtocolSimulator(binary=binary, data=data) as sim:
        arena = Arena(sim)
        return [arena.play(*job) for job in jobs]


def paired(seeds, workers=None, desktop=False, line=None, ablate=False, baseline=True):
    if not seeds or len(set(seeds)) != len(seeds):
        raise ValueError("请输入不重复的种子")
    jobs = [(s, flag) for s in seeds for flag in (False, True)]
    if line:
        if baseline is not True and (not isinstance(baseline, str) or baseline == line):
            raise ValueError("请指定不同的对照策略")
        jobs = [(s, a, b, ablate) for a, b in ((baseline, line), (line, baseline)) for s in seeds]
    n = min(len(jobs), worker_limit() if workers is None else workers)
    if not 1 <= n <= 4:
        raise ValueError("并发数应为 1 到 4")
    executor = ThreadPoolExecutor if desktop else ProcessPoolExecutor
    with executor(max_workers=n) as pool:
        batches = pool.map(chunk, [jobs[i::n] for i in range(n)])
        results = {(r["seed"], r["policy"]): r for batch in batches for r in batch}
    policies = ("roster" if baseline is True else baseline, line) if line else ("v2", "roster")
    return [results[s, p] for s in seeds for p in policies]


def summary(rows):
    output = {}
    for name in ("v2", "roster"):
        games = [g for g in rows if g["policy"] == name]
        bosses = [w for g in games for w in g["rounds"] if w["boss"] and not w["hidden"]]
        output[name] = dict(games=len(games), passed=sum(g["result"]["roundsPassed"] for g in games),
                            wins=sum(g["result"]["victory"] for g in games), bosses=len(bosses),
                            **{k: sum(g["stats"][k] for g in games) for k in
                               ("merges", "itemMerges", "itemsEquipped", "perfectRounds", "leaks", "kills")})
    pairs = {g["seed"]: {} for g in rows}
    bosses = []
    for game in rows:
        pairs[game["seed"]][game["policy"]] = game
        for w in game["rounds"]:
            if "control" in w:
                bosses.append({game["policy"]: w["stats"]["bossDamage"],
                               w["control"]["policy"]: w["control"]["damage"]})
    common = []
    differences = []
    for pair in pairs.values():
        left, right = pair["v2"], pair["roster"]
        if left["stage"] != right["stage"]:
            raise ValueError("配对地图不符")
        differences.append(right["result"]["roundsPassed"] - left["result"]["roundsPassed"])
        for a, b in zip(left["rounds"], right["rounds"]):
            if not a["boss"] and not b["boss"] and all(
                a[k] == b[k] for k in ("round", "template", "limit", "spawns", "routes", "extraRoutes", "overrides")
            ):
                common.append((a, b))
    output["paired"] = dict(better=sum(d > 0 for d in differences), tied=differences.count(0),
                            worse=sum(d < 0 for d in differences), common=len(common),
                            leaks=[sum(w[i]["stats"]["leaks"] for w in common) for i in range(2)],
                            bossStarts=len(bosses), bossImproved=sum(d["roster"] > d["v2"] for d in bosses),
                            bossDamage=[sum(d[k] for d in bosses) for k in ("v2", "roster")])
    return output
