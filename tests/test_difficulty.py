import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.request import Request, urlopen
from urllib.error import HTTPError

from environments.weigym import WeiGym
from scripts.webui import Handler, LocalServer, exclusive, level_path
from simulator.runtime import solo_mode
from weiai.lab import Lab


class DifficultyTests(unittest.TestCase):
    def test_worlds(self):
        for value in (None, True, "13", 1.5, 0, 21):
            with self.assertRaises(ValueError):
                solo_mode(value)
        for level in (1,20):
            with WeiGym(level) as env:
                obs,_ = env.reset(seed=182925)
                self.assertEqual(env._match._current().state["match"]["modeId"],solo_mode(level))
                for _ in range(100):
                    actions = json.loads(obs)["actions"]
                    if '["end"]' in actions:
                        break
                    obs,_,_,_,_=env.step(0)
                self.assertEqual(len(env.probes([5],[actions.index('["end"]')])),1)
                with env.scenario(29) as other:
                    self.assertEqual(other._match.configured_mode,solo_mode(level))

    def test_server_levels(self):
        with tempfile.TemporaryDirectory() as temp, LocalServer(("127.0.0.1",0),Handler) as server:
            base=Path(temp)/"lab.sqlite"
            server.host="127.0.0.1:"+str(server.server_port)
            server.agent_token="test"
            server.db_lock=exclusive(base)
            server.configure(base, Lab(base))
            thread=threading.Thread(target=server.serve_forever,kwargs={"poll_interval":.03})
            thread.start()
            def call(body=None,suffix=""):
                request=Request("http://"+server.host+"/api/v1/jobs"+suffix,
                    None if body is None else json.dumps(body).encode(),{"Authorization":"Bearer test"})
                with urlopen(request,timeout=8) as response:
                    return json.load(response)
            try:
                self.assertEqual(call()["difficulty"],13)
                for level in (True,"5",None,0,21):
                    with self.assertRaises(HTTPError) as err:
                        call({"difficulty":level})
                    self.assertEqual(err.exception.code,400)
                with patch("weiai.lab.Lab.run"):
                    job=call({"difficulty":7,"preset":"quick"})
                    self.assertEqual(job["difficulty"],7)
                    self.assertEqual(server.lab.db_path,level_path(base,7))
                    with self.assertRaises(HTTPError):
                        call({"difficulty":1})
                    server.lab.thread.join()
                    server.lab.active=None
                    server.launch(13,"difficulty",None,None)
                    self.assertEqual(call()["state"],"idle")
                    self.assertEqual(call(suffix="/"+job["id"])["difficulty"],7)
                    self.assertNotEqual(server.lab.engine["digest"],job["digest"])
            finally:
                server.shutdown()
                thread.join()
                server.close_levels()
