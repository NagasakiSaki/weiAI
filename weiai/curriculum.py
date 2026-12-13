"""Offline preparation replay, paired continuation labels and small policy tables."""
import csv
import hashlib
import json
from pathlib import Path
from random import Random
from collections import defaultdict

from .solo import public_choices, CORE_SHA256
from .future import Future, compare_shop, adjust, shop_options
from .roster import decode

REFERENCE = Path(__file__).resolve().parents[1]/"reports"/"M6-paired.csv"


def records():
    with REFERENCE.open(encoding="utf-8-sig") as f:
        return {int(r["种子"]):r for r in csv.DictReader(f)}


def group(row):
    return ("胜局" if int(row["新版通关"]) else "Boss" if row["新版Boss"] else
            "后期" if int(row["新版通过"])>=10 else "前期")


def training_seeds(count, seed, uniform=False):
    rng = Random(seed)
    rows = records()
    if uniform:
        return rng.sample(sorted(rows),count)
    bins = defaultdict(list)
    for s,r in rows.items():
        bins[group(r)].append(s)
    for bucket in bins.values():
        rng.shuffle(bucket)
    selected = []
    while len(selected)<count:
        for name in ("Boss","后期","前期","胜局","Boss","后期","Boss","后期"):
            if bins[name]:
                selected.append(bins[name].pop())
                if len(selected)==count:
                    break
    return selected


def fingerprint(view, public):
    h = hashlib.sha256(json.dumps([view.state,public],sort_keys=True,separators=(",",":")).encode())
    h.update("\n".join(view.actions).encode())
    return h.hexdigest()[:24]


def remember(agent,view):
    agent.seen.update(s["id"] for s in view.state["shop"]["slots"]
                      if s and s.get("id") in agent.units)


def context(view):
    t = view.state["round"]
    return ("前" if t<=9 else "中" if t<=12 else "末")+("危" if view.state["lp"]<=10 else "稳")


def category(agent, view, i):
    cmd,*args = decode(view.actions[i])
    if cmd!="buy":
        return cmd
    k = view.state["shop"]["slots"][args[0]]["id"]
    if k not in agent.units:
        return "装备"
    return "主力" if agent.core in agent.bonds[k] else "混编"


def describe(agent, view, i):
    cmd,*args = decode(view.actions[i])
    if cmd=="buy":
        k = view.state["shop"]["slots"][args[0]]["id"]
        return "买入"+(agent.cards.get(k) or agent.items.get(k) or {}).get("name",k)
    return {"levelUp":"升店","refresh":"刷新","end":"保持阵容"}.get(cmd,cmd)


def examine(arena, seed, turn=0, back=1, samples=2, width=3, depth=2, decision=0,
            policy_spec=None, collect_multi=False):
    """Rebuild a prefix from semantic actions and verify the original continuation independently."""
    from .analyzer import extract_telemetry, classify_failure
    from .strategy_v2 import AdaptiveFuture, extract_public_features

    tape = []
    def record(v,i,p):
        tape.append((v.state["round"],v.actions[i],fingerprint(v,p)))

    def make_agent(stage):
        if policy_spec:
            pref = learned_policy(policy_spec["hybrid"]) if policy_spec.get("hybrid") else None
            return AdaptiveFuture(
                arena.catalog, arena.tables, stage,
                genome=policy_spec.get("genome"),
                value_model=policy_spec.get("value_model"),
                preference=pref,
            )
        return Future(arena.catalog,arena.tables,stage)

    if policy_spec:
        g = arena.play(seed,"adaptive",controls=False,recorder=record,factory=make_agent)
    else:
        g = arena.play(seed,"capital",controls=False,recorder=record)

    last = min(14,g["rounds"][-1]["round"])
    target = min(turn,last) if turn else max(1,last-back)
    window_lo = max(2, target - 2) if collect_multi else target
    env = arena.env
    env.reset(seed)
    env.economy_actions = True
    agent = make_agent(g["stage"])
    trials = None
    lesson = None
    lessons_extra = []
    value_samples = []
    position = 0
    verified = False
    outcome_target = 1.0 if g["result"]["victory"] else (
        0.55 * (min(14, g["result"]["roundsPassed"]) / 14.0)
        + 0.45 * (g["rounds"][-1]["stats"]["bossDamage"] / max(1.0, arena.tables["bosses"].get(
            g["rounds"][-1].get("boss") or "", {}
        ).get("bloodByMode", {}).get("mode_single_20", 4000000.0)) if g["rounds"][-1].get("boss") else 0.0)
    )
    try:
        for n,(r,label,sig) in enumerate(tape):
            view = env.observe(0)
            public = public_choices(env._current().state)
            if fingerprint(view,public)!=sig or label not in view.actions:
                raise ValueError(f"第 {r} 轮第 {n+1} 步可见局面或菜单不一致")
            remember(agent,view)
            agent.observe_public(public)
            if policy_spec:
                from .future import Trials
                if trials is None:
                    trials = Trials(env)
                i = agent.decide(trials, view)
            else:
                i = agent.act(view)
            if view.actions[i]!=label:
                raise ValueError(f"第 {n+1} 步策略不一致")
            if view.actions[i] == '["end"]' and r in (3, 5, 7, 9, 11, 13, 14):
                feats = extract_public_features(agent, view)
                value_samples.append(([round(float(x), 4) for x in feats], round(float(outcome_target), 4), 1.0))
            if r==target:
                position += 1
            if window_lo <= r <= target:
                if (not decision or (r==target and position==decision)) and decode(label)[0] in ("buy","refresh","levelUp"):
                    need_primary = (r == target and lesson is None)
                    need_extra = (collect_multi and r >= 5 and len(lessons_extra) < 1 and r != target)
                    opt_width = width if need_primary else min(3, width)
                    if (need_primary or need_extra) and len(indices:=shop_options(agent,view,i,opt_width))>1:
                        from .future import copy_agent
                        trial = copy_agent(agent)
                        selected = compare_shop(trial,env,view,i,samples,opt_width,min(14,r+depth-1))
                        event = trial.log[-1]
                        feats = extract_public_features(agent, view)
                        ev = dict(event,decision=position if r==target else 0,offset=n,context=context(view),publicHash=sig,
                                  features=[round(float(x),4) for x in feats],
                                  names=[describe(agent,view,j) for j in indices],
                                  kinds=[category(agent,view,j) for j in indices],
                                  state=view.state if need_primary else {},selected=describe(agent,view,selected))
                        if need_primary:
                            lesson = ev
                        elif need_extra:
                            lessons_extra.append(ev)
                elif r==target and decision and position==decision and lesson is None:
                    lesson = dict(decision=position,offset=n,publicHash=sig,state=view.state,
                                  selected=describe(agent,view,i),names=[],samples=0,
                                  scores=[],winner=0,kind="当前步无运营对照")
            done = env.step(view,i)
            if done:
                verified = env.terminal_metrics()==g["result"] and n==len(tape)-1
                break
        if not verified:
            raise ValueError("原路线终局校验失败")
        if decision>position:
            raise ValueError(f"该轮共 {position} 步")
        telemetry = extract_telemetry(arena, g)
        last_w = g["rounds"][min(len(g["rounds"]), 14) - 1]
        hp = arena.tables["bosses"][last_w["boss"]]["bloodByMode"]["mode_single_20"] if last_w["boss"] else 0
        summary_stub = dict(
            win=int(g["result"]["victory"]),
            passed=g["result"]["roundsPassed"],
            boss=last_w["boss"] or "",
            stage=g["stage"],
            fraction=round(last_w["stats"]["bossDamage"]/hp, 6) if hp else 0,
            layers=int((last_w.get("operation") or {}).get("layers") or 0),
            level4=next((w["round"] for w in g["rounds"] if w["shopLevel"]>=4), 0),
            level5=next((w["round"] for w in g["rounds"] if w["shopLevel"]>=5), 0),
            route=(last_w.get("operation") or {}).get("route", ""),
            telemetry=telemetry,
        )
        failure = classify_failure(summary_stub)
        return dict(seed=seed,stage=g["stage"],digest=CORE_SHA256,turn=target,steps=position,
                    served=last,original=int(g["result"]["victory"]),verified=verified,
                    lesson=lesson,lessonsExtra=lessons_extra,valueSamples=value_samples,
                    telemetry=telemetry,failure=failure,
                    boss=last_w["boss"] or "",
                    tape=tape if not collect_multi else [], timeline=[
                        [w["round"],w["lp"],w["lpAfter"],w["shopLevel"],(w.get("operation") or {}).get("route","")]
                        for w in g["rounds"]])
    finally:
        env.drop()


def learn(cases):
    """Fit first-action preferences only from resampled outcomes. Never consume original wins."""
    stats = defaultdict(list)
    for case in cases:
        events = []
        if case.get("lesson"):
            events.append(case["lesson"])
        events.extend(case.get("lessonsExtra") or ())
        for event in events:
            if not event or not event.get("outcomes"):
                continue
            tags = event["kinds"]
            def value(x):
                win,alive,life,damage,r = x
                return win*20 + alive*4 + life*.1 + min(damage/1000000,6) + r
            for i,tag in enumerate(tags[1:],1):
                if tag==tags[0]:
                    continue
                key = "|".join([event["context"],tags[0],tag])
                scores = [value(row[i])-value(row[0]) for row in event["outcomes"]]
                stats[key].append(sum(scores)/len(scores))
    return {k:[len(v),round(sum(v)/(len(v)+3),5)] for k,v in sorted(stats.items())}


def learn_m7(cases):
    """Extract counterfactual advantage & state-value samples for M7 ValuePolicyModel."""
    from .strategy_v2 import ACTION_KINDS
    table_update = learn(cases)
    value_samples = []
    advantage_samples = defaultdict(list)

    def outcome_val(x):
        win, alive, life, damage, r = x
        return win * 2.0 + alive * 0.4 + life * 0.01 + min(damage / 1000000.0, 1.5) + r * 0.08

    for case in cases:
        for row in case.get("valueSamples") or ():
            value_samples.append((row[0], row[1], row[2]))
        events = []
        if case.get("lesson"):
            events.append(case["lesson"])
        events.extend(case.get("lessonsExtra") or ())
        for ev in events:
            feats = ev.get("features")
            outcomes = ev.get("outcomes")
            kinds = ev.get("kinds") or []
            if not feats or not outcomes or len(kinds) < 2:
                continue
            base_vals = [outcome_val(o[0]) for o in outcomes]
            base_mean = sum(base_vals) / len(base_vals)
            for idx, kind in enumerate(kinds):
                if kind not in ACTION_KINDS:
                    continue
                vals = [outcome_val(o[idx]) for o in outcomes]
                mean_v = sum(vals) / len(vals)
                adv = mean_v - base_mean if idx > 0 else 0.0
                if idx > 0:
                    advantage_samples[kind].append((feats, adv, 1.0))
                    # Also penalize original kind when alternative strictly outperforms it
                    if adv > 0.25 and kinds[0] in ACTION_KINDS:
                        advantage_samples[kinds[0]].append((feats, -0.5 * adv, 0.7))
    return table_update, value_samples, dict(advantage_samples)


def learned_policy(table):
    def apply(agent,env,view,first):
        t = view.state["round"]
        checked = agent.consulted if agent.preference else agent.checked
        if t<5 or t>14 or t in checked or decode(view.actions[first])[0] not in ("buy","refresh","levelUp"):
            return first
        ids = shop_options(agent,view,first,4)
        if len(ids)<2:
            return first
        checked.add(t)
        k = context(view)+"|"+category(agent,view,first)+"|"
        def score(i):
            count,gain = table.get(k+category(agent,view,i),(0,0))
            return gain if count>=2 else 0
        best = max(ids,key=score)
        if best!=first:
            agent.log.append(dict(kind="回溯经验",round=t,actions=[decode(view.actions[i]) for i in ids],
                                  samples=0,scores=[score(i) for i in ids],winner=ids.index(best)))
            adjust(agent,view.actions[first],view.actions[best])
        return best
    return apply

LIMITS = dict(seed=(1,2147483647),workers=(1,6),samples=(2,16),depth=(1,4),width=(2,6),
              cases=(1,256),test=(1,1024),turn=(0,14),back=(0,3),decision=(0,128))


def validate_plan(c):
    if set(c)!=set(LIMITS)|{"mode"} or c["mode"] not in ("paired","lesson","uniform","replay"):
        raise ValueError("未知研究任务")
    for k,(lo,hi) in LIMITS.items():
        if type(c[k]) is not int or not lo<=c[k]<=hi:
            raise ValueError(f"{k} 应为 {lo} 到 {hi}")
    if c["mode"]=="replay":
        return 1
    return 2*c["test"]+(0 if c["mode"]=="paired" else c["cases"])


def plan(c, results):
    if c["mode"]=="replay":
        yield "单局回溯",{"review":c},[c["seed"]]
        return
    params = dict(c)
    if c["mode"]!="paired":
        seeds = training_seeds(c["cases"],c["seed"],c["mode"]=="uniform")
        yield "回溯学习",{"review":c},seeds
        params["table"] = learn(results["回溯学习"])
    seeds = Random(c["seed"]).sample(range(1900000000,2100000000),c["test"])
    yield "配对验证",{"capital":None,"future":params},seeds


def experiment(arena,seed,policy,c):
    from scripts.research import summarize
    from .analyzer import extract_telemetry, classify_failure
    if policy=="review":
        return dict(policy=policy,**examine(
            arena,seed,c["turn"],c["back"],c["samples"],
            c["width"],c["depth"],c["decision"],
            policy_spec=c.get("policy_spec"),
            collect_multi=bool(c.get("collect_multi")),
        ))
    def factory(stage):
        if c.get("engine") == "m7" or c.get("genome") is not None or c.get("value_model") is not None:
            from .strategy_v2 import AdaptiveFuture
            pref = learned_policy(c["hybrid"]) if c.get("hybrid") else None
            agent = AdaptiveFuture(
                arena.catalog, arena.tables, stage,
                genome=c.get("genome"),
                value_model=c.get("value_model"),
                preference=pref,
            )
            if "table" in c:
                agent.macro = learned_policy(c["table"])
            return agent
        agent = Future(arena.catalog,arena.tables,stage,count=c["samples"],width=c["width"])
        if c.get("hybrid"):
            agent.preference = learned_policy(c["hybrid"])
        if "table" in c:
            agent.macro = learned_policy(c["table"])
        return agent
    g = arena.play(seed,"future",controls=False,factory=factory)
    row = summarize(arena,g,seed,policy)
    row["telemetry"] = extract_telemetry(arena, g)
    row["failure"] = classify_failure(row)
    action_seq = [[w["round"], w["actions"]] for w in g["rounds"]]
    row["action_hash"] = hashlib.sha1(json.dumps(action_seq, separators=(",", ":")).encode("utf-8")).hexdigest()[:12]
    return row

