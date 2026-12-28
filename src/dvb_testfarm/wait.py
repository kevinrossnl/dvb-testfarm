# SPDX-License-Identifier: GPL-2.0-or-later
"""Wait for something to happen, instead of pausing for a fixed time."""

import time


def wait_until(condition, timeout, what, interval=0.5):
    """Call `condition` until its answer is true, and return that answer.

    After `timeout` seconds it raises TimeoutError, which names `what` you were
    waiting for. An exception from `condition` is passed on.
    """
    end = time.monotonic() + timeout
    while True:
        left = end - time.monotonic()
        answer = condition()
        if answer:
            return answer
        if left <= 0:
            raise TimeoutError(f"waited {timeout:g} s for {what}; last answer: {answer!r}")
        time.sleep(min(interval, left))
