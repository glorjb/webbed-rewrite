"""Chrome Native Messaging host for the Desktop Playground bridge.

Chrome starts this process when the extension connects (stdin/stdout, 4-byte little-endian length + JSON).
Every message is forwarded unchanged, one JSON object per line, to the Desktop Playground app on 127.0.0.1:47811.
If the app is not running, messages are dropped and the connection is retried. Nothing is written to disk and
nothing leaves this computer. Exits when the browser closes the connection (stdin EOF). Standard library only.
"""
import json
import os
import socket
import struct
import sys
import time

APP_ADDR = ('127.0.0.1', int(os.environ.get('DP_BRIDGE_PORT', '47811')))
MAX_MSG = 4 * 1024 * 1024


def read_message(stream):
    head = stream.read(4)
    if len(head) < 4:
        return None
    n = struct.unpack('<I', head)[0]
    if n > MAX_MSG:
        return None
    body = stream.read(n)
    return body if len(body) == n else None


def main():
    stdin = sys.stdin.buffer
    sock, next_try = None, 0.0
    while True:
        body = read_message(stdin)
        if body is None:
            break
        try:
            json.loads(body)                     # forward only well-formed JSON
        except ValueError:
            continue
        if sock is None and time.monotonic() >= next_try:
            try:
                sock = socket.create_connection(APP_ADDR, timeout=0.5)
                sock.settimeout(1.0)
            except OSError:
                sock, next_try = None, time.monotonic() + 1.0
        if sock is not None:
            try:
                sock.sendall(body + b'\n')
            except OSError:
                try:
                    sock.close()
                except OSError:
                    pass
                sock, next_try = None, time.monotonic() + 1.0
    if sock is not None:
        sock.close()


if __name__ == '__main__':
    main()
