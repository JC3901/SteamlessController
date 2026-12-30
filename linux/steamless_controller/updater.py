"""Update checker: is there a newer release of this fork, and installing it."""

import json
import logging
import os
import subprocess
import urllib.error
import urllib.request

from . import BUILD_TAG, UPDATE_REPO

log = logging.getLogger(__name__)

CACHE_DIR = os.path.join(os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache"),
                         "steamless-controller")


class UpdateResult:
    def __init__(self):
        self.ok = False
        self.newer = False
        self.latest_tag = ""
        self.page_url = f"https://github.com/{UPDATE_REPO}/releases/latest"
        self.package_url = ""
        self.package_name = ""
        self.error = ""


def check():
    """Blocking; run it off the UI thread."""
    r = UpdateResult()
    req = urllib.request.Request(
        f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
        headers={"Accept": "application/vnd.github+json",
                 "User-Agent": "SteamlessController-Linux-UpdateCheck"})
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.load(resp)
    except urllib.error.HTTPError as ex:
        r.error = "no releases published yet" if ex.code == 404 else f"HTTP {ex.code}"
    except Exception as ex:  # network down, DNS, TLS...
        r.error = str(getattr(ex, "reason", ex))
    else:
        r.latest_tag = data.get("tag_name", "")
        r.page_url = data.get("html_url") or r.page_url
        for asset in data.get("assets", []):
            if asset.get("name", "").endswith(".pkg.tar.zst"):
                r.package_url = asset.get("browser_download_url", "")
                r.package_name = asset["name"]
        r.ok = bool(r.latest_tag)
        r.newer = r.ok and r.latest_tag != BUILD_TAG
        if not r.ok:
            r.error = "no tag in the reply"
    log.info("update check: latest %s, this build %s%s", r.latest_tag or "?", BUILD_TAG,
             f" ({r.error})" if r.error else "")
    return r


def install(result):
    """Download the release's package and install it with pacman, asking for
    the admin password through polkit. Returns (ok, message)."""
    if not result.package_url:
        return False, "This release has no CachyOS package."
    os.makedirs(CACHE_DIR, exist_ok=True)
    path = os.path.join(CACHE_DIR, os.path.basename(result.package_name))
    try:
        req = urllib.request.Request(result.package_url,
                                     headers={"User-Agent": "SteamlessController-Linux-Update"})
        with urllib.request.urlopen(req, timeout=120) as resp, open(path, "wb") as f:
            while chunk := resp.read(65536):
                f.write(chunk)
    except Exception as ex:
        return False, f"Download failed: {ex}"
    proc = subprocess.run(["pkexec", "pacman", "-U", "--noconfirm", path],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        msg = (proc.stderr or proc.stdout).strip().splitlines()
        return False, msg[-1] if msg else f"pacman exited with {proc.returncode}"
    return True, f"Installed {result.latest_tag}."
