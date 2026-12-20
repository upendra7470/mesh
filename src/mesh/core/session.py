"""Remember a short-lived token only in a native system credential vault."""

from contextlib import suppress

from mesh.chat import ChatError
from mesh.cloud.client import API, RelayResponseError, account_identity


def vault(api: API, action):
    import keyring
    from keyring.errors import KeyringError

    try:
        backend = keyring.get_keyring()
        if type(backend).__module__ not in (
            "keyring.backends.Windows",
            "keyring.backends.macOS",
            "keyring.backends.SecretService",
            "keyring.backends.kwallet",
        ):
            if action == "save":
                raise ChatError(
                    "No supported OS credential vault. Use mesh without --remember."
                )
            return None
        key = ("mesh-inbox", api.origin)
        if action == "save":
            backend.set_password(*key, api.token)
        elif action == "forget":
            if backend.get_password(*key):
                backend.delete_password(*key)
        else:
            return backend.get_password(*key)
    except (KeyringError, RuntimeError, OSError) as exc:
        if action != "load":
            raise ChatError("System credential vault unavailable.") from exc
    return None


def resume(api: API):
    token = vault(api, "load")
    if not token:
        return False
    api.token = token
    try:
        data = api.call("session")
        api.certificate, api.renewed = data["certificate"], data["renewed"]
        return launch(api, data["name"], True)
    except RelayResponseError as exc:
        if exc.status != 401:
            raise
        vault(api, "forget")
        return False
    finally:
        api.token = ""


def launch(api: API, name, remember):
    from mesh.messaging.inbox import Inbox
    from mesh.ui.inbox import MailApp

    try:
        box = Inbox(api, name, account_identity(api, name))
    except RelayResponseError as exc:
        if exc.status != 404:
            raise
        print("Relay needs an inbox upgrade. Opening live chat.")
        return False
    if remember:
        vault(api, "save")
    app = MailApp(box)
    app.run()
    if app.logout:
        with suppress(ChatError):
            api.logout()
        vault(api, "forget")
    elif remember:
        api.token = ""
    return True
