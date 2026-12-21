"""Run against a private temporary library. Requires Playwright and local Chrome."""

import os
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.request
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
PYTHON = ROOT / ".venv/bin/python"
PAGES = (
    "dashboard",
    "quickFind",
    "library",
    "randomFlow",
    "authors",
    "faces",
    "tagGraph",
    "recovery",
    "models",
    "diagnostics",
    "jobs",
    "logs",
    "settings",
)


def check(page, origin, password):
    errors = []
    page.on("pageerror", lambda exc: errors.append(str(exc)))
    page.on("response", lambda r: errors.append((r.status, r.url.split("?")[0])) if r.status >= 400 else None)
    page.goto(origin)
    page.locator('input[type="password"]').first.fill(password)
    page.locator('input[type="password"]').first.press("Enter")
    page.locator(".appSidebar").wait_for()
    api = page.request

    def job(command):
        queued = api.post(origin + "/api/jobs", data={"command": command})
        assert queued.ok, queued.status
        return queued.json()["id"]

    ids = [job("index-metadata"), job("refresh-state")]
    for key in ids:
        for _ in range(160):
            row = api.get(f"{origin}/api/jobs/{key}").json()
            if row["status"] not in ("queued", "running"):
                break
            time.sleep(0.25)
        assert row["status"] == "done", row["message"]
    data = api.get(origin + "/api/media?q=fixture").json()
    assert data["total"] == 180, data["total"]
    mid = data["items"][0]["id"]
    deleted = api.delete(f"{origin}/api/media/{mid}")
    assert deleted.ok, (deleted.status, deleted.text()[:120])
    page.goto(origin + "/#recovery")
    button = page.locator(".recoveryRow button").first
    page.once("dialog", lambda dialog: dialog.accept())
    button.click()
    page.locator(".recovery .notice").wait_for()
    assert api.get(origin + "/api/recycle-bin").json() == []
    # Hold an edit response until another media item is already on screen.
    page.goto(origin + "/#library")
    page.locator(".mediaCardOpen").first.click()
    title = page.locator("#media-viewer-title")
    draft = page.locator(".tagEditForm input").first
    favorite = page.locator(".viewerActions button").first
    page.locator(".viewerActions button:first-child:enabled").wait_for()
    first = title.get_attribute("title")
    first_id = page.locator(".viewerActions a[download]").get_attribute("href").split("/")[-2]
    draft.fill("draft for previous item")
    page.evaluate("""() => {
      const fetch = window.fetch;
      window.fetch = async (...args) => {
        const response = await fetch(...args);
        if (String(args[0]).endsWith('/favorite')) {
          await new Promise(resolve => { window.finishFavorite = resolve; });
        }
        return response;
      };
    }""")
    favorite.click()
    page.wait_for_function("typeof window.finishFavorite === 'function'")
    page.locator(".stageNavBtn.next").click()
    page.locator(".viewerActions button:first-child:enabled").wait_for()
    second = title.get_attribute("title")
    assert second != first and not draft.input_value()
    with page.expect_response(lambda r: r.url.endswith("/api/media/" + str(first_id))):
        page.evaluate("window.finishFavorite()")
    page.wait_for_timeout(200)
    assert title.get_attribute("title") == second
    page.keyboard.press("Escape")
    title.wait_for(state="detached")
    for width in (1366, 390):
        page.set_viewport_size({"width": width, "height": 850})
        for name in PAGES:
            page.goto(origin + "/#" + name)
            page.locator("nav button[aria-current=page]").wait_for(state="attached")
            page.wait_for_timeout(220)
            assert page.locator("header h1").count(), (name, errors)
            assert page.evaluate("location.hash.replace(/^#\\/?/,'')") == name
            assert (
                page.locator("nav button[aria-current=page]").inner_text()
                == page.locator("header h1").inner_text()
            ), name
            if page.evaluate("document.documentElement.scrollWidth>innerWidth+2"):
                errors.append(
                    (
                        name,
                        width,
                        page.evaluate("""[...document.querySelectorAll('.content *')].filter(
                    el => el.getBoundingClientRect().right>innerWidth+2).slice(0,5).map(el=>[el.tagName,el.className,Math.round(el.getBoundingClientRect().right)])"""),
                    )
                )
            if name == "randomFlow" and width > 1000:
                page.locator(".mediaCard").first.wait_for()
                for _ in range(3):
                    page.evaluate("window.scrollTo(0,document.body.scrollHeight)")
                    page.wait_for_timeout(400)
                assert page.locator(".mediaCard").count() < 180
                page.evaluate("window.scrollTo(0,0)")
        print("Browser routes:", len(PAGES), "width:", width)
    assert not errors, (errors[:3], errors[-4:])


def main():
    with tempfile.TemporaryDirectory(prefix="tgmm-browser-") as tmp:
        base = Path(tmp)
        media = base / "media"
        media.mkdir()
        password = secrets.token_urlsafe(30)
        env = dict(
            os.environ,
            APP_PASSWORD=password,
            APP_SECRET=secrets.token_urlsafe(32),
            APP_DB=str(base / "db.sqlite3"),
            MEDIA_ROOT=str(media),
            MEDIA_OUTPUT_ROOT=str(media),
            BROWSE_ROOTS=str(media),
            MODEL_ROOT=str(base / "models"),
            APP_LOCAL_ONLY="true",
            TGMM_WORKER_MODE="external",
            FRONTEND_DIST=str(ROOT / "frontend/dist"),
            MONITOR_ENABLED="false",
            FFMPEG_HWACCEL="none",
            JOB_CANCEL_DIR=str(base / "cancel"),
        )
        subprocess.run(
            [
                PYTHON,
                "-c",
                "from PIL import Image; import os; from pathlib import Path; root=Path(os.environ['MEDIA_ROOT']); "
                "[Image.effect_noise((210,180+i%50),65).convert('RGB').save(root/f'fixture-{i}.jpg') for i in range(180)]",
            ],
            env=env,
            check=True,
        )
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        origin = f"http://127.0.0.1:{port}"
        services = []
        try:
            for cmd in (
                ["uvicorn", "backend.app.main:app", "--host", "127.0.0.1", "--port", str(port), "--no-access-log"],
                ["backend.app.worker"],
            ):
                services.append(subprocess.Popen([PYTHON, "-m", *cmd], cwd=ROOT, env=env))
            for _ in range(100):
                try:
                    with urllib.request.urlopen(origin + "/api/health", timeout=1):
                        break
                except OSError:
                    time.sleep(0.1)
            with sync_playwright() as play:
                browser = play.chromium.launch(channel="chrome", headless=True)
                page = browser.new_page()
                page.set_default_timeout(8000)
                check(page, origin, password)
                browser.close()
        finally:
            for service in services:
                service.terminate()
                service.wait(timeout=12)


if __name__ == "__main__":
    main()
