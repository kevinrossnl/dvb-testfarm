# SPDX-License-Identifier: GPL-2.0-or-later
"""Pass Python from standard input to the plugin in enigma2 and print the answer.

It waits until enigma2 has started. If enigma2 has ended, the answer is
{"ended": exit code}.
"""

import json
import socket
import sys
import time
from pathlib import Path

HERE = Path("/opt/dvb-testfarm")


def ended():
    try:
        return int((HERE / "ended").read_text())
    except (FileNotFoundError, ValueError):
        return None


def ask(source):
    while True:
        connection = socket.socket(socket.AF_UNIX)
        try:
            connection.connect(str(HERE / "socket"))
            break
        except OSError:
            connection.close()
        if ended() is not None:
            return b""
        time.sleep(0.1)
    answer = b""
    try:
        connection.sendall(b"%d:%s," % (len(source), source))
        while part := connection.recv(65536):
            answer += part
    except OSError:
        pass
    return answer


def main():
    answer = ask(sys.stdin.buffer.read())
    if not answer:  # enigma2 went away; its exit code follows
        while (code := ended()) is None:
            time.sleep(0.1)
        answer = json.dumps({"ended": code}).encode()
    sys.stdout.buffer.write(answer)


if __name__ == "__main__":
    main()
