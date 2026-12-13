"""Pack-scoped engines. A single caller submits ordered batches to independent processes."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import AbstractContextManager
import ctypes
import json
import os
from queue import Queue, Empty
import subprocess
from threading import Thread

from simulator import ProtocolSimulator
from simulator.runtime import GAME_VERSION
from .battle import js_command, rust_paths, validate_pack, make_spec, parse_results


def worker_limit(free_mib=None):
    if free_mib is None and os.name == "nt":
        # MEMORYSTATUSEX: length, load, total physical bytes, free physical bytes, ...
        status = (ctypes.c_uint64 * 8)()
        status[0] = ctypes.sizeof(status)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):
            free_mib = status[2] // 2**20
    cpu = max(1, (os.cpu_count() or 2) // 2)
    return min(4, cpu, max(1, (free_mib - 2048) // 1024) if free_mib is not None else 2)


class Node:
    def __init__(self, pack):
        command, root = js_command(pack)
        self.proc = subprocess.Popen(command, cwd=root, text=True, encoding="utf8",
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.lines = Queue()
        Thread(target=self.read, daemon=True).start()

    def read(self):
        try:
            for line in self.proc.stdout:
                self.lines.put(line)
        finally:
            self.lines.put("")

    def run(self, specs):
        self.proc.stdin.write(json.dumps(dict(specs=specs)) + "\n")
        self.proc.stdin.flush()
        try:
            line = self.lines.get(timeout=60)
        except Empty:
            raise ValueError("JS 批次运行超时") from None
        try:
            return json.loads(line)
        except ValueError:
            raise ValueError("JS 引擎异常 " + line[:400]) from None

    def shutdown(self):
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait()
        self.proc.stdin.close()
        self.proc.stdout.close()


class BattlePool(AbstractContextManager):
    def __init__(self, pack, pos, workers=None):
        validate_pack(pack, pos)
        self.pack, self.pos = pack, pos
        self.workers = worker_limit() if workers is None else workers
        if not 1 <= self.workers <= 8:
            raise ValueError("并发数应为 1 到 8")
        self.executor = ThreadPoolExecutor(self.workers)
        self.nodes = {}
        self.paths = None
        self.note = ""
        if pack.version == GAME_VERSION:
            try:
                self.paths = rust_paths(pack, pos)
            except (ValueError, OSError, KeyError) as error:
                self.note = str(error)

    def run(self, candidates, seeds, engine="JS"):
        jobs = [(i, seed, make_spec(self.pack, self.pos, plan, seed))
                for i, plan in candidates for seed in seeds]
        if not jobs or engine not in ("JS", "Rust"):
            raise ValueError("空批次或无效引擎")
        rust = engine == "Rust"
        if rust and not self.paths:
            raise ValueError(self.note or "没有匹配的 Rust 数据")
        count = min(self.workers, len(jobs))
        nodes = self.nodes.setdefault(engine, [])
        if not rust and len(nodes) < count:
            validate_pack(self.pack, self.pos)
        while len(nodes) < count:
            nodes.append(ProtocolSimulator(binary=self.paths[0], data=self.paths[1])
                         if rust else Node(self.pack))

        def execute(node, chunk):
            if rust:
                node.start()
                return [node.battle(spec)["result"] for spec in chunk]
            return node.run(chunk)

        futures = [self.executor.submit(execute, node, [j[2] for j in jobs[k::count]])
                   for k, node in enumerate(nodes[:count])]
        records = [None] * len(jobs)
        try:
            for k, future in enumerate(futures):
                records[k::count] = future.result()
            return parse_results(self.pos, jobs, records, engine)
        except Exception:
            for future in futures:
                future.exception()
            self.release(engine)
            raise

    def release(self, engine):
        for node in self.nodes.pop(engine, ()):
            node.shutdown()

    def close(self):
        self.executor.shutdown()
        for engine in list(self.nodes):
            self.release(engine)

    def __exit__(self, *args):
        self.close()
