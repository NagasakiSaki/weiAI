"""Solo research environment. Only pass observations and masks to policies."""
import json
import operator
from contextlib import contextmanager
from copy import copy

from simulator import ProtocolSimulator
from simulator.runtime import SOLO_DIFFICULTY, solo_mode
from weiai.future import research_binary
from weiai.solo import paths
from .gym_solo import SoloGymEnv


class WeiGym(SoloGymEnv):
    """Gymnasium interface plus resampled preparation forks and paired tactical probes."""

    def __init__(self, difficulty=SOLO_DIFFICULTY):
        data = paths()[1]
        super().__init__(mode=solo_mode(difficulty), simulator=ProtocolSimulator(binary=research_binary(), data=data))
        self._match.economy_actions = True
        self._units = frozenset(json.loads((data / "season/chess.json").read_bytes()))
        self._seen = set()
        self._branch = False

    def reset(self, **kwargs):
        if self._branch:
            raise RuntimeError("reset would invalidate the parent")
        self._seen.clear()
        return super().reset(**kwargs)

    def _output(self):
        state = self._match.observe(0).state
        self._seen.update(s["id"] for s in state["shop"]["slots"]
                          if s and s.get("id") in self._units)
        return super()._output()

    def observe(self):
        return self._output()

    def _prep(self):
        v = self._match.observe(0)
        if '["end"]' not in v.actions or not 1 <= v.state["round"] <= 14:
            raise ValueError("expected a preparation menu in rounds 1–14")
        return v

    @contextmanager
    def scenario(self, world: int):
        """Resample hidden information from observed history. Never pass the game seed."""
        self._prep()
        if not self._seen:
            raise ValueError("missing public shop history")
        fork = copy(self)
        fork._branch = True
        fork._seen = self._seen.copy()
        fork._match = self._match.clone(operator.index(world), seen=self._seen)
        try:
            yield fork
        finally:
            fork.close()

    def probes(self, worlds, actions):
        """One Rust call, matrix indexed by independent world and candidate action."""
        v = self._prep()
        seeds = [operator.index(s) for s in worlds]
        indices = [operator.index(i) for i in actions]
        if not seeds or not indices or len(seeds)*len(indices)>4096:
            raise ValueError("expected 1..4096 tactical trials")
        if any(not 0<=s<2**32 for s in seeds):
            raise ValueError("invalid world")
        for i in indices:
            if not 0<=i<len(v.actions) or json.loads(v.actions[i])[0] not in ("end","move","equip"):
                raise ValueError("expected a legal end, move or equip index")
        return self._match.probes(v,seeds,indices)

    def close(self):
        if self._branch:
            if self._match._snapshot is not None:
                self._match.drop()
        else:
            super().close()
