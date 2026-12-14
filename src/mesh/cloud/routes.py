"""Probe only user-configured origins, without cookies or authorization."""

import json
import os
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPException
from urllib.request import ProxyHandler, build_opener

from mesh.chat import ChatError
from mesh.cloud.client import NoRedirect, server_url


def backups(primary: str) -> list[str]:
    values = os.getenv("MESH_BACKUP_RELAYS", "").split(",")
    if len(values) > 4:
        raise ChatError("Choose at most four backup relays.")
    origins = dict.fromkeys(
        server_url(value.strip()) for value in values if value.strip()
    )
    return [origin for origin in origins if origin != primary]


def ready(origin: str) -> bool:
    try:
        with build_opener(ProxyHandler({}), NoRedirect()).open(
            origin + "/ready", timeout=4
        ) as response:
            return json.loads(response.read(1024)) == {"status": "ready"}
    except (ValueError, OSError, HTTPException):
        return False


def backup_status(primary: str) -> dict[str, bool]:
    origins = backups(primary)
    if not origins:
        return {}
    with ThreadPoolExecutor(max_workers=4) as workers:
        return dict(zip(origins, workers.map(ready, origins), strict=True))


def choose_backup(primary: str) -> str | None:
    return next((origin for origin, ok in backup_status(primary).items() if ok), None)
