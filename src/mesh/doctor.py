"""Check connectivity without signing in or reading account secrets."""

import json
import shutil
import sys
from importlib.metadata import version
from urllib.request import ProxyHandler, build_opener

from mesh.chat import ChatError


def diagnose() -> int:
    print(f"Mesh {version('mesh-lan')}")
    if getattr(sys, "frozen", False):
        print("Standalone client · updates from GitHub Releases")
    else:
        for tool in ("uv", "git"):
            print(
                f"{tool}: {'available' if shutil.which(tool) else 'missing for updates'}"
            )
    try:
        from mesh.cloud.cli import configured_api
        from mesh.cloud.client import NoRedirect
        from mesh.cloud.routes import backup_status

        origin = configured_api().origin
        for backup, healthy in backup_status(origin).items():
            print(f"Backup {backup} · {'ready' if healthy else 'unavailable'}")
        print(f"Checking {origin} …", flush=True)
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            origin + "/ready", timeout=75
        ) as response:
            if json.loads(response.read(1024)) != {"status": "ready"}:
                raise ChatError("Unexpected readiness response.")
    except ModuleNotFoundError:
        print("Online client missing. Reinstall Mesh.")
        return 1
    except (OSError, ValueError, ChatError) as error:
        print(f"Relay check failed: {error}. Use mesh start --offline for nearby chat.")
        return 1
    print("Relay ready.")
    return 0
