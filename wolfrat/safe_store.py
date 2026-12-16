"""One safe way to read and write WolfRAT's settings and state files.

Every settings / state file in the data folder (bans, map lists, ranks,
messages, sprees, weather, ...) goes through :func:`load` and :func:`save`.

load(path, label=..., expect=dict, default=...)
    * a missing file gives the defaults, silently (first start);
    * a file saved by Notepad "UTF-8 with BOM", "Unicode" (UTF-16) or "ANSI"
      is read as it is;
    * a file that is empty, cut short, not JSON or of the wrong kind is
      RENAMED to ``<name>.damaged-<date>-<time>`` (an older damaged copy is
      never overwritten), logged, and listed for the owner; the defaults are
      used for this run;
    * a file that cannot be opened at all (another program holds it, no
      permission) is left exactly where it is, and nothing is saved over it
      for the rest of the run.

save(path, data, label=...)
    * writes ``<name>.tmp`` (flushed to disk), keeps the previous good file
      as ``<name>.bak``, then swaps the new one in with ``os.replace`` (a
      crash or power cut mid-save leaves either the old or the new file,
      never half of one; a lost file is read back from the ``.bak``);
    * retries for half a second when the file is busy (OneDrive, antivirus);
    * skips the write when nothing changed;
    * never raises: returns False and logs once per distinct error;
    * a file that failed to load is NOT saved over until the owner has been
      shown the message (:func:`mark_shown`); a file that could not be opened
      at all is never saved over in that run;
    * a file changed on disk since WolfRAT read it (a second WolfRAT using the
      same folder, or a hand edit) is merged when the caller passes ``merge``;
      otherwise the other version is kept as ``<name>.other-<date>-<time>``
      before WolfRAT's own is written, and the owner is told.

pick(data, key, default, kind, lo=, hi=, choices=)
    one field, type-checked: a wrong value falls back to ITS OWN default and
    is logged; the other fields keep their values.

The owner is told through :func:`problems` / :func:`add_listener`; the window
shows them once, non-modally (``file_notice.py``).  Nothing here raises into
the caller.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Iterable, Optional

SAVE_RETRIES = 5            # file busy -> try again 100 ms later
READ_RETRIES = 5

OK = "ok"
MISSING = "missing"
DAMAGED = "damaged"          # read, but not usable: renamed aside
UNREADABLE = "unreadable"    # could not be opened at all: left in place

_UNSEEN = "unseen"           # damaged + kept aside: save waits for the owner's notice
_LOCKED = "locked"           # left in place (could not be opened / renamed): never saved over this run


@dataclass
class Problem:
    """One thing the owner should be told about a file."""
    label: str
    path: str
    kind: str                # "damaged" | "unreadable" | "other-copy" | "restored" | "value"
    message: str
    kept_as: Optional[str] = None
    when: float = field(default_factory=time.time)


@dataclass
class Loaded:
    data: Any
    status: str = OK
    kept_as: Optional[str] = None
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status in (OK, MISSING)


@dataclass
class _State:
    stamp: Optional[tuple] = None    # (mtime_ns, size) after our last load / save; None = no file then
    known: bool = False              # we have loaded or saved this path in this run
    text: Optional[str] = None       # the text last read / written
    base: Any = None                 # the data last read / written (for three-way merges)
    held: Optional[str] = None       # _UNSEEN / _LOCKED
    pending: Optional[tuple] = None  # (data, kwargs) waiting for the owner's notice
    errors: set = field(default_factory=set)
    other_kept: bool = False
    # A hash of the bytes last read / written: a change of the same size in
    # the same clock tick leaves the stamp as it was (review-1215 verify N-S12).
    digest: Optional[str] = None


_lock = threading.RLock()
_states: dict = {}
_path_locks: dict = {}           # one save at a time per file (verify C12)
_problems: list = []
_listeners: list = []
_shown = False
_logger: Optional[Callable[[str], None]] = None
_logged_once: set = set()


# --------------------------------------------------------------------- logging / owner
def _log(message: str) -> None:
    try:
        if _logger is not None:
            _logger(message)
            return
        from wolfrat.protocol import wire_log
        wire_log(message)
    except Exception:
        pass


def set_logger(logger: Optional[Callable[[str], None]]) -> None:
    """Send the helper's log lines somewhere else (tests); None = the wire log."""
    global _logger
    _logger = logger


def _log_once(key, message: str) -> None:
    with _lock:
        if key in _logged_once:
            return
        _logged_once.add(key)
    _log(message)


def problems() -> list:
    """Everything the owner should be told about, oldest first (copy)."""
    with _lock:
        return list(_problems)


def add_listener(callback: Callable[[Problem], None]) -> None:
    """``callback(problem)`` for every problem reported from now on."""
    with _lock:
        _listeners.append(callback)


def remove_listener(callback) -> None:
    with _lock:
        if callback in _listeners:
            _listeners.remove(callback)


def _report(problem: Problem) -> None:
    with _lock:
        _problems.append(problem)
        listeners = list(_listeners)
    _log("Settings file: " + problem.message)
    for callback in listeners:
        try:
            callback(problem)
        except Exception:
            pass


def report_value(label: str, path, message: str) -> None:
    """A page reports a value it had to replace (shown with the file problems)."""
    _report(Problem(label, str(path), "value", message))


def mark_shown() -> None:
    """The owner has been shown the file messages: held saves may go ahead now.

    A file that could not be opened at all stays held for the whole run."""
    global _shown
    with _lock:
        _shown = True
        waiting = [(p, s.pending) for p, s in _states.items() if s.held == _UNSEEN]
        for path, _ in waiting:
            _states[path].held = None
            _states[path].pending = None
    for path, pending in waiting:
        if pending is not None:
            data, kwargs = pending
            save(path, data, **kwargs)


def reset() -> None:
    """Forget everything (tests; a fresh run)."""
    global _shown, _logger
    with _lock:
        _states.clear()
        _problems.clear()
        _listeners.clear()
        _logged_once.clear()
        _shown = False
        _logger = None


def is_held(path) -> bool:
    with _lock:
        state = _states.get(_key(path))
        return bool(state and state.held)


def is_locked(path) -> bool:
    """True while a file that could not be opened is protected from saves."""
    with _lock:
        state = _states.get(_key(path))
        return bool(state and state.held == _LOCKED)


# --------------------------------------------------------------------- helpers
def _key(path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _path_lock(key: str):
    with _lock:
        lock = _path_locks.get(key)
        if lock is None:
            lock = _path_locks[key] = threading.RLock()
        return lock


def _digest(raw: bytes) -> str:
    return hashlib.sha1(raw).hexdigest()


def _disk_changed(path: str, state: "_State", now_stamp) -> bool:
    """The file is not what WolfRAT last read or wrote."""
    if not state.known:
        return False
    if now_stamp != state.stamp:
        return True
    if now_stamp is None or state.digest is None:
        return False
    raw, error = _read(path)
    return raw is not None and error is None and _digest(raw) != state.digest


def _stamp(path: str) -> Optional[tuple]:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_mtime_ns, st.st_size)


def _date() -> str:
    return time.strftime("%Y%m%d-%H%M%S")


def _free_name(path: str, tag: str) -> str:
    """``<path>.<tag>-<date>``, never the name of a file that is already there."""
    base = f"{path}.{tag}-{_date()}"
    candidate, n = base, 2
    while os.path.exists(candidate):
        candidate = f"{base}-{n}"
        n += 1
    return candidate


def decode(raw: bytes) -> str:
    """Text of a settings file whatever Notepad saved it as."""
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        return raw.decode("cp1252", errors="replace")   # Notepad "ANSI"


def _fresh(default):
    if callable(default):
        return default()
    return copy.deepcopy(default)


def _kind_name(expect) -> str:
    names = {dict: "a group of settings", list: "a list"}
    if isinstance(expect, tuple):
        return " or ".join(names.get(e, e.__name__) for e in expect)
    return names.get(expect, getattr(expect, "__name__", str(expect)))


def _read(path: str):
    """(raw bytes | None if missing, OSError | None)."""
    last = None
    for attempt in range(READ_RETRIES):
        try:
            with open(path, "rb") as handle:
                return handle.read(), None
        except FileNotFoundError:
            return None, None
        except PermissionError as exc:      # busy for a moment: OneDrive, antivirus
            last = exc
            time.sleep(0.1)
        except OSError as exc:
            return None, exc
    return None, last


# --------------------------------------------------------------------- load
def load(path, *, label: str, expect=dict, default=None,
         check: Optional[Callable[[Any], Any]] = None) -> Loaded:
    """Read one settings file.  ``default`` is a value or a factory; the
    default default is an empty dict.  ``check(data)`` may raise to say the
    contents are unusable, or return the value to use instead."""
    path = str(path)
    key = _key(path)
    if default is None:
        kinds = expect if isinstance(expect, tuple) else (expect,)
        default = dict if dict in kinds else (list if list in kinds else None)
    raw, error = _read(path)
    if raw is None and error is None and os.path.exists(path + ".bak") and not os.path.exists(path):
        # A save was cut off between keeping the .bak and swapping the new
        # file in: the .bak IS the last good file.
        raw_bak, _ = _read(path + ".bak")
        if raw_bak is not None:
            try:
                data = json.loads(decode(raw_bak))
                if expect is None or isinstance(data, expect):
                    if check is not None:
                        data = _checked(check, data)
                    with _lock:
                        old = _states.get(key)
                        aside = old is not None and old.held in (_UNSEEN, _LOCKED)
                        if aside:
                            # Set aside earlier this run (it is missing because
                            # WolfRAT moved it): keep the hold and say nothing
                            # new (review-1215 verify C11).
                            old.base = copy.deepcopy(data)
                        else:
                            _states[key] = _State(stamp=None, known=True, text=None,
                                                  base=copy.deepcopy(data))
                    if not aside:
                        _report(Problem(label, path, "restored",
                                        f"{label} ({os.path.basename(path)}) was missing; WolfRAT "
                                        f"read the last good copy ({os.path.basename(path)}.bak) "
                                        f"instead."))
                    return Loaded(data, OK)
            except Exception:
                pass
    if raw is None and error is None:
        with _lock:
            old = _states.get(key)
            fresh = _State(stamp=None, known=True)
            if old is not None and old.held == _UNSEEN:
                # Read again after it was set aside this run: still waiting for
                # the owner's message, and so is anything already queued.
                fresh.held, fresh.pending = old.held, old.pending
            _states[key] = fresh
        return Loaded(_fresh(default), MISSING)
    if error is not None:
        message = (f"{label} ({os.path.basename(path)}) could not be opened ({error}). "
                   f"WolfRAT is using the defaults for now and will not save over the file; "
                   f"close whatever has it open and restart WolfRAT.")
        with _lock:
            _states[key] = _State(stamp=_stamp(path), known=True, held=_LOCKED)
        _report(Problem(label, path, "unreadable", message))
        return Loaded(_fresh(default), UNREADABLE, None, message)
    reason = None
    data = None
    try:
        text = decode(raw)
        if not text.strip():
            reason = "the file is empty"
        else:
            data = json.loads(text)
            if expect is not None and not isinstance(data, expect):
                reason = f"it holds {type(data).__name__}, not {_kind_name(expect)}"
            elif check is not None:
                data = _checked(check, data)
    except Exception as exc:     # cut short, not JSON, a check that failed
        reason = f"it is not complete or not readable ({type(exc).__name__}: {exc})"
        text = None
    if reason is None:
        with _lock:
            _states[key] = _State(stamp=_stamp(path), known=True, text=text,
                                  base=copy.deepcopy(data), digest=_digest(raw))
        return Loaded(data, OK)
    return _damaged(path, label, reason, default, expect, check)


def _checked(check, data):
    result = check(data)
    return data if result is None else result


def _from_bak(path: str, expect, check):
    """The data in ``<path>.bak`` if it is usable, else None."""
    raw, error = _read(path + ".bak")
    if raw is None or error is not None:
        return None
    try:
        data = json.loads(decode(raw))
        if expect is not None and not isinstance(data, expect):
            return None
        if check is not None:
            data = _checked(check, data)
        return data
    except Exception:
        return None


def _damaged(path: str, label: str, reason: str, default, expect=None, check=None) -> Loaded:
    key = _key(path)
    kept = _free_name(path, "damaged")
    try:
        os.replace(path, kept)
    except OSError as exc:
        message = (f"{label} ({os.path.basename(path)}) could not be read ({reason}), and could not "
                   f"be put aside ({exc}). WolfRAT is using the defaults for now and will NOT save "
                   f"over the file; fix or remove it and restart WolfRAT.")
        with _lock:
            _states[key] = _State(stamp=_stamp(path), known=True, held=_LOCKED)
        _report(Problem(label, path, "damaged", message))
        return Loaded(_fresh(default), DAMAGED, None, message)
    backup = None if expect is _NO_BAK else _from_bak(path, expect, check)
    if backup is not None:
        message = (f"{label} could not be read ({reason}). WolfRAT used the last good copy "
                   f"({os.path.basename(path)}.bak) instead. The unreadable file was kept as "
                   f"{os.path.basename(kept)} in the WolfRAT folder; nothing was saved over it.")
        data = backup
    else:
        message = (f"{label} could not be read ({reason}). WolfRAT started with the defaults for it. "
                   f"Your file was kept as {os.path.basename(kept)} in the WolfRAT folder; "
                   f"nothing was saved over it.")
        data = _fresh(default)
    with _lock:
        _states[key] = _State(stamp=None, known=True, held=None if _shown else _UNSEEN,
                              base=copy.deepcopy(data) if backup is not None else None)
    _report(Problem(label, path, "damaged", message, kept_as=kept))
    return Loaded(data, DAMAGED, kept, message)


def set_aside(path, *, label: str, reason: str, default=None) -> Loaded:
    """A page found the contents unusable after reading them: keep the file
    as ``.damaged-<date>``, tell the owner, hold saves (as :func:`load` does).
    No ``.bak`` fallback here: the page decided the data is not usable."""
    return _damaged(str(path), label, reason, default if default is not None else dict,
                    expect=_NO_BAK, check=None)


_NO_BAK = object()


def keep_copy(path, tag: str = "damaged") -> Optional[str]:
    """Copy the file as it is now to ``<name>.<tag>-<date>`` (never over an
    older copy) and leave it in place: for a page that drops only the bad
    entries of a file.  The copy's path, or None if it could not be made."""
    path = str(path)
    kept = _free_name(path, tag)
    try:
        import shutil
        shutil.copy2(path, kept)
    except OSError:
        return None
    return kept


def load_data(path, **kwargs):
    """Like :func:`load`, the data only."""
    return load(path, **kwargs).data


def peek(path) -> Optional[Any]:
    """Read a file as it is now, quietly (no rename, no report); None if unusable."""
    raw, error = _read(str(path))
    if raw is None or error is not None:
        return None
    try:
        return json.loads(decode(raw))
    except Exception:
        return None


def changed_on_disk(path) -> bool:
    """True when the file is not what WolfRAT last read or wrote (another copy
    or a hand edit changed it)."""
    path = str(path)
    with _lock:
        state = _states.get(_key(path))
        if state is None or not state.known:
            return False
        return _disk_changed(path, state, _stamp(path))


# --------------------------------------------------------------------- save
def save(path, data, *, label: str, indent: Optional[int] = 2,
         merge: Optional[Callable[[Any, Any, Any], Any]] = None,
         adopt: Optional[Callable[[Any], None]] = None,
         ensure_ascii: bool = True, backup: bool = True) -> bool:
    """Write ``data`` as JSON safely.  True = written (or nothing to write,
    or waiting for the owner's notice); False = not written (logged).

    ``merge(base, disk, ours)`` is called when the file changed on disk since
    WolfRAT last read / wrote it; its result is written, and ``adopt(result)``
    lets the caller take the other copy's changes into memory."""
    path = str(path)
    with _path_lock(_key(path)):
        return _save(path, data, label=label, indent=indent, merge=merge, adopt=adopt,
                     ensure_ascii=ensure_ascii, backup=backup)


def _save(path, data, *, label, indent, merge, adopt, ensure_ascii, backup) -> bool:
    key = _key(path)
    kwargs = dict(label=label, indent=indent, merge=merge, adopt=adopt,
                  ensure_ascii=ensure_ascii, backup=backup)
    with _lock:
        state = _states.setdefault(key, _State())
        if state.held == _LOCKED:
            pass
        elif state.held == _UNSEEN:
            state.pending = (copy.deepcopy(data), kwargs)
    if state.held == _LOCKED:
        _log_once(("held", key), f"Settings file: {label} not saved: the file on disk could not be "
                                 f"read at start, so WolfRAT will not write over it until it is restarted.")
        return False
    if state.held == _UNSEEN:
        _log_once(("unseen", key), f"Settings file: {label}: saving waits until the message about the "
                                   f"damaged file has been shown.")
        return True
    try:
        text = json.dumps(data, indent=indent, ensure_ascii=ensure_ascii)
    except (TypeError, ValueError) as exc:
        _error_once(state, label, f"could not be saved ({exc})")
        return False
    now_stamp = _stamp(path)
    disk_changed = _disk_changed(path, state, now_stamp)
    if not disk_changed and text == state.text and now_stamp is not None:
        return True                                   # nothing changed
    if disk_changed and now_stamp is not None:
        text, data = _other_copy(path, label, state, data, text, merge, adopt, indent, ensure_ascii)
        if text is None:
            return False
    ok = _write(path, text, label, state, backup=backup and now_stamp is not None)
    if ok:
        with _lock:
            state.known = True
            state.text = text
            state.stamp = _stamp(path)
            state.digest = _digest(text.encode("utf-8"))
            state.base = copy.deepcopy(data)
            state.errors.clear()
    return ok


def _other_copy(path, label, state, data, text, merge, adopt, indent, ensure_ascii):
    """The file changed under us: merge, or keep the other version aside."""
    disk = peek(path)
    if merge is not None and disk is not None:
        try:
            merged = merge(state.base, disk, data)
            merged_text = json.dumps(merged, indent=indent, ensure_ascii=ensure_ascii)
        except Exception as exc:
            _log(f"Settings file: {label}: could not merge the other copy's changes ({exc}).")
        else:
            _log_once(("merged", _key(path)),
                      f"Settings file: {label} was changed by another WolfRAT (or by hand) since this one "
                      f"read it; both sets of changes were kept.")
            if adopt is not None and merged != data:
                try:
                    adopt(copy.deepcopy(merged))
                except Exception as exc:
                    _log(f"Settings file: {label}: could not take the other copy's changes in ({exc}).")
            return merged_text, merged
    if not state.other_kept:
        kept = _free_name(path, "other")
        try:
            import shutil
            shutil.copy2(path, kept)
        except OSError as exc:
            _error_once(state, label, f"was changed by another program and that version could not be "
                                      f"kept ({exc}); not saved")
            return None, None
        state.other_kept = True
        _report(Problem(label, path, "other-copy",
                        f"{label} was changed by another WolfRAT (or by hand) while this one was running. "
                        f"That version was kept as {os.path.basename(kept)}; this WolfRAT's settings were "
                        f"saved.", kept_as=kept))
    return text, data


def _error_once(state: _State, label: str, what: str) -> None:
    if what in state.errors:
        return
    state.errors.add(what)
    _log(f"Settings file: {label} {what}.")


def _write(path: str, text: str, label: str, state: _State, *, backup: bool) -> bool:
    folder = os.path.dirname(path) or "."
    tmp = path + ".tmp"
    try:
        os.makedirs(folder, exist_ok=True)
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
    except OSError as exc:
        _error_once(state, label, f"could not be saved ({exc})")
        _remove(tmp)
        return False
    if backup:
        _keep_bak(path)
    if not _retry(lambda: os.replace(tmp, path)):
        _remove(tmp)
        if backup:
            # The .bak may be a hard link of the file that is still in place:
            # make it a copy of its own, or a writer that changes the file in
            # place would change the .bak too (review-1215 verify N-S10).
            _keep_bak(path, link=False)
        _error_once(state, label, "could not be saved (the file is busy: another program has it open)")
        return False
    return True


def _keep_bak(path: str, *, link: bool = True) -> None:
    """``<path>.bak`` = the file as it is now (the last good one), with no
    moment where ``path`` itself is missing: a hard link, else a copy."""
    bak = path + ".bak"
    part = bak + ".tmp"
    _remove(part)
    try:
        if not link:
            raise OSError("a copy of its own")
        os.link(path, part)
    except OSError:
        try:
            import shutil
            shutil.copyfile(path, part)
        except OSError:
            _remove(part)
            return
    if not _retry(lambda: os.replace(part, bak)):
        _remove(part)


def _retry(action) -> bool:
    for attempt in range(SAVE_RETRIES):
        try:
            action()
            return True
        except FileNotFoundError:
            return False
        except PermissionError:
            if attempt == SAVE_RETRIES - 1:
                return False
            time.sleep(0.1)
        except OSError:
            return False
    return False


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def save_text(path, text: str, *, label: str) -> bool:
    """A plain text file (not JSON), written the same safe way."""
    path = str(path)
    with _path_lock(_key(path)):
        with _lock:
            state = _states.setdefault(_key(path), _State())
        if state.held:
            return False
        ok = _write(path, text, label, state, backup=False)
        if ok:
            with _lock:
                state.known, state.text, state.stamp = True, None, _stamp(path)
                state.digest = _digest(text.encode("utf-8"))
        return ok


# --------------------------------------------------------------------- merging
def merge3(base, disk, ours, *, list_key: Optional[Callable[[Any], Any]] = None):
    """Three-way merge: what this copy changed since ``base`` wins, what the
    other copy changed is kept.  Dicts merge key by key; lists merge item by
    item when ``list_key`` names each item (else whole-list: ours if changed)."""
    if isinstance(base, dict) and isinstance(disk, dict) and isinstance(ours, dict):
        out = {}
        for k in list(ours.keys()) + [k for k in disk.keys() if k not in ours]:
            b, d, o = base.get(k, _NONE), disk.get(k, _NONE), ours.get(k, _NONE)
            if o is _NONE:
                if b is _NONE:
                    out[k] = d                 # added by the other copy
                elif d != b:
                    out[k] = d                 # we removed it, they changed it: keep theirs
                continue                       # removed by us
            if d is _NONE:
                if b is not _NONE and o == b:
                    continue                   # removed by the other copy, untouched by us
                out[k] = o
                continue
            if b is _NONE:
                b = {} if isinstance(o, dict) and isinstance(d, dict) else None
            out[k] = merge3(b, d, o, list_key=list_key)
        return out
    if list_key is not None and isinstance(disk, list) and isinstance(ours, list):
        return merge_lists(base if isinstance(base, list) else [], disk, ours, list_key)
    if ours == base:
        return disk
    return ours


class _Missing:
    def __repr__(self):
        return "<missing>"


_NONE = _Missing()


def merge_lists(base: list, disk: list, ours: list, key: Callable[[Any], Any]) -> list:
    """Keyed three-way merge of two lists of records (bans, links, rules)."""
    def keyed(items):
        out = {}
        for item in items:
            try:
                out.setdefault(key(item), item)
            except Exception:
                pass
        return out
    b, d, o = keyed(base), keyed(disk), keyed(ours)
    result = []
    seen = set()
    for item in ours:
        try:
            k = key(item)
        except Exception:
            result.append(item)
            continue
        if k in seen:
            continue
        seen.add(k)
        if k not in d and k in b and b[k] == item:
            continue                           # the other copy removed it, we did not touch it
        if k in d and k in b and item == b[k]:
            result.append(d[k])                # only the other copy changed it
        else:
            result.append(item)
    for item in disk:
        try:
            k = key(item)
        except Exception:
            continue
        if k in seen:
            continue
        seen.add(k)
        if k in b and k not in o:
            continue                           # we removed it
        result.append(item)
    return result


# --------------------------------------------------------------------- fields
_KINDS = {"bool": bool, "int": int, "float": float, "str": str, "list": list, "dict": dict}


def pick(data, key, default, kind=None, *, lo=None, hi=None, choices: Optional[Iterable] = None,
         label: str = "", log: bool = True):
    """``data[key]`` if it is the right kind (and in range / one of ``choices``),
    else ``default`` with one log line.  ``kind`` defaults to the default's type.

    bool must be a real true / false; an int must not be a bool (a whole float
    such as 3.0 is accepted as 3); a float accepts an int; numbers are clamped
    to ``lo`` .. ``hi``."""
    if not isinstance(data, dict) or key not in data:
        return default
    value = data[key]
    if kind is None:
        kind = type(default) if default is not None else None
    if isinstance(kind, str):
        kind = _KINDS[kind]
    good, value = _coerce(value, kind)
    if good and choices is not None and value not in set(choices):
        good = False
    if not good:
        if log:
            _log_once(("pick", label, key, repr(data.get(key))[:60]),
                      f"Settings file: {label or 'a setting'}: '{key}' had a value WolfRAT can't use "
                      f"({repr(data.get(key))[:60]}); using {default!r} for it.")
        return copy.deepcopy(default)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if lo is not None and value < lo:
            value = lo
        if hi is not None and value > hi:
            value = hi
    return value


def _coerce(value, kind):
    if kind is None:
        return True, value
    if kind is bool:
        return isinstance(value, bool), value
    if kind is int:
        if isinstance(value, bool):
            return False, value
        if isinstance(value, int):
            return True, value
        if isinstance(value, float) and value.is_integer():
            return True, int(value)
        return False, value
    if kind is float:
        if isinstance(value, bool):
            return False, value
        if isinstance(value, (int, float)):
            return value == value, float(value)    # NaN is not a setting
        return False, value
    if isinstance(kind, tuple):
        return isinstance(value, kind), value
    return isinstance(value, kind), value


def str_list(value, *, default=None) -> list:
    """A list of strings out of ``value``; anything else is dropped."""
    if not isinstance(value, list):
        return list(default or [])
    return [v for v in value if isinstance(v, str)]
