import unittest
import test_control
import manager

class ManualReconnect(unittest.TestCase):
    def test_quarantined_peer_only(self):
        f=test_control.Commands()
        f.setUp()
        self.addCleanup(f.doCleanups)
        m,s=f.m,f.s
        s.connected.clear()
        s.excluded.add("A")
        s.peers["A"]["addresses"]=["example"]
        c=s.channels["chan"]=dict(peer="A", id="chan", quarantined=True, online=False)
        calls=[]
        def rpc(method, **params):
            calls.append((method,params))
            return dict(peers=[dict(id="A",connected=True)])
        m.rpc=rpc
        request=dict(action="reconnect",peer="A",channel="chan")
        with self.assertRaises(ValueError):
            m.handle(dict(request,peer="B"))
        with self.assertRaises(ValueError):
            m.handle(dict(action="connect",peer="A"))
        m.excluded.add("A")
        with self.assertRaises(ValueError):
            m.handle(request)
        m.excluded.clear()
        self.assertFalse(calls)
        m.handle(request)
        self.assertEqual(calls,[("connect",dict(id="A")),("listpeers",{})])
        self.assertIn("A",s.excluded)
        self.assertTrue(manager.eligibility(s,"chan",True,False))
        self.assertTrue(manager.eligibility(s,"chan",False,False))
        c["quarantined"]=False
        self.assertFalse(m.can_reconnect(s,c))
