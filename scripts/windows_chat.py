import os
import re
import secrets
import subprocess
import time

USERNAME = "windows_bot"
PASSWORD = secrets.token_hex(16)
IP = os.environ["MESH_WINDOWS_IP"]
PORT = "8765"
SESSION_DURATION = 900

env = os.environ.copy()
env["PYTHONUNBUFFERED"] = "1"

# Register the temporary Windows user.
subprocess.run(
    ["mesh", "register"],
    input=f"{USERNAME}\n{PASSWORD}\n{PASSWORD}\n",
    text=True,
    env=env,
    check=True,
)


def send(chat, message):
    """Send input to the Mesh process."""
    if chat.stdin is not None:
        chat.stdin.write(message + "\n")
        chat.stdin.flush()


def start_chat():
    """Start one Windows chat session."""

    chat = subprocess.Popen(
        ["mesh", "online", "--bind", IP, "--port", PORT],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    try:
        send(chat, USERNAME)
        send(chat, PASSWORD)

        print("\nWindows Mesh is waiting for a connection.")
        print(f"Run on Mac: mesh online {IP} --port {PORT}")
        print("Waiting for MacBook...", flush=True)

        if chat.stdout is None:
            return

        for line in chat.stdout:
            line = line.rstrip()
            print(line, flush=True)

            # Automatically approve the Windows side.
            # Only for controlled testing.
            if "Verification code:" in line:
                print("TEST MODE: approving Windows side", flush=True)
                send(chat, "y")

            # Send a welcome message.
            if "Connected." in line:
                send(chat, "Hello from Windows Server!")

            # Respond to messages from any username.
            match = re.search(r"\[\d{2}:\d{2}\]\s+([^:]+):\s*(.*)", line)

            if match:
                sender, message = match.groups()

                if sender != USERNAME:
                    send(chat, f"Windows received: {message}")

        chat.wait()

    finally:
        if chat.poll() is None:
            chat.terminate()

            try:
                chat.wait(timeout=5)
            except subprocess.TimeoutExpired:
                chat.kill()
                chat.wait()


# Restart the listener whenever a client disconnects.
deadline = time.monotonic() + SESSION_DURATION

print("=" * 50)
print("MESH WINDOWS TEST SERVER")
print(f"Username: {USERNAME}")
print(f"IP address: {IP}")
print(f"Port: {PORT}")
print("Test window: 15 minutes")
print("=" * 50, flush=True)

while time.monotonic() < deadline:
    try:
        start_chat()

    except Exception as error:
        print(f"Session ended: {error}", flush=True)

    if time.monotonic() < deadline:
        print("Restarting chat listener in 2 seconds...", flush=True)
        time.sleep(2)

print("Windows testing session completed.", flush=True)