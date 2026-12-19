"""Local records shared by linked worktrees. Lock a stable file across atomic replacements."""
import json
import os
import tempfile
import time
from contextlib import contextmanager, suppress


class StateError(Exception):
    pass


@contextmanager
def locked(path):
    """The OS releases the lock on exit, including a crash. Never steal a slow writer's lock."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path + ".lock", "a+b") as f:
        deadline = time.monotonic() + 10
        while True:
            try:
                if os.name == "nt":
                    import msvcrt
                    f.seek(0)
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError as e:
                if time.monotonic() >= deadline:
                    raise StateError(f"cannot lock {path}: {e}") from e
                time.sleep(0.05)
        yield


def read(path, field, kind, *, shared=False):
    """None means first use. A missing initialized record needs recovery."""
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        if not isinstance(data, dict) or not isinstance(data.get(field), kind):
            raise ValueError(f"expected {field}")
        return data[field]
    except FileNotFoundError:
        if shared and os.path.exists(path + ".initialized"):
            raise StateError(f"missing {path}: restore from backup") from None
        return None
    except ValueError as e:
        raise StateError(f"invalid {path}: {e}") from e


def write(path, data, *, shared=False):
    f = tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=os.path.dirname(path), delete=False)
    try:
        with f:
            json.dump(data, f, indent=1)
            f.flush()
            os.fsync(f.fileno())
        os.replace(f.name, path)
    finally:
        if os.path.exists(f.name):
            os.unlink(f.name)
    if shared:
        with open(path + ".initialized", "a"):
            pass


def publish(path, write_content):
    """Publish a complete file only if its name is free. Concurrent writers never overwrite a record."""
    f = tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", mode="w", encoding="utf-8", delete=False)
    try:
        with f:
            write_content(f)
            f.flush()
            os.fsync(f.fileno())
        try:
            if os.name == "nt":
                os.rename(f.name, path)   # On Windows rename refuses to replace an existing file.
            else:
                os.link(f.name, path)
        except FileExistsError:
            return False
        return True
    finally:
        with suppress(OSError):
            os.unlink(f.name)
