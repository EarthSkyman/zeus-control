"""Funding diagnostics are untrusted text, never a new funding instruction."""

import unittest

from native import rejection


class RejectionTests(unittest.TestCase):
    def test_capacity_is_distinct_from_requested_funding(self):
        message = (
            "channel capacity with funding 500000sat, reserves 5000sat/5000sat, "
            "channel capacity is 487935sat, which is below 999999sat"
        )
        self.assertEqual(
            rejection(dict(message=message)), dict(reason=message, minimum_sat=999999, usable=True)
        )

    def test_explicit_minimum(self):
        for message in (
            "minimum channel size: 1,000,000 sats",
            "min chan size of 1000000 sat",
            "funding amount must be at least 1000000 satoshis",
            "channel too small, minimum 1000000sat",
        ):
            with self.subTest(message=message):
                self.assertEqual(
                    rejection(dict(message=message)), dict(reason=message, minimum_sat=1000000, usable=False)
                )

    def test_structured(self):
        err = dict(
            message="opening failed",
            data=dict(error=dict(message="insufficient size"), min_channel_size_sat="500000sat"),
        )
        self.assertEqual(rejection(err), dict(reason="insufficient size", minimum_sat=500000, usable=False))

    def test_no_guessing(self):
        for msg in (
            "channel too small: 110000sat",
            "channel size above 200000sat",
            "minimum channel size 1000msat",
            "feerate below minimum 90sat/kw",
            "HTLC below minimum 20sat",
            "dust below minimum 100sat",
            "minimum channel size 1.5sat",
            "minimum channel size 100000",
            "channel size unknown",
        ):
            self.assertEqual(rejection(dict(message=msg)), dict(reason=msg))

    def test_untrusted(self):
        for msg in ("token=abc", "psbt abc", "password hunter", "file /tmp/keys", "https://example.org", {}):
            self.assertEqual(rejection(dict(message=msg)), {})
        d = rejection(dict(message="refused\u202e\n" + "e" * 9000))
        self.assertEqual(d["reason"], "refused [redacted]…")
