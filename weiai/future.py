"""Public decision policies. Only the evaluator holds sessions and ground truth."""
from copy import copy, deepcopy
from functools import lru_cache
from pathlib import Path
from random import Random
import sys
from time import perf_counter

from simulator.client import EngineRejected
from .horizon import Rolling
from .roster import decode, _coverage


def research_binary():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).parent/"engine"/"scenario.exe"
    root = Path(__file__).resolve().parents[1]
    from simulator.runtime import RELEASE
    return root/"runs"/("scenario-engine-"+RELEASE)/"target/release"/("simcore.exe" if sys.platform=="win32" else "simcore")


def worlds(turn, count):
    # Independent of the real match seed and of agent/candidate order.
    return Random(652319+turn*271).sample(range(1,2**32),count)


def options(agent, view, limit):
    """Rank legal moves by coverage gain, retaining independent sources and benches."""
    s = view.state
    field = {"board/"+k:p for k,p in s["board"].items() if p and p["id"] in agent.units}
    roster = field | {f"{z}/{i}":p for z in ("hand","temp") for i,p in enumerate(s[z])
                      if p and p["id"] in agent.units}
    tiles = {k:tuple(map(int,k[6:].split(","))) for k in field}
    boss = s["round"] == 14

    def value(k, t, direction):
        p = roster[k]
        unit = agent.units[p["id"]]
        cells = _coverage(unit,*t,direction)
        if unit.damage == "heal":
            return sum(a in cells for a in tiles.values())*.65
        weight = 1+.6*unit.golden+.25*sum(bool(x) for x in p["items"])
        if agent.names[p["id"]] in ("水灯心","维娜·维多利亚","涤火杰西卡","逻各斯"):
            weight *= 1.6
        fit = agent.fit(p["id"],*t,direction,boss,False)
        if not boss:
            fit += .45*sum(agent.upper[c]+agent.lower[c] for c in cells)
        return weight*fit

    before = {k:value(k,tiles[k],p["dir"]) for k,p in field.items()}
    choices = {}
    for i,label in enumerate(view.actions):
        if not label.startswith('["move",'):
            continue
        _,src,dest,*dirs = decode(label)
        if src not in roster or not dirs or dest["area"]!="board":
            continue
        tile = dest["row"],dest["col"]
        other = f"board/{tile[0]},{tile[1]}"
        if src == other and field[src]["dir"] == dirs[0]:
            continue
        gain = value(src,tile,dirs[0])-before.get(src,0)
        if other in field and other!=src:
            gain -= before[other]
            if src in field:
                gain += value(other,tiles[src],field[other]["dir"])
            else:
                gain += agent.rating(roster[src]["id"])-agent.rating(field[other]["id"])
        key = (src,other)
        choices[key] = max(choices.get(key,(-1e6,None)), (gain,i))
    selected = []
    used = set()
    ranked = sorted(choices.items(),key=lambda pair:pair[1],reverse=True)
    for unique in (True,False):
        for (src,dst),(_,idx) in ranked:
            if idx in selected or (unique and src in used):
                continue
            used.add(src)
            selected.append(idx)
            if len(selected)>=limit:
                return selected
    return selected


class Trials:
    """The live policy receives only two evaluation callbacks, never the session."""
    __slots__ = ("probes", "compare")

    def __init__(self, env):
        self.probes = env.probes
        self.compare = lambda agent, view, first, count, width, horizon: compare_shop(
            agent, env, view, first, count, width, horizon)


class Future(Rolling):
    def __init__(self, catalog, tables, stage, base="capital", count=2, width=5):
        super().__init__(catalog,tables,stage,base)
        self.count, self.width = count,width
        self.log = []
        self.seen = set()
        self.finish = False
        self.macro = None
        self.preference = None
        self.consulted = set()
        self.checked = set()

    def decide(self, trials, view):
        s = view.state
        turn = s["round"]
        self.seen.update(slot["id"] for slot in s["shop"]["slots"]
                         if slot and slot.get("id") in self.units)
        if self.finish:
            self.finish = False
            return view.actions.index('["end"]')
        choice = super().act(view)
        if self.macro:
            choice = self.macro(self,trials,view,choice)
        elif (turn in (11,12,13) and not self.checked and s["lp"] <= (12 if turn==13 else 7)
              and view.actions[choice] in ('["levelUp"]','["refresh"]') and s["funds"]>=4):
            self.checked.add(turn)
            choice = trials.compare(self,view,choice,self.count,2,min(14,turn+1))
        if self.preference and turn not in self.checked:
            choice = self.preference(self,trials,view,choice)
        if view.actions[choice] != '["end"]' or turn not in (7,8,9,11,12,13,14):
            return choice
        start = perf_counter()
        seeds = worlds(turn,self.count)
        base = trials.probes(view,seeds,[choice])
        boss = turn==14
        risky = any(not row[0][4] if boss else row[0][0] < s["lp"] for row in base)
        indices = [choice]
        if risky:
            indices += options(self,view,self.width if boss else min(3,self.width))
        if len(indices)>1:
            try:
                others = trials.probes(view,seeds,indices[1:])
            except EngineRejected as exc:
                # Some swaps trigger a reward that needs another preparation action.
                if "TEMP_NOT_EMPTY" not in str(exc):
                    raise
                valid,others = [choice],[[] for _ in seeds]
                for i in indices[1:]:
                    try:
                        single = trials.probes(view,seeds,[i])
                    except EngineRejected as err:
                        if "TEMP_NOT_EMPTY" not in str(err):
                            raise
                        continue
                    valid.append(i)
                    for dest,src in zip(others,single):
                        dest.extend(src)
                indices = valid
            for r,extra in zip(base,others):
                r.extend(extra)
        def score(col):
            if boss:
                return sum(int(x[4]) for x in col),sum(x[2] for x in col)
            return sum(x[0]>0 for x in col),sum(x[0] for x in col)
        scores = list(map(score,zip(*base)))
        winner = max(range(len(scores)),key=scores.__getitem__)
        self.log.append(dict(round=turn, kind="战斗", samples=len(seeds),
                             actions=[decode(view.actions[i]) for i in indices],
                             scores=scores, winner=winner, seconds=round(perf_counter()-start,4)))
        self.finish = winner!=0
        return indices[winner]

def copy_agent(agent):
    # Static tables are shared. Each trial owns mutable decision state and its bound fit cache.
    other = copy(agent)
    for k in ("swaps","cache","history","plan","notes","ratings","memo","target",
              "owned","counts","probabilities","seen","checked","consulted"):
        if hasattr(agent,k):
            val = getattr(agent,k)
            if k == "notes":
                setattr(other,k,{nk:dict(nv) for nk,nv in val.items()})
            elif isinstance(val,(dict,set,list)):
                setattr(other,k,val.copy())
            else:
                setattr(other,k,deepcopy(val))
    other.base = copy(agent.base)
    other.fit = lru_cache(maxsize=4096)(other._fit)
    other.log = []
    if hasattr(other, "probe_cache"):
        other.probe_cache = {}
    return other


def shop_options(agent, view, first, width):
    unique = [first]
    choices = []
    for i,label in enumerate(view.actions):
        if i==first:
            continue
        cmd,*args = decode(label)
        if cmd=="buy":
            key = view.state["shop"]["slots"][args[0]]["id"]
            if key in agent.units:
                weight = agent.rating(key) + 4*(agent.core in agent.bonds[key])
                if agent.names[key] in ("水灯心","涤火杰西卡"):
                    weight += 5
                choices.append((weight,"干员",i))
            elif key in agent.items and agent.items[key].get("itemType")=="EQUIP":
                choices.append((11+3*("重锤" in agent.items[key]["name"]),"配装",i))
        elif cmd=="levelUp" and view.state["round"]<14:
            choices.append((12,"升店",i))
        elif cmd=="refresh":
            choices.append((8,"刷新",i))
    tags = set()
    for _,tag,i in sorted(choices,reverse=True):
        if tag not in tags:
            tags.add(tag)
            unique.append(i)
            if len(unique)==width:
                break
    return unique


def adjust(agent, original, selected):
    agent.refreshes += int(selected=='["refresh"]')-int(original=='["refresh"]')


def rollout(agent,env,view,index,first,seed,horizon):
    from .solo import public_choices
    fork = env.clone(seed,seen=agent.seen)
    try:
        player = copy_agent(agent)
        label = view.actions[index]
        adjust(player,view.actions[first],label)
        for n in range(250):
            v = fork.observe(0)
            if n==0:
                if v.state!=view.state or v.actions!=view.actions:
                    raise EngineRejected("no compatible pool: visible state changed")
                i = index
            else:
                player.observe_public(public_choices(fork._current().state))
                i = player.act(v)
            end = v.actions[i]=='["end"]'
            done = fork.step(v,i)
            if done or (end and v.state["round"]>=horizon):
                state = fork._current().state
                if state["match"]["simErrors"]:
                    raise ValueError("推演结算失败")
                p = state["players"][0]
                won = state["match"]["hiddenReached"] or (done and fork.terminal_metrics()["victory"])
                return [int(won),int(p["alive"]),p["lp"],p["stats"]["bossDamage"],v.state["round"]]
        raise ValueError("推演超过动作预算")
    finally:
        fork.drop()


def compare_shop(agent,env,view,first,count,width,horizon):
    start = perf_counter()
    indices = shop_options(agent,view,first,width)
    if len(indices)==1:
        return first
    turn = view.state["round"]
    seeds = worlds(turn+30,count)
    try:
        rows = [[rollout(agent,env,view,i,first,seed,horizon) for i in indices] for seed in seeds]
    except EngineRejected as exc:
        if "no compatible pool" not in str(exc) and "TEMP_NOT_EMPTY" not in str(exc):
            raise
        agent.log.append(dict(round=turn,kind="卡池不兼容",samples=0,winner=0,actions=[],scores=[]))
        return first
    def score(col):
        wins,alive,life,damage,rounds = map(sum,zip(*col))
        if horizon==14:
            return wins,rounds,round(damage)
        return alive,rounds,life
    scores = list(map(score,zip(*rows)))
    winner = max(range(len(scores)),key=scores.__getitem__)
    agent.log.append(dict(round=turn,kind="运营",horizon=horizon,samples=count,
                          actions=[decode(view.actions[i]) for i in indices],scores=scores,
                          winner=winner, outcomes=rows,seconds=round(perf_counter()-start,4)))
    adjust(agent,view.actions[first],view.actions[indices[winner]])
    return indices[winner]
