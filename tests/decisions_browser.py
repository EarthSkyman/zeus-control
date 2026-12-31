"""Authenticated local disposable profile. No node connection."""

import json
import os
import sys
import time
import shutil
import sqlite3
from pathlib import Path
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access, test_install, test_live, test_control
import test_market, refill, live_store


def example():
    # A separate in-memory profile, independent of the installed fixture.
    with sqlite3.connect(":memory:") as db:
        db.row_factory = sqlite3.Row
        live_store.migrate(db, "fixture", 1024, 1)
        import decision_store

        decision_store.migrate(db, "fixture")
        t = 1700000000 * live_store.NS
        test_market.seed(db, "fixture", t)
        r = refill.report(db, "fixture", t + 10 * live_store.NS)
        assert r["estimate"]["fee"] == 1000
        return live_store.transport(r)


def run():
    t = test_install.Install()
    t.setUp()
    try:
        t.start()
        pwd = "synthetic dashboard password"
        (t.base / "password").write_bytes(access.record(pwd, pwd))
        url = "http://" + t.host
        db = t.base / "observations.sqlite"
        evidence = dict(
            wait=dict(created=0, updated=0),
            listchannelmoves=dict(channelmoves=[]),
            listnetworkevents=dict(networkevents=[]),
            listpeers=dict(peers=[dict(id="03" + "a" * 64, connected=True)]),
            **{"askrene-listlayers": dict(layers=[])},
            listchainmoves=dict(chainmoves=[]),
            listpeerchannels=dict(channels=[]),
        )
        peer = "03" + "a" * 64
        policy = dict(
            htlc_minimum_msat=1,
            htlc_maximum_msat=100000000,
            cltv_expiry_delta=12,
            fee_base_msat=500,
            fee_proportional_millionths=10,
        )
        channel = dict(
            test_live.ch(),
            peer_id=peer,
            total_msat=100000000,
            to_us_msat=50000000,
            updates=dict(local=policy),
            fee_base_msat=500,
        )
        evidence.update(
            listpeerchannels=dict(channels=[channel]),
            listchannels=dict(
                channels=[
                    dict(
                        test_control.edge("02" + k * 64, peer, "1x1x" + str(i), 20),
                        base_fee_millisatoshi=200,
                    )
                    for i, k in enumerate("cde", 2)
                ]
            ),
        )
        t.server.commands = [dict(command="setchannel id feebase feeppm enforcedelay")]
        t.server.migration_evidence = evidence
        with sync_playwright() as pw:
            for width in (1440, 360):
                browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
                p = browser.new_page(viewport=dict(width=width, height=920))
                p.set_default_timeout(12000)
                errors = []
                p.on("pageerror", lambda e: errors.append(str(e)))
                dialogs = []

                def dismiss(d):
                    dialogs.append(d.message)
                    d.dismiss()

                p.on("dialog", dismiss)
                p.goto(url)
                assert (
                    p.request.post(
                        url + "/api",
                        headers={"Origin": url},
                        data=dict(action="decision_history", node=test_install.PIN, operation="status"),
                    ).status
                    == 403
                )
                p.fill("#access", pwd)
                p.click("#auth button")
                p.locator("body").filter(has_text="Fixture").wait_for()
                assert not p.locator('[data-tab="controller"], #controller, #optimizerSettings').count()
                p.click("#decisionLine button")
                assert not p.is_visible("#deleteForecastArchive")
                assert p.locator("#decisionRow").evaluate("e=>e.open")
                for row in ("live", "market"):
                    p.click(f"#{row}Row > summary")
                if width == 1440:
                    p.locator("#liveAction").filter(has_text="Start").click()
                    p.locator("#liveAction").filter(has_text="Pause").wait_for()
                    p.click("#decisionRefresh")
                    p.locator("#decisionConsent:enabled").wait_for()
                    p.click("#marketRefresh")
                    p.locator("#marketConsent:enabled").wait_for()
                    for prefix in ("decision", "market"):
                        p.click("#" + prefix + "Consent")
                        assert len(dialogs) > 0
                        dialogs.clear()
                        assert p.locator("#" + prefix + "Status").inner_text().startswith("Off")
                    p.evaluate("window.originalConfirm=window.confirm;window.confirm=()=>false")
                    for prefix in ("decision", "market"):
                        p.click("#" + prefix + "Consent")
                        assert not p.evaluate(
                            "prefix=>call(prefix+'_history',{node:data.node,operation:'status'}).then(x=>(x.market||x.decisions).enabled)",
                            prefix,
                        )
                    p.evaluate("window.confirm=window.originalConfirm")
                    p.remove_listener("dialog", dismiss)
                    p.on("dialog", lambda d: d.accept())
                    p.click("#decisionConsent")
                    p.click("#marketConsent")
                    p.locator("#marketConsent").filter(has_text="Stop market collection").wait_for()
                    time.sleep(4)
                p.click("#marketRefresh")
                p.locator("#marketEvidence summary").filter(has_text="graph · current").first.wait_for()
                assert p.eval_on_selector("#marketPanel", "e=>e.scrollWidth<=e.clientWidth+1")
                if os.environ.get("OBS_SHOTS"):
                    p.locator("#marketPanel").screenshot(
                        path=str(Path(os.environ["OBS_SHOTS"]) / f"obs06-{width}.png")
                    )
                p.locator("#decisionConsent").filter(has_text="Stop collection").wait_for()
                response = p.evaluate("()=>call('fee_preview',{node:data.node})")
                assert response["quotes"][0]["nextBase"] == 200, response.get("quotes")
                p.evaluate("()=>call('advanced_fee_preview',{node:data.node})")
                time.sleep(0.8)
                with sqlite3.connect(db) as reader:
                    assert reader.execute("""select count(*) from decisions where
                        json_extract(body,'$.mode') in ('fee_preview','advanced_fee_preview')""").fetchone()[0] == 0
                p.evaluate("profile=>call('fee_save',{...profile,node:data.node})", response["profile"])
                time.sleep(0.8)
                p.click("#decisionRefresh")
                p.locator("#decisionRows article").first.wait_for()
                p.locator("#decisionRows summary").first.click()
                p.click("#decisionRefresh")
                p.locator("#decisionRows article").filter(has_text="committed").first.wait_for()
                assert p.eval_on_selector("#decisions", "e=>e.scrollWidth<=e.clientWidth+1")
                if os.environ.get("OBS_SHOTS"):
                    p.locator("#decisions").screenshot(
                        path=str(Path(os.environ["OBS_SHOTS"]) / f"obs06-decisions-{width}.png")
                    )
                p.click("#replayRow > summary")
                if os.environ.get("OBS_SHOTS"):
                    # Render a deterministic supported interval separately from the real API check.
                    p.evaluate(
                        """async r=>{
                      const original=call;
                      try {
                        call=async (...args)=>{const a=await original(...args);if(a.market)a.market.refill=r;return a};
                        await marketLoad()
                      } finally {call=original}
                    }""",
                        example(),
                    )
                    assert "first observed dependency" in p.locator("#waitingResult").inner_text()
                    p.locator("#replayRow").screenshot(
                        path=str(Path(os.environ["OBS_SHOTS"]) / f"obs06-replay-{width}.png")
                    )
                p.click("#liquidityRow > summary")
                p.locator("#avSummary").filter(has_text="strict").wait_for()
                p.click("#avRow > summary")
                p.click("#orderRow > summary")
                p.select_option("#econMode", "band")
                p.fill("#econLow", "10000000")
                p.fill("#econHigh", "150000000")
                p.click("#avRun")
                p.locator("#econWaiting").wait_for(timeout=7000)
                assert "attempts from" in p.locator("#econWaiting").inner_text()
                p.locator("#avResult .avStory").wait_for(timeout=7000)
                assert p.eval_on_selector("#availability", "e=>e.scrollWidth<=e.clientWidth+1")
                assert p.locator("[data-availability]").count() == 3
                with p.expect_download() as downloaded:
                    p.click("#avExport")
                aggregate = json.loads(downloaded.value.path().read_text())
                assert "elapsed" in aggregate and "selection" not in aggregate
                if os.environ.get("OBS_SHOTS"):
                    import test_availability

                    fixture = test_availability.Hour()
                    fixture.setUp()
                    try:
                        fixture.setup_hour()
                        fixture.projected()
                        result = fixture.ask()
                        awaitable = """async r=>{
                            const saved=call;
                            try {
                                call=async()=>({analysis:r});
                                avRequest={...r.selection,node:data.node,operation:'page',start:String(r.selection.start),end:String(r.selection.end),known:String(r.known),amount:String(r.selection.amount)};
                                $('avAmount').value=String(r.selection.amount);
                                $('econMode').value=r.selection.low?'band':'exact';econMode();
                                $('avPeriod').value='';$('avDates').hidden=false;
                                $('avFrom').value=avISO(Number(r.selection.start)/1e6);
                                $('avTo').value=avISO(Number(r.selection.end)/1e6);
                                await avLoad(0,true)
                            }finally{call=saved}
                        }"""
                        p.evaluate(awaitable, result)
                        story = p.locator("#avResult .avStory").inner_text()
                        assert "Room restored between" in story and "Full feasibility unproven" in story
                        assert (
                            "1 channel reverse settlement" in story
                            and "2 channel reverse settlements" in story
                        )
                        assert p.eval_on_selector("#availability", "e=>e.scrollWidth<=e.clientWidth+1")
                        p.locator("#availability").screenshot(
                            style=".advanced header{position:static!important}",
                            path=str(Path(os.environ["OBS_SHOTS"]) / f"availability-{width}.png"),
                        )
                    finally:
                        fixture.doCleanups()
                    import test_econ

                    econ = test_econ.Comparison()
                    econ.setUp()
                    try:
                        p.evaluate(awaitable, econ.demo())
                        card = p.locator("#econWaiting")
                        assert "1/3 to 2/3" in card.inner_text()
                        assert "reverse flow observed" in card.inner_text()
                        assert card.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                        card.screenshot(
                            style=".advanced header{position:static!important}",
                            path=str(Path(os.environ["OBS_SHOTS"]) / f"waiting-{width}.png"),
                        )
                    finally:
                        econ.doCleanups()
                    tied = test_econ.Comparison()
                    tied.setUp()
                    try:
                        tied.setup_case([(265, 266, 1, 2, x, "failed") for x in (100000000, 140000000)])
                        p.evaluate(awaitable, tied.ask())
                        assert "2 tied parts" in card.inner_text()
                        assert "2 simultaneous receipts" in card.inner_text()
                        assert "unresolved" in card.inner_text()
                        assert card.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                        card.screenshot(path=str(Path(os.environ["OBS_SHOTS"]) / f"ties-{width}.png"))
                    finally:
                        tied.doCleanups()
                    import test_econ12

                    incomplete = test_econ12.Incomplete()
                    incomplete.setUp()
                    try:
                        incomplete.paid()
                        incomplete.hide("anonymous")
                        p.evaluate(awaitable, incomplete.ask())
                        text = card.inner_text()
                        assert "Possible overlap" in text and "net withheld" in text
                        assert "unknown start" in text and "7,000 msat" in text
                        assert "14,000 msat" not in text and "unresolved" in text
                        assert card.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                        card.screenshot(
                            style=".advanced header{position:static!important}",
                            path=str(Path(os.environ["OBS_SHOTS"]) / f"overlap-{width}.png"),
                        )
                    finally:
                        incomplete.doCleanups()
                    unknown = test_econ.Comparison()
                    unknown.setUp()
                    try:
                        unknown.setup_case([(265, 266, 1, 2, None, "local_failed")])
                        unknown.r.pop("low")
                        unknown.r.pop("high")
                        for band in ({}, dict(low="50000000", high="150000000")):
                            p.evaluate(awaitable, unknown.ask(**band))
                            text = card.inner_text()
                            assert ("attempts from" if band else "attempts at") in text
                            assert "Receipt with unknown amount" in text
                            assert "room returned" in text and "unresolved" in text
                            assert "0/1 to 1/1" in text
                            assert card.evaluate("e=>e.scrollWidth<=e.clientWidth+1")
                        card.screenshot(
                            style=".advanced header{position:static!important}",
                            path=str(Path(os.environ["OBS_SHOTS"]) / f"unknown-{width}.png"),
                        )
                    finally:
                        unknown.doCleanups()
                assert not errors, errors
                browser.close()
                print(width, "passed", flush=True)
                if width == 1440:
                    with sqlite3.connect(db) as d:
                        first = d.execute(
                            "select checked from decision_feeds where name='payments'"
                        ).fetchone()[0]
                        evidence["listsendpays"] = dict(
                            payments=[
                                dict(
                                    created_index=1,
                                    updated_index=1,
                                    created_at=int(time.time()) + 1,
                                    status="complete",
                                    payment_hash="f" * 64,
                                    amount_msat=1000,
                                    amount_sent_msat=1007,
                                )
                            ]
                        )
                        time.sleep(6)
                        assert (
                            d.execute(
                                "select checked from decision_feeds where name='payments'"
                            ).fetchone()[0]
                            > first
                        )
                        assert (
                            d.execute(
                                "select count(*) from own_activity where src='payments'"
                            ).fetchone()[0]
                            == 1
                        )
                    print("browser closed · schedules off · payment observed", flush=True)
        assert not set(t.server.calls) & test_install.bridge.WRITES
    finally:
        t.doCleanups()


if __name__ == "__main__":
    run()
