#!/usr/bin/env python3
import argparse
import os
import socket
import sys
import time
from datetime import datetime

INTERVAL = 0.5  # seconds between checks
TIMEOUT = 0.4    # seconds to wait for a reply
DOWN_AFTER = 3   # failed checks in a row before reporting DOWN
A2S_INFO = b"\xFF\xFF\xFF\xFFTSource Engine Query\x00"

COLORS = {"UP": "\033[92m", "DOWN": "\033[91m"}  # bright green / bright red
RESET = "\033[0m"


def color(state):
    """Pad state to 6 chars and wrap it in its ANSI color."""
    return f"{COLORS.get(state, '')}{state:6}{RESET}"


def _cstr(buf, i):
    end = buf.index(b"\x00", i)
    return buf[i:end].decode("utf-8", "replace"), end + 1


def parse_keywords(data, i):
    """Read the optional extra-data block at offset i; return numeric keyword tags
    such as {'cp': 162, 'mp': 200, 'qp': 15}. Empty dict if there are none."""
    if i >= len(data):
        return {}
    edf = data[i]
    i += 1
    if edf & 0x80:
        i += 2                    # game port
    if edf & 0x10:
        i += 8                    # server steam id
    if edf & 0x40:
        i += 2                    # spectator port
        _, i = _cstr(data, i)     # spectator name
    if not edf & 0x20:
        return {}
    keywords, _ = _cstr(data, i)
    tags = {}
    for kw in keywords.split(","):
        for key in ("cp", "mp", "qp"):
            if kw.startswith(key) and kw[len(key):].isdigit():
                tags[key] = int(kw[len(key):])
    return tags


def check_a2s(host, port, timeout):
    t0 = time.perf_counter()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.connect((host, port))
        s.send(A2S_INFO)
        data = s.recv(4096)
        # Newer servers answer with a challenge (0x41) first: resend with it appended
        if len(data) >= 9 and data[4] == 0x41:
            s.send(A2S_INFO + data[5:9])
            data = s.recv(4096)
        ms = f"{(time.perf_counter() - t0) * 1000:.1f} ms"
        if len(data) > 6 and data[4] == 0x49:  # 'I' = A2S_INFO reply
            try:
                i = 6
                name, i = _cstr(data, i)
                map_, i = _cstr(data, i)
                _, i = _cstr(data, i)  # folder
                _, i = _cstr(data, i)  # game
                i += 2                 # app id
                players, maxp = data[i], data[i + 1]
                i += 7                 # players, max, bots, type, env, visibility, vac
                _, i = _cstr(data, i)  # version
                tags = parse_keywords(data, i)
                # Rust's byte fields are unreliable: prefer cp/mp/qp keyword tags
                players = tags.get("cp", players)
                maxp = tags.get("mp", maxp)
                queue = f", queue {tags['qp']}" if "qp" in tags else ""
                return "UP", f"{ms} | {name} | {map_} | {players}/{maxp}{queue}"
            except (ValueError, IndexError):
                return "UP", f"{ms} | (unparsed info reply)"
        return "UP", f"{ms} | reply type 0x{data[4]:02X}" if len(data) > 4 else ms
    except ConnectionRefusedError:
        return "DOWN", "port unreachable (ICMP)"
    except socket.timeout:
        return "DOWN", "no reply"
    except OSError as e:
        return "DOWN", e.strerror or str(e)
    finally:
        s.close()


def parse_target(s):
    """'host:port' -> (host, port). Host can be a name or an IPv4 address."""
    host, sep, port = s.rpartition(":")
    if not sep or not host:
        raise argparse.ArgumentTypeError(f"'{s}' must be host:port, e.g. eumedium2.rustafied.com:28018")
    try:
        port = int(port)
    except ValueError:
        raise argparse.ArgumentTypeError(f"invalid port '{port}' in '{s}'")
    if not 1 <= port <= 65535:
        raise argparse.ArgumentTypeError(f"port {port} out of range (1-65535)")
    return host, port


def now():
    return datetime.now().strftime("%H:%M:%S.%f")[:-3]


def main():
    p = argparse.ArgumentParser(description="Watch a game server query port (A2S).")
    p.add_argument("target", type=parse_target, metavar="host:port",
                   help="server query address, e.g. eumedium2.rustafied.com:28018")
    p.add_argument("-v", "--verbose", action="store_true", help="print every check")
    a = p.parse_args()
    a.host, a.port = a.target
    os.system("")  # turns on ANSI color codes in the Windows console (cmd)

    try:
        host = socket.gethostbyname(a.host)  # IP stays as-is; name resolved once, not every 250 ms
    except socket.gaierror as e:
        p.error(f"cannot resolve '{a.host}': {e.strerror or e}")

    print(f"{now()}  watching {a.host} ({host}):{a.port} [a2s] "
          f"every {INTERVAL * 1000:.0f} ms, timeout {TIMEOUT * 1000:.0f} ms, "
          f"DOWN after {DOWN_AFTER} failed checks")

    last, since, n = None, time.monotonic(), 0
    stamp, held = "", ""
    fails, first_fail = 0, 0.0
    line_open = False  # True while the cursor sits at the end of the live state line
    nxt = time.monotonic()
    try:
        while True:
            state, info = check_a2s(host, a.port, TIMEOUT)
            n += 1
            t = time.monotonic()
            if state == "DOWN":
                fails += 1
                if fails == 1:
                    first_fail = t
            else:
                fails = 0

            if 0 < fails < DOWN_AFTER:  # could be a lost packet: not DOWN yet
                if a.verbose:
                    print(f"{chr(10) if line_open else ''}{now()}      miss   {info} ({fails}/{DOWN_AFTER})",
                          flush=True)
                    line_open = False
            elif state != last:
                if state == "DOWN":
                    t = first_fail  # count the outage from the first failed check
                if last:
                    held = f" (was {last} for {t - since:.1f}s)"
                elif state == "DOWN":  # down on the very first check: likely a wrong port
                    held = " (be sure you used the query port, not the game port)"
                else:
                    held = ""
                stamp = now()
                # finish the previous live line, start a new one left open for updates
                print(f"{chr(10) if line_open else ''}{stamp}  >>> {color(state)} {info}{held}",
                      end="", flush=True)
                line_open = True
                if state == "UP":
                    print("\a", end="", flush=True)  # terminal bell when it comes up
                last, since = state, t
            elif a.verbose:
                print(f"{chr(10) if line_open else ''}{now()}      {color(state)} {info}", flush=True)
                line_open = False
            elif state == "UP":
                # refresh ping/players/queue: rewrite the live line in place (\r = line start, ESC[K = clear)
                print(f"\r\033[K{stamp}  >>> {color(state)} {info}{held}", end="", flush=True)

            nxt += INTERVAL
            sleep = nxt - time.monotonic()
            if sleep > 0:
                time.sleep(sleep)
            else:
                nxt = time.monotonic()  # check took longer than interval: resync
    except KeyboardInterrupt:
        print(f"\n{now()}  stopped after {n} checks, last state {last}")


if __name__ == "__main__":
    sys.exit(main())
