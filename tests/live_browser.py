"""Disposable installed service. Simulate disk headroom on small CI volumes only."""

import sys, shutil, time, subprocess, sqlite3
from pathlib import Path
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import access, test_install, test_live


def run():
    t = test_install.Install()
    t.setUp()
    try:
        t.cli()
        evidence = {
            "wait": dict(created=1, updated=1),
            "listforwards": dict(forwards=[test_live.part(1)]),
            "listpeerchannels": dict(channels=[test_live.ch(), test_live.ch(2)]),
        }
        pwd = "synthetic dashboard password"
        (t.base / "password").write_bytes(access.record(pwd, pwd))
        t.proc = subprocess.Popen(
            [
                sys.executable,
                "-IBS",
                "-c",
                "import sys;sys.path.insert(0,'.');import live,control;live.HEADROOM=1\ntry:control.main()\nexcept KeyboardInterrupt:pass",
                "serve",
                "--port",
                "0",
            ],
            env=t.env,
            cwd=t.base / "current",
            stdout=subprocess.PIPE,
        )
        t.addCleanup(t.stop)
        url = t.proc.stdout.readline().decode().split()[-1]
        with sync_playwright() as pw:
            for width in (1440, 360):
                b = pw.chromium.launch(executable_path=shutil.which("chromium"))
                p = b.new_page(viewport=dict(width=width, height=820))
                p.set_default_timeout(10000)
                errors = []
                p.on("pageerror", lambda e: errors.append(str(e)))
                p.add_init_script("localStorage.setItem('zeus.layout','advanced')")
                t.server.migration_evidence = {"wait": evidence["wait"]}
                p.goto(url)
                assert (
                    p.request.post(
                        url + "/api",
                        headers={"Origin": url},
                        data=dict(
                            action="live_observations",
                            operation="start",
                            node=test_install.PIN,
                            revision=0,
                            budget=1024,
                        ),
                    ).status
                    == 403
                )
                p.fill("#access", pwd)
                p.click("#auth button")
                p.locator("body").filter(has_text="Fixture").wait_for()
                p.evaluate("document.querySelector('#dataNav').click()")
                p.click("#obsTab")
                p.locator("#storageMeter").wait_for()
                assert p.locator("#liveBudget").is_visible()
                assert p.locator("#liveBudget").input_value() == ("1024" if width == 1440 else "2048")
                assert p.locator("#liveSave").is_visible() == (width == 360)
                assert p.locator("#storageSummary").filter(has_text="Free on disk").is_visible()
                assert p.eval_on_selector("#obsPanel","e=>e.scrollWidth<=e.clientWidth+1")
                for row in ("health", "live"):
                    p.click(f"#{row}Row > summary")
                t.server.migration_evidence = evidence
                p.locator("#healthStatus").filter(has_text="DISABLED").wait_for()
                if width == 1440:
                    p.locator("#liveAction").filter(has_text="Start").click()
                p.locator("#liveAction").filter(has_text="Pause").wait_for()
                if width == 1440:
                    p.fill("#liveBudget", "2048")
                    p.click("#liveSave")
                    p.locator("#storageNotice").filter(has_text="Limit saved").wait_for()
                    assert "2,048 MiB" in p.inner_text("#storageSummary")
                time.sleep(0.6)
                p.click("#liveRefresh")
                p.click("#liveParts button")
                p.locator("#liveDetail").filter(has_text="Part evidence").wait_for()
                assert "Earned msat" in p.inner_text("#liveParts")
                assert "No linked receipt samples" in p.inner_text("#liveDetail")
                text = p.evaluate("""() => {
                    const el=document.createElement('div');
                    el.innerHTML=attemptDetails({receipt:'2000000000',attempt:{
                      before:'1000000000',after:'3000000000',outgoing:{
                       before:{base:0,ppm:0,spendable:4000},after:{base:1,ppm:2,spendable:0}}}});
                    return el.textContent;
                }""")
                assert "Policy changed" in text and "0 msat + 0 ppm" in text and "4,000 → 0" in text
                p.click("#liveChannels summary >> nth=0")
                p.click("#storageBreakdown > summary")
                parts = p.locator("#storageRows summary").filter(has_text="Forwarding attempts")
                parts.click()
                assert "record" in p.inner_text("#storageRows .storageParts")
                p.click("#storageScan")
                parts.wait_for()
                assert "MiB" in p.inner_text("#storageAt") or "KiB" in p.inner_text("#storageAt")
                assert p.eval_on_selector(
                    "#obsPanel", "e=>e.scrollWidth<=e.clientWidth+1"
                )
                if width == 360:
                    p.click("#liveAction")
                    p.locator("#liveAction").filter(has_text="Resume").click()
                    p.locator("#liveAction").filter(has_text="Pause").wait_for()
                p.evaluate("renderStorage({bytes:891.375*1048576,budget:1024,free:4000*1048576})")
                text = p.inner_text("#storageSummary")
                assert "891.38 MiB" in text and "132.63 MiB" in text and "4,000 MiB" in text
                assert "85%" in p.inner_text("#storageWarning")
                assert p.eval_on_selector("#obsPanel","e=>e.scrollWidth<=e.clientWidth+1")
                p.evaluate("renderStorage({bytes:900*1048576,reusable:200*1048576,budget:1024,free:4000*1048576})")
                text = p.inner_text("#storageSummary")
                assert all(x in text for x in ("700 MiB", "200 MiB", "900 MiB", "324 MiB"))
                assert p.locator("#storageWarning").is_hidden()
                p.evaluate("renderStorage({bytes:20*1048576,budget:16,free:100*1048576})")
                assert "Over limit" in p.inner_text("#storageSummary")
                assert p.get_attribute("#storageMeter","aria-valuenow") == "100.0"
                assert "512 MiB" in p.inner_text("#storageWarning")
                p.evaluate("renderStorage({mode:'unavailable'})")
                assert p.locator("#storageMeter").is_hidden()
                assert p.locator("#storageControls").is_hidden()
                assert not errors, errors
                b.close()
                print(width, "passed", flush=True)
                if width == 1440:
                    with sqlite3.connect(t.base / "observations.sqlite") as db:

                        def cursor():
                            return db.execute(
                                "select ok from live_feeds where name='forwards'"
                            ).fetchone()[0]

                        first = cursor()
                        # Allow two scan intervals plus scheduling jitter on a loaded runner.
                        deadline = time.monotonic() + 12
                        while cursor() <= first and time.monotonic() < deadline:
                            time.sleep(0.1)
                        assert cursor() > first
                        print("browser closed, forwarding checks continued")
    finally:
        t.doCleanups()


if __name__ == "__main__":
    run()
