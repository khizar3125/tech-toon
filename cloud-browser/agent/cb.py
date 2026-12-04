#!/usr/bin/env python3
"""Agent-side control client for the cloud-browser session.

Usage:
  cb.py status                 # latest session run + tunnel URL
  cb.py start [minutes] [rec]  # trigger a new session (push to browser-session)
  cb.py vnc                    # one-time live view URL (noVNC)
  cb.py shot [out.png]         # full-UI screenshot of the remote screen
  cb.py open <url>             # navigate current tab
  cb.py newtab <url>           # open a new tab
  cb.py tabs                   # list tabs
  cb.py click <selector>       # click an element (CSS/XPath text=...)
  cb.py type <selector> <text> # type into an element
  cb.py key <keys>             # press keys (e.g. Enter, Ctrl+T)
  cb.py scroll <pixels>        # scroll current page
  cb.py eval <js>              # evaluate JS in the page
  cb.py script <file.py>       # run a python file: `def run(page): ...`

Every connection mints a single-use proof branch (pushed to the repo) and
deletes it afterwards.
"""

import json
import os
import secrets
import subprocess
import sys
import time

REPO_DIR = os.environ.get("CB_REPO_DIR", "/workspace/github__khizar3125__tech-toon")
REPO_SLUG = os.environ.get("CB_REPO_SLUG", "khizar3125/tech-toon")
CACHE = "/tmp/cb_session.json"


def gh(*args, check=True):
    return subprocess.run(
        ["gh", *args], capture_output=True, text=True, check=check
    ).stdout.strip()


def git(*args, check=True):
    return subprocess.run(
        ["git", "-C", REPO_DIR, *args], capture_output=True, text=True, check=check
    )


def latest_run():
    runs = json.loads(
        gh("run", "list", "--repo", REPO_SLUG, "--workflow", "cloud-browser",
           "--limit", "1", "--json", "databaseId,status,conclusion")
    )
    return runs[0] if runs else None


def tunnel_url(run_id, refresh=False):
    if not refresh and os.path.exists(CACHE):
        data = json.load(open(CACHE))
        if data.get("run_id") == run_id and data.get("tunnel"):
            return data["tunnel"]
    url = ""
    log = gh("run", "view", str(run_id), "--repo", REPO_SLUG, "--log", check=False)
    for line in log.splitlines():
        if "TUNNEL_URL=" in line:
            url = line.split("TUNNEL_URL=")[-1].strip()
            break
    if not url:
        url = tunnel_url_from_artifact(run_id)
    if url:
        json.dump({"run_id": run_id, "tunnel": url}, open(CACHE, "w"))
    return url


def tunnel_url_from_artifact(run_id):
    artifacts = json.loads(
        gh("api", f"repos/{REPO_SLUG}/actions/runs/{run_id}/artifacts", "--jq",
           '[.artifacts[] | select(.name=="tunnel-url")][0]')
    )
    if not artifacts:
        return ""
    aid = artifacts["id"]
    subprocess.run(
        ["gh", "api", f"repos/{REPO_SLUG}/actions/artifacts/{aid}/zip",">", "/tmp/cb_tunnel.zip"],
        shell=True, capture_output=True, check=False,
    )
    import zipfile
    with zipfile.ZipFile("/tmp/cb_tunnel.zip") as z:
        return z.read("tunnel-url.txt").decode().strip()


def mint_proof():
    """Push a fresh single-use proof branch; return its name."""
    base = git("rev-parse", "origin/main").stdout.strip()
    tree = git("rev-parse", f"{base}^{{tree}}").stdout.strip()
    name = f"cb-proof-{secrets.token_hex(8)}"
    sha = git("commit-tree", tree, "-m", f"proof {name}").stdout.strip()
    git("push", "origin", f"{sha}:refs/heads/{name}")
    return name


def drop_proof(name):
    subprocess.run(
        ["git", "-C", REPO_DIR, "push", "origin", "--delete", name],
        capture_output=True, text=True, check=False,
    )


def http_get(path, proof):
    import aiohttp

    tunnel = cached_tunnel()
    url = f"{tunnel}{path}"

    async def go():
        async with aiohttp.ClientSession() as s:
            async with s.get(url, headers={"X-CB-Proof": proof}, timeout=aiohttp.ClientTimeout(total=30)) as r:
                return r.status, await r.read()

    import asyncio
    return asyncio.run(go())


def cached_tunnel():
    data = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
    tunnel = data.get("tunnel")
    if not tunnel:
        run = latest_run()
        tunnel = tunnel_url(run["databaseId"], refresh=True)
    return tunnel


def connect():
    from playwright.sync_api import sync_playwright

    proof = mint_proof()
    try:
        with sync_playwright() as p:
            browser = p.chromium.connect_over_cdp(
                cached_tunnel(), headers={"X-CB-Proof": proof}, timeout=60000
            )
            try:
                yield browser
            finally:
                browser.close()
    finally:
        drop_proof(proof)


def current_page(browser):
    ctx = browser.contexts[0] if browser.contexts else browser.new_context()
    return ctx.pages[0] if ctx.pages else ctx.new_page()


def resolve_selector(page, selector):
    if selector.startswith("text="):
        return page.get_by_text(selector[5:])
    return page.locator(selector)


def main():
    cmd = sys.argv[1] if len(sys.argv) > 1 else "status"

    if cmd == "status":
        run = latest_run()
        print(json.dumps(run))
        if run and run["status"] == "in_progress":
            print("tunnel:", tunnel_url(run["databaseId"]))
        return

    if cmd == "start":
        minutes = sys.argv[2] if len(sys.argv) > 2 else "300"
        record = sys.argv[3] if len(sys.argv) > 3 else "10"
        git("fetch", "origin", "main")
        base = git("rev-parse", "origin/main").stdout.strip()
        tree = git("rev-parse", f"{base}^{{tree}}").stdout.strip()
        sha = git("commit-tree", tree, "-m", f"run: minutes={minutes} record={record}").stdout.strip()
        git("push", "origin", f"{sha}:refs/heads/browser-session", "--force")
        time.sleep(5)
        print("triggered:", latest_run())
        return

    if cmd == "vnc":
        proof = mint_proof()
        try:
            status, body = http_get("/vnc-url", proof)
            print(body.decode() if status == 200 else f"error {status}: {body.decode()}")
        finally:
            drop_proof(proof)
        return

    if cmd == "shot":
        out = sys.argv[2] if len(sys.argv) > 2 else "/tmp/cb_screen.png"
        proof = mint_proof()
        try:
            status, body = http_get("/screen", proof)
            if status != 200:
                print(f"error {status}: {body.decode()}")
                sys.exit(1)
            open(out, "wb").write(body)
            print("saved", out, len(body), "bytes")
        finally:
            drop_proof(proof)
        return

    arg = sys.argv[2] if len(sys.argv) > 2 else ""

    for attempt in range(2):
        try:
            conn = connect()
            browser = next(conn)
            try:
                page = current_page(browser)
                if cmd == "open":
                    page.goto(arg, wait_until="domcontentloaded", timeout=60000)
                    print("opened:", page.url, "|", page.title())
                elif cmd == "newtab":
                    ctx = browser.contexts[0]
                    np = ctx.new_page()
                    np.goto(arg, wait_until="domcontentloaded", timeout=60000)
                    np.bring_to_front()
                    print("new tab:", np.url, "|", np.title())
                elif cmd == "tabs":
                    for i, ctx in enumerate(browser.contexts):
                        for j, pg in enumerate(ctx.pages):
                            print(f"{i}:{j} {pg.url} | {pg.title()}")
                elif cmd == "click":
                    resolve_selector(page, arg).first.click(timeout=30000)
                    print("clicked:", arg)
                elif cmd == "type":
                    text = sys.argv[3]
                    resolve_selector(page, arg).first.type(text, delay=40, timeout=30000)
                    print("typed into:", arg)
                elif cmd == "key":
                    page.keyboard.press(arg)
                    print("pressed:", arg)
                elif cmd == "scroll":
                    page.mouse.wheel(0, int(arg))
                    print("scrolled:", arg)
                elif cmd == "eval":
                    print(page.evaluate(arg))
                elif cmd == "script":
                    namespace = {"page": page, "browser": browser}
                    exec(open(arg).read(), namespace)
                    if "run" in namespace:
                        namespace["run"](page)
                else:
                    print(f"unknown command: {cmd}")
                    sys.exit(2)
            finally:
                conn.close()
            return
        except StopIteration:
            continue
        except Exception as exc:
            print(f"error: {exc}")
            if attempt == 0:
                tunnel_url(latest_run()["databaseId"], refresh=True)
                continue
            sys.exit(1)


if __name__ == "__main__":
    main()
