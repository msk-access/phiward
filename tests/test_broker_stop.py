"""The broker stops on SIGTERM and SIGHUP at any point of its main loop. Python runs a signal
handler in the main thread between two bytecodes, also inside the loop's own wait: a handler
that took a lock the loop may hold at that moment (as `threading.Event.set` does) would wait
for it forever. Made-up tree only."""

import signal
import sys

import pytest

from phiward import broker


def _calls_into_threading(handler, sig):
    """What `handler` calls in the threading module or on a lock, traced while it runs."""
    seen = []

    def profile(frame, event, arg):
        if event == "call" and frame.f_code.co_filename.endswith("threading.py"):
            seen.append(frame.f_code.co_name)
        elif event == "c_call" and getattr(arg, "__name__", "") in ("acquire", "__enter__") \
                and type(getattr(arg, "__self__", None)).__module__ in ("_thread", "threading"):
            seen.append(arg.__name__)
    sys.setprofile(profile)
    try:
        handler(sig, None)
    finally:
        sys.setprofile(None)
    return seen


@pytest.mark.parametrize("sig", [signal.SIGTERM, signal.SIGHUP])
def test_a_stop_signal_takes_no_lock_and_ends_the_loop(tree, monkeypatch, sig):
    handlers = {}
    monkeypatch.setattr(broker.signal, "signal", lambda s, h: handlers.__setitem__(s, h))
    real_serve = broker.Broker.serve
    seen = []

    def serve(self):
        # the signal comes before the first round of the loop: the loop then never starts
        self.max_jobs = 0  # no worker threads left behind in this process
        seen.extend(_calls_into_threading(handlers[sig], sig))
        return real_serve(self)
    monkeypatch.setattr(broker.Broker, "serve", serve)
    assert broker.main([]) == 0
    assert seen == [], seen
