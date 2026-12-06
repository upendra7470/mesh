python3 - <<'PY'
from pathlib import Path

code = Path("scripts/windows_chat.py").read_text()

code = code.replace("MESH_WINDOWS_IP", "MESH_LINUX_IP")
code = code.replace("windows_bot", "linux_bot")
code = code.replace("Windows Server", "Ubuntu Linux")
code = code.replace("WINDOWS", "LINUX")
code = code.replace("Windows", "Linux")

Path("scripts/linux_chat.py").write_text(code)

