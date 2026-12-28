"""Decides when to take the roll, what counts as "before", and when to compare.

The life of the app in short:

1. In quiet times it looks at the NAS every few minutes, in memory only. When
   something changed and stayed changed, it saves a new list. What was there and
   is missing now stays on the list for about an hour more, so that an update
   that stops all apps first cannot spoil the list.
2. When the NAS was restarted or TOS has a new version, a *roll call* opens. The
   last saved list from before becomes the fixed "before" list. Nothing
   overwrites it, however often the NAS restarts again.
3. The app waits until the NAS has settled, compares, waits again and compares
   a second time. After that it keeps looking, so things that come back are
   ticked off.
4. The owner ends the roll call with "All fine". Then the present state becomes
   the new normal.
5. Many owners will not press anything after "Everyone is here". So a finished roll
   call with nothing open does not stand in the way: lists are saved as in quiet
   times, and the next restart files it away and opens a new one. Otherwise an app
   installed in between would be on no list, and nobody would miss it.
"""

import errno
import logging
import threading

from .compare import compare
from .roll import SCHEMA, WINDOW, careful, face, fill_gaps, take_roll

log = logging.getLogger("engine")

LOOK_EVERY = 10 * 60          # seconds between two looks
SAVE_GAP = 60 * 60            # at most one automatic list in this time
TIDY_EVERY = 24 * 3600
TIDY_AFTER = 60 * 60          # not right after a start, when the clock may be wrong
MANUAL_WINS = 24 * 3600       # a list saved by hand shortly before is preferred
CLOCK_SLACK = 600             # clocks are set right after a restart
KEEP_LISTS = 60
KEEP_CALLS = 20
WATCHED = 24 * 3600           # after this time a roll call with nothing open is over
LOOPS = 2                     # another process at so many looks in a row is a loop
FIRST_WAIT = (5, 10, 15, 20, 30)          # minutes the owner may choose
DAYS_KEPT = (30, 90, 180, 365)
DEFAULTS = {"wait": 10, "days": 180}


class Refused(Exception):
    """The request makes no sense right now. The text is a code for the page."""


class Engine:
    def __init__(self, host, store, foreign=False):
        self.host, self.store = host, store
        self.foreign = foreign              # lists of another account lie next to ours
        self.lock = threading.RLock()       # guards everything below
        self.looking = threading.Lock()     # only one look at the NAS at a time
        self.wake = threading.Event()
        self.ended = threading.Event()
        self.looks = []                     # the last regular looks, oldest first
        self.kept_at = None                 # monotonic time of the last of them
        self.latest = None                  # the last look
        self.looked_at = None               # monotonic time of the last look
        self.tidied_at = None               # monotonic time of the last tidying
        self.starts = (None, None, {})      # when and in which start of the NAS, service -> (process, loops)
        self.lines = {}                     # short facts about saved lists
        self.unsaved = False                # the state in memory is newer than the file
        self.later = False                  # it has news that can wait an hour
        self.saved_at = None                # monotonic time of the last writing
        self.trouble = False                # reading or saving failed at the last look
        self.known = False                  # the state file was read
        self.state = self._fresh_state({})
        try:
            self._load()
        except OSError as error:
            self._note(error)

    def _load(self):
        """Read the state file. Until that worked once, it is never overwritten."""
        if not self.known:
            state = self.store.load_state() or {}
            state = self._fresh_state(state if state.get("schema") == SCHEMA else {})
            if not state["boot_id"]:
                # The state is lost, but the newest list knows the start it was made in.
                last = self.store.newest_roll()
                for name in ("boot_id", "tos_version"):
                    state[name] = state[name] or (last and last["system"].get(name))
            self.state = state
            self.known = True

    def _save(self, state=None):
        """Write the state. What could not be written is tried again at the next look."""
        if not self.known:
            raise OSError(errno.EIO, "the saved state could not be read")
        if state is None:
            self.unsaved = True
        self.store.save_state(state or self.state)
        self.unsaved = self.later = False
        self.saved_at = self.host.monotonic()

    def _note(self, error):
        self.trouble = True
        log.error("could not save or read: %s", error.strerror or "disk error")

    def _fresh_state(self, state):
        return {
            "schema": SCHEMA,
            "boot_id": state.get("boot_id"),
            "tos_version": state.get("tos_version"),
            "call": state.get("call"),
            "past": state.get("past", []),
            "settings": self._clean_settings(state.get("settings", {})),
        }

    # -- the clockwork -----------------------------------------------------------------

    def run(self):
        while not self.ended.is_set():
            try:
                self.look()
            except Exception:  # keep the watch going, whatever happens
                log.exception("a look at the NAS went wrong")
            self.wake.wait(self.pause())
            self.wake.clear()

    def stop(self):
        """End the clockwork and write down what was waiting for its hour."""
        self.ended.set()
        self.wake.set()
        with self.lock:
            if self.later or self.unsaved:
                try:
                    self._save()
                except OSError as error:
                    self._note(error)

    def pause(self):
        """Seconds until the next look."""
        with self.lock:
            call = self.state["call"]
            if call and call["stage"] != "done":
                left = self._due(call) - self._settled_for(call)
                if left <= 0 and self.trouble:
                    return LOOK_EVERY       # a sick disk gets no better by asking often
                return min(LOOK_EVERY, max(5, left))
        return LOOK_EVERY

    # -- one look ------------------------------------------------------------------------

    def look(self, reason="auto", note=""):
        """Take the roll once and let the state follow."""
        with self.looking:
            roll = take_roll(self.host, reason, note)
            with self.lock:
                self._find_loops(roll)
                self.latest, self.looked_at = roll, self.host.monotonic()
                self.trouble = False        # what goes wrong from here on sets it again
                try:
                    self._follow(roll)
                    self._tidy_daily(roll)
                except OSError as error:
                    self._note(error)
            return roll

    def _find_loops(self, roll):
        """A service that starts and ends again and again looks fine at each single look.

        It has another process each time. Once is normal, for example after an update of
        the app. Extra looks in between do not count.
        """
        area, boot, now = roll["areas"]["services"], roll["system"]["boot_id"], self.host.monotonic()
        begun = {name: item.pop("begun") for name, item in area["items"].items() if "begun" in item}
        if area["status"] != "ok":
            return
        at, same_boot, known = self.starts
        if boot != same_boot:
            at, known = None, {}
        if at is None or now - at >= LOOK_EVERY * 0.9:
            # After a start this app knows no process from before. What the last result called
            # a loop stays one until it keeps its process from one look to the next.
            last = (self.state["call"] or {}).get("result") or {"changes": ()}
            loop = {c["name"] for c in last["changes"] if c["kind"] == "looping"}
            known = {name: (time, (LOOPS if name in loop else 0) if name not in known
                            else known[name][1] + 1 if known[name][0] != time else 0)
                     for name, time in begun.items()}
            self.starts = (now, boot, known)
        for name, (_, loops) in known.items():
            item = area["items"].get(name)
            if item and item["state"] in ("running", "starting") and loops >= LOOPS:
                item["state"] = "looping"

    def _follow(self, roll):
        self._load()
        system, state = roll["system"], self.state
        boot, version = system["boot_id"], system["tos_version"]
        restarted = bool(boot and state["boot_id"] and boot != state["boot_id"])
        updated = bool(version and state["tos_version"] and version != state["tos_version"])
        if restarted or updated:
            self._open_call(roll, restarted, updated)
            self.unsaved = True
        if boot and boot != state["boot_id"]:
            state["boot_id"], self.unsaved = boot, True
        if version and version != state["tos_version"]:
            state["tos_version"], self.unsaved = version, True
        if state["call"] and not self._over():
            self.unsaved = self._compare(roll) or self.unsaved
        if not state["call"] or self._all_there():
            self._maybe_save(roll)
        if self.unsaved:
            self._save()

    def _all_there(self):
        """A roll call with its last result, and nothing is open or was set aside."""
        call = self.state["call"]
        return bool(call and call["stage"] == "done" and call["fresh"] and call["result"]
                    and not call["aside"] and not call["dark"]
                    and all(c["level"] == "note" for c in call["result"]["changes"]))

    def _over(self):
        """What changes from now on has nothing to do with the restart any more.

        As long as an area cannot be seen that could be seen before, it is not over:
        something may be missing in there.
        """
        return (self._all_there() and self._settled_for(self.state["call"]) >= WATCHED
                and not any(b["when"] == "now" and b["why"] not in ("random", "maybe_none")
                            for b in self.state["call"]["result"]["blind"]))

    # -- quiet times -----------------------------------------------------------------------

    def _maybe_save(self, roll):
        if roll["reason"] == "manual":
            return  # save_now does it
        last = self.store.newest_roll()
        if last is None:
            roll["reason"] = "first"
            self.store.save_roll(fill_gaps(roll, None))
            log.info("first list saved")
            return
        if roll["reason"] != "auto" or not self._keep(roll):
            return
        calm = careful(last, self.looks)
        if face(last) == face(calm):
            return
        if last["reason"] not in ("first", "accepted") and 0 <= calm["taken_at"] - last["taken_at"] < SAVE_GAP:
            return
        self.store.save_roll(calm)
        log.info("something changed and stayed changed, new list saved")
        self._tidy()

    def _keep(self, roll):
        """Remember a regular look. Extra looks in between would shorten the window."""
        now = self.host.monotonic()
        if self.looks and now - self.kept_at < LOOK_EVERY * 0.9:
            return False
        self.looks, self.kept_at = (self.looks + [roll])[-WINDOW:], now
        return True

    def _tidy_daily(self, roll):
        now, uptime = self.host.monotonic(), roll["system"]["uptime"]
        if uptime is not None and uptime < TIDY_AFTER:
            return
        if self.tidied_at is None or now - self.tidied_at >= TIDY_EVERY:
            self._tidy()
            self.tidied_at = now

    def _tidy(self):
        """Forget old lists, but never the newest one or the one a roll call needs."""
        ids = self.store.roll_ids()
        call = self.state["call"]
        needed = set(ids[-1:]) | ({call["before_id"], call["used_id"]} if call else set())
        limit = self.host.now() - self.state["settings"]["days"] * 86400
        for roll_id in ids:
            if roll_id not in needed and int(roll_id[:10]) < limit:
                self.store.delete_roll(roll_id)
        self.store.drop_broken(limit)
        # When there are too many, the automatic ones go first, the oldest before the others.
        rest = self.store.roll_ids()
        extra = len(rest) - KEEP_LISTS
        if extra > 0:
            # A list without a reason cannot be read, perhaps only now. It goes by age alone.
            why = {i: self._line(i).get("reason") for i in rest if i not in needed}
            for roll_id in sorted((i for i in why if why[i]),
                                  key=lambda i: (why[i] in ("manual", "accepted"), i))[:extra]:
                self.store.delete_roll(roll_id)

    # -- the roll call -------------------------------------------------------------------------

    def _open_call(self, roll, restarted, updated):
        call = self.state["call"]
        self.looks = []
        # The moment everything went down. Without a restart nobody knows it better
        # than "now", when the new version was noticed.
        moment = roll["taken_at"]
        if restarted:
            moment -= roll["system"]["uptime"] or 0
        finished = self._all_there()
        if not call or finished:
            try:
                # Nobody can save a list by hand while a roll call is on the page. So behind a
                # finished one each such list is older than the restart that opened it.
                before_id = self._best_before(moment, manual=not call)
            except OSError as error:
                if not call:
                    raise
                self._note(error)
                finished = False        # no list can be read now, so the call goes on
        if call and not finished:
            # Still open from an earlier restart: keep its "before" list.
            call["restarts"] += 1 if restarted else 0
            call["updated"] = call["updated"] or updated
            call["stage"] = "waiting"
            call["fresh"] = False
            call["mark"] = None if restarted else self.host.monotonic()
            call["boot"] = roll["system"]["boot_id"]
            call["ticks"] = []      # looked at before this restart
            try:
                newest = self.store.roll_ids()[-1]
            except (OSError, IndexError):
                newest = ""
            if newest > call["newest"]:
                # Saved while nothing was open, so it knows more than the one from before.
                call.update(before_id=newest, used_id=newest, newest=newest)
            log.info("another restart while a roll call is open")
            return
        if finished:
            self.state["past"] = self._past_with(call, call["result"], call["back"], call["result"]["now_at"])
            self.state["call"] = None
        if before_id is None:
            return
        self.state["call"] = {
            "opened_at": roll["taken_at"],
            "moment": moment,
            "fresh": False,         # no result since the last restart
            "restarts": 1 if restarted else 0,
            "updated": updated,
            "before_id": before_id,
            "newest": self.store.roll_ids()[-1],    # any later list was saved while nothing was open
            "used_id": None,        # the list the result was made with
            "stage": "waiting",
            "mark": None if restarted else self.host.monotonic(),
            "boot": roll["system"]["boot_id"],
            "result": None,
            "back": [],
            "aside": [],
            "dark": [],             # was open when its area could be seen for the last time
            "seen": {},             # what the owner saw when setting something aside
            "ticks": [],
        }
        log.info("roll call opened (%s)", "new TOS version" if updated else "restart")

    def _best_before(self, moment, manual=True):
        """The newest list, or one the owner saved by hand in the last day before.

        A list from before an "All fine" was the old normal. It is taken only when no
        newer one can be read.
        """
        newest, trouble = None, None
        for roll_id in reversed(self.store.roll_ids()):
            try:
                roll = self.store.load_roll(roll_id)
            except OSError as error:
                trouble = error
                continue
            if roll is None:
                continue
            newest = newest or roll_id
            if not -CLOCK_SLACK <= moment - roll["taken_at"] <= MANUAL_WINS:
                break
            if roll["reason"] == "manual" and manual:
                return roll_id
            if roll["reason"] == "accepted":
                break
        if newest is None and trouble:
            raise trouble
        return newest

    def _settled_for(self, call):
        """Seconds since the restart, or since the new version was noticed."""
        if call.get("mark") is None:
            uptime = self.latest and self.latest["system"]["uptime"]
            if uptime is None:
                return self._due(call)
            return uptime + (self.host.monotonic() - self.looked_at)
        since = self.host.monotonic() - call["mark"]
        # The clock used for "mark" starts again when the NAS restarts.
        return since if since >= 0 else self._due(call)

    def _due(self, call):
        wait = self.state["settings"]["wait"] * 60
        return wait if call["stage"] == "waiting" else wait * 3

    def _compare(self, roll, forced=False):
        """Compare when it is time. Returns True when something is to be saved."""
        call = self.state["call"]
        settled = self._settled_for(call)
        wait = self.state["settings"]["wait"] * 60
        stage = "done" if settled >= wait * 3 else "first" if settled >= wait else "waiting"
        if stage == "waiting" and not forced:
            return False
        old, marks = call["result"], call["aside"]
        if not self._work_out(call, roll):
            self.state["call"] = None
            log.warning("the list from before is lost, roll call ended")
            return True
        # The end of a mark is written at once, or a power cut would bring the mark back.
        urgent = stage != call["stage"] or not call["fresh"] or marks != call["aside"]
        self.later = self.later or _core(old) != _core(call["result"])
        call["stage"], call["fresh"] = stage, True
        # The result is worked out again at each look. An app that starts and fails all
        # the time must not wake the disks each time.
        now = self.host.monotonic()
        return urgent or (self.later and (self.saved_at is None or now - self.saved_at >= SAVE_GAP))

    def _work_out(self, call, roll):
        """The result of this look. Returns False when there is no list to compare with."""
        used, before = self._before(call, roll)
        if before is None:
            return False
        if call["used_id"] != used:
            # Another list than the last time. What this one does not know is not back.
            call.update(used_id=used, result=None, back=[], aside=[], dark=[], seen={})
        result = compare(before, roll)
        # What was open and cannot be seen now is not settled. Each thing counts once.
        known = {c["key"] for c in result["changes"]}
        was = call["dark"] + [c for c in (call["result"] or {}).get("changes", []) if c["level"] != "note"]
        call["dark"] = list({c["key"]: c for c in was if c["key"] not in known
                             and _in_the_dark(c["area"], c["name"], c["facts"], result)}.values())
        call["back"] = self._tick_off(call["back"], call["result"], result)
        call["aside"] = [k for k in call["aside"] if _stays_aside(k, call["seen"].get(k, {}), result)]
        call["seen"] = {k: v for k, v in call["seen"].items() if k in call["aside"]}
        call["result"] = result
        return True

    def _before(self, call, roll):
        """The list from before and its number. When it is lost, the next best one."""
        used = call["before_id"]
        try:
            before = self.store.load_roll(used)
            lost = before is None
            if lost:
                self._note(OSError(errno.EIO, "the list from before is damaged"))
        except OSError as error:
            if call["fresh"] and call["used_id"] == used and not self._new_alarm(call, roll):
                raise       # the last result says more than an older list could
            self._note(error)
            before, lost = None, False      # perhaps only for now, so it stays the chosen one
        if before is None:
            used = self._best_before(call["moment"])
            before = self.store.load_roll(used) if used else None
            if used and lost:
                call["before_id"] = used
        return used, before

    def _new_alarm(self, call, roll):
        """Does an older list show a danger that the last result does not know yet?"""
        older = self.store.load_roll(self._best_before(call["moment"]))
        known = {c["key"] for c in call["result"]["changes"]}
        return older is not None and any(c["level"] == "alarm" and c["key"] not in known
                                         for c in compare(older, roll)["changes"])

    @staticmethod
    def _tick_off(back, old, new):
        """The "back again" list: what did not answer in an earlier look and does now.

        What counts is the thing itself, not the wording. A volume that was gone
        and is now there but read-only is not back.
        """
        def still_wrong(change):
            area, name = change["area"], change["name"]
            for other in new["changes"]:
                if other["area"] != area or (other["level"] == "note" and other["kind"] != "dropped"):
                    continue
                if area in ("raid", "containers") or other["name"] == name:
                    return True
                if area == "folders" and (other["name"].startswith(name + "/")
                                          or name.startswith(other["name"] + "/")):
                    return True
            return False

        result = [item for item in back if not still_wrong(item)]
        known = {(item["area"], item["name"]) for item in result}
        for change in (old or {}).get("changes", []):
            if change["level"] == "note" or (change["area"], change["name"]) in known:
                continue
            if not still_wrong(change) and not _in_the_dark(change["area"], change["name"], change["facts"], new):
                known.add((change["area"], change["name"]))
                result.append(dict(change, back_at=new["now_at"]))
        return result[-200:]

    # -- what the page can ask for ----------------------------------------------------------------

    def view(self):
        with self.lock:
            call, latest = self.state["call"], self.latest
            try:
                ids, trouble = self.store.roll_ids(), self.trouble or self.unsaved
            except OSError:
                ids, trouble = [], True
            view = {
                "trouble": trouble,
                "blind": bool(latest and not latest["system"]["boot_id"]),   # restarts go unseen
                "unread": not self.known,       # nobody knows whether the NAS restarted
                "foreign": self.foreign,
                "now": int(self.host.now()),
                "settings": dict(self.state["settings"]),
                "latest": latest and {
                    "taken_at": latest["taken_at"],
                    "system": {k: latest["system"][k] for k in ("tos_version", "model", "uptime")},
                    "areas": {
                        area: _short(area, content)
                        for area, content in latest["areas"].items()
                    },
                },
                "lists": [self._line(i) for i in reversed(ids)],
                "past": [
                    {k: p[k] for k in ("id", "opened_at", "closed_at", "restarts", "updated",
                                       "from_version", "to_version", "open", "back")}
                    for p in reversed(self.state["past"])
                ],
                "call": None,
            }
            if call:
                left = max(0, int(self._due(call) - self._settled_for(call)))
                # A line hangs under its cause. When that one is back, the line counts by itself.
                causes = {c["key"] for c in call["dark"] + (call["result"] or {}).get("changes", [])}
                view["call"] = dict(call, next_in=left if call["stage"] != "done" else None,
                                    all_there=self._all_there(), over=self._over(), dark=len(
                                        [c for c in call["dark"] if c.get("under") not in causes]))
                for inner in ("mark", "boot", "moment", "newest", "used_id", "seen"):
                    view["call"].pop(inner)
            return view

    def _line(self, roll_id):
        """Short facts about one list. Read from disk once, then remembered."""
        if roll_id in self.lines:
            return self.lines[roll_id]
        try:
            roll = self.store.load_roll(roll_id)
        except OSError:
            roll = None
        if roll is None:
            return {"id": roll_id, "broken": True}
        if len(self.lines) > 4 * KEEP_LISTS:
            self.lines.clear()
        self.lines[roll_id] = {
            "id": roll_id,
            "taken_at": roll["taken_at"],
            "reason": roll["reason"],
            "note": roll.get("note", ""),
            "tos_version": roll["system"].get("tos_version"),
            "counts": {a: len(c["items"]) for a, c in roll["areas"].items() if c["status"] == "ok"},
        }
        return self.lines[roll_id]

    def save_now(self, note):
        """The owner saves a list by hand, usually just before an update."""
        with self.lock:
            if self.state["call"]:
                raise Refused("call_open")
        roll = self.look("manual", note)
        with self.lock:
            if self.state["call"]:
                raise Refused("call_open")
            roll_id = self.store.save_roll(fill_gaps(roll, self.store.newest_roll()))
            self._tidy()
            return roll_id

    def check_now(self):
        """Look again at once, without waiting."""
        self.look("check")
        with self.lock:
            if self.state["call"] and not self._over() and self._compare(self.latest, forced=True):
                self._save()

    def choose_before(self, roll_id):
        with self.lock:
            call = self._open()
            if self.store.load_roll(roll_id) is None:
                raise Refused("list_gone")
            call.update(before_id=roll_id, newest=self.store.roll_ids()[-1], used_id=None, fresh=False,
                        result=None, back=[], aside=[], dark=[], seen={})
            if self.latest:
                self._compare(self.latest, forced=True)
            self._save()

    def set_aside(self, key, on):
        with self.lock:
            call = self._open()
            facts = {c["key"]: c["facts"] for c in (call["result"] or {}).get("changes", [])}
            if key not in facts:
                raise Refused("not_listed")
            rest = [k for k in call["aside"] if k != key]
            call["aside"] = rest + [key] if on else rest
            call["seen"][key] = facts[key]
            self._save()

    def tick(self, item, on):
        with self.lock:
            call = self._open()
            rest = [k for k in call["ticks"] if k != item]
            call["ticks"] = (rest + [item] if on else rest)[-40:]
            self._save()

    def _past_with(self, call, result, back, closed_at):
        """The finished roll calls, with this one as the newest."""
        aside = set(call["aside"])
        still = [c for c in result["changes"] if c["level"] != "note" and c["key"] not in aside]
        return (self.state["past"] + [{
            "id": "%010d" % call["opened_at"],
            "opened_at": call["opened_at"],
            "closed_at": closed_at,
            "restarts": call["restarts"],
            "updated": call["updated"],
            "from_version": result["from_version"],
            "to_version": result["to_version"],
            "open": len([c for c in still if not c.get("under")]),
            "back": len([c for c in back if not c.get("under")]),
            "result": result,
            "aside": call["aside"],
            "back_items": back,
        }])[-KEEP_CALLS:]

    def close_call(self):
        """All fine: the present state is the new normal."""
        with self.lock:
            self._open()
        roll = self.look("accepted")
        with self.lock:
            call = self._open()
            try:
                if not self._over():
                    self._work_out(call, roll)
            except OSError as error:
                self._note(error)   # the owner may still go on, and the last result stands
            result, back = call["result"] or compare(roll, roll), call["back"]
            # First the disk, then the memory. A full disk leaves the call open.
            after = dict(self.state, call=None, past=self._past_with(call, result, back, roll["taken_at"]))
            # What could not be seen in this look stays open in the new list. The list from
            # before may know just what the owner has given up. The next looks fill it in.
            kept = fill_gaps(roll, None)
            kept["system"]["tos_version"] = kept["system"]["tos_version"] or self.state["tos_version"]
            roll_id = self.store.save_roll(kept)
            try:
                self._save(after)
            except OSError:
                self.store.delete_roll(roll_id)
                raise
            self.state, self.looks = after, []
            self._tidy()

    def past_call(self, call_id):
        with self.lock:
            for past in self.state["past"]:
                if past["id"] == call_id:
                    return past
        raise Refused("list_gone")

    def compare_lists(self, first, second):
        with self.lock:
            one = self.store.load_roll(first)
            two = self.latest if second == "now" else self.store.load_roll(second)
        if one is None or two is None:
            raise Refused("list_gone")
        return compare(one, two)

    def read_list(self, roll_id):
        with self.lock:
            roll = self.latest if roll_id == "now" else self.store.load_roll(roll_id)
        if roll is None:
            raise Refused("list_gone")
        return roll

    def delete_list(self, roll_id):
        with self.lock:
            call = self.state["call"]
            if call and call["before_id"] == roll_id:
                raise Refused("list_needed")
            if roll_id not in self.store.roll_ids():
                raise Refused("list_gone")
            self.store.delete_roll(roll_id)

    def delete_all(self):
        """Forget everything that was ever saved and start afresh."""
        with self.lock:
            self.store.forget_all()
            self.lines.clear()
            self.state["call"], self.state["past"] = None, []
            self.looks = []
            self.known = True       # also a state file that cannot be read may go now
            self._save()
        self.wake.set()

    def export(self):
        with self.lock:
            return {
                "app": "nas-roll-call",
                "exported_at": int(self.host.now()),
                "settings": self.state["settings"],
                "call": self.state["call"],
                "past": self.state["past"],
                "lists": {i: self.store.load_roll(i) for i in self.store.roll_ids()},
            }

    def change_settings(self, wanted):
        with self.lock:
            merged = dict(self.state["settings"])
            merged.update({k: v for k, v in wanted.items() if k in DEFAULTS})
            clean = self._clean_settings(merged)
            if any(clean[k] != merged[k] for k in DEFAULTS):
                raise Refused("bad_value")
            self.state["settings"] = clean
            self._save()
            self._tidy()
        self.wake.set()

    @staticmethod
    def _clean_settings(raw):
        raw = raw if isinstance(raw, dict) else {}
        return {
            "wait": raw["wait"] if raw.get("wait") in FIRST_WAIT else DEFAULTS["wait"],
            "days": raw["days"] if raw.get("days") in DAYS_KEPT else DEFAULTS["days"],
        }

    def _open(self):
        if not self.state["call"]:
            raise Refused("no_call")
        return self.state["call"]


def _short(area, content):
    line = {"status": content["status"], "why": content.get("why"), "count": len(content["items"])}
    if area in ("ssh", "firewall") and content["status"] == "ok":
        line["on"] = content["items"][area]["on"]
    if content.get("closed"):
        line["closed"] = content["closed"]
    return line


def _in_the_dark(area, name, facts, result):
    """Could this thing not be seen in the look behind this result?"""
    # What moved or is there twice needs both volumes, a port only its side of the border.
    volumes = {name.partition("/")[0], facts.get("other") or facts.get("now")}
    # Only what is hidden now counts. What the old list did not know stays unknown for good.
    return any(b["when"] == "now" and b["area"] == area
               and ("name" not in b or volumes & {b["name"], b.get("was", b["name"])})
               and ("from" not in b or int(name) >= b["from"]) for b in result["blind"])


def _stays_aside(key, seen, result):
    """May something stay under "that was me"?

    Only while it is just as the owner saw it. The mark ends when the thing came back or
    is wrong in another way, and when another disk or container is missing as well.
    """
    area, _, name = key.rpartition(":")[0].partition(":")
    now = next((c["facts"] for c in result["changes"] if c["key"] == key), None)
    if now is None:
        return _in_the_dark(area, name, seen, result)
    number = {"raid": "have", "containers": "now"}.get(area)
    if not number and seen.get("now") and now.get("now"):
        return seen["now"] == now["now"]    # another address, port or place is something new
    if number not in seen or number not in now:
        return True
    return now[number] >= seen[number] and now.get("want") == seen.get("want")


def _core(result):
    """What makes two results different enough to be written to disk."""
    if result is None:
        return None
    return (
        [(c["key"], c["level"], c["facts"], c.get("under")) for c in result["changes"]],
        result["blind"],
    )
