from socket import *
from pathlib import Path
import sys
import threading
import json

ACCOUNTSFILE = Path("./accounts.json")

GOODBYEMSGFILE = "./goodbye.txt"
BEFORELOGINMSGFILE = "./prelogin.txt"


beforeLoginMsg = ''
goodbyeMsg = ''

# In-memory state protected by locks for thread safety
accounts_lock = threading.Lock()
online_lock = threading.Lock()
rooms_lock = threading.Lock()

# User database (mirror of accounts.json)
accounts = {}
# Session tracking
online_sessions = {}
# Prevents same account from logging in twice simultaneously
online_users = {}
# room_id -> {"topic": str, "leader": str, "members": set[str]}
rooms = {}
# Increment for new rooms
next_room_id = 1


help_text = (
    "Supported commands:\r\n"
    " who\r\n"
    " status [user]\r\n"
    " start <topic>\r\n"
    " rooms\r\n"
    " join <room number>\r\n"
    " leave <room number>\r\n"
    " say <room number> <msg>\r\n"
    " shout <message>\r\n"
    " tell <user> <message>\r\n"
    " block <user>\r\n"
    " unblock <user>\r\n"
    " info [Info_text]\r\n"
    " register <user> <passwd>\r\n"
    " help\r\n"
    " quit | exit\r\n"
)

def loadMsgs():
    global beforeLoginMsg
    global goodbyeMsg

    with open(BEFORELOGINMSGFILE, "r") as f:
        beforeLoginMsg = f.read()
    with open(GOODBYEMSGFILE, "r") as f:
        goodbyeMsg = f.read()


def loadAccounts():
    """
    Load accounts from ACCOUNTSFILE into accounts dict
    """
    global accounts
    if ACCOUNTSFILE.exists():
        try:
            with ACCOUNTSFILE.open("r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    accounts = data
        except Exception as e:
            print(f"Failure to load accounts.json: {e}")

def saveAccounts():
    """
    Persists the accounts dict to disk (ACCOUNTSFILE)
    """
    tmp = ACCOUNTSFILE.with_suffix(".json.tmp")
    try:
        with tmp.open("w", encoding="utf-8") as f:
            json.dump(accounts, f, indent=2, sort_keys=True)
        tmp.replace(ACCOUNTSFILE)
    except Exception as e:
        print(f"Failure to save accounts.json: {e}")


n = len(sys.argv)
if (n != 2):
    print("Usage: server_port")
    exit()

loadMsgs()
loadAccounts()

"""
Read bytes from 'sock' until an end-of-line arrives or the peer closes.
Returns a decoded single line or None if closed.
"""
def recv_line(sock, size_chunk=1024):
    buf = bytearray()
    while True:
        chunk = sock.recv(size_chunk)
        if not chunk:
            return None     # User closed the connection before sending a full line
        buf.extend(chunk)
        if b'\n' in chunk or b'\r' in chunk:    # detect Carriage Return and Line Feed
            break

    # Convert bytes to text and normalize CRLF/CR to LF
    text = buf.decode(errors="ignore")
    text = text.replace('\r\n', '\n').replace('\r','\n')

    # Keep the first line, drop after newline char
    line = text.split('\n', 1)[0]
    return line


"""
Send all data to sock, return 1 if successful
-1 if failed (socket error)
"""
def mySendAll(sock, data):
    total_sent = 0
    data_length = len(data)

    try:
        while total_sent < data_length:
            sent = sock.send(data[total_sent:])
            if sent == 0:
                # Socket connection broken
                return -1
            total_sent += sent
    except Exception:
        print("Socket send error in mySendAll.\n")
        return -1
    return 1

"""
Parse a full line 'command' into command + args, then
handle known commands. Unknown commands get an error and point
to the help command.
"""
def processCmd(user_name, sock, cmd):
    print(f"process '{cmd}' from {user_name}")

    # Trim outer whitespace and trim into tokens
    parts = cmd.strip().split()
    if not parts:   # Empty line: do nothing
        return

    command, args = parts[0], parts[1:]
    fileno = sock.fileno()
    # ------ HELP ------
    if command == "help":
        mySendAll(sock, help_text.encode())
        return

    # -------- QUIT / EXIT ---------
    if command in ("quit", "exit"):
        mySendAll(sock, b"Goodbye!\r\n")
        try:
            sock.shutdown(socket.SHUT_RDWR)
        except Exception:
            pass
        sock.close()
        with online_lock:
            fil = sock.fileno()
            sess = online_sessions.pop(fil, None)
            if sess:
                acc = sess.get("account")
                if acc in online_users:
                    del online_users[acc]
        with rooms_lock:
            # remove user from all room member sets
            for rid, r in list(rooms.items()):
                if acc and acc in r["members"]:
                    r["members"].remove(acc)
                    if not r["members"] or acc == r["leader"]:
                        del rooms[rid]
        return  # exit thread cleanly

    # ------ WHO ------
    if command == "who":
        # Build list of online display names
        with online_lock:
            # Look at names for logged-in users, else session_name
            names = []
            for sess in online_sessions.values():
                display = sess["account"] if sess["account"] else f"guest:{sess['session_name']}"
                names.append(display)
        lines = ["Online users:"]
        for n in sorted(names, key=str.lower):
            lines.append(f"  {n}")
        lines.append("") # trailing for CRLF end
        mySendAll(sock, ("\r\n".join(lines) + "\r\n").encode())
        return

    # ------ REGISTER ------
    if command == "register":
        if len(args) != 2:
            mySendAll(sock, b"Usage: register <user> <passwd>\r\n")
            return
        new_user, new_pass = args[0], args[1]

        # Validate username
        if any(ch.isspace() for ch in new_user) or new_user == "":
            mySendAll(sock, b"Error: username must be non-empty and contain no spaces.\r\n")
            return

        with accounts_lock:
            if new_user in accounts:
                mySendAll(sock, b"Error: username already exists.\r\n")
                return
            # Create account skeleton for future features (info, blocked)
            accounts[new_user] = {"password": new_pass, "info": "", "blocked": []}
            saveAccounts()

        # auto-login after register
        with online_lock:
            # Prevent same account being 'online' twice (rare right after register)
            if new_user in online_users:
                mySendAll(sock, b"Error: account already in use.\r\n")
                return
            online_users[new_user] = fileno
            sess = online_sessions.get(fileno)
            if sess:
                sess["account"] = new_user
                sess["session_name"] = new_user  # change prompt to account name

        mySendAll(sock, f"Registered and logged in as {new_user}.\r\n".encode())
        return

    # -------- LOGIN <user> <passwd> --------
    if command == 'login':
        if len(args) != 2:
            mySendAll(sock, b"Usage: register <user> <passwd>\r\n")
            return
        u, pw = args[0], args[1]

        with accounts_lock:
            rec = accounts.get(u)
            if not rec or rec.get("password") != pw:
                mySendAll(sock, b"Error: Password incorrect\r\n")
                return


        with online_lock:
            # Prevent double-login for the same account
            if u in online_users:
                mySendAll(sock, b"Error: user is already online.\r\n")
                return
            online_users[u] = fileno
            sess = online_sessions.get(fileno)
            if sess:
                sess["account"] = u
                sess["session_name"] = u  # reflect in prompt

        mySendAll(sock, f"Logged in as {u}.\r\n".encode())
        return

    # ---------- STATUS [user] ----------
    if command == 'status':
        # 0 or 1 argument allowed
        target = args[0] if args else None

        with accounts_lock, online_lock:
            if target is None:
                # Self status: check this session's account
                sess = online_sessions.get(fileno)
                acc = sess["account"] if sess else None
                if not acc:
                    mySendAll(sock, b"You are not logged in.\r\n")
                    return
                record = accounts.get(acc, {})
                online = "online" if acc in online_users else "offline"
                info = record.get("info", "")
                mySendAll(sock, f"{acc}: {online}. Info: {info}\r\n".encode())
            else:
                record = accounts.get(target)
                if not record:
                    mySendAll(sock, b"No such user.\r\n")
                    return
                online = "online" if target in online_users else "offline"
                info = record.get("info", "")
                mySendAll(sock, f"{target}: {online}. Info: {info}\r\n".encode())
        return

    # ---------- INFO [info_text] ----------
    if command == 'info':
        # Determine who is logged in
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to set info.\r\n")
            return

        # No argument → display current info
        if not args:
            with accounts_lock:
                rec = accounts.get(acc, {})
                info = rec.get("info", "")
            mySendAll(sock, f"Your info: {info}\r\n".encode())
            return

        # With argument → update info text
        new_info = " ".join(args)
        with accounts_lock:
            if acc in accounts:
                accounts[acc]["info"] = new_info
                saveAccounts()
        mySendAll(sock, b"Info updated.\r\n")
        return

    # -------- START <topic> --------
    if command == "start":
        if not args:
            mySendAll(sock, b"Usage: start <topic>\r\n")
            return

        topic = " ".join(args)
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to start a room.\r\n")
            return
        global next_room_id
        with rooms_lock:
            rid = next_room_id
            next_room_id += 1
            rooms[rid] = {"topic": topic, "leader": acc, "members": {acc}}
        mySendAll(sock, f"Room {rid} started on topic '{topic}'.\r\n".encode())
        return

    # -------- ROOMS --------
    if command == "rooms":
        with rooms_lock:
            if not rooms:
                mySendAll(sock, b"No active rooms.\r\n")
                return
            lines = ["Active rooms:"]
            for rid, r in rooms.items():
                lines.append(f"  {rid}: {r['topic']} (leader {r['leader']}) members {len(r['members'])}")
            lines.append("")
        mySendAll(sock, ("\r\n".join(lines) + "\r\n").encode())
        return

    # -------- JOIN <room #> --------
    if command == "join":
        if len(args) != 1 or not args[0].isdigit():
            mySendAll(sock, b"Usage: join <room number>\r\n")
            return
        rid = int(args[0])
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to join rooms.\r\n")
            return
        with rooms_lock:
            if rid not in rooms:
                mySendAll(sock, b"No such room.\r\n")
                return
            rooms[rid]["members"].add(acc)
            topic = rooms[rid]["topic"]
        mySendAll(sock, f"Joined room {rid}: {topic}\r\n".encode())
        return

    # -------- LEAVE <room #> --------
    if command == "leave":
        if len(args) != 1 or not args[0].isdigit():
            mySendAll(sock, b"Usage: leave <room number>\r\n")
            return
        rid = int(args[0])
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to leave rooms.\r\n")
            return
        with rooms_lock:
            r = rooms.get(rid)
            if not r or acc not in r["members"]:
                mySendAll(sock, b"You are not in that room.\r\n")
                return
            r["members"].remove(acc)
            # delete if empty or leader left
            if not r["members"] or acc == r["leader"]:
                del rooms[rid]
                mySendAll(sock, f"Room {rid} closed.\r\n".encode())
            else:
                mySendAll(sock, f"Left room {rid}.\r\n".encode())
        return

    # -------- SAY <room#> <message> ---------
    if command == "say":
        if len(args) < 2 or not args[0].isdigit():
            mySendAll(sock, b"Usage: say <room#> <message>\r\n")
            return
        rid = int(args[0])
        msg = " ".join(args[1:])
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to speak.\r\n")
            return
        with rooms_lock:
            room = rooms.get(rid)
            if not room:
                mySendAll(sock, b"No such room.\r\n")
                return
            if acc not in room["members"]:
                mySendAll(sock, b"You are not in that room.\r\n")
                return
            # build broadcast
            msg_line = f"[Room {rid}] {acc}: {msg}\r\n".encode()
            recipients = [u for u in room["members"] if u != acc]
        # deliver to each online member
        with online_lock:
            for u in recipients:
                fil = online_users.get(u)
                if not fil:
                    continue
                target_sock = online_sessions[fil]["sock"]
                mySendAll(target_sock, msg_line)
        mySendAll(sock, b"Message sent.\r\n")
        return

    # -------- SHOUT <message> --------
    if command == "shout":
        if not args:
            mySendAll(sock, b"Usage: shout <message>\r\n")
            return
        msg = " ".join(args)
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
            msg_line = f"[Shout] {acc if acc else 'guest'}: {msg}\r\n".encode()
            targets = [s["sock"] for s in online_sessions.values() if s["sock"] != sock]
        for tsock in targets:
            mySendAll(tsock, msg_line)
        mySendAll(sock, b"Broadcast complete.\r\n")
        return

    # -------- TELL <user> <message> --------
    if command == "tell":
        if len(args) < 2:
            mySendAll(sock, b"Usage: tell <user> <message>\r\n")
            return
        target = args[0]
        msg = " ".join(args[1:])
        with online_lock:
            sess = online_sessions.get(fileno)
            sender = sess["account"] if sess else None
            if not sender:
                mySendAll(sock, b"You must be logged in to tell.\r\n")
                return
            fil = online_users.get(target)
            if not fil:
                mySendAll(sock, f"{target} is not online.\r\n".encode())
                return
            target_sock = online_sessions[fil]["sock"]
        line = f"[Private] {sender} -> {target}: {msg}\r\n".encode()
        mySendAll(target_sock, line)
        mySendAll(sock, b"Message delivered.\r\n")
        return

    # -------- BLOCK <user> ---------
    if command == "block":
        if len(args) != 1:
            mySendAll(sock, b"Usage: block <user>\r\n")
            return
        target = args[0]
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to block users.\r\n")
            return
        with accounts_lock:
            if target not in accounts:
                mySendAll(sock, b"No such user.\r\n")
                return
            if target == acc:
                mySendAll(sock, b"Cannot block yourself.\r\n")
                return
            bl = accounts[acc].setdefault("blocked", [])
            if target in bl:
                mySendAll(sock, b"User already blocked.\r\n")
                return
            bl.append(target)
            saveAccounts()
        mySendAll(sock, f"Blocked {target}.\r\n".encode())
        return

    # -------- UNBLOCK <user> --------
    if command == "unblock":
        if len(args) != 1:
            mySendAll(sock, b"Usage: unblock <user>\r\n")
            return
        target = args[0]
        with online_lock:
            sess = online_sessions.get(fileno)
            acc = sess["account"] if sess else None
        if not acc:
            mySendAll(sock, b"You must be logged in to unblock users.\r\n")
            return
        with accounts_lock:
            bl = accounts.get(acc, {}).get("blocked", [])
            if target not in bl:
                mySendAll(sock, b"User not blocked.\r\n")
                return
            bl.remove(target)
            saveAccounts()
        mySendAll(sock, f"Unblocked {target}.\r\n".encode())
        return

    # ------ UNKNOWN ------
    mySendAll(sock, f"Unknown command: {command}. Type 'help' for a list of commands.\r\n".encode())


def handleOneClient(sock):
    # Pre-Login prompt
    mySendAll(sock, beforeLoginMsg.encode())
    mySendAll(sock, "Enter your name: ".encode())

    # Read a full line for the username
    first_line = recv_line(sock)
    if first_line is None:
        sock.close()    # Client disconnected before providing a username
        return

    # Normalize and extract the username
    username_token = first_line.strip().split()[0] if first_line.strip() else ""
    user_name = (
        username_token.replace("\t", " ")
        .replace("\n", "")
        .replace("\r", "")

    )

    if not user_name:
        user_name = "guest"

    # Register the online session
    fileno = sock.fileno()
    with online_lock:
        online_sessions[fileno] = {"sock": sock, "session_name": user_name, "account": None}

    # Greet and show initial prompt counter
    greet = f"Welcome to the Internet Chat Romm, {user_name}!\r\n\r\n"
    mySendAll(sock, greet.encode())

    cmd_count = 0
    prompt = f"<{user_name}:{cmd_count}> "
    mySendAll(sock, prompt.encode())

    # Command loop: read entire line per command
    try:
        while True:
            line = recv_line(sock)
            if line is None:
                print("Client disconnected")
                sock.close()
                break

            cmd = line.strip()
            if not cmd:
                cmd_count +=1   # Blank line, reprint prompt
                mySendAll(sock, f"<{user_name}:{cmd_count}> ".encode())
                continue

            # Built-in termination handed to guarantee cleanup
            low = cmd.lower()
            if low == 'quit' or low == 'exit':
                mySendAll(sock, goodbyeMsg.encode())
                break

            processCmd(user_name, sock, cmd)

            # Refresh displayed name in prompt in case that they changed it
            with online_lock:
                current = online_sessions.get(fileno)
                if current:
                    user_name = current["session_name"]

            # Next prompt
            cmd_count += 1
            mySendAll(sock, f"<{user_name}:{cmd_count}> ".encode())
    finally:
        # Cleanup on exit. Remove from oline dicts and release account locks if logged in
        with online_lock:
            sess = online_sessions.pop(fileno, None)
            if sess and sess["account"] is not None:
                # Remove from online_users
                online_users.pop(sess["account"], None)
        try:
            sock.close()
        except Exception:
            pass

s = socket()
h = gethostname()
print(sys.argv[0], sys.argv[1])

# was having issues with gethostname() and running via linprog - using localhost instead
# s.bind(('127.0.0.1', int(sys.argv[1])))
s.bind((h, int(sys.argv[1])))

s.listen(5)

while True:
    sock, addr = s.accept()
    print("Receive client connection from ", addr)
    p = threading.Thread(target=handleOneClient, args=(sock,), daemon=True)
    p.start()
