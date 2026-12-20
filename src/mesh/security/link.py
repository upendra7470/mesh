"""Transfer the encrypted identity backup without sending it to the relay."""

import base64
import tempfile
from pathlib import Path

from mesh.chat import ChatError
from mesh.cli import read_credentials, read_password
from mesh.cloud.recovery import backup, restore


def export(api, name, secret):
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "identity"
        backup(api, name, path, secret)
        return "MESH1:" + base64.urlsafe_b64encode(path.read_bytes()).decode()


def accept(api, name, secret, payload):
    if not payload.startswith("MESH1:") or len(payload) > 12000:
        raise ChatError("Invalid linking code.")
    with tempfile.TemporaryDirectory() as root:
        path = Path(root) / "identity"
        path.write_bytes(base64.b64decode(payload[6:], altchars=b"-_", validate=True))
        restore(api, name, path, secret)


def link_device(join):
    import qrcode

    from mesh.cloud.cli import configured_api, signed_in

    api = configured_api()
    print(f"Link a trusted device · {api.origin}")
    name, password = read_credentials()
    with signed_in(api, name, password):
        secret = read_password("Separate transfer passphrase (12+ characters): ")
        if join:
            accept(api, name, secret, read_password("Scan or paste QR text: ").strip())
            print("Identity restored. Open mesh and verify your contacts.")
        else:
            if secret != read_password("Confirm transfer passphrase: "):
                raise ChatError("Passphrases differ.")
            qr = qrcode.QRCode(border=4)
            qr.add_data(export(api, name, secret))
            print("Private encrypted backup. Keep the QR and passphrase separate.")
            qr.print_ascii(invert=True)
