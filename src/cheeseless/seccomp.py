"""System calls that lead out of a box although it has namespaces of its own. Pure: no I/O.

Namespaces give a box its own files, processes, network and IPC. Some parts of the kernel have none,
and what one box leaves there another one finds: a program under test could put a hidden input
into the keyring that it shares with the coder's next turn, or into the kernel's log by crashing in
the right way. So these calls do not exist in a box:

- the kernel's keyrings and its log, which outlive the box;
- sockets other than unix, IPv4, IPv6 and netlink: vsock, for one, knows nothing of network
  namespaces. And io_uring, which could open such a socket behind the filter's back;
- bpf, perf events and userfaultfd, which no build needs and many ways out have used.

:func:`program` is a classic BPF program in the form that ``bwrap --seccomp`` reads.
"""

from __future__ import annotations

import errno
import struct
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

_LOAD, _JUMP_IF_EQUAL, _JUMP_IF_GREATER_OR_EQUAL, _RETURN = 0x20, 0x15, 0x35, 0x06
_NUMBER, _ARCHITECTURE, _FIRST_ARGUMENT = 0, 4, 16  # offsets in struct seccomp_data
_ALLOW, _FAIL = 0x7FFF0000, 0x00050000
_X32 = 0x40000000  # a second set of numbers for x86-64, which nothing here uses
_FAMILIES = (0, 1, 2, 10, 16)  # unspecified, unix, inet, inet6, netlink


@dataclass(frozen=True, slots=True)
class _Calls:
    """The numbers of one architecture. ``audit`` is the kernel's name for it."""

    audit: int
    missing: tuple[int, ...]  # calls that fail as if this kernel did not have them
    sockets: tuple[int, ...]  # socket and socketpair


# syslog, quotactl, add_key, request_key, keyctl, perf_event_open, bpf, userfaultfd, io_uring_setup
_X86_64 = _Calls(0xC000003E, (103, 179, 248, 249, 250, 298, 321, 323, 425), (41, 53))
_GENERIC = (116, 60, 217, 218, 219, 241, 280, 282, 425)
# ... and socketcall, whose arguments a filter cannot see; libraries have a way around it.
_I386 = _Calls(0x40000003, (103, 131, 286, 287, 288, 336, 357, 374, 425, 102), (359, 360))
_ARM = _Calls(0x40000028, (103, 131, 309, 310, 311, 364, 386, 388, 425, 102), (281, 288))
# What a kernel runs: its own programs, and those of its 32-bit ancestor.
MACHINES: Mapping[str, tuple[_Calls, ...]] = {
    "x86_64": (_X86_64, _I386),
    "aarch64": (_Calls(0xC00000B7, _GENERIC, (198, 199)), _ARM),
    "riscv64": (_Calls(0xC00000F3, _GENERIC, (198, 199)),),
}


def _step(code: int, value: int, yes: int = 0, no: int = 0) -> bytes:
    return struct.pack("=HBBI", code, yes, no, value)


def _fail(number: int) -> bytes:
    return _step(_RETURN, _FAIL | number)


def _refuse(calls: _Calls) -> bytes:
    """For a call of this architecture, whose number is loaded."""
    steps: list[bytes] = []
    if calls is _X86_64:
        steps += [_step(_JUMP_IF_GREATER_OR_EQUAL, _X32, no=1), _fail(errno.ENOSYS)]
    for number in calls.missing:
        steps += [_step(_JUMP_IF_EQUAL, number, no=1), _fail(errno.ENOSYS)]
    for number in calls.sockets:
        known = [_step(_JUMP_IF_EQUAL, f, yes=len(_FAMILIES) - i) for i, f in enumerate(_FAMILIES)]
        family = [_step(_LOAD, _FIRST_ARGUMENT), *known, _fail(errno.EAFNOSUPPORT)]
        steps += [_step(_JUMP_IF_EQUAL, number, no=len(family) + 1), *family]
        steps.append(_step(_RETURN, _ALLOW))
    return b"".join([*steps, _step(_RETURN, _ALLOW)])


def program(machine: str) -> bytes:
    """The filter for a machine, or KeyError if its system calls are not known here."""
    return _assemble(MACHINES[machine])


def _assemble(architectures: Sequence[_Calls]) -> bytes:
    steps = [_step(_LOAD, _ARCHITECTURE)]
    for calls in architectures:
        body = _step(_LOAD, _NUMBER) + _refuse(calls)
        steps += [_step(_JUMP_IF_EQUAL, calls.audit, no=len(body) // 8), body]
    return b"".join([*steps, _fail(errno.ENOSYS)])  # programs for any other architecture
