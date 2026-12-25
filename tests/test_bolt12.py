import tempfile
import unittest
from types import SimpleNamespace
from manager import Manager, change_bolt12, bolt12_offers
from operator_api import openapi


class Offers(unittest.TestCase):
    def setUp(self):
        self.rows=[]
        self.s=SimpleNamespace(owner="node",caps=dict(bolt12=True))

    def rpc(self,method,**args):
        if method=="listinvoices":
            return {"invoices":self.invoices}
        if method=="listoffers":
            return {"offers":self.rows}
        if method=="offer":
            self.assertFalse(args["single_use"])
            self.assertIn(args["amount"],("any","500000msat"))
            key=str(len(self.rows))*64
            self.rows.append(dict(offer_id=key,active=True,single_use=False,label=args["label"],bolt12="lno1abc"))
            return dict(offer_id=key)
        self.assertEqual(method,"disableoffer")
        self.rows[int(args["offer_id"][0])]["active"]=False

    def test_receive(self):
        create=dict(action="bolt12_create",node="node",description="Offers")
        first=change_bolt12(self.rpc,self.s,create)
        self.assertEqual(first,change_bolt12(self.rpc,self.s,create))
        self.assertEqual(len(self.rows),1)
        self.assertEqual(change_bolt12(self.rpc,self.s,dict(create,sat=500))["sat"],500)
        inv=dict(local_offer_id=first["id"],status="paid",paid_at=4,amount_received_msat=750)
        self.assertEqual(bolt12_offers(self.rpc,[inv,dict(inv,status="unpaid"),dict(inv,local_offer_id=None)])[0]["payments"],[dict(at=4,msat=750)])
        self.invoices=[inv]
        with tempfile.TemporaryDirectory() as home:
            m=Manager(home,self.rpc,lambda:{"id":"node"},set(),"unused")
            m.snapshot=lambda:self.s
            report=m.handle(dict(action="bolt12_list",node="node"))
            self.assertTrue(report["available"])
            self.assertEqual(report["offers"][0]["offer"],first["offer"])
            self.assertEqual(report["offers"][0]["payments"],[dict(at=4,msat=750)])
        stop=dict(action="bolt12_disable",node="node",id=first["id"])
        with self.assertRaises(ValueError):
            change_bolt12(self.rpc,self.s,stop)
        change_bolt12(self.rpc,self.s,dict(stop,confirm=True))
        self.assertIsNone(bolt12_offers(self.rpc)[0]["offer"])
        self.assertTrue(self.rows[1]["active"])

    def test_boundaries(self):
        self.assertEqual([k for k in openapi("read")["paths"] if "bolt12" in k], ["/api/v1/bolt12_list"])
        create=dict(action="bolt12_create",node="node",description="Offers")
        for extra in [dict(node="wrong"),dict(sat=-1),dict(description="")]:
            with self.assertRaises(ValueError):
                change_bolt12(self.rpc,self.s,create|extra)
        self.s.caps["lnd"]=True
        with self.assertRaises(ValueError):
            change_bolt12(self.rpc,self.s,create)
        self.assertFalse(self.rows)
