"""Gymnasium solo adapter. Mask indices refer to the current visible action menu."""
from simulator.runtime import SOLO_MODE
import json
import operator
import string

import gymnasium as gym
import numpy as np

from simulator import ProtocolSimulator
from .match import ACTION_CAPACITY, SoloEnv


class SoloGymEnv(gym.Env):
    metadata = {"render_modes": []}

    def __init__(self, mode: str = SOLO_MODE, *, simulator=None) -> None:
        super().__init__()
        self._sim = simulator if simulator is not None else ProtocolSimulator()
        self._match = SoloEnv(self._sim, mode)
        self.action_space = gym.spaces.Discrete(ACTION_CAPACITY)
        self.observation_space = gym.spaces.Text(max_length=2**21, charset=string.printable)

    def _output(self) -> tuple[str, dict]:
        view = self._match.observe(0)
        obs = json.dumps({"state": view.state, "actions": view.actions, "victory": view.victory},
                         sort_keys=True, separators=(",", ":"))
        if len(view.actions) > self.action_space.n or len(obs) > self.observation_space.max_length:
            raise ValueError("observation exceeded the declared Gymnasium spaces")
        mask = np.frombuffer(view.action_mask(operator.index(self.action_space.n)), dtype=np.int8).copy()
        return obs, {"action_mask": mask}

    def reset(self, *, seed: int | None = None, options: dict | None = None) -> tuple[str, dict]:
        super().reset(seed=seed)
        self._sim.start()
        self._match.reset(int(self.np_random.integers(2**32)) if seed is None else seed)
        return self._output()

    def step(self, action: int) -> tuple[str, float, bool, bool, dict]:
        done = self._match.step(self._match.observe(0), operator.index(action))
        obs, info = self._output()
        reward = float(self._match.observe(0).victory or False)
        return obs, reward, done, False, info

    def close(self) -> None:
        self._sim.shutdown()
