"""Simulated channel events and local Knots replies."""
import os
import re
import unittest
from unittest.mock import Mock, patch

import recovery as bridge
from manager import readiness_timeout

class PassiveRecovery(unittest.TestCase):
    def setUp(self):
        self.legs = [dict(peer=k * 66, output=k + ":0") for k in "ab"]
        self.ready = ("1970-01-01T00:00:02.000Z INFO    " + "a"*66 +
                      "-chan#15: Finished processing confirmed stfu, channel_id count: 1, results count: 1")
        self.timeout = ("1970-01-01T00:10:02.000Z INFO    " + "a"*66 +
                        "-chan#15: Peer transient failure in CHANNELD_NORMAL: channeld sent STFU mode timed out.")

    @patch.object(bridge.subprocess, "check_output")
    def test_exact_log_prefix(self, logs):
        job = dict(started=1, plan=dict(ids=["a"*64,"b"*64], replacements=self.legs))
        prefix = "Zeus. 1"
        logs.return_value = prefix + self.timeout + "\n" + prefix + self.ready
        self.assertEqual(bridge.abort_evidence((123,456), job, prefix), {})
        pattern = next(x[7:] for x in logs.call_args.args[0] if x.startswith("--grep="))
        self.assertTrue(re.search(pattern, prefix + self.ready))
        self.assertFalse(re.search(pattern, "ZeusX 1" + self.ready))
        self.assertIsNone(bridge.abort_evidence((123,456), job, "Other"))

    def test_requires_matching_incomplete_sequence(self):
        complete = self.ready.replace("a"*66, "b"*66).replace("1, results count: 1", "0, results count: 2")
        self.assertTrue(readiness_timeout([self.ready, self.timeout], self.legs, 1))
        for events in ([], [self.ready], [self.timeout], [self.ready, complete, self.timeout],
                       [self.ready, self.ready, self.timeout], [self.ready, self.timeout.replace("#15", "#16")],
                       [self.ready, self.timeout.replace("00:10", "00:09")]):
            self.assertFalse(readiness_timeout(events, self.legs, 1))

    def test_negotiation_requires_all_channels_and_abort_evidence(self):
        from manager import negotiation_aborted
        p = dict(ids=["1"*64,"2"*64],replacements=self.legs)
        done = self.ready.replace("a"*66,"b"*66).replace("#15","#16").replace("1, results count: 1","0, results count: 2")
        a = "1970-01-01T00:00:35.000Z INFO    " + "a"*66 + "-channeld-chan#15: "
        b = a.replace("a"*66,"b"*66).replace("#15","#16")
        remote = a + "Peer initiated tx_abort for reason: ABORT channel " + "1"*64 + ": timeout: negotiation took over 30s"
        ack = b + "We got TX_ABORT ack, now telling master about it"
        lost = b + "Peer connection lost"
        noop = b + "Abort requested with no splice in progress"
        start = [self.ready, done]
        self.assertTrue(negotiation_aborted(start+[remote,ack],p,1))
        self.assertTrue(negotiation_aborted(start+[remote,lost,noop],p,1))
        early = a + "Peer connection lost"
        later = a + "Abort requested with no splice in progress"
        self.assertTrue(negotiation_aborted([self.ready,early,done,later,ack],p,1))
        self.assertFalse(negotiation_aborted([early,self.ready,done,later,ack],p,1))
        self.assertFalse(negotiation_aborted([self.ready,early,later,done,ack],p,1))
        other_ack = a + "We got TX_ABORT ack, now telling master about it"
        self.assertTrue(negotiation_aborted(start+[lost,noop,other_ack],p,1))
        for tail in ([other_ack,noop,lost], [lost,noop], [lost,other_ack], [noop,other_ack],
                     [lost,noop.replace("#16","#18"),other_ack], [other_ack,ack], [remote],[remote,noop],[remote,lost],[ack],[remote.replace("1"*64,"2"*64),ack]):
            self.assertFalse(negotiation_aborted(start+tail,p,1))

    def test_peer_refusal_reason_is_opaque(self):
        from manager import negotiation_aborted
        p = dict(ids=["1"*64,"2"*64], replacements=self.legs)
        done = self.ready.replace("a"*66,"b"*66).replace("#15","#16").replace("1, results count: 1","0, results count: 2")
        a = "1970-01-01T00:00:04.000Z INFO    " + "a"*66 + "-channeld-chan#15: "
        b = a.replace("a"*66,"b"*66).replace("#15","#16")
        event = a + "Peer initiated tx_abort for reason: ABORT channel " + "1"*64 + ": "
        ack = b + "We got TX_ABORT ack, now telling master about it"
        start = [self.ready, done]
        for reason in ("input type refused: only P2WPKH and P2TR key path inputs",
                       "another policy", "", "timeout: negotiation took over 30s"):
            self.assertTrue(negotiation_aborted(start+[event+reason,ack],p,1))
        noop = a + "Abort requested with no splice in progress"
        self.assertTrue(negotiation_aborted(start+[event+"policy",noop,ack],p,1))
        for tail in ([noop,event,ack], [event,noop,noop,ack], [event,noop], [event], [event,event,ack], [event.replace("1"*64,"2"*64),ack],
                     [event.replace("#15","#17"),ack], [event.replace("1"*64,"f"*64),ack],
                     [event.replace("ABORT channel", "channel"),ack], [event+"\n"+ack]):
            self.assertFalse(negotiation_aborted(start+tail,p,1))

    def test_abort_history_matches_only_refusing_peer(self):
        from manager import negotiation_aborted
        p = dict(ids=["1"*64,"2"*64], replacements=self.legs)
        done = self.ready.replace("a"*66,"b"*66).replace("1, results count: 1","0, results count: 2")
        a = "1970-01-01T00:00:04.000Z INFO    " + "a"*66 + "-channeld-chan#15: "
        ack = a.replace("a"*66,"b"*66) + "We got TX_ABORT ack, now telling master about it"
        event = a + "Peer initiated tx_abort for reason: ABORT channel " + "1"*64 + ": "
        for reason,code in (("too_many_aborts","cooldown"), ("input type refused: only P2WPKH","incompatible"),
                            ("some other reason","refused")):
            found = {}
            self.assertTrue(negotiation_aborted([self.ready,done,event+reason,ack],p,1,found))
            self.assertEqual(found, {"a"*66:code})

    @patch.dict(os.environ, ZEUS_BITCOIN_CLI="/bin/false")
    @patch.object(bridge.subprocess, "check_output")
    def test_change_matches_tip_depth_and_value(self, run):
        manager = Mock()
        manager.identity.return_value = {"blockheight":5}
        manager.rpc.return_value = {"blockhash":"f"*64}
        bridge.configure(manager, (123,456), Mock())
        change = {"a"*64+":1":11000}
        coin = '{"bestblock":"%s","confirmations":1,"value":0.00000011}' % ("f"*64)
        run.return_value = coin
        self.assertTrue(manager.verify_change(change,5,5))
        self.assertEqual(run.call_args.args[0][-4:], ["gettxout", "a"*64, "1", "true"])
        for bad in ("", "null", coin.replace("f"*64,"a"*64), coin.replace("11","12")):
            run.return_value = bad
            self.assertFalse(manager.verify_change(change,5,5))
        run.return_value = coin
        self.assertFalse(manager.verify_change(change,5,4))
        self.assertFalse(manager.verify_change(change,6,6))
        self.assertFalse(manager.verify_change({"invalid":11000},5,5))

    @patch.dict(os.environ, ZEUS_BITCOIN_CLI="/bin/false")
    @patch.object(bridge.subprocess, "check_output")
    @patch.object(bridge, "abort_evidence")
    def test_abort_requires_all_proofs(self, events, run):
        manager = Mock()
        manager.identity.return_value = {"blockheight":5}
        manager.rpc.return_value = {"blockhash":"f"*64}
        idle = Mock(return_value=True)
        bridge.configure(manager, (123,456), idle)
        ids = ["a"*64,"b"*64]
        legs = [dict(output=k+":0",capacity=11000) for k in ids]
        job = dict(plan=dict(ids=ids,replacements=legs,wallet={"c"*64+":1":11000}))
        coin = '{"bestblock":"%s","confirmations":1,"value":0.00000011}' % ("f"*64)
        events.return_value = None
        self.assertFalse(manager.verify_timeout(job))
        run.assert_not_called()
        events.return_value = {"z":"timeout"}
        run.side_effect = [coin,coin,"null"]
        self.assertFalse(manager.verify_timeout(job))
        self.assertNotIn("abort_peers",job)
        run.side_effect = None
        run.return_value = coin
        idle.side_effect = [True,False]
        self.assertFalse(manager.verify_timeout(job))
        idle.side_effect = None
        self.assertTrue(manager.verify_timeout(job))
        self.assertEqual(job["abort_peers"],events.return_value)
