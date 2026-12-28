"""The only door between this app and the NAS.

Everything the app learns about the system comes through one of the small
methods below. They only read. Tests and the demo replace this class with a
make-believe NAS, so the rest of the program never touches the real system by
accident.

Every method raises ``Unreadable`` when the answer could not be had. That is
different from "there is nothing there", and the app never mixes the two up.
"""

import os
import re
import signal
import subprocess
import threading
import time

MAX_BYTES = 4 * 1024 * 1024
PIECE = 64 * 1024
SAFE_PATH = "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"


class Unreadable(Exception):
    """The answer could not be had. ``why`` is a short code for the screen."""

    def __init__(self, why, detail=""):
        super().__init__(why if not detail else "%s: %s" % (why, detail))
        self.why = why
        self.detail = detail


def _why(error):
    if isinstance(error, PermissionError):
        return "not_allowed"
    if isinstance(error, FileNotFoundError):
        return "not_there"
    return "failed"


class Host:
    """Reads the real NAS."""

    def __init__(self, session_dir):
        # The ``tos`` command wants a folder for its session file. The app never
        # signs in, but without this the command would look into a home folder.
        self._env = {
            "PATH": SAFE_PATH,
            "LC_ALL": "C",
            "HOME": session_dir,
            "TOS_SESSION_DIR": session_dir,
            "SYSTEMD_COLORS": "0",
            "SYSTEMD_PAGER": "",
        }
        self._stuck = {}
        self._stuck_lock = threading.Lock()

    # -- time -----------------------------------------------------------------

    def now(self):
        return time.time()

    def monotonic(self):
        return time.monotonic()

    # -- files ----------------------------------------------------------------

    def read_text(self, path):
        """The text of a small file, read piece by piece.

        Linux gives nothing at all from /proc/sys to a program that asks for 4 MB
        or more at once, and the number of the present start is in there.
        """
        text = b""
        try:
            with open(path, "rb", buffering=0) as handle:
                while len(text) < MAX_BYTES:
                    piece = handle.read(PIECE)
                    if not piece:
                        break
                    text += piece
            return text.decode("utf-8", "replace")
        except OSError as error:
            raise Unreadable(_why(error), path) from None

    def names(self, path):
        return self._patiently("names:" + path, lambda: sorted(os.listdir(path)))

    def folders(self, path):
        """Names of the real folders directly inside ``path``, always clean text.

        Linux allows any bytes in a name, for example from an old computer with
        another alphabet. Bytes that are no text are written as ``\\xe9``.
        """

        def look():
            found = []
            with os.scandir(path) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            found.append(os.fsencode(entry.name).decode("utf-8", "backslashreplace"))
                    except OSError:
                        continue
            return sorted(found)

        return self._patiently("folders:" + path, look)

    def link_target(self, path):
        """Where a link points to, or None when ``path`` is not a link."""
        try:
            return os.readlink(path)
        except OSError as error:
            if isinstance(error, (PermissionError, FileNotFoundError)):
                raise Unreadable(_why(error), path) from None
            return None

    def folder_there(self, path):
        """True, False, or None when the NAS does not let us know."""
        try:
            self._patiently("stat:" + path, lambda: os.stat(path))
            return True
        except Unreadable as error:
            return False if error.why == "not_there" else None

    def owner(self, path):
        try:
            return os.stat(path).st_uid
        except OSError as error:
            raise Unreadable(_why(error), path) from None

    def space(self, path):
        """(total bytes, free bytes, file system number) of a volume."""

        def look():
            info = os.statvfs(path)
            return (
                info.f_blocks * info.f_frsize,
                info.f_bavail * info.f_frsize,
                getattr(info, "f_fsid", 0),
            )

        return self._patiently("space:" + path, look)

    # -- commands -------------------------------------------------------------

    def run(self, argv, timeout=10):
        """Run a fixed command and return what it printed. No shell is used."""
        try:
            process = subprocess.Popen(
                argv,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                env=self._env,
                cwd="/",
                close_fds=True,
                start_new_session=True,
            )
        except OSError as error:
            raise Unreadable(_why(error), argv[0]) from None
        try:
            output, _ = process.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            _end(process)
            raise Unreadable("too_slow", argv[0]) from None
        if process.returncode != 0:
            why = "not_allowed" if argv[0] == "tos" and process.returncode == 2 else "failed"
            raise Unreadable(why, "%s ended with %d" % (argv[0], process.returncode))
        return output[:MAX_BYTES].decode("utf-8", "replace")

    # -- patience -------------------------------------------------------------

    def _patiently(self, key, look, seconds=8):
        """Look at a disk with a time limit.

        A sick disk can block a program for minutes. The look runs in a helper
        thread. While an old look at the same place is still stuck, no second
        one is started.
        """
        with self._stuck_lock:
            old = self._stuck.get(key)
            if old is not None and old.is_alive():
                raise Unreadable("too_slow", key)
            self._stuck.pop(key, None)
        box = {}

        def work():
            try:
                box["value"] = look()
            except OSError as error:
                box["error"] = error

        helper = threading.Thread(target=work, name="look", daemon=True)
        helper.start()
        helper.join(seconds)
        if helper.is_alive():
            with self._stuck_lock:
                self._stuck[key] = helper
            raise Unreadable("too_slow", key)
        if "error" in box:
            raise Unreadable(_why(box["error"]), key)
        return box["value"]


def _end(process):
    for sign in (signal.SIGTERM, signal.SIGKILL):
        try:
            os.killpg(process.pid, sign)
        except OSError:
            pass
        try:
            process.communicate(timeout=2)
            return
        except subprocess.TimeoutExpired:
            continue


VOLUME = re.compile(r"^/(Volume\d+)$")
