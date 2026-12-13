"""Check setup marginals on independent seeds and compare two distinct hidden parents."""
from simulator.runtime import SOLO_MODE
from collections import Counter
from pathlib import Path
import json

from weiai.future import Future, research_binary, worlds
from weiai.curriculum import fingerprint,remember
from weiai.solo import Arena, ProtocolSimulator, public_choices
from simulator.runtime import DEFAULT_BINARY


def prepare(arena):
    env = arena.env
    env.reset(182925)
    env.economy_actions = True
    agent = Future(arena.catalog,arena.tables,env._current().state["match"]["stageId"])
    for _ in range(500):
        view = env.observe(0)
        agent.observe_public(public_choices(env._current().state))
        remember(agent,view)
        index = agent.act(view)
        if view.state["round"]==7 and view.actions[index]=='["end"]':
            return env,agent
        if env.step(view,index):
            break
    raise ValueError("missing calibration case")


def public_tag(env):
    return fingerprint(env.observe(0),public_choices(env._current().state))


def audit(n):
    sampled,raw = Counter(),Counter()
    seeds = worlds(253,n)
    with ProtocolSimulator(binary=research_binary()) as sim:
        arena = Arena(sim)
        e,a = prepare(arena)
        tag = public_tag(e)
        weights = arena.rules["bossWeights"]
        for seed in seeds:
            f = e.clone(seed,seen=a.seen)
            try:
                m = f._current().state["match"]
                assert not a.seen.intersection(m["bannedChess"])
                assert public_tag(f)==tag
                sampled[m["bossId"]]+=1
            finally:
                f.drop()
        e.drop()
    with ProtocolSimulator(binary=DEFAULT_BINARY) as sim:
        for seed in worlds(254,n):
            original = sim.reset(SOLO_MODE,seed,1)
            raw[original.state["match"]["bossId"]]+=1
    keys = raw.keys()|sampled.keys()
    return dict(count=n,original=raw,scenario=sampled,weights=weights,
                observedCards=len(a.seen),tv=sum(abs(raw[k]-sampled[k]) for k in keys)/(2*n))


if __name__=="__main__":
    result = audit(512)
    Path("reports/M65-sampling.json").write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding="utf8")
    print(result)
