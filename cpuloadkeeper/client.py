"""Talks to the local service API (used by the tray icon, the dashboard launcher and the CLI)."""
import json
import os
import urllib.error
import urllib.request

from .paths import data_dir, dev_data_dir
from .storage import load_json


class ServiceUnavailable(Exception):
    pass


def api_info(dev=None):
    """Find api.json: explicit env, the service's data dir, then the dev data dir."""
    candidates = []
    if os.environ.get("CPULOADKEEPER_DATA"):
        candidates.append(os.environ["CPULOADKEEPER_DATA"])
    if dev is not True:
        candidates.append(str(data_dir()))
    if dev is not False:
        candidates.append(str(dev_data_dir()))
    for c in candidates:
        try:
            info = load_json(os.path.join(c, "api.json"))
        except PermissionError:
            raise ServiceUnavailable(f"No permission to read {c}\\api.json - was the app installed for another user?")
        if info and info.get("token"):
            return info
    raise ServiceUnavailable("The CPU Load Keeper service is not running.")


def call(method, path, body=None, dev=None, timeout=10):
    info = api_info(dev)
    data = json.dumps(body).encode("utf-8") if body is not None else None
    req = urllib.request.Request(f"http://127.0.0.1:{info['port']}{path}", data=data, method=method,
                                 headers={"X-Auth-Token": info["token"], "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        try:
            msg = json.loads(e.read().decode("utf-8")).get("error")
        except Exception:
            msg = str(e)
        raise RuntimeError(msg)
    except (urllib.error.URLError, ConnectionError, TimeoutError) as e:
        raise ServiceUnavailable(f"The service is not reachable ({e}).")


def dashboard_url(dev=None):
    info = api_info(dev)
    return f"http://127.0.0.1:{info['port']}/#token={info['token']}"
