"""Plain words for a failed admin login, and a check of the server's
admin.cfg / game.cfg when the game server is on this PC.

Dale, 2026-12-17: "to a new user it fails silent and they have no idea what's
going on".  Before this, every failure was one line in the wire log
('target machine actively refused it', 'retail server closed with 8 bytes
outstanding') and WolfRAT kept retrying.

How the server behaves (every rule below has its source; Kong =
wolfrat-vault/Jointops.exe.kong.c, "live exe" = capstone on the TAC server's
Jointops.exe, sha 19850323, 2026-12-17):

- Nothing listening on the port (WinError 10061): the server opens the admin
  port only for a nonzero ``remote_admin_port`` (Kong L173805-173806,
  Game_InitSubsystems @0x4A72C7), which defaults to 0 = off (OpenNova docs
  net/novaworld-net-re.md 'Wire protocol - the client view').  The game.cfg
  line is matched without regard to capitals and its value is the THIRD word
  (Kong L315391-315393: ``stricmp(tokens[1], "remote_admin_port")`` then
  ``atol(tokens[3])``; tokens[0] is the count), so ``remote_admin_port 4010``
  without the '=' reads 0.  The port is a 16-bit number (Listen @0x406E00).
- A wrong address: AcceptConnection @0x405580 closes the socket BEFORE it
  sends the 33-byte challenge when the caller's address matches no
  ``ip_restrict`` pattern (Kong L39864-39930, log line 'New connection blocked
  - invalid IP').  The stock admin.cfg has no users and
  ``ip_restrict = 192.168.*`` (OpenNova docs), so 127.0.0.1 is blocked.
- A wrong user name / password: HandleLogin @0x405870 returns 0,
  ProcessClientData @0x406EC0 passes that on in eax (0x406F37 uses ecx) and
  ProcessFrame closes the socket at once (live exe 0x406FCC test eax,eax ->
  0x406FD3 call DisconnectClient @0x402CB0 = closesocket).  NOT silence:
  WolfRAT 2.10.45 waited 15 s for a timeout that never came.
- admin.cfg is read once, when the server starts (Kong L173804 is the only
  caller of CAdminServer_LoadConfig @0x406D80): a change needs a restart.
- The file is read line by line (File_ParseASCIIFileWithCallback @0x53D980:
  fgets, the newline cut, a line whose first word starts with '/' skipped) and
  split by Terrain_TokenizeConfigLine @0x53D2F0-ish (Kong L301089): leading
  spaces / tabs skipped, words split on space, comma and tab, '"' toggles a
  quote and ends a word, '//' or ';' outside quotes ends the line, at most 30
  words, 1000 characters.  AdminConfigFile_ParseLine @0x405490: a first word
  of exactly ``ip_restrict`` (case-sensitive strcmp) adds word 3 as an address
  pattern; every other line is a user NAME PASSWORD RIGHTS, RIGHTS read by
  strtoul(.., 16).
- Login (HandleLogin): the typed name and password are cut to 31 characters
  (bytes 31 and 63 set to NUL); the FIRST user whose name is a
  case-insensitive prefix of the typed name is taken, and only that user's
  password is compared, case-sensitive, over the stored password's length.
- Rights (live exe 0x406833-0x406A6D): GET 1, SET 2, MISSION 4, PLAYER 8,
  WEAPON 0x10, CMD 0x20, GOTO / CHAT / ADMINUSER / BANLIST 0x40.  WolfRAT
  needs 7F.  A command the user may not use, or any unknown word, is answered
  ``USAGE - [QUIT | ...]`` listing the user's rights; that list names bit 0x40
  'GOTO' and bit 0x80 'CHAT' (Kong L40760-40790: a retail mislabel, CHAT is
  really gated on 0x40).
- ip_restrict matching (AcceptConnection, OpenNova docs 'the whitelist
  match'): the pattern is split on '.', word i compared with octet i as
  ``(u8)atol(word)``; a word starting with '*' accepts the rest, running out of
  words accepts; a pattern of 16 or more characters overruns a 16-byte buffer.
"""
from __future__ import annotations

import os
import socket
from dataclasses import dataclass, field
from typing import Callable, Iterable, Optional

# ---------------------------------------------------------------- kinds
NO_LISTENER = "no_listener"        # WinError 10061: nothing takes admin connections there
IP_BLOCKED = "ip_blocked"          # closed before the challenge: ip_restrict
WRONG_LOGIN = "wrong_login"        # closed after the login: name / password
BAD_CREDENTIAL = "bad_credential"  # a name / password the game can never take
NO_ANSWER = "no_answer"            # timed out (busy server, firewall, wrong address)
NOT_FOUND = "not_found"            # the address does not resolve
OTHER = "other"

# Failures retrying cannot fix: the Server tab stops auto-reconnect for these.
STOP_KINDS = frozenset({IP_BLOCKED, WRONG_LOGIN, BAD_CREDENTIAL})

FULL_RIGHTS = 0x7F
RIGHT_BITS = (
    (0x01, "GET", "read the server's state and settings"),
    (0x02, "SET", "change server settings"),
    (0x04, "MISSION", "the map list and map changes"),
    (0x08, "PLAYER", "the player list, kick, ban, swap"),
    (0x10, "WEAPON", "weapon rules"),
    (0x20, "CMD", "in-game commands"),
    (0x40, "CHAT", "chat (read and send) and GOTO"),
)
# The word the server's USAGE list prints for each bit WolfRAT needs (0x40
# is printed as GOTO, see the module docstring).
USAGE_WORD = {0x01: "GET", 0x02: "SET", 0x04: "MISSION", 0x08: "PLAYER",
              0x10: "WEAPON", 0x20: "CMD", 0x40: "GOTO"}

MAX_FIELD = 31            # HandleLogin NULs bytes 31 and 63


@dataclass(frozen=True)
class Finding:
    """One thing wrong (or worth knowing) in a server file."""
    file: str             # "admin.cfg" / "game.cfg"
    line: int             # 1-based; 0 = the whole file
    text: str
    problem: bool = True  # False = only worth knowing

    def render(self) -> str:
        where = f"{self.file} line {self.line}" if self.line else self.file
        return f"{where}: {self.text}"


@dataclass
class Diagnosis:
    kind: str
    status: str                   # short, for the status line
    detail: str                   # plain words, for the help box / pop-up
    findings: list = field(default_factory=list)
    folder: str = ""              # the server folder whose files were read

    def text(self) -> str:
        parts = [self.detail]
        if self.findings:
            parts.append("")
            if self.folder:
                parts.append(f"What WolfRAT found in {self.folder}:")
            parts.extend("- " + f.render() for f in self.findings)
        return "\n".join(parts)


# ---------------------------------------------------------------- the server's own reading
def tokenize(line: str) -> list:
    """Terrain_TokenizeConfigLine, word for word (see the module docstring)."""
    return _tokenize(line)[0]


def _tokenize(line: str):
    """(words, cut_by_comment, comma_used, cut_glued) for one line."""
    i = 0
    while i < len(line) and line[i] in " \t":
        i += 1
    text = line[i:i + 1000]
    words: list = []
    current: Optional[list] = None
    in_quote = False
    expect = True
    cut = False
    comma = False
    glued = False
    n = len(text)
    k = 0
    while k < n:
        ch = text[k]
        if (ch == "/" and not in_quote and k + 1 < n and text[k + 1] == "/") or (
                ch == ";" and not in_quote):
            cut = True
            glued = not expect          # the marker sits right after a word
            break
        if ch in " ,\t" and not in_quote:
            if ch == ",":
                comma = True
            current = None
            expect = True
        elif ch == '"':
            in_quote = not in_quote
            current = None
            expect = True
        else:
            if expect:
                current = []
                words.append(current)
            current.append(ch)
            expect = False
        if len(words) >= 30:
            # The 30th word runs to the end of the line (no more NULs written).
            if current is not None:
                current.extend(text[k + 1:])
            break
        k += 1
    return ["".join(w) for w in words], cut, comma, glued


def read_cfg_lines(text: str):
    """[(line number, raw line, words)] for every line the server reads
    (fgets + the '\\n' cut; a first word starting with '/' is skipped)."""
    out = []
    # The CRT reads in text mode: CR LF -> LF.
    for number, raw in enumerate(text.replace("\r\n", "\n").split("\n"), start=1):
        words = tokenize(raw)
        if not words or words[0].startswith("/"):
            continue
        out.append((number, raw, words))
    return out


def strtoul16(text: str) -> int:
    """MSVC strtoul(text, NULL, 16) as a 32-bit value."""
    s = text.lstrip(" \t\r\n\v\f")
    negative = False
    if s[:1] in "+-" and s:
        negative = s[0] == "-"
        s = s[1:]
    if s[:2].lower() == "0x":
        s = s[2:]
    value = 0
    any_digit = False
    for ch in s:
        if ch in "0123456789abcdefABCDEF":
            value = value * 16 + int(ch, 16)
            any_digit = True
        else:
            break
    if not any_digit:
        return 0
    if value > 0xFFFFFFFF:
        value = 0xFFFFFFFF
    if negative:
        value = (-value) & 0xFFFFFFFF
    return value


def atol(text: str) -> int:
    """MSVC atol: optional spaces and sign, digits up to the first other."""
    s = text.lstrip(" \t\r\n\v\f")
    sign = 1
    if s[:1] in ("+", "-") and s:
        sign = -1 if s[0] == "-" else 1
        s = s[1:]
    digits = ""
    for ch in s:
        if ch.isdigit() and ch.isascii():
            digits += ch
        else:
            break
    if not digits:
        return 0
    return max(-2**31, min(2**31 - 1, sign * int(digits)))


def ip_allowed(pattern: str, ip: str) -> bool:
    """AcceptConnection's match of one ip_restrict pattern against an address."""
    try:
        octets = [int(x) for x in ip.split(".")]
        if len(octets) != 4:
            return False
    except ValueError:
        return False
    # strtok skips empty words; a fifth word's shift wraps to octet 0 again.
    for index, word in enumerate([w for w in pattern.split(".") if w != ""]):
        if word.startswith("*"):
            return True
        if (atol(word) & 0xFF) != octets[index % 4]:
            return False
    return True


# ---------------------------------------------------------------- admin.cfg
@dataclass
class AdminUser:
    line: int
    name: str
    password: str
    rights_word: str
    rights: int
    words: int


@dataclass
class AdminCfg:
    users: list
    patterns: list            # [(line, pattern)]
    findings: list


def missing_rights(rights: int) -> list:
    return [(bit, name, what) for bit, name, what in RIGHT_BITS if not rights & bit]


def _rights_words(missing) -> str:
    return ", ".join(f"{name} ({what})" for _bit, name, what in missing)


def check_admin_cfg(text: str, *, username: Optional[str] = None,
                    password: Optional[str] = None,
                    our_ip: Optional[str] = None) -> AdminCfg:
    """Read admin.cfg as the server does and list what is wrong with it.
    A password is never put in a finding."""
    findings: list = []
    users: list = []
    patterns: list = []
    lines = text.replace("\r\n", "\n").split("\n")
    for number, raw in enumerate(lines, start=1):
        words, cut, comma, glued = _tokenize(raw)
        if not words or words[0].startswith("/"):
            continue
        first = words[0]
        if first == "ip_restrict":
            pattern = words[2] if len(words) > 2 else ""
            patterns.append((number, pattern))
            if pattern == "":
                findings.append(Finding("admin.cfg", number,
                    "this ip_restrict line has no address in the place the server reads "
                    "(it must be written ip_restrict = 1.2.3.4, with the '='), so it lets "
                    "EVERY address in."))
            elif len(pattern) >= 16:
                findings.append(Finding("admin.cfg", number,
                    "this address pattern is 16 characters or longer; the server copies "
                    "it into a 15-character space and can crash. Shorten it (192.168.* "
                    "style)."))
            continue
        if first.lower().startswith("ip_restrict"):
            findings.append(Finding("admin.cfg", number,
                f"'{_short(first)}' is not read as an address rule: the server takes this "
                "line as an admin user. Write it in small letters with spaces: "
                "ip_restrict = 127.0.0.1"))
        elif first.startswith("#") or first.startswith("["):
            findings.append(Finding("admin.cfg", number,
                f"'{first[0]}' does not start a note in admin.cfg (only // and ; do), so "
                f"the server reads this line as an admin user called '{_short(first)}'. "
                "Put // in front of notes."))
        name = first
        pw = words[1] if len(words) > 1 else ""
        rights_word = words[2] if len(words) > 2 else ""
        rights = strtoul16(rights_word)
        user = AdminUser(number, name, pw, rights_word, rights, len(words))
        users.append(user)
        if first.lower().startswith("ip_restrict") or first[:1] in "#[":
            continue
        if len(words) == 1:
            findings.append(Finding("admin.cfg", number,
                f"'{_short(name)}' has no password and no rights: the server lets any "
                "password in for this name, and then refuses every command. A user line is "
                "NAME PASSWORD 7F."))
        elif len(words) == 2:
            findings.append(Finding("admin.cfg", number,
                f"'{_short(name)}' has no rights after the password, so the server refuses "
                "every command this admin sends. Add 7F at the end of the line."))
        else:
            missing = missing_rights(rights)
            if missing:
                why = ""
                if rights_word.isdigit() and int(rights_word) & FULL_RIGHTS == FULL_RIGHTS:
                    why = (f" Rights are read as a hex number: '{rights_word}' is "
                           f"0x{rights:X}, not {rights_word}.")
                elif rights == 0:
                    why = f" '{_short(rights_word)}' is not a hex number, so it reads as 0."
                findings.append(Finding("admin.cfg", number,
                    f"'{_short(name)}' has rights {rights_word}, which leaves out: "
                    f"{_rights_words(missing)}.{why} Use 7F for everything WolfRAT does."))
        if len(name) > MAX_FIELD:
            findings.append(Finding("admin.cfg", number,
                f"the name '{_short(name)}' is longer than {MAX_FIELD} characters; the "
                f"server keeps only {MAX_FIELD} of what is typed, so this admin can never "
                "log in."))
        if len(pw) > MAX_FIELD:
            findings.append(Finding("admin.cfg", number,
                f"the password for '{_short(name)}' is longer than {MAX_FIELD} characters; "
                f"the server keeps only {MAX_FIELD} of what is typed, so it can never "
                "match."))
        if cut and glued and len(words) <= 3:
            findings.append(Finding("admin.cfg", number,
                "a ';' or '//' on this line ends it for the server: everything from there "
                "on is ignored. A password with ; or // in it must be put in double "
                "quotes.", problem=False))
        if comma:
            findings.append(Finding("admin.cfg", number,
                "a comma splits words in admin.cfg, the same as a space. A password with a "
                "comma in it must be put in double quotes.", problem=False))

    real = [u for u in users if not (u.name.lower().startswith("ip_restrict")
                                     or u.name[:1] in "#[")]
    # The first name that matches the start of the typed name is the only one tried.
    for later_index, later in enumerate(users):
        for earlier in users[:later_index]:
            if later.name[:MAX_FIELD].lower().startswith(earlier.name.lower()):
                if later in real:
                    findings.append(Finding("admin.cfg", later.line,
                        f"'{_short(later.name)}' can never log in: the server takes the "
                        f"first user whose name matches the start of what is typed, and "
                        f"'{_short(earlier.name)}' on line {earlier.line} comes first. "
                        "Give it a name that does not start with an earlier one, or move "
                        "it above."))
                break
    if not real:
        findings.append(Finding("admin.cfg", 0,
            "there are no admin users in this file, so nobody can log in. Add a line at "
            "the bottom: NAME PASSWORD 7F (for example: admin mypassword 7F), then "
            "restart the game server."))
    if patterns and our_ip:
        if not any(ip_allowed(p, our_ip) for _line, p in patterns):
            listed = ", ".join(p or "(empty)" for _line, p in patterns[:4])
            findings.append(Finding("admin.cfg", patterns[0][0],
                f"WolfRAT connects from {our_ip}, and no ip_restrict line lets that address "
                f"in (the lines allow: {listed}). Add the line: ip_restrict = {our_ip}"))
    if username is not None:
        findings.extend(_login_findings(users, username, password))
    return AdminCfg(users, patterns, findings)


def _login_findings(users, username: str, password: Optional[str]) -> list:
    typed = username[:MAX_FIELD]
    picked = None
    for user in users:
        if typed.lower().startswith(user.name.lower()):
            picked = user
            break
    if picked is None:
        names = [u.name for u in users if not u.name.lower().startswith("ip_restrict")]
        listed = ", ".join(f"'{_short(n)}'" for n in names[:5]) or "none"
        return [Finding("admin.cfg", 0,
            f"no admin user in this file matches the name '{_short(username)}' "
            f"(the names in it: {listed}). Names are not case sensitive.")]
    out = []
    if picked.name.lower() != typed.lower():
        out.append(Finding("admin.cfg", picked.line,
            f"the name you typed, '{_short(username)}', is matched to '{_short(picked.name)}' "
            "on this line (the server only needs the start of the name to match).",
            problem=False))
    if password is not None:
        typed_pw = password[:MAX_FIELD]
        if typed_pw.startswith(picked.password):
            out.append(Finding("admin.cfg", picked.line,
                f"the name and password you typed match '{_short(picked.name)}' on this line.",
                problem=False))
        elif typed_pw.lower().startswith(picked.password.lower()):
            out.append(Finding("admin.cfg", picked.line,
                f"the password for '{_short(picked.name)}' differs from what you typed only "
                "in capital letters. Passwords are case sensitive."))
        else:
            out.append(Finding("admin.cfg", picked.line,
                f"the password for '{_short(picked.name)}' on this line does not match the "
                "one you typed. Passwords are case sensitive."))
    return out


def _short(text: str, limit: int = 24) -> str:
    text = str(text)
    return text if len(text) <= limit else text[:limit - 3] + "..."


# ---------------------------------------------------------------- game.cfg
def check_game_cfg(text: str, port: Optional[int] = None):
    """(the admin port the server reads, findings).  None = no line (off)."""
    findings: list = []
    value: Optional[int] = None
    value_line = 0
    for number, _raw, words in read_cfg_lines(text):
        first = words[0]
        if first.lower() == "remote_admin_port":
            third = words[2] if len(words) > 2 else ""
            value = atol(third) & 0xFFFF
            value_line = number
            if len(words) < 3 or words[1] != "=":
                findings.append(Finding("game.cfg", number,
                    "this remote_admin_port line needs an '=' between the name and the "
                    "number (remote_admin_port = 4000). As written the server reads "
                    f"{value}" + (" = remote admin OFF." if value == 0 else ".")))
        elif first.lower().startswith("remote_admin_port"):
            findings.append(Finding("game.cfg", number,
                f"'{_short(first)}' is not read by the server: put spaces around the '=' "
                "(remote_admin_port = 4000)."))
    if value is None:
        findings.append(Finding("game.cfg", 0,
            "there is no remote_admin_port line, so remote admin is OFF. Add the line "
            "remote_admin_port = 4000 (any free port), save, and restart the game server."))
    elif value == 0:
        findings.append(Finding("game.cfg", value_line,
            "remote_admin_port is 0, so remote admin is OFF. Set a port (for example "
            "remote_admin_port = 4000), save, and restart the game server."))
    elif port is not None and value != port:
        findings.append(Finding("game.cfg", value_line,
            f"the server's admin port is {value}, but WolfRAT's Port box says {port}. "
            f"Set Port to {value}."))
    return value, findings


# ---------------------------------------------------------------- classify
def classify(error: BaseException) -> str:
    """The kind of one connect failure (see the module docstring)."""
    from .admin_session import (BadCredentialError, IpRestrictedError,
                                LoginRejectedError)
    if isinstance(error, IpRestrictedError):
        return IP_BLOCKED
    if isinstance(error, LoginRejectedError):
        return WRONG_LOGIN
    if isinstance(error, BadCredentialError):
        return BAD_CREDENTIAL
    if isinstance(error, ConnectionRefusedError) or getattr(error, "winerror", None) == 10061:
        return NO_LISTENER
    if isinstance(error, socket.gaierror) or getattr(error, "winerror", None) in (11001, 11004):
        return NOT_FOUND
    if isinstance(error, TimeoutError) or getattr(error, "winerror", None) == 10060:
        return NO_ANSWER
    return OTHER


def explain(kind: str, host: str, port: int, error_text: str = "",
            our_ip: Optional[str] = None) -> Diagnosis:
    """Plain words for one failure kind, without looking at any file."""
    restart = ("The server reads admin.cfg only when it starts: after changing it, "
               "restart the game server.")
    if kind == NO_LISTENER:
        return Diagnosis(kind, f"Nothing answers on port {port}",
            f"WolfRAT reached {host}, but nothing there takes admin connections on port "
            f"{port}. Usually one of these: the game server is not running (or is still "
            "starting up); the Port box does not match remote_admin_port in the server's "
            "game.cfg; or game.cfg has no remote_admin_port line (then remote admin is "
            "off).")
    if kind == IP_BLOCKED:
        who = our_ip or "this PC's address"
        add = f"ip_restrict = {our_ip}" if our_ip else "ip_restrict = <this PC's address>"
        stock = (" The stock admin.cfg allows only 192.168.* addresses, which blocks "
                 "127.0.0.1.") if (our_ip or "").startswith("127.") else ""
        return Diagnosis(kind, "This PC is not allowed in admin.cfg",
            f"The server closed the connection before the login. It does that only when "
            f"the address WolfRAT connects from ({who}) is not allowed by an ip_restrict "
            f"line in the server's admin.cfg. Add the line '{add}' to admin.cfg (or remove "
            f"the ip_restrict lines). {restart}{stock}")
    if kind == WRONG_LOGIN:
        return Diagnosis(kind, "Wrong user name or password",
            "The server refused this admin user name / password (it closes the connection "
            "on a wrong login). Check them against the admin's line in the server's "
            "admin.cfg: NAME PASSWORD RIGHTS. The name is not case sensitive; the password "
            f"is. {restart}")
    if kind == BAD_CREDENTIAL:
        return Diagnosis(kind, "User name or password can't work",
            f"{error_text} WolfRAT has not sent it.")
    if kind == NOT_FOUND:
        return Diagnosis(kind, "Server address not found",
            f"'{host}' is not an address WolfRAT can find. Check the Server Address box "
            "(for a server on this PC use 127.0.0.1).")
    if kind == NO_ANSWER:
        return Diagnosis(kind, "Server did not answer",
            f"Nothing came back from {host}:{port} in time. The server may be busy loading "
            "a map (WolfRAT tries again), or a firewall is in the way, or the address is "
            "wrong.")
    return Diagnosis(kind, "Not Connected", error_text or "The connection failed.")


# ---------------------------------------------------------------- this PC
def source_ip(host: str, port: int) -> Optional[str]:
    """The address a connection from this PC to host:port comes from, or None."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect((host, port or 9))
            return s.getsockname()[0]
    except OSError:
        return None


def is_this_pc(host: str, port: int) -> tuple:
    """(True when host is this PC, the address WolfRAT connects from)."""
    try:
        target = socket.gethostbyname(host)
    except OSError:
        return False, None
    ours = source_ip(target, port)
    if target.startswith("127."):
        return True, target if ours is None else ours
    return (ours is not None and ours == target), ours


def _server_like(name: str) -> bool:
    name = (name or "").lower()
    return name.endswith(".exe") and ("jointops" in name or "jotacserver" in name)


def find_server_folders(port: int, *, listening=None, processes=None, path_of=None,
                        wolfrat_folder: Optional[str] = None) -> list:
    """[(folder, pid or None, admin ports it listens on)] for game servers on this
    PC, the one listening on ``port`` first.  ``wolfrat_folder``: a server folder
    WolfRAT itself sits in (LIVESERVER\\WolfRAT) counts even when it is not running."""
    from . import server_process, single_instance
    listening = listening or server_process.listening_rows
    processes = processes or single_instance.process_list
    path_of = path_of or single_instance.exe_path_of
    try:
        rows = listening()
    except Exception:
        rows = []
    ports_of: dict = {}
    for _ip, lport, pid in rows:
        ports_of.setdefault(pid, set()).add(lport)
    found: list = []
    seen: set = set()

    def add(folder, pid):
        key = os.path.normcase(os.path.abspath(folder))
        if key in seen or not os.path.isfile(os.path.join(folder, "game.cfg")):
            return
        seen.add(key)
        found.append((folder, pid, sorted(ports_of.get(pid, ()))))

    for _ip, lport, pid in rows:
        if lport == port:
            exe = path_of(pid) or ""
            if _server_like(os.path.basename(exe)):
                add(os.path.dirname(exe), pid)
    try:
        procs = processes()
    except Exception:
        procs = []
    for pid, _parent, name in procs:
        if _server_like(name):
            exe = path_of(pid) or ""
            if exe:
                add(os.path.dirname(exe), pid)
    if wolfrat_folder:
        parent = os.path.dirname(os.path.abspath(wolfrat_folder))
        add(parent, None)
    return found


def _read(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as f:
            return f.read(256 * 1024).decode("latin-1")
    except OSError:
        return None


def diagnose(kind: str, host: str, port: int, username: str, password: str,
             error_text: str = "", *, wolfrat_folder: Optional[str] = None,
             finder: Optional[Callable] = None,
             started_at: Optional[Callable[[int], float]] = None) -> Diagnosis:
    """explain() plus, for a server on this PC, what its game.cfg / admin.cfg say.
    Never raises; reads files only (nothing is written, no password is shown)."""
    local, our_ip = False, None
    try:
        local, our_ip = is_this_pc(host, port)
    except Exception:
        pass
    diagnosis = explain(kind, host, port, error_text, our_ip if local else None)
    if not local or kind in (BAD_CREDENTIAL, NOT_FOUND):
        return diagnosis
    try:
        servers = (finder or find_server_folders)(port, wolfrat_folder=wolfrat_folder)
    except Exception:
        servers = []
    findings: list = []
    if kind == NO_LISTENER:
        running = [s for s in servers if s[1] is not None]
        if not running:
            findings.append(Finding("game server", 0,
                "no game server (Jointops.exe) is running on this PC right now."))
        for folder, pid, ports in running:
            if ports and port not in ports:
                findings.append(Finding("game server", 0,
                    f"the server in {folder} is running and takes admin connections on port "
                    f"{', '.join(map(str, ports))}, not {port}. Set Port to {ports[0]}."))
            elif not ports:
                findings.append(Finding("game server", 0,
                    f"the server in {folder} is running but takes no admin connections "
                    "(remote admin is off, or it is still starting up)."))
    if not servers:
        diagnosis.findings = findings
        return diagnosis
    folder, pid, _ports = servers[0]
    diagnosis.folder = folder
    game = _read(os.path.join(folder, "game.cfg"))
    if game is not None:
        value, game_findings = check_game_cfg(game, port)
        said = any(f.file == "game server" and f"on port {value}" in f.text
                   for f in findings)
        if said:            # 'running and takes admin connections on port X' says it already
            game_findings = [f for f in game_findings if "Set Port to" not in f.text]
        if kind == NO_LISTENER or any(f.problem for f in game_findings):
            findings.extend(game_findings)
    admin_path = os.path.join(folder, "admin.cfg")
    admin = _read(admin_path)
    if admin is None:
        if kind in (WRONG_LOGIN, IP_BLOCKED):
            findings.append(Finding("admin.cfg", 0,
                "there is no admin.cfg next to the server, so it has no admin users and "
                "nobody can log in. Make one with a line NAME PASSWORD 7F."))
    else:
        cfg = check_admin_cfg(admin, username=username if kind == WRONG_LOGIN else None,
                              password=password if kind == WRONG_LOGIN else None,
                              our_ip=our_ip)
        findings.extend(cfg.findings)
        if kind == WRONG_LOGIN and pid is not None and not any(
                f.problem for f in cfg.findings if f.file == "admin.cfg"):
            try:
                changed = os.path.getmtime(admin_path)
                start = (started_at or _process_started)(pid)
                if start and changed > start:
                    findings.append(Finding("admin.cfg", 0,
                        "this file was changed after the game server started. The server "
                        "still uses the admin.cfg it read at its start: restart it."))
            except Exception:
                pass
    diagnosis.findings = findings
    return diagnosis


def _process_started(pid: int) -> float:
    """Unix time the process started, 0 when unknown (FILETIME -> seconds)."""
    from . import single_instance
    filetime = single_instance.process_start_time(pid)
    if not filetime:
        return 0.0
    return filetime / 10_000_000 - 11644473600


# ---------------------------------------------------------------- rights check after login
def rights_from_usage(reply: str) -> Optional[int]:
    """The rights bits WolfRAT needs, read from a 'USAGE - [QUIT | GET ...]'
    reply; None when the reply is not that list."""
    text = (reply or "").strip()
    if not text.upper().startswith("USAGE") or "[" not in text:
        return None
    inner = text[text.index("[") + 1:].rstrip("]").upper()
    words = {w.strip() for w in inner.split("|")}
    if "QUIT" not in words:
        return None
    bits = 0
    for bit, word in USAGE_WORD.items():
        if word in words:
            bits |= bit
    return bits


def rights_warning(bits: int, username: str) -> Optional[str]:
    missing = missing_rights(bits)
    if not missing:
        return None
    return (f"Logged in, but the admin user '{_short(username)}' may not use: "
            f"{_rights_words(missing)}. WolfRAT needs all of them: in the server's "
            "admin.cfg set this admin's rights (the number after the password) to 7F, then "
            "restart the game server.")


def joined(items: Iterable[str]) -> str:
    return "\n".join(items)
