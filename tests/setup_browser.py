"""Authenticated loopback setup UI with a disposable CLN fixture."""

import os
from pathlib import Path
import subprocess
import sys
import shutil
import socket
import json
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_install import Install, ROOT

fixture = Install()
fixture.setUp()
proc = subprocess.Popen(
    [sys.executable, "-IBS", str(ROOT / "wizard.py"), "--no-browser", "--port", "0"],
    stdout=subprocess.PIPE,
    text=True,
    env=fixture.env,
)
try:
    url = proc.stdout.readline().strip()
    with sync_playwright() as pw:
        browser = pw.chromium.launch(executable_path=shutil.which("chromium"))
        page = browser.new_page(viewport={"width": 1220, "height": 800})
        errors = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.set_default_timeout(18000)
        page.goto(url)
        page.get_by_text("1 local node paths", exact=False).wait_for()
        assert "#" not in page.url
        page.locator("#instance").click()
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            page.fill("#dashboardPort", str(port))
            page.click("#portForm button")
            page.get_by_text("Dashboard port "+str(port)+" unavailable", exact=False).wait_for()
        page.click("#portForm button")
        page.get_by_text("Dashboard port saved", exact=False).wait_for()
        saved = Path(fixture.env["HOME"]) / ".local/share/zeus-system/ports.json"
        assert json.loads(saved.read_text()) == dict(dashboard=port, setup=8791)
        page.locator("#instance").click()
        page.click('nav [data-page="remote"]')
        page.locator("#sshCommand").filter(has_text="ssh -t").wait_for()
        assert f":{port}:127.0.0.1:{port}" in page.inner_text("#sshCommand")
        assert "zeus-setup --no-browser --keep-tunnel" in page.inner_text("#sshCommand")
        with subprocess.Popen([sys.executable, "-IBS", str(ROOT / "wizard.py"),
                               "--no-browser", "--keep-tunnel"], env=fixture.env,
                              stdout=subprocess.PIPE, text=True) as tunnel:
            try:
                assert tunnel.stdout.readline().strip() == url
                try:
                    tunnel.wait(timeout=.3)
                    raise AssertionError("Forwarding closed while Setup was running")
                except subprocess.TimeoutExpired:
                    pass
            finally:
                tunnel.terminate()
        page.fill("#sshHost", "server; echo test")
        assert page.is_hidden("#copySsh")
        page.fill("#sshHost", "node.example")
        page.fill("#sshUser", "operator")
        page.fill("#sshPort", "2022")
        page.select_option("#sshScope", "dashboard")
        command = page.inner_text("#sshCommand")
        assert "-N" in command and "-p 2022" in command and "operator@node.example" in command
        assert "zeus-setup" not in command
        page.set_viewport_size(dict(width=360, height=800))
        remote_calls = []
        def devices(route):
            r = route.request.post_data_json
            if r["action"] == "remote_save":
                remote_calls.append(r)
            selected = bool(remote_calls and remote_calls[-1]["devices"])
            route.fulfill(json=dict(enabled=selected, active=selected, ready=True, count=int(selected),
                revision=str(len(remote_calls)), host="100.72.0.2", identity="server",
                password=True, dashboard=port, setup=8791, node="fixture",
                peers=[dict(id="phone", user=8, ip="100.72.0.3", name="Phone", online=True, selected=selected)],
                url="http://100.72.0.2:"+str(port)+"/"))
        page.route("**/api", devices)
        page.click("#tailRefresh")
        page.check("#tailDevices input")
        page.once("dialog", lambda d: d.dismiss())
        page.click("#tailSave")
        assert not remote_calls
        page.once("dialog", lambda d: d.accept())
        page.click("#tailSave")
        page.wait_for_selector("#tailLink")
        assert remote_calls[0]["devices"] == [["100.72.0.3", "phone", 8]]
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.once("dialog", lambda d: d.accept())
        page.click("#tailOff")
        page.wait_for_selector("#tailLink", state="hidden")
        assert remote_calls[-1]["devices"] == []
        page.click('nav [data-page="home"]')
        page.set_viewport_size(dict(width=1220, height=800))
        page.unroute("**/api")
        assert page.request.post(page.url + "api", data={"action": "status"}).status == 403
        page.locator("#choices [data-page=connect]").click()
        page.locator("#checkForm button").click()
        page.locator("#skip").wait_for()
        assert "Synchronized" in page.locator("#details").inner_text()
        assert "newaddr" not in fixture.server.calls
        settings = page.locator('[name="settings"]')
        assert not settings.is_checked()
        page.evaluate("navigate('finish')")
        assert settings.is_visible()
        for backend, managed, checked, visible in [
            ("cln", True, True, True), ("cln", False, False, True), ("lnd", True, False, False)
        ]:
            page.route("**/api", lambda route: route.fulfill(json=dict(
                backend=backend, managedCLN=managed, node="fixture", addresses=[], synced=True)))
            page.evaluate("request('probe',{socket:'/fixture'})")
            assert settings.is_checked() == checked and settings.is_visible() == visible
            page.unroute("**/api")
        page.evaluate("navigate('connect')")
        page.locator("#identity [data-page=backup]").click()
        assert page.locator("#backupForm").is_visible()
        page.evaluate("navigate('home');draw({...state,installed:'1.1.0',offerSettings:true,pin:'fixture'})")
        page.once("dialog", lambda d: d.accept())
        enable = []
        def enable_settings(route):
            enable.append(route.request.post_data_json)
            route.fulfill(json=page.evaluate("({...state,offerSettings:false})"))
        page.route("**/api", enable_settings)
        page.click("#enableSettings")
        page.get_by_text("CLN settings enabled.", exact=False).wait_for()
        assert enable == [dict(action="enable_settings", node="fixture", confirm=True)]
        assert not page.is_visible("#enableSettings")
        page.unroute("**/api")
        page.locator("nav [data-page=updates]").click()
        assert "disabled" in page.locator("#trust").inner_text()
        page.locator("nav [data-page=recover]").click()
        page.set_viewport_size(dict(width=360, height=780))
        assert page.evaluate("document.documentElement.scrollWidth<=360")
        page.locator("nav [data-page=updates]").click()
        page.evaluate("draw({...state,installed:'0.6.0-beta'})")
        calls = []
        def review(route):
            data = route.request.post_data_json
            calls.append(data)
            if data["action"]=="update":
                route.fulfill(json={"error":"Fixture stopped before install"})
                return
            route.fulfill(json=dict(node="fixture",target="0.6.2-beta",digest="a"*64,blocks=[],
                                    warnings=["peer <script>"], offline=["offline"],schedules=["Advanced"] if len(calls)==1 else []))
        page.route("**/api",review)
        page.click("#apply")
        page.get_by_role("button", name="Pause active schedules to install").wait_for()
        assert not page.is_visible("#installUpdate")
        page.once("dialog",lambda dialog:dialog.dismiss())
        page.click("#pause")
        assert len(calls)==1
        page.once("dialog",lambda dialog:dialog.accept())
        page.click("#pause")
        page.wait_for_selector("#riskLabel")
        assert [r["action"] for r in calls]==["review","pause"]
        assert page.inner_text("#installUpdate")=="Install anyway"
        assert page.is_disabled("#installUpdate")
        assert "peer <script>" in page.inner_text("#findings")
        page.check("#acceptRisk")
        assert page.is_enabled("#installUpdate")
        page.click("#cancelReview")
        assert not page.is_visible("#reviewPanel")
        page.click("#apply")
        page.wait_for_selector("#riskLabel")
        assert not page.is_checked("#acceptRisk")
        assert [r["action"] for r in calls]==["review","pause","review"]
        page.check("#acceptRisk")
        page.once("dialog",lambda dialog:dialog.accept())
        page.click("#installUpdate")
        page.get_by_text("Fixture stopped before install",exact=True).wait_for()
        assert calls[-1]["action"]=="update" and calls[-1]["acceptRisk"] is True
        page.unroute("**/api")
        page.route("**/api",lambda route:route.abort())
        page.evaluate("state.expires=1")
        page.click("[data-action=latest]")
        page.get_by_text("Setup session expired",exact=False).wait_for()
        assert not errors, errors
        browser.close()
        print("Setup browser passed")
finally:
    proc.terminate()
    proc.wait(timeout=5)
    fixture.doCleanups()
