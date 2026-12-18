"""Per-turn cancellation for urllib, including waits for the first HTTP header."""
from contextlib import contextmanager, suppress
from contextvars import ContextVar
from http.client import HTTPConnection, HTTPSConnection
from socket import SHUT_RDWR
from threading import Lock
from urllib.request import HTTPHandler, HTTPSHandler


class TurnCancelled(Exception):
    pass


current_turn = ContextVar("current_model_turn", default=None)


class TurnControl:
    def __init__(self, trace=None):
        self.trace = trace
        self.lock = Lock()
        self.socket = None
        self.cancelled = False
        self.finished = False

    def check(self):
        if self.cancelled:
            raise TurnCancelled()

    def attach(self, sock):
        with self.lock:
            self.check()
            self.socket = sock

    def cancel(self):
        with self.lock:
            if self.finished:
                return False
            self.cancelled = True
            if self.socket is not None:
                # close() alone leaves makefile()/readline() blocked.
                with suppress(OSError):
                    self.socket.shutdown(SHUT_RDWR)
            return True

    def commit(self):
        with self.lock:
            self.check()
            self.finished = True

    @contextmanager
    def scope(self):
        binding = current_turn.set(self)
        try:
            self.check()
            yield
        finally:
            current_turn.reset(binding)
            with self.lock:
                self.socket = None


class _WatchConnection:
    def connect(self):
        control = current_turn.get()
        if control:
            control.check()
        super().connect()
        if control:
            try:
                control.attach(self.sock)
            except TurnCancelled:
                self.close()
                raise


class _HTTP(_WatchConnection, HTTPConnection):
    pass


class _HTTPS(_WatchConnection, HTTPSConnection):
    pass


class TurnHTTPHandler(HTTPHandler):
    def http_open(self, req):
        return self.do_open(_HTTP, req)


class TurnHTTPSHandler(HTTPSHandler):
    def https_open(self, req):
        return self.do_open(_HTTPS, req, context=self._context)
