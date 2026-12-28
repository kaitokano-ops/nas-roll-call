"""Starts the service: one thread takes the roll, the others answer the page."""

import logging
import os
import signal
import sys
import threading

from . import APP_ID, VERSION
from .engine import Engine
from .host import Host
from .store import Store, choose_folder, foreign_folder
from .web import Server, make_socket_folder

HOME = "/usr/local/" + APP_ID
SOCKET = "/var/api/" + APP_ID + ".sock"


def set_up_log():
    logging.basicConfig(
        stream=sys.stdout,
        level=logging.INFO,
        format="[%(asctime)s] [%(levelname)s] [%(name)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.addLevelName(logging.WARNING, "WARN")


def main():
    set_up_log()
    log = logging.getLogger("main")
    try:
        data, uid = os.path.join(HOME, "data"), os.getuid()
        folder = choose_folder(data, uid)
        store = Store(folder)
        session = os.path.join(folder, "session")
        try:
            os.makedirs(session, mode=0o700, exist_ok=True)
        except OSError as error:
            log.error("no folder for the tos command: %s", error.strerror or "disk error")
        ending = threading.Event()
        for sign in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sign, lambda *_: ending.set())
        make_socket_folder(SOCKET, wait=ending.wait)
        engine = Engine(Host(session), store, foreign_folder(data, uid))
        server = Server(SOCKET, engine)
    except OSError as error:
        log.error("could not start: %s (%s)", error.strerror, error.filename)
        return 1

    threading.Thread(target=engine.run, name="roll", daemon=True).start()
    threading.Thread(target=server.serve_forever, name="web", daemon=True).start()
    log.info("version %s started", VERSION)
    ending.wait()
    engine.stop()
    server.shutdown()
    server.close()
    log.info("stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
