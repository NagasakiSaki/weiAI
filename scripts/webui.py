"""Loopback-only local web client and M7 OpenAPI/Agent HTTP v1 server. Run with python -m scripts.webui."""
from __future__ import annotations

import argparse
import csv
import json
import multiprocessing
import os
import re
import secrets
import socket
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import parse_qs, urlsplit
from urllib.request import Request, urlopen

from simulator.runtime import verify_core, SOLO_DIFFICULTY, solo_mode
from weiai.advisor import optional_llm_advice
from weiai.lab import Lab, ROOT, ranking
from weiai.openapi import build_openapi_spec
from weiai.solo import paths, worker_limit

ASSETS = ROOT / "weiai" / "web"
HOME = Path(sys.executable).parent if getattr(sys, "frozen", False) else ROOT
if HOME.name == "dist" and (HOME.parent / "scripts" / "webui.py").is_file():
    HOME = HOME.parent
REFERENCE = ROOT / "reports" / "M6-paired.csv"
EVALUATION = ROOT / "reports" / "M65-paired.csv"


def reference(path=REFERENCE):
    rows = []
    if path.is_file():
        with path.open(encoding="utf-8-sig") as stream:
            for r in csv.DictReader(stream):
                pair = ("future", "capital") if path == EVALUATION else ("capital", "pivot")
                for prefix, policy in zip(("新版", "旧版"), pair):
                    rows.append(dict(policy=policy, seed=int(r["种子"]), win=int(r[prefix + "通关"]),
                                     passed=int(r[prefix + "通过"]), boss=r[prefix + "Boss"],
                                     fraction=float(r[prefix + "削血占比"])))
    return ranking(rows)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, data, kind="application/json", status=200, filename=None):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode() if kind == "application/json" else str(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; object-src 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.end_headers()
        self.wfile.write(data)

    def valid(self):
        return self.headers.get("Host") == self.server.host

    def _read_json_body(self, max_bytes=16384):
        size = int(self.headers.get("Content-Length", 0))
        if not 0 <= size <= max_bytes:
            raise ValueError("请求过长")
        raw = self.rfile.read(size) or b"{}"
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError("请求体必须是 JSON 对象")
        return data

    def requested_level(self, query):
        value = self.headers.get("X-Difficulty") or query.get("difficulty", [None])[0]
        if value is None:
            return None
        if not re.fullmatch(r"[1-9]|1[0-9]|20",value):
            raise ValueError("难度应为 1–20")
        return int(value)

    def agent(self, path, method="GET", query=None):
        query = query or {}
        if path == "/api/v1/openapi.json" and method == "GET" and self.valid():
            return self.reply(build_openapi_spec(self.server.host))

        auth = self.headers.get("Authorization", "")
        if (self.headers.get("Origin") or not self.valid() or not secrets.compare_digest(
                auth.encode(), ("Bearer " + self.server.agent_token).encode())):
            return self.reply(dict(error="仅接受本机 Bearer 凭据"), status=403)

        try:
            level = self.requested_level(query)
            lab = self.server.level_lab(level)
            if path == "/api/v1/system":
                if method != "GET":
                    raise ValueError("请使用 GET")
                return self.reply(lab.system_status())

            if path == "/api/v1/recommendations":
                if method != "GET":
                    raise ValueError("请使用 GET")
                ext = query.get("external", ["0"])[0] in ("1", "true")
                return self.reply(optional_llm_advice(lab.report(), allow_external=ext))

            if path == "/api/v1/models":
                if method != "GET":
                    raise ValueError("请使用 GET")
                return self.reply(dict(models=lab.list_models(), active=lab.active_model()))

            if path == "/api/v1/models/best":
                if method != "GET":
                    raise ValueError("请使用 GET")
                m = lab.best_model() or lab.active_model()
                if not m:
                    return self.reply(dict(error="暂无已保存模型"), status=404)
                return self.reply(m)

            m_rb = re.fullmatch(r"/api/v1/models/([0-9A-Za-z_-]{4,32})/rollback", path)
            if m_rb:
                if method != "POST":
                    raise ValueError("请使用 POST")
                return self.reply(lab.rollback_model(m_rb.group(1)))

            if path == "/api/v1/candidates":
                if method != "POST":
                    raise ValueError("请使用 POST")
                data = self._read_json_body(32768)
                return self.reply(lab.submit_candidate(data))

            match = re.fullmatch(
                r"/api/v1/jobs(?:/([0-9a-f]{12})(?:/(model|pause|resume|stop|budget|report|failures|comparison))?)?",
                path,
            )
            if not match:
                return self.reply(dict(error="路径无效"), status=404)
            key, op = match.groups()
            if key and level is None:
                lab = self.server.find_job(key)
            if key and key not in lab.jobs:
                return self.reply(dict(error="任务不存在"), status=404)

            if method == "POST":
                data = self._read_json_body(4096)
                if "mode" in data:
                    raise ValueError("无效参数")
                if not key:
                    if "difficulty" in data:
                        solo_mode(data["difficulty"])
                    requested = data.pop("difficulty",level)
                    if level is not None and requested != level:
                        raise ValueError("难度参数冲突")
                    lab, key = self.server.launch(requested, "start", None, dict(mode="auto", **data))
                elif op in ("pause", "resume", "stop") and not data:
                    if op == "resume":
                        self.server.launch(level,op,key,None,lab)
                    else:
                        lab.action(op, key)
                else:
                    raise ValueError("无效操作")
                return self.reply(lab.status(key, False))

            if method == "PATCH":
                if not key or op != "budget":
                    raise ValueError("请指定 /api/v1/jobs/{id}/budget")
                data = self._read_json_body(4096)
                return self.reply(lab.update_budget(key, data))

            # GET
            if op in ("pause", "resume", "stop", "budget"):
                raise ValueError("请使用 POST/PATCH")
            if op == "report":
                fmt = query.get("format", ["json"])[0]
                rep = lab.report(key, fmt=fmt)
                return self.reply(rep, "text/markdown" if fmt == "markdown" else "application/json")
            if op == "failures":
                return self.reply(lab.failures_view(key))
            if op == "comparison":
                return self.reply(lab.comparison_view(key))
            return self.reply(lab.status(key, op == "model"))
        except (ValueError, TypeError) as exc:
            return self.reply(dict(error=str(exc)), status=400)

    def do_GET(self):
        if not self.valid():
            return self.send_error(403)
        u = urlsplit(self.path)
        params = parse_qs(u.query)
        key = params.get("id", [""])[0]
        lab = self.server.lab
        if u.path == "/favicon.ico":
            return self.reply(b"", "image/x-icon", 204)
        if u.path.startswith("/api/v1/"):
            return self.agent(u.path, "GET", params)
        if u.path == "/api/summary":
            return self.reply(lab.status(key or None))
        if u.path == "/api/system":
            return self.reply(lab.system_status())
        if u.path == "/api/models":
            return self.reply(dict(models=lab.list_models(), active=lab.active_model()))
        if u.path == "/api/report":
            fmt = params.get("format", ["json"])[0]
            rep = lab.report(key or None, fmt=fmt)
            fname = f"weiAI-report-{key or 'latest'}.md" if fmt == "markdown" else None
            return self.reply(rep, "text/markdown" if fmt == "markdown" else "application/json", filename=fname)
        if u.path == "/api/recommendations":
            return self.reply(lab.recommendations())
        if u.path in ("/", "/advanced", "/app.css", "/app.js", "/home.css", "/home.js"):
            file = {"/": "home.html", "/advanced": "index.html"}.get(u.path, u.path[1:])
            kind = {"html": "text/html", "css": "text/css", "js": "application/javascript"}[file.split(".")[-1]]
            return self.reply((ASSETS / file).read_bytes(), kind)
        if u.path == "/api/info":
            return self.reply(dict(app="weiAI Lab", engine=lab.engine, token=self.server.token, workers=worker_limit(),
                                   cpu=os.cpu_count(), reference=self.server.reference, evaluation=self.server.evaluation))
        if u.path == "/api/state":
            return self.reply(lab.view(key, params.get("stage", [""])[0]))
        if u.path == "/api/detail":
            token = params.get("seed", [""])[0]
            if not token.isascii() or not token.isdigit() or len(token) > 10:
                return self.reply(dict(error="无效种子"), status=400)
            return self.reply(lab.detail(key, params.get("stage", [""])[0], int(token)))
        if u.path == "/results.csv":
            if key == "evaluation" and EVALUATION.is_file():
                return self.reply(EVALUATION.read_bytes(), "text/csv", filename="M65-paired.csv")
            if key == "reference" and REFERENCE.is_file():
                return self.reply(REFERENCE.read_bytes(), "text/csv", filename="M6-paired.csv")
            if key in lab.jobs:
                return self.reply(lab.export(key), "text/csv", filename=f"{key}.csv")
        if u.path == "/policy.json" and key in lab.jobs:
            j = lab.jobs[key]
            if j["state"] in ("done", "stopped"):
                return self.reply(j, filename=f"{key}.json")
        self.send_error(404)

    def do_POST(self):
        if self.path.startswith("/api/v1/"):
            u = urlsplit(self.path)
            return self.agent(u.path, "POST",parse_qs(u.query))
        if (not self.valid() or self.path != "/api/task" or
                self.headers.get("X-Lab") != self.server.token or
                self.headers.get("Origin") != "http://" + self.server.host):
            return self.send_error(403)
        try:
            data = self._read_json_body(4096)
            act = data.get("action")
            level = data.get("difficulty")
            if act == "difficulty":
                solo_mode(level)
                lab,_ = self.server.launch(level,act,None,None)
                return self.reply(dict(difficulty=lab.difficulty))
            lab = self.server.lab
            if level is not None and level != lab.difficulty:
                raise ValueError("难度已切换，请刷新页面")
            if act == "rollback":
                vid = data.get("versionId")
                if not vid:
                    raise ValueError("请指定回滚版本")
                return self.reply(lab.rollback_model(vid))
            if act == "budget":
                return self.reply(lab.update_budget(data.get("id"), data.get("config") or {}))
            if act in ("start","resume"):
                _,key = self.server.launch(level,act,data.get("id"),data.get("config"),lab)
            else:
                key = lab.action(act, data.get("id"), data.get("config"))
            return self.reply(dict(id=key))
        except (ValueError, TypeError) as exc:
            return self.reply(dict(error=str(exc)), status=400)

    def do_PATCH(self):
        if self.path.startswith("/api/v1/"):
            u = urlsplit(self.path)
            return self.agent(u.path, "PATCH",parse_qs(u.query))
        self.send_error(404)


class LocalServer(ThreadingHTTPServer):
    allow_reuse_address = os.name != "nt"

    def __init__(self,*args,**kwargs):
        super().__init__(*args,**kwargs)
        self.levels = {}
        self.level_lock = threading.RLock()
        self.locks = []

    def configure(self, base, lab):
        self.base = base
        self.lab = lab
        self.levels[lab.difficulty] = lab

    def level_lab(self, level):
        if level is None:
            return self.lab
        solo_mode(level)
        with self.level_lock:
            if level not in self.levels:
                file = level_path(self.base,level)
                try:
                    lock = exclusive(file)
                except SystemExit as exc:
                    raise ValueError(str(exc)) from exc
                try:
                    self.levels[level] = Lab(file,level)
                except Exception:
                    lock.close()
                    raise
                self.locks.append(lock)
            return self.levels[level]

    def find_job(self,key):
        with self.level_lock:
            return next((x for x in self.levels.values() if key in x.jobs),self.lab)

    def launch(self,level,op,key,config,target=None):
        with self.level_lock:
            target = target or self.level_lab(level)
            if self.lab.active and target is not self.lab:
                raise ValueError("请先暂停或结束当前难度的训练")
            if getattr(self,"temporary",False) and target is not self.lab:
                raise ValueError("前台单任务服务不支持切换难度")
            if op == "start":
                key = target.action(op,config=config)
            elif op == "resume":
                key = target.action(op,key)
            elif op != "difficulty":
                raise ValueError("无效操作")
            self.lab = target
            return target,key

    def close_levels(self):
        for lab in self.levels.values():
            lab.db.close()
        for lock in self.locks:
            lock.close()
        self.db_lock.close()

    def server_bind(self):
        if os.name == "nt":
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


def level_path(base,level):
    solo_mode(level)
    if level == SOLO_DIFFICULTY:
        return base
    return base.with_name(f"{base.stem}-d{level}{base.suffix}")


def exclusive(db):
    db.parent.mkdir(parents=True, exist_ok=True)
    lock = db.with_suffix(".lock").open("a+b")
    try:
        if os.name == "nt":
            import msvcrt
            lock.seek(0)
            msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        lock.close()
        raise SystemExit("此训练库已由其他工作台打开，请使用对应端口")
    return lock


def options(args):
    config = dict(mode="auto", preset=args.preset)
    if args.cycles is not None:
        config["cycles"] = args.cycles
    elif args.duration is None and args.max_games is None:
        config["cycles"] = 1
    if args.workers is not None:
        config["workers"] = args.workers
    if args.goal:
        config["goal"] = args.goal
    if args.duration is not None:
        config["durationMinutes"] = args.duration
    if args.max_games is not None:
        config["maxGames"] = args.max_games
    if args.target_winrate is not None:
        config["targetWinRate"] = args.target_winrate
    if args.stop_no_improve is not None:
        config["stopNoImprove"] = args.stop_no_improve
    if args.resource_mode:
        config["resourceMode"] = args.resource_mode
    return config


def output(status, waiting=False):
    print(json.dumps(status, ensure_ascii=True), flush=True)
    if status.get("state") in ("failed", "paused") and waiting:
        raise SystemExit(2)


def remote(url, args, token):
    headers = {"Authorization":"Bearer "+token, "Content-Type":"application/json"}
    if args.difficulty is not None:
        headers["X-Difficulty"] = str(args.difficulty)
    if args.command in ("pause", "resume", "stop", "model") and not args.id:
        raise ValueError("请指定任务 ID")
    if args.command == "system":
        req = Request(url + "/api/v1/system", headers=headers)
        with urlopen(req, timeout=10) as r:
            return output(json.load(r))
    if args.command == "models":
        req = Request(url + "/api/v1/models", headers=headers)
        with urlopen(req, timeout=10) as r:
            return output(json.load(r))
    if args.command == "rollback":
        if not args.id:
            raise ValueError("请指定模型版本 ID")
        req = Request(url + f"/api/v1/models/{args.id}/rollback", b"{}",
                      headers)
        with urlopen(req, timeout=10) as r:
            return output(json.load(r))

    suffix = "/" + args.id if args.id else ""
    if args.command in ("pause", "resume", "stop", "model", "report"):
        suffix += "/" + args.command

    def call(path, body=None):
        req = Request(url + "/api/v1/jobs" + path, None if body is None else json.dumps(body).encode(),
                      headers)
        try:
            with urlopen(req, timeout=10) as r:
                return json.load(r)
        except HTTPError as e:
            raise ValueError(e.read().decode()[:300]) from e

    body = None
    if args.command == "train":
        body = options(args)
        body.pop("mode")
    elif args.command in ("pause", "resume", "stop"):
        body = {}
    state = call(suffix, body)
    while args.wait and state.get("state") in ("running", "pausing", "stopping"):
        time.sleep(1)
        state = call("/" + state["id"])
    output(state, args.wait)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-open", action="store_true")
    parser.add_argument("--db", type=Path)
    parser.add_argument("--difficulty", type=int, choices=range(1,21), metavar="1..20")
    parser.add_argument("--rules", choices=("fitted","shipped"), default="fitted",
                        help="M8 solo difficulty profile, separately stored")
    parser.add_argument("command", nargs="?", choices=["train", "status", "pause", "resume", "stop", "model", "report", "system", "models", "rollback"])
    parser.add_argument("id", nargs="?")
    parser.add_argument("--preset", choices=["quick", "standard", "deep"], default="standard")
    parser.add_argument("--cycles", type=int, default=None)
    parser.add_argument("--workers", type=int)
    parser.add_argument("--goal", choices=["winrate", "target_50", "boss", "stability"], default="winrate")
    parser.add_argument("--duration", type=int, help="Unattended duration budget in minutes")
    parser.add_argument("--max-games", type=int, help="Max total games budget")
    parser.add_argument("--target-winrate", type=float, help="Target clear rate percentage (1-100)")
    parser.add_argument("--stop-no-improve", type=int, help="Early stop patience cycles (0-20)")
    parser.add_argument("--resource-mode", choices=["low", "balanced", "high", "unattended"], default="balanced")
    parser.add_argument("--wait", action="store_true")
    args = parser.parse_args()
    if args.command in ("resume", "pause", "stop", "model", "rollback") and not args.id:
        parser.error("请指定 ID")
    if args.id and args.command == "train":
        parser.error("任务 ID 无效")
    if args.id and args.command != "rollback" and not re.fullmatch("[0-9a-f]{12}", args.id):
        parser.error("任务 ID 无效")

    if args.rules == "shipped":
        os.environ["SIMCORE_SOLO_SCALE"] = "shipped"
    elif os.environ.get("SIMCORE_SOLO_SCALE"):
        parser.error("请改用 --rules shipped 或移除 SIMCORE_SOLO_SCALE")
    if args.db is None:
        args.db = HOME / "runs" / "webui" / ("lab-m81-" + args.rules + ".sqlite")
    base = args.db
    token_path = base.with_suffix(".token")
    difficulty = args.difficulty or SOLO_DIFFICULTY
    args.db = level_path(base,difficulty)
    host = f"127.0.0.1:{args.port}"
    url = "http://" + host
    try:
        server = LocalServer(("127.0.0.1", args.port), Handler)
    except OSError:
        if args.command:
            try:
                return remote(url, args, token_path.read_text().strip())
            except (OSError, ValueError) as exc:
                parser.error(str(exc))
        with urlopen(url + "/api/info", timeout=2) as r:
            current = json.load(r)
            if current.get("app") != "weiAI Lab" or current.get("engine",{}).get("profile") != args.rules or (args.difficulty and current.get("engine",{}).get("difficulty") != args.difficulty):
                parser.error("此端口已有其他版本或规则在运行，请指定其他 --port")
        if not args.no_open:
            webbrowser.open(url)
        return

    server.db_lock = exclusive(args.db)
    if args.command in ("pause", "stop", "status", "model", "report", "system", "models", "rollback"):
        server.server_close()
        if args.command in ("pause", "stop") or not args.db.is_file():
            if args.command == "system":
                return output(Lab(args.db,difficulty).system_status())
            parser.error("请先启动工作台")
        try:
            lab = Lab(args.db,difficulty)
            if args.command == "system":
                return output(lab.system_status())
            if args.command == "models":
                return output(dict(models=lab.list_models(), active=lab.active_model()))
            if args.command == "rollback":
                return output(lab.rollback_model(args.id))
            if args.command == "report":
                return output(lab.report(args.id))
            status = lab.status(args.id, args.command == "model")
        except ValueError as exc:
            parser.error(str(exc))
        if (args.id or args.command == "model") and not status["id"]:
            parser.error("未找到任务")
        return output(status)

    binary, data = paths()
    if not binary.exists():
        raise FileNotFoundError(binary)
    verify_core(data)
    server.host = host
    try:
        server.lab = Lab(args.db,difficulty)
    except ValueError as exc:
        server.server_close()
        parser.error(str(exc))
    server.configure(base,server.lab)
    server.temporary=bool(args.command)
    server.reference = reference()
    server.evaluation = reference(EVALUATION)
    server.token = secrets.token_urlsafe()
    if not token_path.exists():
        with token_path.open("x", encoding="ascii") as f:
            f.write(secrets.token_urlsafe(32))
    server.agent_token = token_path.read_text().strip()
    if len(server.agent_token) < 32:
        raise ValueError("本机凭据无效")

    if args.command:
        lab = server.lab
        try:
            key = lab.action("start", config=options(args)) if args.command == "train" else lab.action("resume", args.id)
        except ValueError as exc:
            parser.error(str(exc))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            lab.thread.join()
        finally:
            server.shutdown()
            server.server_close()
        result = lab.status(key)
        server.close_levels()
        return output(result, True)

    print(f"weiAI Lab    {url}    Ctrl+C to stop", flush=True)
    if not args.no_open:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
        server.lab.stop.set()
        if hasattr(server.lab, "thread"):
            server.lab.thread.join()
        server.close_levels()


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
