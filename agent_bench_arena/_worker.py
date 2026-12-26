"""Private isolated child. Never import or compile submissions before lockdown."""

import asyncio
import collections
import contextlib
import csv
import ctypes
import errno
import heapq
import io
import itertools
import json
import math
import os
import re
import resource
import socket
import sqlite3
import sys
import types

# Preload allowed standard library modules: imports cannot open files after lockdown.
_PRELOAD = (collections, contextlib, csv, heapq, io, itertools, math, re, socket, sqlite3)


def linux_filter():
    """Default-deny classic BPF on one thread, before loading any submitted code.

    Syscall numbers: Linux arch/x86/entry/syscalls/syscall_64.tbl and
    include/uapi/asm-generic/unistd.h. Match the audit architecture before nr.
    """

    class Instruction(ctypes.Structure):
        _fields_ = [
            ("code", ctypes.c_ushort),
            ("jt", ctypes.c_ubyte),
            ("jf", ctypes.c_ubyte),
            ("k", ctypes.c_uint),
        ]

    class Program(ctypes.Structure):
        _fields_ = [("len", ctypes.c_ushort), ("filter", ctypes.POINTER(Instruction))]

    # read, write, close, fstat, lseek; memory management; signal handling;
    # process/time queries, sleep, futex, epoll on the existing loop, RNG, exit.
    # fmt: off
    profiles = {
        "x86_64": (0xC000003E, (
            0, 1, 3, 5, 8, 9, 10, 11, 12, 13, 14, 15, 24, 25, 28, 35, 39, 60,
            96, 98, 131, 186, 202, 228, 230, 231, 232, 233, 281, 318,
        )),
        "aarch64": (0xC00000B7, (
            21, 22, 57, 62, 63, 64, 80, 93, 94, 98, 101, 113, 115, 124, 132, 134,
            135, 139, 165, 169, 172, 178, 214, 215, 216, 222, 226, 233, 278,
        )),
    }
    # fmt: on
    arch, calls = profiles[os.uname().machine]
    ins = [
        Instruction(0x20, 0, 0, 4),  # load arch
        Instruction(0x15, 1, 0, arch),
        Instruction(0x06, 0, 0, 0x80000000),  # kill process on ABI change
        Instruction(0x20, 0, 0, 0),  # load syscall number
    ]
    for nr in calls:
        ins.extend([Instruction(0x15, 0, 1, nr), Instruction(0x06, 0, 0, 0x7FFF0000)])
    ins.append(Instruction(0x06, 0, 0, 0x00050000 | errno.EPERM))
    program = Program(len(ins), (Instruction * len(ins))(*ins))
    libc = ctypes.CDLL(None)
    if libc.prctl(38, 1, 0, 0, 0) or libc.prctl(22, 2, ctypes.byref(program), 0, 0):
        raise RuntimeError("seccomp unavailable")


def lockdown():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    resource.setrlimit(resource.RLIMIT_CPU, (2, 2))
    resource.setrlimit(resource.RLIMIT_FSIZE, (0, 0))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (512 << 20,) * 2)
        linux_filter()
    elif sys.platform == "darwin":
        lib = ctypes.CDLL("/usr/lib/libsandbox.dylib")
        if lib.sandbox_init(b"(version 1)(deny default)", 0, None):
            raise RuntimeError("Seatbelt unavailable")
    else:
        raise RuntimeError("unsupported platform")


def main():
    filename = sys.argv[1]
    with open(filename, encoding="utf8") as stream:
        source = stream.read()
    with open("verify.py", encoding="utf8") as stream:
        verifier = stream.read()
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    lockdown()
    os.write(1, b"READY\n")
    try:
        tests = {}
        exec(compile(verifier, "verify.py", "exec"), tests)  # noqa: S102
        if filename.endswith(".sql"):
            solution = source
        else:
            solution = types.ModuleType("solution")
            with contextlib.redirect_stdout(io.StringIO()):
                exec(compile(source, filename, "exec"), vars(solution))  # noqa: S102
        result = tests["verify"](solution)
        if asyncio.iscoroutine(result):
            result = loop.run_until_complete(result)
        payload = {"values": result}
        output = json.dumps(payload, allow_nan=False)
    except (Exception, SystemExit, asyncio.CancelledError) as exc:  # noqa: BLE001
        # Do not expose exception strings, paths, or arbitrary candidate output.
        output = json.dumps({"error": type(exc).__name__[:48]})
    os.write(1, output.encode("ascii"))
    loop.close()


if __name__ == "__main__":
    main()
