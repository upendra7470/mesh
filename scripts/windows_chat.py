import os
import secrets
import subprocess
import time

username = "windows_bot"
password = secrets.token_hex(16)
ip = os.environ["MESH_WINDOWS_IP"]

env = os.environ.copy()
env["PYTHONUNBUFFERED"] = "1"

# Register a temporary Windows user.
subprocess.run(
    ["mesh", "register"],
    input=f"{username}\n{password}\n{password}\n",
    text=True,
    env=env,
    check=True,
)

# Start a real Mesh chat session.
chat = subprocess.Popen(
    ["mesh", "online", "--bind", ip, "--port", "8765"],
    stdin=subprocess.PIPE,
    stdout=subprocess.PIPE,
    stderr=subprocess.STDOUT,
    text=True,
    bufsize=1,
    env=env,
)

try:
    chat.stdin.write(f"{username}\n{password}\n")
    chat.stdin.flush()

    print(f"Connect from your Mac: mesh online {ip}", flush=True)

    for line in chat.stdout:
        print(line.rstrip(), flush=True)

        if "Verification code:" in line:
            print("TEST MODE: approving Windows side", flush=True)
            chat.stdin.write("y\n")
            chat.stdin.flush()

        if "Connected." in line:
            chat.stdin.write("Hello from Windows Server!\n")
            chat.stdin.flush()

        if "] upendra:" in line:
            message = line.split("] upendra:", 1)[1].strip()
            chat.stdin.write(f"Windows received: {message}\n")
            chat.stdin.flush()

    chat.wait()
    if chat.returncode != 0:
        raise SystemExit(chat.returncode)

finally:
    if chat.poll() is None:
        chat.terminate()
        chat.wait()
