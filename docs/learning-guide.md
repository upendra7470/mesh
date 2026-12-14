# Learn Python by reading Mesh

Start by running `mesh start --local` in two tabs. Sign in as different users, open a chat, and
send one message. Keep this guide open and follow that message through the code.

## Where to start

| File | What to look for |
| --- | --- |
| [cli.py](../src/mesh/cli.py) | `main()` uses `argparse` to read commands. `start_chat()` signs in and starts the async lobby. |
| [config.py](../src/mesh/config.py) | `config_dir()` uses `pathlib` to find the directory for your local data. |
| [accounts.py](../src/mesh/accounts.py) | `register()` and `authenticate()` read and write SQLite records. Online sessions live in a separate table in the same database. |
| [lobby.py](../src/mesh/lobby.py) | `local_lobby()` lists other tabs. `select_device()` waits for either a menu choice or an incoming connection. |
| [chat.py](../src/mesh/chat.py) | `conversation()` runs sending and receiving at the same time. `send_line()` and `read_line()` define how a message travels. |
| [discovery.py](../src/mesh/discovery.py) | Read this after the two-tab flow. It supplies the same picker with contacts found through multicast DNS when you use `--lan`. |
| [identity.py](../src/mesh/identity.py) | The standalone `mesh profile` command stores a stable device UUID. Regular sign-in uses the account store. |

## Trace one local message

1. **Sign in.** `start_chat()` reads the username and password.
   `Accounts.authenticate()` loads the account's salt and saved digest, derives
   a digest from the entered password, and compares the two values. The
   password stays on that computer.
2. **Pick someone.** Each tab registers its listening port and certificate
   fingerprint in the local database. The picker reads the active sessions.
   A background task refreshes each session so a crashed tab eventually drops
   off the list.
3. **Approve the connection.** The caller opens TLS and checks the certificate
   fingerprint. In the two-tab flow, the recipient uses the caller's session
   ID to look up their username locally. Both people compare the verification
   code and approve before `pair()` starts the conversation.
4. **Send a line.** `send_messages()` reads what you typed, handles commands such
   as `/who`, then turns an ordinary message into UTF-8 bytes. `send_line()`
   appends a newline so the receiver knows where the message ends.
5. **Receive a line.** `receive_messages()` reads that frame, decodes the bytes
   back into text, and prints the timestamp and sender's name. `conversation()`
   ends the session when either side leaves.

## A few Python ideas worth pausing on

- **`async def` and `await`.** When the chat waits for incoming bytes, the event
  loop can run another task. Follow `asyncio.wait()` in `conversation()` to see
  how the two tasks run together and how Mesh cleans up when one ends.
- **`with` and `finally`.** Look at `Accounts.database()` for database
  transactions and `listener()` for sockets. Both show how cleanup still
  happens when work raises an exception.
- **`str` and `bytes`.** Terminal input is text. Network frames use bytes.
  Search for `.encode("utf-8")` and `.decode("utf-8")` to see that boundary.

## Try a small change

Add a line to the `/help` output in `send_messages()`. Run `uv run mesh start`
in both tabs to try your working copy. Then run `uv run pytest`.

Read [test_chat.py](../tests/test_chat.py) after trying it. The
`test_two_local_accounts_chat()` test launches real Mesh processes, signs in
two accounts, and checks that both sides receive the other person's messages.
