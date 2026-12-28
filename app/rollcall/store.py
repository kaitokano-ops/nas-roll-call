"""Keeps the saved lists and the state of the app in the app's own folder.

Files are written in one step (new file, then rename), so a power cut leaves
either the old or the new file, never half of one. Nothing is written unless
something changed, so that sleeping disks can stay asleep.

A volume that can only be read is one of the things this app is there to report.
So a folder that cannot be written to does not stop it: it goes on in memory.
"""

import json
import logging
import os
import re
import shutil
import stat
import tempfile
import time

log = logging.getLogger("store")

ROLL_ID = re.compile(r"^\d{10}-\d{3}$")


class Store:
    def __init__(self, folder):
        self.folder = folder
        self.rolls = os.path.join(folder, "rolls")
        self._recent = {}       # the last few lists, so that disks can sleep
        for path in (folder, self.rolls):
            try:
                os.makedirs(path, mode=0o700, exist_ok=True)
                if stat.S_IMODE(os.stat(path).st_mode) != 0o700:
                    os.chmod(path, 0o700)
                for name in os.listdir(path):
                    if name.endswith(".part"):
                        self._drop(os.path.join(path, name))
            except OSError as error:
                log.error("the folder for the lists: %s", error.strerror or "disk error")

    # -- state --------------------------------------------------------------------

    def load_state(self):
        return self._read(os.path.join(self.folder, "state.json"))

    def save_state(self, state):
        self._write(os.path.join(self.folder, "state.json"), state)

    # -- saved lists ----------------------------------------------------------------

    def roll_ids(self):
        """All saved lists, oldest first."""
        try:
            names = os.listdir(self.rolls)
        except FileNotFoundError:
            return []
        return sorted(n[:-5] for n in names if n.endswith(".json") and ROLL_ID.match(n[:-5]))

    def save_roll(self, roll):
        """The number of a list is its time. A newer list always gets a higher number,
        also when the clock of the NAS was wrong for a while."""
        number, ids = max(0, roll["taken_at"]), self.roll_ids()
        if ids and int(ids[-1][:10]) > number:
            number = int(ids[-1][:10]) + 1
        for extra in range(1000):
            roll_id = "%010d-%03d" % (number, extra)
            path = self._path(roll_id)
            if not os.path.exists(path):
                self._write(path, roll)
                self._remember(roll_id, roll)
                return roll_id
        raise OSError("too many lists in one second")

    def load_roll(self, roll_id):
        """One saved list, or None. Callers must not change what they get."""
        if not ROLL_ID.match(roll_id or ""):
            return None
        if roll_id not in self._recent:
            roll = self._read(self._path(roll_id))
            if roll is None or not isinstance(roll.get("areas"), dict) or not roll.get("system"):
                return None
            self._remember(roll_id, roll)
        return self._recent[roll_id]

    def newest_roll(self):
        """The newest list that can be read, or None. A sick disk is not "no list"."""
        trouble = None
        for roll_id in reversed(self.roll_ids()):
            try:
                roll = self.load_roll(roll_id)
            except OSError as error:
                trouble = error
                continue
            if roll:
                return roll
        if trouble:
            raise trouble
        return None

    def _remember(self, roll_id, roll):
        while len(self._recent) >= 4:
            del self._recent[next(iter(self._recent))]
        self._recent[roll_id] = roll

    def delete_roll(self, roll_id):
        if ROLL_ID.match(roll_id or ""):
            self._recent.pop(roll_id, None)
            self._drop(self._path(roll_id))

    def forget_all(self):
        """Delete every list, and broken files that were put aside."""
        self._recent.clear()
        for name in os.listdir(self.rolls):
            self._drop(os.path.join(self.rolls, name))
        self._drop(os.path.join(self.folder, "state.json.broken"))

    def drop_broken(self, before):
        """Delete files that were put aside as broken before this time."""
        for folder in (self.folder, self.rolls):
            for name in os.listdir(folder):
                path = os.path.join(folder, name)
                if name.endswith(".broken") and os.lstat(path).st_mtime < before:
                    self._drop(path)

    def _path(self, roll_id):
        return os.path.join(self.rolls, roll_id + ".json")

    # -- files -----------------------------------------------------------------------

    @staticmethod
    def _drop(path):
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass

    @staticmethod
    def _read(path):
        """The content, or None. A broken file is put aside, not deleted."""
        try:
            with open(path, "r", encoding="utf-8") as handle:
                content = json.load(handle)
            if isinstance(content, dict):
                return content
            raise ValueError("not an object")
        except FileNotFoundError:
            return None
        except ValueError:
            try:
                os.replace(path, path + ".broken")
                os.utime(path + ".broken", (time.time(), time.time()))
            except OSError:
                pass  # it can only be read; it stays where it is
            return None

    @staticmethod
    def _write(path, content):
        handle, part = tempfile.mkstemp(dir=os.path.dirname(path), suffix=".part")
        try:
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(content, out, separators=(",", ":"))
                out.flush()
                os.fsync(out.fileno())
            os.replace(part, path)
        except BaseException:
            Store._drop(part)
            raise


def _move_lists(place, best):
    """Take the lists of an older folder along. True when none stays behind."""
    old, new = os.path.join(place, "rolls"), os.path.join(best, "rolls")
    try:
        if not os.path.isdir(old):
            return not os.path.lexists(old)
        os.makedirs(new, mode=0o700, exist_ok=True)
        for name in os.listdir(old):
            if not os.path.lexists(os.path.join(new, name)):
                os.rename(os.path.join(old, name), os.path.join(new, name))
        return not os.listdir(old)
    except OSError as error:
        log.error("the lists of an older folder: %s", error.strerror or "disk error")
        return False


def foreign_folder(data, uid):
    """Is there a folder with lists that belongs to another account?

    Then the lists from before cannot be read, and the owner has to know. Installing the
    package again gives the folder to the account of this app.
    """
    try:
        for name in os.listdir(data):
            info = os.lstat(os.path.join(data, name))
            if re.match(r"^store(-\d+)*$", name) and stat.S_ISDIR(info.st_mode) and info.st_uid != uid:
                log.warning("%s belongs to account %d, not to this app (%d)", name, info.st_uid, uid)
                return True
    except OSError as error:
        log.error("the folder of this app: %s", error.strerror or "disk error")
    return False


def choose_folder(data, uid):
    """The folder for the lists: only one that belongs to the account of this app.

    TOS can give the app another account number when it is installed again, and
    before its account exists other apps can write into ``data``. A folder of
    somebody else is left alone and a new one is made next to it. When several
    folders are ours after all, the one used last counts and gets the lists of the
    others, so that no list stays behind that the page cannot show or delete. The time
    of a file can be wrong, so no list is ever deleted here.
    """
    usual = os.path.join(data, "store")
    places = [usual, "%s-%d" % (usual, uid)] + ["%s-%d-%d" % (usual, uid, n) for n in range(2, 10)]
    ours = []
    try:
        for name in os.listdir(data):
            place = os.path.join(data, name)
            info = os.lstat(place)
            if re.match(r"^store(-\d+)*$", name) and stat.S_ISDIR(info.st_mode) and info.st_uid == uid:
                state = os.path.join(place, "state.json")
                used = os.stat(state).st_mtime if os.path.exists(state) else -1
                ours.append((used if used <= time.time() else 0, place))    # 0: the clock was wrong
    except OSError as error:
        log.error("the folder of this app: %s", error.strerror or "disk error")
    if ours:
        used, best = max(ours)
        for _, place in ours:
            if place != best and used >= 0 and _move_lists(place, best):
                shutil.rmtree(place, ignore_errors=True)
        return best
    for place in places:
        try:
            os.mkdir(place, 0o700)
            return place
        except FileExistsError:
            continue
        except OSError as error:
            log.error("no folder for the lists: %s", error.strerror or "disk error")
            return place
    raise OSError("no folder for the lists")
