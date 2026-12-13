import json
from threading import Thread
import unittest
from unittest.mock import Mock
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.webui import LocalServer, Handler


class AgentApi(unittest.TestCase):
    def setUp(self):
        server=LocalServer(("127.0.0.1",0),Handler)
        server.host="127.0.0.1:"+str(server.server_port)
        server.agent_token="temporary-test"
        self.url="http://"+server.host+"/api/v1/jobs"
        self.lab=server.lab=Mock()
        self.key="a"*12
        self.lab.jobs={self.key:{}}
        self.lab.action.return_value=self.key
        self.lab.status.return_value=dict(id=self.key)
        thread=Thread(target=server.serve_forever,kwargs={"poll_interval":0.02})
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)

    def call(self,suffix="",body=None,**headers):
        try:
            req=Request(self.url+suffix,None if body is None else json.dumps(body).encode(),
                        {"Authorization":"Bearer temporary-test",**headers})
            with urlopen(req,timeout=3) as res:
                return res.status,json.load(res)
        except HTTPError as e:
            e.close()
            return e.code,None

    def test_auth_and_validation(self):
        self.assertEqual(self.call(Authorization="")[0],403)
        self.assertEqual(self.call(Origin="http://other.invalid")[0],403)
        self.assertEqual(self.call("/"+"b"*12)[0],404)
        self.assertEqual(self.call(body=dict(mode="paired"))[0],400)
        self.assertEqual(self.call("/"+self.key+"/resume")[0],400)
        self.lab.action.assert_not_called()

    def test_jobs(self):
        self.assertEqual(self.call(body=dict(cycles=2)),(200,dict(id=self.key)))
        self.lab.action.assert_called_once_with("start",config=dict(mode="auto",cycles=2))
        for op in ("pause","resume"):
            self.assertEqual(self.call("/"+self.key+"/"+op,body={})[0],200)
            self.lab.action.assert_called_with(op,self.key)
        self.assertEqual(self.call("/"+self.key+"/model")[0],200)
        self.lab.status.assert_called_with(self.key,True)
