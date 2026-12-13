import os
import json
import time
import asyncio
import builtins
import machine
from fetch import AsyncFetch

REPO = "aquilliam/artmatrix-plugins"
BRANCH = "main"
POLL = 120          # seconds between checks; GitHub allows 60 unauthenticated calls an hour
NAME = "repo_sync"
ROOT = "/lib/plugins"
STATE = "/repo-sync.json"
SAFE = "abcdefghijklmnopqrstuvwxyz0123456789_"
SAFE_FILE = SAFE + "ABCDEFGHIJKLMNOPQRSTUVWXYZ.-"
HEADERS = {"Accept": "application/vnd.github+json"}

# shared with copies of this module that the settings page imports
# (builtins attributes set at runtime are found by name, not by getattr)
try:
    shared = _repo_sync  # noqa: F821
except NameError:
    shared = builtins._repo_sync = {"status": "starting", "check_now": False, "task": None}


def valid(name, allowed):
    return name not in ("", ".", "..") and all(c in allowed for c in name)


def hide():
    # stays loaded so the task keeps running, but out of the slideshow
    try:
        import __main__ as host
        if any(entry[0] == NAME for entry in host.loaded):
            host.loaded[:] = [entry for entry in host.loaded if entry[0] != NAME]
            host.pick_rotation()
    except Exception:  # noqa: BLE001
        pass


async def get(f, path, file=None):
    f.fetch(path, file=file, headers=HEADERS)
    deadline = time.ticks_add(time.ticks_ms(), 60000)
    while True:
        status = f.update()
        if status == AsyncFetch.DONE:
            return f
        if time.ticks_diff(deadline, time.ticks_ms()) < 0:
            f.reset()
            raise OSError("timed out")
        await asyncio.sleep_ms(5)


def mkdirs(path):
    folder = ROOT
    for part in path.split("/")[:-1]:
        folder += "/" + part
        try:
            os.mkdir(folder)
        except OSError:
            pass


async def check(api, raw):
    try:
        with open(STATE) as file:
            state = json.load(file)
    except (OSError, ValueError):
        state = {"commit": None, "files": {}}

    sha = (await get(api, f"/repos/{REPO}/git/ref/heads/{BRANCH}")).to_json()["object"]["sha"]
    if sha == state["commit"]:
        return "up to date at " + sha[:7]

    tree = (await get(api, f"/repos/{REPO}/git/trees/{sha}?recursive=1")).to_json()["tree"]
    blobs = {e["path"]: e["sha"] for e in tree if e["type"] == "blob"}
    plugins = {p.split("/")[0] for p in blobs if p.endswith("/__init__.py") and p.count("/") == 1}
    want = {}
    for path, blob in blobs.items():
        parts = path.split("/")
        if len(parts) > 1 and parts[0] in plugins and valid(parts[0], SAFE) and all(valid(p, SAFE_FILE) for p in parts) \
                and "__pycache__" not in parts:
            want[path] = blob

    changed = [p for p in want if state["files"].get(p) != want[p]]
    # downloaded beside the old files first, so a failed download leaves the plugin as it was
    for path in changed:
        mkdirs(path)
        await get(raw, f"/{REPO}/{sha}/{path}", file=f"{ROOT}/{path}.part")
    for path in changed:
        os.rename(f"{ROOT}/{path}.part", f"{ROOT}/{path}")

    with open(STATE, "w") as file:
        json.dump({"commit": sha, "files": want}, file)

    if changed:
        names = sorted({p.split("/")[0] for p in changed})
        shared["status"] = f"installed {', '.join(names)} from {sha[:7]}, restarting"
        await asyncio.sleep_ms(500)
        machine.reset()
    return "up to date at " + sha[:7]


async def run():
    api = AsyncFetch("api.github.com")
    raw = AsyncFetch("raw.githubusercontent.com")
    while True:
        hide()
        try:
            t = time.localtime()
            shared["status"] = await check(api, raw) + f", checked {t[3]:02d}:{t[4]:02d} UTC"
        except Exception as e:  # noqa: BLE001
            shared["status"] = f"last check failed: {e!r}"
            api.reset()
            raw.reset()
        for _ in range(POLL):
            hide()
            if shared["check_now"]:
                shared["check_now"] = False
                break
            await asyncio.sleep(1)


if shared["task"] is None:
    shared["task"] = asyncio.get_event_loop().create_task(run())


def status():
    return shared["status"]


def process_config(form):
    if "check" in form:
        shared["check_now"] = True


def update():
    # only drawn if the slideshow reaches it before hide() runs
    hide()
    screen.pen = color.rgb(0, 0, 0)
    screen.clear()
