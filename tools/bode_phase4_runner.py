"""Real-Chrome validation runner for Phase 4 persistence, policy and exports.

Starts an isolated SQLite test server on a free loopback port, drives the real
ScopeSense UI through Chrome DevTools Protocol, and checks save/reload, server
restart persistence, user isolation, assignment section switch, Exam
submission/release, export contents, two-tab revision conflict and network
failure recovery.  Results are written to tmp/RESULT_PHASE4 data / JSON.
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import requests
from websockets.sync.client import connect

ROOT = Path(__file__).resolve().parents[1]
CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"
HELPER = ROOT / "tools" / "bode_phase4_ui_test.js"
NET = (ROOT / "examples" / "RC.net").read_text(encoding="utf-8")
SERVER_LOG = ROOT / "tmp" / "phase4-browser-server.log"


def free_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def wait_http(url, timeout=30):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            if requests.get(url, timeout=2).status_code == 200:
                return True
        except requests.RequestException:
            pass
        time.sleep(0.25)
    raise TimeoutError(url)


class CDP:
    def __init__(self, url):
        self.ws = connect(url, max_size=None, legacy=True)
        self.next_id = 0
        self.events = []

    def send(self, method, params=None):
        self.next_id += 1
        target = self.next_id
        self.ws.send(json.dumps({"id": target, "method": method, "params": params or {}}))
        while True:
            message = json.loads(self.ws.recv())
            if message.get("id") == target:
                if "error" in message:
                    raise RuntimeError(f"{method}: {message['error']}")
                return message.get("result", {})
            self.events.append(message)

    def diagnostics(self):
        try:
            return self.evaluate(
                "JSON.stringify({href: location.href, ready: document.readyState, "
                "account: sessionStorage.getItem('account'), "
                "hasUser: typeof user !== 'undefined' ? Boolean(user) : null, "
                "hasSignin: !!document.getElementById('signin'), "
                "cards: document.querySelectorAll('.experiment').length, "
                "text: (document.body?.innerText || '').slice(0, 400)})"
            )
        except Exception as exc:  # noqa: BLE001
            return f"diagnostics failed: {exc}"

    def recent_events(self):
        out = []
        for event in self.events[-30:]:
            method = event.get("method")
            if method == "Runtime.exceptionThrown":
                details = event["params"].get("exceptionDetails", {})
                out.append(details.get("exception", {}).get("description") or details.get("text"))
            elif method == "Log.entryAdded":
                entry = event["params"].get("entry", {})
                if entry.get("level") == "error":
                    out.append(entry.get("text"))
        return out

    def evaluate(self, expression, await_promise=True):
        result = self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "awaitPromise": await_promise,
                "returnByValue": True,
                "userGesture": True,
            },
        )
        if "exceptionDetails" in result:
            details = result["exceptionDetails"]
            raise RuntimeError(
                details.get("exception", {}).get("description")
                or json.dumps(details)[:1500]
            )
        return result.get("result", {}).get("value")

    def wait_for(self, expression, label, timeout=45):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            try:
                value = self.evaluate(expression)
                if value:
                    return value
            except Exception as exc:  # noqa: BLE001 - poll during page transitions
                last = exc
            time.sleep(0.15)
        raise TimeoutError(
            f"{label}: {last}; state={self.diagnostics()}; events={self.recent_events()[-6:]}"
        )

    def page_enable(self):
        self.send("Page.enable")
        self.send("Runtime.enable")
        self.send("Log.enable")

    def viewport(self, width=1365, height=950, mobile=False):
        self.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": width, "height": height, "deviceScaleFactor": 1, "mobile": mobile},
        )

    def screenshot(self, path):
        # Headless Chrome only produces frames for the foreground tab.
        self.send("Page.bringToFront")
        data = self.send("Page.captureScreenshot", {"format": "png"})["data"]
        Path(path).write_bytes(base64.b64decode(data))

    def navigate(self, url):
        self.send("Page.navigate", {"url": url})
        self.wait_for(
            "document.readyState === 'complete' && (!!document.getElementById('signin') || document.querySelectorAll('.experiment').length > 0)",
            "page load",
        )
        self.inject_helper()

    def reload(self):
        self.send("Page.reload", {"ignoreCache": True})
        time.sleep(0.25)
        self.wait_for(
            "document.readyState === 'complete' && (!!document.getElementById('signin') || document.querySelectorAll('.experiment').length > 0)",
            "page reload",
        )
        self.inject_helper()

    def inject_helper(self):
        self.evaluate(
            "(() => { if (window.__phase4) return true;"
            + HELPER.read_text(encoding="utf-8")
            + "; return Boolean(window.__phase4); })()"
        )

    def call(self, method, *args):
        payload = ", ".join(json.dumps(arg) for arg in args)
        return self.evaluate(f"window.__phase4.{method}({payload})")


class Server:
    def __init__(self, port):
        self.port = port
        self.proc = None

    def start(self):
        env = os.environ.copy()
        # Keep the signing key stable across the intentional restart below so
        # the browser session survives; this key is only for the isolated test DB.
        env.setdefault("DJANGO_SECRET_KEY", "phase4-isolated-test-signing-key-not-production")
        log = open(SERVER_LOG, "ab")
        self.proc = subprocess.Popen(
            [sys.executable, "manage.py", "runserver", f"127.0.0.1:{self.port}", "--noreload"],
            cwd=str(ROOT),
            env=env,
            stdout=log,
            stderr=log,
        )
        wait_http(f"http://127.0.0.1:{self.port}/")

    def stop(self):
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=6)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        self.proc = None
        deadline = time.time() + 10
        while time.time() < deadline:
            try:
                requests.get(f"http://127.0.0.1:{self.port}/", timeout=0.7)
                time.sleep(0.2)
            except requests.RequestException:
                return
        raise RuntimeError("Test server did not stop")


def api_token(base, username, password="Scope471!"):
    response = requests.post(
        f"{base}/api/login/", json={"username": username, "password": password}, timeout=10
    )
    response.raise_for_status()
    return response.json()["token"]


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def setup_data(base):
    teacher = api_token(base, "instructor")
    stamp = str(int(time.time() * 1000))[-7:]

    def create_lab(title, mode="practice", policy=None):
        response = requests.post(
            f"{base}/api/studio/save/",
            headers=auth(teacher),
            json={
                "title": title,
                "summary": "Phase 4 validation RC low-pass filter.",
                "netlist": NET,
                "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                "readings": [{"metric": "vpp", "label": "Output swing", "tolerance": 5}],
                "questions": [],
                "mode": mode,
                "policy": policy
                if policy is not None
                else ({"hide_expected": True, "allow_photo_metrics": False, "allow_exploration": False} if mode == "exam" else {}),
                "published": True,
                "confirmed": True,
            },
            timeout=30,
        )
        response.raise_for_status()
        return response.json()["id"]

    practice_title = f"Phase4 Practice {stamp}"
    practice_id = create_lab(practice_title, "practice")
    exam_title = f"Phase4 Exam {stamp}"
    exam_id = create_lab(
        exam_title,
        "exam",
        {
            "hide_expected": True,
            "allow_photo_metrics": False,
            "allow_exploration": False,
            "ai_mode": "hints_only",
        },
    )
    assignment = requests.post(
        f"{base}/api/assignments/create/",
        headers=auth(teacher),
        json={
            "title": f"Phase4 Assignment {stamp}",
            "mode": "practice",
            "policy": {},
            "sections": [
                {
                    "title": "Section A",
                    "netlist": NET,
                    "config": {"source": "V1", "output": "out", "frequency": 1000, "amplitude": 1},
                    "readings": [{"metric": "vpp", "label": "Output", "tolerance": 5}],
                },
                {
                    "title": "Section B",
                    "netlist": NET,
                    "config": {"source": "V1", "output": "out", "frequency": 2000, "amplitude": 1},
                    "readings": [{"metric": "gain", "label": "Gain", "tolerance": 5}],
                },
            ],
        },
        timeout=30,
    )
    assignment.raise_for_status()
    aid = assignment.json()["id"]
    for section in assignment.json()["sections"]:
        approve = requests.post(
            f"{base}/api/assignments/{aid}/section-approve/",
            headers=auth(teacher),
            json={"section_id": section["id"], "approved": True},
            timeout=15,
        )
        approve.raise_for_status()
    publish = requests.post(
        f"{base}/api/assignments/{aid}/publish/", headers=auth(teacher), json={}, timeout=15
    )
    publish.raise_for_status()
    return {
        "teacher": teacher,
        "practice_id": practice_id,
        "practice_title": practice_title,
        "exam_id": exam_id,
        "exam_title": exam_title,
        "assignment_id": aid,
    }


def run(profile):
    (ROOT / "tmp" / "bode-shots").mkdir(parents=True, exist_ok=True)
    checks = []
    results = {}

    def check(condition, message):
        if not condition:
            raise AssertionError(message)
        checks.append(message)

    # Ensure isolated database schema and second user exist.
    subprocess.run(
        [sys.executable, "manage.py", "migrate", "--noinput"],
        cwd=str(ROOT),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [sys.executable, "manage.py", "demo"],
        cwd=str(ROOT),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            sys.executable,
            "manage.py",
            "shell",
            "-c",
            "from django.contrib.auth.models import User; "
            "u,_=User.objects.get_or_create(username='student2'); "
            "u.set_password('Scope471!'); u.save(); "
            "from lab.models import BodeStudioSession; "
            "BodeStudioSession.objects.all().delete()",
        ],
        cwd=str(ROOT),
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    port = free_port()
    base = f"http://127.0.0.1:{port}"
    server = Server(port)
    server.start()
    chrome_port = free_port()
    chrome = subprocess.Popen(
        [
            CHROME,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-default-browser-check",
            f"--remote-debugging-port={chrome_port}",
            "--remote-debugging-address=127.0.0.1",
            f"--user-data-dir={profile}",
            "--window-size=1365,950",
            "about:blank",
        ],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        data = setup_data(base)
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                requests.get(f"http://127.0.0.1:{chrome_port}/json/version", timeout=2)
                break
            except requests.RequestException:
                time.sleep(0.2)
        tabs = requests.get(f"http://127.0.0.1:{chrome_port}/json", timeout=3).json()
        tab = next(item for item in tabs if item.get("type") == "page")
        cdp = CDP(tab["webSocketDebuggerUrl"])
        cdp.page_enable()
        cdp.viewport()
        cdp.navigate(base + "/")
        cdp.call("login", "student", "Scope471!")
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        initial = cdp.call("snapshot")
        check(initial["points"] == 0 and initial["notes"] == "", "Practice session starts empty in isolated lab")

        analysis = cdp.call("uploadDemoCsvs")
        check(analysis["points"] == 7, "Seven synthetic two-channel CSVs analyzed through real upload")
        check(analysis["circuit_type"] == "lowpass", "Auto circuit detection identifies low-pass")
        check(abs(analysis["cutoff"] - 1591.55) < 220, "Experimental cutoff estimated from uploaded CSVs")
        check(analysis["theory"] and analysis["comparison"] in ("pass", "fail"), "Practice theory comparison calculated")
        cdp.call("addManualPoint", 800, -0.1, -26, 0.95)
        engineering = cdp.call("verifyEngineeringDashboard")
        check(engineering["suggestions"] >= 1, "Engineering dashboard and next-measurement suggestions displayed")
        check(cdp.call("setNotes", "Phase 4 persisted RC notes.") == "Phase 4 persisted RC notes.", "Notes entered in UI")
        saved = cdp.call("waitSaved")
        check(saved["revision"] >= 1 and saved["notes"] == "Phase 4 persisted RC notes.", "Autosave persisted session with revision")
        check(saved["points"] == 8 and saved["inputChannel"] == "Input" and saved["outputChannel"] == "Output", "Points and channel selection autosaved")
        check(len(saved["sourceFiles"]) == 7 and saved["channelMetadata"] == 2, "Source provenance metadata saved without raw CSV")
        exports = cdp.call("reportExports")
        check(exports["notesIncluded"] and exports["rawCsvStored"] is False, "Exported report includes notes and provenance")
        check(exports["theoryHidden"] is False and exports["measurementRows"] == 8, "Practice report includes theory and all measurements")
        check(all(name.endswith((".csv", ".json", ".pdf")) for name in exports["downloaded"]), "CSV, JSON and PDF report downloads generated")
        check(exports["htmlSize"] > 1000 and exports["pdfSize"] > 1000, "Printable HTML and PDF report content generated")
        results["practice_save_export"] = {"saved": saved, "exports": exports, "analysis": analysis}
        cdp.screenshot(ROOT / "tmp" / "bode-shots" / "phase4-practice-dashboard.png")

        # Persist real report exports from the isolated server for evidence.
        report_dir = ROOT / "tmp" / "bode-reports"
        report_dir.mkdir(parents=True, exist_ok=True)
        student_token = api_token(base, "student")
        report_sizes = {}
        for fmt in ("csv", "json", "pdf", "html"):
            report_response = requests.post(
                f"{base}/api/labs/{data['practice_id']}/bode-report/",
                headers=auth(student_token),
                json={"format": fmt},
                timeout=30,
            )
            report_response.raise_for_status()
            (report_dir / f"phase4-practice-report.{fmt}").write_bytes(report_response.content)
            report_sizes[fmt] = len(report_response.content)
        check(
            all(size > 500 for size in report_sizes.values()),
            "CSV/JSON/PDF/HTML report files saved to tmp/bode-reports",
        )
        results["report_files"] = report_sizes

        # Save + page reload persistence.
        cdp.reload()
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        cdp.evaluate("window.__phase4.waitStudioReady()")
        cdp.wait_for("Boolean(bsState.experimental) && !bsState.analyzing", "restored analysis")
        restored = cdp.call("snapshot")
        check(restored["revision"] == saved["revision"] and restored["points"] == 8, "Page reload restores saved points and revision")
        check(restored["notes"] == saved["notes"] and restored["sourceFiles"] == saved["sourceFiles"], "Page reload restores notes and provenance")
        check(restored["theory"] and restored["comparison"] is not None, "Page reload restores permitted theory comparison")
        results["reload"] = restored

        # Server restart persistence.
        server.stop()
        server.start()
        cdp.reload()
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        cdp.evaluate("window.__phase4.waitStudioReady()")
        cdp.wait_for("Boolean(bsState.experimental) && !bsState.analyzing", "analysis after server restart")
        restarted = cdp.call("snapshot")
        check(restarted["revision"] == saved["revision"] and restarted["points"] == 8, "Server restart preserves persistent session")
        check(restarted["notes"] == saved["notes"], "Server restart restores student notes")
        results["server_restart"] = restarted

        # Network failure recovery across reload.
        failed = cdp.call("createDirtyDraftDuringNetworkFailure", "Note preserved across failed save")
        check(failed["status"] == "error" and failed["draftDirty"] and failed["draftNotes"] == "Note preserved across failed save", "Failed network save keeps local draft")
        cdp.reload()
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        cdp.evaluate("window.__phase4.waitStudioReady()")
        cdp.wait_for("bsState.notes === 'Note preserved across failed save'", "recovered dirty draft on reload")
        recovered = cdp.call("snapshot")
        check(recovered["notes"] == "Note preserved across failed save" and recovered["points"] == 8, "Reload recovers unsaved measurements/notes after failed save")
        saved_recovered = cdp.call("saveNow")
        check(saved_recovered["saveStatus"] == "saved" and saved_recovered["revision"] > saved["revision"], "Retry save after network recovery persists local draft")
        check(saved_recovered["notes"] == "Note preserved across failed save", "Recovered note persisted to server")
        saved = saved_recovered
        results["network_recovery"] = {"failed": failed, "recovered": recovered, "saved": saved_recovered}

        # Another user isolation.
        cdp.call("login", "student2", "Scope471!")
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        other = cdp.call("snapshot")
        check(other["points"] == 0 and other["notes"] == "" and other["revision"] == 0, "Second user sees a fresh isolated session")
        cdp.call("setNotes", "Student 2 private note")
        other_saved = cdp.call("saveNow")
        check(other_saved["revision"] == 1 and other_saved["notes"] == "Student 2 private note", "Second user saves own revision independently")
        cdp.call("login", "student", "Scope471!")
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        original_again = cdp.call("snapshot")
        check(original_again["notes"] == "Note preserved across failed save" and original_again["points"] == 8, "Original user session isolated from second user")
        results["user_isolation"] = {"other": other_saved, "original": original_again}

        # Assignment section isolation in the real UI.
        assignment = cdp.call("openAssignmentById", data["assignment_id"])
        section_a_id = assignment["activeSectionId"]
        cdp.call("openAssignmentCircuitBode")
        section_a = cdp.call("snapshot")
        check(section_a["points"] == 0 and section_a["notes"] == "", "Assignment section A starts with isolated Bode session")
        cdp.call("addManualPoint", 1000, -3.0, -45.0, 0.95)
        cdp.call("setNotes", "Section A persisted note")
        section_a_saved = cdp.call("saveNow")
        check(section_a_saved["revision"] == 1 and section_a_saved["notes"] == "Section A persisted note", "Section A Bode session saved")
        student_token = api_token(base, "student")
        detail = requests.get(
            f"{base}/api/assignments/{data['assignment_id']}/",
            headers=auth(student_token),
            timeout=10,
        ).json()
        section_b_id = detail["sections"][1]["id"]
        cdp.call("switchAssignmentSection", section_b_id)
        cdp.call("openAssignmentCircuitBode")
        section_b = cdp.call("snapshot")
        check(section_b["points"] == 0 and section_b["notes"] == "", "Section switch loads independent empty Bode session")
        cdp.call("addManualPoint", 2000, -6.0, -60.0, 0.95)
        cdp.call("setNotes", "Section B persisted note")
        section_b_saved = cdp.call("saveNow")
        check(section_b_saved["revision"] == 1 and section_b_saved["notes"] == "Section B persisted note", "Section B Bode session saved")
        cdp.call("switchAssignmentSection", section_a_id)
        cdp.call("openAssignmentCircuitBode")
        cdp.wait_for("bsState.notes === 'Section A persisted note'", "section A restored")
        restored_a = cdp.call("snapshot")
        check(restored_a["notes"] == "Section A persisted note" and restored_a["points"] == 1, "Section A restored independently after switching back")
        results["assignment_sections"] = {
            "section_a": section_a_saved,
            "section_b": section_b_saved,
            "restored_a": restored_a,
        }

        # Exam policy, submission and release.
        cdp.call("login", "student", "Scope471!")
        cdp.call("openLabById", data["exam_id"], data["exam_title"])
        cdp.call("openCircuitBode")
        policy_state = cdp.call("examPolicyState")
        check(policy_state["csvInputPresent"] is False and "Exam" in policy_state["uploadPanelText"], "Exam mode disables automatic CSV analysis controls")
        check(policy_state["theoryHidden"] is True, "Exam mode hides theory policy state")
        for index, (frequency, gain, phase) in enumerate(
            [(160, -0.04, -6), (500, -0.41, -17), (1000, -1.45, -32), (1591.549, -3.01, -45), (3000, -6.58, -62), (8000, -14.19, -79), (12000, -17.62, -82)]
        ):
            cdp.call("addManualPoint", frequency, gain, phase, 0.98)
        exam_state = cdp.call("snapshot")
        check(exam_state["theoryHidden"] and not exam_state["theory"] and exam_state["comparison"] is None, "Exam experimental analysis hides theory results")
        check("Theory comparison is hidden in Exam mode" in cdp.evaluate("document.getElementById('bode-dashboard-panel').innerText"), "Exam dashboard displays hidden-theory notice")
        cdp.call("setNotes", "Exam note before submission")
        exam_saved = cdp.call("saveNow")
        check(exam_saved["saveStatus"] == "saved" and exam_saved["revision"] == 1, "Exam session saves experimental state before submission")
        exam_report = cdp.evaluate(
            "(async () => { const blob = await act('bode-report', {format:'json', state: bsBuildStateSnapshot(), ...bsContextPayload()}, true); const text = await blob.text(); return {text, parsed: JSON.parse(text)}; })()"
        )
        check(exam_report["parsed"]["theory_hidden"] is True and exam_report["parsed"]["theory_comparison"] is None, "Exam JSON report hides theory comparison")
        check('"ac"' not in exam_report["text"] and "gain_mae_db" not in exam_report["text"], "Exam report has no theoretical AC leak")
        cdp.call("submitStandaloneExam")
        cdp.call("openCircuitBode")
        cdp.evaluate("window.__phase4.waitStudioReady()")
        read_only_text = cdp.evaluate("document.getElementById('bode-persistence-panel').innerText")
        check("Exam submitted" in read_only_text and "read-only" in read_only_text, "Submitted exam renders read-only session policy")
        save_buttons = cdp.evaluate("Array.from(document.querySelectorAll('#bode-session-panel button')).map(b => b.textContent.trim())")
        check(all("Save now" not in label for label in save_buttons), "Submitted exam hides save action in UI")
        cdp.screenshot(ROOT / "tmp" / "bode-shots" / "phase4-exam-readonly.png")
        blocked_save = cdp.evaluate(
            "(async () => { const account = JSON.parse(sessionStorage.getItem('account')); const res = await fetch('/api/labs/' + lab.id + '/bode-save/', {method:'POST', headers:{'Content-Type':'application/json', Authorization:'Bearer ' + account.token}, body: JSON.stringify({state: bsBuildStateSnapshot(), expected_revision: bsState.savedRevision})}); return {status: res.status, body: await res.text()}; })()"
        )
        check(blocked_save["status"] == 400 and "submitted" in blocked_save["body"].lower(), "Backend blocks save after exam submission")
        release = requests.post(
            f"{base}/api/studio/release/",
            headers=auth(data["teacher"]),
            json={"id": data["exam_id"], "released": True},
            timeout=10,
        )
        release.raise_for_status()
        cdp.call("login", "student", "Scope471!")
        cdp.call("openLabById", data["exam_id"], data["exam_title"])
        cdp.call("openCircuitBode")
        cdp.evaluate("window.__phase4.waitStudioReady()")
        cdp.wait_for("bsState.theory && bsState.theory.available && !bsState.analyzing", "theory after release")
        released_state = cdp.call("snapshot")
        check(not released_state["theoryHidden"] and released_state["theory"] and released_state["comparison"] is not None, "Released exam restores theory comparison for student")
        released_report = cdp.evaluate(
            "(async () => { const blob = await act('bode-report', {format:'json', state: bsBuildStateSnapshot(), ...bsContextPayload()}, true); const text = await blob.text(); const parsed = JSON.parse(text); return {theory_hidden: parsed.theory_hidden, comparison: Boolean(parsed.theory_comparison)}; })()"
        )
        check(released_report["theory_hidden"] is False and released_report["comparison"], "Released exam report includes permitted theory comparison")
        cdp.screenshot(ROOT / "tmp" / "bode-shots" / "phase4-exam-released.png")
        results["exam_policy"] = {
            "policy_state": policy_state,
            "saved": exam_saved,
            "blocked_save": blocked_save,
            "released": released_state,
            "released_report": released_report,
        }

        # Two-tab concurrent editing and revision conflict.
        cdp.call("openLabById", data["practice_id"], data["practice_title"])
        cdp.call("openCircuitBode")
        cdp.call("reloadFromServerManually", True)
        tab_a = cdp.call("snapshot")
        browser_ws = requests.get(f"http://127.0.0.1:{chrome_port}/json/version", timeout=3).json()["webSocketDebuggerUrl"]
        browser = CDP(browser_ws)
        target_id = browser.send("Target.createTarget", {"url": "about:blank"})["targetId"]
        time.sleep(0.4)
        tabs = requests.get(f"http://127.0.0.1:{chrome_port}/json", timeout=3).json()
        page_b = next(item for item in tabs if item.get("id") == target_id)
        tab_b = CDP(page_b["webSocketDebuggerUrl"])
        tab_b.page_enable()
        tab_b.viewport()
        tab_b.navigate(base + "/")
        tab_b.call("login", "student", "Scope471!")
        tab_b.call("openLabById", data["practice_id"], data["practice_title"])
        tab_b.call("openCircuitBode")
        b_initial = tab_b.call("snapshot")
        check(b_initial["revision"] == tab_a["revision"], "Second tab loads same revision initially")
        a_saved = cdp.call("saveNoteNow", "Tab A exclusive edit")
        check(a_saved["revision"] == tab_a["revision"] + 1, "First tab advances revision")
        conflict = tab_b.call("attemptConflictSave", "Tab B conflicting edit")
        check(conflict["saveStatus"] == "conflict", "Stale second tab detects revision conflict")
        check(conflict["notes"] == "Tab B conflicting edit" and conflict["draftDirty"], "Conflicting tab keeps local edits in state and local draft")
        check(conflict["conflict"]["current_revision"] == a_saved["revision"], "Conflict reports latest server revision")
        check(any("Reload latest server version" in label for label in conflict["conflictButtons"]), "Conflict UI offers explicit reload choice")
        tab_b.screenshot(ROOT / "tmp" / "bode-shots" / "phase4-conflict.png")
        server_state = requests.post(
            f"{base}/api/labs/{data['practice_id']}/bode-load/",
            headers=auth(student_token),
            json={},
            timeout=10,
        ).json()
        check(server_state["state"]["notes"] == "Tab A exclusive edit", "Server data not overwritten by stale tab")
        reloaded_b = tab_b.call("reloadLatestServer")
        check(reloaded_b["notes"] == "Tab A exclusive edit" and reloaded_b["saveStatus"] == "saved", "Conflict reload restores latest server version")
        results["two_tab_conflict"] = {
            "tab_a_initial": tab_a,
            "tab_a_saved": a_saved,
            "conflict": conflict,
            "reloaded": reloaded_b,
        }

        # Responsive layout checks on the saved Practice session at four widths.
        responsive = {}
        for width, height, mobile in ((390, 950, True), (768, 1024, False), (1365, 950, False), (1920, 1080, False)):
            cdp.viewport(width, height, mobile)
            cdp.evaluate(
                "(() => { const el = document.getElementById('bode-studio'); if (el) el.scrollIntoView({block:'start'}); window.scrollBy(0, -12); })()"
            )
            time.sleep(0.35)
            metrics = cdp.evaluate(
                "({sw: document.documentElement.scrollWidth, iw: window.innerWidth, bw: document.body.scrollWidth})"
            )
            overflow = max(metrics["sw"], metrics["bw"]) - metrics["iw"]
            check(overflow <= 1, f"Bode Studio has no horizontal overflow at {width}px (overflow={overflow}px)")
            cdp.screenshot(ROOT / "tmp" / "bode-shots" / f"phase4-responsive-{width}.png")
            responsive[str(width)] = metrics
        cdp.viewport()
        results["responsive"] = responsive

        check(len(cdp.call("errors")) == 0, "No browser runtime errors in primary tab")
        check(len(tab_b.call("errors")) == 0, "No browser runtime errors in second tab")
        results["checks_passed"] = len(checks)
        results["checks"] = checks
        results["browser_errors"] = {"tab_a": cdp.call("errors"), "tab_b": tab_b.call("errors")}
        output = {"passed": True, **results}
        (ROOT / "tmp" / "phase4-ui-report.json").write_text(
            json.dumps(output, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        print(json.dumps({"passed": True, "checks_passed": len(checks), "summary": results["checks"]}, indent=2, ensure_ascii=False))
    finally:
        try:
            chrome.terminate()
            chrome.wait(timeout=5)
        except Exception:
            chrome.kill()
        server.stop()


if __name__ == "__main__":
    (ROOT / "tmp").mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=ROOT / "tmp", ignore_cleanup_errors=True) as temp:
        os.environ["SCOPE_HOME"] = temp
        os.environ["POSTGRES_HOST"] = ""
        os.environ["DJANGO_SECRET_KEY"] = secrets.token_hex(48)
        run(Path(temp) / "chrome")
