"""Drive the upstream `simcore match` protocol over UTF-8 JSON lines."""

from __future__ import annotations

import json
import logging
import subprocess
from collections import deque
from collections.abc import Sequence
from dataclasses import dataclass
from math import isfinite
from pathlib import Path
from queue import Empty, Queue
from threading import Lock, Thread
from types import TracebackType
from typing import Self, TextIO

from .runtime import DEFAULT_BINARY, DEFAULT_DATA, GAME_VERSION, verify_core

type JSONValue = None | bool | int | float | str | list[JSONValue] | dict[str, JSONValue]
type JSONObject = dict[str, JSONValue]
type Action = list[JSONValue]

log = logging.getLogger(__name__)


class SimulatorError(RuntimeError):
    """The simulator could not start, lost its connection, or returned an invalid reply."""


class EngineRejected(SimulatorError):
    """The Rust engine rejected a request and returned an error reply."""


@dataclass(frozen=True, eq=False, slots=True)
class Session:
    """Opaque client-scoped handle. Rust can reuse ID 0 on reset."""

    id: int


@dataclass(frozen=True, slots=True)
class Decision:
    id: int
    seat: int
    kind: str


@dataclass(frozen=True, slots=True)
class Observation:
    session: Session
    state: JSONObject
    decision: Decision | None
    legal: tuple[Action, ...]
    done: bool
    result: JSONObject | None


def _read_stdout(pipe: TextIO, replies: Queue[str | Exception | None]) -> None:
    try:
        for line in pipe:
            replies.put(line)
    except (OSError, UnicodeError) as error:
        replies.put(error)
    finally:
        replies.put(None)


def _read_stderr(pipe: TextIO, recent: deque[str]) -> None:
    for line in pipe:
        message = line.rstrip()
        recent.append(message)
        log.warning("simcore: %s", message)


class ProtocolSimulator:
    """One simcore process with one root match and any number of Rust clones.

    Observations are full engine state and are suitable for trusted diagnostics only.
    """

    def __init__(
        self,
        binary: Path | str = DEFAULT_BINARY,
        data: Path | str = DEFAULT_DATA,
        *,
        timeout: float = 30.0,
    ) -> None:
        if not isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be finite and positive")
        self.binary = Path(binary).resolve()
        self.data = Path(data).resolve()
        self.timeout = timeout
        self._lock = Lock()
        self._process: subprocess.Popen[str] | None = None
        self._readers: tuple[Thread, ...] = ()
        self._replies: Queue[str | Exception | None] = Queue()
        self._stderr: deque[str] = deque(maxlen=8)
        self._sessions: dict[Session, int | None] = {}

    def __enter__(self) -> Self:
        self.start()
        return self

    def __exit__(
        self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: TracebackType | None,
    ) -> None:
        self.shutdown()

    def start(self) -> None:
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                return
            self._stop()
            self._replies = Queue()
            self._stderr = deque(maxlen=8)
            try:
                process = subprocess.Popen(
                    [str(self.binary), "match", "--data", str(self.data)],
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    encoding="utf-8", errors="replace",
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
            except OSError as error:
                raise SimulatorError(f"cannot launch {self.binary}: {error}") from error
            self._process = process
            assert process.stdout is not None and process.stderr is not None
            self._readers = (
                Thread(target=_read_stdout, args=(process.stdout, self._replies), daemon=True),
                Thread(target=_read_stderr, args=(process.stderr, self._stderr), daemon=True),
            )
            for reader in self._readers:
                reader.start()
            probe = self._exchange({"op": "observe", "session": 0, "includeLegal": False})
            if probe != {"error": "unknown session"}:
                raise self._broken("simcore did not acknowledge the startup probe")
            try:
                verify_core(self.data)
            except (OSError, ValueError) as error:
                raise self._broken(str(error)) from error
            log.info("started simcore process %d", process.pid)

    def reset(
        self, mode: str | int, seed: int, seats: int,
        *, profiles: Sequence[JSONObject | None] = (),
    ) -> Observation:
        """Start a new root. `mode` is an upstream mode ID or a multiplayer tier 1–4."""
        if isinstance(mode, str) and mode:
            mode_field = "mode"
        elif type(mode) is int and 1 <= mode <= 4:
            mode_field = "tier"
        else:
            raise ValueError("mode must be a mode ID or multiplayer tier 1–4")
        self._check_seed(seed)
        if type(seats) is not int or not 1 <= seats <= 4 or len(profiles) > seats:
            raise ValueError("expected 1–4 seats and at most one profile per seat")
        with self._lock:
            reply = self._request(
                "reset", **{mode_field: mode}, seed=seed, seats=seats, profiles=list(profiles),
            )
            snapshot = self._observation(Session(0), reply)
            self._sessions.clear()
            self._remember(snapshot)
            return snapshot

    def observe(self, session: Session, player: int | None = None) -> Observation:
        if player is not None:
            raise NotImplementedError("simcore does not expose a verified player-visible observation")
        with self._lock:
            self._current_decision(session)
            return self._observation(session, self._request("observe", session=session.id))

    def legal_actions(self, session: Session, player: int | None = None) -> tuple[Action, ...]:
        snapshot = self.observe(session)
        if player is not None and (snapshot.decision is None or snapshot.decision.seat != player):
            return ()
        return snapshot.legal

    def step(
        self, session: Session, action: Action, *, decision_id: int | None = None,
    ) -> Observation:
        with self._lock:
            current = self._current_decision(session)
            if current is None:
                raise EngineRejected("match has ended")
            reply = self._request(
                "step", session=session.id, id=current if decision_id is None else decision_id,
                action=action,
            )
            snapshot = self._observation(session, reply)
            self._remember(snapshot)
            return snapshot

    def probes(self, session: Session, seeds, actions):
        with self._lock:
            self._current_decision(session)
            rows = self._request("probes", session=session.id, seeds=seeds, actions=actions)["scores"]
            if len(rows) != len(seeds) or any(len(r) != len(actions) for r in rows):
                raise self._broken("incomplete paired scenarios")
            return rows

    def clone(self, session: Session, seed: int | None = None, *, seen=None) -> Observation:
        if seed is not None:
            self._check_seed(seed)
        with self._lock:
            self._current_decision(session)
            reply = (self._request("clone", session=session.id, seed=seed) if seen is None else
                     self._request("scenario", session=session.id, seed=seed, seen=sorted(seen)))
            handle = reply.get("session")
            if type(handle) is not int or handle <= 0:
                raise self._broken("invalid clone handle")
            snapshot = self._observation(Session(handle), reply)
            self._remember(snapshot)
            return snapshot

    def battle(self, battle_spec: JSONObject) -> JSONObject:
        if battle_spec.get("version") != GAME_VERSION:
            raise ValueError(f"battle spec must declare version {GAME_VERSION}")
        with self._lock:
            reply = self._request("battle", spec=battle_spec)
            if type(reply.get("frames")) is not int or not isinstance(reply.get("result"), dict):
                raise self._broken("invalid battle reply")
            return reply

    def close(self, session: Session) -> None:
        with self._lock:
            self._current_decision(session)
            if self._request("drop", session=session.id) != {"dropped": session.id}:
                raise self._broken("invalid drop reply")
            del self._sessions[session]

    def drop(self, session: Session) -> None:
        """Release a root or fork through the upstream drop operation."""
        self.close(session)

    def has_session(self, session: Session) -> bool:
        with self._lock:
            return session in self._sessions and self._process is not None and self._process.poll() is None

    def shutdown(self) -> None:
        with self._lock:
            self._stop()

    @staticmethod
    def _check_seed(seed: int) -> None:
        if type(seed) is not int or not 0 <= seed <= 2**32 - 1:
            raise ValueError("seed must be an unsigned 32-bit integer")

    def _current_decision(self, session: Session) -> int | None:
        if session not in self._sessions:
            raise SimulatorError("session is closed, reset, or belongs to another simulator")
        return self._sessions[session]

    def _remember(self, snapshot: Observation) -> None:
        self._sessions[snapshot.session] = snapshot.decision.id if snapshot.decision else None

    def _observation(self, session: Session, reply: JSONObject) -> Observation:
        state, done, result = reply.get("state"), reply.get("done"), reply.get("result")
        legal, raw = reply.get("legal"), reply.get("decision")
        if (reply.get("session") != session.id or not isinstance(state, dict)
                or type(done) is not bool or not isinstance(legal, list)
                or not all(isinstance(action, list) for action in legal)):
            raise self._broken("invalid observation reply")
        match = state.get("match")
        if not isinstance(match, dict) or match.get("version") != GAME_VERSION:
            raise self._broken(f"observation must declare version {GAME_VERSION}")
        if done:
            if raw is not None or legal or not isinstance(result, dict):
                raise self._broken("invalid terminal observation")
            return Observation(session, state, None, (), True, result)
        if not isinstance(raw, dict) or result is not None:
            raise self._broken("invalid active observation")
        ident, seat, kind = raw.get("id"), raw.get("seat"), raw.get("kind")
        if type(ident) is not int or type(seat) is not int or not isinstance(kind, str):
            raise self._broken("invalid decision")
        return Observation(session, state, Decision(ident, seat, kind), tuple(legal), False, None)

    def _request(self, op: str, **fields: JSONValue) -> JSONObject:
        reply = self._exchange({"op": op, **fields})
        if "error" in reply:
            raise EngineRejected(f"{op}: {reply['error']}")
        return reply

    def _exchange(self, request: JSONObject) -> JSONObject:
        process = self._process
        if process is None or process.stdin is None:
            raise SimulatorError("start the simulator before issuing requests")
        line = json.dumps(request, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        try:
            process.stdin.write(line + "\n")
            process.stdin.flush()
            response = self._replies.get(timeout=self.timeout)
        except Empty as error:
            raise self._broken(f"timed out waiting for {request['op']!r}") from error
        except OSError as error:
            raise self._broken("could not write to simcore") from error
        except KeyboardInterrupt:
            self._stop()
            raise
        if not isinstance(response, str):
            raise self._broken("simcore closed its reply stream")
        try:
            reply: JSONValue = json.loads(response)
        except ValueError as error:
            raise self._broken("simcore emitted invalid JSON") from error
        if not isinstance(reply, dict):
            raise self._broken("simcore reply was not a JSON object")
        return reply

    def _broken(self, message: str) -> SimulatorError:
        self._stop()
        details = "\n".join(self._stderr)
        return SimulatorError(f"{message}\n{details}" if details else message)

    def _stop(self) -> None:
        process = self._process
        self._process = None
        self._sessions.clear()
        if process is None:
            return
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        try:
            process.stdin.close()
        except OSError:
            pass
        try:
            process.wait(timeout=1)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        for reader in self._readers:
            reader.join()
        self._readers = ()
        process.stdout.close()
        process.stderr.close()
        log.info("stopped simcore process %d (exit %s)", process.pid, process.returncode)
