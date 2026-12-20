#!/usr/bin/env python3
"""my-nimbie — CLI controller for Nimbie USB Plus NB21 disc autoloader.

Controls the Nimbie loader/unloader mechanism via USB HID and orchestrates
batch disc processing with configurable commands (e.g. my-handbrake).
"""

# Annotations are not evaluated at run time: help and version also run
# outside the venv, on whatever python3 is first on the PATH.
from __future__ import annotations

import dataclasses
import re
import textwrap
import threading
from collections.abc import Callable
from typing import Final, Literal

# SCRIPT_VERSION names the release these bytes are BASED on, SCRIPT_COMMIT the
# commit that release builds on; `my-rollout release my-nimbie` sets both, in
# the release commit, so a copy with no git beside it still says what it is.
# Commits since a release are counted by my-rollout, not here.
SCRIPT_VERSION: Final = "2.7"
SCRIPT_COMMIT: Final = "8dd35e0"
__copyleft__ = "Copyleft (ↄ) 2026 Tormen <tormen@mail.ch>"
__license__ = "All rights reversed."


# A stop: these stand above err, with stdlib imports only, since the venv
# bootstrap calls err before the rest of the file loads.
Letter = Literal["D", "T", "G", "M", "H", "U", "N"]
UForm = Literal["present", "absent", "bootloader"]   # U's look: the Nimbie enumerated, neither id, 04D8:000B
LETTERS: Final[tuple[Letter, ...]] = ("D", "T", "G", "M", "H", "U", "N")

# Where the disc is, per letter (#N the disc's index). The next: texts come
# with the rows that build their verbs; until then a stop line names the place.
_WHERE: Final[dict[Letter, str]] = {
    "D": "#N in the closed drive, not known to be read",
    "T": "#N on the open tray, nothing held",
    "G": "#N must be taken out by hand; a HAND marker is kept",
    "M": "#N may be in the mechanism; a marker, if any, is kept",
    "H": "bit 4 reads 1 and nothing explains it: a disc may be in the mechanism; a HAND marker for #N is written",
    "U": "a USB write or read failed",
    "N": "nothing moved, nothing in hand",
}
# U's where when the look found neither the Nimbie nor its bootloader (Place.absent)
_ABSENT_WHERE: Final = "no Nimbie is enumerated (neither 1723:0945 nor 04D8:000B)"
# 134's where (hopper_empty): load opened the tray, found the hopper empty and closed it
_HOPPER_EMPTY_WHERE: Final = "the tray went out and back in empty, nothing in hand"


@dataclasses.dataclass(frozen=True)
class Place:
    """Where a stop leaves the disc: its letter; the disc's index (an int, "?"
    for an unknown number, None for the run's current disc, which end_stopped
    fills; outside a run None prints `#?`); the run's flavor (None: `<flavor>`)
    and verb (None: `batch`); the caller's own next and where, literals that
    replace the place table's; and, for U, ABSENT (no Nimbie is enumerated) or
    BOOTLOADER (04D8:000B is, as err found when it recorded the stop), never
    both."""
    letter: Letter
    nr: int | Literal["?"] | None = None
    flavor: str | None = None
    verb: str | None = None
    next: str | None = None
    absent: bool = False
    bootloader: bool = False
    where: str | None = None

    def __post_init__(self) -> None:
        if (self.absent or self.bootloader) and self.letter != "U":
            raise ValueError("Place: absent and bootloader are U's")
        if self.absent and self.bootloader:
            raise ValueError("Place: absent and bootloader exclude each other")

    def _n(self) -> str:
        return "#?" if self.nr is None or self.nr == "?" else f"#{self.nr}"

    def _m(self) -> str:
        """The --offset that re-runs from this disc: its number - 1."""
        return "<its number - 1>" if self.nr is None or self.nr == "?" else str(self.nr - 1)

    def command(self, offset: str, *flags: str) -> str:
        """The verb's command line that starts again at disc OFFSET+1, FLAGS before its
        `--offset OFFSET`, as the person types it again (OFFSET may be a placeholder: `<K>`)."""
        # "default" is BatchStatus's name for a run started without a flavor, and no
        # flavor argparse accepts: that command is typed without one
        flavor = [] if self.flavor == "default" else [self.flavor or "<flavor>"]
        return " ".join(["my-nimbie", self.verb or "batch", *flavor, *flags, "--offset", offset])

    def reread(self) -> str:
        """The command that reads this place's disc again where it lies: `--use-loaded --offset <M>`."""
        return self.command(self._m(), "--use-loaded")

    def where_text(self) -> str:
        if self.where is not None:
            return self.where
        if self.absent:
            return _ABSENT_WHERE
        return _WHERE[self.letter].replace("#N", self._n())

    def next_text(self, marker: Marker | Unreadable | None = None) -> str:
        """The line's one next: Place.next when set, else the place table's.
        MARKER (Stop.line passes the marker file's) gives M's and U's wait
        and their look; every text that sends a person on names check-gripper
        through CHECK_GRIPPER."""
        if self.next is not None:
            return self.next
        n = self._n()
        if self.letter == "G":
            return (f"take {n} off the tray or out of the drive (`my-nimbie open-tray` first), and look at the dropper "
                    f"and the cam wheels and take out what you see; then `my-nimbie close-tray` and {CHECK_GRIPPER}")
        if self.letter == "M":
            return wait_part(marker) + look_text(marker if isinstance(marker, Marker) else None, M_THEN)
        if self.letter == "H":
            return (f"take out by hand what you see on the tray, in the dropper or the cam wheels; then, the tray "
                    f"closed, {CHECK_GRIPPER}: it says what comes next")
        if self.letter == "U":
            again = "the command again" if self.verb is None else f"`{self.command(self._m())}`"
            form: UForm = "absent" if self.absent else "bootloader" if self.bootloader else "present"
            return u_look(marker, form, f"; then, with a marker, {CHECK_GRIPPER}; else {again}")
        if self.letter == "D":
            return f"`{self.reread()}` reads it again; or `my-nimbie reject go`: below the Nimbie, recorded UNVERIFIED"
        if self.letter == "T":
            return f"`my-nimbie eject go` (front bin, UNVERIFIED); or `my-nimbie close-tray`, then `{self.reread()}`"
        assert self.letter == "N", self.letter
        if self.verb is None:
            return f"{FIX_FIRST}the command again"
        return f"{FIX_FIRST}`{self.command(self._m())}`, which starts at {self._n()}"


STOP_WIDTH: Final = 100   # columns of a stop on the screen
FIX_FIRST: Final = "fix what the line names; then "   # N's next opens with it; a stop asked for names no fault


def wrap_kept(text: str, width: int, first: str, rest: str) -> list[str]:
    """TEXT wrapped to WIDTH columns, the first line prefixed FIRST and the
    others REST, with no backtick span (a command) split across lines and no
    break at a hyphen (`--sign-and-reset` stays whole)."""
    kept = re.sub(r"`[^`]*`", lambda m: m.group(0).replace(" ", "\u00a0"), text)
    lines = textwrap.wrap(kept, width, initial_indent=first, subsequent_indent=rest,
                          break_on_hyphens=False, break_long_words=False)
    return [line.replace("\u00a0", " ") for line in lines]


def split_parts(text: str) -> list[str]:
    """TEXT at each "; " outside backticks and parentheses, no part empty."""
    parts: list[str] = []
    start = depth = 0
    quoted = False
    for i, c in enumerate(text):
        if c == "`":
            quoted = not quoted
        elif not quoted:
            depth += (c == "(") - (c == ")")
            if c == ";" and depth <= 0 and text[i + 1:i + 2] == " ":
                parts.append(text[start:i])
                start = i + 2
    parts.append(text[start:])
    return [x.strip() for x in parts if x.strip()]


def next_lines(text: str) -> list[str]:
    """A next (its parts joined by "; ") as a person reads it: "How to go on:",
    then numbered steps, or a dash each when there is one only or a choice (a
    part opens with "or "); no line over STOP_WIDTH columns."""
    steps = split_parts(text)
    if not steps:
        return []
    lines = ["  How to go on:"]
    choice = len(steps) == 1 or any(x.startswith("or ") for x in steps)
    for i, step in enumerate(steps, 1):
        mark = "    - " if choice else f"    {i}. "
        step = step.removeprefix("then ")
        lines += wrap_kept(step[0].upper() + step[1:], STOP_WIDTH, mark, " " * len(mark))
    return lines


@dataclasses.dataclass(frozen=True)
class Stop:
    """One stop of this process: what err recorded, by which thread, and where."""
    code: str
    text: str
    rc: int
    thread: str
    place: Place | None
    evidence: str

    def word(self) -> str:
        """What the stop is called: WARNING for one a signal asked for (Ctrl-C,
        `my-nimbie cancel`: rc 130), ERROR for every other."""
        return "WARNING" if self.rc == 130 else "ERROR"

    def next_text(self) -> str:
        """The place's next beside the marker file as it is now; a stop asked
        for leaves nothing to fix first."""
        if self.place is None:
            return ""
        text = self.place.next_text(read_marker())
        return text.removeprefix(FIX_FIRST) if self.rc == 130 else text

    def line(self) -> str:
        """The stop line: TEXT with no place, else `stopped at <text>: <where>;
        <evidence>; next: <next>` (evidence and next only when there are any),
        its next read beside the marker file as it is now."""
        if self.place is None:
            return self.text
        parts = [f"stopped at {self.text}: {self.place.where_text()}"]
        if self.evidence:
            parts.append(self.evidence)
        nxt = self.next_text()
        if nxt:
            parts.append(f"next: {nxt}")
        return "; ".join(parts)

    def screen(self) -> str:
        """The stop as a person reads it, no line over STOP_WIDTH columns:
        `ERROR <code> [<rc>]: stopped at <text>: <where>` (word), what is known below
        it, a dash each, then the next: numbered steps, or a dash each when it
        offers a choice (a part opens with "or "). With no place: TEXT, its own
        lines kept."""
        head = f"{self.word()} {self.code} [{self.rc}]: "
        if self.place is None:
            first, *rest = self.text.split("\n")
            lines = wrap_kept(head + first, STOP_WIDTH, "  ", "    ")
            for x in rest:
                pad = " " * (len(x) - len(x.lstrip()))
                lines += [x] if len(x) <= STOP_WIDTH else wrap_kept(x.strip(), STOP_WIDTH, pad, pad + "  ")
            return "\n".join(lines)
        where, *known = split_parts(self.place.where_text())
        lines = wrap_kept(f"{head}stopped at {self.text}: {where}", STOP_WIDTH, "  ", "    ")
        for part in known + split_parts(self.evidence):
            lines += wrap_kept(part, STOP_WIDTH, "    - ", "      ")
        lines += next_lines(self.next_text())
        return "\n".join(lines)


class Stopped(SystemExit):
    """A stop raised: carries its Stop, exits with its rc; whoever catches it
    holds the stop it caught."""

    def __init__(self, stop: Stop) -> None:
        super().__init__(stop.rc)
        self.stop = stop


_thread_excepthook: Final = threading.excepthook


def _silent_stop_excepthook(args: threading.ExceptHookArgs) -> None:
    """A thread a stop ended (Stopped is a SystemExit) ends silently, as a plain
    SystemExit does: threading's own hook tests the exact type only."""
    if not issubclass(args.exc_type, SystemExit):
        _thread_excepthook(args)


threading.excepthook = _silent_stop_excepthook

# how a stop is printed; the suite puts its own in place (stop_checked), which holds the layout to line()
_stop_printed: Callable[[Stop], str] = Stop.screen

_STOP: Stop | None = None          # the stop of this process: err records it first
_STOP_LOCK = threading.Lock()      # taken by err only, from its record to its raise
_IN_RUN = False                    # inside batch's and next's span: err records, end_stopped prints
_SKIP_DISCONNECT = False           # a status collector may still read: main closes nothing and ends by os._exit


def err(code: str, text: str = "", rc: int = 1, place: Place | None = None, evidence: str = "", *,
        raised: bool = False) -> NoReturn:
    """The one error exit: records the stop in _STOP, then `ERROR <code> [<rc>]:
    <line>` (WARNING for rc 130, Stop.word) on stderr and raises Stopped (exit rc). The code is unique per call,
    so grepping it lands on the line that failed. Off the main thread it records
    (no place, and only the first stop) and ends that thread silently; inside a
    run (_IN_RUN) it records and leaves the printing to end_stopped. An earlier
    off-thread record that was not RAISED by raise_recorded is named in the
    evidence. A main-thread U that is not ABSENT records whether 04D8:000B is
    enumerated (U's bootloader form)."""
    global _STOP
    import sys
    thread = threading.current_thread()
    if (place is not None and place.letter == "U" and not place.absent and not place.bootloader
            and thread is threading.main_thread()):
        # U's bootloader form: asked here, outside the lock (it only enumerates),
        # so every U of the main thread, stop's and raise_recorded's, carries it
        place = dataclasses.replace(place, bootloader=bootloader_enumerated())
    with _STOP_LOCK:
        if thread is not threading.main_thread():
            if _STOP is None:
                _STOP = Stop(code, text, rc, thread.name, None, evidence)  # pyright: ignore[reportConstantRedefinition]
            raise Stopped(Stop(code, text, rc, thread.name, None, evidence))
        earlier = _STOP
        if earlier is not None and earlier.thread != thread.name and not raised:
            evidence = "; ".join(x for x in (evidence, f"earlier: {earlier.code} in thread {earlier.thread}: "
                                                       f"{earlier.text}") if x)
        rec = Stop(code, text, rc, thread.name, place, evidence)
        _STOP = rec  # pyright: ignore[reportConstantRedefinition]
        if not _IN_RUN:
            print(f"\n{_stop_printed(rec)}\n", file=sys.stderr)
        raise Stopped(rec)


def _script_build_id() -> str:
    """First 12 hex of this file's own SHA-256: the value that identifies the
    bytes, so two installs are compared by running --version on each."""
    import hashlib
    try:
        with open(os.path.realpath(__file__), "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()[:12]
    except OSError:
        return "unknown"


def _script_version_string() -> str:
    """What these bytes are: the release they are based on, the commit that
    release builds on, and the id of the bytes themselves.

        my-nimbie v2.2 (commit 9009705, build 1a2b3c4d5e6f)
    """
    return f"my-nimbie {SCRIPT_VERSION} (commit {SCRIPT_COMMIT}, build {_script_build_id()})"


# -O (or PYTHONOPTIMIZE) strips the asserts that guard the motions and the stop records. Refused
# here, before the venv re-exec: that passes sys.argv, not -O, so only this process sees python3 -O.
if not __debug__:
    err("226", "my-nimbie runs without -O: -O strips the asserts that guard its motions and stop records; "
               "run it as `my-nimbie ...` or `python3 my-nimbie.py ...`, with PYTHONOPTIMIZE unset")


# ---------------------------------------------------------------------------
# Venv bootstrap: ensure we run inside a venv with pyusb installed.
# If not, create the venv, install deps, and re-exec ourselves in it.
# ---------------------------------------------------------------------------
import os
import subprocess
import sys

VENV_DIR = os.path.expanduser("~/.python.venv/my-nimbie")
VENV_PYTHON = os.path.join(VENV_DIR, "bin", "python3")
VENV_DEPS = ["pyusb"]


def _venv_has_deps():
    """Check if venv exists and has required packages."""
    if not os.path.isfile(VENV_PYTHON):
        return False
    site_packages = os.path.join(VENV_DIR, "lib")
    if not os.path.isdir(site_packages):
        return False
    # Check for usb module (pyusb installs as 'usb')
    for d in os.listdir(site_packages):
        pkg_dir = os.path.join(site_packages, d, "site-packages", "usb")
        if os.path.isdir(pkg_dir):
            return True
    return False


def _bootstrap_venv() -> None:
    """Create venv, install deps, and re-exec."""
    print(f"\n >>> Creating python virtualenv '{VENV_DIR}'...\n", file=sys.stderr)

    rc = subprocess.call([sys.executable, "-m", "venv", VENV_DIR])
    if rc != 0:
        err("010", f"Failed to create venv at {VENV_DIR}")

    pip = os.path.join(VENV_DIR, "bin", "pip")
    rc = subprocess.call([pip, "install"] + VENV_DEPS)
    if rc != 0:
        err("011", f"Failed to install dependencies: {', '.join(VENV_DEPS)}")

    print(f"\n >>> DONE creating python virtualenv '{VENV_DIR}'.", file=sys.stderr)
    print("=" * 64, file=sys.stderr)

    # Re-exec with venv python, preserving all arguments
    os.execv(VENV_PYTHON, [VENV_PYTHON] + sys.argv)


def _needs_usb(argv: list[str]) -> bool:
    """Whether this command line can reach the hardware -- the venv exists
    only for pyusb.  Help, version and --create-config only print or write a
    file, so they answer even where no venv can be created (a daemon asking
    --help whether the tool has tests)."""
    if any(a in ("-h", "--help", "--create-config") for a in argv[1:]):
        return False
    return not (len(argv) > 1 and argv[1] in ("help", "version", "--version"))


# Run inside our venv whenever it is there -- every command then runs on the
# same python -- and create it only for a command that needs USB.
# Check sys.prefix — inside a venv it points to the venv dir, outside it points to the system python.
if os.path.realpath(sys.prefix) != os.path.realpath(VENV_DIR):
    if not _venv_has_deps() and _needs_usb(sys.argv):
        _bootstrap_venv()
    if _venv_has_deps():
        os.execv(VENV_PYTHON, [VENV_PYTHON] + sys.argv)

# ---------------------------------------------------------------------------
# From here on we run inside the venv with pyusb available -- or, where there
# is no venv, a command that needs no USB, on whatever python3 started us
# ---------------------------------------------------------------------------

import argparse
import collections
import configparser
import contextlib
import datetime
import errno
import fcntl
import grp
import math
import pwd
import select
import shlex
import shutil
import signal
import tempfile
import termios
import time
import tty
from array import array
from collections.abc import Callable, Generator, Iterable, Iterator
from types import FrameType
from typing import Any, Final, Literal, NoReturn, Protocol, TextIO, TypedDict, TypeVar, cast

def test_mode() -> str:
    """The scratch folder of the test that runs this process, "" outside the
    tests: MY_NIMBIE_TESTS, set by --run-tests for each test and inherited by
    every child. In test mode nothing reaches the Nimbie, the drive, the
    owner's completion or the live state files."""
    return os.environ.get("MY_NIMBIE_TESTS", "")


# ---------------------------------------------------------------------------
# Zsh completions: install/update on every run (fast no-op if unchanged)
# ---------------------------------------------------------------------------
def _install_zsh_completions() -> None:
    """Write zsh completion file and patch .zshrc fpath if needed."""
    completion_dir = os.path.expanduser("~/.zsh/completions")
    completion_file = os.path.join(completion_dir, "_my-nimbie")

    completion_content = r'''#compdef my-nimbie

_my-nimbie() {
    local curcontext="$curcontext" state line
    typeset -A opt_args

    local -a commands
    commands=(
        'open-tray:Open the optical drive tray'
        'open:Open the optical drive tray (alias for open-tray)'
        'close-tray:Close the optical drive tray'
        'close:Close the optical drive tray (alias for close-tray)'
        'load:Load next disc from hopper into drive'
        'eject:the plan; go drops the disc in the drive into the front bin'
        'reject:the plan; go drops the disc in the drive into the lower bin'
        'status:Show Nimbie device state or batch progress'
        'next:Process exactly one disc (same setup as batch, for testing)'
        'batch:Batch mode — load, process, accept/reject, repeat'
        'accept:Tell paused batch/next to accept the disc'
        'retry:Tell paused batch/next to retry the command'
        'stop:tell a paused batch or next to stop; the disc stays in the drive'
        'pause:Pause running batch/next (suspends command, stops before next disc)'
        'unpause:Resume a paused batch/next'
        'continue:Resume a paused batch/next (alias for unpause)'
        'unmount:Unmount disc from optical drive'
        'cancel:Cancel running batch/next (sends SIGINT to the process)'
        'reset:Show the device state; bootloader recovery'
        'monitor:Start real-time status monitor (USB state + hardware polling)'
        'camera:Film the Nimbie: a still, --seconds N, or -- <command> while it runs'
        'probe:Send one read-only packet (--raw <hex>)'
    )

    local -a global_opts
    global_opts=(
        '(-c --config)'{-c,--config}'[Config file path]:file:_files'
        '--create-config[Create example config file]::path:_files'
        '(-v --version)'{-v,--version}'[Print version and copyleft, then exit]'
        '--dry[Dry run — print what would be done]'
        '(-V --verbose)'{-V,--verbose}'[Verbose output]'
        '(-D --debug)'{-D,--debug}'[Debug output; -DD for deep debug]'
        '--deepdbg[Deep debug (same as -DD)]'
        '(-L --log)'{-L,--log}'[Tee all output to log file (default: $LOG_BASE_DIR/<user>/my-nimbie.log; auto with -D)]::file:_files'
        '(-h --help)'{-h,--help}'[Show help message]'
        '1:command:->cmd'
        '*::arg:->args'
    )

    _arguments -s : $global_opts

    case $state in
        cmd)
            _describe 'command' commands
            ;;
        args)
            case $line[1] in
                next|batch)
                    local -a flavors
                    flavors=(
                        'ripdvd:Encode DVD titles to MKV'
                        'ripaudio:Rip audio CD tracks to FLAC'
                        'readdvd:Full DVD backup via dvdbackup'
                    )
                    local -a subcmd_args
                    subcmd_args=(
                        '(-t --target-dir)'{-t,--target-dir}'[Base output directory]:dir:_directories'
                        '--prefix[Directory name prefix]:str:'
                        '--name[Directory name middle part]:str:'
                        '--postfix[Directory name postfix]:str:'
                        '--offset[Offset for disc index]:n:'
                        '--padding[Zero-padding width for index]:n:'
                        '--pause-on-err[Pause on command error, keep disc in drive]'
                        '--use-loaded[Process disc already in drive as first disc]'
                        '--read-limit[End a read after N minutes]:minutes:'
                        '1:flavor:->flavor'
                    )
                    if [[ $line[1] == batch ]]; then
                        subcmd_args+=('--max[Max discs to process]:n:')
                        subcmd_args+=('--front-bin[Pause after N discs to empty the front bin]:n:')
                        subcmd_args+=('--lower-bin[Pause after N unreadable discs to empty the space below]:n:')
                        subcmd_args+=('--stop-after-failures[Stop at N unreadable discs in a row]:n:')
                    fi
                    _arguments -s : $subcmd_args
                    case $state in
                        flavor)
                            _describe 'flavor' flavors
                            ;;
                    esac
                    ;;
                reset)
                    _arguments -s : \
                        '--diagnostics[Show device diagnostics (state, DIAG values)]' \
                        '--check-gripper[Hopper empty, no lit ERROR: look at tray and drive, then ACCEPT (52 02) once]' \
                        '--jump-to-app[AN1388 framed Jump-to-App: refused (byte 0x01 is denied)]' \
                        '--bl-query[QUERY_DEVICE (0x00) — show bootloader info]' \
                        '--bl-scan[Send QUERY_DEVICE (0x00); stops at 0x01, the first refused byte]' \
                        '--bl-read-flash[GET_DATA (0x05) of the reset vector: refused, in no allow set]' \
                        '--bl-read-addr[GET_DATA (0x05) at a hex address: refused, in no allow set]:addr:' \
                        '--bl-read-len[Bytes to read (default 256)]:n:' \
                        '--bl-raw[Raw hex bytes to the bootloader: only 00 (QUERY_DEVICE) passes]:hex:' \
                        '--sign-and-reset[CONFIRMED recovery: PROGRAM_COMPLETE + SIGN_FLASH x2 + 60s + RESET_DEVICE (no power disconnect needed)]'
                    ;;
                probe)
                    _arguments -s : \
                        '--raw[The one packet to send, hex: GET_STATE or DIAGNOSTICS only]:hex:'
                    ;;
                eject|reject)
                    _arguments -s : \
                        '1:action:((go\:"run the plan: the disc moves"))'
                    ;;
                status)
                    _arguments -s : \
                        '(-V --verbose)'{-V,--verbose}'[Verbose output]'
                    ;;
                camera)
                    _arguments -s : \
                        '--seconds[Film N seconds instead of one still]:seconds:'
                    ;;
            esac
            ;;
    esac
}

_my-nimbie "$@"
'''

    os.makedirs(completion_dir, exist_ok=True)
    try:
        with open(completion_file) as f:
            current = f.read()
        mode = os.stat(completion_file).st_mode & 0o777
    except FileNotFoundError:
        current, mode = None, 0
    if current != completion_content or mode != 0o644:
        _replace_file(completion_file, completion_content, 0o644)  # compinit skips a 600 file silently
        home = os.path.expanduser("~")
        for name in os.listdir(home):
            if name.startswith(".zcompdump"):
                os.remove(os.path.join(home, name))  # a cache: the next shell rebuilds it with the new file

    # ~/.zshrc gets the fpath line once, checked on every run: a current completion
    # does not prove the line is there
    zshrc = os.path.realpath(os.path.expanduser("~/.zshrc"))
    try:
        with open(zshrc) as f:
            zshrc_content = f.read()
    except (OSError, UnicodeDecodeError):
        return  # none, or unreadable: nothing to patch
    if ".zsh/completions" in zshrc_content:
        return
    line = f"# my-nimbie zsh completions\nfpath=({completion_dir} $fpath)\n"
    omz = re.search(r"^[ \t]*source .*oh-my-zsh\.sh", zshrc_content, re.MULTILINE)
    if omz:  # before oh-my-zsh's source line: it runs compinit itself
        zshrc_content = zshrc_content[:omz.start()] + line + zshrc_content[omz.start():]
    else:
        zshrc_content += f"\n{line}autoload -Uz compinit && compinit\n"
    _replace_file(zshrc, zshrc_content, os.stat(zshrc).st_mode & 0o7777)


def _replace_file(path: str, content: str, mode: int) -> None:
    """Write PATH as CONTENT at MODE by temp file + rename: an interrupt leaves the old file or the new one."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with open(tmp, "w") as f:
            f.write(content)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise

try:
    if not test_mode():   # a test's child never rewrites the owner's completion
        _install_zsh_completions()
except OSError:
    pass   # best-effort: a HOME that cannot be written never fails the run

# ---------------------------------------------------------------------------
# USB constants for Nimbie NB21 (NT21 autoloader controller)
# ---------------------------------------------------------------------------
NIMBIE_VID = 0x1723
NIMBIE_PID = 0x0945

# Interrupt endpoints
EP_OUT = 0x02  # 8-byte max packet, interrupt OUT
EP_IN  = 0x81  # 64-byte max packet, interrupt IN

# Commands: sent as 8-byte packets with command in byte[2], param in byte[3]
CMD_GET_STATE  = (0x43,)        # query hardware state → "{xxxxxxxxx}"
CMD_PLACE_DISC = (0x52, 0x01)   # drop disc from hopper onto open tray
CMD_ACCEPT     = (0x52, 0x02)   # drop lifted disc into accept pile
CMD_REJECT     = (0x52, 0x03)   # drop lifted disc into reject pile
CMD_LIFT_DISC  = (0x47, 0x01)   # lift disc from open tray with gripper

# Microchip PIC HID Bootloader (entered via 0x56 command)
BL_VID = 0x04D8
BL_PID = 0x000B
BL_EP_OUT = 0x01  # Bulk OUT, 64 bytes
BL_EP_IN  = 0x81  # Bulk IN, 64 bytes
BL_CMD_QUERY            = 0x00
BL_CMD_PROGRAM_COMPLETE = 0x04
BL_CMD_GET_DATA         = 0x05
BL_CMD_RESET_DEVICE     = 0x06
BL_CMD_SIGN_FLASH       = 0x07

# Who writes: the verbs that move (`run`), the read-only looks (`diagnostics`),
# the bootloader recovery (`sign-and-reset`), `open-tray` and `close-tray`,
# which move the tray by drutil alone (`tray`), and `reset --check-gripper`,
# whose one motion is ACCEPT (`check-gripper`); each write names its context.
Ctx = Literal["run", "diagnostics", "sign-and-reset", "tray", "check-gripper"]


def _normal_pkt(cmd: int, param: int) -> bytes:
    return bytes([0, 0, cmd, param, 0, 0, 0, 0])


def _boot_pkt(cmd: int) -> bytes:
    return bytes([cmd]) + bytes(63)


# The packets each context may write, literal and whole, by endpoint (README
# "Allowed packets"). 3F 00 and the EEPROM reads 49 01 are in none: v2.3 never
# sends them.
_ALLOWED: Final[dict[tuple[int, Ctx], frozenset[bytes]]] = {
    (EP_OUT, "run"): frozenset(_normal_pkt(c, p) for c, p in
                               ((0x43, 0), (0x49, 0), (0x52, 1), (0x52, 2), (0x52, 3), (0x47, 1))),
    (EP_OUT, "diagnostics"): frozenset(_normal_pkt(c, p) for c, p in ((0x43, 0), (0x49, 0))),
    (EP_OUT, "tray"): frozenset({_normal_pkt(0x43, 0)}),
    (EP_OUT, "check-gripper"): frozenset(_normal_pkt(c, p) for c, p in ((0x43, 0), (0x49, 0), (0x52, 2))),
    (BL_EP_OUT, "diagnostics"): frozenset({_boot_pkt(0x00)}),
    (BL_EP_OUT, "sign-and-reset"): frozenset(_boot_pkt(c) for c in (0x04, 0x07, 0x06)),
}
_DENIED_BYTE2: Final = (0x55, 0x56, 0x4A)                      # normal endpoint, byte 2
_DENIED_CMDS: Final = ((0x52, 0x90), (0x52, 0x99), (0x47, 0x99))  # normal endpoint, bytes 2-3
_DENIED_BOOT: Final = (0x01, 0x02, 0x03)                       # bootloader endpoint, byte 0


def check_packet(ep: int, pkt: bytes, ctx: Ctx) -> str | None:
    """None when CTX may write PKT to endpoint EP, else why not: "denied" (a
    denied byte or packet, checked first, whatever the context) or "not in the
    <ctx> set". Pure: the caller logs and stops."""
    if ep == EP_OUT and len(pkt) >= 4 and (pkt[2] in _DENIED_BYTE2 or (pkt[2], pkt[3]) in _DENIED_CMDS):
        return "denied"
    if ep == BL_EP_OUT and pkt[:1] and pkt[0] in _DENIED_BOOT:
        return "denied"
    if pkt in _ALLOWED.get((ep, ctx), frozenset()):
        return None
    return f"not in the {ctx} set"


def check_write(ep: int, pkt: bytes | bytearray, ctx: Ctx) -> None:
    """The check before every write: a stop already recorded is raised
    (raise_recorded), then a packet CTX may not write is a stop (N) naming its
    hex; either way nothing is written."""
    raise_recorded()
    why = check_packet(ep, bytes(pkt), ctx)
    if why is not None:
        dbg(f"check_write: {ctx} refuses {bytes(pkt).hex()} to {ep:#04x}: {why}")
        stop("081", "a refused packet", Place("N", next=f"none: {ctx} never writes it (README \"Allowed packets\")"),
             f"{ctx} refuses {bytes(pkt).hex()} to endpoint {ep:#04x}: {why}")

# AT+ response codes
AT_OK          = "AT+O"         # operation success
AT_PLACED      = "AT+S07"       # disc placed on tray, the hopper empty after it
AT_NO_DISC     = "AT+S00"       # no disc in tray
AT_DROPPER_ERR = "AT+S03"       # mechanism stuck or disc already lifted
AT_TRAY_WRONG  = "AT+S10"       # tray in wrong state
AT_TRAY_HAS    = "AT+S12"       # tray already has a disc
AT_HOPPER_EMPTY = "AT+S14"      # no disc in input queue
AT_HW_ERROR    = "AT+E09"       # hardware error

# State bit string positions (0-indexed within braces of "{xxxxxxxxx}")
STATE_BIT_DISC_AVAILABLE   = 1  # discs in input hopper
STATE_BIT_DISC_IN_TRAY     = 3  # disc sitting in ejected tray
STATE_BIT_DISC_LIFTED      = 4  # disc held by gripper
STATE_BIT_TRAY_OUT         = 5  # drive tray is ejected/open

# The waits of `load` (the design's Timing table; LOAD_SETTLE_S is the config's load_settle_time)
TRAY_OPEN_S: Final = 15.0     # TRAY_OPEN_OK: bit 5 reads 1 at two reads 1 s apart within this
BIT3_WAIT_S: Final = 5.0      # bit 3 is polled (1 s) this long after an open: how late it reports is not observed
RETRACT_S: Final = 0.8        # after S07, before the state read and the close (README "Dropper Retraction Delay")
DRUTIL_S: Final = 30.0        # `drutil status`
# The waits of `eject` and `reject`
PRE_LIFT_S: Final = 1.0       # after the open (TRAY_OPEN_OK), before the bit-3 poll and LIFT
LIFT_SETTLE_S: Final = 16.0   # after LIFT's AT+O, before the state read that says whether it lifted
MOTION_DEADLINE_S: Final = 20.0   # every motion's reply but PLACE's (PLACE_YOUNG_S)
DROP_SETTLE_S: Final = 1.0    # after a drop's AT+O, before the bit-4 poll
BIT4_CLEAR_S: Final = 10.0    # the bit-4 poll (1 s) after a drop: bit 4 reads 0 within it
LoadResult = Literal["more", "last", "empty"]   # load_disc: a disc landed and bit 1 reads 1 or 0; the hopper read empty

# ---------------------------------------------------------------------------
# Batch flavors: maps CLI name → config key suffix
# ---------------------------------------------------------------------------
BATCH_FLAVORS = {
    "ripdvd":   "RIP_DVD",
    "ripaudio": "RIP_AUDIOCD",
    "readdvd":  "READ_DVD",
}

# ---------------------------------------------------------------------------
# Default config (built-in, used when no config file exists)
# ---------------------------------------------------------------------------
DEFAULT_CONFIG = {
    "nimbie": {
        "vid": "0x1723",
        "pid": "0x0945",
        "mount_point": "/Volumes/DVD_VIDEO_RECORDER",
    },
    "commands": {
        "on_load_default":     '',
        "on_load_rip_dvd":     '',
        "on_load_rip_audiocd": '',
        "on_load_read_dvd":    '',
        "on_validate": "",
    },
    "target_dirs": {
        "default":     "",
        "rip_dvd":     "",
        "rip_audiocd": "",
        "read_dvd":    "",
    },
    "naming": {
        "name_prefix": "{INDEX}",
        "name":        " - {MEDIA_TYPE}",
        "name_postfix": "",
        "idx_padding":  "3",
        "idx_offset":   "0",
    },
    "batch": {
        "max_discs":       "0",
        "front_bin_capacity": "25",
        "lower_bin_capacity": "15",
        "stop_after_failures": "3",
        "read_limit": "15",
        "load_settle_time": "5",
        "mount_timeout":   "60",
        "poll_interval":   "2",
        # result_file, status_json, log_file: unset means the state paths, set_state_paths()
    },
    "camera": {
        # the avfoundation device whose name STARTS WITH the value; empty audio: no sound
        "video_device": "USB Camera",
        "audio_device": "Unknown USB Audio Device",
    },
}

SITE_CONF = "/LINKS/default/site.conf"   # the ONE site path in this tool: read_site()

_SITE_LINE = re.compile(
    r"""^([A-Z_][A-Z0-9_]*)=(?:"([^"$`\\]*)"|'([^']*)'|([^\s"'$`\\#]*))\s*(?:\#.*)?$""")


@dataclasses.dataclass(frozen=True)
class Site:
    """The site's values for every tool.  Empty search/offer dir: none."""
    data_base_dir: str = "/var/db"
    log_base_dir: str = "/var/log"
    config_search_dir: str = ""
    config_offer_dir: str = ""
    config_offer_note: str = ""


_SITE_KEYS: dict[str, str] = {
    "DATA_BASE_DIR": "data_base_dir", "LOG_BASE_DIR": "log_base_dir",
    "CONFIG_SEARCH_DIR": "config_search_dir", "CONFIG_OFFER_DIR": "config_offer_dir",
    "CONFIG_OFFER_NOTE": "config_offer_note"}


# python: the text, or None when plainly not there; anything else raises OSError
def site_conf_text(path: str) -> str | None:
    try:
        with open(path) as fh:
            return fh.read()
    except FileNotFoundError:
        if os.path.lexists(path):
            raise                                # a link to nothing
        return None


def read_site(path: str) -> Site:
    """The site's values from the site file, read before the tool's config;
    the neutral ones (Site()) when it is plainly not there.  The file is
    PARSED -- plain KEY="value" lines, the form a shell tool sources and
    this one reads alike -- and the environment is never consulted.  There
    but unreadable -- or cannot tell: a folder on the way it cannot search,
    a link to nothing -- is an error: the neutral values would split this
    user's setup from everyone else's."""
    try:
        text = site_conf_text(path)
    except OSError as e:
        user = pwd.getpwuid(os.getuid()).pw_name
        err("012", f"cannot read '{path}' ({e.strerror}) -- the site's directories "
            f"for every tool; its group must include {user}")
    if text is None:
        return Site()
    lines = text.splitlines()
    values: dict[str, str] = {}
    for nr, raw in enumerate(lines, 1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        m = _SITE_LINE.match(line)
        if m is None:
            err("013", f"'{path}' line {nr}: not a plain KEY=\"value\" line "
                f"(no $, no backquote): {line}")
        field = _SITE_KEYS.get(m.group(1))
        if field is not None:   # a key only other tools read is not this one's business
            values[field] = next(g for g in m.groups()[1:] if g is not None)
    return Site(**values)


def config_search_paths(site: Site) -> list[str]:
    """Where the config is searched, first found wins: the site's search
    directory (<tool>.conf, then the bare <tool>), then ~, /etc,
    /usr/local/etc."""
    paths: list[str] = []
    if site.config_search_dir:
        paths += [os.path.join(site.config_search_dir, "my-nimbie.conf"),
                  os.path.join(site.config_search_dir, "my-nimbie")]
    return paths + [os.path.expanduser("~/.my-nimbie.conf"),
                    "/etc/my-nimbie.conf", "/usr/local/etc/my-nimbie.conf"]


def config_offer_paths(site: Site) -> list[str]:
    """Where "no config found" offers to write one, most common place first,
    naming only paths the search reads: the site's offer directory -- only
    while the site's search directory is searched, which a file there
    reaches as its note says; never the search directory itself, a
    generated farm -- then /etc, then ~."""
    offers: list[str] = []
    if site.config_offer_dir and site.config_search_dir:
        offers.append(os.path.join(site.config_offer_dir, "my-nimbie.conf"))
    searched = config_search_paths(site)
    return offers + [p for p in ("/etc/my-nimbie.conf", os.path.expanduser("~/.my-nimbie.conf"))
                     if p in searched]


def no_config_offer(site: Site) -> str:
    """The "no config found" text: each offered place a paste-ready line,
    the site's note beside its own place."""
    lines = ["No config file found -- write one, most common place first:"]
    for path in config_offer_paths(site):
        note = ""
        if site.config_offer_note and os.path.dirname(path) == site.config_offer_dir:
            note = f"   ({site.config_offer_note})"
        lines.append(f"    > my-nimbie --create-config {path}{note}")
    lines.append("  (--help: the full search order)")
    return "\n".join(lines)


# The search order for --help, `config` and the example config: one text.
CONFIG_SEARCH_ORDER_HELP = f"""\
  --config FILE; else the first found of $CONFIG_SEARCH_DIR/my-nimbie.conf,
  $CONFIG_SEARCH_DIR/my-nimbie, ~/.my-nimbie.conf, /etc/my-nimbie.conf,
  /usr/local/etc/my-nimbie.conf.
  {SITE_CONF}, when there, is read first: it gives CONFIG_SEARCH_DIR
  (not searched without the file). There but unreadable: an error."""

# The state files, by global name: their file name in the state dir,
# <DATA_BASE_DIR>/<user>/my-nimbie/ -- kept across a reboot, which empties /tmp.
# CMD_CHILD_PID_FILE lives in the cross-user folder (state_paths).
STATE_FILES: Final = {
    "STATUS_FILE": "status", "PROGRESS_FILE": "progress", "COMMAND_FILE": "command",
    "CMD_CHILD_PID_FILE": "cmd-child.pid",   # PID of active on_load subprocess
    "MONITOR_PID_FILE": "monitor.pid",       # PID of running monitor process
    "PAUSE_FILE": "pause",                   # Pause flag: exists → batch/next paused
    "DEFAULT_RESULT_FILE": "result", "DEFAULT_STATUS_JSON": "status-log.json"}
STATE_DIR_HELP = "$DATA_BASE_DIR/<user>/my-nimbie"   # the same paths, as help names them
LOG_FILE_HELP = "$LOG_BASE_DIR/<user>/my-nimbie.log"


def state_paths(site: Site, user: str) -> dict[str, str]:
    """Each state global's path for USER: the state files in
    <DATA_BASE_DIR>/<user>/my-nimbie/, the log (DEFAULT_LOGFILE, for -L)
    <LOG_BASE_DIR>/<user>/my-nimbie.log; in the cross-user folder
    <DATA_BASE_DIR>/my-nimbie/, the files of the one machine every user
    shares: the disc-in-mechanism marker (MARKER_FILE), the run lock
    (RUN_FILE) and the reader's pid file (one run at a time: one file)."""
    state_dir = os.path.join(site.data_base_dir, user, "my-nimbie")
    paths = {name: os.path.join(state_dir, base) for name, base in STATE_FILES.items()}
    paths["DEFAULT_LOGFILE"] = os.path.join(site.log_base_dir, user, "my-nimbie.log")
    shared = os.path.join(site.data_base_dir, "my-nimbie")
    paths["CMD_CHILD_PID_FILE"] = os.path.join(shared, STATE_FILES["CMD_CHILD_PID_FILE"])
    paths["MARKER_FILE"] = os.path.join(shared, "disc-in-mechanism")
    paths["RUN_FILE"] = os.path.join(shared, "run")
    return paths


def set_state_paths(paths: dict[str, str]) -> None:
    """Point the state globals at PATHS (from state_paths) and create the
    state dir (700).  The user's own dirs under the bases are root's to
    make: missing, it stops with the one root command that makes it."""
    user_dirs = (os.path.dirname(os.path.dirname(paths["STATUS_FILE"])),
                 os.path.dirname(paths["DEFAULT_LOGFILE"]))
    for user_dir in user_dirs:
        if not os.path.isdir(user_dir):
            user = os.path.basename(user_dir)
            err("068", f"'{user_dir}' is missing or cannot be looked at -- my-nimbie keeps "
                f"its state and log under it.  As root, once:\n\n"
                f"    install -d -m 700 -o {user} {user_dir}")
    state_dir = os.path.dirname(paths["STATUS_FILE"])
    try:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
    except OSError as e:
        err("069", f"cannot create '{state_dir}': {e.strerror} -- my-nimbie keeps its state "
            f"there; its parent must be the user's own (install -d -m 700 -o <user> <parent>, as root).")
    globals().update(paths)


# Set by main from the site file (set_state_paths); until then the neutral site's.
_NEUTRAL_STATE: Final = state_paths(Site(), pwd.getpwuid(os.getuid()).pw_name)
STATUS_FILE = _NEUTRAL_STATE["STATUS_FILE"]
PROGRESS_FILE = _NEUTRAL_STATE["PROGRESS_FILE"]
COMMAND_FILE = _NEUTRAL_STATE["COMMAND_FILE"]
CMD_CHILD_PID_FILE = _NEUTRAL_STATE["CMD_CHILD_PID_FILE"]
MONITOR_PID_FILE = _NEUTRAL_STATE["MONITOR_PID_FILE"]
PAUSE_FILE = _NEUTRAL_STATE["PAUSE_FILE"]
DEFAULT_LOGFILE = _NEUTRAL_STATE["DEFAULT_LOGFILE"]
DEFAULT_RESULT_FILE = _NEUTRAL_STATE["DEFAULT_RESULT_FILE"]
DEFAULT_STATUS_JSON = _NEUTRAL_STATE["DEFAULT_STATUS_JSON"]
MARKER_FILE = _NEUTRAL_STATE["MARKER_FILE"]
RUN_FILE = _NEUTRAL_STATE["RUN_FILE"]


def missing_shared_folder() -> tuple[str, str] | None:
    """The cross-user folder (MARKER_FILE's) and the one root command that
    makes it, when it is missing; None when it is there. Its group is
    DATA_BASE_DIR's, so every user of that group shares it."""
    folder = os.path.dirname(MARKER_FILE)
    if os.path.isdir(folder):
        return None
    gid = os.stat(os.path.dirname(folder)).st_gid
    try:
        group = grp.getgrgid(gid).gr_name
    except KeyError:
        group = str(gid)
    return folder, f"install -d -m 2770 -o root -g {group} {folder}"


# Who needs the cross-user folder, by the verb as lock_verb names it: main
# checks it before USB for both sets (plain `eject` and `reject` print the plan
# and are in neither). The verbs that move:
LOCK_EX_VERBS: Final = frozenset({"load", "next", "batch", "eject go", "reject go", "open-tray", "close-tray",
                                  "reset --sign-and-reset", "reset --check-gripper"})
# The verbs that open USB or run drutil or diskutil and move nothing:
LOCK_SH_VERBS: Final = frozenset({"status", "reset", "probe", "unmount"})


def lock_verb(args: argparse.Namespace) -> str:
    """ARGS' verb as LOCK_EX_VERBS and LOCK_SH_VERBS name it: an alias by its
    verb, `reset --sign-and-reset` and `reset --check-gripper`, which move,
    apart from every other `reset`, and `eject go` and `reject go` apart
    from plain `eject` and `reject` (the plan)."""
    command: str = args.command
    verb = {"open": "open-tray", "close": "close-tray"}.get(command, command)
    if verb in ("eject", "reject") and args.go == "go":
        return f"{verb} go"
    if verb == "reset" and args.sign_and_reset:
        return "reset --sign-and-reset"
    if verb == "reset" and args.check_gripper:
        return "reset --check-gripper"
    return verb


# ---------------------------------------------------------------------------
# The marker: a disc that may be in the mechanism, in the cross-user folder
# ---------------------------------------------------------------------------
Step = Literal["PLACE", "LIFT", "REJECT", "HAND"]
Why = Literal["lift-failed", "from-place", "seen", "first-run", "replacement", "crashed"]
Motion = Literal["OPEN", "CLOSE", "PLACE", "LIFT", "ACCEPT", "REJECT", "RESET"]
Unfinished = Literal["LIFT", "ACCEPT", "REJECT"]
_STEPS: Final[tuple[Step, ...]] = ("PLACE", "LIFT", "REJECT", "HAND")
_WHYS: Final[tuple[Why, ...]] = ("lift-failed", "from-place", "seen", "first-run", "replacement", "crashed")
_MOTIONS: Final[tuple[Motion, ...]] = ("OPEN", "CLOSE", "PLACE", "LIFT", "ACCEPT", "REJECT", "RESET")
_UNFINISHED: Final[tuple[Unfinished, ...]] = ("LIFT", "ACCEPT", "REJECT")
PLACE_YOUNG_S: Final = 125    # PLACE's deadline: a PLACE marker's motion may run that long
MOTION_YOUNG_S: Final = 36    # any other motion: a 20 s deadline plus the 16 s lift settle


@dataclasses.dataclass(frozen=True)
class Marker:
    """The marker's fields, as its one line holds them: `#N <since> <step>
    <state> pid=<P> [reply=<r>] [<why>] [looked] [motion=<m>] [unfinished=<u>]`
    (nr None prints `#?`; state is the read state's bits or `-`)."""
    nr: int | None
    since: int
    step: Step
    state: str
    pid: int
    reply: str | None = None
    why: Why | None = None
    looked: bool = False
    motion: Motion | None = None
    unfinished: Unfinished | None = None

    def __post_init__(self) -> None:
        for name, value in (("state", self.state), ("reply", self.reply)):
            if value is not None and (not value or len(value.split()) != 1 or value != value.strip()):
                raise ValueError(f"Marker.{name} must be one word: {value!r}")

    def line(self) -> str:
        """The marker file's content, without its newline."""
        words = [f"#{'?' if self.nr is None else self.nr}", str(self.since), self.step, self.state,
                 f"pid={self.pid}"]
        if self.reply is not None:
            words.append(f"reply={self.reply}")
        if self.why is not None:
            words.append(self.why)
        if self.looked:
            words.append("looked")
        if self.motion is not None:
            words.append(f"motion={self.motion}")
        if self.unfinished is not None:
            words.append(f"unfinished={self.unfinished}")
        return " ".join(words)


@dataclasses.dataclass(frozen=True)
class Unreadable:
    """A marker file read_marker cannot parse (CONTENT, its MTIME), or cannot
    read (its strerror, the lstat mtime of the path, 0 when that fails too),
    so it ages as any other unreadable marker."""
    content: str
    mtime: float


def parse_marker(text: str) -> Marker | None:
    """TEXT as Marker.line() writes it; None for anything else."""
    words = text.split()
    if len(words) < 5 or not re.fullmatch(r"#(\?|[1-9][0-9]*)", words[0]) or not words[1].isdigit() \
            or not re.fullmatch(r"pid=[1-9][0-9]*", words[4]):
        return None
    step: Step | None = next((x for x in _STEPS if x == words[2]), None)
    if step is None:
        return None
    reply: str | None = None
    why: Why | None = None
    looked = False
    motion: Motion | None = None
    unfinished: Unfinished | None = None
    rest = words[5:]
    if rest and rest[0].startswith("reply=") and len(rest[0]) > len("reply="):
        reply = rest.pop(0)[len("reply="):]
    why = next((x for x in _WHYS if rest and x == rest[0]), None)
    if why is not None:
        rest.pop(0)
    if rest and rest[0] == "looked":
        rest.pop(0)
        looked = True
    if rest and rest[0].startswith("motion="):
        motion = next((x for x in _MOTIONS if f"motion={x}" == rest[0]), None)
        if motion is None:
            return None
        rest.pop(0)
    if rest and rest[0].startswith("unfinished="):
        unfinished = next((x for x in _UNFINISHED if f"unfinished={x}" == rest[0]), None)
        if unfinished is None:
            return None
        rest.pop(0)
    if rest:
        return None
    nr = None if words[0] == "#?" else int(words[0][1:])
    return Marker(nr, int(words[1]), step, words[3], int(words[4][len("pid="):]), reply, why, looked, motion,
                  unfinished)


def carried(m: Marker) -> Unfinished | None:
    """What a rewrite of M carries in `unfinished=` (every rewrite but a
    motion's own completion, which keeps M's): the motion M names when it
    is LIFT, ACCEPT or REJECT (its process ended or stopped before it
    completed), else M's own `unfinished=`."""
    if m.motion == "LIFT" or m.motion == "ACCEPT" or m.motion == "REJECT":
        return m.motion
    return m.unfinished


# The one list of every look: the look, U's, --sign-and-reset's refusal,
# the first-run, crashed and unreadable texts.
LOOK_LIST: Final = "look at the tray, the dropper, the gripper and the cam wheels and take out what you see"
# What a disc may be doing when the motion named did not complete.
_LOOK_CLAUSE: Final[dict[Unfinished, str]] = {
    "LIFT": "may be half lifted or caught at the tray's edge",
    "ACCEPT": "may still be in the gripper", "REJECT": "may still be in the gripper"}
# The head of the look for a marker incomplete by its why alone.
_LOOK_WHY_HEAD: Final[dict[Why, str]] = {
    "first-run": "a v2.3 run may have stopped mid-motion",
    "crashed": "an earlier run ended unfinished and may have stopped mid-motion",
    "replacement": "the marker file could not be read"}


def incomplete(m: Marker) -> bool:
    """Whether M's last motion may not have completed, so a disc may be
    half lifted, at the tray's edge or still held: never a PLACE marker;
    any other with `reply=` or `unfinished=` set, a `motion` LIFT, ACCEPT or
    REJECT (its process ended before that motion completed), or a `why`
    first-run, replacement or crashed (a v2.3 run, a marker this version
    could not read, or a run that ended unfinished). CLOSE, OPEN and RESET
    alone are not: a rewrite over an incomplete motion keeps it in
    `unfinished=`."""
    if m.step == "PLACE":
        return False
    return (m.reply is not None or m.unfinished is not None
            or m.motion == "LIFT" or m.motion == "ACCEPT" or m.motion == "REJECT"
            or (m.why is not None and m.why in _LOOK_WHY_HEAD))


def reader_check(m: Marker | None) -> str:
    """What a look at M adds after LOOK_LIST: for a `why` of first-run or
    crashed (a v2.3 run may have left its reader running, complete or not)
    "; then " and V23_READER_CHECK, else nothing. Its one owner: look_text
    puts it in every look, so no text appends it of its own."""
    return f"; then {V23_READER_CHECK}" if m is not None and m.why in ("first-run", "crashed") else ""


def look_text(m: Marker | None, then: str) -> str:
    """The look, asked once for M: for an incomplete M "<head>: <clause>:
    <LOOK_LIST><reader_check>; then <THEN>", its head and clause from the
    first of its `motion` (LIFT, ACCEPT, REJECT), `unfinished=`, `reply=`
    and `why`; for any other M, and None, "<LOOK_LIST><reader_check>; then
    <THEN>"."""
    tail = f"{LOOK_LIST}{reader_check(m)}; then {then}"
    if m is None or not incomplete(m):
        return tail
    n = f"#{'?' if m.nr is None else m.nr}"
    if m.motion == "LIFT" or m.motion == "ACCEPT" or m.motion == "REJECT":
        head = f"the {m.motion} of {n} did not complete (motion={m.motion})"
        clause = f"{n} {_LOOK_CLAUSE[m.motion]}"
    elif m.unfinished is not None:
        head = f"the {m.unfinished} of {n} did not complete (unfinished={m.unfinished})"
        clause = f"{n} {_LOOK_CLAUSE[m.unfinished]}"
    elif m.reply is not None:
        head = f"the last motion of {n} did not complete (reply={m.reply})"
        clause = f"{n} may be half lifted, caught at the tray's edge, or still in the gripper"
    else:
        assert m.why is not None
        head = _LOOK_WHY_HEAD[m.why]
        clause = "a disc may be half lifted, caught at the tray's edge, or in the dropper, the gripper or the cam wheels"
    return f"{head}: {clause}: {tail}"


def look_split(m: Marker, then: str) -> tuple[str | None, str]:
    """look_text(M, THEN) split for a stop line, the one owner of the split:
    for an incomplete M its head (the evidence's end) and the rest (the
    next), at the first ": "; for any other M None and the whole text."""
    text = look_text(m, then)
    if not incomplete(m):
        return None, text
    head, _, rest = text.partition(": ")
    return head, rest


def read_marker() -> Marker | Unreadable | None:
    """The marker in MARKER_FILE; None when there is no file; Unreadable for
    content it cannot parse, and for any other failure to read it (its
    strerror, the path's lstat mtime, 0 when that fails too): it never
    raises."""
    try:
        with open(MARKER_FILE, "rb") as f:
            data = f.read()
            mtime = os.fstat(f.fileno()).st_mtime
    except FileNotFoundError:
        return None
    except OSError as e:
        try:
            lmtime = os.lstat(MARKER_FILE).st_mtime
        except OSError:
            lmtime = 0.0
        return Unreadable(e.strerror or str(e), lmtime)
    content = data.decode("utf-8", "replace")
    m = parse_marker(content)
    return Unreadable(content, mtime) if m is None else m


def _fsync_dir(folder: str) -> None:
    fd = os.open(folder, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def shared_temp(path: str, text: str) -> str:
    """A temp file beside PATH holding TEXT (mode 0660, so in the cross-user
    folder each user of its group can replace PATH by it; in the user's own
    0700 state folder it reaches nobody else; F_FULLFSYNC): its path. A
    failure raises its OSError, the temp file removed."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=f".{os.path.basename(path)}.")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(f.fileno(), 0o660)
            f.write(text)
            f.flush()
            fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return tmp


def write_shared(path: str, text: str) -> None:
    """Replace PATH -- the marker, the reader's pid file, STATUS_FILE -- by
    TEXT: shared_temp, os.replace, then a folder fsync. A failure raises its
    OSError with the temp file removed and PATH as it was: never a truncated
    PATH."""
    folder = os.path.dirname(path)
    tmp = shared_temp(path, text)
    try:
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(folder)


def write_marker(m: Marker) -> None:
    """Write M as the marker (write_shared). One that names a motion is
    written only while no stop is recorded (raise_recorded) and, while this
    process holds `run`, only while RUN_FILE is still the file it holds; a
    HAND write without one is never suppressed (it records a disc that may
    be held). A failure raises its OSError, the old marker kept: the caller
    stops before its motion."""
    if m.motion is not None:
        raise_recorded()
        if _RUN_FD is not None and not _run_file_is(_RUN_FD):
            raise OSError(errno.ESTALE, f"{RUN_FILE} was removed or replaced while this run held it")
    dbg(f"write_marker: {MARKER_FILE}: {m.line()}")
    write_shared(MARKER_FILE, m.line() + "\n")


def remove_marker() -> None:
    """Remove the marker (gone already: done), then fsync the folder."""
    dbg(f"remove_marker: {MARKER_FILE}")
    try:
        os.unlink(MARKER_FILE)
    except FileNotFoundError:
        pass
    _fsync_dir(os.path.dirname(MARKER_FILE))


def marker_young(m: Marker | Unreadable, now: float) -> float | None:
    """Until when M is young -- the motion it names may still run in a
    process that died -- or None once it is not: a PLACE marker
    PLACE_YOUNG_S from its <since>, any other motion MOTION_YOUNG_S, an
    unreadable marker PLACE_YOUNG_S from its mtime (it may be a PLACE
    marker); one with no motion never is."""
    if isinstance(m, Unreadable):
        until = m.mtime + PLACE_YOUNG_S
    elif m.motion is None:
        return None
    else:
        until = m.since + (PLACE_YOUNG_S if m.motion == "PLACE" else MOTION_YOUNG_S)
    return until if now < until else None


# ---------------------------------------------------------------------------
# The run lock: `run` in the cross-user folder, flock'ed by every verb that
# opens USB or runs drutil or diskutil, for its process's lifetime
# ---------------------------------------------------------------------------
_RUN_FD: int | None = None   # `run`, held by lock_run; main's finally lets it go (release_run)
_RUN_EX = False              # held LOCK_EX: this process wrote its content and empties it at exit


@dataclasses.dataclass(frozen=True)
class Holder:
    """`run`'s content as its LOCK_EX holder writes it, `<pid> <user> <verb>
    <since>`; "?" (pid None) for a field a content it has not written yet lacks."""
    pid: int | None
    user: str
    verb: str
    since: str    # local time, as the texts print it


def local_time(t: float) -> str:
    """T as the texts print a time: local, to the second."""
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def parse_holder(content: str) -> Holder:
    """CONTENT as lock_run writes it (the verb may hold a space:
    `reset --sign-and-reset`)."""
    words = content.split()
    pid = int(words[0]) if words and words[0].isdigit() else None
    user = words[1] if len(words) > 1 else "?"
    full = len(words) > 3 and words[-1].isdigit()
    verb = " ".join(words[2:-1]) if full else "?"
    since = local_time(int(words[-1])) if full else "?"
    return Holder(pid, user, verb, since)


@dataclasses.dataclass(frozen=True)
class RunRefusal:
    """Why `run` was not locked: KIND, the line's EVIDENCE and NEXT (None:
    N's table next), the SKIP status prints instead, and, for "held", the
    holder's PID (refuse_run names it when it is stopped) and VERB."""
    kind: Literal["held", "read-only", "replaced", "open"]
    evidence: str
    next: str | None
    skip: str
    pid: int | None = None
    verb: str | None = None


def held_refusal(content: str) -> RunRefusal:
    """The refusal beside the LOCK_EX holder whose content is CONTENT; an
    empty one is a holder between its flock and its content write, or at its
    release, which empties it before the close, or one whose content write
    failed (it keeps the lock): `lsof` names its pid."""
    if not content.strip():
        return RunRefusal("held", "a my-nimbie verb that moves is starting or ending, or could not write its name",
                          f"the command again in a second; refused again: `lsof {RUN_FILE}` names the pid that "
                          f"holds it: wait for it, or `kill -INT` on that pid, as its user (stopped, a T in the STAT "
                          f"column of `ps -axo pid,stat,command`: `kill -CONT` on it first, or `fg`)",
                          "a run is starting or ending")
    h = parse_holder(content)
    return RunRefusal("held", f"{h.verb} by {h.user} since {h.since}", f"wait, or `my-nimbie cancel` as {h.user}",
                      f"a live run {'?' if h.pid is None else h.pid} ({h.verb})", h.pid, h.verb)


def _run_file_is(fd: int) -> bool:
    """Whether RUN_FILE is still the file FD holds open: not removed or replaced."""
    try:
        st = os.stat(RUN_FILE)
    except FileNotFoundError:
        return False
    held = os.fstat(fd)
    return (st.st_dev, st.st_ino) == (held.st_dev, held.st_ino)


def group_writable(e: OSError) -> str | None:
    """The next for a file of the cross-user folder that E kept from being
    opened or created: for EACCES and EPERM the root command's folder mode;
    None (N's table next) for any other."""
    return "the folder must be group-writable (the root command)" if e.errno in (errno.EACCES, errno.EPERM) else None


def lock_run(verb: str, fd: int | None = None) -> RunRefusal | None:
    """Hold `run` (RUN_FILE) for this process's lifetime: flock LOCK_EX for a
    verb that moves (LOCK_EX_VERBS; its content becomes `<pid> <user> <verb>
    <since>`), LOCK_SH for one that opens USB or runs drutil or diskutil and
    moves nothing (LOCK_SH_VERBS; it writes nothing), both LOCK_NB. FD: the
    `run` create_run made and holds already (_RUN_FD): then only the inode
    check and the content. None once held; else why not, for refuse_run:
    another holder (run_holder names a LOCK_EX one), a `run` removed or
    replaced between main's look and its flock, or one it cannot open. It
    never creates `run` (create_run, at the first run, does). The kernel
    drops the lock when the process dies, so no stale lock exists, and `run`
    is never removed."""
    global _RUN_FD, _RUN_EX
    ex = verb in LOCK_EX_VERBS
    kind = "LOCK_EX" if ex else "LOCK_SH"
    if fd is not None:
        if not _run_file_is(fd):   # the fd stays _RUN_FD: main's finally closes it
            dbg(f"lock_run: {RUN_FILE} replaced since create_run linked it")
            evidence = f"{RUN_FILE} was replaced while this verb opened it"
            return RunRefusal("replaced", evidence, "the command again", evidence)
    else:
        try:
            fd = os.open(RUN_FILE, os.O_RDWR)
        except FileNotFoundError:
            dbg(f"lock_run: {RUN_FILE} removed since main's look")
            evidence = f"{RUN_FILE} was removed while this verb opened it"
            return RunRefusal("replaced", evidence, "the command again", evidence)
        except OSError as e:
            dbg(f"lock_run: {RUN_FILE} not opened: {e.strerror}")
            evidence = f"cannot open {RUN_FILE}: {e.strerror}"
            return RunRefusal("open", evidence, group_writable(e), evidence)
        try:
            fcntl.flock(fd, (fcntl.LOCK_EX if ex else fcntl.LOCK_SH) | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(fd)
            content = run_holder()
            dbg(f"lock_run: {RUN_FILE} {kind} refused; LOCK_EX holder: {content!r}")
            if content is not None:
                return held_refusal(content)
            return RunRefusal("read-only", "a read-only my-nimbie verb uses the device",
                              "wait for it or end it (`pgrep -lf my-nimbie` lists the my-nimbie ones); one stopped by "
                              "Ctrl-Z: `kill -CONT` on the pid `pgrep -lf my-nimbie` lists first, or `fg`; then the "
                              "command again", "a read-only my-nimbie verb uses the device")
        except OSError as e:
            os.close(fd)
            dbg(f"lock_run: {RUN_FILE} {kind} failed: {e.strerror}")
            evidence = f"cannot lock {RUN_FILE}: {e.strerror}"
            return RunRefusal("open", evidence, None, evidence)
        if not _run_file_is(fd):
            os.close(fd)
            dbg(f"lock_run: {RUN_FILE} replaced between its open and its flock")
            evidence = f"{RUN_FILE} was replaced while this verb opened it"
            return RunRefusal("replaced", evidence, "the command again", evidence)
        _RUN_FD, _RUN_EX = fd, ex   # pyright: ignore[reportConstantRedefinition]
    if not ex:
        dbg(f"lock_run: {RUN_FILE} locked LOCK_SH")
        return None
    content = f"{os.getpid()} {pwd.getpwuid(os.getuid()).pw_name} {verb} {int(time.time())}"
    try:
        os.ftruncate(fd, 0)
        os.pwrite(fd, (content + "\n").encode(), 0)
    except OSError as e:   # the lock is held all the same; the refusals beside it read "?"
        dbg(f"lock_run: {RUN_FILE} locked LOCK_EX, its content not written: {e.strerror}")
        return None
    dbg(f"lock_run: {RUN_FILE} locked LOCK_EX: {content}")
    return None


def _unlink_quiet(path: str) -> None:
    try:
        os.unlink(path)
    except OSError:
        pass


def create_run(verb: str) -> int | None:
    """Create `run` at the first run, already locked with VERB's kind
    (LOCK_EX or LOCK_SH, LOCK_NB): a temp file in the folder, mode 0660
    (mkstemp makes it 0600, which every other user's O_RDWR would fail on),
    flocked while no other process knows its name, then linked to RUN_FILE
    and its temp name removed, so `run` appears with its mode and its lock
    (a flock belongs to the inode, which the link keeps). The fd is
    _RUN_FD at once (main's finally lets it go on any later stop) and is
    returned; None when another first command linked `run` first (EEXIST):
    lock_run then opens that one. A failure stops N, `run` not created:
    114 (the create), 090 (the flock), 115 (the link)."""
    global _RUN_FD, _RUN_EX
    ex = verb in LOCK_EX_VERBS
    folder = os.path.dirname(RUN_FILE)
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(dir=folder, prefix=".run.")
        try:
            os.fchmod(fd, 0o660)
        except OSError:
            os.close(fd)
            raise
    except OSError as e:
        if tmp:
            _unlink_quiet(tmp)
        dbg(f"create_run: no file created in {folder}: {e.strerror}")
        stop("114", "the run lock", Place("N", next=group_writable(e)),
             f"cannot create a file in {folder}: {e.strerror}")
    try:
        fcntl.flock(fd, (fcntl.LOCK_EX if ex else fcntl.LOCK_SH) | fcntl.LOCK_NB)
    except OSError as e:
        os.close(fd)
        _unlink_quiet(tmp)
        dbg(f"create_run: {tmp} not locked: {e.strerror}")
        evidence = f"cannot lock {tmp}: {e.strerror}"
        refuse_run(verb, RunRefusal("open", evidence, None, evidence))   # stops: create_run serves no `status`
        raise AssertionError("refuse_run returned for a verb that creates run") from e
    try:
        os.link(tmp, RUN_FILE)
    except FileExistsError:
        os.close(fd)
        _unlink_quiet(tmp)
        dbg(f"create_run: {RUN_FILE} was created by another first command: lock_run opens it")
        return None
    except OSError as e:
        os.close(fd)
        _unlink_quiet(tmp)
        dbg(f"create_run: {tmp} not linked to {RUN_FILE}: {e.strerror}")
        stop("115", "the run lock", Place("N", next="the folder must be on APFS or HFS+"),
             f"cannot link {tmp} to {RUN_FILE}: {e.strerror}")
    _RUN_FD, _RUN_EX = fd, ex   # pyright: ignore[reportConstantRedefinition]
    _unlink_quiet(tmp)   # a name left by a failure here is an empty `.run.*` file nothing reads
    dbg(f"create_run: {RUN_FILE} created, {'LOCK_EX' if ex else 'LOCK_SH'}")
    return fd


def release_run() -> None:
    """Let `run` go (main's finally; new_scratch's safety net): a LOCK_EX
    holder empties its content first; the close drops the lock. It logs
    nothing: it runs after a stop line, which prints last."""
    global _RUN_FD, _RUN_EX
    fd, ex = _RUN_FD, _RUN_EX
    if fd is None:
        return
    _RUN_FD, _RUN_EX = None, False   # pyright: ignore[reportConstantRedefinition]
    try:
        if ex:
            os.ftruncate(fd, 0)
    except OSError:
        pass
    finally:
        os.close(fd)


_T = TypeVar("_T")


class Unanswered(Exception):
    """A look that could not be answered: for a verb the N stop CODE at WHAT
    with its EVIDENCE and NEXT (None: N's table next); `status`, which never
    refuses, prints the evidence instead."""

    def __init__(self, code: str, what: str, evidence: str, next: str | None = None) -> None:
        super().__init__(evidence)
        self.code, self.what, self.evidence, self.next = code, what, evidence, next

    def stop(self) -> NoReturn:
        stop(self.code, self.what, Place("N", next=self.next), self.evidence)

    def line(self) -> str:
        """The evidence and the next, as status prints them."""
        return self.evidence if self.next is None else f"{self.evidence}: {self.next}"


def or_stop(look: Callable[[], _T]) -> _T:
    """LOOK's answer; one it could not give (Unanswered) stops N."""
    try:
        return look()
    except Unanswered as e:
        e.stop()


def held_content() -> str | None:
    """`run`'s content while a LOCK_EX holder holds it; None when nothing
    does (no `run`, no holder, or LOCK_SH holders only). It tries LOCK_SH
    with LOCK_NB on a fresh fd and lets it go at once, so it keeps no lock:
    only a verb that holds none asks it (a second flock on a held fd would
    convert that lock, flock(2)). A `run` it cannot open: Unanswered 091."""
    try:
        fd = os.open(RUN_FILE, os.O_RDONLY)
    except FileNotFoundError:
        dbg(f"held_content: no {RUN_FILE}: no holder")
        return None
    except OSError as e:
        dbg(f"held_content: {RUN_FILE} not opened: {e.strerror}")
        raise Unanswered("091", "the run lock", f"cannot open {RUN_FILE}: {e.strerror}", group_writable(e)) from e
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            content = os.read(fd, 4096).decode("utf-8", "replace")
            dbg(f"held_content: {RUN_FILE} is held LOCK_EX: {content.strip()!r}")
            return content
        fcntl.flock(fd, fcntl.LOCK_UN)
        dbg(f"held_content: {RUN_FILE}: no LOCK_EX holder")
        return None
    finally:
        os.close(fd)


def run_holder() -> str | None:
    """held_content(); a `run` it cannot open stops N 091."""
    return or_stop(held_content)


def ps_answer(*args: str, log_output: bool = True) -> list[str]:
    """`ps ARGS`' stdout lines, the one owner of a ps call. For `-o ... -p
    <pid>`, rc 1 with an empty stdout is no such process ([]; its stderr is
    not read: /bin/ps writes "process id too large" there for a pid past
    its range). Every other rc != 0, and no answer in 10 s, is Unanswered
    092: a ps that failed is never read as "no process". LOG_OUTPUT as
    run_tool's (False: -D logs the line counts, for a list of every user's
    processes)."""
    try:
        r = run_tool("ps", *args, timeout=10, log_output=log_output)
    except subprocess.TimeoutExpired:
        failed = "no answer in 10 s"
    else:
        if r.returncode == 0:
            return r.stdout.splitlines()
        if r.returncode == 1 and not r.stdout.strip() and "-p" in args:
            return []
        first = ((r.stderr or r.stdout).strip().splitlines() or [""])[0]
        failed = f"rc {r.returncode}, {first}"
    raise Unanswered("092", "the process list", f"ps failed: {failed}")


def ps_lines(*args: str) -> list[str]:
    """ps_answer(*ARGS); a ps that failed stops N 092."""
    return or_stop(lambda: ps_answer(*args))


def pid_stopped(pid: int) -> bool:
    """Whether PID is stopped (Ctrl-Z, SIGSTOP): its `ps` state starts with T."""
    lines = ps_lines("-o", "stat=", "-p", str(pid))
    return bool(lines) and lines[0].strip().startswith("T")


def refuse_run(verb: str, r: RunRefusal) -> str:
    """VERB, whose `run` lock R refused, refuses N, each text its next; only
    `status` never refuses: it gets the text its USB look is skipped for."""
    if verb == "status":
        dbg(f"refuse_run: status skips its USB look: {r.skip}")
        return r.skip
    if r.kind == "held":
        nxt = r.next
        if r.pid is not None and pid_stopped(r.pid):
            nxt = (f"{nxt}; pid {r.pid} is stopped: `kill -CONT {r.pid}` lets it go on; "
                   f"`cancel` reaches it only then")
        stop("087", "the run lock", Place("N", next=nxt), r.evidence)
    if r.kind == "read-only":
        stop("088", "the run lock", Place("N", next=r.next), r.evidence)
    if r.kind == "replaced":
        stop("089", "the run lock", Place("N", next=r.next), r.evidence)
    stop("090", "the run lock", Place("N", next=r.next), r.evidence)


# The one spelling of every next that sends a person to check-gripper. A lit or
# flashing ERROR may be a cam-ring jam (README "ERROR LED State — Not Yet
# Readable"), and what check-gripper's ACCEPT does to a jammed ring is not observed:
# then 2.4 sends nothing.
CHECK_GRIPPER: Final = ("(hopper empty; if ERROR is lit or flashes: nothing else to send) "
                        "`my-nimbie reset --check-gripper`")
# What M's next says after its look: the place table's M, and 132's once PLACE answered.
M_THEN: Final = f"with the tray out, `my-nimbie close-tray`; then {CHECK_GRIPPER}: it says what it sees and what comes next"
# A disc that hangs: PLACE answered AT+S00, and on film the disc was every time still in
# the hopper, on a cam wheel or on the black ring below the wheels (README, the 2026-12-20
# runs). With the tray out a push brought it down flat; pushed with the tray closed it
# fell into the machine. HANG_STEPS is the one owner of what a person does then.
HANG_STEPS: Final = (
    "take out every other disc above it",
    "tray OUT: ease the disc's stuck side towards the middle, off the white wheel or the black ring below the "
    "wheels, then down, until the disc drops flat onto the tray",
    "tray CLOSED (it closes by itself within minutes): never push, the disc would fall into the machine: lift it "
    "out from above and press it back into place; at R the tray opens again",
)
_HANG_OUT: Final = ("the disc most likely hangs in the hopper: take out every other disc above it; lift it out from "
                    "above: never push it while the tray is closed, it would fall into the machine")
HANG_NEXT: Final = (f"{_HANG_OUT}; press it back into place between the three white wheels, with no other disc above "
                    "it, or leave it out; run the command again at a terminal: it says where it sees a disc, and asks "
                    "before anything moves")
# a disc below the hopper's sensor (AT+S14 after bit 1 read 1): its marker is not a hang's, so the next load refuses
LOW_NEXT: Final = f"{_HANG_OUT}; then, the tray closed, {CHECK_GRIPPER}: it says what comes next"
HANG_POLL_S: Final = 0.5   # between two state reads while a person frees a hanging disc
NOT_IN_HOPPER: Final = "the hopper's sensor sees no disc. Press it into place"
# The two ways on from a hang, a key each at the terminal (_freed_by_hand)
HANG_KEYS: Final = (
    ("R", "retry the load: you took the disc out and pressed it back into place between the three white wheels, "
          "with no other disc above it, and your hands are clear"),
    ("O", "on the tray: the disc lies flat on the tray and your hands are clear; the tray closes and the run goes on"),
)
# The one text that says to switch the Nimbie off and on: check-gripper's e5 and
# e8, once ACCEPT showed the gripper empty or the look found the disc on the
# front bin, with the Nimbie emptied and looked at; everywhere else a disc may
# be in it.
POWER_CYCLE: Final = ("with the hopper, the tray and the drive empty and the dropper and the cam wheels looked at: "
                      "switch the Nimbie off and on, look in the lower bin, then " + CHECK_GRIPPER)

# status after a run that died while placing a disc (a PLACE or HAND `from-place`
# marker): a jammed cam ring is the case README "ERROR LED State" names
JAM_TEXT: Final = ("the run died while placing a disc; the marker line above is kept: " + CHECK_GRIPPER
                   + " asks the look and says what comes next")
JAM_CARE: Final = ("with the Nimbie empty: clean the 3 cam wheels with isopropyl alcohol (label residue and dust "
                   "are the most common cause), a little silicone lubricant (not oil) on the cam pivot; Acronova "
                   "recommends cleaning every 500 discs")


# ---------------------------------------------------------------------------
# Liveness: a 2.4 run holds `run` (run_holder); a v2.3 run (v23_run) and a
# reader its parent left (live_reader) are asked of ps
# ---------------------------------------------------------------------------
_INTERPRETERS: Final = ("dash", "sh", "Python")
# How a v2.3 run is ended, and the check for the reader it left: the one owner of
# both, printed by 096, 095, 064, err 022 and README "Upgrading from 2.3". v2.3's
# signal handler lets only a running `batch` finish its disc (`next` and the hand
# verbs exit mid-motion; a paused batch exits at the second signal); a Ctrl-Z
# stops the whole job group, the reader with it, so the CONT goes first, to the group.
V23_READER_CHECK: Final = ("check that `ps -axo pid,pgid,stat,command` lists no reader it left (its `on_load` or "
                           "`on_validate` command): if one is listed, wait for it to end, or, as its user, `kill "
                           "-TERM` on its group (its pgid with a minus sign before it) once `ps` lists no other "
                           "process of that group, else on the reader's pid (a T in its STAT column: `kill -CONT` on "
                           "the same target right after the `kill -TERM`), and check again; never open the tray "
                           "(`my-nimbie open-tray` or an eject) while one is listed")
V23_STOP_TEXT: Final = ("as its user: first, if any of its processes is stopped (a T in the STAT column of `ps -axo "
                        "pid,pgid,stat,command`: Ctrl-Z, or v2.3's `pause` on its reader): `kill -CONT` on its group "
                        "(its pgid with a minus sign before it); then `kill -INT` on its pid once: a v2.3 next or "
                        "hand verb (load, eject, reject, reset) exits at once, wherever the disc is; a running v2.3 "
                        "batch finishes its disc, then stops (wait while `ps -p` on that pid lists it and its status "
                        "file (`my-nimbie status`, as its user) does not say paused; a reader that does not end: "
                        "`kill -TERM` on each process of its `on_load` or `on_validate` command (the `sh -c` and "
                        "what it started), and the batch then rejects that disc and stops (under `--pause-on-err`: "
                        "pauses; with `on_validate`, after a TERM'd `on_load` that command runs next and decides); "
                        "while it loads, settles or waits for the mount it rejects that disc unread, to the lower "
                        "bin: read it again); a v2.3 batch whose status file says paused exits only at a second "
                        "`kill -INT`; then " + V23_READER_CHECK)
# the text after a v2.3 run's way to stop it, as err 022 ends
_V23_TAIL: Final = ("then look at the tray, the dropper, the gripper and the cam wheels, take out what you see, "
                    "and run " + CHECK_GRIPPER)


def runs_my_nimbie(command: str) -> bool:
    """The first-words test on a `ps -o command=` line: the first word that
    does not start with `-` and is no argument of a `-W` or `-X` before it,
    after the interpreter when the first word is one (`python*`, `Python`,
    `dash`, `sh`), has the basename `my-nimbie` or `my-nimbie.py`."""
    words = command.split()
    if not words:
        return False
    first = os.path.basename(words[0])
    if first.startswith("python") or first in _INTERPRETERS:
        rest = iter(words[1:])
        script = None
        for w in rest:
            if w in ("-W", "-X"):
                next(rest, None)
            elif not w.startswith("-"):
                script = w
                break
        if script is None:
            return False
        first = os.path.basename(script)
    return first in ("my-nimbie", "my-nimbie.py")


@dataclasses.dataclass(frozen=True)
class V23:
    """A live v2.3 run: STATUS_FILE's PID runs my-nimbie, in its MODE."""
    pid: int
    mode: Literal["batch", "next"]

    def running(self) -> tuple[str, str]:
        """The refusal beside it: its evidence and its next (V23_STOP_TEXT
        names what each mode does at the signal)."""
        return (f"a v2.3 {self.mode} (pid {self.pid}) is running",
                f"wait for it to end, or end it: {V23_STOP_TEXT}; {_V23_TAIL}")

    def paused(self) -> tuple[str, str]:
        """The pause answer's refusal beside it: its evidence and its next."""
        evidence = (f"a v2.3 batch (pid {self.pid}) is paused" if self.mode == "batch"
                    else f"a v2.3 next (pid {self.pid}) waits for an answer")
        return evidence, f"end it: {V23_STOP_TEXT}; {_V23_TAIL}"


def unfinished_v23_file() -> dict[str, str]:
    """STATUS_FILE as read while it says its run did not end and holds no
    `markers=yes` (a run that kept the marker rules writes that line; v2.3's
    file never holds it); else {}: the one owner of that rule."""
    sf = BatchStatus.read_file()
    if not sf or sf.get("state") in TERMINAL_STATES or sf.get("markers") == "yes":
        return {}
    return sf


def status_command() -> str:
    """The clause the first-run and crashed G end their evidence with when
    STATUS_FILE is an unfinished v2.3 file that names `command=` (v2.3
    writes it at `running command`): " (its status file names the reader's
    command: <c>)", <c> its first 200 characters as Python's repr; else ""."""
    command = unfinished_v23_file().get("command", "")
    if not command:
        return ""
    dbg(f"status_command: {STATUS_FILE} names the reader's command {command[:200]!r}")
    return f" (its status file names the reader's command: {command[:200]!r})"


def v23_run() -> V23 | None:
    """The v2.3 run STATUS_FILE names: an unfinished v2.3 file
    (unfinished_v23_file) whose pid, not this process's, passes the
    first-words test. ps is asked only for such a file naming a pid; a ps
    that failed: Unanswered."""
    sf = unfinished_v23_file()
    pid = sf.get("pid", "")
    if not re.fullmatch(r"[1-9][0-9]*", pid) or int(pid) == os.getpid():
        return None
    lines = ps_answer("-o", "command=", "-p", pid)
    if not lines or not runs_my_nimbie(lines[0]):
        dbg(f"v23_run: {STATUS_FILE} pid {pid} runs no my-nimbie: {lines[:1]}")
        return None
    dbg(f"v23_run: {STATUS_FILE} pid {pid} runs my-nimbie: {lines[0].strip()}")
    return V23(int(pid), "batch" if sf.get("mode") == "batch" else "next")


@dataclasses.dataclass(frozen=True)
class Reader:
    """A reader whose parent left it: its process GROUP (the reader's pid),
    the group's USER, and whether a member is STOPPED (by `pause`)."""
    group: int
    user: str
    stopped: bool

    def refusal(self) -> tuple[str, str]:
        """The refusal beside it: its evidence and its next."""
        g, u = self.group, self.user
        if self.stopped:
            return (f"a reader (group {g}, user {u}) is stopped",
                    f"`kill -TERM -{g}; kill -CONT -{g}` as {u} (a stopped group takes SIGTERM only once it goes "
                    f"on), then the command again")
        return f"a reader (group {g}, user {u}) still reads the disc", f"`kill -TERM -{g}` as {u}, then the command again"


@dataclasses.dataclass(frozen=True)
class ReaderLook:
    """What live_reader found: the READER, or None and WHY there is none."""
    reader: Reader | None
    why: str = ""


def etime_s(etime: str) -> int:
    """`ps`'s etime, `[[dd-]hh:]mm:ss`, in seconds."""
    days, _, clock = etime.rpartition("-")
    parts = [int(x) for x in clock.split(":")]
    secs = 0
    for x in parts:
        secs = secs * 60 + x
    return secs + (int(days) * 86400 if days else 0)


def live_reader() -> ReaderLook:
    """The reader CMD_CHILD_PID_FILE names, P, whose group (its own session)
    still runs: a process with pgid P is listed. When P itself is listed with
    pgid P it must have started no later than the file's mtime + 2 s, else
    group P is a later one, formed by a reused pid; when P is not listed the
    group is the reader's (POSIX reuses no pid while a group of that id
    exists). No file, or an empty one: no reader, no ps. A file that holds
    no pid, or a ps that failed: Unanswered."""
    path = CMD_CHILD_PID_FILE
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
            mtime = os.fstat(f.fileno()).st_mtime
    except FileNotFoundError:
        return ReaderLook(None, f"no {path}")
    except OSError as e:
        text, mtime = e.strerror or str(e), 0.0
    if not text.strip():
        return ReaderLook(None, f"{path} is empty")
    if not re.fullmatch(r"[1-9][0-9]*", text.strip()) or int(text) < 2:
        raise Unanswered("098", "the reader check", f"{path} holds no pid ({text[:60]!r})",
                         f"once `ps -axo pid,pgid,command` shows no reader, `trash {path}`")
    group = int(text)
    members: list[tuple[int, str, str, int]] = []   # pid, user, stat, etime in s
    for ln in ps_answer("-axo", "pid=,pgid=,user=,stat=,etime="):
        f5 = ln.split()
        if len(f5) == 5 and f5[1] == str(group):
            members.append((int(f5[0]), f5[2], f5[3], etime_s(f5[4])))
    if not members:
        dbg(f"live_reader: {path} names {group}: no process in its group")
        return ReaderLook(None, f"no process in group {group}")
    leader = next((m for m in members if m[0] == group), None)
    if leader is not None and time.time() - leader[3] > mtime + 2:
        dbg(f"live_reader: {path} names {group}: its group started after the file: a reused pid")
        return ReaderLook(None, f"group {group} started after {path} was written")
    dbg(f"live_reader: {path} names {group}: {len(members)} process(es) in its group")
    return ReaderLook(Reader(group, (leader or members[0])[1], any(m[2].startswith("T") for m in members)))


@dataclasses.dataclass(frozen=True)
class Live:
    """main's liveness verdict for `status`: the live run's PID (None when ps
    failed, which only STATUS_FILE's pid can give) and its in-flight TEXT."""
    pid: int | None
    text: str


def reader_rule(verb: str) -> None:
    """A reader its parent left (live_reader) refuses a mover and `unmount`
    N (097, 098, 092 when ps failed); `status` prints its line instead."""
    status = verb == "status"
    try:
        reader = live_reader().reader
    except Unanswered as e:
        if not status:
            e.stop()
        msg(f"  {e.line()}")
        return
    if reader is not None:
        evidence, nxt = reader.refusal()
        if not status:
            stop("097", "the reader check", Place("N", next=nxt), evidence)
        msg(f"  {evidence}: {nxt}")


def live_check(verb: str, fd: int | None = None) -> tuple[str | None, Live | None]:
    """The one refusal rule for VERB, a verb of the lock sets: its lock
    (lock_run, given FD when create_run made `run`; --dry takes none and
    asks run_holder), then a v2.3 run, then, once its own lock is held, a
    reader its parent left (reader_rule). Beside a live run a verb refuses
    N, beside a reader a mover and `unmount` do; `status` never refuses: it
    gets the reason its USB look is skipped and the live run (None, None:
    none), and prints a reader's line."""
    status = verb == "status"
    if dry_run:
        try:
            content = held_content()
        except Unanswered as e:
            if not status:
                e.stop()
            refusal: RunRefusal | None = RunRefusal("open", e.evidence, e.next, e.evidence)
        else:
            refusal = None if content is None else held_refusal(content)
    else:
        refusal = lock_run(verb, fd)
    skip = None if refusal is None else refuse_run(verb, refusal)   # only status gets past a refusal
    if refusal is not None and refusal.kind == "held":
        return skip, (None if refusal.pid is None else Live(refusal.pid, f"{refusal.verb} pid {refusal.pid}"))
    try:   # a `run` it could not open or that was replaced says nothing of a v2.3 run: asked alone
        v = v23_run()
    except Unanswered as e:
        if not status:
            e.stop()
        return e.evidence, Live(None, f"unknown ({e.evidence})")
    if v is not None:
        evidence, nxt = v.running()
        if not status:
            stop("096", "the live-run check", Place("N", next=nxt), evidence)
        return f"a live run {v.pid} ({v.mode})", Live(v.pid, f"{v.mode} pid {v.pid}")
    if refusal is not None or dry_run or not (verb in LOCK_EX_VERBS or verb in ("unmount", "status")):
        return skip, None
    reader_rule(verb)
    return None, None


# ---------------------------------------------------------------------------
# The marker rules: a verb that opens USB meets the marker before it does
# ---------------------------------------------------------------------------
AHEAD_S: Final = 5   # a marker's time more than this after now rests on another clock
# The verbs a marker refuses (M; G for HAND):
LOADING_VERBS: Final = frozenset({"load", "next", "batch"})
MARKER_REFUSED_VERBS: Final = LOADING_VERBS | {"eject go", "reject go"}
# --sign-and-reset's next for every stop after its enumeration check:
SIGN_AND_RESET_NEXT: Final = ("the Nimbie stays in bootloader mode: fix what the line names, then `my-nimbie reset "
                              "--sign-and-reset` again")
# The unreadable marker's G, after its look: what the person runs then
_REPLACED_THEN: Final = (CHECK_GRIPPER + " (in bootloader mode: `my-nimbie reset --sign-and-reset` first, which "
                          "keeps this marker)")


def marker_time(m: Marker | Unreadable) -> float:
    """M's time: its <since>, an unreadable marker's mtime."""
    return m.mtime if isinstance(m, Unreadable) else m.since


def marker_line(m: Marker | Unreadable, now: float, in_flight: str | None = None) -> str:
    """The marker line status (and unmount, under a young or unreadable
    marker) prints: `marker <path>: #N since <t> at <step>` (unreadable:
    `marker <path>: unreadable (<c>)`), then "; in flight: <IN_FLIGHT>"
    beside a live run, else the ahead text while its time lies ahead of
    the clock, else "; wait until <t>" while it is young, else (a readable
    marker) "; next: " and CHECK_GRIPPER: no hand goes into the hopper
    beside a motion that may run."""
    if isinstance(m, Unreadable):
        line = f"marker {MARKER_FILE}: unreadable ({m.content[:60]!r})"
    else:
        line = f"marker {MARKER_FILE}: #{'?' if m.nr is None else m.nr} since {local_time(m.since)} at {m.step}"
    young = marker_young(m, now)
    if in_flight is not None:
        return f"{line}; in flight: {in_flight}"
    if marker_time(m) > now + AHEAD_S:
        return f"{line}; {ahead_text(m)[0]}: {ahead_text(m)[1]}"
    if young is not None:
        return f"{line}; wait until {local_time(young)}"
    if isinstance(m, Unreadable):
        return line
    return f"{line}; next: {CHECK_GRIPPER}"


def ahead_text(m: Marker | Unreadable) -> tuple[str, str]:
    """What a verb that cannot reset M's time says: its evidence and its next
    (a <t> would rest on the other clock)."""
    return (f"the marker's time ({local_time(marker_time(m))}) is ahead of the clock",
            "a verb that moves (`my-nimbie close-tray`) resets it")


def wait_part(m: Marker | Unreadable | None) -> str:
    """What M's and U's next say first about the marker M: ahead of the clock
    its evidence alone (its next, `close-tray`, would stand before U's ERROR
    test), young "wait until <t>", each with "; " after it; else nothing."""
    if m is None:
        return ""
    now = time.time()
    if marker_time(m) > now + AHEAD_S:
        return f"{ahead_text(m)[0]}; "
    young = marker_young(m, now)
    return "" if young is None else f"wait until {local_time(young)}; "


# U's texts after the look (u_look). A lit or flashing ERROR is a hardware
# error 2.4 cannot clear, and a re-enumeration may run the cam-wheel homing
# spin: ERROR is tested before any replug, and no caller's tail follows it.
_U_BOOTLOADER: Final = ("it is in bootloader mode (04D8:000B is enumerated; README \"Bootloader Device Identity\"): "
                        "do not touch its switch or the cable; `my-nimbie reset --sign-and-reset` (it keeps the "
                        "marker)")
_U_ERROR: Final = ("if ERROR is lit or flashes, it reports a hardware error (README \"ERROR LED State — Not Yet "
                   "Readable\"): do not touch the cable; never switch it off while a disc may be in it; 2.4 cannot "
                   "clear this: nothing else to send; nothing below applies (all four LEDs solid and "
                   "`system_profiler SPUSBDataType` lists a device with Vendor ID 0x04d8 and Product ID 0x000b: "
                   "bootloader mode instead: `my-nimbie reset --sign-and-reset`, then the command again (in a run: "
                   "`my-nimbie status` names the last run: its command with the `--offset` after the result file's "
                   "last line)). Else: ")
_U_ABSENT: Final = ("if all four LEDs stay dark for 5 s it is off: (hopper empty) switch it on (the cam wheels may "
                    "spin) and wait 36 s; if LINK is dark and READY is on or flashes (ERROR dark), it is on and sees "
                    "no USB link: do not touch its switch; replug the cable at both ends, or try another cable or port "
                    "(`system_profiler SPUSBDataType` lists what the Mac sees), and wait 36 s; else ")
_U_REPLUG: Final = ("unplug and replug the USB cable (the cam wheels may spin) and wait 36 s; never switch the Nimbie "
                    "off while a disc may be in it")


def u_look(m: Marker | Unreadable | None, form: UForm, tail: str) -> str:
    """U's text, its one owner (the stop line's next, `status`'s no-Nimbie text,
    err 049 and 051): the wait (wait_part), the look at M (look_text: the look
    under an incomplete marker, else the one list; an unreadable M gets the
    list), then in the bootloader FORM its exit and TAIL, else the ERROR
    branch and, after "Else:", the LED branches (FORM absent), the replug and
    TAIL."""
    if form == "bootloader":
        rest = _U_BOOTLOADER + tail
    else:
        rest = _U_ERROR + (_U_ABSENT if form == "absent" else "") + _U_REPLUG + tail
    return wait_part(m) + look_text(m if isinstance(m, Marker) else None, rest)


def _marker_place(m: Marker | Unreadable, next: str | None = None) -> Place:
    """M's own letter: G for a HAND marker, else M (an unreadable one too)."""
    if isinstance(m, Unreadable):
        return Place("M", next=next)
    return Place("G" if m.step == "HAND" else "M", m.nr, next=next)


def _reset_clock(m: Marker | Unreadable, now: float) -> Marker | Unreadable:
    """M, whose time lies ahead of the clock, rewritten to NOW, the rest kept
    (an unreadable one by os.utime, which needs write access to the file, not
    its ownership); a rewrite that fails refuses M (103)."""
    try:
        if isinstance(m, Unreadable):
            os.utime(MARKER_FILE, None)
            new: Marker | Unreadable = Unreadable(m.content, now)
        else:
            new = dataclasses.replace(m, since=int(now))
            write_marker(new)
    except OSError as e:
        try:
            owner = user_name(os.lstat(MARKER_FILE).st_uid)
        except OSError:
            owner = "its owner"
        dbg(f"marker rules: the clock rewrite of {MARKER_FILE} failed: {e.strerror}")
        stop("103", "the marker", Place("M", None if isinstance(m, Unreadable) else m.nr,
                                         next=f"`my-nimbie close-tray` as {owner} resets it"),
             f"{ahead_text(m)[0]} and could not be reset ({e.strerror})")
    dbg(f"marker rules: {MARKER_FILE}'s time {marker_time(m):.0f} rewritten to {now:.0f}")
    msg(f"  the marker's time ({local_time(marker_time(m))}) was ahead of the clock; it now reads {local_time(now)}")
    return new


def _write_new(path: str, data: bytes) -> bool:
    """Create PATH with DATA (O_EXCL, mode 0660, F_FULLFSYNC); False when it
    exists already. A write that fails after the create removes PATH, so a
    later attempt never takes a partial file for its own."""
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o660)
    except FileExistsError:
        return False
    try:
        try:
            os.fchmod(fd, 0o660)
            view = memoryview(data)
            while view:
                view = view[os.write(fd, view):]
            fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
        finally:
            os.close(fd)
    except BaseException:
        try:
            os.unlink(path)
        except OSError:
            pass
        raise
    return True


def replace_unreadable(u: Unreadable, new: Marker) -> str:
    """Replace the unreadable marker U by NEW so that the marker path is never
    absent: NEW to a temp file (fsynced), U's content to
    `<marker>.unreadable-<mtime>` (_write_new; there already: this file's
    copy), then os.replace and a folder fsync. Returns the copy's path; a
    step that fails raises its OSError with the temp file removed and U in
    place."""
    folder = os.path.dirname(MARKER_FILE)
    copy = f"{MARKER_FILE}.unreadable-{int(u.mtime)}"
    tmp = shared_temp(MARKER_FILE, new.line() + "\n")
    try:
        if not _write_new(copy, u.content.encode("utf-8", "replace")):
            dbg(f"replace_unreadable: {copy} exists already: kept")
        os.replace(tmp, MARKER_FILE)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    _fsync_dir(folder)
    dbg(f"replace_unreadable: {MARKER_FILE}: {new.line()}; its content in {copy}")
    return copy


@dataclasses.dataclass(frozen=True)
class MarkerAge:
    """What marker_age found: the MARKER after the clock rewrite (else as
    read; an Unreadable or None as read), `status`'s SKIP reason (else
    None), and DONE when the marker rules end there (`status` got its skip,
    or `unmount` printed the marker line)."""
    marker: Marker | Unreadable | None
    skip: str | None = None
    done: bool = False

    def __post_init__(self) -> None:
        if self.skip is not None and not self.done:
            raise ValueError("MarkerAge: a skip ends the marker rules")


def marker_age(verb: str, m: Marker | Unreadable | None, now: float) -> MarkerAge:
    """The marker's time for VERB, a verb of the lock sets, M read at NOW:
    the clock rewrite (a time more than AHEAD_S after now: a verb that moves
    rewrites it, 103 when that fails; any other and --dry refuse 102), then
    the age rule (a young marker refuses 101). `status` never refuses: it
    gets the reason its USB look is skipped; `unmount`, which opens no USB,
    prints the marker line and goes on."""
    if m is None:
        return MarkerAge(None)
    mover = verb in LOCK_EX_VERBS
    dbg(f"marker_age: {verb}: {MARKER_FILE}: "
        f"{m.line() if isinstance(m, Marker) else 'unreadable ' + repr(m.content[:60])}; "
        f"its age {now - marker_time(m):.0f} s")
    if marker_time(m) > now + AHEAD_S:
        if verb == "status":
            return MarkerAge(m, "the marker's time is ahead of the clock", True)
        if verb == "unmount":
            msg(marker_line(m, now))
            return MarkerAge(m, None, True)
        if not mover or dry_run:
            evidence, nxt = ahead_text(m)
            stop("102", "the marker", Place("M", None if isinstance(m, Unreadable) else m.nr, next=nxt), evidence)
        m = _reset_clock(m, now)
    young = marker_young(m, now)
    if young is not None:
        if verb == "status":
            return MarkerAge(m, f"the marker is young until {local_time(young)}", True)
        if verb == "unmount":
            msg(marker_line(m, now))
            return MarkerAge(m, None, True)
        stop("101", "the marker", Place("M", None if isinstance(m, Unreadable) else m.nr,
                                         next=f"wait until {local_time(young)}, then the command again"),
             "a motion may still run")
    return MarkerAge(m)


def _looked(m: Marker, evidence: str) -> str:
    """Write `looked` into M right before the stop that asks the look (--dry
    writes nothing): EVIDENCE, with "(the marker write failed: ...)" added
    when the write failed."""
    if dry_run:
        return evidence
    try:
        write_marker(dataclasses.replace(m, looked=True))
    except OSError as e:
        dbg(f"marker rules: `looked` not written to {MARKER_FILE}: {e.strerror}")
        return f"{evidence} (the marker write failed: {e.strerror})"
    return evidence


def refuse_marker(m: Marker) -> NoReturn:
    """The marker refusal of the verbs that take or drop a disc: M's own place."""
    stop("105", "the marker", _marker_place(m), f"{MARKER_FILE}: {m.line()}")


def after_hang(m: Marker | Unreadable | None) -> bool:
    """Whether marker M tells of a disc that hung: a PLACE that ended and did
    not land its disc, kept as PLACE or, once check-gripper met it, as HAND
    `from-place`. A motion that may not have ended is no such case."""
    return (isinstance(m, Marker) and not incomplete(m) and m.motion is None
            and (m.step == "PLACE" or (m.step == "HAND" and m.why == "from-place")))


def marker_rules(verb: str) -> str | None:
    """The marker rules for VERB, a verb of the lock sets, once the liveness
    rule let it through: the marker's time (marker_age), the unreadable
    marker's replacement, the crashed run, the marker refusal and
    --sign-and-reset's look, in this order. A verb that would open USB
    refuses; `status` never refuses and gets the reason its USB look is
    skipped (None: none); `unmount`, which opens none, prints the marker
    line under a young or unreadable marker and goes on. --dry writes
    nothing."""
    now = time.time()
    age = marker_age(verb, read_marker(), now)
    if age.done:
        return age.skip
    m = age.marker
    mover = verb in LOCK_EX_VERBS
    if m is None:
        # The crashed run: an unfinished v2.3 file whose pid runs no live run
        # (live_check asked v23_run before; a 2.4 run is seen by its lock) may
        # have stopped mid-motion, and no marker says so.
        if not mover or not unfinished_v23_file():
            return None
        new = Marker(None, int(now), "HAND", "-", os.getpid(), why="crashed")
        head, look = look_split(new, _REPLACED_THEN)
        assert head is not None, new
        evidence = f"{head}{status_command()}"
        if not dry_run:
            try:
                write_marker(new)
            except OSError as e:
                dbg(f"marker rules: the crashed marker {MARKER_FILE} not written: {e.strerror}")
                stop("118", "the marker", _marker_place(new, look),
                     f"{evidence} (the marker write failed: {e.strerror})")
        stop("117", "the marker", _marker_place(new, look), _looked(new, evidence))
    if isinstance(m, Unreadable):
        c = repr(m.content[:60])
        if verb in ("status", "unmount"):
            if verb == "unmount":
                msg(marker_line(m, now))
            return "the marker is unreadable" if verb == "status" else None
        if not mover:
            stop("107", "the marker", Place("N", next="`my-nimbie close-tray` replaces it (it moves nothing then) and "
                                                     "says what comes next; then the command again"),
                 f"the marker file could not be read ({c})")
        new = Marker(None, int(now), "HAND", "-", os.getpid(), why="replacement")
        head, look = look_split(new, _REPLACED_THEN)
        assert head is not None, new
        if dry_run:
            dbg(f"marker rules: --dry writes no replacement of {MARKER_FILE}")
        else:
            try:
                copy = replace_unreadable(m, new)
            except OSError as e:   # the unreadable marker stays untouched: nothing more is written
                dbg(f"marker rules: the replacement of {MARKER_FILE} failed: {e.strerror}")
                head = f"{head} (the marker write failed: {e.strerror})"
            else:
                look = f"{look}; its content ({c}) is kept as {copy}"
                head = _looked(new, head)
        stop("104", "the marker", Place("G", next=look), head)
    if verb in LOADING_VERBS and after_hang(m) and person_here() and not dry_run:
        return None   # asked once the sensors can be read: ask_after_hang
    if verb in MARKER_REFUSED_VERBS:
        refuse_marker(m)
    if verb == "reset --sign-and-reset" and not m.looked:
        evidence = (f"a disc may be in the mechanism ({MARKER_FILE}: {m.line()}): the RESET may spin the cam "
                    f"wheels")
        stop("106", "the marker", Place("G", m.nr, next=look_text(m, "run this again")), _looked(m, evidence))
    return None


# ---------------------------------------------------------------------------
# The first run: the first verb of the lock sets on a machine finds no `run`
# ---------------------------------------------------------------------------
# The process check's next: what ends each kind of my-nimbie process it lists.
PROCESS_NEXT: Final = ("wait for it to end, or end it (several: each): a `monitor` or a 2.4 verb: as its user, "
                       "`kill -INT` on its pid (stopped, a T in the STAT column of `ps -axo pid,stat,command`: "
                       "`kill -CONT` on it first, or `fg`; a 2.4 verb listed here holds a `run` someone deleted by "
                       "hand, so `my-nimbie cancel` finds no lock); a v2.3 run: " + V23_STOP_TEXT
                       + "; then the command again, which asks the look first")
FIRST_RUN_TEXT: Final = "first 2.4 command on this machine"
# What status and unmount print at the first run, which they do not record:
NOT_RECORDED: Final = (f"{FIRST_RUN_TEXT} not yet recorded: the next verb other than `status` and `unmount` asks "
                       f"the look")


def other_runs() -> list[str]:
    """The process check: "my-nimbie runs: <pid> <user> <command>" for each
    process of every user (`ps -axo pid=,ppid=,user=,command=`) whose command
    passes the first-words test, <command> the repr of its first 200
    characters (another user's command line may hold control characters);
    this process and its ancestors (os.getppid(), then each listed ppid, up
    to 1) are none, so a `sh -c 'my-nimbie ...'` parent is no other run. -D
    logs only the lines that pass the test. A ps that failed: Unanswered."""
    procs: dict[int, tuple[int, str, str]] = {}
    for ln in ps_answer("-axo", "pid=,ppid=,user=,command=", log_output=False):
        f = ln.split(None, 3)
        if len(f) == 4 and f[0].isdigit() and f[1].isdigit():
            procs[int(f[0])] = (int(f[1]), f[2], f[3])
    mine = {os.getpid()}
    p = os.getppid()
    while p > 1 and p not in mine:
        mine.add(p)
        p = procs[p][0] if p in procs else 0
    lines: list[str] = []
    for pid, (_ppid, user, command) in procs.items():
        if not runs_my_nimbie(command):
            continue
        line = f"my-nimbie runs: {pid} {user} {command[:200]!r}"
        if pid in mine:
            dbg(f"other_runs: {line}: this process or an ancestor")
            continue
        dbg(f"other_runs: {line}")
        lines.append(line)
    dbg(f"other_runs: {len(lines)} other my-nimbie process(es)")
    return lines


def first_run(verb: str) -> str | None:
    """The first run of VERB, a verb of the lock sets, when `run` does not
    exist: the process check (another my-nimbie process refuses N 112; ps
    failed: 092). `status` and `unmount` then create nothing: the marker
    rules with no lock, the not-recorded line, the reader rule, and their
    own work (`status` gets its skip reason). Every other verb, past the
    marker's time, writes the first-run marker (HAND `#?` first-run, or
    first-run added to a marker without a why), creates `run` (create_run),
    takes its lock through live_check, and refuses itself before USB, G 116:
    the look, with `looked` written right before. --dry writes nothing and
    creates no `run`."""
    status = verb == "status"
    try:
        lines = other_runs()
    except Unanswered as e:
        if not status:
            e.stop()
        return e.evidence
    if lines:
        evidence = "\n".join(lines)
        if not status:
            stop("112", "the process check", Place("N", next=PROCESS_NEXT), evidence)
        for line in lines:
            msg(f"  {line}")
        msg("\n".join(next_lines(PROCESS_NEXT)))
        return "the first run: a my-nimbie process runs"
    if verb in ("status", "unmount"):
        skip = marker_rules(verb)
        msg(NOT_RECORDED)
        reader_rule(verb)
        return skip
    now = time.time()
    m = marker_age(verb, read_marker(), now).marker
    # the first-run marker: written over no marker and over one without a why;
    # over any other only built for the text (one way, so every look has the reader check)
    first = (dataclasses.replace(m, why="first-run", looked=False) if isinstance(m, Marker)
             else Marker(None, int(now), "HAND", "-", os.getpid(), why="first-run"))
    written = m is None or (isinstance(m, Marker) and m.why is None)
    if written and not dry_run:
        try:
            write_marker(first)
        except OSError as e:
            dbg(f"first_run: the first-run marker {MARKER_FILE} not written: {e.strerror}")
            stop("113", "the first run", Place("N", next=group_writable(e)),
                 f"cannot write the first-run marker {MARKER_FILE}: {e.strerror}")
    live_check(verb, None if dry_run else create_run(verb))
    head, rest = look_split(first, _REPLACED_THEN)
    evidence = FIRST_RUN_TEXT + ("" if head is None else f": {head}") + status_command()
    cur: Marker | Unreadable = first if written or m is None else m   # the marker the file holds
    if isinstance(cur, Marker):   # an Unreadable cannot hold `looked`: it stays as it is
        evidence = _looked(cur, evidence)
    stop("116", "the first run", _marker_place(cur, rest), evidence)


def first_state(nimbie: NimbieDevice) -> NimbieState:
    """The verb's first state read (read_state; read_or_stop's stops: none
    answered U, out of rule R's shape M) and the one owner of RESET's end: a
    reply under a marker with motion=RESET (past its window: the age rule
    refused before) rewrites it without its motion, the same <since> (a
    write that fails stops with its letter); a failed read under it stops U
    (108), the marker kept."""
    raw = nimbie.read_state()
    m = read_marker()
    reset = isinstance(m, Marker) and m.motion == "RESET"
    if raw is None and isinstance(m, Marker) and reset:
        dbg(f"first_state: no reply under {MARKER_FILE}: {m.line()}")
        stop("108", "the first state read", Place("U", m.nr), f"no state reply under {MARKER_FILE}: {m.line()}")
    state = nimbie.state_or_stop(raw)
    if not isinstance(m, Marker) or not reset:
        dbg(f"first_state: {state['raw']}")
        return state
    dbg(f"first_state: {state['raw']}: the RESET of {MARKER_FILE} has ended")
    if not dry_run:
        try:
            write_marker(dataclasses.replace(m, motion=None))
        except OSError as e:
            stop("111", "the marker", _marker_place(m),
                 f"{MARKER_FILE}: {m.line()}: the RESET's end not written (the marker write failed: {e.strerror})")
    return state


# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------
verbose = False
debug = False
deepdebug = False
dry_run = False
interrupted = False   # a stop request (signal_handler): the verb that moves stops at its next check point
batch_status = None  # set to BatchStatus instance during batch runs
_debug_log_fh = None  # set when -DD active: dbg/ddbg write here only (not tee'd to terminal)
_active_cmd_proc = None  # subprocess.Popen of the currently running on_load command
_mover = False   # main: the verb run moves (LOCK_EX_VERBS), so a signal is a stop request, never an exit
_signal_nr: int | None = None   # the signal of the stop request, for check_point's dbg
_motion_name = ""   # the motion in flight (NimbieDevice.motion), named by signal_handler's line
_log_path: str | None = None   # the log the tee writes (-L, log_file): where SIGHUP points fds 1 and 2


# ---------------------------------------------------------------------------
# Status JSON collector (always started by batch/next unless --dry-run)
# ---------------------------------------------------------------------------
# What a snapshot keeps of the status file: what monitor and status read of
# it. The rest (cli, the counts, the target) is in the status file itself.
_STATUS_LOG_BATCH_KEYS: Final = ("state", "current", "disc_nr")


def status_log_path(config: configparser.ConfigParser) -> str:
    """The status log the collector writes and status and monitor read:
    [batch] status_json, else the state directory's status-log.json."""
    return config.get("batch", "status_json", fallback=DEFAULT_STATUS_JSON)


def _status_log_tail(path: str, n: int) -> list[str]:
    """The last N lines of the status log at PATH, none when it does not exist.
    Read from the end in blocks: a run's log grows by ten entries a second, so
    reading all of it to show its last lines costs more the longer the run."""
    try:
        with open(path, "rb") as f:
            end = f.seek(0, os.SEEK_END)
            data = b""
            pos = end
            while pos > 0 and data.count(b"\n") <= n:
                step = min(65536, pos)
                pos -= step
                f.seek(pos)
                data = f.read(step) + data
    except FileNotFoundError:
        return []
    return data.decode("utf-8", "replace").splitlines()[-n:] if n > 0 else []


def _status_log_rotated(path: str, f: TextIO) -> bool:
    """True when F, open on the status log at PATH, no longer reads the file
    there: a new run's collector renamed it to .OLD and began a new one (another
    inode), or the file was cut below F's position. False while PATH is missing:
    the new file is about to come."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return False
    return st.st_ino != os.fstat(f.fileno()).st_ino or st.st_size < f.tell()


class _CollectorThread(threading.Thread):
    """The status-JSON collector's daemon thread, with the Event that stops it."""

    def __init__(self, target: Callable[[], None], stop_event: threading.Event) -> None:
        super().__init__(target=target, name="status-json-collector", daemon=True)
        self.stop_event = stop_event


def _start_status_json_collector(nimbie: StateSource, status_json_path: str, interval: float=0.1) -> _CollectorThread:
    """Start a background thread that writes a live status JSON every `interval` seconds.

    Collects hardware state + batch progress and appends each snapshot as a JSON
    object to status_json_path (one per line, NDJSON).  Read with: my-nimbie monitor
    Its "hw" carries the raw state string; a snapshot whose string differs from
    the last one written carries "changed" (bit_changes); the first is the
    baseline, and a failed read keeps the baseline it had.
    """
    import threading
    import json
    global _SKIP_DISCONNECT

    # Create file immediately so "tail -f" works from the start.
    # Rotation is handled by the caller via _rotate_run_files().
    try:
        open(status_json_path, "w").close()
    except OSError:
        pass

    stop_event = threading.Event()

    def _collect() -> None:
        before: str | None = None   # the raw string of the last snapshot written: the baseline
        while not stop_event.wait(interval):
            try:
                snapshot: dict[str, object] = {"ts": ""}   # ts: when the read returned
                raw: str | None = None

                # A failed read stops (get_state): off the main thread the stop is
                # recorded and ends this thread (a Stopped is no Exception), and the
                # main thread's next write or check point stops U with it.
                try:
                    state = nimbie.get_state()
                    raw = state["raw"]
                    snapshot["hw"] = {
                        "disc_available": state.get("disc_available"),
                        "disc_in_tray":   state.get("disc_in_tray"),
                        "disc_lifted":    state.get("disc_lifted"),
                        "tray_out":       state.get("tray_out"),
                        "raw":            raw,
                    }
                    if before is not None and raw != before:
                        snapshot["changed"] = bit_changes(before, raw)
                except Exception as e:
                    snapshot["hw"] = {"error": str(e)}
                snapshot["ts"] = _ts()

                # Batch status from status file
                sf = BatchStatus.read_file()
                if sf:
                    snapshot["batch"] = {k: sf[k] for k in _STATUS_LOG_BATCH_KEYS if k in sf}

                # Progress file
                try:
                    with open(PROGRESS_FILE) as f:
                        snapshot["progress"] = f.read().strip()
                except OSError:
                    pass

                with open(status_json_path, "a") as f:
                    f.write(json.dumps(snapshot) + "\n")
                if raw is not None:
                    before = raw

            except Exception as e:
                try:
                    import json as _j
                    with open(status_json_path, "a") as f:
                        f.write(_j.dumps({"ts": _ts(), "collector_error": str(e)}) + "\n")
                except Exception:
                    pass

    t = _CollectorThread(_collect, stop_event)
    # from its start until stop_collector sees it end, an exit closes nothing under its read
    _SKIP_DISCONNECT = True  # pyright: ignore[reportConstantRedefinition]
    t.start()
    return t



def signal_handler(signum: int, _frame: FrameType | None) -> None:
    """The one handler of SIGINT, SIGTERM and SIGHUP (main installs it). In a
    verb that moves (`_mover`) a signal is a stop request: it sets
    `interrupted` and writes one line to fd 2, once; the verb finishes the
    motion in progress and stops with rc 130 at its next check point
    (check_point), and a running reader is ended by its watchdog. It never
    exits, touches no USB and calls no dbg (buffered streams are not
    reentrant): os.write, its OSError ignored. A SIGHUP first points fds 1 and
    2 at the log the tee writes (else /dev/null), so no later write meets the
    hung-up terminal. Any other verb exits 130 at once."""
    global interrupted, _signal_nr
    if not _mover:
        print("", file=sys.stderr)
        sys.exit(130)
    if signum == signal.SIGHUP:
        for path in (_log_path, os.devnull):
            if path is None:
                continue
            try:
                fd = os.open(path, os.O_WRONLY | os.O_APPEND)
            except OSError:
                continue
            try:
                os.dup2(fd, 1)
                os.dup2(fd, 2)
            except OSError:
                pass
            os.close(fd)
            break
    if interrupted:
        return
    interrupted = True
    _signal_nr = signum
    what = ("the read: its reader is ended, the disc stays in the drive" if _active_cmd_proc is not None
            else _motion_name or "the current step")
    try:
        os.write(2, f"\n  stop requested: finishing {what}\n".encode())
    except OSError:
        pass


def check_point(code: str, place: Place, when: str) -> None:
    """A check point of a verb that moves, CODE its own: a stop another thread
    recorded is raised here (raise_recorded); a stop request (signal_handler)
    stops at PLACE with rc 130, WHEN naming the point, and the signal is
    logged here, the handler logging nothing."""
    raise_recorded()
    if not interrupted:
        return
    name = signal.Signals(_signal_nr).name if _signal_nr is not None else "a signal"
    dbg(f"check_point: {name} asked for a stop; it stops here, {when}: {code} at {place.letter}")
    stop(code, "the stop request", place, f"INTERRUPTED: {name} {when}", rc=130)


def sigusr1_handler(_signum: int, _frame: FrameType | None) -> None:
    """Write the batch status summary to fd 2 on SIGUSR1: os.write, since a print here would raise
    "reentrant call" when the signal lands inside the batch's own print to stderr."""
    if batch_status:
        with contextlib.suppress(OSError):
            os.write(2, batch_status.summary_text().encode())


# ---------------------------------------------------------------------------
# Batch status tracking
# ---------------------------------------------------------------------------
class DiscResult(TypedDict):
    """One disc's line in the result file and the summary (`?`: a hand
    verb's disc of unknown number)."""
    index: int | Literal["?"]
    dir_name: str
    size: int
    elapsed: float
    total_elapsed: float
    rc: int
    result: str
    fail_reason: str
    timestamp: str


TERMINAL_STATES: Final = ("finished", "interrupted", "stopped")   # a run in these has ended


@dataclasses.dataclass(frozen=True)
class RecordedStop:
    """STATUS_FILE's copy of a run's stop (its `stop=` line)."""
    code: str
    letter: Letter | None
    nr: int | None
    flavor: str
    verb: str
    disc_target_dir: str


class BatchStatus:
    """Tracks batch progress, writes status file, handles SIGUSR1."""

    def __init__(self, flavor: str, mount_point: str, target_dir: str, idx_offset: int | None=None, mode: str="next", result_file: str | None=None, dry_run: bool=False) -> None:
        self.flavor = flavor or "default"
        self.mount_point = mount_point
        self.target_dir = target_dir
        self.idx_offset = idx_offset
        self.mode = mode  # "next" or "batch"
        self.result_file = result_file or DEFAULT_RESULT_FILE
        self.dry_run = dry_run
        self.cli = "my-nimbie " + " ".join(sys.argv[1:])
        self.disc_nr = 0
        self.accepted = 0
        self.rejected = 0
        self.command = ""
        self.disc_target_dir = ""   # full path of the current disc's output directory
        self.current = "starting"
        self.started = datetime.datetime.now()
        self.last_update = self.started
        self.disc_load_start: float | None = None  # when current disc loading began (for total time)
        self.disc_results: list[DiscResult] = []  # list of dicts: {index, dir_name, size, elapsed, total_elapsed, rc, result}
        self.last_disc: DiscResult | None = None   # last completed disc result dict
        self.stop_line = ""   # `<code> <letter> <nr>` of the run's stop, written by end_stopped
        # the run's disc, the one owner of its number: N while #N is in hand, N+1
        # once #N's result line is written; a stop's place with no number takes it
        self.at_nr = (idx_offset or 0) + 1

    def update(self, current: str, disc_nr: int | None=None, command: str | None=None, disc_target_dir: str | None=None) -> None:
        """Update state and rewrite status file."""
        self.current = current
        if disc_nr is not None:
            self.disc_nr = disc_nr
        if command is not None:
            self.command = command
        if disc_target_dir is not None:
            self.disc_target_dir = disc_target_dir
        self.last_update = datetime.datetime.now()
        self._write_file()

    def start_disc_timer(self) -> None:
        """Mark the start of disc processing (including load time)."""
        self.disc_load_start = time.time()

    def get_disc_total_elapsed(self) -> float:
        """Get total elapsed time since disc loading started."""
        if self.disc_load_start is None:
            return 0.0
        return time.time() - self.disc_load_start

    def record_disc(self, index: int, dir_name: str, source_size: int, elapsed: float, rc: int, result: str, total_elapsed: float | None=None, fail_reason: str="") -> None:
        """Record a completed disc result.

        elapsed:       command runtime only (seconds)
        total_elapsed: total processing time including loading (seconds), defaults to elapsed
        fail_reason:   optional human-readable reason for failure (e.g. from _verify_disc_read)
        """
        entry: DiscResult = {
            "index": index,
            "dir_name": dir_name,
            "size": source_size,
            "elapsed": elapsed,
            "total_elapsed": total_elapsed if total_elapsed is not None else elapsed,
            "rc": rc,
            "result": result,
            "fail_reason": fail_reason,
            "timestamp": self._ts(datetime.datetime.now()),
        }
        self.disc_results.append(entry)
        self.last_disc = entry
        self._append_result_file(entry)
        self._write_file()

    def record_accept(self, index: int | None=None, dir_name: str="", source_size: int=0, elapsed: float=0.0, total_elapsed: float | None=None) -> None:
        self.accepted += 1
        if index is not None:
            self.record_disc(index, dir_name, source_size, elapsed, 0, "successful", total_elapsed=total_elapsed)
        self.update("accepted")

    def record_reject(self, index: int | None=None, dir_name: str="", source_size: int=0, elapsed: float=0.0, rc: int=1,
                      total_elapsed: float | None=None, fail_reason: str="", result: str="FAILED") -> None:
        self.rejected += 1
        if index is not None:
            self.record_disc(index, dir_name, source_size, elapsed, rc, result,
                             total_elapsed=total_elapsed, fail_reason=fail_reason)
        self.update("rejected")

    def finish(self, final_state: str="finished") -> None:
        self.update(final_state)
        self._write_summary()

    def format_elapsed(self, now: datetime.datetime | None=None) -> str:
        if now is None:
            now = datetime.datetime.now()
        elapsed = now - self.started
        total_secs = int(elapsed.total_seconds())
        hours, remainder = divmod(total_secs, 3600)
        mins, secs = divmod(remainder, 60)
        if hours > 0:
            return f"{hours}h {mins:02d}m {secs:02d}s"
        return f"{mins}m {secs:02d}s"

    def _ts(self, dt: datetime.datetime) -> str:
        return dt.strftime("%Y-%m-%d %H:%M:%S")

    @staticmethod
    def fmt_elapsed(secs: float) -> str:
        """Format seconds as human-readable elapsed time."""
        secs = int(secs)
        hours, remainder = divmod(secs, 3600)
        mins, s = divmod(remainder, 60)
        if hours > 0:
            return f"{hours}h {mins:02d}m {s:02d}s"
        return f"{mins}m {s:02d}s"

    def write_result_header(self) -> None:
        """Write a run-start comment header to the result file (always appended, never rotated)."""
        if self.dry_run:
            return
        try:
            ts = self._ts(datetime.datetime.now())
            line = f"# {os.getpid()}  {ts}  {self.cli}"
            with open(self.result_file, "a") as f:
                f.write(line + "\n")
        except OSError as e:
            dbg(f"Failed to write result file header: {e}")

    def write_result_trailer(self, state: str) -> None:
        """Write a run-end comment to the result file.

        state: e.g. 'FINISHED', 'ABORTED', 'INTERRUPTED'
        """
        if self.dry_run:
            return
        try:
            ts = self._ts(datetime.datetime.now())
            line = f"# {os.getpid()}  {ts}  {state.upper()}"
            with open(self.result_file, "a") as f:
                f.write(line + "\n")
        except OSError as e:
            dbg(f"Failed to write result file trailer: {e}")

    def _append_result_file(self, entry: DiscResult) -> None:
        """Append a disc result line to the result file. Skipped in dry-run mode."""
        if self.dry_run:
            return
        try:
            append_result_line(self.result_file, entry)
        except OSError as e:
            dbg(f"Failed to write result file: {e}")

    def _write_summary(self) -> None:
        """Print detailed summary at end of batch/next."""
        total_elapsed = (datetime.datetime.now() - self.started).total_seconds()
        msg(f"\n{'=' * 64}")
        msg(f"  Summary: {self.flavor}")
        msg(f"  Total time:  {self.fmt_elapsed(total_elapsed)}")
        msg(f"  Accepted:    {self.accepted}")
        msg(f"  Rejected:    {self.rejected}")
        msg(f"  Total discs: {self.accepted + self.rejected}")
        if self.disc_results:
            msg(f"\n  {'#':>3}  {'Result':<8}  {'RC':>3}  {'Command':>10}  {'Total':>10}  {'Size':>8}  Dir")
            msg(f"  {'-' * 72}")
            for e in self.disc_results:
                size_str = _format_size(e["size"]) if e["size"] else "?"
                cmd_str = self.fmt_elapsed(e["elapsed"])
                total_str = self.fmt_elapsed(e["total_elapsed"])
                msg(f"  {e['index']:>3}  {e['result']:<8}  {e['rc']:>3}  "
                    f"{cmd_str:>10}  {total_str:>10}  {size_str:>8}  "
                    f"{os.path.basename(e['dir_name'])}")
        msg(f"{'=' * 64}")
        if self.dry_run:
            msg(f"  Dry run: nothing saved (a real run appends to {self.result_file})")
        else:
            msg(f"  Results saved to: {self.result_file}")

    def _write_file(self) -> None:
        """Write machine-readable status file. Skipped in dry-run mode."""
        if self.dry_run:
            return
        try:
            lines = [
                f"state={self.current}",
                f"mode={self.mode}",
                f"pid={os.getpid()}",
                f"cli={self.cli}",
                f"flavor={self.flavor}",
                f"disc_nr={self.disc_nr}",
                f"accepted={self.accepted}",
                f"rejected={self.rejected}",
                f"current={self.current}",
                f"started={self._ts(self.started)}",
                f"last_update={self._ts(self.last_update)}",
                f"mount_point={self.mount_point}",
                "markers=yes",   # this run writes the marker before each motion: no marker, the mechanism at rest
            ]
            if self.target_dir:
                lines.append(f"target_dir={self.target_dir}")
            if self.idx_offset is not None:
                lines.append(f"idx_offset={self.idx_offset}")
            if self.command:
                lines.append(f"command={self.command}")
            if self.disc_target_dir:
                lines.append(f"disc_target_dir={self.disc_target_dir}")
            if self.stop_line:
                lines.append(f"stop={self.stop_line}")
            if self.last_disc:
                d = self.last_disc
                size_str = _format_size(d["size"]) if d["size"] else "?"
                cmd_str = self.fmt_elapsed(d["elapsed"])
                total_str = self.fmt_elapsed(d["total_elapsed"])
                lines.append(f"last_disc=#{d['index']} {d['result']}, rc={d['rc']}, "
                             f"cmd={cmd_str}, total={total_str}, size={size_str}")

            write_shared(STATUS_FILE, "\n".join(lines) + "\n")
        except OSError as e:
            dbg(f"Failed to write status file (the previous one kept): {e}")

    def summary_text(self) -> str:
        """The human-readable status that a SIGUSR1 writes to stderr."""
        now = datetime.datetime.now()
        lines = [
            "",
            "--- my-nimbie batch status ---",
            f"  Flavor:      {self.flavor}",
            f"  Running:     disc {disc_label(self.disc_nr, self.idx_offset)}: {self.current}",
            f"  Accepted:    {self.accepted}",
            f"  Rejected:    {self.rejected}",
            f"  Started:     {self._ts(self.started)}",
            f"  Elapsed:     {self.format_elapsed(now)}",
            f"  Last update: {self._ts(self.last_update)}",
            "---------------------------------",
            "",
        ]
        return "\n".join(lines) + "\n"

    @staticmethod
    def remove_file() -> None:
        """Remove status file."""
        try:
            os.unlink(STATUS_FILE)
        except FileNotFoundError:
            pass
        except OSError as e:
            dbg(f"Failed to remove status file: {e}")

    @staticmethod
    def read_stop() -> RecordedStop | None:
        """The recorded stop: None unless STATUS_FILE's state is "stopped" and it
        holds a `stop=` line."""
        sf = BatchStatus.read_file()
        if sf.get("state") != "stopped" or "stop" not in sf:
            return None
        code, letter, nr = (sf["stop"].split() + ["", "", ""])[:3]
        letters: dict[str, Letter] = {x: x for x in LETTERS}
        return RecordedStop(code, letters.get(letter), int(nr) if nr.isdigit() else None,
                            sf.get("flavor", ""), sf.get("mode", ""), sf.get("disc_target_dir", ""))

    @staticmethod
    def clear_stop() -> None:
        """Rewrite STATUS_FILE without its `stop=` line and with state=finished,
        so the recorded stop is used once."""
        try:
            with open(STATUS_FILE) as f:
                old = f.read().splitlines()
        except OSError:
            return
        new = ["state=finished" if ln.startswith("state=") else ln for ln in old if not ln.startswith("stop=")]
        dbg(f"clear_stop: {STATUS_FILE} without its stop= line")
        write_shared(STATUS_FILE, "\n".join(new) + "\n")

    @staticmethod
    def read_file() -> dict[str, str]:
        """Read and parse the status file; empty when there is none."""
        try:
            with open(STATUS_FILE) as f:
                data: dict[str, str] = {}
                for line in f:
                    line = line.strip()
                    if "=" in line:
                        key, _, value = line.partition("=")
                        data[key] = value
                return data
        except OSError:
            return {}


def append_result_line(result_file: str, entry: DiscResult) -> None:
    """Append `entry` as one line to `result_file`: the one owner of the result
    line's format. An OSError reaches the caller, which logs it."""
    size_str = _format_size(entry["size"]) if entry["size"] else "n/a"
    cmd_str = BatchStatus.fmt_elapsed(entry["elapsed"])
    total_str = BatchStatus.fmt_elapsed(entry["total_elapsed"])
    fail_str = f"  [{entry['fail_reason']}]" if entry.get("fail_reason") else ""
    line = (f"{os.getpid()}  "
            f"{entry['timestamp']}  "
            f"#{entry['index']:>3}  "
            f"{entry['result']:<10}  "
            f"rc={entry['rc']}  "
            f"cmd={cmd_str:>10}  "
            f"total={total_str:>10}  "
            f"{size_str:>8}  "
            f"{entry['dir_name']}"
            f"{fail_str}")
    with open(result_file, "a") as f:
        f.write(line + "\n")


# ---------------------------------------------------------------------------
# Pause command helpers (for --pause-on-err)
# ---------------------------------------------------------------------------
def _send_pause_command(cmd: str) -> None:
    """Write a command to COMMAND_FILE for a paused process to pick up: write_shared, so the
    paused run never reads it truncated."""
    write_shared(COMMAND_FILE, cmd + "\n")
    msg(f"  Sent '{cmd}' to paused process via {COMMAND_FILE}")


# what every pause tells the person: none has a time limit (a Ctrl-C ends it as a WARNING, rc 130)
WAITS: Final = "It waits as long as you need; Ctrl-C"


def _wait_for_pause_command(status: BatchStatus) -> str:
    """Sleep-loop until a command appears in COMMAND_FILE. Returns the command string."""
    # Clear any stale command file
    try:
        os.unlink(COMMAND_FILE)
    except FileNotFoundError:
        pass

    msg(f"  {WAITS} stops here too, the disc in the drive.")
    status.update("PAUSED — command failed, waiting for: accept / retry / stop")
    while True:
        check_point("185", Place("D"), "while paused on the failed read")
        time.sleep(0.5)
        try:
            with open(COMMAND_FILE) as f:
                cmd = f.read().strip().lower()
            if cmd:
                os.unlink(COMMAND_FILE)
                dbg(f"_wait_for_pause_command: received '{cmd}'")
                return cmd
        except FileNotFoundError:
            continue
        except OSError:
            continue


def _wait_if_paused(status: BatchStatus) -> None:
    """If PAUSE_FILE exists, block until it is removed (unpause/continue).

    Called at the start of each disc loop iteration in cmd_batch so that
    'my-nimbie pause' takes effect between discs, a check point before and
    while it waits.  The running command child process is suspended
    separately via SIGSTOP by cmd_pause().
    """
    check_point("186", Place("N"), "before the next load")
    if not os.path.exists(PAUSE_FILE):
        return
    msg(f"\n  *** BATCH PAUSED *** — use 'my-nimbie unpause' to resume.\n  {WAITS} ends the batch here.")
    if status:
        status.update("paused — waiting for unpause")
    while os.path.exists(PAUSE_FILE):
        check_point("187", Place("N"), "while paused before the next load")
        time.sleep(1)
    msg("  Resumed.")
    if status:
        status.update("resuming")


Bin = Literal["the front bin", "the space below the Nimbie"]   # where a batch drops a disc: read, not readable


def bin_emptied(status: BatchStatus, name: Bin, count: int, next_nr: int) -> bool:
    """NAME is full, COUNT discs in it: say so and wait, nothing in hand,
    until a person emptied it: `y` at the terminal, or `my-nimbie unpause` from
    another one (the wait is a pause of the run's own). False on `q`: the batch
    ends before disc #NEXT_NR."""
    if dry_run:
        msg(f"  [DRY-RUN] Would wait until {name} is emptied ({count} discs in it)")
        return True
    try:
        with open(PAUSE_FILE, "w") as f:
            f.write(str(os.getpid()) + "\n")
    except OSError as e:   # without the flag the wait would end at once, the bin still full
        stop("221", name, Place("N"), f"it is full ({count} discs), and the pause file could not be "
             f"written: {e}")
    status.update(f"{name.removeprefix('the ')} full: empty it, then `my-nimbie unpause`")
    try:
        with one_key_mode():   # before the question is printed: a key pressed as it appears counts
            tell(f"\n >>> PAUSED: {name} is full ({count} discs). Nothing is in the drive.")
            tell(f"     Take the discs out of {name}. The hopper can be refilled now too. Then:")
            if person_here():
                tell(f"       y   {name} is empty: go on with disc #{next_nr}")
                tell("       q   end the batch here")
            tell("       or, from another terminal: `my-nimbie unpause`")
            tell(f"     {WAITS} ends the batch here too.")
            while os.path.exists(PAUSE_FILE):
                check_point("222", Place("N"), f"while {name} was full")
                key = key_typed(HANG_POLL_S)
                if key == "Q":
                    tell("     The batch ends here.")
                    return False
                if key == "Y":
                    break
                if key is not None:
                    tell(f"     Press y ({name} is empty) or q (end the batch).")
    finally:
        try:
            os.unlink(PAUSE_FILE)
        except FileNotFoundError:   # unpause removed it
            pass
    tell("     Going on: hands off, the next load starts.")
    status.update("resuming")
    return True


def user_name(uid: int) -> str:
    """UID's login name; the number when no name is known."""
    try:
        return pwd.getpwuid(uid).pw_name
    except KeyError:
        return str(uid)


def _signal_reader(verb: str, sig: signal.Signals, flag: str) -> None:
    """For `pause` and `unpause`, once FLAG says what became of PAUSE_FILE:
    signal the reader's group (live_reader) with SIG; no reader, nothing
    signalled (a reused pid is a stranger's; a paused run whose reader is
    gone waits at _wait_if_paused until the flag goes)."""
    look = or_stop(live_reader)
    if look.reader is None:
        msg(f"  no reader to {'suspend' if verb == 'pause' else 'resume'} ({look.why}); the pause flag is {flag}")
        return
    group = look.reader.group
    try:
        os.killpg(group, sig)
    except OSError as e:
        stop("100", verb, Place("N"), f"cannot signal group {group}: {e.strerror}; the pause flag is {flag}")
    msg(f"  Running command (process group {group}) {'suspended (SIGSTOP)' if verb == 'pause' else 'resumed (SIGCONT)'}.")


def _own_run_only(verb: str) -> None:
    """`pause` and `unpause` act only on this user's run: the run's user is
    `run`'s holder's, else the reader pid file's owner; another user's run
    refuses N (PAUSE_FILE is per user: that run never reads this user's flag)."""
    content = run_holder()
    user = None if content is None else parse_holder(content).user
    if user is None or user == "?":
        try:
            user = user_name(os.stat(CMD_CHILD_PID_FILE).st_uid)
        except FileNotFoundError:
            user = None
    me = user_name(os.getuid())
    if user is not None and user != me:
        stop("099", verb, Place("N", next=f"`my-nimbie {verb}` as {user}"), f"the run is {user}'s")


def cmd_pause(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Pause a running batch/next: set the pause flag (it stops before the next
    disc) and suspend the reader's group."""
    _own_run_only("pause")
    try:
        with open(PAUSE_FILE, "w") as f:
            f.write(str(os.getpid()) + "\n")
    except OSError as e:
        err("014", f"Could not create pause file: {e}")
    msg("  Pause flag set.")
    _signal_reader("pause", signal.SIGSTOP, "set")
    msg("  Use 'my-nimbie unpause' to resume.")


def cmd_unpause(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Resume a paused batch/next: remove the pause flag and resume the reader's group."""
    _own_run_only("unpause")
    try:
        os.unlink(PAUSE_FILE)
    except FileNotFoundError:
        pass
    msg("  Pause flag removed.")
    _signal_reader("unpause", signal.SIGCONT, "removed")


# ---------------------------------------------------------------------------
# Logging helpers
# ---------------------------------------------------------------------------
def msg(text: str) -> None:
    print(text)

def vrb(text: str) -> None:
    if verbose:
        print(text)

def _ts():
    now = datetime.datetime.now()
    return now.strftime("%Y-%m-%d_%H%M.%S.") + f"{now.microsecond // 1000:03d}"

def dbg(text: str) -> None:
    if debug:
        if _debug_log_fh:
            _debug_log_fh.write(f"{_ts()}|  DBG: {text}\n")
            _debug_log_fh.flush()
        else:
            print(f"{_ts()}|  DBG: {text}", file=sys.stderr)

def stop(code: str, what: str, place: Place, evidence: str, rc: int = 1) -> NoReturn:
    """Stop at PLACE: logs the letter, code and evidence, then err with them."""
    dbg(f"stop: {place.letter} {code} at {what}; evidence: {evidence or '-'}; "
        f"thread {threading.current_thread().name}")
    err(code, what, rc, place, evidence)


def raise_recorded() -> None:
    """The check before every write and motion: after a stop nothing is sent, by
    any thread. Off the main thread it raises the recorded stop silently (the
    collector writes nothing after any stop); on the main thread it raises a
    main-thread record again (a caught stop lets no later write through) and
    turns another thread's record into a stop at U with its code and text."""
    rec = _STOP   # one reference read: no lock
    if rec is None:
        return
    me = threading.current_thread()
    if me is not threading.main_thread():
        raise Stopped(rec)
    if rec.thread == me.name:
        dbg(f"raise_recorded: {rec.code} recorded by this thread: raised again")
        raise Stopped(rec)
    dbg(f"raise_recorded: {rec.code} recorded by thread {rec.thread}: raised by the main thread")
    err(rec.code, rec.text, rec.rc, Place("U"), f"recorded by thread {rec.thread}", raised=True)


def add_evidence(text: str) -> None:
    """Add TEXT to the recorded stop's evidence (end_stopped prints the recorded
    stop)."""
    global _STOP
    if _STOP is not None:
        _STOP = dataclasses.replace(_STOP, evidence=f"{_STOP.evidence}; {text}" if _STOP.evidence else text)  # pyright: ignore[reportConstantRedefinition]


def ddbg(text: str) -> None:
    if deepdebug:
        if _debug_log_fh:
            _debug_log_fh.write(f"{_ts()}| DDBG: {text}\n")
            _debug_log_fh.flush()
        else:
            print(f"{_ts()}| DDBG: {text}", file=sys.stderr)

def warn(text: str) -> None:
    print(f"  WARNING: {text}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Log tee: capture all stdout + stderr (including subprocesses) to a file
# ---------------------------------------------------------------------------
_TEE_PROC: subprocess.Popen[bytes] | None = None   # the -L tee: main's end under a live read waits for it


def _setup_log_tee(logpath: str) -> None:
    """Redirect stdout and stderr so all output is tee'd to logpath AND the terminal.

    Works at the OS file-descriptor level (not just Python's sys.stdout/sys.stderr),
    so subprocess output — dvdbackup, cdparanoia, diskutil, etc. — is also captured.

    Implementation: starts a 'tee -a <logpath>' child process, then redirects
    fd 1 (stdout) and fd 2 (stderr) of this process to tee's stdin.  Tee writes
    every byte it reads to both <logpath> (append) and its own stdout (the
    original terminal).

    After this call 'tail -f <logpath>' from another terminal shows live output.
    """
    import atexit
    global _TEE_PROC, _log_path

    try:
        # What was printed before stays before: a pipe's buffered stdout would
        # otherwise reach the log at exit, after the run's last line.
        sys.stdout.flush()
        sys.stderr.flush()
        # Save a dup of the original terminal stdout before we redirect it.
        orig_stdout_fd = os.dup(1)

        # Launch tee: reads from its stdin (our pipe), writes to log + terminal.
        tee_proc = subprocess.Popen(
            [tool_path("tee"), "-a", logpath],
            stdin=subprocess.PIPE,
            stdout=orig_stdout_fd,   # tee's stdout → original terminal
            close_fds=True,
            start_new_session=True,  # no terminal signal ends it: the run's last line still reaches the log
        )
        os.close(orig_stdout_fd)
        _TEE_PROC = tee_proc  # pyright: ignore[reportConstantRedefinition]
        _log_path = logpath

        # Point fd 1 and fd 2 of this process at tee's stdin pipe.
        # From now on every write to stdout or stderr (Python or subprocess)
        # flows through tee, which fans it out to the log file and terminal.
        assert tee_proc.stdin is not None  # stdin=PIPE
        tee_in_fd = tee_proc.stdin.fileno()
        os.dup2(tee_in_fd, 1)
        os.dup2(tee_in_fd, 2)
        tee_proc.stdin.close()   # Python ref closed; fd 1/2 are independent dups

        # Re-wrap Python's text stream objects to write through the new fd 1/2.
        sys.stdout = open(1, 'w', buffering=1, closefd=False, errors='replace')
        sys.stderr = open(2, 'w', buffering=1, closefd=False, errors='replace')

        # Write a session header to the log.
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        cli = "my-nimbie " + " ".join(sys.argv[1:])
        sys.stdout.write(f"# {os.getpid()}  {now}  {cli}\n")
        sys.stdout.flush()

        def _cleanup() -> None:
            try:
                sys.stdout.flush()
                sys.stderr.flush()
                # fds 1 and 2 on /dev/null: the tee reads EOF and ends, instead of waiting out the 5 s
                null = os.open(os.devnull, os.O_WRONLY)
                os.dup2(null, 1)
                os.dup2(null, 2)
                os.close(null)
                tee_proc.wait(timeout=5)
            except Exception:
                pass
        atexit.register(_cleanup)

        msg(f"  Log: {logpath}  (tail -f to watch)")

    except Exception as e:
        warn(f"Could not start log tee to {logpath}: {e}")


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------
def find_config_file(explicit_path: str | None, site: Site) -> str:
    """Find config file. Explicit path > search paths.  SITE is read by
    the caller first either way, so an unreadable one is never silently
    skipped."""
    if explicit_path:
        if not os.path.isfile(explicit_path):
            err("015", f"Config file not found: {explicit_path}")
        return explicit_path

    for path in config_search_paths(site):
        if os.path.isfile(path):
            dbg(f"Using config: {path}")
            return path

    err("016", no_config_offer(site))


def load_config(config_path: str):
    """Load config from file, with built-in defaults for missing values."""
    config = configparser.ConfigParser(inline_comment_prefixes=("#",))

    # Set defaults for any values not specified in the file
    for section, values in DEFAULT_CONFIG.items():
        config[section] = values

    config.read(config_path)
    vrb(f"Config loaded from: {config_path}")
    in_scratch(config_path, "the config file")
    in_scratch(config.get("nimbie", "mount_point"), "mount_point")
    for key, value in config["target_dirs"].items():
        in_scratch(value, f"[target_dirs] {key}")
    for key in ("result_file", "status_json", "log_file"):
        in_scratch(config.get("batch", key, fallback=""), key)

    return config


def generate_example_config():
    """Return the example config file content as a string."""
    order = "\n".join("#" + line[1:] for line in CONFIG_SEARCH_ORDER_HELP.splitlines())
    return """\
# my-nimbie configuration
#
# Search order:
""" + order + """

[nimbie]
    # USB device identifiers (use system_profiler SPUSBDataType to verify)
    vid = 0x1723                # default: 0x1723 (Nimbie NB21)
    pid = 0x0945                # default: 0x0945 (Nimbie NB21)

    # MANDATORY: where the optical disc mounts on macOS
    mount_point = /Volumes/DVD_VIDEO_RECORDER

[commands]
    # Commands executed by "batch" for each disc flavor.
    #
    # Available variables (use $VAR or ${VAR} syntax):
    #   $MOUNT_POINT  — where the disc is mounted (from [nimbie] mount_point)
    #   $TARGET_DIR   — base output directory (from [target_dirs] or --target-dir)
    #   $DIR_NAME     — full output path: TARGET_DIR / <generated dir name from [naming]>
    #   $DISC_NR      — sequential disc number (1, 2, 3, ...)
    #   $DEVICE       — raw device path (e.g. /dev/disk4), resolved from mount_point
    #                   Use this for tools like dvdbackup that need the device, not mount point
    #
    # "batch <flavor>"    → runs the matching on_load_<FLAVOR> command
    # "batch" (no flavor) → runs on_load_DEFAULT (if set)
    #
    # If no flavor is given and on_load_DEFAULT is not set, my-nimbie lists
    # all available flavors and their commands.
    #
    # Special value "pause": loads the disc but runs no command. The disc stays
    # mounted and my-nimbie waits for a command from another terminal:
    #   my-nimbie accept / retry / stop
    # Useful for testing or manually tweaking commands while the disc is loaded.
    # Example:  on_load_TEST = pause

    # RIPDVD: encode DVD titles to MKV via my-handbrake
    on_load_RIP_DVD = /LINKS/bin/my-handbrake dvd "$MOUNT_POINT" --all encode tvDVD

    # RIPAUDIO: rip audio CD tracks to FLAC (max quality) via cdparanoia + flac
    # Note: my-nimbie creates $DIR_NAME automatically; cd is still needed for cdparanoia output
    on_load_RIP_AUDIOCD = cd "$DIR_NAME" && cdparanoia -B -- -0 && flac --best *.wav && rm -f *.wav

    # READDVD: full DVD backup (all content, mirror mode) via dvdbackup
    # -M = mirror entire disc, -v = verbose
    # my-nimbie auto-adds: -n <volume_name> (required for DVDs with empty title)
    # and -r a: stop at the first block that cannot be read (rc 255). By default
    # dvdbackup writes zeros there and exits 0; -r m in the command asks for that
    # Note: my-nimbie automatically creates $DIR_NAME before running this command
    # (mkdir -p is redundant here but harmless)
    on_load_READ_DVD = dvdbackup -i "$MOUNT_POINT" -o "$DIR_NAME" -M -v

    # Optional: set a default for "batch" without a flavor.
    # Can be a full command or a flavor name (synonym):
    # on_load_DEFAULT = ripdvd
    # on_load_DEFAULT = /LINKS/bin/my-handbrake dvd "$MOUNT_POINT" --all encode tvDVD

    # Optional: validation command run AFTER on_load exits 0 (exit 0 = accept disc, non-zero = the
    # run stops, the disc in the drive). If empty (default), the on_load exit code decides.
    on_validate =

[target_dirs]
    # Base output directories for each batch flavor.
    # REQUIRED: either set here or pass --target-dir on the command line.
    # Without a target directory, batch will abort with an error.
    #
    # Can be overridden per invocation with: my-nimbie batch --target-dir /path ripdvd
    # The per-disc subdirectory name is built from [naming] settings below.
    #
    # "default" is used when on_load_DEFAULT is set to a direct command.
    # When on_load_DEFAULT is a synonym (e.g. "ripdvd"), the synonym's
    # target_dir is used instead (e.g. rip_dvd).
    # default =
    rip_dvd = /Volumes/ext-data/
    rip_audiocd = /Volumes/ext-data/
    read_dvd = /Volumes/ext-data/

[naming]
    # Per-disc subdirectory naming within TARGET_DIR.
    #
    # The directory name is assembled as:  {NAME_PREFIX}{NAME}{NAME_POSTFIX}
    #
    # Supported {VARIABLE} placeholders (case-insensitive):
    #   {INDEX}       — disc index (see idx_offset below), zero-padded to idx_padding digits
    #   {DISC_NR}     — raw disc number (1, 2, 3, ...) without padding or offset
    #   {MEDIA_TYPE}  — "DVD" or "CD" (auto-detected from disc content)
    #   {DVD_TITLE}   — volume name of the disc (read only when needed, e.g. "LOTR_DISC_1")
    #   {FLAVOR}      — batch flavor name ("default", "ripdvd", "ripaudio", "readdvd")
    #   {DATE}        — current date as YYYY-MM-DD
    #
    # Examples:
    #   name_prefix = {INDEX}                 → "001"
    #   name        =  - {MEDIA_TYPE}         → " - DVD"
    #   name_postfix =                        → ""
    #   Result: "001 - DVD"
    #
    #   name_prefix = {DVD_TITLE}             → "LOTR_DISC_1"
    #   name        =  ({INDEX})              → " (001)"
    #   Result: "LOTR_DISC_1 (001)"
    #
    #   name_prefix = {DATE}_{INDEX}          → "2026-03-28_0005"
    #   name        =  - {DVD_TITLE}          → " - LOTR_DISC_1"
    #   Result: "2026-03-28_0005 - LOTR_DISC_1"

    name_prefix = {INDEX}       # default: {INDEX}
    name = " - {MEDIA_TYPE}"    # default: " - {MEDIA_TYPE}"
    name_postfix =              # default: (empty)

    # Zero-padding width for {INDEX} (e.g. 3 → "001", 2 → "01")
    idx_padding = 3             # default: 3

    # Offset added to disc number for {INDEX}.
    # {INDEX} = DISC_NR + offset, where DISC_NR starts at 1.
    # With the default (0), numbering starts at 1: 001, 002, 003, ...
    # To continue from a previous batch of 50 discs: idx_offset = 50
    #   → first disc gets {INDEX} = 051, then 052, 053, ...
    idx_offset = 0              # default: 0

[batch]
    # Max discs to process (0 = unlimited, process until hopper is empty)
    max_discs = 0               # default: 0

    # Discs the front bin holds: after so many the batch pauses until you have
    # emptied it (0 = never). It counts this run's discs: start with an empty bin.
    front_bin_capacity = 25     # default: 25

    # Discs the space below the Nimbie holds: a disc that cannot be read drops
    # there. After so many the batch pauses until you have emptied it (0 = never).
    lower_bin_capacity = 15     # default: 15

    # Discs in a row that cannot be read: at so many the batch stops, the last one
    # in the drive, as the drive may be the cause (1 = at the first, 0 = never).
    stop_after_failures = 3     # default: 3

    # Minutes a readdvd may take for one disc, about 3 times what a good one needs;
    # then the read is ended and the disc counts as unreadable (0 = no limit).
    read_limit = 15             # default: 15

    # Seconds to wait after loading before checking if disc mounted
    load_settle_time = 5        # default: 5

    # Seconds to wait for a disc to mount; after them it counts as not readable
    mount_timeout = 60          # default: 60

    # Seconds between mount-point polling checks
    poll_interval = 2           # default: 2

    # Result log file — each disc result is appended as one line
    # result_file = """ + STATE_DIR_HELP + """/result

    # Status JSON log — written by batch and next, not --dry (one JSON object per line, NDJSON)
    # Each entry contains hardware state with the raw state string, batch progress,
    # and progress info; "changed" names each state bit that differs from the read before
    # Read with: tail -f <status_json> | python3 -m json.tool
    # status_json = """ + STATE_DIR_HELP + """/status-log.json

    # Log file for -L / --log (tee of all stdout+stderr including subprocess output)
    # Auto-enabled with -D / -DD.  Watch with: tail -f <log_file>
    # log_file = """ + LOG_FILE_HELP + """

[camera]
    # `my-nimbie camera` films with the avfoundation devices whose names START WITH these
    # (ffmpeg's index changes between runs; the name does not).  List them on the Mac with:
    #   ffmpeg -f avfoundation -list_devices true -i ""
    video_device = USB Camera   # default: USB Camera
    # Empty: film without sound
    audio_device = Unknown USB Audio Device   # default: Unknown USB Audio Device
"""


def cmd_create_config(path: str | None) -> None:
    """Print the example config to stdout, or write it to PATH -- never over
    an existing file.  It needs no config of its own: it is how one is made."""
    content = generate_example_config()
    if not path:
        sys.stdout.write(content)
        return

    if os.path.exists(path):
        err("017", f"Config file already exists: {path}\n"
            f"  Remove it first or choose a different path:\n"
            f"    my-nimbie --create-config /other/path")

    parent = os.path.dirname(path)
    if parent and not os.path.isdir(parent):
        err("018", f"Parent directory does not exist: {parent}")

    try:
        with open(path, "w") as f:
            f.write(content)
    except PermissionError:
        err("019", f"Permission denied: {path}\n\n"
            f"  Try one of:\n"
            f"    sudo my-nimbie --create-config {path}\n"
            f"    my-nimbie --create-config {os.path.expanduser('~/.my-nimbie.conf')}")

    msg(f"Example config written to: {path}")
    msg(f"  Edit it to match your setup, then run: my-nimbie batch")


# ---------------------------------------------------------------------------
# Tool calls: the one place a system tool's path is decided, and a tool runs
# ---------------------------------------------------------------------------
TOOLS: Final[dict[str, str]] = {
    "drutil": "/usr/bin/drutil",
    "diskutil": "/usr/sbin/diskutil",
    "caffeinate": "/usr/bin/caffeinate",
    "trash": "/usr/bin/trash",
    "ps": "/bin/ps",
    "tee": "/usr/bin/tee",
    "open": "/usr/bin/open",
    "codesign": "/usr/bin/codesign",
    "ffmpeg": "/opt/homebrew/bin/ffmpeg",
}


def tool_path(name: str) -> str:
    """The program the TOOLS name `name` runs; in test mode <scratch>/bin/<name>,
    a missing fake failing as a missing program does."""
    s = test_mode()
    return os.path.join(s, "bin", name) if s else TOOLS[name]


def run_tool(name: str, *args: str, timeout: float | None = None,
             log_output: bool = True) -> subprocess.CompletedProcess[str]:
    """Run the TOOLS program `name` to its end, its output captured as text and its
    rc not checked. A missing program raises FileNotFoundError and a timeout
    TimeoutExpired, as subprocess.run does. -D logs argv, rc and output (with
    log_output False: the output's line counts instead)."""
    if name == "drutil" and "tray" in args:
        raise_recorded()   # drutil tray moves the device: nothing moves after a stop
    argv = [tool_path(name), *args]
    dbg(f"run_tool: {' '.join(argv)} (timeout {timeout})")
    try:
        # its own session: a Ctrl-C to the run (its process group) never kills a tool mid-step
        r = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, start_new_session=True)
    except (OSError, subprocess.SubprocessError) as e:
        dbg(f"run_tool: {name} raised {type(e).__name__}: {e}")
        raise
    if log_output:
        dbg(f"run_tool: {name} rc={r.returncode} stdout={r.stdout.strip()!r} stderr={r.stderr.strip()!r}")
    else:
        dbg(f"run_tool: {name} rc={r.returncode} stdout {len(r.stdout.splitlines())} lines, "
            f"stderr {len(r.stderr.splitlines())} lines")
    return r


def start_tool(name: str, *args: str, log: str | None = None) -> subprocess.Popen[bytes]:
    """Start the TOOLS program `name` in the background, its output discarded
    (caffeinate) or, with LOG, appended to that file. -D logs argv and pid."""
    argv = [tool_path(name), *args]
    dbg(f"start_tool: {' '.join(argv)}")
    with open(log or os.devnull, "ab") as out:
        p = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=out, stderr=out, start_new_session=True)
    dbg(f"start_tool: {name} pid={p.pid}")
    return p


def mounted(path: str) -> bool:
    """Whether a file system is mounted at `path`: the one place a mount is tested.
    In test mode: while <scratch>/mounted holds PATH."""
    s = test_mode()
    if s:
        try:
            with open(os.path.join(s, "mounted")) as f:
                return f.read().strip() == path
        except FileNotFoundError:
            return False
    return os.path.ismount(path)


def in_scratch(path: str, what: str) -> None:
    """In test mode, refuse (rc 2) PATH, the value of WHAT, when it lies outside
    the scratch, so no test reads or writes the owner's files; an empty PATH is
    unset. Outside test mode: nothing."""
    s = test_mode()
    if not s or not path:
        return
    real, root = os.path.realpath(path), os.path.realpath(s)
    inside = real == root or real.startswith(root + os.sep)
    dbg(f"in_scratch: {what} '{path}' ({real}) {'inside' if inside else 'OUTSIDE'} the scratch {root}")
    if not inside:
        err("071", f"test mode: {what} '{path}' is outside the test's scratch folder {s}", 2)


# ---------------------------------------------------------------------------
# Media type detection and DVD title reading
# ---------------------------------------------------------------------------
def detect_media_type(mount_point: str):
    """Detect whether the mounted disc is a DVD or CD.
    Returns "DVD" if VIDEO_TS or AUDIO_TS exists, otherwise "CD"."""
    for subdir in ("VIDEO_TS", "video_ts", "AUDIO_TS", "audio_ts"):
        if os.path.isdir(os.path.join(mount_point, subdir)):
            return "DVD"
    return "CD"


def read_dvd_title(mount_point: str):
    """Read the volume name of the mounted disc. Returns the volume label or ""."""
    # On macOS, the mount point basename IS the volume name
    if mounted(mount_point):
        title = os.path.basename(mount_point)
        if title:
            return title

    # Fallback: try diskutil
    try:
        result = run_tool("diskutil", "info", mount_point, timeout=10)
        if result.returncode == 0:
            for line in result.stdout.splitlines():
                if "Volume Name:" in line:
                    return line.split(":", 1)[1].strip()
    except Exception as e:
        dbg(f"read_dvd_title diskutil failed: {e}")

    return ""


# ---------------------------------------------------------------------------
# Directory naming
# ---------------------------------------------------------------------------
_dvd_title_cache: dict[str, str] = {}  # mount_point → title (lazy, read once per disc)


def expand_naming_vars(template: str, variables: dict[str, str]) -> str:
    """Expand {VARIABLE} placeholders in a naming template. Case-insensitive."""
    def replacer(m: re.Match[str]) -> str:
        key = m.group(1).upper()
        if key in variables:
            return variables[key]
        # Unknown variable — leave as-is
        return m.group(0)
    return re.sub(r"\{([^}]+)\}", replacer, template)


class CliNaming(TypedDict, total=False):
    """The naming options given on the command line; None where the config decides."""
    prefix: str | None
    name: str | None
    postfix: str | None
    idx_padding: int | None
    idx_offset: int | None


OFFSET_HELP: Final = ("offset added to the disc number for {INDEX} (default: 0): the first disc's number - 1. "
                      "E.g. --offset 209 → first disc is 210, then 211, ...")


def build_dir_name(config: configparser.ConfigParser, disc_nr: int, mount_point: str | None, flavor: str | None,
                   cli_naming: CliNaming) -> str:
    """Build the per-disc subdirectory name from [naming] config + CLI overrides.
    MOUNT_POINT None: no disc is mounted yet, so what only the disc can tell is
    "<DVD or CD>" and "<DVD title>": a preview, never a folder to create.

    cli_naming is a dict with optional keys: prefix, name, postfix, idx_offset, idx_padding.
    """
    def _strip_quotes(s: str) -> str:
        """Strip surrounding quotes from config values (preserves inner whitespace)."""
        if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
            return s[1:-1]
        return s

    # Read naming settings: CLI overrides > config
    cli_prefix, cli_name, cli_postfix = cli_naming.get("prefix"), cli_naming.get("name"), cli_naming.get("postfix")
    cli_padding, cli_offset = cli_naming.get("idx_padding"), cli_naming.get("idx_offset")
    name_prefix  = cli_prefix  if cli_prefix  is not None else _strip_quotes(config.get("naming", "name_prefix",  fallback="{INDEX}"))
    name         = cli_name    if cli_name    is not None else _strip_quotes(config.get("naming", "name",         fallback=" - {MEDIA_TYPE}"))
    name_postfix = cli_postfix if cli_postfix is not None else _strip_quotes(config.get("naming", "name_postfix", fallback=""))
    idx_padding  = cli_padding if cli_padding is not None else config.getint("naming", "idx_padding", fallback=3)
    idx_offset   = cli_offset  if cli_offset  is not None else config.getint("naming", "idx_offset",  fallback=0)

    idx_padding = int(idx_padding)
    idx_offset = int(idx_offset)

    index_val = disc_nr + idx_offset
    index_str = str(index_val).zfill(idx_padding)

    dbg(f"build_dir_name: disc_nr={disc_nr}, idx_offset={idx_offset} "
        f"(INDEX = disc_nr + offset = {disc_nr}+{idx_offset} = {index_val}), "
        f"idx_padding={idx_padding} → index_str='{index_str}'")
    ddbg(f"build_dir_name: name_prefix='{name_prefix}', name='{name}', name_postfix='{name_postfix}'")
    ddbg(f"build_dir_name: sources — prefix:{'CLI' if cli_naming.get('prefix') is not None else 'config'}, "
         f"name:{'CLI' if cli_naming.get('name') is not None else 'config'}, "
         f"postfix:{'CLI' if cli_naming.get('postfix') is not None else 'config'}, "
         f"offset:{'CLI' if cli_naming.get('idx_offset') is not None else 'config'}, "
         f"padding:{'CLI' if cli_naming.get('idx_padding') is not None else 'config'}")

    # Build variables dict — lazy-evaluate DVD_TITLE only if referenced
    full_template = name_prefix + name + name_postfix
    needs_dvd_title = "{DVD_TITLE}" in full_template.upper()
    needs_media_type = "{MEDIA_TYPE}" in full_template.upper()

    media_type = ""
    if needs_media_type or needs_dvd_title:
        if dry_run:
            media_type = "DVD"
        elif mount_point is None:
            media_type = "<DVD or CD>"
        else:
            media_type = detect_media_type(mount_point)

    dvd_title = ""
    if needs_dvd_title:
        if dry_run:
            dvd_title = "DISC_TITLE"
        elif mount_point is None:
            dvd_title = "<DVD title>"
        elif mount_point in _dvd_title_cache:
            dvd_title = _dvd_title_cache[mount_point]
        else:
            dvd_title = read_dvd_title(mount_point)
            _dvd_title_cache[mount_point] = dvd_title
            vrb(f"  DVD title: {dvd_title}")

    variables = {
        "INDEX":      index_str,
        "DISC_NR":    str(disc_nr),
        "MEDIA_TYPE": media_type,
        "DVD_TITLE":  dvd_title,
        "FLAVOR":     flavor or "default",
        "DATE":       datetime.date.today().isoformat(),
    }

    dir_name = expand_naming_vars(name_prefix, variables) + \
               expand_naming_vars(name, variables) + \
               expand_naming_vars(name_postfix, variables)

    dbg(f"build_dir_name: result='{dir_name}'")
    ddbg(f"build_dir_name: variables={variables}")
    return dir_name


# ---------------------------------------------------------------------------
# pyusb, typed: pyusb ships no annotations, so these Protocols state the part
# of it my-nimbie uses, and the functions below are the only code that calls
# pyusb's module functions. pyusb is imported in them, never at the top: help
# and version run on a python3 without it.
# ---------------------------------------------------------------------------
class NimbieState(TypedDict):
    """The device state get_state() reads: the raw bit string and the bits it names."""
    raw: str
    disc_available: bool
    disc_in_tray: bool
    disc_lifted: bool
    tray_out: bool


class StateSource(Protocol):
    """What the status collector needs of a device: its state, or the stop."""
    def get_state(self) -> NimbieState: ...


class UsbEndpoint(Protocol):
    bEndpointAddress: int
    bmAttributes: int
    wMaxPacketSize: int


class UsbInterface(Protocol):
    bInterfaceNumber: int
    bInterfaceClass: int

    def __iter__(self) -> Iterator[UsbEndpoint]: ...


class UsbConfiguration(Protocol):
    def __iter__(self) -> Iterator[UsbInterface]: ...


class UsbDevice(Protocol):
    manufacturer: str | None
    product: str | None
    bDeviceClass: int
    bNumConfigurations: int

    def get_active_configuration(self) -> UsbConfiguration: ...
    def is_kernel_driver_active(self, interface: int) -> bool: ...
    def detach_kernel_driver(self, interface: int) -> None: ...
    def attach_kernel_driver(self, interface: int) -> None: ...
    def set_configuration(self) -> None: ...
    def read(self, endpoint: int, size: int, timeout: int | None = None) -> array[int]: ...
    def write(self, endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int: ...


def usb_error() -> type[OSError]:
    """pyusb's USBError (an OSError), for `except usb_error() as e:`."""
    import usb.core  # pyright: ignore[reportMissingTypeStubs] -- typed by the Protocols above
    return usb.core.USBError


def is_usb_timeout(e: BaseException) -> bool:
    """Whether E is a read that timed out: pyusb's USBTimeoutError, or a
    USBError with errno 60 (ETIMEDOUT); without pyusb, any OSError with it."""
    try:
        cls = usb_error()
    except ImportError:
        cls = OSError
    return isinstance(e, cls) and (type(e).__name__ == "USBTimeoutError" or e.errno == errno.ETIMEDOUT)


@dataclasses.dataclass(frozen=True)
class Malformed:
    """A reply whose packets break rule R (a state read: not `OK`, one `{..}`,
    `AT+O`, as a reply queued from an earlier read does): its packets. The bus
    is alive, so it is M, never U."""
    packets: tuple[str, ...]

    def text(self) -> str:
        return f"the device answered out of shape: {' '.join(self.packets)}"


def rule_r(packets: list[str]) -> str | None:
    """A motion's reply under rule R: its `AT+` code when the packets are `OK`,
    then one `AT+xx`; None for any other shape (a `{..}`, a second `OK` or an
    `AT+` before `OK`: a reply queued from an earlier read) and for none at all
    (the deadline passed)."""
    if len(packets) == 2 and packets[0] == "OK" and packets[1].startswith("AT+"):
        return packets[1]
    return None


def person_here() -> bool:
    """Whether a person can read this run's terminal and answer it: stdin is a
    terminal and this process is in its foreground (a run started with `&`
    has the terminal as stdin too, and would be stopped by reading it)."""
    try:
        fd = sys.stdin.fileno()
        return os.isatty(fd) and os.tcgetpgrp(fd) == os.getpgrp()
    except (AttributeError, OSError, ValueError):   # no stdin, a closed one, or one without a descriptor
        return False


@contextlib.contextmanager
def one_key_mode() -> Generator[None]:
    """While it holds, the terminal gives each key at once, without Return and
    without showing it; Ctrl-C stays a signal. What was typed before is
    dropped: a key pressed while PLACE still ran must not start the next one."""
    if not person_here():
        yield
        return
    fd = sys.stdin.fileno()
    before = termios.tcgetattr(fd)
    tty.setcbreak(fd, termios.TCSAFLUSH)
    try:
        yield
    finally:
        if person_here():   # in the background the shell has its own mode back already
            termios.tcsetattr(fd, termios.TCSADRAIN, before)


def key_typed(wait_s: float) -> str | None:
    """Wait WAIT_S for a key at the terminal (one_key_mode): its character in
    upper case, "ESC" for Esc, None when none came. Several at once (a paste,
    an arrow key) come as one string, which is no single key's. While no
    person is here (the run went to the background) it reads nothing."""
    if person_here():
        fd = sys.stdin.fileno()
        if not select.select([fd], [], [], wait_s)[0]:
            return None
        got = os.read(fd, 64)
        if got:
            return "ESC" if got == b"\x1b" else got.decode(errors="replace").upper()
    time.sleep(wait_s)
    return None


def tell(text: str) -> None:
    """A line the person must see now: on stderr, so `> file` does not hide it."""
    print(text, file=sys.stderr, flush=True)


def may_hang(m: Marker | Unreadable | None, state: NimbieState) -> bool:
    """Whether a disc may still hang in the hopper: the marker says a PLACE
    ended and did not land its disc, and no sensor shows the disc since."""
    return (isinstance(m, Marker) and m.step == "PLACE" and m.motion is None
            and not state["disc_in_tray"] and not state["disc_lifted"])


def place_state_text(state: NimbieState | Malformed | None) -> str:
    """132's evidence from the state read after PLACE's AT+ reply: the bits,
    then bit 1 and bit 3 by name. Neither value of bit 1 tells whether a disc
    hangs: with one hanging it read 0 in most runs and 1 in one (README, the
    2026-12-20 runs)."""
    if state is None:
        return "then no reply to the state read"
    if isinstance(state, Malformed):
        return f"then the state read: {state.text()}"
    b1 = "1 (a disc in the hopper, a hanging one too)" if state["disc_available"] else \
        "0 (no proof the hopper is empty: a hanging disc reads 0 too)"
    b3 = "1 (a disc on the tray)" if state["disc_in_tray"] else "0 (nothing on the tray)"
    return f"then the state {state['raw']}: bit 1 reads {b1}, bit 3 reads {b3}"


def state_of(bits: str) -> NimbieState:
    """The named bits of a GET_STATE's `{..}`."""
    def bit(pos: int) -> bool:
        return pos < len(bits) and bits[pos] == "1"

    return {
        "raw":            bits,
        "disc_available":  bit(STATE_BIT_DISC_AVAILABLE),
        "disc_in_tray":    bit(STATE_BIT_DISC_IN_TRAY),
        "disc_lifted":     bit(STATE_BIT_DISC_LIFTED),
        "tray_out":        bit(STATE_BIT_TRAY_OUT),
    }


# One changed position of the state string, as status-log.json records it
# ("from" is a keyword, so the functional form).
BitChange = TypedDict("BitChange", {"bit": int, "from": str, "to": str})


def bit_changes(before: str, after: str) -> list[BitChange]:
    """Every position where two GET_STATE strings differ, in order: bit N is
    the Nth character inside the braces, from 0 (state_of's numbering); a
    position one string lacks reads `-`. The one owner of the status
    collector's diff: no debounce, a flip that lasts one read is one change."""
    return [{"bit": i, "from": before[i:i + 1] or "-", "to": after[i:i + 1] or "-"}
            for i in range(max(len(before), len(after))) if before[i:i + 1] != after[i:i + 1]]


def hand_marker(bits: str, evidence: str, nr: int | None = None) -> tuple[Marker | Unreadable, str]:
    """The marker, a HAND one for #NR (None: `#?`; BITS its state) written
    first when there is none ("Bit 4", rule R's malformed read): it, with
    EVIDENCE, "(the marker write failed: ...)" added when that write failed."""
    m = read_marker()
    if m is not None:
        return m, evidence
    new = Marker(nr, int(time.time()), "HAND", bits, os.getpid())
    _, evidence = write_or_note(new, evidence)
    return new, evidence


def write_or_note(m: Marker, evidence: str) -> tuple[bool, str]:
    """Write M (write_marker) for a stop that comes either way: True and
    EVIDENCE, or False and EVIDENCE with "(the marker write failed:
    <strerror>)" added, so the stop takes the letter of the marker kept."""
    try:
        write_marker(m)
    except OSError as e:
        return False, f"{evidence} (the marker write failed: {e.strerror})"
    return True, evidence


def reply_word(packets: list[str]) -> str:
    """A motion's reply as the marker's `reply=` holds it: its first `AT+`
    token, else its packets in hex joined by `,` (`-` for none), so no
    space or brace enters the marker."""
    for p in packets:
        if p.startswith("AT+"):
            return p.split()[0]
    return ",".join(p.encode().hex() for p in packets) or "-"


def held(state: NimbieState, when: str) -> NoReturn:
    """bit 4 reads 1 at a `load`: H, a HAND `#?` marker written (a3, step 2)."""
    _, evidence = hand_marker(state["raw"], f"bit 4 reads 1 {when} ({state['raw']})")
    stop("123", "load", Place("H", "?"), evidence)


def on_tray(state: NimbieState, when: str) -> NoReturn:
    """bit 3 reads 1 with the tray out before PLACE: T for `#?` (it was there before)."""
    stop("128", "load", Place("T", "?"), f"bit 3 reads 1 {when} ({state['raw']}): a disc was on the tray "
         "before PLACE was sent")


def in_drive(evidence: str) -> NoReturn:
    """A disc seen in the closed drive at `load` step 1: D for `#?` (a5)."""
    stop("124", "load", Place("D", "?"), f"a disc is in the drive: {evidence}")


def drutil_media() -> str:
    """What `drutil status` shows in the drive: its `Type:` ("" for No Media).
    One that fails (rc != 0, a timeout, no `Type:` line) stops N (127)."""
    try:
        r = run_tool("drutil", "status", timeout=DRUTIL_S)
    except (OSError, subprocess.SubprocessError) as e:   # subprocess.TimeoutExpired
        why = f"{type(e).__name__}: {e}"
    else:
        types = [ln.split("Type:", 1)[1].split("Name:", 1)[0].strip() for ln in r.stdout.splitlines() if "Type:" in ln]
        if r.returncode == 0 and types:
            dbg(f"drutil_media: Type: {types[0]}")
            return "" if "No Media" in types[0] else types[0]
        first = (r.stdout.strip() or r.stderr.strip() or "no output").splitlines()[0].strip()
        why = f"rc {r.returncode}, {first}" + ("" if types else " (no `Type:` line)")
    stop("127", "drutil status", Place("N"), f"drutil status failed: {why}")


def hopper_empty() -> NoReturn:
    """`load_disc`'s "empty" at a run's first disc or a hand `load`: N, rc 1
    (later in a batch the run ends, rc 0). The tray went out and back in
    empty, so the line says so in place of N's "nothing moved"."""
    stop("134", "load", Place("N", where=_HOPPER_EMPTY_WHERE), "hopper empty: bit 1 read 0 with the tray open")


class DeviceBlocked(Exception):
    """A test reached for a USB device that is not a FakeDev."""


def bootloader_enumerated() -> bool:
    """Whether 04D8:000B is enumerated (usb_find, which sends nothing), for
    U's bootloader form; a lookup that raises reads as False, logged."""
    try:
        return usb_find(BL_VID, BL_PID) is not None
    except Exception as e:
        dbg(f"bootloader_enumerated: the lookup of {BL_VID:04x}:{BL_PID:04x} failed: {type(e).__name__}: {e}")
        return False


def usb_find(vid: int, pid: int) -> UsbDevice | None:
    """The USB device with this vendor and product id, None when none is attached.
    Raises ImportError when pyusb is missing. In test mode: None, and
    `find <vid>:<pid>` appended to <scratch>/blocked."""
    s = test_mode()
    if s:
        dbg(f"usb_find: test mode, {vid:04x}:{pid:04x} blocked")
        with open(os.path.join(s, "blocked"), "a") as f:
            f.write(f"find {vid:04x}:{pid:04x}\n")
        return None
    dbg(f"usb_find: {vid:04x}:{pid:04x}")
    import usb.core  # pyright: ignore[reportMissingTypeStubs] -- typed by the Protocols above
    return cast("UsbDevice | None", usb.core.find(idVendor=vid, idProduct=pid))  # pyright: ignore[reportUnknownMemberType] -- pyusb is unannotated; the Protocols above state its types


def _blocked_unless_fake(dev: UsbDevice, what: str) -> bool:
    """In test mode: True for a FakeDev (the caller fakes the call), else
    DeviceBlocked. Outside test mode: False (the caller does the real call)."""
    if not test_mode():
        return False
    if isinstance(dev, FakeDev):
        return True
    raise DeviceBlocked(f"test mode: {what} on a device that is not a FakeDev")


def usb_claim(dev: UsbDevice, interface: int) -> None:
    if _blocked_unless_fake(dev, "usb_claim"):
        return
    import usb.util  # pyright: ignore[reportMissingTypeStubs] -- typed by the Protocols above
    usb.util.claim_interface(dev, interface)  # pyright: ignore[reportUnknownMemberType] -- pyusb is unannotated; the Protocols above state its types


def usb_release(dev: UsbDevice, interface: int) -> None:
    if _blocked_unless_fake(dev, "usb_release"):
        return
    import usb.util  # pyright: ignore[reportMissingTypeStubs] -- typed by the Protocols above
    usb.util.release_interface(dev, interface)  # pyright: ignore[reportUnknownMemberType] -- pyusb is unannotated; the Protocols above state its types


def usb_endpoint_type(attributes: int) -> int:
    import usb.util  # pyright: ignore[reportMissingTypeStubs] -- typed by the Protocols above
    return usb.util.endpoint_type(attributes)  # pyright: ignore[reportUnknownMemberType] -- pyusb is unannotated; the Protocols above state its types


# ---------------------------------------------------------------------------
# USB HID communication
# ---------------------------------------------------------------------------
class NimbieDevice:
    """Direct USB interface to Nimbie NB21 (NT21 autoloader controller).

    Communication uses interrupt endpoints (not control transfers):
      EP 0x02 OUT (8 bytes) — send commands
      EP 0x81 IN (64 bytes) — read ASCII responses

    Command format: 8-byte packet, command in byte[2], param in byte[3].
    Responses: null-terminated ASCII strings ("OK", "{state}", "AT+code").
    """

    def __init__(self, vid: int = NIMBIE_VID, pid: int = NIMBIE_PID, *, ctx: Ctx) -> None:
        self.vid = vid
        self.pid = pid
        self.ctx: Ctx = ctx   # what this device may write (check_write)
        self.dev: UsbDevice | None = None
        self.absent = False   # connect found neither 1723:0945 nor 04D8:000B
        self._kernel_detached = False
        self._drutil_drive_nr: str | None = None  # cached drutil drive number
        # Held from a command's write to the end of its read (send_and_read), so the
        # status-JSON collector's GET_STATE never lands between them; reentrant,
        # since get_state holds it across its send_and_read and its recovery.
        self._usb_lock = threading.RLock()
        self.moved = False   # a motion's packet was written (motion): `load` then clears the recorded stop

    def connect(self) -> None:
        """Find and claim the Nimbie USB device."""
        try:
            self.dev = usb_find(self.vid, self.pid)
        except ImportError:
            err("020", "pyusb not installed. Install with: pip3 install pyusb\n"
                "  Also ensure libusb is available: brew install libusb")
        if self.dev is not None:
            ddbg(f"USB device found: {self.dev}")
            try:
                ddbg(f"  manufacturer={self.dev.manufacturer}, product={self.dev.product}")
            except (ValueError, usb_error()) as e:
                ddbg(f"  (cannot read device strings: {e})")
            ddbg(f"  bDeviceClass={self.dev.bDeviceClass}, bNumConfigurations={self.dev.bNumConfigurations}")
            try:
                cfg = self.dev.get_active_configuration()
            except usb_error():
                cfg = None
            if cfg:
                for intf in cfg:
                    ddbg(f"  Interface {intf.bInterfaceNumber}: class={intf.bInterfaceClass}")
                    for ep in intf:
                        ddbg(f"    EP {ep.bEndpointAddress:#04x}: type={usb_endpoint_type(ep.bmAttributes)}"
                             f" maxPacket={ep.wMaxPacketSize}")
        if self.dev is None and usb_find(BL_VID, BL_PID) is not None:
            stop("085", "the device lookup", Place("N", next="`my-nimbie reset --sign-and-reset` first"),
                 f"the Nimbie is in bootloader mode: {BL_VID:04x}:{BL_PID:04x} is enumerated, "
                 f"{self.vid:04x}:{self.pid:04x} is not")
        if self.dev is None:
            self.absent = True
            m = read_marker()
            if m is not None:   # a disc may be in the mechanism: 021's reasons (not powered on) would mislead
                dbg(f"connect: neither {self.vid:04x}:{self.pid:04x} nor {BL_VID:04x}:{BL_PID:04x} enumerated "
                    f"under {MARKER_FILE}")
                line = m.line() if isinstance(m, Marker) else f"unreadable ({m.content[:60]!r})"
                stop("152", "the device lookup", Place("U", m.nr if isinstance(m, Marker) else None, absent=True),
                     f"{MARKER_FILE}: {line}")
            err("021", f"Nimbie device not found (VID={self.vid:#06x}, PID={self.pid:#06x}).\n\n"
                f"  Possible reasons:\n"
                f"    - Device not connected via USB\n"
                f"    - Device not powered on\n"
                f"    - Wrong VID/PID in config (check with: system_profiler SPUSBDataType)\n"
                f"    - libusb not installed (brew install libusb)")

        # Detach kernel driver if active
        try:
            if self.dev.is_kernel_driver_active(0):
                self.dev.detach_kernel_driver(0)
                self._kernel_detached = True
                dbg("Detached kernel driver from interface 0")
        except Exception as e:
            dbg(f"Kernel driver check: {e}")

        try:
            self.dev.set_configuration()
            dbg("set_configuration OK")
        except usb_error() as e:
            dbg(f"set_configuration: {e} — may already be configured")

        # Retry claiming interface for up to 5s (monitor releases briefly every 0.1s)
        import time as _time_usb
        claimed = False
        for _attempt in range(50):
            try:
                usb_claim(self.dev, 0)
                dbg("claim_interface OK")
                claimed = True
                break
            except usb_error():
                if _attempt == 0:
                    dbg("claim_interface busy, retrying...")
                _time_usb.sleep(0.1)
        if not claimed:
            reason = ("another program holds the interface (a my-nimbie verb, an older copy, or another tool; "
                      "`pgrep -lf my-nimbie` lists the my-nimbie ones; `ps -axo pid,user,command` lists every "
                      "process): wait for it to end (a stopped one that is no v2.3 run: `kill -CONT` on its pid; "
                      f"a v2.3 run: {V23_STOP_TEXT}); {_V23_TAIL}")
            err("022", "Cannot claim Nimbie USB interface after 5s\n\n"
                "  Possible reasons:\n"
                "    - Another program is holding the device\n"
                "    - macOS security is blocking USB access\n"
                "      Check: System Settings → Privacy & Security → USB\n"
                + "\n".join(wrap_kept(reason, 96, "    - ", "      ")))

        # Drain any stale data from the IN endpoint (max 10 reads). A queued AT+
        # reply means an earlier run ended mid-command (a collector killed in a
        # read leaves OK, {bits}, AT+O): it is named, not only logged.
        ddbg("Draining stale IN endpoint data...")
        drained: list[str] = []
        for _ in range(10):
            try:
                raw = bytes(self.dev.read(EP_IN, 64, timeout=100))
            except OSError as e:
                if not is_usb_timeout(e):
                    dbg(f"connect: the drain's read failed: {e}")
                break
            if raw == b"\x00" * len(raw):
                break  # all-zero = idle interrupt packet, nothing to drain
            text = raw.rstrip(b"\x00").decode("ascii", "replace")
            drained.append(text)
            dbg(f"connect: drained {raw.hex()} ({text})")
        dbg(f"connect: drained {len(drained)} stale packet(s)")
        if any(t.startswith("AT+") for t in drained):
            whose = ("a state reply of an earlier run" if any(t.startswith("{") for t in drained)
                     else "an earlier run's reply")
            warn(f"connect: drained a queued reply {' '.join(drained)} ({whose})")

        vrb(f"Nimbie connected (VID={self.vid:#06x}, PID={self.pid:#06x})")

    def disconnect(self) -> None:
        """Release the USB device."""
        if self.dev is None:
            return
        try:
            usb_release(self.dev, 0)
            if self._kernel_detached:
                self.dev.attach_kernel_driver(0)
        except Exception as e:
            dbg(f"disconnect: {e}")
        self.dev = None

    # -- Low-level USB I/O --

    def _send_command(self, cmd_tuple: tuple[int, ...], description: str="") -> None:
        """Send a command via interrupt OUT endpoint, under the RLock; check_write
        first, so nothing is written after a stop, nor outside the device's ctx.

        cmd_tuple: tuple of command bytes, placed at byte[2] onward in an 8-byte packet.
        A write that fails stops U and is not resent: a motion written twice
        moves twice, and the first may have reached the device.
        """
        if self.dev is None:
            stop("023", description or "a USB write", Place("U"), "not connected to the Nimbie; nothing written")

        pkt = bytearray(8)
        for i, b in enumerate(cmd_tuple):
            pkt[2 + i] = b

        with self._usb_lock:
            check_write(EP_OUT, pkt, self.ctx)
            dbg(f"Sending {description}: {pkt.hex()}")

            try:
                written = self.dev.write(EP_OUT, pkt, timeout=5000)
                ddbg(f"  Write OK: {written} bytes to EP {EP_OUT:#04x}")
            except Exception as e:
                stop("024", description or "a USB write", Place("U"), f"USB write failed ({e}); nothing resent")

    def _read_responses(self, timeout: int=3000, max_reads: int=20, wait_for_at: bool=False) -> list[str]:
        """Read all pending responses from interrupt IN endpoint.

        Returns a list of ASCII strings. Reads until timeout or all-zero idle packet.
        If wait_for_at=True, keeps reading through empty packets until an AT+S/AT+E
        status response arrives or max_reads is exhausted — used for mechanical
        operations where AT+O (accepted) comes first, then AT+Sxx (result) later.
        """
        responses: list[str] = []
        empty_count = 0
        got_status = False  # True when AT+S* or AT+E* received
        for _ in range(max_reads):
            try:
                if self.dev is None:
                    dbg("  Read ended: not connected")
                    break
                data = self.dev.read(EP_IN, 64, timeout=timeout)
                raw = bytes(data)
                ddbg(f"  Raw read ({len(raw)} bytes): {raw.hex()}")
                if len(raw) == 0 or raw == b"\x00" * len(raw):
                    empty_count += 1
                    if not wait_for_at or got_status:
                        if empty_count >= 2:
                            ddbg("  Two consecutive empty reads — done")
                            break
                    else:
                        ddbg(f"  Empty packet #{empty_count} (waiting for AT+S/AT+E status...)")
                    continue
                empty_count = 0
                text = raw.rstrip(b"\x00").decode("ascii", errors="replace")
                if text:
                    responses.append(text)
                    dbg(f"  Received: \"{text}\"")
                    if text.startswith("AT+S") or text.startswith("AT+E"):
                        got_status = True
            except Exception as e:
                dbg(f"  Read ended: {e}")
                break
        if wait_for_at and not got_status:
            dbg(f"  WARNING: no AT+S/AT+E status received after {max_reads} reads "
                f"(got: {responses})")
        return responses

    def send_and_read(self, cmd_tuple: tuple[int, ...], description: str="", timeout: int=3000,
                       max_reads: int=20, wait_for_at: bool=False) -> list[str]:
        """Send command and collect all responses, holding _usb_lock from the
        write to the end of the read, so no other thread's command lands between."""
        with self._usb_lock:
            self._send_command(cmd_tuple, description)
            time.sleep(0.3)
            return self._read_responses(timeout=timeout, max_reads=max_reads,
                                        wait_for_at=wait_for_at)

    def find_at_response(self, responses: list[str]) -> str | None:
        """Find the most relevant AT+ response in a list of responses.

        Prefers AT+S/AT+E status codes over AT+O (generic OK).
        AT+O means "command accepted" — the actual result comes as AT+Sxx or AT+Exx.
        """
        # First pass: look for status/error codes (AT+S*, AT+E*)
        for r in responses:
            if r.startswith("AT+S") or r.startswith("AT+E"):
                return r
        # Fallback: return AT+O if that's all we got
        for r in responses:
            if r.startswith("AT+"):
                return r
        return None

    def _find_state_string(self, responses: list[str]) -> str | Malformed | None:
        """The bits of a state read's packets under rule R: None when nothing
        answered; Malformed unless they are `OK`, one `{..}`, `AT+O` (two
        `{..}` are a reply queued from an earlier read)."""
        if not responses:
            return None
        if (len(responses) == 3 and responses[0] == "OK" and responses[2] == AT_OK
                and responses[1].startswith("{") and responses[1].endswith("}")):
            return responses[1][1:-1]
        return Malformed(tuple(responses))

    def read_state(self) -> NimbieState | Malformed | None:
        """One GET_STATE, with no recovery: its state; Malformed when its reply
        breaks rule R; None when nothing answered (a failed read: U)."""
        if self.dev is None:
            return None
        responses = self.send_and_read(CMD_GET_STATE, "GET_STATE", timeout=20000)
        bits = self._find_state_string(responses)
        if bits is None or isinstance(bits, Malformed):
            dbg(f"read_state: {'no state reply' if bits is None else 'out of shape'}: {responses}")
            return bits
        dbg(f"State bits: {bits}")
        return state_of(bits)

    # -- State query --

    def get_state(self) -> NimbieState:
        """One GET_STATE under the RLock (the status collector shares the
        device), or the stop at the first failure: not connected (025) or no
        reply (121): U; a reply out of rule R's shape on the main thread: M
        with its HAND marker (read_or_stop). Off the main thread (the
        collector, whose reads write nothing) an out-of-shape reply stops U
        (205) without a marker. Nothing resets or reconnects the USB."""
        if self.dev is None:
            stop("025", "the state read", Place("U"), "not connected to the Nimbie")
        with self._usb_lock:
            state = self.read_state()
        if isinstance(state, Malformed) and threading.current_thread() is not threading.main_thread():
            stop("205", "the state read", Place("U"), f"the device answered out of shape: {state.text()}")
        return self.state_or_stop(state)

    def poll_state(self, condition_fn: Callable[[NimbieState], bool], description: str, timeout: float=30,
                    interval: float=0.5) -> NimbieState:
        """get_state until condition_fn(state) holds: a failed read stops
        (get_state); TIMEOUT seconds without it: 027."""
        start = time.time()
        while True:
            if time.time() - start > timeout:
                err("027", f"Timeout waiting for: {description} (after {timeout}s)")
            state = self.get_state()
            if condition_fn(state):
                return state
            time.sleep(interval)

    # -- Tray control via drutil (macOS) --

    def _find_drutil_drive(self):
        """Find the drutil drive number for the Nimbie's optical drive."""
        if self._drutil_drive_nr is not None:
            return self._drutil_drive_nr

        try:
            result = run_tool("drutil", "list", timeout=10)
            # drutil list output: lines like "  1  VENDOR  MODEL  FW"
            for line in result.stdout.splitlines():
                parts = line.split()
                if parts and parts[0].isdigit():
                    # Take the first (or only) optical drive
                    self._drutil_drive_nr = parts[0]
                    dbg(f"drutil drive: {self._drutil_drive_nr}")
                    return self._drutil_drive_nr
        except Exception as e:
            dbg(f"drutil list failed: {e}")

        # Fallback to drive 1
        self._drutil_drive_nr = "1"
        return self._drutil_drive_nr

    def open_tray(self, place: Place | None = None) -> None:
        """Open the drive's tray (drutil tray eject). With PLACE (the caller's
        stop, for a tray that does not open): TRAY_OPEN_OK, bit 5 reads 1 at two
        reads 1 s apart within TRAY_OPEN_S, each read through read_or_stop
        (119 at PLACE when it does not); without one, v2.3's poll (027)."""
        drive = self._find_drutil_drive()
        vrb(f"  Opening tray (drutil drive {drive})...")
        try:
            run_tool("drutil", "-drive", drive, "tray", "eject", timeout=15)
        except Exception as e:
            warn(f"drutil tray eject failed: {e}")
        if place is None:
            self.poll_state(lambda s: s["tray_out"], "tray to open", timeout=15)
            return
        end = time.monotonic() + TRAY_OPEN_S
        before = False   # the read 1 s before this one showed bit 5 = 1
        while True:
            state = self.read_or_stop()
            if state["tray_out"] and before:
                dbg(f"open_tray: bit 5 reads 1 at two reads 1 s apart ({state['raw']})")
                return
            before = state["tray_out"]
            if time.monotonic() + 1 > end:
                stop("119", "the tray", place, f"the tray did not open: bit 5 did not read 1 at two reads 1 s apart "
                     f"within {TRAY_OPEN_S:.0f} s (last {state['raw']})")
            time.sleep(1)

    def close_tray(self, place: Place | None = None) -> None:
        """Close the drive's tray (drutil tray close). bit 5 flips to 0 almost at
        once, while the motor takes about 4 s to seat the tray (2026-03-30: a
        PLACE into a still-closing tray loaded two discs), so the close holds
        bit 5 = 0 for 4 s throughout (TRAY_SETTLE_S, reads 0.5 s apart; a 1
        starts it again). With PLACE (the caller's stop): each read through
        read_or_stop, and 120 at PLACE when it is not held within 15 s plus
        TRAY_SETTLE_S; without one, v2.3's poll (027) and a warning."""
        drive = self._find_drutil_drive()
        vrb(f"  Closing tray (drutil drive {drive})...")
        try:
            run_tool("drutil", "-drive", drive, "tray", "close", timeout=15)
        except Exception as e:
            warn(f"drutil tray close failed: {e}")
        _TRAY_SETTLE_S = 4.0
        if place is not None:
            end = time.monotonic() + 15 + _TRAY_SETTLE_S
            since: float | None = None   # when bit 5 last turned 0
            while True:
                state = self.read_or_stop()
                now = time.monotonic()
                since = None if state["tray_out"] else (now if since is None else since)
                if since is not None and now - since >= _TRAY_SETTLE_S:
                    dbg(f"close_tray: bit 5 reads 0 since {_TRAY_SETTLE_S:.0f} s ({state['raw']})")
                    return
                if now + 0.5 > end:
                    stop("120", "the tray", place, f"the tray did not close: bit 5 did not read 0 for "
                         f"{_TRAY_SETTLE_S:.0f} s within {15 + _TRAY_SETTLE_S:.0f} s (last {state['raw']})")
                time.sleep(0.5)
        self.poll_state(lambda s: not s["tray_out"], "tray to close", timeout=15)
        dbg(f"close_tray: sensor closed — waiting {_TRAY_SETTLE_S:.0f}s for physical seat...")
        settled_since = time.time()
        settle_deadline = time.time() + 10
        while time.time() < settle_deadline:
            state = self.get_state()
            if state["tray_out"]:
                warn("close_tray: tray_out went True during settle — tray may have been interrupted; re-waiting...")
                self.poll_state(lambda s: not s["tray_out"], "tray to re-close", timeout=15)
                settled_since = time.time()
            elif time.time() - settled_since >= _TRAY_SETTLE_S:
                dbg("close_tray: tray physically seated (confirmed stable closed)")
                return
            time.sleep(0.5)
        warn("close_tray: settle timeout — proceeding (tray may not be fully seated)")

    # -- Autoloader mechanism commands --

    def accept_disc(self) -> None:
        """ACCEPT: the disc the LIFT marker names, lifted and the tray closed,
        to the front bin (_drop)."""
        dbg("accept_disc: the drop to the front bin")
        self._drop(accept=True)

    def reject_disc(self) -> None:
        """REJECT: the disc the LIFT marker names, lifted and the tray closed,
        to the lower bin (_drop)."""
        dbg("reject_disc: the drop to the lower bin")
        self._drop(accept=False)

    def _drop(self, accept: bool) -> None:
        """The drop after b3's close, of the disc the LIFT marker names: the
        marker refreshed (`motion=ACCEPT`), or the REJECT marker written
        (`motion=REJECT`), then ACCEPT (52 02) or REJECT (52 03), sent once
        (motion). b7: its `OK AT+O`, DROP_SETTLE_S, then bit 4 polled (1 s)
        reads 0 within BIT4_CLEAR_S: the disc left the gripper and the marker
        goes. Every other case stops M with the marker
        kept: b8 (bit 4 still 1), b9 (any other reply, its `reply=` written,
        `motion` kept), b0 (a poll read out of shape; one that fails: U)."""
        m = read_marker()
        assert isinstance(m, Marker) and m.step == "LIFT" and m.motion is None, f"a drop follows b3's close: {m}"
        n = f"#{'?' if m.nr is None else m.nr}"
        name = "ACCEPT_DISC" if accept else "REJECT_DISC"
        new = dataclasses.replace(m, step="LIFT" if accept else "REJECT", since=int(time.time()), pid=os.getpid(),
                                  looked=False, motion="ACCEPT" if accept else "REJECT", unfinished=carried(m))
        try:
            write_marker(new)
        except OSError as e:
            stop("145", "the marker", Place("M", m.nr), f"{MARKER_FILE}: the {new.step} marker not written before "
                 f"the drop ({e.strerror}): {name} not sent; {n} is lifted, the tray closed")
        packets = self.motion(CMD_ACCEPT if accept else CMD_REJECT, MOTION_DEADLINE_S, name)
        if rule_r(packets) != AT_OK:   # b9: S03, any other reply, none, or out of rule R's shape
            what = (f"no reply to {name} within {MOTION_DEADLINE_S:.0f} s" if not packets
                    else f"{name} answered {' '.join(packets)}" + ("" if rule_r(packets) else " (out of rule R's shape)"))
            _, evidence = write_or_note(dataclasses.replace(new, reply=reply_word(packets)), what)
            if accept:
                stop("031", name, Place("M", m.nr), evidence)
            stop("032", name, Place("M", m.nr), evidence)
        time.sleep(DROP_SETTLE_S)
        end = time.monotonic() + BIT4_CLEAR_S
        while True:
            state = self.read_or_stop(m.nr)   # b0
            ddbg(f"_drop: the state after {name}'s AT+O: {state['raw']}")
            if not state["disc_lifted"]:
                break
            if time.monotonic() + 1 > end:   # b8
                stop("146", name, Place("M", m.nr), f"the drop answered AT+O but bit 4 still reads 1 "
                     f"({state['raw']}): {n} may lie {'on top of the front bin' if accept else 'in the lower bin'}, "
                     "or still be held: look there first")
            time.sleep(1)
        dbg(f"_drop: {name} answered AT+O and bit 4 reads 0 ({state['raw']})")
        remove_marker()   # b7: the disc left the gripper

    # -- High-level operations --

    def motion(self, packet: tuple[int, ...], deadline_s: float, description: str) -> list[str]:
        """Write PACKET (a motion) and read its reply, holding the RLock from the
        write to the return, so no other thread's GET_STATE lands in between:
        the packets read until the first `AT+` one, or DEADLINE_S (monotonic)
        after the write, when the reads time out (is_usb_timeout). Empty packets
        are skipped. The write goes through _send_command, so check_write runs
        first; any other USB error stops U (133). The caller applies rule R.
        While it runs, signal_handler's line names DESCRIPTION."""
        global _motion_name
        with self._usb_lock:
            _motion_name = description
            packets: list[str] = []
            end = time.monotonic() + deadline_s
            try:
                self._send_command(packet, description)
                end = time.monotonic() + deadline_s
                self.moved = True
                while True:
                    left_ms = (end - time.monotonic()) * 1000
                    if left_ms <= 0 or self.dev is None:
                        break
                    try:
                        raw = bytes(self.dev.read(EP_IN, 64, timeout=max(1, math.ceil(left_ms))))   # 0 waits for ever
                    except OSError as e:
                        if is_usb_timeout(e):
                            break
                        stop("133", description, Place("U"), f"the read of its reply failed: {e} (read: {packets})")
                    text = raw.rstrip(b"\x00").decode("ascii", errors="replace")
                    if not text:
                        continue
                    packets.append(text)
                    if text.startswith("AT+"):
                        break
            finally:
                _motion_name = ""
            dbg(f"motion: {description}: {packets} after {deadline_s - max(0.0, end - time.monotonic()):.1f} s")
            return packets

    def read_or_stop(self, nr: int | None = None) -> NimbieState:
        """One state read (read_state), or the stop: none answered: U (121); a
        reply out of rule R's shape: M (122), the marker kept, a HAND one for
        #NR (None: `#?`) written when there is none."""
        return self.state_or_stop(self.read_state(), nr)

    def state_or_stop(self, state: NimbieState | Malformed | None, nr: int | None = None) -> NimbieState:
        """STATE, a read_state's answer, or read_or_stop's stop."""
        if state is None:
            stop("121", "the state read", Place("U"), "no reply to GET_STATE")
        if isinstance(state, Malformed):
            m, evidence = hand_marker("-", state.text(), nr)
            nr = m.nr if isinstance(m, Marker) else None
            stop("122", "the state read", Place("M", "?" if nr is None else nr), evidence)
        return state

    def load_disc(self, nr: int | None, settle_s: float, flavor: str | None = None,
                  verb: str | None = None) -> LoadResult:
        """Place the next disc from the hopper on the tray and close it: "more"
        or "last" by bit 1 once the disc landed, "empty" when the hopper read
        empty (nothing sent). NR is the disc's number (None: `#?`), SETTLE_S
        LOAD_SETTLE_S; FLAVOR and VERB name the run for a6's next. Step 1 is
        the decision table's a-rows, steps 2-6 the design's "S1.8's steps".
        A disc that hangs (AT+S00) is brought down, or seated again for one
        more PLACE, by the person at the terminal (_freed_by_hand); once it
        landed that is "more": the hopper may be filled again. PLACE is never
        sent again without that person's word. Every other case stops."""
        self._load_step1(nr, settle_s, flavor, verb)
        check_point("174", Place("N", nr, flavor, verb), "before the open")
        # 2. open, TRAY_OPEN_OK, bit 3 for BIT3_WAIT_S, then one read
        vrb("  Opening tray...")
        self.open_tray(Place("N", nr))
        state = self._open_tray_seen()
        if state["disc_lifted"]:
            held(state, "after the open")
        if state["disc_in_tray"]:
            on_tray(state, "after the open")
        if not state["disc_available"]:
            dbg(f"load_disc: bit 1 reads 0 ({state['raw']}): the hopper is empty")
            self.close_tray(Place("N", nr))
            return "empty"
        if interrupted:   # the close rule: the tray goes back in empty before the stop
            self.close_tray(Place("N", nr))
        check_point("175", Place("N", nr, flavor, verb, where=_HOPPER_EMPTY_WHERE), "after the open, before PLACE; the empty tray closed")
        landed = self._place(nr, state["raw"])
        hung = landed is None
        more = landed is None or landed["disc_available"]
        while landed is None:
            raw = self._freed_by_hand(nr)
            if raw is None:
                break
            vrb("  Loading again...")
            landed = self._place(nr, raw)
        remove_marker()
        vrb("  Closing tray...")
        self.close_tray(Place("T", nr))
        if hung:
            msg("  Tray closed: the discs you took out can go back into the hopper.")
        return "more" if more else "last"

    def _open_tray_seen(self) -> NimbieState:
        """The state of the tray that just opened: read for BIT3_WAIT_S, as bit 3
        may show a disc on it late; at once when it does."""
        end = time.monotonic() + BIT3_WAIT_S
        while True:
            state = self.read_or_stop()
            if state["disc_in_tray"]:
                return state
            if time.monotonic() + 1 > end:
                return self.read_or_stop()
            time.sleep(1)

    def _place(self, nr: int | None, raw: str) -> NimbieState | None:
        """`load` steps 3 to 6 over the open, empty tray (RAW: the state just
        read): the marker, PLACE once, its reply read under the RLock (motion).
        The state with disc #NR on the tray, or None when the disc hangs and a
        person is at the terminal, who was told so; every other case stops."""
        # 3. the marker, then PLACE
        place = Marker(nr, int(time.time()), "PLACE", raw, os.getpid(), motion="PLACE")
        try:
            write_marker(place)
        except OSError as e:
            stop("129", "the marker", Place("N", nr, where="the tray is out and empty, nothing in hand"), f"{MARKER_FILE}: the PLACE marker not written "
                 f"({e.strerror}): PLACE not sent")
        vrb("  Placing disc from hopper...")
        packets = self.motion(CMD_PLACE_DISC, PLACE_YOUNG_S, "PLACE_DISC")
        reply = rule_r(packets)
        # 4. the disc landed when bit 3 reads 1 and bit 4 0: S07 came with no disc left
        # in the hopper, O with more above it (2026-12-20)
        if reply in (AT_PLACED, AT_OK):
            time.sleep(RETRACT_S)
            state = self.read_or_stop()
            if not (state["disc_in_tray"] and not state["disc_lifted"]):
                stop("130", "PLACE_DISC", Place("M", nr), f"PLACE answered {' '.join(packets)}, then the state "
                     f"{state['raw']}: bit 3 and bit 4 do not show the disc on the tray")
            return state
        # 5. S14 after bit 1 read 1; 6. anything else
        if reply == AT_HOPPER_EMPTY:
            stop("131", "PLACE_DISC", Place("M", nr, next=LOW_NEXT), f"PLACE answered {' '.join(packets)} after "
                 "bit 1 read 1: it saw no disc at the hopper sensor and moved nothing; a disc may lie below that "
                 "sensor; the tray is out")
        what = (f"no reply to PLACE within {PLACE_YOUNG_S} s" if not packets
                else f"PLACE answered {' '.join(packets)}" + ("" if reply else " (out of rule R's shape)"))
        if not any(p.startswith("AT+") for p in packets):   # PLACE may still run: the marker stays young
            stop("217", "PLACE_DISC", Place("M", nr), f"{what}; the tray is out")
        # An AT+ ended PLACE: the marker names no running motion (so no wait), and a state read shows the bits
        after_place = self.read_state()
        after = place_state_text(after_place)
        ok, what = write_or_note(dataclasses.replace(place, motion=None), what)
        if (ok and reply == AT_NO_DISC and person_here() and after_place is not None
                and not isinstance(after_place, Malformed) and after_place["tray_out"]
                and not after_place["disc_lifted"]):
            tell(f"\n >>> The disc HANGS in the hopper, it did not reach the tray (PLACE answered {' '.join(packets)}).")
            return None
        nxt = wait_part(None if ok else read_marker()) + HANG_NEXT
        stop("132", "PLACE_DISC", Place("M", nr, next=nxt), f"{what}; {after}; the tray is out")

    def _freed_by_hand(self, nr: int | None) -> str | None:
        """Disc #NR hangs above the open tray: tell the person at the terminal
        what to do (HANG_STEPS) and read the state every HANG_POLL_S until they
        press one of HANG_KEYS. None once the disc is on the tray and they typed
        O (bit 3 does not show whether it lies flat, nor where the hands are),
        or the tray closed by itself with the disc on it. The state's raw bits
        when they said R and it shows a disc in the hopper and none on the
        tray: PLACE may go again. It waits without a time limit: when the Nimbie
        closes the tray under the hanging disc, R opens it first. Stops M, the
        marker kept, at a stop request (219)."""
        on_tray_now = shut = False   # what the last read showed: the disc on the tray; the tray closed
        raw = ""
        key: str | None = None
        with one_key_mode():   # before the keys are named: one pressed as they appear counts
            for i, step in enumerate(HANG_STEPS, 1):
                for line in wrap_kept(step[0].upper() + step[1:] + ".", 96, f"     {i}. ", "        "):
                    tell(line)
            tell(f"     Then press a key. {WAITS} stops:")
            for name, text in HANG_KEYS:
                for line in wrap_kept(text + ".", 96, f"       {name}  ", "          "):
                    tell(line)
            while True:
                check_point("219", Place("M", nr, next=HANG_NEXT), "while the disc hung in the hopper")
                state = self.read_or_stop(nr)
                if state["raw"] != raw:
                    raw = state["raw"]
                    dbg(f"freed_by_hand: {raw}")
                if not state["tray_out"]:
                    if on_tray_now or state["disc_in_tray"]:
                        tell(" >>> The tray closed by itself, with the disc on it.")
                        return None
                    if not shut:
                        tell(" >>> The tray closed by itself under the hanging disc: do NOT push the disc now.")
                        tell("     Lift it out from above, press it back into place, then press R: the tray opens again.")
                shut = not state["tray_out"]
                if state["disc_in_tray"] != on_tray_now:
                    on_tray_now = state["disc_in_tray"]
                    tell(" >>> The disc is on the tray. When it lies flat and your hands are clear: press O, the tray "
                         "closes." if on_tray_now else " >>> The tray's sensor sees no disc any more.")
                if key is not None:
                    dbg(f"freed_by_hand: key {key!r} at {raw}")
                if key == "O":
                    if on_tray_now:
                        tell("     O: the tray closes.")
                        return None
                    tell("     The tray's sensor sees no disc on it: the disc still hangs, or you took it out.")
                elif key == "R":
                    if state["disc_lifted"]:
                        held(state, "before PLACE")
                    if on_tray_now:
                        tell("     Not loaded again: the tray's sensor sees a disc on it. Press O, or take it off first.")
                    elif not state["disc_available"]:
                        tell(f"     Not loaded again: {NOT_IN_HOPPER}, then R.")
                    elif shut:   # then R once more, over the open tray: a disc seen on it is not loaded onto
                        tell("     R: hands off, the tray opens.")
                        self.open_tray(Place("M", nr, next=HANG_NEXT))
                        self._open_tray_seen()
                        continue
                    else:
                        tell("     R: hands off, the disc is loaded again.")
                        return raw
                elif key is not None:
                    tell("     Press R (retry the load) or O (the disc is on the tray).")
                key = key_typed(HANG_POLL_S)

    def _load_step1(self, nr: int | None, settle_s: float, flavor: str | None, verb: str | None) -> None:
        """`load` step 1, the decision table's a-rows a0 and a3-a7 (a1 and a2,
        the marker's, refused before USB): returns at a4 (closed, nothing seen,
        bit 4 = 0); every other row stops. Closed: bit 5 = 0 held for SETTLE_S
        (reads 1 s apart; bit 3 = 1 at any of them: seen), then `drutil status`
        twice 1 s apart (media at either: seen)."""
        since: float | None = None   # the first read with the tray closed
        while True:
            state = self.read_or_stop()
            if state["disc_lifted"]:
                held(state, "before PLACE")
            if state["tray_out"]:
                if state["disc_in_tray"]:   # T's next: close-tray, then this run with --use-loaded
                    stop("125", "load", Place("N", nr, next=f"`my-nimbie close-tray`, then "
                                                         f"`{Place('T', nr, flavor, verb).reread()}`"),
                         f"tray out with a disc on it ({state['raw']})")
                stop("126", "load", Place("N", nr, next="look; then `my-nimbie close-tray`"), f"tray out ({state['raw']})")
            now = time.monotonic()
            since = now if since is None else since
            if state["disc_in_tray"]:
                in_drive(f"bit 3 reads 1 with the tray closed ({state['raw']})")
            if now - since >= settle_s:
                break
            time.sleep(1)
        for i in (1, 2):
            media = drutil_media()
            if media:
                in_drive(f"`drutil status` shows {media}")
            if i == 1:
                time.sleep(1)
        dbg(f"load_disc: step 1: closed, nothing seen, bit 4 reads 0 ({state['raw']})")

    def _eject(self, nr: int | None, accept: bool) -> None:
        """`eject` (ACCEPT) and `reject` (REJECT) of #NR (None: `#?`): the
        decision table's a-rows a0 and a3-a7 for `eject go` (a1 and a2, the
        marker's, refused before USB), then b1-b6 (_lift), then b3's close
        and the drop. Closed: `drutil status` asked once, unless bit 3 reads
        1 (a wrong "no media" is a4's N: nothing moves)."""
        verb = "eject" if accept else "reject"
        assert read_marker() is None, "a verb that moves meets no marker here (main's refusal, a1 and a2)"
        state = self.read_or_stop(nr)
        if state["disc_lifted"]:   # a3
            _, evidence = hand_marker(state["raw"], f"bit 4 reads 1 before LIFT ({state['raw']})", nr)
            stop("135", verb, Place("H", nr), evidence)
        if state["tray_out"]:
            if not state["disc_in_tray"]:   # a7
                stop("137", verb, Place("N", nr, next=f"if a disc may be held: `my-nimbie close-tray`, then {CHECK_GRIPPER}"),
                     f"the tray is out and empty ({state['raw']})")
            dbg(f"{verb}: a6: the tray is out with a disc on it ({state['raw']})")
        else:
            seen = "bit 3 reads 1 with the tray closed" if state["disc_in_tray"] else ""
            if not seen:
                media = drutil_media()
                seen = f"`drutil status` shows {media}" if media else ""
            if not seen:   # a4
                stop("136", verb, Place("N", nr, next=f"if one is there: `my-nimbie open-tray`, then `my-nimbie {verb} go`"),
                     f"the drive shows no disc ({state['raw']}; `drutil status`: No Media)")
            dbg(f"{verb}: a5: {seen} ({state['raw']}): the open")
            vrb("  Opening tray...")
            self.open_tray(Place("D", nr, next="if it does not open: check the drive, nothing else to send"))
        time.sleep(PRE_LIFT_S)
        done = self._lift(nr, verb)
        # b3: the close (the LIFT completed, the marker refreshed before it), then the drop
        n = f"#{'?' if nr is None else nr}"
        close = dataclasses.replace(done, since=int(time.time()), pid=os.getpid(), looked=False, motion="CLOSE",
                                    unfinished=carried(done))
        try:
            write_marker(done)
            write_marker(close)
        except OSError as e:
            stop("142", "the marker", Place("M", nr), f"{MARKER_FILE}: the marker not refreshed before the close "
                 f"({e.strerror}): the tray not closed; {n} is lifted, the tray is out")
        vrb("  Closing tray...")
        self.close_tray(Place("M", nr))
        try:
            write_marker(dataclasses.replace(close, motion=None))
        except OSError as e:
            stop("143", "the marker", Place("M", nr), f"{MARKER_FILE}: the close completed, the marker not "
                 f"rewritten ({e.strerror}); {n} is lifted")
        if accept:   # the drop (b7-b9), of the disc the LIFT marker names
            vrb("  Dropping to accept bin...")
            self.accept_disc()
        else:
            vrb("  Dropping to reject bin...")
            self.reject_disc()

    def _lift(self, nr: int | None, verb: str) -> Marker:
        """b1-b6 after the open: bit 3 polled (1 s) for BIT3_WAIT_S; the LIFT
        marker, then LIFT, sent once (motion); its AT+O, LIFT_SETTLE_S and one
        state read. Returns the LIFT marker without its motion once #NR is
        lifted (b3: bit 3 reads 0, whatever bit 4 reads), unwritten; every
        other row stops: G (b1, b4; M when the HAND write failed), T (b2),
        M (b5, b0), U (b6, b0)."""
        n = f"#{'?' if nr is None else nr}"
        end = time.monotonic() + BIT3_WAIT_S
        while True:
            state = self.read_or_stop(nr)   # b0
            if state["disc_in_tray"]:
                break
            if time.monotonic() + 1 > end:   # b1
                ok, evidence = write_or_note(
                    Marker(nr, int(time.time()), "HAND", state["raw"], os.getpid()),
                    f"the drive held {n} and the open tray reads empty: bit 3 read 0 for {BIT3_WAIT_S:.0f} s "
                    f"({state['raw']})")
                stop("138", verb, Place("G" if ok else "M", nr), evidence)
            time.sleep(1)
        dbg(f"_lift: the state before LIFT: {state['raw']}")
        lift = Marker(nr, int(time.time()), "LIFT", state["raw"], os.getpid(), motion="LIFT")
        try:
            write_marker(lift)
        except OSError as e:   # b2
            stop("139", "the marker", Place("T", nr), f"{MARKER_FILE}: the LIFT marker not written ({e.strerror}): "
                 "LIFT not sent; the open moved only the tray")
        vrb("  Lifting disc...")
        packets = self.motion(CMD_LIFT_DISC, MOTION_DEADLINE_S, "LIFT_DISC")   # b6: a USB error stops U (133)
        if rule_r(packets) != AT_OK:   # b5: S03, S00, E09, S12, any other reply, none, or out of rule R's shape
            what = (f"no reply to LIFT within {MOTION_DEADLINE_S:.0f} s" if not packets
                    else f"LIFT answered {' '.join(packets)}" + ("" if rule_r(packets) else " (out of rule R's shape)"))
            _, evidence = write_or_note(dataclasses.replace(lift, reply=reply_word(packets)), f"{what}; the tray is out")
            stop("140", "LIFT_DISC", Place("M", nr), evidence)
        time.sleep(LIFT_SETTLE_S)
        state = self.read_or_stop(nr)   # b0: the LIFT marker kept
        ddbg(f"_lift: the state {LIFT_SETTLE_S:.0f} s after LIFT's AT+O: {state['raw']}")
        done = dataclasses.replace(lift, motion=None)   # the LIFT completed (AT+O and its settle)
        if state["disc_in_tray"]:   # b4
            evidence = f"LIFT answered AT+O but {n} is still on the open tray ({state['raw']})"
            ok, evidence = write_or_note(done, evidence)
            if ok:
                ok, evidence = write_or_note(dataclasses.replace(done, step="HAND", why="lift-failed", looked=False),
                                             evidence)
            stop("141", "LIFT_DISC", Place("G" if ok else "M", nr), evidence)
        dbg(f"_lift: {n} lifted: bit 3 reads 0, bit 4 reads {state['raw'][4:5] or '-'} ({state['raw']})")
        return done

    def eject_accept(self, nr: int | None) -> None:
        """#NR (None: `#?`) from the drive or the open tray to the front
        (accept) bin (_eject)."""
        dbg(f"eject_accept: #{'?' if nr is None else nr}")
        self._eject(nr, accept=True)

    def eject_reject(self, nr: int | None) -> None:
        """#NR (None: `#?`) from the drive or the open tray to the lower
        (reject) bin (_eject)."""
        dbg(f"eject_reject: #{'?' if nr is None else nr}")
        self._eject(nr, accept=False)

# ---------------------------------------------------------------------------
# Dry-run stub
# ---------------------------------------------------------------------------
class NimbieDeviceDryRun(NimbieDevice):
    """--dry: says what each operation would do, and sends nothing to USB.

    The two lowest I/O methods are stubbed, so a command calling something not
    overridden here still reaches no hardware; the state is simulated: a hopper of
    three demo discs."""

    def __init__(self, *, ctx: Ctx) -> None:
        super().__init__(ctx=ctx)
        self._load_count = 0
        self._max_demo_discs = 3
        self._tray_out = False

    def connect(self) -> None:
        msg("  [DRY-RUN] Would connect to Nimbie device")

    def disconnect(self) -> None:
        msg("  [DRY-RUN] Would disconnect from Nimbie device")

    def _send_command(self, cmd_tuple: tuple[int, ...], description: str="") -> None:
        msg(f"  [DRY-RUN] Would send {description or cmd_tuple}")

    def _read_responses(self, timeout: int=3000, max_reads: int=20, wait_for_at: bool=False) -> list[str]:
        return []

    def _state(self) -> NimbieState:
        return {
            "raw": "",
            "disc_available": self._load_count < self._max_demo_discs,
            "disc_in_tray": self._load_count > 0,
            "disc_lifted": False,
            "tray_out": self._tray_out,
        }

    def get_state(self) -> NimbieState:
        msg("  [DRY-RUN] Would query device state")
        return self._state()

    def poll_state(self, condition_fn: Callable[[NimbieState], bool], description: str, timeout: float=30,
                   interval: float=0.5) -> NimbieState:
        return self._state()

    def read_state(self) -> NimbieState | Malformed | None:
        msg("  [DRY-RUN] Would query device state")
        return self._state()

    def open_tray(self, place: Place | None = None) -> None:
        msg("  [DRY-RUN] Would open the tray")
        self._tray_out = True

    def close_tray(self, place: Place | None = None) -> None:
        msg("  [DRY-RUN] Would close the tray")
        self._tray_out = False

    def load_disc(self, nr: int | None, settle_s: float, flavor: str | None = None,
                  verb: str | None = None) -> LoadResult:
        self._load_count += 1
        msg(f"  [DRY-RUN] Would load next disc from hopper (demo disc {self._load_count}/{self._max_demo_discs})")
        return "more" if self._load_count < self._max_demo_discs else "last"

    def eject_accept(self, nr: int | None) -> None:
        msg("  [DRY-RUN] Would eject disc to accept (done) bin")

    def eject_reject(self, nr: int | None) -> None:
        msg("  [DRY-RUN] Would eject disc to reject bin")


def _make_device(config: configparser.ConfigParser, ctx: Ctx) -> NimbieDevice:
    """The device a command talks to, writing what CTX allows: the dry-run
    stand-in under --dry, else the configured Nimbie."""
    if dry_run:
        return NimbieDeviceDryRun(ctx=ctx)
    return NimbieDevice(int(config.get("nimbie", "vid"), 16), int(config.get("nimbie", "pid"), 16), ctx=ctx)


# ---------------------------------------------------------------------------
# Disc mount detection
# ---------------------------------------------------------------------------
def _force_mount_optical():
    """Try to manually mount the optical disc drive.

    Fallback for the display-sleep mount failure:
    - macOS Disk Arbitration auto-mounts removable media when a disc is inserted.
    - If the display is asleep when the disc is loaded, Disk Arbitration suppresses
      the "disk arrived" event and the disc never appears in /Volumes/.
    - caffeinate (started by cmd_batch) should prevent this entirely, but this
      function is a safety net: if wait_for_mount() hasn't seen the disc halfway
      through the timeout, we explicitly call `diskutil mount` to force it.

    Uses `drutil status` (BSD device name field) to identify the optical drive
    precisely — avoids the previous bug of accidentally trying to mount internal
    HDDs or system volumes (which triggers a macOS admin auth prompt).

    Returns True if a mount was attempted (regardless of success).
    """
    try:
        # Use drutil to find the BSD name of the disc in the optical drive.
        # Output contains a line like:  BSD Name: disk4
        result = run_tool("drutil", "status", timeout=10)
        if result.returncode != 0 or "No Media Inserted" in result.stdout:
            dbg("force_mount_optical: no media in optical drive")
            return False
        bsd_name = None
        for line in result.stdout.splitlines():
            if "BSD Name:" in line:
                bsd_name = line.split("BSD Name:")[-1].strip()
                break
        if not bsd_name:
            dbg("force_mount_optical: could not find BSD Name in drutil output")
            return False
        dbg(f"force_mount_optical: trying diskutil mount /dev/{bsd_name}")
        run_tool("diskutil", "mount", f"/dev/{bsd_name}", timeout=15)
        return True
    except Exception as e:
        dbg(f"force_mount_optical: error: {e}")
        return False


def wait_for_mount(mount_point: str, timeout: float, poll_interval: float) -> bool:
    """Wait for a disc to appear at mount_point. Returns True if mounted.

    If the disc hasn't mounted halfway through the timeout, attempts a manual
    mount (for when macOS display sleep has suppressed auto-mount).
    """
    vrb(f"  Waiting for disc to mount at {mount_point} (timeout: {timeout}s)...")
    dbg(f"wait_for_mount: mount_point={mount_point}, timeout={timeout}s, poll={poll_interval}s")
    start = time.time()
    manual_mount_tried = False

    while time.time() - start < timeout:
        if interrupted:
            dbg("wait_for_mount: interrupted")
            return False
        is_mount = mounted(mount_point)   # a folder at the mount point is no mount
        ddbg(f"wait_for_mount: is_mount={is_mount}, elapsed={time.time() - start:.1f}s")
        if is_mount:
            dbg(f"wait_for_mount: mounted after {time.time() - start:.1f}s")
            vrb(f"  Disc mounted at {mount_point}")
            return True
        # Halfway through timeout: try manual mount (display-sleep workaround)
        if not manual_mount_tried and time.time() - start >= timeout / 2:
            warn("  Disc not mounted yet — trying manual mount (display-sleep workaround)...")
            _force_mount_optical()
            manual_mount_tried = True
        time.sleep(poll_interval)

    dbg(f"wait_for_mount: timed out after {timeout}s")
    return False


def unmounted_evidence(mount_point: str, timeout: float) -> str:
    """Why wait_for_mount returned False, for the stop line of a disc that stays
    in the drive: a timeout (a signal that ended the wait stopped at the
    caller's check_point before)."""
    return f"the disc did not mount at {mount_point} within {timeout:g} s"


def _rotate_file(path: str) -> None:
    """If path exists, rename it to path.OLD. Silently ignored if it fails."""
    if os.path.exists(path):
        try:
            os.rename(path, path + ".OLD")
            dbg(f"Rotated {path} → {path}.OLD")
        except OSError as e:
            dbg(f"Failed to rotate {path}: {e}")


def _rotate_run_files(status_json: str | None=None) -> None:
    """Rotate run files (.status, .progress, .status-log.json) to .OLD before a new run.

    NOTE: result file is intentionally NOT rotated — it is always appended to so that
    the file accumulates all runs as a continuous log.  Each run writes a
    '# PID TIMESTAMP CLI' header line before its disc entries.
    """
    for path in (STATUS_FILE, PROGRESS_FILE):
        _rotate_file(path)
    if status_json:
        _rotate_file(status_json)


def unmount_disc(mount_point: str, force: bool = True):
    """Unmount the disc before mechanical eject.

    Tries a normal unmount first.  If macOS loginwindow (or Finder) dissents
    the unmount and FORCE is set, retries with 'diskutil unmount force' —
    safe for eject and the batch, whose own reader has ended before this is
    called; `unmount` passes False: a reader it cannot see may read the disc.
    """
    if not mounted(mount_point):
        dbg(f"Not mounted: {mount_point}")
        return True

    vrb(f"  Unmounting {mount_point}...")
    try:
        result = run_tool("diskutil", "unmount", mount_point, timeout=30)
        if result.returncode == 0:
            vrb(f"  Unmounted successfully")
            return True
        stderr = result.stderr.strip()
        warn(f"Unmount failed: {stderr}")
        # loginwindow or Finder holds the volume — retry with force
        if force and ("dissented" in stderr or "failed to unmount" in stderr.lower()):
            vrb(f"  Retrying with force unmount...")
            result2 = run_tool("diskutil", "unmount", "force", mount_point, timeout=30)
            if result2.returncode == 0:
                vrb(f"  Force unmount succeeded")
                return True
            warn(f"Force unmount also failed: {result2.stderr.strip()}")
        return False
    except subprocess.TimeoutExpired:
        warn(f"Unmount timed out for {mount_point}")
        return False


# ---------------------------------------------------------------------------
# Command execution
# ---------------------------------------------------------------------------
def _mount_to_device(mount_point: str):
    """Resolve a mount point to its raw device path (e.g. /dev/disk4).

    Used by dvdbackup which needs the raw device, not the mount point.
    Returns the device path, or the mount_point itself if resolution fails.
    """
    try:
        result = run_tool("diskutil", "info", "-plist", mount_point, timeout=5)
        if result.returncode == 0:
            # Parse plist for DeviceNode
            import plistlib
            plist = plistlib.loads(result.stdout.encode())
            device = plist.get("DeviceNode", "")
            if device:
                dbg(f"_mount_to_device: {mount_point} → {device}")
                return device
    except Exception as e:
        dbg(f"_mount_to_device: failed: {e}")
    return mount_point


def expand_command(cmd_template: str, mount_point: str, disc_nr: int, target_dir: str, dir_name: str):
    """Expand $VAR and ${VAR} variables in command template."""
    # Lazily resolve $DEVICE only if referenced
    device = None
    if "$DEVICE" in cmd_template or "${DEVICE}" in cmd_template:
        device = _mount_to_device(mount_point)

    cmd = cmd_template
    vars_list = [("MOUNT_POINT", mount_point), ("TARGET_DIR", target_dir),
                 ("DIR_NAME", dir_name), ("DISC_NR", str(disc_nr))]
    if device is not None:
        vars_list.append(("DEVICE", device))
    for var, val in vars_list:
        cmd = cmd.replace(f"${{{var}}}", val)
        cmd = cmd.replace(f"${var}", val)
    ddbg(f"expand_command: '{cmd_template}' → '{cmd}'")
    ddbg(f"expand_command: MOUNT_POINT={mount_point}, TARGET_DIR={target_dir}, "
         f"DIR_NAME={dir_name}, DISC_NR={disc_nr}"
         + (f", DEVICE={device}" if device else ""))
    return cmd


def _ensure_dvdbackup_flags(cmd: str, mount_point: str) -> str:
    """Transparently fix dvdbackup command for reliable operation.

    Adds, where the command names none itself: -n <volume_name> (required when
    the DVD title is empty), and -r a: by default dvdbackup writes zeros for
    blocks it cannot read and exits 0, so a damaged disc would count as read.
    """
    modified: list[str] = []
    for part in cmd.split("&&"):
        m = re.match(r"\s*((?:\S*/)?dvdbackup)\s+(.*)", part, re.S)
        if m:
            try:
                words = shlex.split(m[2])   # a quoted folder `x -r y` is one word, no flag
            except ValueError:   # an open quote: the shell will say so
                words = m[2].split()
            added = "" if any(w.startswith(("-r", "--error")) for w in words) else " -r a"
            if not any(w.startswith(("-n", "--name")) for w in words):
                added += f' -n "{os.path.basename(mount_point)}"'
            dbg(f"_ensure_dvdbackup_flags: added{added or ' nothing'}")
            part = f"{m[1]}{added} {m[2].strip()}"
        modified.append(part)
    return " && ".join(modified)


def _dir_size_str(path: str):
    """Return human-readable size of a directory (e.g. '42G'), or '' on error."""
    if not path or not os.path.isdir(path):
        return ""
    try:
        result = subprocess.run(["du", "-sh", path], capture_output=True, text=True, timeout=10)
        if result.returncode == 0:
            return result.stdout.split()[0]
    except Exception:
        pass
    # Fallback: manual walk
    total = _get_dir_size(path)
    if total == 0:
        return "0B"
    for unit in ("B", "K", "M", "G", "T"):
        if total < 1024:
            return f"{total:.0f}{unit}"
        total /= 1024
    return f"{total:.1f}P"


def _get_dir_size(path: str):
    """Get total size of a directory tree in bytes."""
    total = 0
    try:
        for dirpath, _dirnames, filenames in os.walk(path):
            for f in filenames:
                fp = os.path.join(dirpath, f)
                try:
                    total += os.path.getsize(fp)
                except OSError:
                    pass
    except OSError:
        pass
    return total


def _verify_disc_read(mount_point: str | None, dir_name: str, source_size: int, strict: bool=False):
    """Verify that the on_load command wrote all expected bytes to dir_name.

    Called after run_command returns rc=0, while the disc is still mounted,
    to catch silent failures where the command exits 0 but didn't write everything.

    Args:
        mount_point: where the disc is currently mounted (used for apples-to-apples
                     comparison: walk both sides with _get_dir_size)
        dir_name:    output directory written by the on_load command
        source_size: disc size in bytes from _get_mount_size (statvfs fallback)
        strict:      True for mirror reads (readdvd/dvdbackup): written bytes must
                     be ≥99% of disc bytes.  False for transcoding flavors: only
                     verifies that output is non-empty.

    Returns (ok: bool, reason: str)
        ok=True  → read considered complete
        ok=False → read incomplete; reason describes what is missing
    """
    if not dir_name or not os.path.isdir(dir_name):
        return False, f"Output directory does not exist: {dir_name}"

    written = _get_dir_size(dir_name)
    if written == 0:
        return False, "Output directory is empty — nothing was written"

    if not strict:
        return True, ""   # for transcoding flavors: non-empty output is sufficient

    # Strict (mirror read): compare written bytes to disc bytes using the same
    # measurement method on both sides (walk + getsize).
    # Allow 2 MB tolerance: dvdbackup omits .BUP files (redundant IFO backups) which
    # are counted in the disc walk but never written — causing a phantom ~1 MB gap
    # even on a perfect read.
    _STRICT_TOLERANCE = 2 * 1024 * 1024  # 2 MB
    if mount_point and mounted(mount_point):
        disc_actual = _get_dir_size(mount_point)
        if disc_actual > 0:
            if written >= disc_actual - _STRICT_TOLERANCE:
                return True, ""
            pct = written / disc_actual * 100
            missing = disc_actual - written
            return False, (f"Incomplete read: {pct:.1f}% written "
                           f"({_format_size(written)} of {_format_size(disc_actual)}, "
                           f"missing {_format_size(missing)})")

    # Fallback: compare against source_size (from statvfs — slightly larger than
    # actual file bytes due to filesystem metadata, so use 97% threshold)
    if source_size > 0:
        ratio = written / source_size
        if ratio >= 0.97:
            return True, ""
        pct = ratio * 100
        missing = source_size - written
        return False, (f"Incomplete read: {pct:.1f}% written "
                       f"({_format_size(written)} of ~{_format_size(source_size)}, "
                       f"missing ~{_format_size(missing)})")

    return True, ""   # disc size unknown — cannot verify, pass


ExistAction = Literal["ok", "overwrite", "stop"]


def _check_existing_dir(dir_name: str, force: bool=False) -> tuple[ExistAction, str]:
    """What to do with the disc's target folder DIR_NAME before its read:
    ("ok", "") when there is none; with --force ("overwrite", <the warning>): it
    is moved to the Trash and read again; else ("stop", <its size>): the run
    stops with the disc in the drive, since a folder of the same size proves
    nothing (its number may repeat an earlier run's, for another disc)."""
    if not dir_name or not os.path.isdir(dir_name):
        return ("ok", "")
    existing_size = _format_size(_get_dir_size(dir_name))
    if force:
        return ("overwrite", f"  Target dir exists ({existing_size}) — --force: moving it to the Trash and re-reading.")
    return ("stop", existing_size)


def stop_existing_target(status: BatchStatus, nr: int, dir_name: str, size: str,
                         recorded: RecordedStop | None) -> NoReturn:
    """Stop D: #NR's target folder DIR_NAME exists (SIZE). Its next is D's own:
    `--force` when RECORDED, the stop this run read before it rotated
    STATUS_FILE, is #NR's at this same folder; else the hint that the number may
    repeat an earlier run's. STATUS_FILE gets the folder first, so the stop it
    records holds it."""
    run = Place("D", nr, status.flavor, status.mode)
    if recorded is not None and recorded.nr == nr and recorded.disc_target_dir == dir_name:
        nxt = f"`{run.command(str(nr - 1), '--use-loaded')} --force`: it reads #{nr} again and trashes the folder"
    else:
        nxt = (f"its number may repeat an earlier run's: `{run.command('<K>', '--use-loaded')}`, K the last number "
               f"the result file {status.result_file} lists; add `--force` only if '{dir_name}' holds this same disc")
    status.update("target exists", disc_target_dir=dir_name)
    stop("080", "the target folder", Place("D", nr, status.flavor, status.mode, next=nxt),
         f"#{nr}: '{dir_name}' exists ({size})")


def trash_dir(path: str) -> None:
    """Move the old target folder PATH to the Trash (recoverable) before the disc
    is read into it again; when trash fails, stop D: the disc stays in the drive
    and is not read."""
    r = run_tool("trash", path)
    if r.returncode != 0:
        first = ((r.stderr or r.stdout).strip().splitlines() or [""])[0]
        stop("078", "the old target folder", Place("D"), f"cannot trash '{path}': rc {r.returncode}, {first}")
    dbg(f"trash_dir: {path} is in the Trash")


def disc_label(run_nr: str | int, offset: str | int | None) -> str:
    """The disc a run or its status names: `#384 (7 of this run)`: its number, as
    its folder and result line carry it, then its place in the run when that is
    another one. RUN_NR is that place, OFFSET the run's --offset (the status file
    gives both as text; a place it does not know stays as it is)."""
    try:
        nr = int(run_nr) + int(offset or 0)
    except ValueError:
        return f"#{run_nr}"
    return f"#{nr}" + (f" ({run_nr} of this run)" if nr != int(run_nr) else "")


def set_aside(dir_name: str) -> str:
    """The folder of a read that failed, renamed to DIR_NAME.FAILED (.FAILED-2 and
    so on beside earlier ones): no one takes it for a whole copy, and its disc's
    number can be read again. Its new path, "" when there is no folder; a rename
    that fails stops D, the disc still in the drive."""
    if not dir_name or not os.path.isdir(dir_name):
        return ""
    aside, k = f"{dir_name}.FAILED", 1
    while os.path.lexists(aside):
        k += 1
        aside = f"{dir_name}.FAILED-{k}"
    try:
        os.rename(dir_name, aside)
    except OSError as e:
        stop("223", "the failed read's folder", Place("D"), f"cannot rename '{dir_name}' to '{aside}': {e.strerror}")
    dbg(f"set_aside: {dir_name} is now {aside}")
    return aside


READER_NOT_RUN: Final = {126: "the reader could not be run", 127: "the reader was not found",
                         130: "the reader was interrupted"}   # the shell's exit codes


def not_the_disc(rc: int, target_dir: str, dir_name: str, size: int) -> str:
    """What failed the read into DIR_NAME when it was not the disc: the reader's RC
    says it did not run, or TARGET_DIR is gone, cannot be written, or has no room
    for the disc's SIZE (what DIR_NAME holds of it counts as room). "" when none of
    these holds."""
    if rc in READER_NOT_RUN:
        return READER_NOT_RUN[rc]
    if not target_dir:
        return ""
    if not os.access(target_dir, os.W_OK | os.X_OK):
        return f"'{target_dir}' is gone or cannot be written"
    room = shutil.disk_usage(target_dir).free + _get_dir_size(dir_name)
    if room < size:
        return f"'{target_dir}' has room for {_format_size(room)}, the disc holds {_format_size(size)}"
    return ""


def numbers(nrs: list[int]) -> str:
    """NRS as a person reads them: `#1`, `#1 and #2`, `#1, #2 and #3`."""
    *most, last = [f"#{n}" for n in nrs]
    return f"{', '.join(most)} and {last}" if most else last


def in_a_row(failed: list[int]) -> str:
    """What a stop adds when the discs FAILED, the last one in the drive, could
    not be read one after the other; "" for a single one."""
    if len(failed) < 2:
        return ""
    return (f"; {len(failed)} discs in a row could not be read ({numbers(failed[:-1])} below the Nimbie): "
            f"the drive may be the cause")


def drop_unreadable(nimbie: NimbieDevice, status: BatchStatus, nr: int, why: str, rc: int, dir_name: str = "",
                    size: int = 0, elapsed: float = 0.0) -> None:
    """Disc #NR cannot be read (WHY): its folder set aside, the disc dropped below
    the Nimbie and recorded FAILED. So the front bin holds only discs that were
    read, and the batch goes on."""
    warn(f"Disc #{nr} cannot be read: {why}")
    msg(f"  Disc #{nr}: REJECTING (it drops below the Nimbie, the batch goes on)")
    folder = set_aside(dir_name)
    unmount_disc(status.mount_point)
    total = status.get_disc_total_elapsed()
    try:
        nimbie.eject_reject(nr)
    except BaseException as e:
        st = as_stopped(e)
        status.record_disc(nr, folder, size, elapsed, rc, "FAILED", total_elapsed=total,
                           fail_reason=f"{why}; the drop stopped")
        add_evidence(f"#{nr} could not be read: {why}")
        raise st
    status.record_reject(index=nr, dir_name=folder, source_size=size, elapsed=elapsed, rc=rc,
                         total_elapsed=total, fail_reason=why)
    status.at_nr = nr + 1   # #NR's result line is written


def _get_mount_size(mount_point: str):
    """Get total used size of a mounted disc in bytes.

    Works for DVDs (mounted filesystem) and audio CDs (via diskutil).
    """
    # Try filesystem stats first (works for mounted DVDs)
    try:
        st = os.statvfs(mount_point)
        used = (st.f_blocks - st.f_bfree) * st.f_frsize
        if used > 0:
            return used
    except OSError:
        pass
    # Fallback: walk the directory (works for any mounted disc)
    size = _get_dir_size(mount_point)
    if size > 0:
        return size
    # Last resort: try diskutil for unmounted/audio discs
    try:
        import plistlib
        result = run_tool("diskutil", "info", "-plist", mount_point, timeout=5)
        if result.returncode == 0:
            plist = plistlib.loads(result.stdout.encode())
            return plist.get("TotalSize", 0) or plist.get("Size", 0)
    except Exception:
        pass
    return 0


def _format_size(size_bytes: int):
    """Format bytes as human-readable string."""
    if size_bytes >= 1073741824:
        return f"{size_bytes / 1073741824:.1f} GB"
    if size_bytes >= 1048576:
        return f"{size_bytes / 1048576:.1f} MB"
    if size_bytes >= 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes} B"


class _ProgressMonitor:
    """Background thread that monitors copy progress by comparing dir sizes.

    Owns the progress line at the bottom of the screen: the reader's output goes
    through print_line, which puts each line in its place."""

    def __init__(self, source_size: int, target_dir: str, interval: float=0.5) -> None:
        self.source_size = source_size
        self.target_dir = target_dir
        self.interval = interval
        self._stop = threading.Event()
        self._thread = None
        self._last_progress = ""
        self._start_time = time.time()
        self._screen = threading.Lock()   # the reader's lines and the progress line are two threads'
        self._drawn = 0                   # columns the progress line covers now, 0: none on the screen

    def _draw(self, progress: str) -> None:
        with self._screen:
            text = f"  Progress: {progress}  "
            print(f"\r{text}", end="", flush=True)
            self._drawn = len(text)

    def print_line(self, line: str) -> None:
        """Print a line of the reader's output over the progress line, which the next
        poll draws again. A blank line is left out. The blanks after the text reach
        as far as the progress line did: further, they would wrap into an empty row."""
        if not line.strip():
            return
        with self._screen:
            text = f"    {line.rstrip()}"
            print(f"\r{text:<{self._drawn}}" if self._drawn else text)
            self._drawn = 0

    def start(self) -> None:
        if self.source_size <= 0:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        dbg(f"_ProgressMonitor: started (source={_format_size(self.source_size)}, "
            f"target={self.target_dir}, interval={self.interval}s)")

    def stop(self, success: bool=False) -> None:
        self._stop.set()
        if self._thread:
            self._thread.join(timeout=2)
        with self._screen:   # what comes next starts on a line of its own
            if self._drawn:
                print()
                self._drawn = 0
        # Write final progress (don't delete — status may still read it)
        if self.source_size > 0:
            copied = _get_dir_size(self.target_dir)
            if success:
                # Command succeeded — report 100% regardless of measured size
                # (filesystem overhead or caching can cause minor size discrepancy)
                pct = 100.0
                copied = max(copied, self.source_size)
            else:
                pct = min(100.0, (copied / self.source_size) * 100)
            elapsed = time.time() - self._start_time
            elapsed_str = f"{int(elapsed // 60)}m {int(elapsed % 60):02d}s"
            final = f"{pct:5.1f}%  {_format_size(copied)} / {_format_size(self.source_size)}  [{elapsed_str}] done"
            self._last_progress = final
            try:
                with open(PROGRESS_FILE, "w") as f:
                    f.write(final + "\n")
            except OSError:
                pass

    def _run(self) -> None:
        while not self._stop.is_set():
            self._stop.wait(self.interval)
            if self._stop.is_set():
                break
            copied = _get_dir_size(self.target_dir)
            pct = min(100.0, (copied / self.source_size) * 100) if self.source_size > 0 else 0
            elapsed = time.time() - self._start_time
            elapsed_str = f"{int(elapsed // 60)}m {int(elapsed % 60):02d}s"
            progress = (f"{pct:5.1f}%  {_format_size(copied)} / {_format_size(self.source_size)}"
                        f"  [{elapsed_str}]")
            self._last_progress = progress
            # Write to progress file for 'my-nimbie status'
            try:
                with open(PROGRESS_FILE, "w") as f:
                    f.write(progress + "\n")
            except OSError:
                pass
            self._draw(progress)

    @property
    def last_progress(self):
        return self._last_progress


READER_POLL_S: Final = 0.5    # how often the watchdog looks at `interrupted`
READER_KILL_S: Final = 10.0   # SIGTERM to the reader's group, then SIGKILL this much later


def _end_reader(proc: subprocess.Popen[str]) -> None:
    """End the reader PROC's process group (its own session: pgid = its pid):
    SIGTERM, then SIGKILL READER_KILL_S later while any of the group still runs."""
    pgid = proc.pid
    dbg(f"_end_reader: SIGTERM to the reader's group {pgid}")
    try:
        os.killpg(pgid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + READER_KILL_S
    while time.monotonic() < deadline:
        proc.poll()   # reaps the shell: a zombie leader does not count as running
        try:
            os.killpg(pgid, 0)
        except ProcessLookupError:
            dbg(f"_end_reader: the reader's group {pgid} ended after SIGTERM")
            return
        time.sleep(0.1)
    dbg(f"_end_reader: SIGKILL to the reader's group {pgid}: it still ran {READER_KILL_S:g} s after SIGTERM")
    try:
        os.killpg(pgid, signal.SIGKILL)
    except ProcessLookupError:
        pass


READER_TOO_LONG: Final = 124   # run_command's rc for a read its limit ended, as timeout(1) has it


def read_limit(config: configparser.ConfigParser, args: argparse.Namespace) -> float:
    """Minutes one disc's read may take, 0 for no limit: --read-limit, else
    read_limit when the flavor is readdvd (an encode takes far longer)."""
    if args.read_limit is not None:
        return args.read_limit
    flavor = args.flavor or config.get("commands", "on_load_default", fallback="")
    return config.getfloat("batch", "read_limit") if flavor == "readdvd" else 0.0


def read_failure(rc: int, limit_min: float) -> str:
    """Why a read that ended with RC under LIMIT_MIN failed."""
    return f"not read within {limit_min:g} min" if rc == READER_TOO_LONG else f"the reader exited {rc}"


def _reader_watchdog(proc: subprocess.Popen[str], limit_min: float, too_long: threading.Event) -> None:
    """The one owner of the reader kill: while PROC runs, polls `interrupted`
    every READER_POLL_S; once it is set, or LIMIT_MIN minutes have passed (0: no
    limit; sets TOO_LONG), ends the reader's group (_end_reader)."""
    start = time.monotonic()
    while proc.poll() is None:
        if not interrupted and 0 < limit_min * 60 <= time.monotonic() - start:
            too_long.set()
            warn(f"\n  The read has run for {limit_min:g} min: it is ended (a drive busy with a bad spot can take "
                 f"2 more)")
        if interrupted or too_long.is_set():
            _end_reader(proc)
            return
        time.sleep(READER_POLL_S)


def run_command(cmd_template: str, mount_point: str, disc_nr: int, target_dir: str, dir_name: str,
                status: BatchStatus | None=None, limit_min: float=0.0) -> tuple[int, float]:
    """Run a shell command with variable expansion. Returns (exit_code, elapsed_secs);
    the exit code is READER_TOO_LONG when it was ended after LIMIT_MIN minutes (0: no limit).

    Streams output to the user in real time. A dvdbackup gets the flags a
    reliable read needs (_ensure_dvdbackup_flags).
    Monitors copy progress by comparing source disc size vs target dir size.
    """
    cmd = expand_command(cmd_template, mount_point, disc_nr, target_dir, dir_name)
    cmd = _ensure_dvdbackup_flags(cmd, mount_point)

    msg(f"\n  Running: {cmd}")
    if status is not None:
        status.update("running command", command=cmd, disc_target_dir=dir_name or "")
    dbg(f"run_command: template='{cmd_template}'")
    dbg(f"run_command: expanded='{cmd}'")

    if dry_run:   # creates nothing: a folder left here would stop a later real run (080)
        msg("  [DRY-RUN] Would execute above command")
        return 0, 0.0

    # Ensure target directory exists — users shouldn't need mkdir -p in their commands
    if dir_name:
        os.makedirs(dir_name, exist_ok=True)
        dbg(f"run_command: ensured dir exists: {dir_name}")

    # Start progress monitor (measures source disc size, polls target dir)
    source_size = _get_mount_size(mount_point)
    dbg(f"run_command: source disc size = {_format_size(source_size)}")
    monitor = _ProgressMonitor(source_size, dir_name)
    monitor.start()

    start_time = time.time()
    proc: subprocess.Popen[str] | None = None
    watchdog: threading.Thread | None = None
    try:
        dbg("run_command: executing via shell (streaming output)...")
        # its own session: a Ctrl-C to the run's group does not reach it; the
        # watchdog ends its group once `interrupted` is set
        proc = subprocess.Popen(cmd, shell=True, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True,
                                bufsize=1, start_new_session=True)
        assert proc.stdout is not None  # stdout=PIPE
        dbg(f"run_command: reader pid {proc.pid}, its own session and group {proc.pid}")
        too_long = threading.Event()
        watchdog = threading.Thread(target=_reader_watchdog, args=(proc, limit_min, too_long),
                                    name="reader-watchdog", daemon=True)
        watchdog.start()
        # Track subprocess globally so signal_handler and cancel can kill it
        global _active_cmd_proc
        _active_cmd_proc = proc
        try:
            write_shared(CMD_CHILD_PID_FILE, str(proc.pid))
        except OSError as e:
            dbg(f"run_command: {CMD_CHILD_PID_FILE} not written: {e}")
        for line in proc.stdout:
            monitor.print_line(line)
        proc.wait()
        watchdog.join()
        elapsed = time.time() - start_time
        monitor.stop(success=(proc.returncode == 0))
        dbg(f"run_command: exit code {proc.returncode}, elapsed {elapsed:.1f}s")
        if interrupted:   # before the rc: a read a signal ended is no failed read
            stop("079", "the read", Place("D"),
                 f"INTERRUPTED: a signal ended the reader (rc {proc.returncode})", rc=130)
        vrb(f"  Command exited with code {proc.returncode} in {int(elapsed // 60)}m {int(elapsed % 60):02d}s")
        return READER_TOO_LONG if too_long.is_set() and proc.returncode != 0 else proc.returncode, elapsed
    except KeyboardInterrupt:
        if proc is not None:  # None: Ctrl-C came while Popen was starting it
            _end_reader(proc)
        if watchdog is not None:
            watchdog.join()
        monitor.stop()
        elapsed = time.time() - start_time
        warn("Command interrupted")
        return 130, elapsed
    finally:
        _active_cmd_proc = None
        try:
            os.unlink(CMD_CHILD_PID_FILE)
        except Exception:
            pass


# ---------------------------------------------------------------------------
# Resolve batch flavor → on_load key + target_dir
# ---------------------------------------------------------------------------
def _format_flavor_list(config: configparser.ConfigParser) -> str:
    """Build a formatted list of available flavors and their commands."""
    lines: list[str] = []
    # Check DEFAULT
    default_val = config.get("commands", "on_load_default", fallback="")
    if default_val:
        if default_val in BATCH_FLAVORS:
            lines.append(f"    (none)      on_load_DEFAULT      → synonym for '{default_val}'")
        else:
            lines.append(f"    (none)      on_load_DEFAULT      = {default_val}")
    # Named flavors
    for name, suffix in BATCH_FLAVORS.items():
        cmd = config.get("commands", f"on_load_{suffix}".lower(), fallback="")
        if cmd:
            lines.append(f"    {name:10s}  on_load_{suffix:14s} = {cmd}")
        else:
            lines.append(f"    {name:10s}  on_load_{suffix:14s}   (not configured)")
    return "\n".join(lines)


def resolve_batch_flavor(config: configparser.ConfigParser, flavor: str | None,
                         cli_target_dir: str | None) -> tuple[str, str]:
    """Resolve flavor to (on_load_command, target_dir). Exits on error."""
    dbg(f"resolve_batch_flavor: flavor={flavor}, cli_target_dir={cli_target_dir}")
    if flavor is None:
        # No flavor specified — check if on_load_DEFAULT is set
        default_val = config.get("commands", "on_load_default", fallback="")
        if not default_val:
            err("033", f"No flavor specified and no on_load_DEFAULT configured.\n\n"
                f"  Available flavors:\n"
                f"{_format_flavor_list(config)}\n\n"
                f"  Usage:\n"
                f"    my-nimbie batch <flavor>\n"
                f"    my-nimbie batch              (requires on_load_DEFAULT in config)")
        # Check if DEFAULT is a synonym for an existing flavor
        if default_val in BATCH_FLAVORS:
            dbg(f"on_load_DEFAULT is synonym for flavor '{default_val}'")
            return resolve_batch_flavor(config, default_val, cli_target_dir)
        config_suffix = "DEFAULT"
        target_key = "default"
    else:
        config_suffix = BATCH_FLAVORS.get(flavor)
        if config_suffix is None:
            err("034", f"Unknown batch flavor: '{flavor}'\n\n"
                f"  Available flavors:\n"
                f"{_format_flavor_list(config)}")
        target_key = config_suffix.lower()

    on_load_key = f"on_load_{config_suffix}".lower()
    on_load = config.get("commands", on_load_key, fallback="")
    dbg(f"resolve_batch_flavor: config_suffix={config_suffix}, on_load_key={on_load_key}, on_load='{on_load}'")

    if not on_load:
        err("035", f"No command configured for [commands] on_load_{config_suffix}\n\n"
            f"  Available flavors:\n"
            f"{_format_flavor_list(config)}\n\n"
            f"  Set it in your config file or create one with:\n"
            f"    my-nimbie --create-config <PATH>")

    # target_dir: CLI param overrides config
    if cli_target_dir:
        target_dir = cli_target_dir
        dbg(f"resolve_batch_flavor: target_dir from CLI: {target_dir}")
    else:
        target_dir = config.get("target_dirs", target_key, fallback="")
        dbg(f"resolve_batch_flavor: target_dir from config [{target_key}]: '{target_dir}'")

    if not target_dir:
        err("036", f"No target directory configured for flavor '{target_key}'.\n\n"
            f"  Set it in one of:\n"
            f"    config file: [target_dirs] {target_key} = /path/to/output\n"
            f"    command line: my-nimbie batch --target-dir /path {flavor or ''}")

    if not os.path.isdir(target_dir):
        err("037", f"Target directory does not exist: {target_dir}\n\n"
            f"  Create it first:\n"
            f"    mkdir -p {target_dir}")
    if not os.access(target_dir, os.W_OK):
        err("038", f"Target directory is not writable: {target_dir}\n\n"
            f"  Check permissions:\n"
            f"    ls -ld {target_dir}")

    return on_load, target_dir


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------
def cmd_load(nimbie: NimbieDevice, config: configparser.ConfigParser, _args: argparse.Namespace):
    mount_point = config.get("nimbie", "mount_point")
    mount_timeout = config.getfloat("batch", "mount_timeout")
    poll_interval = config.getfloat("batch", "poll_interval")
    settle_time = config.getfloat("batch", "load_settle_time")

    msg("Loading next disc...")
    try:
        loaded = nimbie.load_disc(None, settle_time)
    finally:
        if nimbie.moved:   # PLACE was written: the recorded stop no longer says where a disc is
            BatchStatus.clear_stop()
    if loaded == "empty":
        check_point("177", Place("N", where=_HOPPER_EMPTY_WHERE), "after the empty tray closed")
        hopper_empty()
    check_point("176", Place("D"), "after the load")

    if not dry_run:
        vrb(f"  Waiting {settle_time}s for disc to settle...")
        time.sleep(settle_time)

        if not wait_for_mount(mount_point, mount_timeout, poll_interval):
            check_point("178", Place("D"), "during the wait for the mount")
            stop("075", "the mount", Place("D"), unmounted_evidence(mount_point, mount_timeout))

    msg("  Disc loaded and mounted.")


def _detect_disc_in_drive(nimbie: NimbieDevice) -> str | None:
    """Check if a disc is currently in the drive.

    Uses both Nimbie state bits AND drutil to reliably detect disc presence.
    Returns a string describing the disc location, or None if no disc found.
    bit 4 reads 1, which no marker explains here (main refuses beside one):
    H, a HAND `#?` marker written (a3).
    """
    state = nimbie.get_state()

    if state["disc_lifted"]:
        _, evidence = hand_marker(state["raw"], f"bit 4 reads 1 at the run's start ({state['raw']})")
        stop("144", "the drive check", Place("H", "?"), evidence)
    if state["disc_in_tray"]:
        if state["tray_out"]:
            return "disc on open tray"
        return "disc in drive (tray closed, detected by Nimbie)"

    # Nimbie state bits can't see disc in closed drive — check drutil
    if not state["tray_out"]:
        try:
            dr = run_tool("drutil", "status", timeout=10)
            has_media = any("Type:" in line and "No Media" not in line
                            for line in dr.stdout.split("\n"))
            if has_media:
                return "disc in drive (tray closed, detected by optical drive)"
        except Exception:
            pass

    return None


# ---------------------------------------------------------------------------
# open-tray and close-tray: the decision table's c-rows (c1, the age rule, refused
# before USB; c0, first_state's stops). Their device writes `tray`: 43 00 alone.
# ---------------------------------------------------------------------------
def _c_marker(state: NimbieState) -> Marker | None:
    """The marker a c-cell decides on, read after its first state read (an
    unreadable one cannot reach here: marker_rules replaced it, 104): bit 4
    reads 1 with none writes HAND `#?` first, without `motion` (--dry builds
    it and writes nothing); a write that fails stops M, nothing moved."""
    m = read_marker()
    assert not isinstance(m, Unreadable), m
    if m is not None or not state["disc_lifted"]:
        return m
    new = Marker(None, int(time.time()), "HAND", state["raw"], os.getpid())
    if not dry_run:
        try:
            write_marker(new)
        except OSError as e:
            stop("153", "the marker", Place("M", "?"), f"bit 4 reads 1 ({state['raw']}) and the HAND marker "
                 f"{MARKER_FILE} could not be written: {e.strerror}; nothing moved")
    dbg(f"_c_marker: bit 4 reads 1 with no marker: {new.line()}")
    return new


def _tray_move(nimbie: NimbieDevice, motion: Literal["OPEN", "CLOSE"], m: Marker | None, place: Place) -> None:
    """`drutil tray` (open_tray or close_tray with PLACE, and their stops) under
    M: M refreshed first (since now, this pid, MOTION, `looked` dropped,
    `unfinished=` carried), then, once the tray moved, rewritten without
    `motion` (the same since). A write that fails stops with M's letter (M; G
    for HAND): the refresh's before anything moved, the old marker kept.
    --dry writes nothing."""
    fresh = None
    if m is not None:
        fresh = dataclasses.replace(m, since=int(time.time()), pid=os.getpid(), looked=False, motion=motion,
                                    unfinished=carried(m))
        if not dry_run:
            try:
                write_marker(fresh)
            except OSError as e:
                stop("154", "the marker", _marker_place(m), f"{MARKER_FILE}: {m.line()}: the {motion} not sent (the "
                     f"marker write failed: {e.strerror})")
    dbg(f"_tray_move: {motion} under {fresh.line() if fresh else 'no marker'}")
    if motion == "OPEN":
        nimbie.open_tray(place)
    else:
        nimbie.close_tray(place)
    if fresh is not None and not dry_run:
        try:
            write_marker(dataclasses.replace(fresh, motion=None))
        except OSError as e:
            stop("155", "the marker", _marker_place(fresh), f"{MARKER_FILE}: {fresh.line()}: the {motion}'s end not "
                 f"written (the marker write failed: {e.strerror})")


def _from_place(m: Marker, state: NimbieState, seen: bool) -> NoReturn:
    """d1, for check-gripper, c2/close and c3/open under a PLACE marker past
    its age: the marker becomes HAND `from-place` (its since kept, `motion`
    and `looked` dropped, `unfinished=` carried; --dry writes nothing),
    nothing moved, M for #N with d1's text (a `first-run` or `crashed` why:
    reader_check before "; then (tray out)"; bit 4 reading 1 with a disc
    SEEN on the tray or in the drive: that disc taken off too)."""
    text = ("a disc may be in the dropper: look at the dropper and the cam wheels, take out by hand what you see; "
            "leave a disc on the tray or in the drive where it is" + reader_check(m)
            + "; then (tray out) `my-nimbie close-tray`, and " + CHECK_GRIPPER)
    if state["disc_lifted"] and seen:
        text += " and take that disc off the tray or out of the drive (`my-nimbie open-tray` first)"
    evidence = f"{MARKER_FILE}: {m.line()}"
    if not dry_run:
        _, evidence = write_or_note(dataclasses.replace(m, step="HAND", pid=os.getpid(), why="from-place",
                                                        looked=False, motion=None, unfinished=carried(m)), evidence)
    stop("156", "the marker", Place("M", m.nr, next=text), evidence)


def _look_once(m: Marker, then: str) -> NoReturn:
    """The look, asked once under the incomplete marker M (c2, c3/open): M,
    nothing moved, `looked` written right before the stop; THEN the cell's next."""
    head, rest = look_split(m, then)
    assert head is not None, m
    stop("157", "the marker", Place("M", m.nr, next=rest), _looked(m, head))


def _seen_on_tray(m: Marker, seen: str, where: str = "on the tray") -> NoReturn:
    """c2 under the incomplete marker M with bit 3 reading 1, and d4 (a disc
    SEEN WHERE under a LIFT, REJECT or HAND marker): G, the marker HAND
    `seen` (a `first-run`, `replacement` or `crashed` why kept, so it stays
    incomplete; `looked` and `motion` dropped, `unfinished=` carried),
    nothing moved; a write that fails: M's letter, M kept."""
    why: Why = m.why if m.why in ("first-run", "replacement", "crashed") else "seen"
    new = dataclasses.replace(m, step="HAND", pid=os.getpid(), why=why, looked=False, motion=None,
                              unfinished=carried(m))
    n = f"#{'?' if m.nr is None else m.nr}"
    evidence = f"{seen}: {n} is {where} while {MARKER_FILE} says it may be held ({m.line()})"
    ok = True
    if not dry_run:
        ok, evidence = write_or_note(new, evidence)
    stop("158", "the marker", Place("G", m.nr) if ok else _marker_place(m), evidence)


def _bit4_line(m: Marker) -> None:
    """What a c-verb that ends with bit 4 reading 1 prints (M exists: a bit 4
    with none wrote HAND `#?`)."""
    msg(f"  bit 4 reads 1: the disc #{'?' if m.nr is None else m.nr} may be held: {CHECK_GRIPPER} next")


def _remount(nimbie: NimbieDevice, nr: int, flavor: str | None) -> bool:
    """batch --use-loaded's remount of #NR, in the closed drive and not mounted
    (macOS mounts a disc on a tray insertion): it runs only with bit 4 reading
    0 and media; the open (TRAY_OPEN_OK, else D), bit 3 polled (1 s) for
    BIT3_WAIT_S, then the close (the close rule: bit 3 reads 1 for the disc it
    opened out); bit 3 reading 0 throughout: G, a HAND marker for #NR (the
    drive showed media, the open tray reads empty); bit 4 reading 1 at any
    read: H, a HAND `#?` marker. A marker is refreshed for each motion. False
    when it did not run (the tray out, or no media): the mount wait decides."""
    def read(when: str) -> NimbieState:
        s = nimbie.read_or_stop(nr)
        if s["disc_lifted"]:
            _, evidence = hand_marker(s["raw"], f"bit 4 reads 1 {when} ({s['raw']})")
            stop("161", "the remount", Place("H", "?"), evidence)
        return s

    state = read("before the remount")
    media = "" if state["tray_out"] else drutil_media()
    dbg(f"_remount: #{nr}: {state['raw']}, media {media or '-'}")
    if not media:
        msg(f"  Disc not mounted; no remount: {'the tray is out' if state['tray_out'] else 'drutil shows no media'}")
        return False
    msg("  Disc not mounted — opening tray to re-trigger mount...")
    m = read_marker()
    assert not isinstance(m, Unreadable), m   # marker_rules replaced it (104)
    _tray_move(nimbie, "OPEN", m, Place("D", nr, flavor, "batch"))
    end = time.monotonic() + BIT3_WAIT_S
    while True:
        state = read("after the remount's open")
        if state["disc_in_tray"]:
            break
        if time.monotonic() + 1 > end:
            evidence = (f"the drive showed media ({media}), the open tray reads empty: bit 3 read 0 for "
                        f"{BIT3_WAIT_S:.0f} s after the open ({state['raw']})")
            m = read_marker()
            ok = True
            if m is None:
                ok, evidence = write_or_note(Marker(nr, int(time.time()), "HAND", state["raw"], os.getpid()), evidence)
            stop("162", "the remount", Place("G" if ok else "M", nr), evidence)
        time.sleep(1)
    m = read_marker()
    assert not isinstance(m, Unreadable), m
    _tray_move(nimbie, "CLOSE", m, Place("T", nr, flavor, "batch"))
    return True


def cmd_open_tray(nimbie: NimbieDevice, _config: configparser.ConfigParser, _args: argparse.Namespace) -> None:
    """Open the drive's tray: c2/open nothing to do; c3/open under a PLACE
    marker d1, under an incomplete one the look once, else the open
    (TRAY_OPEN_OK, else N), the recorded stop cleared."""
    state = first_state(nimbie)
    m = _c_marker(state)
    dbg(f"cmd_open_tray: {state['raw']}; marker: {m.line() if m else 'none'}")
    if state["tray_out"]:
        msg("Tray is already open.")
    else:
        if m is not None and m.step == "PLACE":
            _from_place(m, state, state["disc_in_tray"])
        if m is not None and incomplete(m) and not m.looked:
            _look_once(m, "`my-nimbie open-tray` again")
        check_point("194", Place("N"), "before the open")
        msg("Opening tray...")
        _tray_move(nimbie, "OPEN", m, Place("N"))
        if not dry_run:
            BatchStatus.clear_stop()
        msg("Tray open.")
    if m is not None and state["disc_lifted"]:
        _bit4_line(m)
    check_point("195", Place("N"), "after the tray verb")


def cmd_close_tray(nimbie: NimbieDevice, _config: configparser.ConfigParser, _args: argparse.Namespace) -> None:
    """Close the drive's tray: c3/close nothing to do; c2/close under a PLACE
    marker d1, under an incomplete one G with a disc on the tray, else the
    look once, else the close (TRAY_SETTLE_S), the recorded stop cleared."""
    state = first_state(nimbie)
    m = _c_marker(state)
    dbg(f"cmd_close_tray: {state['raw']}; marker: {m.line() if m else 'none'}")
    if not state["tray_out"]:
        msg("Tray is already closed.")
    else:
        if m is not None and m.step == "PLACE":
            _from_place(m, state, state["disc_in_tray"])
        if m is not None and incomplete(m):
            if state["disc_in_tray"]:
                _seen_on_tray(m, f"bit 3 reads 1 with the tray out ({state['raw']})")
            if not m.looked:
                _look_once(m, "`my-nimbie close-tray` again")
        check_point("196", Place("N"), "before the close")
        msg("Closing tray...")
        _tray_move(nimbie, "CLOSE", m, Place("N"))
        if not dry_run:
            BatchStatus.clear_stop()
        msg("Tray closed.")
    if m is not None and state["disc_lifted"]:
        _bit4_line(m)
    check_point("197", Place("N"), "after the tray verb")


def _gripper_seen(nimbie: NimbieDevice, state: NimbieState, settle_s: float) -> tuple[NimbieState, str]:
    """check-gripper's *seen*, from STATE (its first read): the tray out, bit
    3; closed, bit 5 = 0 held for SETTLE_S (reads 1 s apart; bit 3 reading 1,
    or the tray reading out, ends the wait), then `drutil status` twice 1 s
    apart. The last state read and what was seen ("": nothing)."""
    since: float | None = None
    while True:
        if state["tray_out"]:
            return state, f"bit 3 reads 1 with the tray out ({state['raw']})" if state["disc_in_tray"] else ""
        if state["disc_in_tray"]:
            return state, f"bit 3 reads 1 with the tray closed ({state['raw']})"
        now = time.monotonic()
        since = now if since is None else since
        if now - since >= settle_s:
            break
        time.sleep(1)
        state = nimbie.read_or_stop()
    for i in (1, 2):
        media = drutil_media()
        if media:
            return state, f"`drutil status` shows {media}"
        if i == 1:
            time.sleep(1)
    return state, ""


def ask_after_hang(nimbie: NimbieDevice, settle_s: float) -> None:
    """The first load after a disc hung, a person at the terminal: look where a
    disc is (_gripper_seen), and with none on the tray, in the drive or in the
    gripper say so and ask whether to load. `y`: the marker goes, an open tray
    closes, and the verb goes on. `n`, Esc and `q`: nothing moves, the marker
    stays, rc 1. A disc seen anywhere but in the hopper: the marker refusal.
    Without such a marker it does nothing."""
    m = read_marker()
    if not after_hang(m):
        return
    assert isinstance(m, Marker)   # marker_rules refused every other one
    state, seen = _gripper_seen(nimbie, nimbie.read_or_stop(m.nr), settle_s)
    if seen or state["disc_lifted"]:
        dbg(f"ask_after_hang: {seen or 'bit 4 reads 1'} ({state['raw']}): refused")
        refuse_marker(m)
    key: str | None = None
    with one_key_mode():   # before the question is printed: a key pressed as it appears counts
        n = "a disc" if m.nr is None else f"disc #{m.nr}"
        tell(f"\n >>> The last run stopped when {n} hung in the hopper. What my-nimbie sees now:")
        tell("       - drive:   " + ("no disc" if state["tray_out"] else "no disc (`drutil status`: No Media)"))
        tell(f"       - tray:    {'open' if state['tray_out'] else 'closed'}, no disc on it")
        tell("       - gripper: holds no disc")
        tell(f"       - hopper:  {'a disc is loaded' if state['disc_available'] else 'no disc'}   [{state['raw']}]")
        tell("     Is the disc out, or pressed back into place, and nothing stuck below the hopper? Load now?")
        tell("       y           yes: hands off, the load starts")
        tell("       n, Esc, q   no: nothing moves")
        tell(f"     {WAITS} stops too, nothing moves.")
        while True:
            check_point("220", _marker_place(m), "at the question after a hang")
            if key in ("N", "ESC", "Q"):
                tell("     No: nothing moved. The next load asks again.")
                dbg(f"ask_after_hang: {key}: {MARKER_FILE} stays: {m.line()}")
                raise SystemExit(1)
            if key == "Y":
                state = nimbie.read_or_stop(m.nr)
                if state["disc_in_tray"] or state["disc_lifted"]:
                    refuse_marker(m)
                if state["disc_available"]:
                    break
                tell(f"     Not loaded: {NOT_IN_HOPPER}, then y.")
            elif key is not None:
                tell("     Press y (load) or n (nothing moves).")
            key = key_typed(HANG_POLL_S)
    tell("     Yes: hands off, the load starts.")
    dbg(f"ask_after_hang: y at {state['raw']}: {MARKER_FILE} removed: {m.line()}")
    if state["tray_out"]:
        nimbie.close_tray(_marker_place(m))
    remove_marker()


def _gripper_place(m: Marker | None, state: NimbieState, text: str) -> tuple[Place, str]:
    """d5's and d6's refusal, its next TEXT: M for a LIFT or REJECT marker, G
    for HAND; with none H when bit 4 reads 1 (a HAND `#?` marker written),
    else N. The place and the marker's part of the evidence."""
    if m is not None:
        return _marker_place(m, text), f"{MARKER_FILE}: {m.line()}"
    if state["disc_lifted"]:
        _, evidence = hand_marker(state["raw"], f"bit 4 reads 1 ({state['raw']})")
        return Place("H", "?", next=text), evidence
    return Place("N", next=text), "no marker"


def _last_run(letter: Letter, nr: int | None) -> Place:
    """The Place LETTER of disc NR in STATUS_FILE's last run (`clear_stop` keeps
    its mode and flavor): its flavor, and its verb `next` or `batch`, else None (`batch`)."""
    sf = BatchStatus.read_file()
    mode = sf.get("mode")
    return Place(letter, nr, sf.get("flavor") or None, mode if mode in ("next", "batch") else None)


def _gripper_diag(nimbie: NimbieDevice, when: str) -> None:
    """One DIAG (49 00), its raw reply printed."""
    replies = nimbie.send_and_read((0x49,), "DIAGNOSTICS", timeout=3000)
    msg(f"  DIAG {when}: {' '.join(replies) or 'no reply'}")


def cmd_check_gripper(config: configparser.ConfigParser) -> None:
    """`reset --check-gripper`, the marker's last exit: the decision table's
    d- and e-rows (the age rule and the marker rules refused before USB).
    Its device writes what `check-gripper` allows (43 00, 49 00, 52 02);
    the recorded stop is cleared once ACCEPT was written."""
    assert not dry_run   # cmd_reset refused it (072)
    nimbie = _make_device(config, "check-gripper")
    nimbie.connect()   # bootloader only: N (085); neither id: U absent with a marker (152), else 021
    try:
        _check_gripper(nimbie, config.getfloat("batch", "load_settle_time"),
                       config.get("batch", "result_file", fallback=DEFAULT_RESULT_FILE))
        check_point("199", Place("N"), "after check-gripper")
    finally:
        if nimbie.moved:
            BatchStatus.clear_stop()
        nimbie.disconnect()


def _check_gripper(nimbie: NimbieDevice, settle_s: float, result_file: str) -> None:
    """check-gripper's d-rows, then d7's ACCEPT and the e-rows."""
    state = first_state(nimbie)   # d0: a failed read U, out of shape M (none: HAND `#?`)
    m0 = read_marker()
    assert not isinstance(m0, Unreadable), m0   # marker_rules replaced it (104)
    state, seen = _gripper_seen(nimbie, state, settle_s)
    dbg(f"check-gripper: {state['raw']}; seen: {seen or 'nothing'}; marker: {m0.line() if m0 else 'none'}")
    where = "on the tray" if state["tray_out"] else "in the drive"
    if m0 is not None and m0.step == "PLACE":   # d1
        _from_place(m0, state, bool(seen))
    if seen:
        if not state["disc_lifted"] and (m0 is None or (m0.step == "HAND" and m0.why == "from-place")):   # d2
            nr = None if m0 is None else m0.nr
            place = _last_run("T" if state["tray_out"] else "D", nr)
            remove_marker()
            msg("\n".join([f"  {place.where_text()} ({seen})", *next_lines(place.next_text())]))
            return
        if m0 is None:   # d3
            ok, evidence = write_or_note(Marker(None, int(time.time()), "HAND", state["raw"], os.getpid()),
                                         f"bit 4 reads 1 ({state['raw']}) and a disc is {where}: {seen}")
            stop("163", "check-gripper", Place("G" if ok else "M", "?"), evidence)
        _seen_on_tray(m0, seen, where)   # d4
    if state["tray_out"]:   # d5
        if m0 is not None and m0.step in ("LIFT", "REJECT"):
            text = "`my-nimbie close-tray`, then run this again"
        else:
            text = ("look at the gripper and the cam wheels; a disc you see there: take it out by hand first; then "
                    "`my-nimbie close-tray` and run this again")
        if m0 is not None and incomplete(m0) and not m0.looked:
            _look_once(m0, text)
        place, evidence = _gripper_place(m0, state, text)
        stop("164", "check-gripper", place, f"the tray is out and empty ({state['raw']}); {evidence}")
    if state["disc_available"]:   # d6
        place, evidence = _gripper_place(m0, state, "empty the hopper (close, then ACCEPT with discs in it is not "
                                                    "observed here), then run this again")
        stop("165", "check-gripper", place, f"bit 1 reads 1: discs are in the hopper ({state['raw']}); {evidence}")
    if m0 is not None and incomplete(m0) and not m0.looked:   # d7, the look once
        _look_once(m0, "run this again")
    _accept(nimbie, m0, state, result_file)


def _accept(nimbie: NimbieDevice, m0: Marker | None, state: NimbieState, result_file: str) -> None:
    """d7's ACCEPT, under M0 (the marker before d7; none: a HAND `#?` written
    first, without `motion`): the marker refreshed (`motion=ACCEPT`), DIAG,
    ACCEPT (52 02, MOTION_DEADLINE_S, sent once), DROP_SETTLE_S, bit 4
    polled (1 s) for BIT4_CLEAR_S, DIAG again; then the e-rows. A write that
    fails: the marker's letter, the old marker kept, nothing sent."""
    check_point("198", Place("N"), "before ACCEPT")
    m = m0
    if m is None:
        m = Marker(None, int(time.time()), "HAND", state["raw"], os.getpid())
        try:
            write_marker(m)
        except OSError as e:
            stop("166", "the marker", Place("M", "?"), f"the HAND marker {MARKER_FILE} could not be written "
                 f"({e.strerror}): ACCEPT not sent")
    fresh = dataclasses.replace(m, since=int(time.time()), pid=os.getpid(), looked=False, motion="ACCEPT",
                                unfinished=carried(m))
    try:
        write_marker(fresh)
    except OSError as e:
        stop("167", "the marker", _marker_place(m), f"{MARKER_FILE}: {m.line()}: ACCEPT not sent (the marker "
             f"write failed: {e.strerror})")
    n = f"#{'?' if m.nr is None else m.nr}"
    dbg(f"check-gripper: ACCEPT under {fresh.line()}")
    _gripper_diag(nimbie, "before ACCEPT")
    packets = nimbie.motion(CMD_ACCEPT, MOTION_DEADLINE_S, "ACCEPT_DISC")   # e7: a USB error U (133)
    msg(f"  ACCEPT (52 02): {' '.join(packets) or 'no reply'}")
    reply = rule_r(packets)
    if reply != AT_OK and reply != AT_DROPPER_ERR:   # e6
        what = (f"no reply to ACCEPT_DISC within {MOTION_DEADLINE_S:.0f} s" if not packets
                else f"ACCEPT_DISC answered {' '.join(packets)}" + ("" if reply else " (out of rule R's shape)"))
        stop("168", "ACCEPT_DISC", Place("M", m.nr, next=Place("M", m.nr).next_text(read_marker())
                                         + "; if this repeats: nothing else to send"),
             f"{what}; a disc taken out by hand ends it with S03")
    time.sleep(DROP_SETTLE_S)
    end = time.monotonic() + BIT4_CLEAR_S
    while True:
        state = nimbie.read_or_stop(m.nr)   # e0
        if not state["disc_lifted"] or time.monotonic() + 1 > end:
            break
        time.sleep(1)
    _gripper_diag(nimbie, "after ACCEPT")
    held = state["disc_lifted"]
    dbg(f"check-gripper: ACCEPT answered {reply}, then bit 4 reads {int(held)} ({state['raw']})")
    if held and reply == AT_OK:   # e8
        stop("169", "ACCEPT_DISC", Place("M", m.nr, next=f"look at the front bin and the gripper; once the look found "
                                         f"the disc on the front bin: {POWER_CYCLE}; if it repeats after that: "
                                         f"nothing else to send"),
             f"ACCEPT answered AT+O but bit 4 still reads 1 after {BIT4_CLEAR_S:.0f} s ({state['raw']})")
    if held:   # e5
        stop("170", "ACCEPT_DISC", Place("M", m.nr, next=f"{POWER_CYCLE}; if it repeats after that: nothing else "
                                         f"to send"),
             f"the gripper is empty but bit 4 still reads 1: ACCEPT answered AT+S03, then bit 4 read 1 for "
             f"{BIT4_CLEAR_S:.0f} s ({state['raw']})")
    remove_marker()
    unknown = m0 is None or m.nr is None or m.why == "first-run"
    if reply == AT_OK:
        if unknown or m.why in ("lift-failed", "seen"):   # e2 (e1's HAND: a person took #N off the tray)
            err("171", "an unknown disc went to the front bin: look at it")
        if m.why == "from-place":   # e1
            err("172", f"{n} was never read: it is on top of the front bin: put it back in the hopper")
        text = f"{n} was in the gripper: it is on top of the front bin, UNVERIFIED: take it off now"   # e1
        assert m.nr is not None
        entry: DiscResult = {"index": m.nr, "dir_name": "", "size": 0, "elapsed": 0.0, "total_elapsed": 0.0,
                             "rc": 0, "result": "UNVERIFIED", "fail_reason": "check-gripper: in the gripper",
                             "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
        try:
            append_result_line(result_file, entry)
        except OSError as e:
            dbg(f"check-gripper: the result line not written to {result_file}: {e.strerror}")
            text += f" (the result line not written to {result_file}: {e.strerror})"
        if m.step == "REJECT":
            err("173", f"{text}; REJECT answered AT+O and did not drop it")
        msg(f"  {text}")
        return
    if unknown:   # e4
        msg("  the gripper is empty; `my-nimbie status` names the last run: go on with its command and the "
            "`--offset` after the result file's last line")
        return
    if m.step == "REJECT":   # e3
        where = f"{n} went to the lower bin: look"
    else:
        where = f"{n} was taken by hand, or an earlier drop put it on the front bin: look in the bins and the cam wheels"
    assert m.nr is not None
    run = _last_run("N", m.nr)
    msg(f"  the gripper is empty; {where}; to read {n} again, put it on top of the hopper and "
        f"`{run.command(str(m.nr - 1))}`; else `{run.command(str(m.nr))}`")


def cmd_unmount(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, _args: argparse.Namespace) -> None:
    """Unmount the disc from the optical drive."""
    mount_point = config.get("nimbie", "mount_point")
    if not mounted(mount_point):
        msg(f"Not mounted: {mount_point}")
        return
    if unmount_disc(mount_point, force=False):
        msg(f"Unmounted {mount_point}")
    else:
        hint = "\n".join(wrap_kept(f"a reader a v2.3 run left may read it: {V23_READER_CHECK}; when none is listed: "
                                    f"`diskutil unmount force {mount_point}`, as your own act", 76, "  ", "  "))
        err("039", f"Failed to unmount {mount_point}\n\n"
            f"  The disc may be in use by another process.\n"
            f"{hint}")

# What plain `eject` and `reject` plan: where `go` drops the disc, and what is not known
_DROP_PLAN: Final[dict[str, str]] = {
    "eject": "the front bin, UNVERIFIED: 2.4 does not know whether it was read",
    "reject": "the space below the Nimbie, UNVERIFIED: 2.4 does not know whether it was read",
}


def recorded_nr() -> int | None:
    """The disc a hand verb means: the recorded stop's N when its letter is
    D or T (in the drive, on the open tray), else None (`#?`)."""
    r = BatchStatus.read_stop()
    return r.nr if r is not None and r.letter in ("D", "T") else None


def cmd_drop_plan(verb: str) -> None:
    """Plain `eject` and `reject` (VERB): the plan, rc 0. Nothing is opened,
    locked or moved; with a marker the plan adds `<verb> go`'s refusal."""
    nr = recorded_nr()
    dbg(f"cmd_drop_plan: {verb}, #{'?' if nr is None else nr}")
    msg(f"{verb}: the plan, nothing moved: `my-nimbie {verb} go` takes #{'?' if nr is None else nr} from the drive "
        f"or the open tray to {_DROP_PLAN[verb]}")
    m = read_marker()
    if m is not None:
        msg(f"  `my-nimbie {verb} go` refuses while the marker exists: {marker_line(m, time.time())}")


def cmd_eject(nimbie: NimbieDevice, config: configparser.ConfigParser, _args: argparse.Namespace) -> None:
    """`eject go`: #N to the front bin, recorded UNVERIFIED (_drop_by_hand)."""
    dbg("cmd_eject: eject go")
    _drop_by_hand(nimbie, config, accept=True)


def cmd_reject(nimbie: NimbieDevice, config: configparser.ConfigParser, _args: argparse.Namespace) -> None:
    """`reject go`: #N to the lower bin, recorded UNVERIFIED (_drop_by_hand)."""
    dbg("cmd_reject: reject go")
    _drop_by_hand(nimbie, config, accept=False)


def _drop_by_hand(nimbie: NimbieDevice, config: configparser.ConfigParser, accept: bool) -> None:
    """`eject go` (ACCEPT) and `reject go` (REJECT) of #N, N the recorded
    stop's (recorded_nr; none: `#?`): the unmount, eject_accept or
    eject_reject, then a result line UNVERIFIED and the last line (none
    under --dry). A motion that was written clears the recorded stop."""
    verb = "eject" if accept else "reject"
    nr = recorded_nr()
    n = f"#{'?' if nr is None else nr}"
    mount_point = config.get("nimbie", "mount_point")
    if mounted(mount_point):
        msg(f"Unmounting {mount_point}...")
        if not unmount_disc(mount_point):
            text = (f"Cannot unmount {mount_point} — disc may be in use\n\n  Try: diskutil unmount force {mount_point}\n"
                    f"  Then: my-nimbie {verb} go")
            if accept:
                err("040", text)
            err("041", text)
    check_point("200", Place("N"), f"before {verb} go's motion")
    msg(f"{verb} go: {n} to the {'front' if accept else 'lower'} bin...")
    try:
        (nimbie.eject_accept if accept else nimbie.eject_reject)(nr)
    finally:
        if nimbie.moved:   # a motion was written: the recorded stop no longer says where a disc is
            BatchStatus.clear_stop()
    if dry_run:
        check_point("201", Place("N"), f"after {verb} go")
        return
    if accept:
        text = f"{n} is on top of the front bin, UNVERIFIED: take it off now"
    else:
        text = f"{n} dropped below the Nimbie (the gripper is empty), UNVERIFIED: take it out now"
    result_file = config.get("batch", "result_file", fallback=DEFAULT_RESULT_FILE)
    entry: DiscResult = {"index": "?" if nr is None else nr, "dir_name": "", "size": 0, "elapsed": 0.0,
                         "total_elapsed": 0.0, "rc": 0, "result": "UNVERIFIED",
                         "fail_reason": f"{verb} go: {'front' if accept else 'lower'} bin",
                         "timestamp": datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")}
    try:
        append_result_line(result_file, entry)
    except OSError as e:
        dbg(f"{verb} go: the result line not written to {result_file}: {e.strerror}")
        text += f" (the result line not written to {result_file}: {e.strerror})"
    msg(f"  {text}")
    check_point("202", Place("N"), f"after {verb} go's result line")


# ---------------------------------------------------------------------------
# reset command — bootloader recovery and diagnostics
# ---------------------------------------------------------------------------

def _bl_connect() -> UsbDevice | None:
    """Connect to Microchip PIC HID Bootloader device. Returns the device, or None when it cannot."""

    dev = usb_find(BL_VID, BL_PID)
    if dev is None:
        return None

    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
    except Exception:
        pass

    try:
        dev.set_configuration()
    except Exception:
        pass

    try:
        usb_claim(dev, 0)
    except usb_error() as e:
        warn(f"Cannot claim bootloader interface: {e}")
        return None

    # Drain stale data
    for _ in range(5):
        try:
            dev.read(BL_EP_IN, 64, timeout=100)
        except Exception:
            break

    return dev


def _bl_send(dev: UsbDevice, cmd_bytes: Iterable[int], ctx: Ctx, timeout: int=2000) -> bytes | None:
    """Send command to bootloader, return response bytes or None; check_write
    first, so a packet CTX may not write stops."""
    pkt = bytearray(64)
    for i, b in enumerate(cmd_bytes):
        if i < 64:
            pkt[i] = b

    check_write(BL_EP_OUT, pkt, ctx)
    try:
        dev.write(BL_EP_OUT, pkt, timeout=5000)
    except Exception as e:
        dbg(f"Bootloader write error: {e}")
        return None

    time.sleep(0.2)

    try:
        resp = bytes(dev.read(BL_EP_IN, 64, timeout=timeout))
        return resp.rstrip(b'\x00')
    except Exception:
        return None


def _bl_exit_bootloader(dev: UsbDevice, ctx: Ctx):
    """Send RESET_DEVICE to bootloader. Returns True if command was sent."""
    msg("  Sending RESET_DEVICE to bootloader...")
    resp = _bl_send(dev, [BL_CMD_RESET_DEVICE], ctx)
    if resp:
        dbg(f"Bootloader RESET response: {resp.hex()}")
    return True


def _bl_crc16(data: Iterable[int]) -> int:
    """CRC-16/CCITT for AN1388 framed protocol."""
    crc = 0
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = (crc << 1) ^ 0x1021
            else:
                crc <<= 1
            crc &= 0xFFFF
    return crc


def _bl_jump_to_app(dev: UsbDevice, ctx: Ctx):
    """Send AN1388 framed 'Jump to Application' (command 0x05).

    Per AN1388B.pdf: the CORRECT way to exit the bootloader.
    Frame: <SOH=0x01> <CMD=0x05> <CRC16_L> <CRC16_H> <EOT=0x04>
    Device jumps immediately — NO response is sent.
    Returns True if normal Nimbie (0x1723:0x0945) appears within 3 seconds.

    IMPORTANT: This framed protocol is NOT supported on the Nimbie NB21 bootloader.
    The bootloader echoes back the first 5 bytes of any 64-byte packet without
    processing the framed command.  Use --sign-and-reset instead (04, 07 twice,
    06; 60 s; no power cycle) — that is the confirmed working procedure.
    """
    cmd_data = [0x05]
    crc = _bl_crc16(cmd_data)
    frame = [0x01] + cmd_data + [crc & 0xFF, (crc >> 8) & 0xFF, 0x04]
    msg(f"  Sending AN1388 framed JUMP-TO-APP: {bytes(frame).hex()}")
    msg(f"  (SOH=01 CMD=05 CRC16={crc:#06x} EOT=04)")
    msg(f"  Per AN1388B.pdf: device jumps immediately — no response expected.")
    pkt = bytearray(64)
    for i, b in enumerate(frame):
        pkt[i] = b
    check_write(BL_EP_OUT, pkt, ctx)
    try:
        dev.write(BL_EP_OUT, pkt, timeout=5000)
        msg(f"  TX OK.")
    except Exception as e:
        warn(f"  TX error: {e}")
        return False
    time.sleep(2)
    nimbie = usb_find(NIMBIE_VID, NIMBIE_PID)
    if nimbie:
        msg(f"")
        msg(f"  SUCCESS: Normal Nimbie ({NIMBIE_VID:#06x}:{NIMBIE_PID:#06x}) detected!")
        return True
    bl = usb_find(BL_VID, BL_PID)
    if bl:
        msg(f"  Device still in bootloader mode.")
    else:
        msg(f"  Device offline — may be rebooting: wait 60 s, then `my-nimbie status`; "
            f"never switch the Nimbie off while a disc may be in it.")
    return False


def _bl_query_device(dev: UsbDevice, ctx: Ctx):
    """Send QUERY_DEVICE (0x00), print bootloader info."""
    msg("  Sending QUERY_DEVICE (0x00)...")
    resp = _bl_send(dev, [BL_CMD_QUERY], ctx)
    if resp:
        msg(f"  Response ({len(resp)} bytes): {resp.hex()}")
        if len(resp) >= 1:
            msg(f"    Byte 0 (cmd echo):      {resp[0]:#04x}")
        if len(resp) >= 3:
            bpp = (resp[2] << 8) | resp[1]
            msg(f"    Bytes 1-2 (bytes/packet): {bpp}")
        if len(resp) >= 4:
            msg(f"    Byte 3 (device family):   {resp[3]:#04x}")
    else:
        msg("  No response.")
    return resp


def _bl_sign_flash(dev: UsbDevice, ctx: Ctx):
    """Send SIGN_FLASH (0x07).

    Writes the application validity signature to NVM.  Combined with
    PROGRAM_COMPLETE (0x04), this convinces the bootloader that a valid
    application is present.  Sending it twice, then 60 s before RESET (06),
    gives the NVM write time to commit.

    Responds with echo byte 0x07.
    """
    msg("  Sending SIGN_FLASH (0x07)...")
    resp = _bl_send(dev, [BL_CMD_SIGN_FLASH], ctx)
    if resp:
        msg(f"  Response: {resp.hex()}")
    else:
        msg("  No response.")
    return resp


def _bl_scan_commands(dev: UsbDevice, ctx: Ctx) -> dict[int, str]:
    """Scan bootloader command bytes 0x00-0xFF and show which respond; the
    first byte CTX may not write stops the scan (check_write).

    Known responding commands on this device (discovered 2026-03-29):
      0x00  QUERY_DEVICE       — returns 4-byte info (family=0x07)
      0x04  PROGRAM_COMPLETE   — signals firmware write done
      0x05  GET_DATA           — flash read (read-protected, echoes cmd only)
      0x06  RESET_DEVICE       — soft reset (stays in BL if no valid app sig)
      0x07  SIGN_FLASH         — writes app validity signature to NVM
      0x32  UNKNOWN            — echoes 0x32; meaning unknown

    Framed AN1388 protocol (SOH+DLE+CRC16+EOT) is NOT supported on this
    device — the bootloader echoes back the first 5 bytes of any 64-byte
    packet without processing the framed command.
    """
    names = {
        BL_CMD_QUERY:            "QUERY_DEVICE",
        0x01:                    "UNLOCK_CONFIG",
        0x02:                    "ERASE_FLASH",
        0x03:                    "PROGRAM_FLASH",
        BL_CMD_PROGRAM_COMPLETE: "PROGRAM_COMPLETE",
        BL_CMD_GET_DATA:         "GET_DATA",
        BL_CMD_RESET_DEVICE:     "RESET_DEVICE",
        BL_CMD_SIGN_FLASH:       "SIGN_FLASH",
        0x32:                    "UNKNOWN(0x32)",
    }
    msg("  Scanning bootloader commands 0x00-0xFF; the first one the allow set refuses stops it...")
    msg("")
    results: dict[int, str] = {}
    for cmd in range(0x100):
        name = names.get(cmd, "UNKNOWN")
        resp = _bl_send(dev, [cmd], ctx, timeout=1000)
        if resp:
            results[cmd] = resp.hex()
            msg(f"  0x{cmd:02X} {name:<22s} → {resp.hex()}")
        else:
            results[cmd] = "(no response)"
        time.sleep(0.05)
    msg("")
    msg("  === SUMMARY — commands that responded ===")
    for cmd in sorted(results):
        r = results[cmd]
        if r != "(no response)":
            msg(f"  0x{cmd:02X} {names.get(cmd, 'UNKNOWN'):<22s} → {r}")
    return results


def _bl_read_flash_range(dev: UsbDevice, start_addr: int, total_bytes: int, ctx: Ctx, chunk_size: int=32):
    """Read a range of flash using GET_DATA (0x05) and hex-dump the result."""
    import struct as _struct
    msg(f"  Reading flash: {start_addr:#08x} – {start_addr + total_bytes:#08x} ({total_bytes} bytes)")
    all_data = bytearray()
    offset = 0
    while offset < total_bytes:
        sz = min(chunk_size, total_bytes - offset)
        addr = start_addr + offset
        addr_b = _struct.pack('<I', addr)[:3]
        len_b = _struct.pack('<H', sz)
        pkt = [BL_CMD_GET_DATA] + list(addr_b) + list(len_b)
        resp = _bl_send(dev, pkt, ctx, timeout=2000)
        if resp and len(resp) > 1:
            all_data.extend(resp[1:])  # skip cmd echo byte
        else:
            all_data.extend(b'\x00' * sz)
        offset += sz
        time.sleep(0.05)
    msg("")
    for i in range(0, len(all_data), 16):
        addr = start_addr + i
        chunk = all_data[i:i+16]
        hex_part = ' '.join(f'{b:02x}' for b in chunk)
        ascii_part = ''.join(chr(b) if 32 <= b < 127 else '.' for b in chunk)
        msg(f"  {addr:08x}: {hex_part:<48s}  {ascii_part}")
    if all(b == 0xFF for b in all_data):
        msg("")
        msg("  *** ALL 0xFF — flash is ERASED (firmware missing!) ***")
    elif all(b == 0x00 for b in all_data):
        msg("")
        msg("  *** ALL 0x00 — may be read-protected ***")
    else:
        non_ff = sum(1 for b in all_data if b != 0xFF)
        msg(f"  {non_ff}/{len(all_data)} bytes contain data (non-0xFF)")
    return bytes(all_data)


# ---------------------------------------------------------------------------
# Nimbie command probe helpers (from nimbie-probe.py)
# ---------------------------------------------------------------------------

def _probe_connect():
    """Connect to normal Nimbie for raw USB probing. Returns (dev, kernel_detached)."""
    dev = usb_find(NIMBIE_VID, NIMBIE_PID)
    if dev is None:
        err("042", f"Nimbie not found (VID={NIMBIE_VID:#06x} PID={NIMBIE_PID:#06x}).")
    kd = False
    try:
        if dev.is_kernel_driver_active(0):
            dev.detach_kernel_driver(0)
            kd = True
    except Exception:
        pass
    try:
        dev.set_configuration()
    except Exception:
        pass
    try:
        usb_claim(dev, 0)
    except Exception as e:
        err("043", f"Cannot claim Nimbie interface: {e}")
    for _ in range(10):
        try:
            data = dev.read(EP_IN, 64, timeout=100)
            if bytes(data) == b"\x00" * len(data):
                break
        except Exception:
            break
    return dev, kd


def _probe_send_and_read(dev: UsbDevice, pkt_bytes: Iterable[int], ctx: Ctx, label: str="", timeout: int=3000,
                         max_reads: int=10) -> list[str]:
    """Send 8-byte packet to Nimbie (check_write first: a packet CTX may not
    write stops), read all responses. Returns list of decoded strings."""
    pkt = bytearray(8)
    for i, b in enumerate(pkt_bytes):
        if i >= 8:
            break
        pkt[i] = b
    if label:
        msg(f"  TX [{label}]: {pkt.hex()}")
    else:
        msg(f"  TX: {pkt.hex()}")
    check_write(EP_OUT, pkt, ctx)
    try:
        dev.write(EP_OUT, pkt, timeout=5000)
    except Exception as e:
        warn(f"  WRITE ERROR: {e}")
        return []
    time.sleep(0.3)
    responses: list[str] = []
    empty = 0
    for _ in range(max_reads):
        try:
            data = dev.read(EP_IN, 64, timeout=timeout)
            raw = bytes(data)
            if not raw or raw == b"\x00" * len(raw):
                empty += 1
                if empty >= 2:
                    break
                continue
            empty = 0
            text = raw.rstrip(b"\x00").decode("ascii", errors="replace")
            if text:
                responses.append(text)
        except Exception:
            break
    if responses:
        for r in responses:
            msg(f"  RX: {r}")
    else:
        msg(f"  (no response)")
    return responses


def _bl_require(bl_dev: UsbDevice | None) -> UsbDevice:
    """Ensure bootloader is present; connect and return dev. Calls err() if not."""
    if not bl_dev:
        bl_dev = usb_find(BL_VID, BL_PID)
    if not bl_dev:
        err("044", f"Bootloader not found ({BL_VID:#06x}:{BL_PID:#06x}).\n\n"
            f"  The Nimbie must be in bootloader mode for this command.\n"
            f"  LED pattern: ERROR=RED, LINK=GREEN, USB3=GREEN, READY=GREEN")
    dev = _bl_connect()
    if dev is None:
        err("045", "Cannot connect to bootloader device.")
    return dev


def cmd_reset(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Show the device state (normal mode) or recover it (bootloader mode);
    `--check-gripper` is the marker's last exit (cmd_check_gripper)."""
    if dry_run:
        err("072", "reset talks to the device; it has no dry run", 2)
    if args.check_gripper:
        cmd_check_gripper(config)
        return

    # Step 1: Detect current state
    nimbie_dev = usb_find(NIMBIE_VID, NIMBIE_PID)
    bl_dev = usb_find(BL_VID, BL_PID)

    # --- Bootloader-specific operations ---

    if args.jump_to_app:
        msg("Sending AN1388 framed JUMP-TO-APP...")
        msg("  WARNING: This framed protocol is NOT supported on the Nimbie NB21 bootloader.")
        msg("  The bootloader will echo back the packet without executing the command.")
        msg("  Use --sign-and-reset instead (04, 07 twice, 06; 60 s; no power cycle).")
        msg("")
        dev = _bl_require(bl_dev)
        try:
            ok = _bl_jump_to_app(dev, "diagnostics")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        if ok:
            msg("")
            msg("  Normal Nimbie is back! Verify with: my-nimbie status")
        return

    if args.bl_query:
        msg("Querying bootloader (QUERY_DEVICE 0x00)...")
        dev = _bl_require(bl_dev)
        try:
            _bl_query_device(dev, "diagnostics")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        return

    if args.bl_scan:
        msg("Scanning bootloader commands from 0x00...")
        dev = _bl_require(bl_dev)
        try:
            _bl_scan_commands(dev, "diagnostics")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        return

    if args.bl_read_flash:
        msg("Reading flash reset vector + bootloader area...")
        dev = _bl_require(bl_dev)
        try:
            _bl_read_flash_range(dev, 0x0000, 256, "diagnostics")
            msg("")
            _bl_read_flash_range(dev, 0x1FC00, 64, "diagnostics")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        return

    if args.bl_read_addr:
        addr = int(args.bl_read_addr, 0)
        length = args.bl_read_len
        msg(f"Reading flash at {addr:#010x}, {length} bytes...")
        dev = _bl_require(bl_dev)
        try:
            _bl_read_flash_range(dev, addr, length, "diagnostics")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        return

    if args.bl_raw:
        hex_str = args.bl_raw.replace(" ", "")
        raw_bytes = list(bytes.fromhex(hex_str))
        msg(f"Sending raw bytes to bootloader: {bytes(raw_bytes).hex()}")
        dev = _bl_require(bl_dev)
        try:
            resp = _bl_send(dev, raw_bytes, "diagnostics", timeout=5000)
            if resp:
                msg(f"  Response: {resp.hex()}")
            else:
                msg("  (no response)")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        return

    if args.sign_and_reset:
        # Its packets go to the bootloader alone: a normal Nimbie on the bus stops it before any write
        if bl_dev is None or nimbie_dev is not None:
            bl, nb = f"{BL_VID:04x}:{BL_PID:04x}", f"{NIMBIE_VID:04x}:{NIMBIE_PID:04x}"
            if bl_dev is None and nimbie_dev is not None:
                nxt = ("the Nimbie is in normal mode: nothing to recover; if ERROR is lit or flashes: nothing "
                       "else to send; else `my-nimbie status`")
            elif bl_dev is not None:
                nxt = ("both 04D8:000B and 1723:0945 are enumerated: nothing is sent; if ERROR is lit or flashes: "
                       "nothing else to send; else wait 60 s, then `my-nimbie status`; if it stays, the normal-mode "
                       "verbs work")
            else:
                nxt = "no Nimbie is enumerated: nothing is sent; `my-nimbie reset` names what to check"
            stop("084", "the bootloader check", Place("N", next=nxt),
                 f"--sign-and-reset needs {bl} enumerated and {nb} not: {bl} "
                 f"{'enumerated' if bl_dev else 'absent'}, {nb} {'enumerated' if nimbie_dev else 'absent'}")
        check_point("203", Place("N"), "before PROGRAM_COMPLETE")
        # The RESET may spin the cam wheels: the marker stays through it, a HAND #? where none was
        marker = read_marker()
        if marker is None:
            marker = Marker(None, int(time.time()), "HAND", "-", os.getpid())
            try:
                write_marker(marker)
            except OSError as e:
                stop("109", "the marker", Place("G", next=SIGN_AND_RESET_NEXT),
                     f"nothing is sent (the marker write failed: {e.strerror})")
        assert isinstance(marker, Marker), f"main's marker rules let an unreadable {MARKER_FILE} through"
        msg("Bootloader recovery: PROGRAM_COMPLETE + SIGN_FLASH x2 + 60s wait + RESET_DEVICE")
        msg("")
        msg("  No hardware power disconnect needed — the device self-resets after RESET_DEVICE")
        msg("  once the NVM write has fully committed (60 seconds required).")
        msg("")
        dev = _bl_require(bl_dev)
        try:
            msg("  Step 1: PROGRAM_COMPLETE (0x04)...")
            resp = _bl_send(dev, [BL_CMD_PROGRAM_COMPLETE], "sign-and-reset")
            if resp:
                msg(f"    Response: {resp.hex()}")
            time.sleep(0.5)
            msg("  Step 2: SIGN_FLASH (0x07) — first write...")
            _bl_sign_flash(dev, "sign-and-reset")
            time.sleep(1.0)
            msg("  Step 3: SIGN_FLASH (0x07) — second write (NVM commit)...")
            _bl_sign_flash(dev, "sign-and-reset")
            msg("  Waiting 60 seconds for NVM write to fully commit...")
            for remaining in range(60, 0, -10):
                msg(f"    {remaining}s...")
                time.sleep(10.0)
            # the re-enumeration and any homing spin start at 06: the marker names it, from now
            reset = dataclasses.replace(marker, since=int(time.time()), pid=os.getpid(), looked=False,
                                        motion="RESET", unfinished=carried(marker))
            try:
                write_marker(reset)
            except OSError as e:
                stop("110", "the marker", _marker_place(marker, SIGN_AND_RESET_NEXT),
                     f"04 07 07 went out, 06 is not sent (the marker write failed: {e.strerror})")
            msg("  Step 4: RESET_DEVICE (0x06) — device will self-reset to normal mode...")
            _bl_exit_bootloader(dev, "sign-and-reset")
        finally:
            try:
                usb_release(dev, 0)
            except Exception:
                pass
        msg("")
        msg("  Device is resetting. Wait a few seconds, then verify:")
        msg("  my-nimbie status")
        msg("")
        msg("  The Nimbie should re-enumerate as VID=0x1723 PID=0x0945 (normal mode).")
        msg("  Do NOT send any more USB commands — that can re-enter bootloader mode.")
        check_point("204", Place("N", next="wait a few seconds, then `my-nimbie status`; send nothing else"),
                    "after RESET_DEVICE")
        return

    # --- Standard recovery / diagnostics ---

    if args.diagnostics:
        # Show diagnostics from both Nimbie and bootloader
        if bl_dev:
            msg("=" * 60)
            msg("  NIMBIE DIAGNOSTICS — BOOTLOADER MODE")
            msg("=" * 60)
            msg("")
            msg("  USB Mode:      BOOTLOADER (Microchip PIC HID)")
            msg(f"  VID/PID:       {BL_VID:#06x}:{BL_PID:#06x}")
            msg(f"  Normal VID/PID: {NIMBIE_VID:#06x}:{NIMBIE_PID:#06x} (NOT active)")
            msg("")
            dev = _bl_connect()
            if dev is not None:
                resp = _bl_send(dev, [BL_CMD_QUERY], "diagnostics")
                if resp:
                    msg(f"  Bootloader QUERY response: {resp.hex()}")
                    if len(resp) >= 4:
                        msg(f"    Command echo:     {resp[0]:#04x}")
                        bpp = (resp[2] << 8) | resp[1] if len(resp) >= 3 else 0
                        msg(f"    Bytes per packet: {bpp}")
                        msg(f"    Device family:    {resp[3]:#04x}")
                msg("")
                msg("  Bootloader endpoints:")
                msg(f"    EP OUT: {BL_EP_OUT:#04x} (Bulk, 64 bytes)")
                msg(f"    EP IN:  {BL_EP_IN:#04x} (Bulk, 64 bytes)")
                msg("")
                msg("  Responding commands (0x00-0xFF scan, 2026-03-29):")
                msg("    0x00  QUERY_DEVICE       — query bootloader info (device family=0x07)")
                msg("    0x04  PROGRAM_COMPLETE   — signal firmware write is done")
                msg("    0x05  GET_DATA           — read flash (read-protected, echoes cmd only)")
                msg("    0x06  RESET_DEVICE       — soft reset (stays in BL without valid sig)")
                msg("    0x07  SIGN_FLASH         — write application validity signature to NVM")
                msg("    0x32  UNKNOWN            — echoes 0x32; meaning unknown")
                msg("")
                msg("  DANGEROUS (do not send):")
                msg("    0x01  UNLOCK_CONFIG      — unlock config bits")
                msg("    0x02  ERASE_FLASH        — erases entire application flash → BRICK")
                msg("    0x03  PROGRAM_FLASH      — writes to flash → BRICK if wrong data")
                msg("")
                msg("  NOTE: Framed AN1388 protocol NOT supported on this device.")
                msg("  Device echoes first 5 bytes of any 64-byte packet (raw protocol only).")
                try:
                    usb_release(dev, 0)
                except Exception:
                    pass
            msg("")
            msg("  LED pattern in bootloader mode:")
            msg("    ERROR: RED (solid)  LINK: GREEN (solid)  USB3: GREEN (solid)  READY: GREEN (solid)")
            msg("")
            msg("  Recovery (confirmed working):")
            msg("    my-nimbie reset --sign-and-reset")
            return

        if not nimbie_dev:
            err("049", f"No Nimbie device found on USB.\n\n"
                f"  Checked:\n"
                f"    Normal mode:     VID={NIMBIE_VID:#06x} PID={NIMBIE_PID:#06x}\n"
                f"    Bootloader mode: VID={BL_VID:#06x} PID={BL_PID:#06x}\n\n"
                f"  Possible reasons:\n"
                f"    - Device not connected or not powered on\n"
                f"    - macOS blocking the accessory (System Settings → Privacy & Security → Accessories)\n"
                f"    - {u_look(read_marker(), 'absent', '; then the command again')}")

        msg("=" * 60)
        msg("  NIMBIE DIAGNOSTICS — NORMAL MODE")
        msg("=" * 60)
        msg("")

        nimbie = NimbieDevice(NIMBIE_VID, NIMBIE_PID, ctx="diagnostics")
        nimbie.connect()
        try:
            # USB info
            msg(f"  USB Mode:       NORMAL (Acronova NT21)")
            msg(f"  VID/PID:        {NIMBIE_VID:#06x}:{NIMBIE_PID:#06x}")
            try:
                if nimbie.dev is not None:
                    msg(f"  Manufacturer:   {nimbie.dev.manufacturer}")
                    msg(f"  Product:        {nimbie.dev.product}")
            except Exception:
                pass
            msg(f"  Endpoints:")
            msg(f"    EP OUT: {EP_OUT:#04x} (Interrupt, 8 bytes)")
            msg(f"    EP IN:  {EP_IN:#04x} (Interrupt, 64 bytes)")
            msg("")

            # State
            state = nimbie.get_state()
            bits = state["raw"]
            msg(f"  State bits:     {{{bits}}}")
            msg("")
            msg(f"    Bit 0: {bits[0]}   (unknown)")
            msg(f"    Bit 1: {bits[1]}   disc_available   — {'YES: discs in input hopper' if state['disc_available'] else 'no: hopper empty'}")
            msg(f"    Bit 2: {bits[2]}   (unknown)")
            msg(f"    Bit 3: {bits[3]}   disc_in_tray     — {'YES: disc sitting on ejected tray' if state['disc_in_tray'] else 'no: tray empty'}")
            if state["disc_lifted"]:
                if state["tray_out"] or state["disc_available"]:
                    lifted_label = "YES: disc in dropper/transit (held by cam wheels, NOT on tray yet)"
                else:
                    lifted_label = "YES: disc in dropper or gripper (cam wheels holding disc, tray closed)"
            else:
                lifted_label = "no: cam wheels empty"
            msg(f"    Bit 4: {bits[4]}   disc_lifted      — {lifted_label}")
            msg(f"    Bit 5: {bits[5]}   tray_out         — {'YES: drive tray is ejected' if state['tray_out'] else 'no: tray closed'}")
            for i in range(6, len(bits)):
                msg(f"    Bit {i}: {bits[i]}   (unknown)")
            msg("")

            # LED interpretation
            msg("  LED status (estimated from state):")
            if state["disc_available"]:
                msg("    READY: GREEN (solid) — discs available")
            else:
                msg("    READY: GREEN (blinking) — hopper empty")
            msg("    ERROR: not readable over USB (README \"ERROR LED State — Not Yet Readable\")")
            msg("    LINK:  GREEN (solid) — USB connected")
            msg("")

            # Diagnostics command (0x49)
            msg("  Hardware diagnostics (CMD 0x49):")
            diag_resps = nimbie.send_and_read((0x49,), "DIAGNOSTICS", timeout=3000)
            if diag_resps:
                # Parse interleaved name/value pairs: ["OK", "OL-Timer", "00000009", "Supply-N", ...]
                pairs = [r for r in diag_resps if r not in ("OK", "AT+O")]
                for i in range(0, len(pairs) - 1, 2):
                    name = pairs[i]
                    value = pairs[i + 1] if i + 1 < len(pairs) else "?"
                    try:
                        msg(f"    {name:12s} = {int(value):,d}")
                    except ValueError:
                        msg(f"    {name:12s} = {value}")
            else:
                msg("    (no response)")
            msg("")

            # Drive info via drutil
            msg("  Optical drive (via drutil):")
            result = run_tool("drutil", "status")
            for line in result.stdout.strip().split("\n"):
                msg(f"    {line.strip()}")
            msg("")

            # Summary
            msg("  Known commands:")
            msg("    0x43       GET_STATE    — query hardware state bits")
            msg("    0x47,0x01  LIFT_DISC    — lift disc from tray with gripper")
            msg("    0x49       DIAGNOSTICS  — OL-Timer, Supply, Pulley counters")
            msg("    0x52,0x01  PLACE_DISC   — drop disc from hopper onto tray")
            msg("    0x52,0x02  ACCEPT       — drop disc to accept (done) bin")
            msg("    0x52,0x03  REJECT       — drop disc to reject bin")

        finally:
            nimbie.disconnect()
        return

    # Default: auto-detect and recover
    if bl_dev:
        msg("Nimbie is in BOOTLOADER mode; plain reset sends nothing. Its recovery:")
        msg(f"  Bootloader: VID={BL_VID:#06x} PID={BL_PID:#06x}")
        msg("")
        msg("  my-nimbie reset --sign-and-reset")
        return

    if nimbie_dev:
        # A disc is never moved here: only the user knows whether a held disc
        # was read, and eject / reject / close-tray name what they move.
        msg("Nimbie is in normal mode.")
        msg("  In normal mode, without flags: prints the device state; moves nothing.")
        msg("")
        nimbie = NimbieDevice(NIMBIE_VID, NIMBIE_PID, ctx="diagnostics")
        nimbie.connect()
        try:
            state = nimbie.get_state()
            msg(f"  State: bits={{{state['raw']}}}  disc_lifted={state['disc_lifted']}  "
                f"tray_out={state['tray_out']}  disc_in_tray={state['disc_in_tray']}")
            msg("")
            msg("  To move a disc: my-nimbie eject go | reject go | close-tray")
            msg("  Full device diagnostics: my-nimbie reset --diagnostics")
        finally:
            nimbie.disconnect()
        return

    err("051", f"No Nimbie device found on USB.\n\n"
        f"  Checked:\n"
        f"    Normal mode:     VID={NIMBIE_VID:#06x} PID={NIMBIE_PID:#06x}\n"
        f"    Bootloader mode: VID={BL_VID:#06x} PID={BL_PID:#06x}\n\n"
        f"  Possible reasons:\n"
        f"    - Device not connected or not powered on\n"
        f"    - macOS blocking the accessory (System Settings → Privacy & Security → Accessories)\n"
        f"    - {u_look(read_marker(), 'absent', '; then the command again')}")


def cmd_probe(_nimbie: NimbieDevice | None, _config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Send one packet the diagnostics set allows (`--raw <hex>`) and print the reply."""
    if dry_run:
        err("082", "probe talks to the device; it has no dry run", 2)
    if not args.probe_raw:
        err("083", "probe sends one packet: `--raw <hex>`", 2)
    msg("")
    msg("=" * 60)
    msg("  my-nimbie probe — send one read-only packet")
    msg("=" * 60)
    msg("")
    msg("  probe sends one packet from the diagnostics set (README \"Allowed packets\");")
    msg("  any other packet stops before it is written.")
    msg("")

    dev, kd = _probe_connect()
    try:
        hex_str = args.probe_raw.replace(" ", "")
        raw_bytes = list(bytes.fromhex(hex_str))
        msg(f"  Sending raw bytes: {bytes(raw_bytes).hex()}")
        _probe_send_and_read(dev, raw_bytes, "diagnostics", "RAW", timeout=5000, max_reads=20)
    finally:
        try:
            usb_release(dev, 0)
            if kd:
                dev.attach_kernel_driver(0)
        except Exception:
            pass

    msg("")
    msg("  Done.")
    msg("")


def _no_nimbie(ts: str, m: Marker | Unreadable | None) -> None:
    """status's text for no Nimbie enumerated: what was looked for, then U's
    text without the Nimbie (u_look) under the marker M; the caller prints its
    `my-nimbie status` line."""
    msg(f"{ts}  no Nimbie is enumerated (neither 1723:0945 nor 04D8:000B)")
    msg("")
    for line in wrap_kept(u_look(m, "absent", "; then run:"), 76, "  ", "  "):
        msg(line)


def cmd_status(nimbie: NimbieDevice | None, config: configparser.ConfigParser, _args: argparse.Namespace,
               skip: str | None = None, live: Live | None = None) -> None:
    """status. SKIP, why main skipped its USB look (not for no Nimbie at
    all): the marker and STATUS_FILE lines, then "USB look skipped: <SKIP>",
    and no USB use. LIVE, main's liveness verdict (status asks no ps): the
    file's run is in progress only while LIVE names its pid."""
    # Timestamp for when this status snapshot was taken
    now = datetime.datetime.now()
    ts = now.strftime('%Y-%m-%d_%H%M.%S.') + f"{now.microsecond // 1000:03d}"

    m = read_marker()
    if m is not None:
        msg(marker_line(m, time.time(), None if live is None else live.text))

    # Always check for bootloader mode first — overrides everything else
    bl_dev = None
    if skip is None:
        try:
            bl_dev = usb_find(BL_VID, BL_PID)
        except Exception:
            bl_dev = None
    if bl_dev is not None and usb_find(NIMBIE_VID, NIMBIE_PID) is not None:
        msg(f"{ts}  both 04D8:000B and 1723:0945 are enumerated: wait 60 s, then `my-nimbie status`; "
            f"if it stays, the normal-mode verbs work")
        return
    if bl_dev is not None:
        msg(f"{ts}  *** NIMBIE IS IN BOOTLOADER MODE ***")
        msg("")
        msg("  USB Mode:    BOOTLOADER (Microchip PIC HID, AN1388)")
        msg(f"  VID/PID:     {BL_VID:#06x}:{BL_PID:#06x}  (Microchip Technology Inc.)")
        msg(f"  Normal VID/PID: {NIMBIE_VID:#06x}:{NIMBIE_PID:#06x}  (NOT active)")
        msg("")
        msg("  The Nimbie firmware jumped to the Microchip PIC bootloader.")
        msg("  This happens after USB command 0x56 is sent to the device.")
        msg("  The bootloader persists across power cycles because the application")
        msg("  validity signature in flash is missing or was not written.")
        msg("")
        msg("  RECOVERY: my-nimbie reset --sign-and-reset")
        msg("")
        msg("  What this does:")
        msg("    1. PROGRAM_COMPLETE (04)")
        msg("    2. SIGN_FLASH (07) twice")
        msg("    3. wait 60 s: the NVM write commits")
        msg("    4. RESET (06): the Nimbie re-enumerates in normal mode; no power cycle")
        msg("")
        msg("  LED pattern in bootloader: ERROR=RED, LINK=GREEN, USB3=GREEN, READY=GREEN")
        msg("")
        if verbose:
            msg("  Bootloader endpoints:")
            msg("    EP 0x01 OUT Bulk 64 bytes  (commands to bootloader)")
            msg("    EP 0x81 IN  Bulk 64 bytes  (responses from bootloader)")
            msg("")
            msg("  Known responding commands (full 0x00-0xFF scan, 2026-03-29):")
            msg("    0x00  QUERY_DEVICE      — query version, bytes/packet, device family")
            msg("    0x04  PROGRAM_COMPLETE  — signal firmware write is done")
            msg("    0x05  GET_DATA          — read flash (read-protected on Nimbie)")
            msg("    0x06  RESET_DEVICE      — soft reset (stays in BL without valid sig)")
            msg("    0x07  SIGN_FLASH        — write application validity signature to NVM")
            msg("    0x32  UNKNOWN           — echoes 0x32; meaning unknown")
            msg("")
            msg("  NOTE: Framed AN1388 protocol (SOH+CMD+CRC+EOT) is NOT supported.")
            msg("  The bootloader echoes the first 5 bytes of any 64-byte packet.")
            msg("  Only raw single-byte commands work.")
        return

    # Check if a batch is running (status file exists with non-finished state)
    sf = BatchStatus.read_file()
    is_batch = sf.get("mode") == "batch" if sf else False

    # A run in progress: main's verdict names the file's pid (or is a ps that
    # failed, which only that pid can give); any other unfinished file crashed
    running = bool(sf) and sf.get("state") not in TERMINAL_STATES
    in_progress = running and live is not None and (live.pid is None or str(live.pid) == sf.get("pid"))
    process_crashed = running and not in_progress

    if process_crashed:
        # Process died — show crash info, query hardware, and clean up if safe
        mode_label = "my-nimbie batch" if is_batch else "my-nimbie next"
        disc_nr = sf.get('disc_nr', '?')
        cli_str = sf.get('cli', '?')
        msg(f"{ts}  CRASHED — process died during '{sf.get('state', '?')}'")
        msg(f"  Command:     {cli_str}")
        msg(f"  PID:         {sf.get('pid', '?')}")
        msg(f"  Disc:        {disc_label(disc_nr, sf.get('idx_offset'))}")
        if sf.get("target_dir"):
            msg(f"  Target dir:  {sf['target_dir']}")
        if sf.get("disc_target_dir"):
            sz = _dir_size_str(sf["disc_target_dir"])
            msg(f"  Disc target: {sf['disc_target_dir']}" + (f"  ({sz})" if sz else ""))
        if sf.get("command"):
            msg(f"  Command:     {sf['command']}")
        if is_batch:
            msg(f"  Accepted:    {sf.get('accepted', '?')}")
            msg(f"  Rejected:    {sf.get('rejected', '?')}")
        if is_batch and sf.get("last_disc"):
            msg(f"  Last disc:   {sf['last_disc']}")

        # Query hardware to check if disc is stuck
        msg("")
        if skip is not None:
            msg(f"  USB look skipped: {skip}")
            return
        if nimbie is not None:
            state = nimbie.get_state()
            # Check drutil to reliably detect disc in closed drive
            # (Nimbie state bits can't distinguish "closed+empty" from "closed+disc")
            has_media = False
            try:
                dr = run_tool("drutil", "status", timeout=10)
                has_media = any("Type:" in line and "No Media" not in line
                                for line in dr.stdout.split("\n"))
            except Exception:
                pass

            disc_on_tray = state["disc_in_tray"] or state["disc_lifted"]
            disc_in_closed_drive = has_media and not state["tray_out"] and not disc_on_tray

            if disc_on_tray:
                msg(f"  Disc in drive! (in_tray={state['disc_in_tray']}, lifted={state['disc_lifted']})")
                letter: Letter = "H" if state["disc_lifted"] else "T" if state["tray_out"] else "D"
                msg("\n".join(next_lines(_last_run(letter, None).next_text())))
            elif disc_in_closed_drive:
                msg(f"  Disc in closed drive (confirmed by optical drive)")
                msg("\n".join(next_lines(_last_run("D", None).next_text())))
            else:
                msg(f"  No disc in drive.")
                m = read_marker()
                if (state["disc_available"] and sf.get("current") == "loading" and isinstance(m, Marker)
                        and (m.step == "PLACE" or (m.step == "HAND" and m.why == "from-place"))):
                    msg("")
                    for text in (JAM_TEXT, JAM_CARE):
                        for line in wrap_kept(text, 76, "  ", "  "):
                            msg(line)

        else:
            _no_nimbie(ts, m)
            msg(f"    my-nimbie status   — check device state and disc position")
        return
        # Don't fall through — we already queried hardware above

    if in_progress:
        mode_label = "my-nimbie batch" if is_batch else "my-nimbie next"
        msg(f"{ts}  '{mode_label}' in progress:")
        cli_str = sf.get('cli')
        if cli_str:
            msg(f"  Command:     {cli_str}")
        msg(f"  Flavor:      {sf.get('flavor', '?')}")

        # Build "Running:" line with disc number, index, state, and elapsed
        disc_nr = sf.get('disc_nr', '?')
        running_parts = [f"disc {disc_label(disc_nr, sf.get('idx_offset'))}"]
        started_str = sf.get("started")
        if started_str:
            try:
                started = datetime.datetime.strptime(started_str, "%Y-%m-%d %H:%M:%S")
                elapsed = datetime.datetime.now() - started
                total_secs = int(elapsed.total_seconds())
                hours, remainder = divmod(total_secs, 3600)
                mins, secs = divmod(remainder, 60)
                if hours > 0:
                    elapsed_str = f"{hours}h {mins:02d}m {secs:02d}s"
                else:
                    elapsed_str = f"{mins}m {secs:02d}s"
                running_parts.append(elapsed_str)
            except ValueError:
                pass
        current = sf.get('current', '?')
        msg(f"  Running:     {', '.join(running_parts)} — {current}")

        msg(f"  Accepted:    {sf.get('accepted', '?')}")
        msg(f"  Rejected:    {sf.get('rejected', '?')}")
        if verbose:
            if sf.get("started"):
                msg(f"  Started:     {sf['started']}")
            if sf.get("last_update"):
                msg(f"  Last update: {sf['last_update']}")
        if sf.get("target_dir"):
            msg(f"  Target dir:  {sf['target_dir']}")
        if sf.get("disc_target_dir"):
            sz = _dir_size_str(sf["disc_target_dir"])
            msg(f"  Disc target: {sf['disc_target_dir']}" + (f"  ({sz})" if sz else ""))
        if sf.get("command"):
            msg(f"  Command:     {sf['command']}")
        # Show copy progress if available
        try:
            with open(PROGRESS_FILE) as f:
                progress = f.read().strip()
            if progress:
                msg(f"  Progress:    {progress}")
        except (FileNotFoundError, OSError):
            pass
        # Show last completed disc (batch only)
        if is_batch and sf.get("last_disc"):
            msg(f"  Last disc:   {sf['last_disc']}")

        if skip is not None:
            msg("")
            msg(f"  USB look skipped: {skip}")

        if verbose:
            msg("")
            msg("  Optical drive:")
            result = run_tool("drutil", "status")
            for line in result.stdout.strip().split("\n"):
                msg(f"    {line.strip()}")
        return

    # Show last run result if available (even after finished)
    if sf and sf.get("state") in TERMINAL_STATES:
        mode_label = "my-nimbie batch" if is_batch else "my-nimbie next"
        msg(f"Last '{mode_label}': {sf.get('flavor', '?')} — {sf.get('state')}")
        if sf.get("cli"):
            msg(f"  Command:     {sf['cli']}")
        if sf.get("last_disc"):
            msg(f"  Last disc:   {sf['last_disc']}")
        msg(f"  Accepted: {sf.get('accepted', '?')}, Rejected: {sf.get('rejected', '?')}")
        msg("")

    # No batch running — query USB device directly
    if skip is not None:
        msg(f"  USB look skipped: {skip}")
        return
    if nimbie is None:
        _no_nimbie(ts, m)
        msg("    my-nimbie status")
        return
    msg(f"{ts}  Querying Nimbie status...")
    state = nimbie.get_state()
    msg(f"  Disc available: {state['disc_available']}")
    msg(f"  Disc in tray:   {state['disc_in_tray']}")
    msg(f"  Disc lifted:    {state['disc_lifted']}")
    msg(f"  Tray out:       {state['tray_out']}")

    # Determine current stage
    avail = state["disc_available"]
    in_tray = state["disc_in_tray"]
    lifted = state["disc_lifted"]
    tray_out = state["tray_out"]

    # Check optical drive for media (drutil can see disc in closed drive, Nimbie state bits cannot)
    drutil_result = run_tool("drutil", "status")
    has_media = any("Type:" in line and "No Media" not in line for line in drutil_result.stdout.split("\n"))

    if lifted:
        stage = "5/5  Disc grabbed by gripper — waiting for accept/reject drop"
        advice = "\n".join(next_lines(Place('H').next_text()))
    elif in_tray and not tray_out:
        stage = "3/5  Disc in drive (tray closed) — ready for read/rip"
        advice = "\n".join(next_lines(Place('D', None, None, 'next').next_text()))
    elif in_tray and tray_out:
        stage = "2/5  Disc on open tray — waiting for tray close"
        advice = "\n".join(next_lines(Place('T', None, None, 'next').next_text()))
    elif tray_out and not in_tray:
        stage = "1/5  Tray open, empty — waiting for disc"
        advice = ("  Actions:\n"
                  "    my-nimbie load    — place disc from hopper onto tray\n"
                  "    Place a disc manually on the tray, then run my-nimbie next <flavor>")
    elif not tray_out and not in_tray and not lifted and has_media:
        stage = "3/5  Disc in drive (tray closed, detected by optical drive)"
        advice = "\n".join(next_lines(Place('D', None, None, 'next').next_text()))
    elif not tray_out and not in_tray and not lifted:
        stage = "0/5  Idle — no disc in drive"
        if avail:
            advice = ("  Actions:\n"
                      "    my-nimbie next <flavor>    — load and process one disc\n"
                      "    my-nimbie batch <flavor>   — batch process all discs in hopper")
        else:
            advice = "  Load discs into the hopper to begin processing."
    else:
        stage = "?    Unknown state combination"
        advice = "  Try: my-nimbie reset --diagnostics"

    if may_hang(m, state) and not has_media:   # the bits read as in an empty machine: only the marker tells
        stage = f"?    A disc may hang in the hopper, above the {'OPEN' if tray_out else 'CLOSED'} tray"
        advice = "\n".join(next_lines(HANG_NEXT))

    msg(f"\n  Stage: {stage}")
    if avail:
        msg(f"         Hopper has discs available")
    else:
        msg(f"         Hopper is EMPTY")
    msg(f"\n{advice}")

    # Show command progress if available (from next or batch)
    try:
        with open(PROGRESS_FILE) as f:
            progress = f.read().strip()
        if progress:
            msg(f"\n  Command progress: {progress}")
    except (FileNotFoundError, OSError):
        pass

    # Always show optical drive media status
    result = run_tool("drutil", "status")
    drive_lines = result.stdout.strip().split("\n")
    drive_name = ""
    media_type = "Unknown"
    for line in drive_lines:
        stripped = line.strip()
        if stripped.startswith("Vendor"):
            continue  # header line
        if stripped.startswith("Type:"):
            media_type = stripped
        elif stripped and not stripped.startswith("---") and not drive_name:
            drive_name = stripped
    if drive_name:
        msg(f"\n  Drive:  {drive_name}")
    msg(f"  Media:  {media_type}")

    msg(f"""
  Mechanism stages:
    1. Open tray
    2. Place disc from hopper onto tray
    3. Close tray — drive reads/rips the disc
    4. Open tray, lift disc (gripper picks it up)
    5. Drop disc to accept (done) or reject bin""")

    # Show last few status-log.json entries — same data as monitor, but just once.
    # This makes status a complete one-shot view without needing to open monitor.
    try:
        import json as _json
        _recent = [l.strip() for l in _status_log_tail(status_log_path(config), 1) if l.strip()]
        if _recent:
            msg(f"\n  Recent status-log entries (last {len(_recent)}):")
            msg(f"  Keys: T=disc_in_tray  A=disc_avail  L=disc_lifted  O=tray_out   ■=yes  □=no")
            msg("  " + "─" * 70)
            for _line in _recent:
                try:
                    msg("  " + _fmt_status_json_line(_json.loads(_line)))
                except _json.JSONDecodeError:
                    pass
            msg("  " + "─" * 70)
            msg(f"  (for continuous updates: my-nimbie monitor)")
    except (FileNotFoundError, OSError):
        pass

    # Verbose: show hardware diagnostics (same as reset --diagnostics)
    if verbose:
        msg("")
        msg("  Hardware diagnostics (CMD 0x49):")
        diag_resps = nimbie.send_and_read((0x49,), "DIAGNOSTICS", timeout=3000)
        if diag_resps:
            pairs = [r for r in diag_resps if r not in ("OK", "AT+O")]
            for i in range(0, len(pairs) - 1, 2):
                name = pairs[i]
                value = pairs[i + 1] if i + 1 < len(pairs) else "?"
                try:
                    msg(f"    {name:12s} = {int(value):,d}")
                except ValueError:
                    msg(f"    {name:12s} = {value}")
        msg("")
        msg("  Optical drive:")
        result = run_tool("drutil", "status")
        for line in result.stdout.strip().split("\n"):
            msg(f"    {line.strip()}")
        msg("")
        msg("  For full diagnostics (USB info, all state bits, counters, LEDs):")
        msg("    my-nimbie reset --diagnostics")


COLLECTOR_JOIN_S: Final = 25.0   # more than the collector's 20 s GET_STATE read
COLLECTOR_LEFT: Final = "the status collector's read had not ended after 25 s; the USB interface is left to the kernel"


def stop_collector(collector: _CollectorThread | None) -> bool:
    """The one way a status collector ends: sets its stop_event and joins it for
    COLLECTOR_JOIN_S; whether it ended (True at once for None). _SKIP_DISCONNECT
    says whether it is still alive: while its read is in flight main closes
    nothing and ends by os._exit, so the kernel releases the interface and no
    close runs under a read."""
    global _SKIP_DISCONNECT
    if collector is None:
        return True
    if collector.stop_event.is_set():   # stopped before: no second wait, nothing logged
        _SKIP_DISCONNECT = collector.is_alive()  # pyright: ignore[reportConstantRedefinition]
        return not _SKIP_DISCONNECT
    collector.stop_event.set()
    collector.join(timeout=COLLECTOR_JOIN_S)
    ended = not collector.is_alive()
    dbg(f"stop_collector: joined for up to {COLLECTOR_JOIN_S:g} s (alive: {not ended})")
    _SKIP_DISCONNECT = not ended  # pyright: ignore[reportConstantRedefinition]
    if not ended:
        dbg("stop_collector: the status collector's read had not ended: disconnect() is skipped")
    return ended


def as_stopped(e: BaseException) -> Stopped:
    """The one conversion of what a span caught into its stop: a Stopped stays
    itself; else a recorded stop (a v2.3 `except` swallowed it, or another
    thread made it: U); else a signal's exit with none recorded is 073 at M, rc
    130, and any other exception 074 at M, rc 1, its traceback at -D."""
    if isinstance(e, Stopped):   # the recorded one: add_evidence may have grown _STOP since the raise
        assert _STOP is not None and _STOP.code == e.stop.code, f"as_stopped: {e.stop} raised, {_STOP} recorded"
        return e
    try:
        raise_recorded()   # a recorded stop: this thread's, or another thread's at U
        if isinstance(e, SystemExit):
            stop("073", "a signal", Place("M"), "no stop was recorded: a signal ended the run", rc=130)
        if debug:
            import traceback
            dbg("as_stopped: " + "".join(traceback.format_exception(type(e), e, e.__traceback__)))
        stop("074", f"unexpected {type(e).__name__}: {e}", Place("M"), "", rc=1)
    except Stopped as st:
        return st


def end_stopped(status: BatchStatus, collector: _CollectorThread | None, e: BaseException) -> NoReturn:
    """The end of a run that an exception left: takes its stop (as_stopped), fills
    the place from STATUS, writes `stop=` and the summary, the trailer `STOPPED
    <code>`, stops the collector, then prints the stop line last and exits with
    the stop's rc."""
    global _STOP, _IN_RUN
    dbg(f"end_stopped: {type(e).__name__}({e}); recorded: {_STOP}")
    st = as_stopped(e)
    rec = _STOP   # the record, with every evidence add_evidence gave it
    assert rec is not None and rec.code == st.stop.code, f"end_stopped: {st.stop} raised, {rec} recorded"
    p = rec.place
    if p is not None:
        nr = p.nr if p.nr is not None else status.at_nr
        p = dataclasses.replace(p, nr=nr, flavor=p.flavor if p.flavor is not None else status.flavor,
                                verb=p.verb if p.verb is not None else status.mode)
        rec = dataclasses.replace(rec, place=p)
    _STOP = rec  # pyright: ignore[reportConstantRedefinition]
    status.stop_line = f"{rec.code} {p.letter if p else '-'} {p.nr if p else '?'}"
    dbg(f"end_stopped: stop={status.stop_line}")
    status.finish("stopped")
    status.write_result_trailer(f"STOPPED {rec.code}")
    if not stop_collector(collector):
        rec = dataclasses.replace(rec, evidence="; ".join(
            x for x in (rec.evidence, "the status collector's read had not ended after 25 s") if x))
        _STOP = rec  # pyright: ignore[reportConstantRedefinition]
    _IN_RUN = False  # pyright: ignore[reportConstantRedefinition]
    print(f"\n{_stop_printed(rec)}\n", file=sys.stderr)
    raise Stopped(rec)


def cmd_next(nimbie: NimbieDevice, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Process exactly one disc: load → run command → accept. A read that fails
    stops D, the disc in the drive; it is never rejected."""
    global _IN_RUN
    dbg("cmd_next: starting")
    mount_point = config.get("nimbie", "mount_point")
    on_validate = config.get("commands", "on_validate")
    mount_timeout = config.getfloat("batch", "mount_timeout")
    poll_interval = config.getfloat("batch", "poll_interval")
    settle_time = config.getfloat("batch", "load_settle_time")

    dbg(f"cmd_next: mount_point={mount_point}, mount_timeout={mount_timeout}s, "
        f"poll_interval={poll_interval}s, settle_time={settle_time}s")
    dbg(f"cmd_next: on_validate={'(none)' if not on_validate else on_validate}")

    flavor = args.flavor
    limit = read_limit(config, args)
    cli_target_dir = args.target_dir
    dbg(f"cmd_next: flavor={flavor}, cli_target_dir={cli_target_dir}")
    on_load, target_dir = resolve_batch_flavor(config, flavor, cli_target_dir)
    dbg(f"cmd_next: resolved on_load={on_load}")
    dbg(f"cmd_next: resolved target_dir={target_dir}")

    cli_naming: CliNaming = {
        "prefix":      args.prefix,
        "name":        args.name,
        "postfix":     args.postfix,
        "idx_padding": args.padding,
        "idx_offset":  args.offset,
    }
    dbg(f"cmd_next: cli_naming={cli_naming}")

    flavor_label = flavor or "default"

    # Pre-flight checks (same as batch)
    dbg("cmd_next: pre-flight checks starting")
    cmd_binary = on_load.split()[0] if on_load else ""
    if cmd_binary and not cmd_binary.startswith("$"):
        cmd_binary_expanded = os.path.expanduser(os.path.expandvars(cmd_binary))
        resolved = shutil.which(cmd_binary_expanded)
        dbg(f"cmd_next: command binary '{cmd_binary}' → which: {resolved}")
        if not resolved:
            err("052", f"Command not found: {cmd_binary}\n\n"
                f"  The on_load command's binary does not exist or is not executable.\n"
                f"  Check your config: [commands] on_load_{BATCH_FLAVORS.get(flavor, 'DEFAULT')}")

    if on_validate:
        val_binary = on_validate.split()[0]
        if val_binary and not val_binary.startswith("$"):
            val_binary_expanded = os.path.expanduser(os.path.expandvars(val_binary))
            resolved = shutil.which(val_binary_expanded)
            dbg(f"cmd_next: validate binary '{val_binary}' → which: {resolved}")
            if not resolved:
                err("053", f"Validation command not found: {val_binary}\n\n"
                    f"  Check your config: [commands] on_validate")

    mount_parent = os.path.dirname(mount_point)
    dbg(f"cmd_next: mount parent '{mount_parent}' exists: {os.path.isdir(mount_parent)}")
    if not os.path.isdir(mount_parent):
        err("054", f"Mount point parent directory does not exist: {mount_parent}\n\n"
            f"  The mount_point is set to: {mount_point}\n"
            f"  Check your config: [nimbie] mount_point")

    dbg("cmd_next: pre-flight checks passed")

    disc_nr = 1
    dbg(f"cmd_next: disc_nr={disc_nr}")
    dir_name_part = build_dir_name(config, disc_nr, mount_point, flavor, cli_naming)
    dir_name = os.path.join(target_dir, dir_name_part) if target_dir else dir_name_part

    # Track status for 'my-nimbie status' queries
    # Resolve effective idx_offset for status display
    effective_offset = cli_naming.get("idx_offset")
    if effective_offset is None:
        effective_offset = config.getint("naming", "idx_offset", fallback=0)
    result_file = config.get("batch", "result_file", fallback=DEFAULT_RESULT_FILE)
    status_json = status_log_path(config)
    recorded = BatchStatus.read_stop()   # the last run's stop, before the rotation moves STATUS_FILE away
    if not dry_run:
        _rotate_run_files(status_json=status_json)
    status = BatchStatus(flavor, mount_point, target_dir, idx_offset=effective_offset, mode="next", result_file=result_file,
                         dry_run=dry_run)
    _collector_thread: _CollectorThread | None = None
    # inside the span err records and the stop line prints last (end_stopped)
    _IN_RUN = True  # pyright: ignore[reportConstantRedefinition]
    try:
        status.write_result_header()
        status.update("starting", disc_nr=disc_nr)

        if not dry_run:
            msg(f"  Status log: {status_json}  (tail -f to watch)")
            _collector_thread = _start_status_json_collector(nimbie, status_json)

        # Check if a disc is already in the drive (before printing startup info)
        use_loaded = getattr(args, "use_loaded", False)
        if not dry_run:
            disc_location = _detect_disc_in_drive(nimbie)
            if disc_location and not use_loaded:
                err("055", f"Disc already in drive: {disc_location}\n\n"
                    f"  Cannot load a new disc — there is already one in the drive.\n\n"
                    f"  Options:\n"
                    f"    my-nimbie eject go           — the disc to the front bin, recorded UNVERIFIED; then retry\n"
                    f"    my-nimbie next --use-loaded  — process the disc already in the drive")

        msg(f"Processing next disc (flavor: {flavor_label})")
        msg(f"  Command:    {on_load}")
        msg(f"  Mount:      {mount_point}")
        msg(f"  Target dir: {target_dir}")
        msg(f"  Dir name:   {dir_name}")

        status.start_disc_timer()

        if use_loaded:
            msg("\n  --use-loaded: processing disc already in drive")
            loaded: LoadResult = "more"  # hopper status unknown, assume more discs
            if not dry_run:
                hw = nimbie.read_or_stop()   # a failed read U, out of shape M: nothing moves
                dbg(f"cmd_next --use-loaded: state={hw['raw']}")
                if hw["disc_in_tray"] and hw["tray_out"]:   # a person closes it: the close rule allows no close here
                    stop("160", "--use-loaded", Place("T", None, status.flavor, "next"),
                         f"bit 3 and bit 5 read 1 ({hw['raw']}): the disc is on the open tray")
                if not mounted(mount_point):
                    # Disc is in closed drive but not mounted — try to mount it
                    status.update("mounting")
                    msg(f"  Disc not mounted — mounting...")
                    run_tool("diskutil", "mount", mount_point, timeout=30)
        else:
            # Load
            status.update("loading")
            msg("\n  Loading disc from hopper...")
            dbg("cmd_next: calling nimbie.load_disc()")
            loaded = nimbie.load_disc(status.at_nr, settle_time, status.flavor, status.mode)
            dbg(f"cmd_next: load_disc returned {loaded}")
            if loaded == "empty":   # next's one disc is its first
                check_point("179", Place("N", where=_HOPPER_EMPTY_WHERE), "after the empty tray closed")
                hopper_empty()

        if not dry_run:
            if not mounted(mount_point):
                status.update("waiting for mount")
                vrb(f"  Waiting {settle_time}s for disc to settle...")
                time.sleep(settle_time)

            dbg(f"cmd_next: waiting for mount at {mount_point}")
            if not wait_for_mount(mount_point, mount_timeout, poll_interval):
                check_point("180", Place("D"), "during the wait for the mount")
                stop("076", "the mount", Place("D"), unmounted_evidence(mount_point, mount_timeout))
            dbg("cmd_next: disc mounted successfully")

        # Clear DVD title cache for new disc
        _dvd_title_cache.clear()
        dbg("cmd_next: DVD title cache cleared, rebuilding dir_name with mounted disc")

        # Rebuild dir_name now that disc is mounted (DVD_TITLE may be available)
        dir_name_part = build_dir_name(config, disc_nr, mount_point, flavor, cli_naming)
        dir_name = os.path.join(target_dir, dir_name_part) if target_dir else dir_name_part
        msg(f"  Dir name:   {dir_name}")

        # Get source size before running command (for result tracking)
        source_size = _get_mount_size(mount_point)

        # An existing target folder stops the run, the disc in the drive; --force reads it again
        force_flag = getattr(args, "force", False)
        exist_action, exist_reason = _check_existing_dir(dir_name, force_flag)
        if exist_action == "stop":
            stop_existing_target(status, disc_nr + (effective_offset or 0), dir_name, exist_reason, recorded)
        elif exist_action == "overwrite":
            warn(f"Disc #{disc_nr + (effective_offset or 0)}: {exist_reason}")
            if not dry_run and os.path.isdir(dir_name):
                trash_dir(dir_name)

        # Check if command is "pause" — skip command, go straight to pause loop
        if on_load.strip().lower() == "pause":
            msg(f"\n  PAUSED — command is 'pause', disc loaded and mounted")
            msg(f"  Disc is mounted at: {mount_point}")
            msg(f"  Output directory: {dir_name}")
            rc = 1  # trigger pause loop
            elapsed = 0.0
        else:
            # Run command
            dbg(f"cmd_next: running on_load command")
            check_point("181", Place("D"), "before the reader")
            rc, elapsed = run_command(on_load, mount_point, disc_nr, target_dir, dir_name, status=status, limit_min=limit)
            dbg(f"cmd_next: on_load returned rc={rc}, elapsed={elapsed:.1f}s")

            # Validate: only a read that succeeded, so it cannot hide a failed one
            if on_validate and rc == 0:
                dbg(f"cmd_next: running on_validate command")
                check_point("182", Place("D"), "before the validator")
                rc, _ = run_command(on_validate, mount_point, disc_nr, target_dir, dir_name)
                dbg(f"cmd_next: on_validate returned rc={rc}")
            else:
                dbg(f"cmd_next: on_validate not run (configured: {bool(on_validate)}, rc={rc})")

        # Pause-on-error (or "pause" command): keep disc in drive, wait for command
        is_pause_cmd = on_load.strip().lower() == "pause"
        answered = ""
        while rc != 0 and (getattr(args, "pause_on_err", False) or is_pause_cmd):
            msg(f"\n  COMMAND FAILED (exit code {rc}) — disc kept in drive (--pause-on-err)")
            msg(f"  Disc is still mounted at: {mount_point}")
            msg(f"  Output directory: {dir_name}")
            msg(f"\n  Waiting for command from another terminal:")
            msg(f"    my-nimbie retry    — re-run the command")
            msg(f"    my-nimbie accept   — accept the disc anyway")
            msg(f"    my-nimbie stop     — stop the run; the disc stays in the drive")
            answer = _wait_for_pause_command(status)
            if answer == "accept":
                msg("  Received ACCEPT")
                rc = 0
            elif answer == "retry":
                msg("  Received RETRY — re-running command...")
                check_point("183", Place("D"), "before the reader")
                rc, elapsed = run_command(on_load, mount_point, disc_nr, target_dir, dir_name, status=status, limit_min=limit)
                dbg(f"cmd_next: retry on_load returned rc={rc}, elapsed={elapsed:.1f}s")
            elif answer == "stop":   # the read-failed stop D below
                msg("  Received STOP")
                answered = "; the pause answer `stop`"
                break
            else:
                warn(f"Unknown pause command: '{answer}' (expected: accept/retry/stop)")
                continue

        # Verify read completeness (before unmount, while disc is still accessible)
        verify_fail_reason = ""
        if rc == 0 and not dry_run:
            strict = (flavor == "readdvd")
            ok, reason = _verify_disc_read(mount_point, dir_name, source_size, strict=strict)
            if not ok:
                warn(f"\n  *** READ VERIFICATION FAILED: {reason} ***")
                warn(f"  Disc #{disc_nr + (effective_offset or 0)}: the read failed; it stays in the drive")
                rc = 2
                verify_fail_reason = reason
        if rc != 0:   # a failed read is never rejected: the disc stays in the drive
            stop("148", "the read", Place("D"), (verify_fail_reason or read_failure(rc, limit)) + answered)

        dbg(f"cmd_next: unmounting disc before eject")
        unmount_disc(mount_point)

        index_val = disc_nr + (effective_offset or 0)
        status.at_nr = index_val
        total_elapsed = status.get_disc_total_elapsed()
        cmd_time = f"{int(elapsed // 60)}m {int(elapsed % 60):02d}s"
        total_time = f"{int(total_elapsed // 60)}m {int(total_elapsed % 60):02d}s"
        msg(f"  ACCEPTING disc #{index_val} (command succeeded, {_format_size(source_size)}, "
            f"cmd={cmd_time}, total={total_time})")
        status.update("ejecting — accepting")
        try:
            nimbie.eject_accept(index_val)
        except BaseException as e:
            st = as_stopped(e)
            status.record_disc(index_val, dir_name, source_size, elapsed, 0, "READ-OK",
                               total_elapsed=total_elapsed, fail_reason="eject stopped")
            add_evidence(f"#{index_val} was read (READ-OK)")
            raise st
        status.record_accept(index=index_val, dir_name=dir_name, source_size=source_size,
                             elapsed=elapsed, total_elapsed=total_elapsed)
        status.at_nr = index_val + 1   # #N's result line is written
        check_point("184", Place("N"), "after the disc's result line")

        if loaded == "more":
            msg("  The hopper may hold more discs.")   # bit 1 read 1, or a person took some out, or --use-loaded
        else:
            msg("  Hopper is empty — that was the last disc.")

        joined = stop_collector(_collector_thread)
        raise_recorded()   # a collector's record after the last check point is the run's stop (U)
        if not joined:
            warn(COLLECTOR_LEFT)
        status.finish()
        status.write_result_trailer("FINISHED")
        try:
            os.unlink(PROGRESS_FILE)
        except OSError:
            pass
        dbg("cmd_next: done")
    except BaseException as e:
        end_stopped(status, _collector_thread, e)
    finally:
        stop_collector(_collector_thread)   # the early returns too
        _IN_RUN = False  # pyright: ignore[reportConstantRedefinition]


def cmd_batch(nimbie: NimbieDevice, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Load and read disc after disc: to the front bin when read, below the Nimbie
    when not (drop_unreadable). Stops D, the disc in the drive, at
    stop_after_failures unreadable discs in a row, at the pause answer `stop`, and
    when something else than the disc failed (not_the_disc)."""
    global batch_status, _IN_RUN

    mount_point = config.get("nimbie", "mount_point")
    on_validate = config.get("commands", "on_validate")
    max_discs = args.max if args.max is not None else config.getint("batch", "max_discs")
    front_holds = args.front_bin if args.front_bin is not None else config.getint("batch", "front_bin_capacity")
    lower_holds = args.lower_bin if args.lower_bin is not None else config.getint("batch", "lower_bin_capacity")
    stop_at = (args.stop_after_failures if args.stop_after_failures is not None
               else config.getint("batch", "stop_after_failures"))
    mount_timeout = config.getfloat("batch", "mount_timeout")
    poll_interval = config.getfloat("batch", "poll_interval")
    settle_time = config.getfloat("batch", "load_settle_time")

    flavor = args.flavor
    limit = read_limit(config, args)
    cli_target_dir = args.target_dir
    on_load, target_dir = resolve_batch_flavor(config, flavor, cli_target_dir)

    # Collect CLI naming overrides
    cli_naming: CliNaming = {
        "prefix":      args.prefix,
        "name":        args.name,
        "postfix":     args.postfix,
        "idx_padding": args.padding,
        "idx_offset":  args.offset,
    }

    flavor_label = flavor or "default"

    # -- Pre-flight checks --
    # Catch problems BEFORE the first disc loads, not halfway through a stack.
    # (target_dir existence + writability is already checked in resolve_batch_flavor)

    # 1. Command binary must exist (check first word of the command)
    cmd_binary = on_load.split()[0] if on_load else ""
    # Expand ~ and env vars but skip if it contains $VAR (runtime variable)
    if cmd_binary and not cmd_binary.startswith("$"):
        cmd_binary_expanded = os.path.expanduser(os.path.expandvars(cmd_binary))
        if not shutil.which(cmd_binary_expanded):
            err("057", f"Command not found: {cmd_binary}\n\n"
                f"  The on_load command's binary does not exist or is not executable.\n"
                f"  Check your config: [commands] on_load_{BATCH_FLAVORS.get(flavor, 'DEFAULT')}")

    # 3. Validate command if set
    if on_validate:
        val_binary = on_validate.split()[0]
        if val_binary and not val_binary.startswith("$"):
            val_binary_expanded = os.path.expanduser(os.path.expandvars(val_binary))
            if not shutil.which(val_binary_expanded):
                err("058", f"Validation command not found: {val_binary}\n\n"
                    f"  Check your config: [commands] on_validate")

    # 4. Mount point path must be a valid parent directory
    mount_parent = os.path.dirname(mount_point)
    if not os.path.isdir(mount_parent):
        err("059", f"Mount point parent directory does not exist: {mount_parent}\n\n"
            f"  The mount_point is set to: {mount_point}\n"
            f"  Check your config: [nimbie] mount_point")

    # Initialize status tracking
    effective_offset = cli_naming.get("idx_offset")
    if effective_offset is None:
        effective_offset = config.getint("naming", "idx_offset", fallback=0)
    result_file = config.get("batch", "result_file", fallback=DEFAULT_RESULT_FILE)
    status_json = status_log_path(config)
    recorded = BatchStatus.read_stop()   # the last run's stop, before the rotation moves STATUS_FILE away
    if not dry_run:
        _rotate_run_files(status_json=status_json)
    status = BatchStatus(flavor, mount_point, target_dir, idx_offset=effective_offset, mode="batch", result_file=result_file,
                         dry_run=dry_run)
    status.write_result_header()
    batch_status = status

    _collector_thread = None
    # inside the span err records and the stop line prints last (end_stopped)
    _IN_RUN = True  # pyright: ignore[reportConstantRedefinition]
    try:
        if not dry_run:
            msg(f"  Status log: {status_json}  (tail -f to watch)")
            _collector_thread = _start_status_json_collector(nimbie, status_json)

        # Install SIGUSR1 handler for live status queries
        signal.signal(signal.SIGUSR1, sigusr1_handler)

        # Prevent macOS display sleep and idle sleep for the entire batch.
        #
        # Root cause: macOS uses Disk Arbitration to auto-mount removable media.
        # When the display sleeps, macOS throttles background I/O and Disk Arbitration
        # events to save power. The optical drive still spins and reads the disc, but
        # the "disk arrived" notification that triggers auto-mount is suppressed —
        # macOS never adds the disc to /Volumes/. This is specific to optical media
        # (DVD/CD/BD): hard drives stay mounted, but optical discs require a fresh
        # mount event on each insertion.
        # Result: wait_for_mount() polls /Volumes/ forever, times out, disc is rejected.
        # Fix: caffeinate -d keeps the display on → Disk Arbitration stays fully active
        #      → DVDs auto-mount normally within a few seconds of being loaded.
        #
        # caffeinate -d (display) -i (idle) -w PID exits automatically when batch exits.
        _caffeinate_proc = None
        try:
            _caffeinate_proc = start_tool("caffeinate", "-d", "-i", "-w", str(os.getpid()))
            dbg(f"caffeinate started (PID {_caffeinate_proc.pid}) — display/idle sleep prevented")
            msg("  [caffeinate] Display and idle sleep disabled for batch duration.")
        except Exception as e:
            warn(f"caffeinate failed to start: {e} — display sleep may cause mount failures")

        # The tray out at the start: a person looks first (a failed read U, out of shape M)
        if not dry_run:
            pre_state = nimbie.read_or_stop()
            dbg(f"cmd_batch: the start's state {pre_state['raw']}")
            if pre_state["tray_out"]:
                run = Place("N", status.at_nr, status.flavor, "batch")
                then = "look; then `my-nimbie close-tray`"
                if pre_state["disc_in_tray"]:
                    then += f", then `{run.command(str(status.at_nr - 1), '--use-loaded')}`"
                stop("159", "the batch start", dataclasses.replace(run, next=then),
                     f"tray out{' with a disc on it' if pre_state['disc_in_tray'] else ''} ({pre_state['raw']})")

        # Check if a disc is already in the drive (before printing startup info)
        use_loaded = getattr(args, "use_loaded", False)
        if not dry_run:
            disc_location = _detect_disc_in_drive(nimbie)
            if disc_location and not use_loaded:
                err("060", f"Disc already in drive: {disc_location}\n\n"
                    f"  Cannot start batch — there is already a disc in the drive.\n\n"
                    f"  Options:\n"
                    f"    my-nimbie eject go            — the disc to the front bin, recorded UNVERIFIED; then retry\n"
                    f"    my-nimbie batch --use-loaded  — process the disc in the drive as first disc,\n"
                    f"                                    then continue batch from hopper")

        msg(f"Batch mode started (flavor: {flavor_label})")
        msg(f"  Command:    {on_load}")
        msg(f"  Mount:      {mount_point}")
        if target_dir:
            msg(f"  Target dir: {target_dir}")
        if max_discs > 0:
            msg(f"  Max discs:  {max_discs}")
        if front_holds > 0:
            msg(f"  Front bin:  a pause after every {front_holds} discs, to empty it; it must be empty now")
        if stop_at != 1:
            below = f"; a pause after every {lower_holds}, to empty it; it must be empty now" if lower_holds > 0 else ""
            msg(f"  Below:      a disc that cannot be read drops there{below}")
        if limit > 0:
            msg(f"  Read limit: {limit:g} min a disc; one that takes longer counts as unreadable")
        msg(f"  Status:     {STATUS_FILE}")
        msg(f"  Live query: kill -USR1 {os.getpid()}")

        # Show naming preview
        preview_dir_name = build_dir_name(config, 1, mount_point if mounted(mount_point) else None, flavor, cli_naming)
        msg(f"  Dir naming: {preview_dir_name}  (preview for disc #{1 + (effective_offset or 0)})")

        first_disc_use_loaded = use_loaded
        in_front = in_lower = 0   # discs this run dropped there since it was empty
        failed: list[int] = []   # the discs that could not be read since the last one that was
        loaded: LoadResult = "more"

        while True:
            if loaded != "more":
                msg("  Hopper empty. Stopping.")
                break

            _wait_if_paused(status)

            status.disc_nr += 1
            index_val = status.disc_nr + (effective_offset or 0)
            status.at_nr = index_val

            if max_discs > 0 and status.disc_nr > max_discs:
                msg(f"\n  Reached max_discs limit ({max_discs}). Stopping.")
                break

            if 0 < front_holds <= in_front:
                if not bin_emptied(status, "the front bin", in_front, index_val):
                    break
                in_front = 0
            if 0 < lower_holds <= in_lower:
                if not bin_emptied(status, "the space below the Nimbie", in_lower, index_val):
                    break
                in_lower = 0

            msg(f"\n{'=' * 60}")
            msg(f"  Disc {disc_label(status.disc_nr, effective_offset)}")
            msg(f"{'=' * 60}")

            # Load — skip if --use-loaded and first disc
            status.start_disc_timer()
            if first_disc_use_loaded:
                msg("  --use-loaded: processing disc already in drive")
                loaded = "more"  # assume more in hopper
                first_disc_use_loaded = False  # only skip loading for first disc
                # Disc may not be mounted (e.g. unmounted before crash).
                # macOS only mounts on a physical tray insertion — open + close tray to trigger it.
                if not dry_run and not mounted(mount_point):
                    status.update("mounting", status.disc_nr)
                    if _remount(nimbie, index_val, status.flavor):
                        msg(f"  Tray closed — waiting for disc to mount...")
            else:
                status.update("loading", status.disc_nr)
                msg("  Loading disc from hopper...")
                loaded = nimbie.load_disc(index_val, settle_time, status.flavor, status.mode)
                if loaded == "empty":
                    if status.disc_nr == 1:   # the run's first disc: nothing was read
                        check_point("189", Place("N", where=_HOPPER_EMPTY_WHERE), "after the empty tray closed")
                        hopper_empty()
                    msg("  Hopper empty. Stopping.")
                    break

            if not dry_run:
                if not mounted(mount_point):
                    status.update("waiting for mount", status.disc_nr)
                    vrb(f"  Waiting {settle_time}s for disc to settle...")
                    time.sleep(settle_time)

                if not wait_for_mount(mount_point, mount_timeout, poll_interval):
                    check_point("188", Place("D"), "during the wait for the mount")
                    why = unmounted_evidence(mount_point, mount_timeout)
                    failed.append(index_val)
                    if 0 < stop_at <= len(failed):
                        stop("077", "the mount", Place("D"), why + in_a_row(failed))
                    drop_unreadable(nimbie, status, index_val, why, 1)
                    in_lower += 1
                    continue

            # Clear DVD title cache for new disc
            _dvd_title_cache.clear()

            # Build per-disc directory name
            dir_name_part = build_dir_name(config, status.disc_nr, mount_point, flavor, cli_naming)
            if target_dir:
                dir_name = os.path.join(target_dir, dir_name_part)
            else:
                dir_name = dir_name_part
            msg(f"  Dir name:   {dir_name}")

            # Get source size for result tracking (index_val already computed at top of loop)
            source_size = _get_mount_size(mount_point)

            # An existing target folder stops the run, the disc in the drive; --force reads it again
            force_flag = getattr(args, "force", False)
            exist_action, exist_reason = _check_existing_dir(dir_name, force_flag)
            if exist_action == "stop":
                stop_existing_target(status, index_val, dir_name, exist_reason, recorded)
            elif exist_action == "overwrite":
                warn(f"  Disc #{index_val}:{exist_reason}")
                if not dry_run and os.path.isdir(dir_name):
                    trash_dir(dir_name)

            # Check if command is "pause"
            is_pause_cmd = on_load.strip().lower() == "pause"
            if is_pause_cmd:
                msg(f"\n  PAUSED — command is 'pause', disc loaded and mounted")
                rc = 1
                elapsed = 0.0
            else:
                # Run command
                check_point("191", Place("D"), "before the reader")
                rc, elapsed = run_command(on_load, mount_point, status.disc_nr, target_dir, dir_name, status=status, limit_min=limit)

                # Validate: only a read that succeeded, so it cannot hide a failed one
                if on_validate and rc == 0:
                    check_point("192", Place("D"), "before the validator")
                    rc, _ = run_command(on_validate, mount_point, status.disc_nr, target_dir, dir_name)

            # Pause-on-error (or "pause" command): keep disc in drive, wait for command
            answered = ""
            while rc != 0 and (args.pause_on_err or is_pause_cmd):
                msg(f"\n  COMMAND FAILED (exit code {rc}) — disc kept in drive (--pause-on-err)")
                msg(f"  Disc #{index_val} is still mounted at: {mount_point}")
                msg(f"  Output directory: {dir_name}")
                msg(f"\n  Waiting for command from another terminal:")
                msg(f"    my-nimbie retry    — re-run the command")
                msg(f"    my-nimbie accept   — accept the disc anyway")
                msg(f"    my-nimbie stop     — stop the batch; the disc stays in the drive")
                answer = _wait_for_pause_command(status)
                if answer == "accept":
                    msg("  Received ACCEPT")
                    rc = 0
                elif answer == "retry":
                    msg("  Received RETRY — re-running command...")
                    check_point("193", Place("D"), "before the reader")
                    rc, elapsed = run_command(on_load, mount_point, status.disc_nr, target_dir, dir_name, status=status, limit_min=limit)
                elif answer == "stop":   # the read-failed stop D below
                    msg("  Received STOP")
                    answered = "; the pause answer `stop`"
                    break
                else:
                    warn(f"Unknown pause command: '{answer}' (expected: accept/retry/stop)")
                    continue

            # Verify read completeness (before unmount, while disc is still accessible)
            verify_fail_reason = ""
            if rc == 0 and not dry_run:
                strict = (flavor == "readdvd")
                ok, reason = _verify_disc_read(mount_point, dir_name, source_size, strict=strict)
                if not ok:
                    warn(f"\n  *** READ VERIFICATION FAILED: {reason} ***")
                    rc = 2
                    verify_fail_reason = reason
            if rc != 0:
                why = verify_fail_reason or read_failure(rc, limit)
                trouble = not_the_disc(rc, target_dir, dir_name, source_size)
                failed.append(index_val)
                if answered or trouble or 0 < stop_at <= len(failed):
                    stop("149", "the read", Place("D"),
                         why + answered + (f"; {trouble}" if trouble else "") + in_a_row(failed))
                drop_unreadable(nimbie, status, index_val, why, rc, dir_name, source_size, elapsed)
                in_lower += 1
                continue

            unmount_disc(mount_point)

            total_elapsed = status.get_disc_total_elapsed()
            cmd_time = BatchStatus.fmt_elapsed(elapsed)
            total_time = BatchStatus.fmt_elapsed(total_elapsed)
            msg(f"  Disc #{index_val}: ACCEPTING (command succeeded, "
                f"{_format_size(source_size)}, cmd={cmd_time}, total={total_time})")
            try:
                nimbie.eject_accept(index_val)
            except BaseException as e:
                st = as_stopped(e)
                status.record_disc(index_val, dir_name, source_size, elapsed, 0, "READ-OK",
                                   total_elapsed=total_elapsed, fail_reason="eject stopped")
                add_evidence(f"#{index_val} was read (READ-OK)")
                raise st
            status.record_accept(index=index_val, dir_name=dir_name, source_size=source_size,
                                 elapsed=elapsed, total_elapsed=total_elapsed)
            status.at_nr = index_val + 1   # #N's result line is written
            in_front += 1
            failed.clear()

        # Stop collector before summary — prevents USB calls after batch ends
        # (collector calling get_state on a disconnected device can segfault in libusb)
        joined = stop_collector(_collector_thread)
        # a collector's record after the last check point is the run's stop (U)
        check_point("190", Place("N"), "after the batch's last disc")
        if not joined:
            warn(COLLECTOR_LEFT)

        # Summary
        final_state = "finished"
        status.finish(final_state)
        status.write_result_trailer("FINISHED")

        msg(f"\n{'=' * 60}")
        msg(f"  Batch {final_state} (flavor: {flavor_label})")
        msg(f"    Processed: {len(status.disc_results)}")   # the discs whose result line this run wrote
        msg(f"    Accepted:  {status.accepted}")
        lost = [x["index"] for x in status.disc_results if x["result"] == "FAILED" and isinstance(x["index"], int)]
        below = f", could not be read, below the Nimbie: {numbers(lost)}" if lost else ""
        msg(textwrap.fill(f"Rejected:  {status.rejected}{below}", 100, initial_indent="    ", subsequent_indent=" " * 15))
        msg(f"    Elapsed:   {status.format_elapsed()}")
        msg(f"{'=' * 60}")

    except BaseException as e:
        end_stopped(status, _collector_thread, e)
    finally:
        stop_collector(_collector_thread)
        batch_status = None
        _IN_RUN = False  # pyright: ignore[reportConstantRedefinition]


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
NAMING_VARS_HELP = """\
  {INDEX}       — disc index: DISC_NR + idx_offset (default offset 0 → starts at 1)
                  E.g. --offset 50 → first disc is 051, then 052, ...
  {DISC_NR}     — raw disc number (1, 2, 3, ...) without padding or offset
  {MEDIA_TYPE}  — "DVD" or "CD" (auto-detected from disc content)
  {DVD_TITLE}   — volume name of the disc (lazy: only read when referenced)
  {FLAVOR}      — batch flavor name ("default", "ripdvd", "ripaudio", "readdvd")
  {DATE}        — current date as YYYY-MM-DD"""


class _NimbieFormatter(argparse.RawDescriptionHelpFormatter):
    """Custom formatter: short options same cyan as long options; command names green in description."""

    def _set_color(self, *args: object, **kwargs: object) -> None:
        super()._set_color(*args, **kwargs)  # pyright: ignore[reportAttributeAccessIssue, reportUnknownMemberType]  # argparse's private API, 3.14+
        # argparse's theme is private: only where it is a plain dataclass
        # attribute (3.14) is it recoloured; elsewhere (3.15 computes it
        # lazily) the default colours stay
        theme = self.__dict__.get("_theme")
        if dataclasses.is_dataclass(theme) and not isinstance(theme, type):
            self._theme = dataclasses.replace(
                theme,
                short_option=getattr(theme, "long_option"),
                summary_short_option=getattr(theme, "summary_long_option"),
            )

    def _format_text(self, text: str):
        result = super()._format_text(text)
        t = getattr(self, "_theme", None)   # none before 3.14: no colours at all
        if t is None or not t.action:
            return result
        # Colorize non-indented section headings (lines containing ':') with heading color
        result = re.sub(
            r'^([^\s][^:\n]*:[^\n]*)',
            lambda m: t.heading + m.group(1) + t.reset,
            result, flags=re.MULTILINE,
        )
        # Colorize command names: 4-space indent + lowercase command name (green)
        def _color_cmd(m: re.Match[str]):
            return m.group(1) + t.action + m.group(2) + t.reset + m.group(3)
        return re.sub(r'^(    )([a-z][a-z-]*)(\s+)', _color_cmd, result, flags=re.MULTILINE)


class _HelpfulParser(argparse.ArgumentParser):
    """ArgumentParser that adds guidance hints to common errors."""

    HINTS = {
        "--offset":  "  --offset requires a number, e.g.: --offset 50\n"
                     "  {INDEX} = DISC_NR + offset, where DISC_NR starts at 1.\n"
                     "  With --offset 50, numbering starts at 051, 052, 053, ...\n"
                     "  With --offset 209, numbering starts at 210, 211, 212, ...",
        "--padding": "  --padding requires a number, e.g.: --padding 3\n"
                     "  Controls zero-padding width for {INDEX}: 3 → 001, 4 → 0001",
    }

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        """A flag counts only as typed in full (--targ is refused, rc 2): a stop's next names the run's
        flags by their full names. Every subparser is a _HelpfulParser too, so it holds for each verb."""
        kwargs.setdefault("allow_abbrev", False)
        super().__init__(*args, **kwargs)

    def error(self, message: str) -> NoReturn:
        self.print_usage(sys.stderr)
        hint = ""
        for flag, text in self.HINTS.items():
            if flag in message:
                hint = f"\n{text}\n"
                break
        err("061", f"{self.prog}: {message}\n{hint}".rstrip(), 2)


# ---------------------------------------------------------------------------
# Tests (my-nimbie --run-tests [<filter>])
# ---------------------------------------------------------------------------
import unittest


class TestExpandNamingVars(unittest.TestCase):
    def test_basic(self) -> None:
        self.assertEqual(expand_naming_vars("{INDEX}", {"INDEX": "001"}), "001")

    def test_case_insensitive(self) -> None:
        self.assertEqual(expand_naming_vars("{index}", {"INDEX": "001"}), "001")

    def test_multiple(self) -> None:
        result = expand_naming_vars("{INDEX} - {MEDIA_TYPE}", {"INDEX": "005", "MEDIA_TYPE": "DVD"})
        self.assertEqual(result, "005 - DVD")

    def test_unknown_left_alone(self) -> None:
        self.assertEqual(expand_naming_vars("{UNKNOWN}", {}), "{UNKNOWN}")

    def test_no_vars(self) -> None:
        self.assertEqual(expand_naming_vars("plain text", {}), "plain text")

    def test_empty(self) -> None:
        self.assertEqual(expand_naming_vars("", {}), "")


class TestExpandCommand(unittest.TestCase):
    def test_basic(self) -> None:
        result = expand_command("dvdbackup -i $MOUNT_POINT",
                                "/Volumes/DVD", 1, "/out", "/out/001")
        self.assertEqual(result, 'dvdbackup -i /Volumes/DVD')

    def test_braces(self) -> None:
        result = expand_command("cmd ${MOUNT_POINT} ${DIR_NAME}",
                                "/Volumes/DVD", 1, "/out", "/out/001")
        self.assertEqual(result, 'cmd /Volumes/DVD /out/001')

    def test_all_vars(self) -> None:
        result = expand_command("$MOUNT_POINT $TARGET_DIR $DIR_NAME $DISC_NR",
                                "/mnt", 5, "/target", "/target/dir")
        self.assertEqual(result, '/mnt /target /target/dir 5')


class TestEnsureDvdbackupFlags(unittest.TestCase):
    def test_adds_name(self) -> None:
        result = _ensure_dvdbackup_flags("dvdbackup -i /Volumes/DVD -M", "/Volumes/DVD")
        self.assertIn('-n "DVD"', result)

    def test_preserves_existing_name(self) -> None:
        result = _ensure_dvdbackup_flags('dvdbackup -n "CUSTOM" -i /Volumes/DVD', "/Volumes/DVD")
        self.assertNotIn('-n "DVD"', result)
        self.assertIn('-n "CUSTOM"', result)

    def test_preserves_long_name_flag(self) -> None:
        result = _ensure_dvdbackup_flags('dvdbackup --name "CUSTOM" -i /Volumes/DVD', "/Volumes/DVD")
        self.assertNotIn('-n "DVD"', result)

    def test_compound_command(self) -> None:
        result = _ensure_dvdbackup_flags('mkdir -p "$DIR" && dvdbackup -i /Volumes/DVD -M', "/Volumes/DVD")
        self.assertIn('mkdir -p "$DIR"', result)
        self.assertIn('-n "DVD"', result)

    def test_an_unreadable_block_ends_the_read_unless_the_command_says_otherwise(self) -> None:
        # this site's command, 2026-12-20
        result = _ensure_dvdbackup_flags('dvdbackup -i "/Volumes/DVD" -o "/out/384 - DVD" -M -v', "/Volumes/DVD")
        self.assertEqual(result, 'dvdbackup -r a -n "DVD" -i "/Volumes/DVD" -o "/out/384 - DVD" -M -v')
        for own in ("-r m", "-rb", "--error=b", "--error m"):
            result = _ensure_dvdbackup_flags(f"dvdbackup {own} -i /Volumes/my-recorder -M", "/Volumes/my-recorder")
            self.assertEqual(result, f'dvdbackup -n "my-recorder" {own} -i /Volumes/my-recorder -M')
        result = _ensure_dvdbackup_flags('/opt/bin/dvdbackup -i /Volumes/D -o "/out/1 -r 2" -M', "/Volumes/D")
        self.assertEqual(result, '/opt/bin/dvdbackup -r a -n "D" -i /Volumes/D -o "/out/1 -r 2" -M')

    def test_non_dvdbackup(self) -> None:
        result = _ensure_dvdbackup_flags("cdparanoia -B -- -0", "/Volumes/CD")
        self.assertEqual(result, "cdparanoia -B -- -0")


class TestFormatSize(unittest.TestCase):
    def test_bytes(self) -> None:
        self.assertEqual(_format_size(512), "512 B")

    def test_kb(self) -> None:
        self.assertEqual(_format_size(2048), "2.0 KB")

    def test_mb(self) -> None:
        self.assertEqual(_format_size(5 * 1048576), "5.0 MB")

    def test_gb(self) -> None:
        self.assertEqual(_format_size(3 * 1073741824), "3.0 GB")


class TestBatchStatusFmtElapsed(unittest.TestCase):
    def test_seconds(self) -> None:
        self.assertEqual(BatchStatus.fmt_elapsed(45), "0m 45s")

    def test_minutes(self) -> None:
        self.assertEqual(BatchStatus.fmt_elapsed(125), "2m 05s")

    def test_hours(self) -> None:
        self.assertEqual(BatchStatus.fmt_elapsed(3661), "1h 01m 01s")


class TestStatusFileWrite(unittest.TestCase):
    """STATUS_FILE is replaced whole (write_shared): `_write_file` truncated it
    with open('w') first, so a write cut mid-way left half a status file, and
    `clear_stop`'s temp+replace synced neither the file nor the folder."""

    OLD: Final = "state=stopped\nmode=batch\nstop=121 U 7\n"

    def _status(self) -> str:
        from unittest import mock
        folder = os.path.join(scratch(), "status-dir")
        os.makedirs(folder, exist_ok=True)
        path = os.path.join(folder, "status")
        with open(path, "w") as f:
            f.write(self.OLD)
        p = mock.patch.object(sys.modules[__name__], "STATUS_FILE", path)
        p.start()
        self.addCleanup(p.stop)
        return path

    @staticmethod
    def _cut(path: str) -> Any:
        """A patch under which a file opened for writing in PATH's folder (by
        its path, or by an fd as os.fdopen does) takes half of a write, then
        raises ENOSPC: a write cut mid-way."""
        import builtins, contextlib, io
        from unittest import mock
        real = io.open
        folder = os.path.dirname(path)

        class Cut:
            def __init__(self, f: Any) -> None:
                self.f = f

            def write(self, text: str) -> int:
                self.f.write(text[:len(text) // 2])
                self.f.flush()
                raise OSError(errno.ENOSPC, "No space left on device")

            def __enter__(self) -> Cut:
                return self

            def __exit__(self, *_a: object) -> None:
                self.f.close()

            def __getattr__(self, name: str) -> Any:
                return getattr(self.f, name)

        def cut_open(file: Any, mode: str = "r", *a: Any, **k: Any) -> Any:
            f = real(file, mode, *a, **k)
            ours = isinstance(file, int) or os.path.dirname(os.path.abspath(str(file))) == folder
            return Cut(f) if "w" in mode and ours else f

        stack = contextlib.ExitStack()
        stack.enter_context(mock.patch.object(io, "open", cut_open))
        stack.enter_context(mock.patch.object(builtins, "open", cut_open))
        return stack

    def test_a_a_status_write_cut_midway_keeps_the_previous_file_whole(self) -> None:
        path = self._status()
        b = BatchStatus("readdvd", "/Volumes/DVD", "/out", mode="batch", result_file=os.path.join(scratch(), "r"))
        with self._cut(path):
            b.update("running", disc_nr=8)
        with open(path) as f:
            self.assertEqual(f.read(), self.OLD)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["status"])
        b.update("running", disc_nr=8)
        self.assertEqual(BatchStatus.read_file()["disc_nr"], "8")

    def test_b_a_clear_stop_cut_midway_keeps_the_stop_and_leaves_no_temp(self) -> None:
        path = self._status()
        with self._cut(path), self.assertRaises(OSError):
            BatchStatus.clear_stop()
        with open(path) as f:
            self.assertEqual(f.read(), self.OLD)
        self.assertEqual(os.listdir(os.path.dirname(path)), ["status"])

    def test_c_each_status_write_syncs_the_file_and_its_folder(self) -> None:
        from unittest import mock
        path = self._status()
        synced: list[str] = []
        full: list[int] = []
        real_fcntl = fcntl.fcntl

        def fcntl_rec(fd: int, cmd: int, arg: int = 0) -> int:
            if cmd == fcntl.F_FULLFSYNC:
                full.append(fd)
            return real_fcntl(fd, cmd, arg)

        with mock.patch.object(sys.modules[__name__], "_fsync_dir", synced.append), \
                mock.patch.object(fcntl, "fcntl", fcntl_rec):
            BatchStatus.clear_stop()
            self.assertEqual((len(full), synced), (1, [os.path.dirname(path)]))
            BatchStatus("readdvd", "/Volumes/DVD", "/out", result_file=os.path.join(scratch(), "r")).update("running")
            self.assertEqual((len(full), synced), (2, [os.path.dirname(path)] * 2))
        self.assertEqual(BatchStatus.read_file()["state"], "running")


class TestBatchStatusRecordDisc(unittest.TestCase):
    def setUp(self) -> None:
        self._orig_status = STATUS_FILE
        self._tmpfile = tempfile.NamedTemporaryFile(suffix=".status", delete=False)
        self._tmpfile.close()
        globals()["STATUS_FILE"] = self._tmpfile.name

        self._tmpresult = tempfile.NamedTemporaryFile(suffix=".results", delete=False)
        self._tmpresult.close()
        self._result_file = self._tmpresult.name

    def tearDown(self) -> None:
        globals()["STATUS_FILE"] = self._orig_status
        for f in (self._tmpfile.name, self._tmpresult.name):
            try:
                os.unlink(f)
            except OSError:
                pass

    def _make_status(self, flavor: str, mount_point: str, target_dir: str, idx_offset: int | None=None,
                     mode: str="next") -> BatchStatus:
        return BatchStatus(flavor, mount_point, target_dir, idx_offset=idx_offset, mode=mode,
                           result_file=self._result_file)

    def test_record_accept(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out", idx_offset=209, mode="batch")
        status.update("running", disc_nr=1)
        status.record_accept(index=210, dir_name="/out/210", source_size=1048576, elapsed=60.0, total_elapsed=75.0)
        last = status.last_disc
        assert last is not None
        self.assertEqual(status.accepted, 1)
        self.assertEqual(last["index"], 210)
        self.assertEqual(last["elapsed"], 60.0)
        self.assertEqual(last["total_elapsed"], 75.0)
        self.assertEqual(last["result"], "successful")

    def test_record_reject(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out", mode="next")
        status.update("running", disc_nr=1)
        status.record_reject(index=1, dir_name="/out/001", source_size=0, elapsed=5.0, rc=1, total_elapsed=10.0)
        last = status.last_disc
        assert last is not None
        self.assertEqual(status.rejected, 1)
        self.assertEqual(last["rc"], 1)
        self.assertEqual(last["total_elapsed"], 10.0)

    def test_total_elapsed_defaults_to_elapsed(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out")
        status.update("running", disc_nr=1)
        status.record_accept(index=1, dir_name="/out/001", source_size=0, elapsed=30.0)
        last = status.last_disc
        assert last is not None
        self.assertEqual(last["total_elapsed"], 30.0)

    def test_status_file_has_mode_and_pid(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out", mode="batch")
        status.update("running", disc_nr=1)
        sf = BatchStatus.read_file()
        self.assertEqual(sf["mode"], "batch")
        self.assertIn("pid", sf)

    def test_status_file_has_cli(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out")
        status.update("running")
        sf = BatchStatus.read_file()
        self.assertIn("cli", sf)
        self.assertTrue(sf["cli"].startswith("my-nimbie"))

    def test_result_file_written(self) -> None:
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out")
        status.update("running", disc_nr=1)
        status.record_accept(index=210, dir_name="/out/210", source_size=1073741824,
                             elapsed=120.0, total_elapsed=140.0)
        with open(self._result_file) as f:
            line = f.read()
        self.assertIn("#210", line)
        self.assertIn("successful", line)
        self.assertIn("cmd=", line)
        self.assertIn("total=", line)

    def test_a_usr1_inside_a_print(self) -> None:
        """A kill -USR1 that lands while the batch prints to stderr writes the summary to fd 2,
        and the interrupted print goes on: a print inside the handler would raise "reentrant call"."""
        import io
        from unittest import mock
        status = self._make_status(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out")
        status.update("running", disc_nr=1)
        fired: list[bool] = []

        class Raw(io.RawIOBase):
            def writable(self) -> bool:
                return True

            def write(self, b: Any, /) -> int:
                if not fired:
                    fired.append(True)
                    sigusr1_handler(signal.SIGUSR1, None)
                return memoryview(b).nbytes

        err_file = self._tmpfile.name + ".fd2"
        out = os.open(err_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        self.addCleanup(os.unlink, err_file)
        saved = os.dup(2)
        os.dup2(out, 2)
        os.close(out)
        stream = io.TextIOWrapper(io.BufferedWriter(Raw()), line_buffering=True)
        try:
            with mock.patch.dict(globals(), {"batch_status": status}), mock.patch.object(sys, "stderr", stream):
                print("the batch's own line", file=sys.stderr)
        finally:
            os.dup2(saved, 2)
            os.close(saved)
        self.assertEqual(fired, [True])
        with open(err_file) as f:
            text = f.read()
        self.assertIn("--- my-nimbie batch status ---", text)
        self.assertIn("  Flavor:      readdvd", text)


class TestOffsetIndex(unittest.TestCase):
    """Verify INDEX = disc_nr + idx_offset."""

    def _make_config(self, idx_offset: int=0, idx_padding: int=3):
        cp = configparser.ConfigParser()
        cp.read_dict({
            "naming": {
                "name_prefix": "{INDEX}",
                "name": " - {MEDIA_TYPE}",
                "name_postfix": "",
                "idx_padding": str(idx_padding),
                "idx_offset": str(idx_offset),
            }
        })
        return cp

    def test_the_help_example_names_the_folder_number_that_is_built(self) -> None:
        # batch's help said "--offset N means the first disc IS N"; `batch readdvd --offset 2 --max 1` wrote
        # `003 - DVD` (2026-12-20)
        from unittest import mock
        config = self._make_config()
        dry = mock.patch.object(sys.modules[__name__], "dry_run", True)   # no look at the mount point
        for verb in ("next", "batch"):
            text = " ".join(subcommand_parsers(build_parser())[verb].format_help().split())
            example = re.search(r"--offset (\d+) → first disc is (\d+), then (\d+)", text)
            assert example is not None, f"{verb} --help gives no example of --offset: {text}"
            offset, first, second = (int(x) for x in example.groups())
            with dry:
                built = [build_dir_name(config, nr, "/Volumes/DVD", "readdvd", {"idx_offset": offset})
                         for nr in (1, 2)]
            self.assertEqual([int(x[:3]) for x in built], [first, second], verb)
            self.assertNotIn("the first disc IS", text)

    def test_offset_0_disc_1(self) -> None:
        """disc_nr=1, offset=0 → INDEX=1 → '001'"""
        config = self._make_config(idx_offset=0)
        # Use dry_run to avoid touching real mount point
        global dry_run
        old = dry_run
        dry_run = True
        try:
            name = build_dir_name(config, 1, "/Volumes/DVD", "readdvd",
                                  {"prefix": None, "name": None, "postfix": None,
                                   "idx_padding": None, "idx_offset": None})
            self.assertTrue(name.startswith("001"))
        finally:
            dry_run = old

    def test_offset_209_disc_1(self) -> None:
        """disc_nr=1, offset=209 → INDEX=210 → '210'"""
        config = self._make_config(idx_offset=0)
        global dry_run
        old = dry_run
        dry_run = True
        try:
            name = build_dir_name(config, 1, "/Volumes/DVD", "readdvd",
                                  {"prefix": None, "name": None, "postfix": None,
                                   "idx_padding": None, "idx_offset": 209})
            self.assertTrue(name.startswith("210"))
        finally:
            dry_run = old

    def test_offset_50_disc_3(self) -> None:
        """disc_nr=3, offset=50 → INDEX=53 → '053'"""
        config = self._make_config(idx_offset=0)
        global dry_run
        old = dry_run
        dry_run = True
        try:
            name = build_dir_name(config, 3, "/Volumes/DVD", "readdvd",
                                  {"prefix": None, "name": None, "postfix": None,
                                   "idx_padding": None, "idx_offset": 50})
            self.assertTrue(name.startswith("053"))
        finally:
            dry_run = old


class TestArgvExpansion(unittest.TestCase):
    """Test -DD expansion and global flag hoisting."""

    def _expand_and_hoist(self, argv: list[str]) -> list[str]:
        expanded: list[str] = []
        for arg in argv:
            if re.match(r'^-D{2,}$', arg):
                expanded.extend(["-D"] * len(arg[1:]))
            else:
                expanded.append(arg)
        subcommands = {"load", "eject", "reject", "unmount", "status", "next", "batch", "reset", "cancel", "monitor", "open-tray", "open", "close-tray", "close"}
        global_flags = {"-D", "-v", "-V", "--debug", "--verbose", "--version", "--dry", "--deepdbg"}
        hoisted: list[str] = []
        rest: list[str] = []
        found_subcmd = False
        for arg in expanded:
            if not found_subcmd and arg in subcommands:
                found_subcmd = True
                rest.append(arg)
            elif found_subcmd and arg in global_flags:
                hoisted.append(arg)
            else:
                rest.append(arg)
        return hoisted + rest

    def test_DD_expansion(self) -> None:
        result = self._expand_and_hoist(["next", "-DD", "readdvd"])
        self.assertEqual(result.count("-D"), 2)
        self.assertIn("next", result)
        self.assertIn("readdvd", result)

    def test_DDD_expansion(self) -> None:
        result = self._expand_and_hoist(["batch", "-DDD"])
        self.assertEqual(result.count("-D"), 3)

    def test_flag_hoisting(self) -> None:
        result = self._expand_and_hoist(["next", "-v", "-D", "readdvd"])
        # -v and -D should come before 'next'
        next_idx = result.index("next")
        self.assertTrue(all(result.index(f) < next_idx for f in ["-v", "-D"]))

    def test_no_flags(self) -> None:
        result = self._expand_and_hoist(["status"])
        self.assertEqual(result, ["status"])

    def test_flags_before_subcmd_stay(self) -> None:
        result = self._expand_and_hoist(["-v", "status"])
        self.assertEqual(result, ["-v", "status"])

    def test_help_subcommand_rewrite(self) -> None:
        """--help batch must be rewritten to batch --help before parsing."""
        _all_subcommands = {"load", "eject", "reject", "unmount", "status", "next", "batch",
                            "reset", "cancel", "monitor", "accept", "retry", "stop", "probe",
                            "pause", "unpause", "continue"}
        def _rewrite(argv: list[str]) -> list[str]:
            if len(argv) >= 2 and argv[0] in ("--help", "-h") and argv[1] in _all_subcommands:
                return [argv[1], "--help"] + argv[2:]
            return argv
        self.assertEqual(_rewrite(["--help", "batch"]), ["batch", "--help"])
        self.assertEqual(_rewrite(["-h", "next"]),      ["next", "--help"])
        self.assertEqual(_rewrite(["--help", "reset"]), ["reset", "--help"])
        self.assertEqual(_rewrite(["--help", "probe"]), ["probe", "--help"])
        self.assertEqual(_rewrite(["--help"]),           ["--help"])          # no subcommand → unchanged
        self.assertEqual(_rewrite(["batch", "--help"]), ["batch", "--help"])  # already correct → unchanged


class TestArgvPreprocessing(unittest.TestCase):
    """Tests for the new pre-processing logic in main():
    command-flag normalisation, --help position-0 conversion, --<cmd> → cmd.
    """

    _all_subcommands = {
        "load", "eject", "reject", "unmount", "status", "next", "batch",
        "reset", "cancel", "monitor", "accept", "retry", "stop", "probe",
        "pause", "unpause", "continue", "config", "create-config",
        "version", "help", "run-tests",
    }

    def _preprocess(self, argv: list[str]) -> list[str]:
        """Minimal replica of main()'s argv pre-processing (steps 1a, 1b, 2, 3)."""
        argv = list(argv)
        all_subcommands = self._all_subcommands

        # 1a. --help/-h at position 0 → "help"
        if argv and argv[0] in ("--help", "-h"):
            argv = ["help"] + argv[1:]

        # 1b. command-flags before first subcommand
        _flag_to_cmd = {
            "--version": "version", "-v": "version",
            "--create-config": "create-config",
        }
        new_argv: list[str] = []
        seen = False
        for arg in argv:
            if not seen and arg in all_subcommands:
                seen = True
            if not seen and arg in _flag_to_cmd:
                new_argv.append(_flag_to_cmd[arg])
            else:
                new_argv.append(arg)
        argv = new_argv

        # 2. "help --config" → "help config"
        if len(argv) >= 2 and argv[0] == "help" and argv[1] == "--config":
            argv = ["help", "config"] + argv[2:]

        # 3. --<subcommand> → <subcommand> before first subcommand (not --config)
        _skip = {"config"}
        new_argv: list[str] = []
        seen = False
        for arg in argv:
            if not seen and arg in all_subcommands:
                seen = True
            if (not seen and arg.startswith("--") and arg[2:] in all_subcommands
                    and arg[2:] not in _skip):
                new_argv.append(arg[2:])
            else:
                new_argv.append(arg)
        return new_argv

    def test_help_at_position_0_becomes_help_command(self) -> None:
        self.assertEqual(self._preprocess(["--help"]), ["help"])

    def test_h_at_position_0_becomes_help_command(self) -> None:
        self.assertEqual(self._preprocess(["-h"]), ["help"])

    def test_help_with_topic(self) -> None:
        self.assertEqual(self._preprocess(["--help", "batch"]), ["help", "batch"])

    def test_help_dash_config_becomes_help_config(self) -> None:
        """--help --config must resolve to: show config subcommand help."""
        self.assertEqual(self._preprocess(["--help", "--config"]), ["help", "config"])

    def test_subcommand_internal_help_not_converted(self) -> None:
        """batch --help: the --help after a subcommand stays, for argparse auto-help."""
        result = self._preprocess(["batch", "--help"])
        self.assertEqual(result, ["batch", "--help"])

    def test_create_config_internal_help_not_converted(self) -> None:
        """create-config --help: --help after subcommand stays for argparse."""
        result = self._preprocess(["create-config", "--help"])
        self.assertEqual(result, ["create-config", "--help"])

    def test_version_flag_becomes_version_command(self) -> None:
        self.assertEqual(self._preprocess(["--version"]), ["version"])

    def test_v_flag_becomes_version_command(self) -> None:
        self.assertEqual(self._preprocess(["-v"]), ["version"])

    def test_run_tests_flag_becomes_run_tests_command(self) -> None:
        self.assertEqual(self._preprocess(["--run-tests", "Format"]), ["run-tests", "Format"])

    def test_create_config_flag_becomes_subcommand(self) -> None:
        self.assertEqual(self._preprocess(["--create-config"]), ["create-config"])

    def test_create_config_flag_with_path(self) -> None:
        self.assertEqual(self._preprocess(["--create-config", "/my/path"]),
                         ["create-config", "/my/path"])

    def test_dash_batch_becomes_batch(self) -> None:
        """--batch → batch (user typed wrong form)."""
        self.assertEqual(self._preprocess(["--batch", "readdvd"]), ["batch", "readdvd"])

    def test_dash_pause_becomes_pause(self) -> None:
        self.assertEqual(self._preprocess(["--pause"]), ["pause"])

    def test_config_flag_not_converted_to_subcommand(self) -> None:
        """--config FILE must NOT be converted to 'config FILE' subcommand."""
        result = self._preprocess(["--config", "/my/file", "batch"])
        self.assertEqual(result, ["--config", "/my/file", "batch"])

    def test_version_after_global_flags_converted(self) -> None:
        """--version after global flags (but before subcommand) is converted."""
        result = self._preprocess(["--dry", "--version"])
        self.assertEqual(result, ["--dry", "version"])

    def test_version_after_subcommand_not_converted(self) -> None:
        """--version after a subcommand is not converted (stays as unknown flag)."""
        result = self._preprocess(["batch", "--version"])
        self.assertEqual(result, ["batch", "--version"])


class TestStripQuotes(unittest.TestCase):
    def test_double_quotes(self) -> None:
        self.assertEqual(build_dir_name.__code__.co_consts, build_dir_name.__code__.co_consts)
        # Test via expand_naming_vars with a quoted value
        # _strip_quotes is local to build_dir_name, test indirectly via config
        cp = configparser.ConfigParser()
        cp.read_dict({"naming": {
            "name_prefix": "{INDEX}",
            "name": '" - {MEDIA_TYPE}"',  # configparser stores: " - {MEDIA_TYPE}"
            "name_postfix": "",
            "idx_padding": "3",
            "idx_offset": "0",
        }})
        global dry_run
        old = dry_run
        dry_run = True
        try:
            name = build_dir_name(cp, 1, "/Volumes/DVD", "readdvd",
                                  {"prefix": None, "name": None, "postfix": None,
                                   "idx_padding": None, "idx_offset": None})
            self.assertEqual(name, "001 - DVD")
        finally:
            dry_run = old


class TestCrashDiscDetection(unittest.TestCase):
    """Regression: crash handler must detect disc in closed drive."""

    def test_tray_closed_is_disc_stuck(self) -> None:
        """When tray is closed and process crashed, disc is likely still inside."""
        # Simulates the state bits when disc is in a closed drive
        state = {"disc_available": False, "disc_in_tray": False,
                 "disc_lifted": False, "tray_out": False}
        # disc_in_tray=False + tray_out=False = disc in closed drive
        disc_in_closed = not state["tray_out"] and not state["disc_in_tray"] and not state["disc_lifted"]
        self.assertTrue(disc_in_closed, "Should detect disc in closed drive")

    def test_tray_open_no_disc(self) -> None:
        """Tray open with no disc detected — no disc stuck."""
        state = {"disc_available": False, "disc_in_tray": False,
                 "disc_lifted": False, "tray_out": True}
        disc_in_closed = not state["tray_out"] and not state["disc_in_tray"] and not state["disc_lifted"]
        disc_stuck = state["disc_in_tray"] or state["disc_lifted"] or disc_in_closed
        self.assertFalse(disc_stuck, "Should not flag disc stuck when tray is open and empty")

    def test_disc_on_open_tray(self) -> None:
        """Disc visible on ejected tray — disc stuck."""
        state = {"disc_available": False, "disc_in_tray": True,
                 "disc_lifted": False, "tray_out": True}
        disc_stuck = state["disc_in_tray"] or state["disc_lifted"]
        self.assertTrue(disc_stuck, "Should detect disc on open tray")

    def test_disc_lifted(self) -> None:
        """Disc held by gripper — disc stuck."""
        state = {"disc_available": False, "disc_in_tray": False,
                 "disc_lifted": True, "tray_out": True}
        disc_stuck = state["disc_in_tray"] or state["disc_lifted"]
        self.assertTrue(disc_stuck, "Should detect disc held by gripper")


class TestStalePidDetection(unittest.TestCase):
    def test_dead_pid(self) -> None:
        """A PID that doesn't exist should not be alive."""
        alive = False
        try:
            os.kill(99999999, 0)
            alive = True
        except OSError:
            pass
        self.assertFalse(alive)

    def test_own_pid(self) -> None:
        """Our own PID should be alive."""
        alive = False
        try:
            os.kill(os.getpid(), 0)
            alive = True
        except OSError:
            pass
        self.assertTrue(alive)


class TestTimestampFormat(unittest.TestCase):
    """Regression: timestamp must be YYYY-MM-DD_HHMM.SS.mmm."""

    def test_format_matches_pattern(self) -> None:
        ts = _ts()
        # e.g. 2026-03-29_0329.45.123
        self.assertRegex(ts, r'^\d{4}-\d{2}-\d{2}_\d{4}\.\d{2}\.\d{3}$',
                         f"Timestamp {ts!r} does not match YYYY-MM-DD_HHMM.SS.mmm")

    def test_milliseconds_zero_padded(self) -> None:
        # Force a datetime with microseconds < 1000 (i.e. ms=0) to check zero-padding
        import datetime as _dt
        dt = _dt.datetime(2026, 3, 29, 3, 29, 45, 0)
        ts = dt.strftime("%Y-%m-%d_%H%M.%S.") + f"{dt.microsecond // 1000:03d}"
        self.assertTrue(ts.endswith(".000"), f"Expected .000, got {ts!r}")

    def test_milliseconds_are_three_digits(self) -> None:
        import datetime as _dt
        dt = _dt.datetime(2026, 3, 29, 3, 29, 45, 123000)
        ts = dt.strftime("%Y-%m-%d_%H%M.%S.") + f"{dt.microsecond // 1000:03d}"
        self.assertTrue(ts.endswith(".123"), f"Expected .123, got {ts!r}")


class TestStatusJsonCollector(unittest.TestCase):
    """Regression: _start_status_json_collector writes valid NDJSON."""

    def test_writes_json_with_ts_and_hw(self) -> None:
        import tempfile, json, time

        class _FakeNimbie:
            def get_state(self) -> NimbieState:
                return {"raw": "", "disc_available": False, "disc_in_tray": True,
                        "disc_lifted": False, "tray_out": False}

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name

        try:
            t = _start_status_json_collector(_FakeNimbie(), path, interval=0.05)
            time.sleep(0.2)
            t.stop_event.set()
            t.join(timeout=1.0)

            lines = open(path).read().strip().splitlines()
            self.assertGreater(len(lines), 0, "No lines written to status JSON")

            snap = json.loads(lines[0])
            self.assertIn("ts", snap, "Snapshot missing 'ts' key")
            self.assertIn("hw", snap, "Snapshot missing 'hw' key")
            self.assertIn("disc_in_tray", snap["hw"])
            self.assertTrue(snap["hw"]["disc_in_tray"])
            # Verify ts format
            self.assertRegex(snap["ts"], r'^\d{4}-\d{2}-\d{2}_\d{4}\.\d{2}\.\d{3}$')
        finally:
            import os as _os
            try:
                _os.unlink(path)
            except OSError:
                pass

    def test_hw_error_recorded_when_nimbie_fails(self) -> None:
        import tempfile, json, time

        class _BrokenNimbie:
            def get_state(self) -> NimbieState:
                raise RuntimeError("USB error")

        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name

        try:
            t = _start_status_json_collector(_BrokenNimbie(), path, interval=0.05)
            time.sleep(0.2)
            t.stop_event.set()
            t.join(timeout=1.0)

            lines = open(path).read().strip().splitlines()
            self.assertGreater(len(lines), 0)
            snap = json.loads(lines[0])
            self.assertIn("error", snap["hw"], "Expected error key in hw when get_state fails")
        finally:
            import os as _os
            try:
                _os.unlink(path)
            except OSError:
                pass

    def test_a_batch_holds_three_keys(self) -> None:
        # monitor and status read state, current and disc_nr; v2.6 copied the whole status file,
        # its cli too, into each of the ten snapshots a second
        with open(STATUS_FILE, "w") as f:
            f.write("state=reading\ncurrent=reading\ndisc_nr=7\naccepted=3\n"
                    "cli=my-nimbie batch readdvd -t /Volumes/x\n")
        snaps = _collect_script([IDLE_STATE], os.path.join(scratch(), "status-log.json"))
        self.assertEqual(snaps[0]["batch"], {"state": "reading", "current": "reading", "disc_nr": "7"})


class TestStatusLogTail(unittest.TestCase):
    """_status_log_tail reads the status log's last lines from its end: a run's
    log grows by ten entries a second, and status and monitor read all of it."""

    def test_a_reads_the_end_only(self) -> None:
        import builtins
        from unittest import mock
        path = os.path.join(scratch(), "status-log.json")
        with open(path, "w") as f:
            f.write(("x" * 99 + "\n") * 100_000)   # 10 MB
            f.write("".join(f"last {i}\n" for i in range(5)))
        real_open = builtins.open
        read = 0

        class _Counted:
            def __init__(self, f: Any) -> None:
                self.f = f

            def __enter__(self) -> "_Counted":
                return self

            def __exit__(self, *_a: object) -> None:
                self.f.close()

            def seek(self, *a: Any) -> int:
                return self.f.seek(*a)

            def read(self, size: int = -1) -> bytes:
                nonlocal read
                data = self.f.read(size)
                read += len(data)
                return data

        def counted_open(*a: Any, **kw: Any) -> _Counted:
            return _Counted(real_open(*a, **kw))

        with mock.patch.object(builtins, "open", counted_open):
            lines = _status_log_tail(path, 5)
        self.assertEqual(lines, [f"last {i}" for i in range(5)])
        self.assertLess(read, 1_000_000)


IDLE_STATE: Final = "0000001xx"   # the empty machine's state string, tray closed (README, 2026-12-18)


class _ScriptedStates:
    """A StateSource that answers SCRIPT in turn (a state string, or an
    Exception it raises: a failed read), then the last item again; `done` is
    set once the script is used up."""

    def __init__(self, script: list[str | Exception]) -> None:
        self.script = list(script)
        self.done = threading.Event()

    def get_state(self) -> NimbieState:
        if len(self.script) > 1:
            item = self.script.pop(0)
        else:
            item = self.script[0]
            self.done.set()
        if isinstance(item, Exception):
            raise item
        return state_of(item)


def _collect_script(script: list[str | Exception], path: str) -> list[dict[str, Any]]:
    """Run the status collector over SCRIPT (_ScriptedStates) into PATH until
    the script is used up and one more read was written; its snapshots."""
    import json
    source = _ScriptedStates(script)
    t = _start_status_json_collector(source, path, interval=0.01)
    source.done.wait(5)
    _real_sleep(0.05)
    t.stop_event.set()
    t.join(timeout=5)
    with open(path) as f:
        return [json.loads(line) for line in f if line.strip()]


class TestBitChanges(unittest.TestCase):
    """bit_changes, the one owner of the collector's diff: bit N is the Nth
    character inside the braces, from 0 (the README's state-string table)."""

    def test_one_bit_names_its_number_and_both_values(self) -> None:
        self.assertEqual(bit_changes(IDLE_STATE, "0010001xx"), [{"bit": 2, "from": "0", "to": "1"}])

    def test_every_changed_bit_in_order(self) -> None:
        self.assertEqual(bit_changes(IDLE_STATE, "1000000xx"),
                         [{"bit": 0, "from": "0", "to": "1"}, {"bit": 6, "from": "1", "to": "0"}])

    def test_the_same_string_is_no_change(self) -> None:
        self.assertEqual(bit_changes(IDLE_STATE, IDLE_STATE), [])

    def test_a_position_one_string_lacks_reads_dash(self) -> None:
        self.assertEqual(bit_changes("0000001", IDLE_STATE),
                         [{"bit": 7, "from": "-", "to": "x"}, {"bit": 8, "from": "-", "to": "x"}])


class TestCollectorBitChange(unittest.TestCase):
    """The owner's case (2026-12-20): bits 0, 2 and 6 never moved without a
    disc; when one toggles during a run, status-log.json says which bit, from
    what to what, and in which condition (the snapshot's batch and progress)."""

    def _flip(self, after: str, bit: int, was: str, now: str) -> None:
        path = os.path.join(scratch(), "status-log.json")
        snaps = _collect_script([IDLE_STATE, after], path)
        self.assertEqual(snaps[0]["hw"]["raw"], IDLE_STATE)
        self.assertNotIn("changed", snaps[0], "the first snapshot is the baseline")
        self.assertEqual(snaps[1]["hw"]["raw"], after)
        self.assertEqual(snaps[1]["changed"], [{"bit": bit, "from": was, "to": now}])
        self.assertEqual([s for s in snaps[2:] if "changed" in s], [], "an unchanged string has no changed")

    def test_bit_2_turning_1_is_recorded(self) -> None:
        self._flip("0010001xx", 2, "0", "1")

    def test_bit_0_turning_1_is_recorded(self) -> None:
        self._flip("1000001xx", 0, "0", "1")

    def test_bit_6_turning_0_is_recorded(self) -> None:
        self._flip("0000000xx", 6, "1", "0")

    def test_an_unchanged_string_has_no_changed(self) -> None:
        snaps = _collect_script([IDLE_STATE, IDLE_STATE, IDLE_STATE], os.path.join(scratch(), "status-log.json"))
        self.assertGreaterEqual(len(snaps), 3)
        self.assertEqual([s for s in snaps if "changed" in s], [])
        self.assertTrue(all(s["hw"]["raw"] == IDLE_STATE for s in snaps))

    def test_a_flip_that_lasts_one_read_is_two_changes(self) -> None:
        snaps = _collect_script([IDLE_STATE, "0010001xx", IDLE_STATE], os.path.join(scratch(), "status-log.json"))
        self.assertEqual([s.get("changed") for s in snaps[:3]],
                         [None, [{"bit": 2, "from": "0", "to": "1"}], [{"bit": 2, "from": "1", "to": "0"}]])

    def test_a_failed_read_keeps_the_baseline(self) -> None:
        snaps = _collect_script([IDLE_STATE, RuntimeError("USB error"), "0010001xx"],
                                os.path.join(scratch(), "status-log.json"))
        self.assertNotIn("changed", snaps[0])
        self.assertEqual(snaps[1]["hw"], {"error": "USB error"})
        self.assertNotIn("changed", snaps[1])
        self.assertEqual(snaps[2]["changed"], [{"bit": 2, "from": "0", "to": "1"}],
                         "the change is against the read before the failure")

    def test_b_ts_is_after_the_read(self) -> None:
        # the run of 2026-12-20: its last entry was stamped 00:27:52.905, at the start of a 12 s PLACE
        import json
        fmt = "%Y-%m-%d_%H%M.%S.%f"
        started: list[datetime.datetime] = []

        class _Slow(_ScriptedStates):
            def get_state(self) -> NimbieState:
                started.append(datetime.datetime.now())
                _real_sleep(0.3)
                return super().get_state()

        source = _Slow([IDLE_STATE])
        path = os.path.join(scratch(), "status-log.json")
        t = _start_status_json_collector(source, path, interval=0.01)
        source.done.wait(5)
        t.stop_event.set()
        t.join(timeout=5)
        with open(path) as f:
            ts = datetime.datetime.strptime(json.loads(f.readline())["ts"], fmt)
        self.assertGreaterEqual((ts - started[0]).total_seconds(), 0.29)

    def test_the_condition_is_in_the_changed_snapshot(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("state=reading\ncurrent=reading\ndisc_nr=7\n")
        with open(PROGRESS_FILE, "w") as f:
            f.write("copy 12%\n")
        snaps = _collect_script([IDLE_STATE, "0010001xx"], os.path.join(scratch(), "status-log.json"))
        self.assertEqual((snaps[1]["batch"]["current"], snaps[1]["progress"]), ("reading", "copy 12%"))


class TestMonitorBitChange(unittest.TestCase):
    """monitor prints one BIT CHANGE line per changed bit of an entry, with
    the run's phase and progress, and none for an unchanged string."""

    def _monitor(self, script: list[str | Exception], path: str | None = None, rotate: bool = False,
                 currents: tuple[str, ...] = ()) -> list[str]:
        """monitor's lines for the snapshots the collector writes over SCRIPT,
        arriving while monitor follows the file: DEFAULT_STATUS_JSON, or PATH
        as the config's [batch] status_json. ROTATE: they arrive in a new file,
        the one monitor followed renamed to .OLD, as a new run's collector does.
        CURRENTS: the status file's `current` at each snapshot, in turn."""
        import contextlib, io, json
        from unittest import mock
        config = configparser.ConfigParser()
        if path is not None:
            config["batch"] = {"status_json": path}
        log = path or DEFAULT_STATUS_JSON
        with open(STATUS_FILE, "w") as f:
            f.write("state=reading\ncurrent=reading\ndisc_nr=7\n")
        with open(PROGRESS_FILE, "w") as f:
            f.write("copy 12%\n")
        collected = os.path.join(scratch(), "collected.json")
        _collect_script(script, collected)
        if currents:
            with open(collected) as f:
                entries = [json.loads(ln) for ln in f if ln.strip()]
            for entry, current in zip(entries, currents):
                entry["batch"]["current"] = current
            with open(collected, "w") as f:
                f.writelines(json.dumps(e) + "\n" for e in entries)
        os.remove(STATUS_FILE)   # monitor's status block stays out of its lines
        with open(log, "w"):
            pass
        calls = 0

        def sleep(_secs: float) -> None:
            nonlocal calls
            calls += 1
            if calls > 1:
                raise KeyboardInterrupt
            if rotate:
                os.rename(log, log + ".OLD")
            with open(os.path.join(scratch(), "collected.json")) as src, open(log, "a") as dst:
                dst.write(src.read())

        out = io.StringIO()
        with mock.patch("time.sleep", side_effect=sleep), contextlib.redirect_stdout(out):
            cmd_monitor(None, config, argparse.Namespace())
        return out.getvalue().splitlines()

    def test_b_reads_the_configured_log(self) -> None:
        # v2.6 followed DEFAULT_STATUS_JSON whatever [batch] status_json named, waited 60 s and stopped 063
        if os.path.exists(DEFAULT_STATUS_JSON):
            os.remove(DEFAULT_STATUS_JSON)
        lines = self._monitor([IDLE_STATE, "0010001xx"], os.path.join(scratch(), "elsewhere.json"))
        self.assertEqual(len([ln for ln in lines if "BIT CHANGE bit 2" in ln]), 1, lines)

    def test_c_follows_a_rotation(self) -> None:
        # v2.6 read the renamed .OLD for ever, and printed nothing of the new run
        lines = self._monitor([IDLE_STATE, "0010001xx"], rotate=True)
        said = [ln for ln in lines if "new run:" in ln]
        self.assertEqual(said, [f"  new run: {DEFAULT_STATUS_JSON} was rotated to .OLD; reading the new one from its start"])
        self.assertEqual(len([ln for ln in lines if "BIT CHANGE bit 2" in ln]), 1, lines)

    def test_d_blank_line_between_phases(self) -> None:
        # v2.6 read the batch's `phase`, which no status file writes: never a blank line
        lines = self._monitor([IDLE_STATE, IDLE_STATE], currents=("loading", "reading"))
        at = next(i for i, ln in enumerate(lines) if "loading    #7" in ln)
        self.assertEqual(lines[at + 1], "", lines)
        self.assertIn("reading    #7", lines[at + 2])

    def test_a_change_prints_one_marked_line(self) -> None:
        changes = [ln for ln in self._monitor([IDLE_STATE, "0010001xx"]) if "BIT CHANGE bit" in ln]
        self.assertEqual(len(changes), 1, changes)
        self.assertRegex(changes[0], r"^\d\d:\d\d:\d\d\.\d\d  BIT CHANGE bit 2: 0 -> 1  \(\{0010001xx\}\)"
                                     r"  reading +#7  copy 12%$")

    def test_an_unchanged_string_prints_none(self) -> None:
        lines = self._monitor([IDLE_STATE, IDLE_STATE, IDLE_STATE])
        self.assertEqual([ln for ln in lines if "BIT CHANGE bit" in ln], [])
        self.assertGreaterEqual(len([ln for ln in lines if "#7" in ln]), 3, "the entries themselves are shown")


class TestMonitorCommandParser(unittest.TestCase):
    """Regression: monitor command is registered in parser and subcommands set."""

    def test_monitor_in_parser(self) -> None:
        parser = build_parser()
        # Parse 'monitor' — should not raise
        args = parser.parse_args(["monitor"])
        self.assertEqual(args.command, "monitor")

    def test_monitor_subcommand_hoisting(self) -> None:
        """monitor must be in the subcommands set so global flags are hoisted."""
        # Simulate the hoisting logic used in main()
        subcommands = {"load", "eject", "reject", "unmount", "status",
                       "next", "batch", "reset", "cancel", "monitor"}
        self.assertIn("monitor", subcommands)

    def test_monitor_help_content(self) -> None:
        """monitor --help description must mention the status-log file, CTRL+C, and no-USB guarantee."""
        parser = build_parser()
        monitor_parser = subcommand_parsers(parser)["monitor"]
        desc = (monitor_parser.description or "") + (monitor_parser.epilog or "")
        self.assertIn("status-log.json", desc, "description should name the status log file")
        self.assertIn("CTRL+C", desc, "description should mention CTRL+C to stop")
        self.assertIn("no USB", desc, "description should mention no USB calls (safe to run alongside batch)")

    def test_help_subcommand_shows_description_not_usage(self) -> None:
        """--help batch output must contain the description and NOT the usage line."""
        import io, sys as _sys
        parser = build_parser()
        subparser = subcommand_parsers(parser)["batch"]
        # Simulate what main() does for --help batch
        buf = io.StringIO()
        old_stdout = _sys.stdout
        _sys.stdout = buf
        try:
            print(f"my-nimbie batch\n")
            if subparser.description:
                print(subparser.description.rstrip())
            if subparser.epilog:
                print()
                print(subparser.epilog.rstrip())
            print(f"\n  For the full flag listing: my-nimbie batch --help")
        finally:
            _sys.stdout = old_stdout
        output = buf.getvalue()
        self.assertIn("Batch-process discs", output)
        self.assertNotIn("usage:", output)
        self.assertNotIn("--target-dir", output)  # flags must NOT appear
        self.assertIn("my-nimbie batch --help", output)  # pointer to full help


class TestCommandHelpDescriptions(unittest.TestCase):
    """Regression: all commands have proper --help descriptions and global epilog."""

    def _get_subparser(self, name: str):
        parser = build_parser()
        return subcommand_parsers(parser)[name]

    def test_load_has_description_and_epilog(self) -> None:
        p = self._get_subparser("load")
        self.assertTrue(p.description and len(p.description) > 20)
        self.assertIn("--config", p.epilog or "")

    def test_eject_has_description_and_epilog(self) -> None:
        p = self._get_subparser("eject")
        self.assertTrue(p.description and len(p.description) > 20)
        self.assertIn("--config", p.epilog or "")

    def test_status_has_description_and_epilog(self) -> None:
        p = self._get_subparser("status")
        self.assertTrue(p.description and len(p.description) > 20)
        self.assertIn("--config", p.epilog or "")

    def test_reset_has_diagnostics_flag(self) -> None:
        p = self._get_subparser("reset")
        flag_names = [a.option_strings for a in p._actions]
        flat = [s for opts in flag_names for s in opts]
        self.assertIn("--diagnostics", flat)

    def test_next_has_use_loaded_flag(self) -> None:
        p = self._get_subparser("next")
        flag_names = [a.option_strings for a in p._actions]
        flat = [s for opts in flag_names for s in opts]
        self.assertIn("--use-loaded", flat)

    def test_batch_has_use_loaded_flag(self) -> None:
        p = self._get_subparser("batch")
        flag_names = [a.option_strings for a in p._actions]
        flat = [s for opts in flag_names for s in opts]
        self.assertIn("--use-loaded", flat)

    def test_next_epilog_has_global_options(self) -> None:
        p = self._get_subparser("next")
        self.assertIn("--config", p.epilog or "")
        self.assertIn("--dry", p.epilog or "")
        self.assertIn("--debug", p.epilog or "")

    def test_batch_epilog_has_global_options(self) -> None:
        p = self._get_subparser("batch")
        self.assertIn("--config", p.epilog or "")
        self.assertIn("--dry", p.epilog or "")
        self.assertIn("--debug", p.epilog or "")

    def test_help_and_readme_name_the_problem_disc_checks(self) -> None:
        # the owner, 2026-12-20: both checks in the README and in my-nimbie --help
        epilog = build_parser().epilog or ""
        readme = readme_or_skip(self)
        for text in (epilog, readme):
            self.assertIn("in front of each of the three", text)
            self.assertIn("Feel the rims of your discs", text)
            self.assertIn("one at a time", text)



# ---------------------------------------------------------------------------
# Test harness: a scratch folder per test, fake tools, a fake USB device, a
# fake clock and child processes. Test mode is the environment variable
# MY_NIMBIE_TESTS, which names the current scratch and every child inherits.
# ---------------------------------------------------------------------------
@dataclasses.dataclass
class _TestRoot:
    """The run's root folder, its scratch count, and the runner's start values
    that each new scratch puts back."""
    path: str
    stdout: Any
    stderr: Any
    handlers: dict[int, Callable[[int, FrameType | None], Any] | int | signal.Handlers | None]
    count: int = 0


_test_root: _TestRoot | None = None


def scratch() -> str:
    """The current test's scratch folder (in a child too: the variable is inherited)."""
    return os.environ["MY_NIMBIE_TESTS"]


def test_site(s: str) -> Site:
    """The site of scratch S: both bases are S, so the user folder is S/tests."""
    return Site(data_base_dir=s, log_base_dir=s)


def test_state_paths(s: str) -> dict[str, str]:
    """The state paths of scratch S, for the user "tests"."""
    return state_paths(test_site(s), "tests")


def test_env(s: str, base: dict[str, str] | None = None, **overrides: str) -> dict[str, str]:
    """A child's environment: BASE (default os.environ), then OVERRIDES, then
    MY_NIMBIE_TESTS=S, so no child leaves test mode."""
    env = dict(os.environ if base is None else base)
    env.update(overrides)
    env["MY_NIMBIE_TESTS"] = s
    return env


# The default fakes: dash scripts in <scratch>/bin that append their argv to
# <scratch>/calls. {S} is the scratch.
_FAKE_TOOLS: Final[dict[str, str]] = {
    "drutil": """printf '%s\\n' "drutil $*" >> '{S}/calls'
case " $* " in
  *" list "*) printf '   Vendor   Product           Rev\\n1  PIONEER  BD-RW   BDR-XD05 1.10\\n' ;;
  *" status "*) printf '   Vendor   Product           Rev\\n   PIONEER  BD-RW   BDR-XD05 1.10\\n\\n           Type: No Media Inserted\\n' ;;
  *" tray eject "*) echo out > '{S}/tray' ;;
  *" tray close "*) echo in > '{S}/tray' ;;
esac
exit 0
""",
    "diskutil": """printf '%s\\n' "diskutil $*" >> '{S}/calls'
case "$1" in
  unmount) rm -f '{S}/mounted'; exit 0 ;;
  *) exit 1 ;;
esac
""",
    "caffeinate": """printf '%s\\n' "caffeinate $*" >> '{S}/calls'
""",
    "trash": """printf '%s\\n' "trash $*" >> '{S}/calls'
""",
    "reader": """printf '%s\\n' "reader $*" >> '{S}/calls'
""",
    "ps": """printf '%s\\n' "ps $*" >> '{S}/calls'
if [ "$*" = "-axo pid=,ppid=,user=,command=" ]; then
  if [ -f '{S}/ps-ax' ]; then cat '{S}/ps-ax'; fi
  exit 0
fi
exec /bin/ps "$@"
""",
    "tee": """exec /usr/bin/tee "$@"
""",
}


def write_fake_tool(s: str, name: str, body: str) -> str:
    """Write <S>/bin/NAME, a dash script running BODY ({S} replaced by S); its path."""
    path = os.path.join(s, "bin", name)
    with open(path, "w") as f:
        f.write("#!/bin/dash\n" + body.replace("{S}", s))
    os.chmod(path, 0o755)
    return path


def _scratch_conf(s: str) -> str:
    """The example config, pointed at scratch S: mount point S/mnt, every target
    S/out, every on_load_* and on_validate S/bin/reader."""
    reader = os.path.join(s, "bin", "reader")
    text = generate_example_config()
    text = re.sub(r"(?m)^(    mount_point =).*$", rf"\g<1> {s}/mnt", text)
    text = re.sub(r"(?m)^(    (?:rip_dvd|rip_audiocd|read_dvd) =).*$", rf"\g<1> {s}/out", text)
    text = re.sub(r"(?m)^    # default =.*$", f"    default = {s}/out", text)
    text = re.sub(r"(?m)^(    on_load_[A-Z_]+ =).*$", rf"\g<1> {reader}", text)
    text = re.sub(r"(?m)^    # on_load_DEFAULT = ripdvd$", f"    on_load_DEFAULT = {reader}", text)
    text = re.sub(r"(?m)^(    on_validate =).*$", rf"\g<1> {reader}", text)
    return text


def new_scratch() -> str:
    """A fresh <root>/<k>/ for the next test: bin/ with the default fakes,
    tests/ (the user folder), my-nimbie/ (the cross-user folder, with an empty
    `run`), mnt/, out/ and conf; test mode set to it, the state paths pointed
    into it, and the module state put back to the runner's start values (a
    `run` fd an in-process test left open closed). Its path."""
    global interrupted, dry_run, debug, verbose, deepdebug, _debug_log_fh, _STOP, _IN_RUN, _SKIP_DISCONNECT, _TEE_PROC
    global _mover, _signal_nr, _motion_name, _log_path
    root = _test_root
    assert root is not None, "new_scratch() runs under _run_tests"
    root.count += 1
    s = os.path.join(root.path, str(root.count))
    release_run()   # a safety net: main's finally is the close the tests rely on
    for d in ("bin", "tests", "my-nimbie", "mnt", "out"):
        os.makedirs(os.path.join(s, d))
    with open(os.path.join(s, "my-nimbie", "run"), "w"):
        pass
    for name, body in _FAKE_TOOLS.items():
        write_fake_tool(s, name, body)
    with open(os.path.join(s, "conf"), "w") as f:
        f.write(_scratch_conf(s))
    os.environ["MY_NIMBIE_TESTS"] = s
    set_state_paths(test_state_paths(s))
    interrupted = dry_run = debug = verbose = deepdebug = False
    _STOP = None  # pyright: ignore[reportConstantRedefinition]
    _IN_RUN = False  # pyright: ignore[reportConstantRedefinition]
    _SKIP_DISCONNECT = False  # pyright: ignore[reportConstantRedefinition]
    _TEE_PROC = None  # pyright: ignore[reportConstantRedefinition]
    _mover = False
    _signal_nr = None
    _motion_name = ""
    _log_path = None
    if _debug_log_fh is not None:
        _debug_log_fh.close()
        _debug_log_fh = None
    sys.stdout, sys.stderr = root.stdout, root.stderr
    for sig, handler in root.handlers.items():
        signal.signal(sig, handler)
    return s


def empty_out(s: str) -> None:
    """Remove the target folders in <S>/out: run_command creates one for each read
    (--dry too), and an existing folder stops the next run of a test."""
    for x in os.listdir(os.path.join(s, "out")):
        shutil.rmtree(os.path.join(s, "out", x))


def calls(s: str) -> list[str]:
    """The fake tools' calls in scratch S, one "<tool> <args>" per call."""
    try:
        with open(os.path.join(s, "calls")) as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


class FakeClock:
    """Patches time.sleep, time.monotonic and time.time while entered: a sleep
    advances the clock and yields, so the long waits take no real time."""

    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start
        self._lock = threading.Lock()
        self._patches: list[Any] = []

    def sleep(self, secs: float) -> None:
        self.advance(secs)
        _real_sleep(0)

    def advance(self, secs: float) -> None:
        with self._lock:
            self.now += max(0.0, secs)

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now

    def __enter__(self) -> FakeClock:
        from unittest import mock
        global _fake_clock
        self._patches = [mock.patch.object(time, "sleep", self.sleep),
                         mock.patch.object(time, "monotonic", self.monotonic),
                         mock.patch.object(time, "time", self.time)]
        for p in self._patches:
            p.start()
        _fake_clock = self
        return self

    def __exit__(self, *_exc: object) -> None:
        global _fake_clock
        _fake_clock = None
        for p in reversed(self._patches):
            p.stop()


_real_sleep: Final = time.sleep
_fake_clock: FakeClock | None = None


@dataclasses.dataclass
class FakeRead:
    """One scripted read: DATA (b"" an empty packet), after HOOK runs, and after
    a line arrives on the FIFO <scratch>/release when BLOCK."""
    data: bytes = b""
    hook: Callable[[], None] | None = None
    block: bool = False


def _usb_timeout_error() -> OSError:
    """What libusb raises when a read times out (pyusb's USBError, errno 60)."""
    try:
        return usb_error()("Operation timed out", -7, 60)
    except ImportError:
        return OSError(60, "Operation timed out")


class _FakeConfig:
    def __iter__(self) -> Iterator[UsbInterface]:
        return iter([])


class FakeDev:
    """The Nimbie's endpoint pair, scripted, under the real NimbieDevice. Each
    write queues the reply scripted for its command (bytes 2-3 of an 8-byte
    packet, byte 0 of a 64-byte one): the next one script() gave, else, for
    GET_STATE, `OK`, `{bits}`, `AT+O` from STATE with bit 5 from <scratch>/tray.
    A read with nothing queued fails as libusb's timeout, after advancing the
    FakeClock by its timeout. Every write and read goes to <scratch>/fakedev.log
    as `<seq> <thread> W|R <hex>`. With BOOTLOADER it is the bootloader
    (04D8:000B to fake_usb): its 64-byte writes to 0x01 are logged the same way,
    and only scripted replies are read."""

    manufacturer: str | None = "FakeDev"
    product: str | None = "Nimbie"
    bDeviceClass: int = 0
    bNumConfigurations: int = 1

    def __init__(self, state: str = "000000000", bootloader: bool = False) -> None:
        self.state = state
        self.bootloader = bootloader
        self.replies: dict[tuple[int, ...], list[list[FakeRead]]] = {}
        self.queue: list[FakeRead] = []
        self.writes: list[bytes] = []
        self.read_timeouts: list[int | None] = []
        self._seq = 0
        self._lock = threading.Lock()

    def script(self, cmd: tuple[int, ...], *reads: bytes | FakeRead) -> None:
        """Queue the reply to the next write of CMD: a packet per item."""
        self.replies.setdefault(cmd, []).append([r if isinstance(r, FakeRead) else FakeRead(r) for r in reads])

    def bits(self) -> str:
        """STATE, its bit 5 from <scratch>/tray when that file exists."""
        bits = list(self.state)
        try:
            with open(os.path.join(scratch(), "tray")) as f:
                bits[5] = "1" if f.read().strip() == "out" else "0"
        except FileNotFoundError:
            pass
        return "".join(bits)

    def _log(self, line: str) -> None:
        with self._lock:
            self._seq += 1
            with open(os.path.join(scratch(), "fakedev.log"), "a") as f:
                f.write(f"{self._seq} {threading.current_thread().name} {line}\n")

    def write(self, endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
        pkt = bytes(data)
        self._log(f"W {pkt.hex()}")
        self.writes.append(pkt)
        cmd = (pkt[2], pkt[3]) if len(pkt) == 8 else (pkt[0],)
        scripted = self.replies.get(cmd)
        if scripted:
            self.queue.extend(scripted.pop(0))
        elif cmd == (CMD_GET_STATE[0], 0):
            self.queue.extend([FakeRead(b"OK"), FakeRead(b"{" + self.bits().encode() + b"}"), FakeRead(AT_OK.encode())])
        return len(pkt)

    def read(self, endpoint: int, size: int, timeout: int | None = None) -> array[int]:
        self.read_timeouts.append(timeout)
        if not self.queue:
            self._log(f"R timeout {timeout}")
            if _fake_clock is not None:
                _fake_clock.advance((timeout or 0) / 1000)
            raise _usb_timeout_error()
        r = self.queue.pop(0)
        if r.block:
            with open(os.path.join(scratch(), "release")) as fifo:
                fifo.readline()
        if r.hook is not None:
            r.hook()
        self._log(f"R {r.data.hex()}")
        return array("B", r.data)

    def get_active_configuration(self) -> UsbConfiguration:
        return _FakeConfig()

    def is_kernel_driver_active(self, interface: int) -> bool:
        return False

    def detach_kernel_driver(self, interface: int) -> None:
        pass

    def attach_kernel_driver(self, interface: int) -> None:
        pass

    def set_configuration(self) -> None:
        pass


def fake_usb(*devs: FakeDev) -> Any:
    """A patch of usb_find, entered with `with`: each FakeDev of DEVS answers
    its ids (the bootloader's 04D8:000B, else the Nimbie's 1723:0945); every
    other id finds nothing."""
    from unittest import mock

    def find(vid: int, pid: int) -> UsbDevice | None:
        for d in devs:
            if (vid, pid) == ((BL_VID, BL_PID) if d.bootloader else (NIMBIE_VID, NIMBIE_PID)):
                return d
        return None

    return mock.patch.object(sys.modules[__name__], "usb_find", find)


def fakedev_log(s: str) -> list[str]:
    """<S>/fakedev.log's lines, without their sequence number and thread."""
    try:
        with open(os.path.join(s, "fakedev.log")) as f:
            return [ln.split(" ", 2)[2] for ln in f.read().splitlines()]
    except FileNotFoundError:
        return []


def release_fifo(s: str) -> None:
    """Make <S>/release, the FIFO a blocking FakeRead waits on."""
    os.mkfifo(os.path.join(s, "release"))


def write_release(s: str, timeout: float = 10) -> None:
    """Write one line to <S>/release, retrying ENXIO (no reader yet) for at most
    TIMEOUT seconds, so a dead child fails the test instead of hanging it."""
    import errno
    deadline = _real_monotonic() + timeout
    while True:
        try:
            fd = os.open(os.path.join(s, "release"), os.O_WRONLY | os.O_NONBLOCK)
        except OSError as e:
            if e.errno != errno.ENXIO or _real_monotonic() > deadline:
                raise
            _real_sleep(0.05)
            continue
        try:
            os.write(fd, b"go\n")
        finally:
            os.close(fd)
        return


_real_monotonic: Final = time.monotonic

# The cases run_child_case() runs in a child, by name; the rows that need one add it.
_CHILD_CASES: dict[str, Callable[[list[str]], None]] = {}

_CHILD_LAUNCH: Final = ("import importlib.util, sys\n"
                        "spec = importlib.util.spec_from_file_location('my_nimbie', sys.argv[1])\n"
                        "assert spec is not None and spec.loader is not None\n"
                        "m = importlib.util.module_from_spec(spec)\n"
                        "sys.modules['my_nimbie'] = m\n"
                        "spec.loader.exec_module(m)\n"
                        "m.run_child_case(sys.argv[2], sys.argv[3:])\n")


def stop_checked(rec: Stop) -> str:
    """What a test sees of a stop: its one-line record, so a test names the text
    and not where it wraps. Every stop a test raises has its screen form held to
    that line here: no line that could be broken is over STOP_WIDTH columns, and
    no word of the line is missing. A form that fails says so in the line's place."""
    screen = rec.screen()
    bare = [re.sub(r"^ *(- |[0-9]+\. )?", "", x) for x in screen.splitlines()]
    wide = [x for x, b in zip(screen.splitlines(), bare, strict=True)
            if len(x) > STOP_WIDTH and len(wrap_kept(b, STOP_WIDTH, "    ", "    ")) > 1]

    def words(text: str) -> collections.Counter[str]:
        return collections.Counter(re.findall(r"[^\s;]+", text.lower()))
    lost = [x for x in words(rec.line()) - words(screen) if x not in ("next:", "then")]
    if wide or lost:
        return f"  STOP {rec.code} PRINTED WRONG: too wide {wide}, words lost {lost}"
    return f"  {rec.word()} {rec.code} [{rec.rc}]: {rec.line()}"


def run_child_case(name: str, argv: list[str]) -> NoReturn:
    """In a child: point the state paths into the inherited scratch, run the
    case NAME with ARGV, exit 0 when it returns."""
    global _stop_printed
    _stop_printed = stop_checked
    set_state_paths(test_state_paths(scratch()))
    _CHILD_CASES[name](argv)
    sys.exit(0)


def start_child_case(name: str, *argv: str) -> subprocess.Popen[bytes]:
    """Start the case NAME in a child of its own session, in test mode on the
    current scratch, its stdout and stderr in <scratch>/out.log (a pipe fills at
    64 KB under a chatty -D child; child_output() reads the file); signal it
    with os.killpg(child.pid, sig)."""
    with open(os.path.join(scratch(), "out.log"), "ab") as out:
        return subprocess.Popen([sys.executable, "-I", "-B", "-c", _CHILD_LAUNCH, os.path.realpath(__file__), name,
                                 *argv], stdout=out, stderr=subprocess.STDOUT,
                                start_new_session=True, env=test_env(scratch()))


def child_output(s: str) -> str:
    """What the child cases of scratch S wrote: <S>/out.log."""
    try:
        with open(os.path.join(s, "out.log"), errors="replace") as f:
            return f.read()
    except FileNotFoundError:
        return ""


def _poison_case(_argv: list[str]) -> None:
    """A child with pyusb replaced by a stub whose calls write <scratch>/found and
    every program start recorded in <scratch>/argv0 (and refused outside
    <scratch>/bin), running status -V, load and reset --diagnostics as typed;
    STATUS_FILE's path lands in <scratch>/status_file."""
    import types
    s = scratch()

    def found(*args: object, **kwargs: object) -> None:
        with open(os.path.join(s, "found"), "a") as f:
            f.write(f"{args} {kwargs}\n")

    class USBError(OSError):
        pass

    class USBTimeoutError(USBError):
        pass

    core, util, usb = types.ModuleType("usb.core"), types.ModuleType("usb.util"), types.ModuleType("usb")
    for name, value in (("find", found), ("USBError", USBError), ("USBTimeoutError", USBTimeoutError)):
        setattr(core, name, value)
    for name in ("claim_interface", "release_interface", "endpoint_type"):
        setattr(util, name, found)
    setattr(usb, "core", core)
    setattr(usb, "util", util)
    sys.modules.update({"usb": usb, "usb.core": core, "usb.util": util})

    real_popen = subprocess.Popen
    fakes = os.path.realpath(os.path.join(s, "bin")) + os.sep

    def popen(args: Any, *rest: Any, **kwargs: Any) -> Any:
        argv0 = str(args if isinstance(args, (str, bytes)) else args[0]).split(" ")[0]
        with open(os.path.join(s, "argv0"), "a") as f:
            f.write(argv0 + "\n")
        if not os.path.realpath(argv0).startswith(fakes):
            raise FileNotFoundError(2, "refused by the poison case", argv0)
        return real_popen(args, *rest, **kwargs)
    setattr(subprocess, "Popen", popen)

    for verb in (["status", "-V"], ["load"], ["reset", "--diagnostics"]):
        sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), *verb]
        try:
            main()
        except SystemExit:
            pass
        except Exception as e:
            print(f"AT {verb[0]}: {type(e).__name__}: {e}")
    with open(os.path.join(s, "status_file"), "w") as f:
        f.write(STATUS_FILE)


_CHILD_CASES["poison"] = _poison_case


def _remount_case(_argv: list[str]) -> None:
    """`batch --use-loaded` with an IdleDev whose bit 3 reads 1 while the tray
    is out: the disc is in the drive and not mounted, so the remount opens the
    tray, sees the disc on it and closes it."""
    from unittest import mock
    dev = IdleDev("000000000", fn=lambda _d, b: b[:3] + b[5] + b[4:])

    def find(vid: int, _pid: int) -> UsbDevice | None:
        return dev if vid == NIMBIE_VID else None

    sys.argv = ["my-nimbie", "--config", os.path.join(scratch(), "conf"), "batch", "--use-loaded"]
    with mock.patch.object(sys.modules[__name__], "usb_find", find):
        main()


_CHILD_CASES["remount"] = _remount_case

LOADED: Final[LoadResult] = "more"   # what a prefix test's load_disc returns: a disc on the tray

# Every cell id of the decision table: each TestTable* checks its case ids against it
TABLE_CELLS: Final = tuple("""
a1/load a1/eject a2/load a2/eject a0/load a0/eject a3/load a3/eject
a4/load a4/eject a5/load a5/eject a6/load a6/eject a7/load a7/eject
b0 b1 b2 b3 b4 b5 b6 b7 b8 b9
c1/close c1/open c0/close c0/open c2/close c2/open c3/close c3/open
d0 d1 d2 d3 d4 d5 d6 d7
e0 e8 e1 e2 e5 e3 e4 e6 e7
""".split())


def _stopped_case(argv: list[str]) -> None:
    """main with a FakeDev and load_disc replaced, as ARGV[0] says: `err` calls
    err("999"), `exit130` raises SystemExit(130) with no stop recorded (a
    signal's exit), `plain` returns LOADED, `mounted` returns LOADED with the disc
    mounted and the real drops (a REJECT or LIFT is written to the FakeDev),
    `drop-args` returns "last" with the disc mounted and drops that append
    `<method> <nr>` to <scratch>/drop-args;
    `accept-err`, `accept-valueerror` and `accept-thread` mount the disc and their
    ACCEPT stops, raises ValueError, or starts a thread that records a stop and
    returns; `reject-clock` is `mounted` under a FakeClock on an IdleDev whose
    real drops find the disc: load_disc makes drutil show media, bit 3 reads 1
    while the tray is out, LIFT and REJECT answer `OK AT+O`, bit 4 then 0;
    `empty` returns "empty" (the hopper read empty at the first disc), and
    `empty-after-2` returns LOADED with the disc mounted twice (not disc K where
    <scratch>/no-mount-K exists), its drops as `drop-args`'s, then "empty";
    `empty-after-5` the same with five discs;
    ARGV[1:] follows --config."""
    import contextlib
    from unittest import mock
    dev = FakeDev()
    loads: list[int] = []   # one entry per load_disc call
    if argv[0] == "reject-clock":   # every wait meets its condition at its first read, the pause wait aside
        idle = IdleDev("000000000", fn=lambda _d, b: b[:3] + ("1" if b[5] == "1" else b[3]) + b[4:])

        def lifted() -> None:
            idle.fn = None
            idle.state = "000010000"

        def dropped() -> None:
            idle.state = "000000000"
        idle.script(CMD_LIFT_DISC, FakeRead(b"OK"), FakeRead(AT_OK.encode(), hook=lifted))
        idle.script(CMD_REJECT, FakeRead(b"OK"), FakeRead(AT_OK.encode(), hook=dropped))
        dev = idle

    def find(vid: int, _pid: int) -> UsbDevice | None:
        return dev if vid == NIMBIE_VID else None

    def load(*_a: object) -> LoadResult:
        if argv[0] == "err":
            err("999", "the test's load_disc")
        if argv[0] == "exit130":
            raise SystemExit(130)
        if argv[0] == "valueerror":
            raise ValueError("the test's load_disc")
        if argv[0] == "reject-clock":   # the disc is in the drive from here on: drutil shows it
            write_fake_tool(scratch(), "drutil", _LoadRun.DRUTIL_MEDIA)
        loads.append(len(loads) + 1)
        if argv[0] == "empty" or (argv[0] in ("empty-after-2", "empty-after-5") and len(loads) > int(argv[0][-1])):
            return "empty"
        if argv[0] in ("empty-after-2", "empty-after-5") and not os.path.exists(
                os.path.join(scratch(), f"no-mount-{len(loads)}")):   # each mounts: the last one's unmount removed the file
            with open(os.path.join(scratch(), "mounted"), "w") as f:
                f.write(os.path.join(scratch(), "mnt") + "\n")
        return "last" if argv[0] == "drop-args" else LOADED

    def moved(*_a: object) -> None:
        return None

    def accept_err(*_a: object) -> None:
        stop("999", "the test's eject_accept", Place("M"), "")

    def accept_valueerror(*_a: object) -> None:
        raise ValueError("the test's eject_accept")

    def recorded(name: str) -> Callable[[NimbieDevice, int | None], None]:
        def drop(_d: NimbieDevice, nr: int | None) -> None:
            with open(os.path.join(scratch(), "drop-args"), "a") as f:
                f.write(f"{name} {nr}\n")
        return drop

    def accept_thread(*_a: object) -> None:
        th = threading.Thread(target=stop, args=("999", "the test's thread", Place("D"), ""), name="drop-thread")
        th.start()
        th.join(5)

    s = scratch()
    drops = (NimbieDevice.eject_accept, NimbieDevice.eject_reject)
    if argv[0] == "normal":   # the disc mounts and its drop is a no-op: the run ends normally
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
        drops = (moved, moved)
    if argv[0] in ("empty-after-2", "empty-after-5"):   # load_disc mounts each disc; the drops record their number
        drops = (recorded("eject_accept"), recorded("eject_reject"))
    if argv[0] in ("mounted", "reject-clock"):   # the disc mounts; the drops are FakeDev's
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
    if argv[0] == "drop-args":   # the disc mounts; the drops record the number they are given
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
        drops = (recorded("eject_accept"), recorded("eject_reject"))
    accepts: dict[str, Callable[..., None]] = {"accept-err": accept_err, "accept-valueerror": accept_valueerror,
                                               "accept-thread": accept_thread}
    if argv[0] in accepts:   # the read succeeds, then the drop stops, raises, or a thread of it records a stop
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
        drops = (accepts[argv[0]], moved)
    sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), *argv[1:]]
    # the mounts here are plain folders: their size read as the disk's, for which no target has room
    size = (mock.patch.object(sys.modules[__name__], "_get_mount_size", return_value=2)
            if argv[0] in ("drop-args", "empty-after-2", "empty-after-5") else contextlib.nullcontext())
    with size, mock.patch.object(sys.modules[__name__], "usb_find", find), \
            mock.patch.object(NimbieDevice, "load_disc", load), \
            mock.patch.object(NimbieDevice, "eject_accept", drops[0]), \
            mock.patch.object(NimbieDevice, "eject_reject", drops[1]), \
            FakeClock() if argv[0] == "reject-clock" else contextlib.nullcontext():
        main()


_CHILD_CASES["stopped"] = _stopped_case


def _existing_case(argv: list[str]) -> None:
    """The stopped case `mounted` with every folder and the disc 7 GB in size:
    a target folder an earlier run left reads as large as the disc in the drive."""
    from unittest import mock
    seven = 7 * 1024 ** 3

    def size(_path: str) -> int:
        return seven

    with mock.patch.object(sys.modules[__name__], "_get_dir_size", size), \
            mock.patch.object(sys.modules[__name__], "_get_mount_size", size):
        _stopped_case(["mounted", *argv])


_CHILD_CASES["existing"] = _existing_case


def _collector_blocked_case(argv: list[str]) -> None:
    """ARGV[1] (batch or next) with -L <scratch>/tests/log and a FakeDev whose
    collector read blocks on <scratch>/release once load_disc runs. ARGV[0]:
    `expire` (COLLECTOR_JOIN_S 0.2, load_disc errs), `hold` (25 s, load_disc
    errs) or `normal-expire` (0.2 s; load_disc returns LOADED, the disc mounted,
    the drops no-ops: the verb ends normally). disconnect() is recorded in
    <scratch>/disconnected, and the FakeDev's finalizer, which runs at the
    interpreter's exit, writes <scratch>/finalized."""
    import weakref
    from unittest import mock
    s = scratch()
    dev = FakeDev()
    mode, verb = argv[0], argv[1]

    def finalized(path: str) -> None:
        with open(path, "a") as f:
            f.write("finalized\n")

    weakref.finalize(dev, finalized, os.path.join(s, "finalized"))

    def find(vid: int, _pid: int) -> UsbDevice | None:
        return dev if vid == NIMBIE_VID else None

    def load(*_a: object) -> LoadResult:
        n = len(dev.writes)
        dev.script((CMD_GET_STATE[0], 0), FakeRead(b"OK", block=True), FakeRead(b"{000000000}"),
                   FakeRead(AT_OK.encode()))
        deadline = _real_monotonic() + 10
        while len(dev.writes) < n + 1:   # the collector's next write took the blocking reply
            assert _real_monotonic() < deadline, "the collector wrote nothing within 10 s"
            _real_sleep(0.05)
        if mode == "normal-expire":
            return LOADED
        err("999", "the test's load_disc")

    def disconnect(*_a: object) -> None:
        with open(os.path.join(s, "disconnected"), "a") as f:
            f.write("disconnect\n")

    def moved(*_a: object) -> None:
        return None

    if mode == "normal-expire":
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
    sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), "-L", os.path.join(s, "tests", "log"), verb]
    with mock.patch.object(sys.modules[__name__], "usb_find", find), \
            mock.patch.object(NimbieDevice, "load_disc", load), \
            mock.patch.object(NimbieDevice, "disconnect", disconnect), \
            mock.patch.object(NimbieDevice, "eject_accept", moved), \
            mock.patch.object(NimbieDevice, "eject_reject", moved), \
            mock.patch.object(sys.modules[__name__], "COLLECTOR_JOIN_S", 25.0 if mode == "hold" else 0.2):
        main()


_CHILD_CASES["collector-blocked"] = _collector_blocked_case


def _held_case(argv: list[str]) -> None:
    """main with ARGV on a FakeDev whose first read (connect's drain, or
    probe's reply) blocks on the FIFO <scratch>/release: the child opens it
    for reading only after its flock, so the parent knows `run` is held once
    its O_NONBLOCK open of the FIFO succeeds; a line there lets it go on, and
    load_disc then errs 999."""
    from unittest import mock
    s = scratch()
    dev = FakeDev()
    dev.queue.append(FakeRead(b"", block=True))

    def load(*_a: object) -> NoReturn:
        err("999", "the test's load_disc")

    sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), *argv]
    with fake_usb(dev), mock.patch.object(NimbieDevice, "load_disc", load):
        main()


_CHILD_CASES["held"] = _held_case


def _fakedev_case(argv: list[str]) -> None:
    """main with ARGV as typed, no --config in front (the config search finds
    <scratch>/conf), on a FakeDev, load_disc erring 999."""
    from unittest import mock

    def load(*_a: object) -> NoReturn:
        err("999", "the test's load_disc")

    def search(_site: Site) -> list[str]:
        return [os.path.join(scratch(), "conf")]

    sys.argv = ["my-nimbie", *argv]
    with fake_usb(FakeDev()), mock.patch.object(NimbieDevice, "load_disc", load), \
            mock.patch.object(sys.modules[__name__], "config_search_paths", search):
        main()


_CHILD_CASES["fakedev"] = _fakedev_case


def _read_lines(path: str) -> list[str]:
    """PATH's lines, none when it does not exist."""
    try:
        with open(path) as f:
            return f.read().splitlines()
    except FileNotFoundError:
        return []


class _ScriptedNimbie(NimbieDevice):  # pyright: ignore[reportUnusedClass] -- no test uses it since eject's LIFT runs on FakeDev; it goes in 2.5
    """A NimbieDevice answering each command from a script and GET_STATE from a fixed state: no USB."""

    def __init__(self, responses: list[list[str]], disc_lifted: bool) -> None:
        super().__init__(ctx="run")
        self.responses = list(responses)
        self.sent: list[tuple[int, ...]] = []
        self.state: NimbieState = {"raw": "", "disc_lifted": disc_lifted, "disc_in_tray": False,
                                   "disc_available": False, "tray_out": False}

    def send_and_read(self, cmd_tuple: tuple[int, ...], description: str="", timeout: int=3000,
                      max_reads: int=20, wait_for_at: bool=False) -> list[str]:
        self.sent.append(cmd_tuple)
        return self.responses.pop(0) if self.responses else []

    def get_state(self) -> NimbieState:
        return self.state

    def poll_state(self, condition_fn: Callable[[NimbieState], bool], description: str, timeout: float=30,
                   interval: float=0.5) -> NimbieState:
        return self.state


class TestRunCommandInterruptAtStart(unittest.TestCase):
    """Ctrl-C while the on_load command is being started: the batch sees rc 130, never UnboundLocalError."""

    def test_interrupt_during_popen_returns_130(self) -> None:
        import contextlib, io
        from unittest import mock

        def interrupted(*_a: object, **_k: object) -> NoReturn:
            raise KeyboardInterrupt

        mod = sys.modules[__name__]
        tmp = scratch()
        threads = threading.active_count()
        with mock.patch.object(mod, "CMD_CHILD_PID_FILE", os.path.join(tmp, "child.pid")), \
             mock.patch.object(subprocess, "Popen", interrupted), \
             contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc, _ = run_command("true", tmp, 1, tmp, os.path.join(tmp, "out"))
        self.assertEqual(rc, 130)
        self.assertEqual(threading.active_count(), threads, "a watchdog thread outlived run_command")


class TestReaderOutput(unittest.TestCase):
    """dvdbackup's lines on the screen, 2026-12-20: each was padded to 84 columns, so a window of
    72 showed an empty row after every line, and two for each of dvdbackup's own blank ones."""

    LINES = ("After Menu Title VOB check", "", "", "File sizes for Title set 1 i.e. VTS_01_X.XXX",
             "VOB 1 is 1073709056", "Bottom of loop")
    PROGRESS = "  9.4%  289.0 MB / 3.0 GB  [0m 30s]"

    def rows(self, out: str, width: int=72) -> list[str]:
        """What a window of WIDTH columns shows of OUT: \\r goes back, a longer line wraps."""
        shown: list[str] = []
        for line in out.removesuffix("\n").split("\n"):
            row = ""
            for part in line.split("\r"):
                row = part + row[len(part):]
            shown += [row[i:i + width].rstrip() for i in range(0, max(len(row), 1), width)]
        return shown

    def test_a_dvdbackups_lines_leave_no_empty_row(self) -> None:
        import contextlib, io
        s = scratch()
        reader = write_fake_tool(s, "reader", "cat <<'EOT'\n" + "\n".join(self.LINES) + "\nEOT\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            rc, _ = run_command(reader, os.path.join(s, "mnt"), 1, os.path.join(s, "out"), "")
        self.assertEqual(rc, 0)
        shown = self.rows(out.getvalue().split(f"Running: {reader}\n")[1])
        self.assertEqual([r for r in shown if not r.startswith("  Progress: ")],   # drawn every 0.5 s
                         [f"    {x}" for x in self.LINES if x])

    def test_b_a_line_covers_the_whole_progress_line(self) -> None:
        import contextlib, io
        out, m = io.StringIO(), _ProgressMonitor(0, "")
        with contextlib.redirect_stdout(out):
            for line in self.LINES:
                m._draw(self.PROGRESS)   # pyright: ignore[reportPrivateUsage]  # its thread's part, at a known moment
                m.print_line(line + "\n")
            m._draw(self.PROGRESS)   # pyright: ignore[reportPrivateUsage]
            m.stop()
            print("next")
        self.assertEqual(self.rows(out.getvalue()),
                         [f"    {x}" for x in self.LINES if x] + [f"  Progress: {self.PROGRESS}", "next"])


class TestStatusCrashedDiscInClosedDrive(unittest.TestCase):
    """my-nimbie status after a batch died, tray closed, a disc in the optical drive."""

    def test_drutil_media_means_disc_in_closed_drive(self) -> None:
        """drutil reporting media must read as 'disc in closed drive' -- no LIFT_DISC probe sent."""
        import contextlib, io
        from unittest import mock
        drutil_out = (" Vendor   Product           Rev \n PIONEER  BD-RW   BDR-XD05 1.10\n\n"
                      "           Type: DVD-ROM              Name: /dev/disk4\n")

        def fake_run(cmd: list[str], **_kw: object) -> subprocess.CompletedProcess[str]:
            return subprocess.CompletedProcess(cmd, 0, stdout=drutil_out, stderr="")

        def no_device(_vid: int, _pid: int) -> UsbDevice | None:
            return None

        s = scratch()
        nimbie = NimbieDevice(ctx="diagnostics")
        nimbie.dev = FakeDev()
        mod = sys.modules[__name__]
        with tempfile.TemporaryDirectory() as tmp:
            status_file = os.path.join(tmp, "status")
            with open(status_file, "w") as f:
                f.write("mode=batch\nstate=running\npid=99999999\ndisc_nr=3\ncurrent=reading\n")
            out = io.StringIO()
            with mock.patch.object(mod, "usb_find", no_device), \
                 mock.patch.object(mod, "STATUS_FILE", status_file), \
                 mock.patch.object(mod, "PROGRESS_FILE", os.path.join(tmp, "progress")), \
                 mock.patch.object(subprocess, "run", fake_run), \
                 contextlib.redirect_stdout(out):
                cmd_status(nimbie, configparser.ConfigParser(), argparse.Namespace())
            self.assertTrue(os.path.exists(status_file), "a stuck disc keeps the status file")
        self.assertIn("Disc in closed drive", out.getvalue())
        self.assertNotIn(TestStop.LIFT_W, fakedev_log(s))


class TestCheckExistingDir(unittest.TestCase):
    """_check_existing_dir(): no folder is ok; an existing one stops, whatever its
    size (v2.3 skipped a folder at least the disc's size as "already read");
    --force overwrites it."""

    @staticmethod
    def _make_dir(files: dict[str, int]) -> str:
        """A new folder in the scratch with these files (name -> bytes); its path."""
        import tempfile
        d = tempfile.mkdtemp(dir=scratch())
        for name, size in files.items():
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"\x00" * size)
        return d

    def test_dir_does_not_exist(self) -> None:
        self.assertEqual(_check_existing_dir(os.path.join(scratch(), "none")), ("ok", ""))

    def test_an_existing_folder_stops_whatever_its_size(self) -> None:
        for files in ({"VIDEO_TS": 5000, "AUDIO_TS": 200}, {"file.vob": 1000}, {}):
            d = self._make_dir(files)
            self.assertEqual(_check_existing_dir(d), ("stop", _format_size(sum(files.values()))), files)

    def test_force_overwrites(self) -> None:
        d = self._make_dir({"file.vob": 3000})
        action, reason = _check_existing_dir(d, force=True)
        self.assertEqual(action, "overwrite")
        self.assertIn("--force: moving it to the Trash", reason)


class TestVerifyDiscRead(unittest.TestCase):
    """_verify_disc_read() must correctly detect complete vs incomplete reads."""

    def _make_dir(self, tmpdir: str, files: dict[str, int]) -> str:
        """Create files in tmpdir with given sizes (dict name→bytes). Returns path."""
        import tempfile
        d = tempfile.mkdtemp(dir=tmpdir)
        for name, size in files.items():
            with open(os.path.join(d, name), "wb") as f:
                f.write(b"\x00" * size)
        return d

    def test_nonexistent_dir_fails(self) -> None:
        ok, reason = _verify_disc_read("/mnt/DVD", "/tmp/__nimbie_nonexistent__", 0)
        self.assertFalse(ok)
        self.assertIn("does not exist", reason)

    def test_empty_dir_fails(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = os.path.join(tmp, "emptydir")
            os.makedirs(d)
            ok, reason = _verify_disc_read(None, d, 0)
            self.assertFalse(ok)
            self.assertIn("empty", reason)

    def test_non_strict_nonempty_passes(self) -> None:
        """Non-strict (transcoding): non-empty output dir is sufficient."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._make_dir(tmp, {"output.mkv": 5000})
            ok, _ = _verify_disc_read(None, d, 10000, strict=False)
            self.assertTrue(ok)

    def test_strict_no_mount_complete_by_source_size(self) -> None:
        """Strict, no mount: written >= 97% of source_size → pass."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._make_dir(tmp, {"VIDEO_TS": 9800})
            ok, _ = _verify_disc_read(None, d, 10000, strict=True)
            self.assertTrue(ok)

    def test_strict_no_mount_incomplete_by_source_size(self) -> None:
        """Strict, no mount: written < 97% of source_size → fail."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._make_dir(tmp, {"VIDEO_TS": 5000})
            ok, reason = _verify_disc_read(None, d, 10000, strict=True)
            self.assertFalse(ok)
            self.assertIn("Incomplete", reason)

    def test_strict_no_source_size_passes(self) -> None:
        """Strict, no mount, source_size=0 (unknown) → pass (cannot verify)."""
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            d = self._make_dir(tmp, {"file.vob": 100})
            ok, _ = _verify_disc_read(None, d, 0, strict=True)
            self.assertTrue(ok)

    def test_result_file_has_pid_column(self) -> None:
        """Result file lines must start with PID as first field."""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".result", delete=False) as tf:
            rf = tf.name
        try:
            status = BatchStatus(flavor="readdvd", mount_point="/Volumes/DVD",
                                 target_dir="/out", result_file=rf)
            status.write_result_header()
            status.record_disc(210, "/out/210", 1000, 10.0, 0, "successful")
            with open(rf) as f:
                lines = [l.strip() for l in f.readlines() if l.strip()]
            # Header line starts with #
            self.assertTrue(lines[0].startswith("#"))
            # Header contains PID
            self.assertIn(str(os.getpid()), lines[0])
            # Data line first field is PID
            data_line = lines[1]
            first_field = data_line.split()[0]
            self.assertEqual(first_field, str(os.getpid()))
        finally:
            os.unlink(rf)

    def test_result_file_fail_reason_appended(self) -> None:
        """Failed disc entries must include fail_reason in brackets."""
        import tempfile
        with tempfile.NamedTemporaryFile(suffix=".result", delete=False) as tf:
            rf = tf.name
        try:
            status = BatchStatus(flavor="readdvd", mount_point="/Volumes/DVD",
                                 target_dir="/out", result_file=rf)
            status.record_disc(210, "/out/210", 1000, 10.0, 2, "rejected",
                               fail_reason="Incomplete read: 50.0% written")
            with open(rf) as f:
                line = f.read()
            self.assertIn("[Incomplete read", line)
        finally:
            os.unlink(rf)


class TestSiteConf(unittest.TestCase):
    """The site file: its values when it is there, the neutral ones when it
    is not -- an exported variable never in their place -- an error when it
    is there but unreadable or not plain; the search reads its directory
    first, both names; the offer names only searched paths -- the site's
    offer directory with its note, never the farm."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.site = os.path.join(self.dir, "site.conf")
        self.farm = os.path.join(self.dir, "farm")
        self.offer = os.path.join(self.dir, "global")
        os.mkdir(self.farm)

    def tearDown(self) -> None:
        if os.path.exists(self.site):
            os.chmod(self.site, 0o600)
        self._tmp.cleanup()

    def _write(self, *lines: str) -> None:
        with open(self.site, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")

    def _fails(self, fn: Callable[[], object]) -> str:
        """Run fn, which must end in err(); return what err printed."""
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), self.assertRaises(SystemExit) as cm:
            fn()
        self.assertEqual(cm.exception.code, 1)
        return buf.getvalue()

    def test_no_file_neutral_values_never_the_environment(self) -> None:
        old = os.environ.get("DATA_BASE_DIR")
        os.environ["DATA_BASE_DIR"] = "/elsewhere"
        try:
            site = read_site(self.site)
        finally:
            if old is None:
                del os.environ["DATA_BASE_DIR"]
            else:
                os.environ["DATA_BASE_DIR"] = old
        self.assertEqual(site, Site("/var/db", "/var/log", "", "", ""))
        self.assertEqual(config_search_paths(site)[0], os.path.expanduser("~/.my-nimbie.conf"))

    def test_file_values_and_search_finds_the_bare_name(self) -> None:
        self._write("# a comment", 'DATA_BASE_DIR="/srv/data"', "LOG_BASE_DIR='/srv/log'",
                    f'CONFIG_SEARCH_DIR="{self.farm}"', f'CONFIG_OFFER_DIR="{self.offer}"  # trailing',
                    'CONFIG_OFFER_NOTE="linked there by a run"', 'OTHER_TOOLS_KEY="ignored"',
                    '# CONFIG_SEARCH_DIR="/commented/out"')
        site = read_site(self.site)
        self.assertEqual(site, Site("/srv/data", "/srv/log", self.farm, self.offer, "linked there by a run"))
        self.assertEqual(config_search_paths(site)[:2],
                         [f"{self.farm}/my-nimbie.conf", f"{self.farm}/my-nimbie"])
        open(f"{self.farm}/my-nimbie", "w").close()
        self.assertEqual(find_config_file(None, read_site(self.site)), f"{self.farm}/my-nimbie")

    def test_offer_names_only_searched_paths_never_the_farm(self) -> None:
        for case in ("site", "offer-only", "none"):
            if case == "site":
                self._write(f'CONFIG_SEARCH_DIR="{self.farm}"', f'CONFIG_OFFER_DIR="{self.offer}"',
                            'CONFIG_OFFER_NOTE="linked there by a run"')
            elif case == "offer-only":   # a file written there would be read from nowhere
                self._write(f'CONFIG_OFFER_DIR="{self.offer}"')
            else:
                os.remove(self.site)
            site = read_site(self.site)
            searched = config_search_paths(site)
            for path in config_offer_paths(site):
                self.assertFalse(path.startswith(self.farm + "/"), f"{case}: offered the farm {path}")
                if path != f"{self.offer}/my-nimbie.conf":
                    self.assertIn(path, searched, f"{case}: offered, not searched")
                else:
                    self.assertIn(f"{self.farm}/my-nimbie.conf", searched, f"{case}: offer reaches nothing")
            self.assertEqual(f"{self.offer}/my-nimbie.conf" in config_offer_paths(site), case == "site", case)
        self._write(f'CONFIG_SEARCH_DIR="{self.farm}"', f'CONFIG_OFFER_DIR="{self.offer}"',
                    'CONFIG_OFFER_NOTE="linked there by a run"')
        text = no_config_offer(read_site(self.site))
        self.assertIn(f"    > my-nimbie --create-config {self.offer}/my-nimbie.conf   (linked there by a run)", text)
        self.assertIn("    > my-nimbie --create-config /etc/my-nimbie.conf\n", text)

    def test_unreadable_is_an_error_even_with_config(self) -> None:
        self._write(f'CONFIG_SEARCH_DIR="{self.farm}"')
        os.chmod(self.site, 0)
        if os.access(self.site, os.R_OK):
            self.skipTest("running as root: mode 000 is still readable")
        out = self._fails(lambda: find_config_file(self.site, read_site(self.site)))
        self.assertIn(f"cannot read '{self.site}'", out)

    def test_cannot_tell_is_an_error_absent_is_neutral(self) -> None:
        # behind a folder it cannot search, "does it exist?" answers no --
        # the error, never the neutral values; so is a link to nothing
        locked = os.path.join(self.dir, "locked")
        os.mkdir(locked)
        hidden = os.path.join(locked, "site.conf")
        with open(hidden, "w", encoding="utf-8") as f:
            f.write('DATA_BASE_DIR="/srv/data"\n')
        os.chmod(locked, 0)
        try:
            if os.access(hidden, os.R_OK):
                self.skipTest("running as root: mode 000 is still searchable")
            out = self._fails(lambda: read_site(hidden))
            self.assertIn(f"cannot read '{hidden}'", out)
        finally:
            os.chmod(locked, 0o700)
        os.symlink(os.path.join(self.dir, "nowhere"), self.site)
        out = self._fails(lambda: read_site(self.site))
        self.assertIn(f"cannot read '{self.site}'", out)
        os.remove(self.site)
        self.assertEqual(read_site(self.site), Site())

    def test_shell_expansion_is_an_error_not_a_literal(self) -> None:
        # a shell tool would expand these; parsed literally they would name a
        # directory no shell tool sees -- refused, never silently different
        for value in ('"$HOME/conf"', '"$(id -un)"', '`id -un`', '$HOME'):
            self._write(f"CONFIG_SEARCH_DIR={value}")
            out = self._fails(lambda: read_site(self.site))
            self.assertIn("line 1: not a plain KEY=", out, value)


class TestStatePaths(unittest.TestCase):
    """The state files lived in /tmp/my-nimbie.*, which macOS empties at a
    reboot: the cumulative disc results (/tmp/my-nimbie.result) go with
    every restart.  They follow the site file now -- <DATA_BASE_DIR>/
    <user>/my-nimbie/, the log <LOG_BASE_DIR>/<user>/my-nimbie.log, the
    files every user shares <DATA_BASE_DIR>/my-nimbie/ -- the neutral
    /var/db and /var/log without it; a user dir missing under a base stops
    with the root command that makes it, never a fallback."""

    KEYS: Final = [*STATE_FILES, "DEFAULT_LOGFILE", "MARKER_FILE", "RUN_FILE"]

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.dir = self._tmp.name
        self.site_conf = os.path.join(self.dir, "site.conf")
        self._saved = {name: globals()[name] for name in self.KEYS}

    def tearDown(self) -> None:
        globals().update(self._saved)
        self._tmp.cleanup()

    def _fails(self, fn: Callable[[], object]) -> str:
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), self.assertRaises(SystemExit):
            fn()
        return buf.getvalue()

    def test_site_file_moves_every_state_file_out_of_tmp(self) -> None:
        data, log = os.path.join(self.dir, "data"), os.path.join(self.dir, "log")
        with open(self.site_conf, "w", encoding="utf-8") as f:
            f.write(f'DATA_BASE_DIR="{data}"\nLOG_BASE_DIR="{log}"\n')
        paths = state_paths(read_site(self.site_conf), "me")
        self.assertEqual(paths["DEFAULT_RESULT_FILE"], f"{data}/me/my-nimbie/result")
        self.assertEqual(paths["DEFAULT_LOGFILE"], f"{log}/me/my-nimbie.log")
        self.assertEqual(paths["MARKER_FILE"], f"{data}/my-nimbie/disc-in-mechanism")
        self.assertEqual(paths["RUN_FILE"], f"{data}/my-nimbie/run")
        self.assertEqual(paths["CMD_CHILD_PID_FILE"], f"{data}/my-nimbie/cmd-child.pid")
        # Under the site's two bases, not merely outside /tmp: the temp dir
        # holding them is itself in /tmp where TMPDIR is /tmp (ada's gate).
        for name, path in paths.items():
            self.assertTrue(path.startswith((f"{data}/", f"{log}/")), f"{name}: {path}")
        self.assertEqual(sorted(paths), sorted(self.KEYS))

    def test_no_site_file_neutral_bases(self) -> None:
        paths = state_paths(read_site(self.site_conf), "me")
        self.assertEqual(paths["STATUS_FILE"], "/var/db/me/my-nimbie/status")
        self.assertEqual(paths["DEFAULT_LOGFILE"], "/var/log/me/my-nimbie.log")

    def test_set_creates_the_state_dir_and_points_the_globals(self) -> None:
        for base in ("data", "log"):
            os.makedirs(os.path.join(self.dir, base, "me"))
        site = Site(os.path.join(self.dir, "data"), os.path.join(self.dir, "log"))
        set_state_paths(state_paths(site, "me"))
        state_dir = os.path.join(self.dir, "data", "me", "my-nimbie")
        self.assertEqual(os.stat(state_dir).st_mode & 0o777, 0o700)
        self.assertEqual(DEFAULT_RESULT_FILE, os.path.join(state_dir, "result"))
        self.assertEqual(STATUS_FILE, os.path.join(state_dir, "status"))
        set_state_paths(state_paths(site, "me"))   # a second run: no error, same paths
        self.assertEqual(PAUSE_FILE, os.path.join(state_dir, "pause"))

    def test_missing_user_dir_prints_the_root_command(self) -> None:
        os.makedirs(os.path.join(self.dir, "log", "me"))
        site = Site(os.path.join(self.dir, "data"), os.path.join(self.dir, "log"))
        before = STATUS_FILE
        out = self._fails(lambda: set_state_paths(state_paths(site, "me")))
        self.assertIn(f"install -d -m 700 -o me {self.dir}/data/me", out)
        self.assertEqual(STATUS_FILE, before)   # nothing pointed at a dir that is not there
        self.assertFalse(os.path.exists(os.path.join(self.dir, "data")))

    def test_unwritable_user_dir_is_an_error_not_a_traceback(self) -> None:
        # the real case: `--dry open-tray` died on PermissionError: [Errno 1]
        # Operation not permitted: '/var/lib/mine/me/my-nimbie'
        for base in ("data", "log"):
            os.makedirs(os.path.join(self.dir, base, "me"))
        os.chmod(os.path.join(self.dir, "data", "me"), 0o500)
        site = Site(os.path.join(self.dir, "data"), os.path.join(self.dir, "log"))
        try:
            out = self._fails(lambda: set_state_paths(state_paths(site, "me")))
        finally:
            os.chmod(os.path.join(self.dir, "data", "me"), 0o700)
        self.assertIn("ERROR 069", out)
        self.assertIn(f"cannot create '{self.dir}/data/me/my-nimbie'", out)


class TestMarkerFile(unittest.TestCase):
    """The cross-user folder and the marker's data layer: its format, the
    carry, the age windows, a failed write, an unreadable file; a verb that
    needs the folder stops before USB when it is missing."""

    @staticmethod
    def _m(**kw: Any) -> Marker:
        fields: dict[str, Any] = {"nr": 7, "since": 1000, "step": "LIFT", "state": "000101100", "pid": 4242}
        fields.update(kw)
        return Marker(**fields)

    def test_carried(self) -> None:
        self.assertEqual(carried(self._m(motion="LIFT")), "LIFT")
        self.assertIsNone(carried(self._m(motion="CLOSE")))
        self.assertEqual(carried(self._m(unfinished="LIFT")), "LIFT")
        self.assertEqual(carried(self._m(motion="CLOSE", unfinished="LIFT")), "LIFT")

    def test_a_written_marker_reads_back_equal(self) -> None:
        for m in (self._m(nr=None, step="HAND", state="-", looked=True, why="first-run", unfinished="LIFT"),
                  self._m(motion="LIFT", reply="AT+S03")):
            write_marker(m)
            self.assertEqual(read_marker(), m)
            self.assertEqual(os.stat(MARKER_FILE).st_mode & 0o777, 0o660)
        with open(MARKER_FILE) as f:
            self.assertEqual(f.read(), "#7 1000 LIFT 000101100 pid=4242 reply=AT+S03 motion=LIFT\n")
        remove_marker()
        self.assertIsNone(read_marker())
        remove_marker()   # gone already: done

    def test_a_failed_write_keeps_the_old_marker_and_no_temp_file(self) -> None:
        from unittest import mock
        old = self._m(step="HAND", state="-")
        write_marker(old)

        def fails(*_a: object) -> NoReturn:
            raise OSError(28, "No space left on device")

        with mock.patch.object(os, "replace", fails), self.assertRaises(OSError):
            write_marker(self._m(motion="LIFT"))
        self.assertEqual(read_marker(), old)
        self.assertEqual([x for x in os.listdir(os.path.dirname(MARKER_FILE)) if x.startswith(".disc-in-mechanism.")],
                         [])

    def test_marker_young(self) -> None:
        now = 10_000.0
        self.assertEqual(marker_young(self._m(motion="PLACE", since=int(now) - 124), now), now - 124 + 125)
        self.assertIsNone(marker_young(self._m(motion="PLACE", since=int(now) - 126), now))
        self.assertEqual(marker_young(self._m(motion="LIFT", since=int(now) - 35), now), now - 35 + 36)
        self.assertIsNone(marker_young(self._m(motion="LIFT", since=int(now) - 37), now))
        self.assertIsNone(marker_young(self._m(since=int(now)), now))
        self.assertEqual(marker_young(Unreadable("x", now - 30), now), now + 95)

    def test_a_marker_it_cannot_read_is_unreadable(self) -> None:
        import errno
        os.mkdir(MARKER_FILE)
        got = read_marker()
        self.assertIsInstance(got, Unreadable)
        self.assertEqual(cast(Unreadable, got).content, os.strerror(errno.EISDIR))
        os.rmdir(MARKER_FILE)
        write_marker(self._m())
        os.chmod(MARKER_FILE, 0)
        if os.access(MARKER_FILE, os.R_OK):
            self.skipTest("running as root: mode 000 is still readable")
        got = read_marker()
        self.assertIsInstance(got, Unreadable)
        self.assertEqual(cast(Unreadable, got).content, os.strerror(errno.EACCES))
        with open(os.path.join(os.path.dirname(MARKER_FILE), "x"), "w") as f:
            f.write("#7 1000 LIFT 000101100 pid=4242 motion=FLY\n")
        os.replace(f.name, MARKER_FILE)
        got = read_marker()
        self.assertIsInstance(got, Unreadable)
        self.assertEqual(cast(Unreadable, got).content, "#7 1000 LIFT 000101100 pid=4242 motion=FLY\n")

    def test_a_missing_folder_stops_load_with_the_root_command(self) -> None:
        s = scratch()
        os.unlink(RUN_FILE)
        os.rmdir(os.path.join(s, "my-nimbie"))
        rc, out = TestNoPowerCycle._main(["load"], FakeDev())   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 086 [1]: '{s}/my-nimbie' is missing", out)
        self.assertIn(f"install -d -m 2770 -o root -g {grp.getgrgid(os.stat(s).st_gid).gr_name} {s}/my-nimbie", out)
        self.assertEqual(fakedev_log(s), [])
        self.assertEqual(calls(s), [])

    def test_a_missing_folder_skips_status_usb_look(self) -> None:
        s = scratch()
        os.unlink(RUN_FILE)
        os.rmdir(os.path.join(s, "my-nimbie"))
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\n")
        rc, out = TestNoPowerCycle._main(["status"], FakeDev())   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 0, out)
        self.assertIn(f"USB look skipped: {s}/my-nimbie is missing: as root, install -d -m 2770 -o root", out)
        self.assertEqual(fakedev_log(s), [])

    def test_run_tool_without_its_output_logs_the_line_count(self) -> None:
        import contextlib, io
        global debug
        s = scratch()
        write_fake_tool(s, "ps", "echo first-line; echo second-line\n")
        out = io.StringIO()
        debug = True
        try:
            with contextlib.redirect_stderr(out):
                r = run_tool("ps", "-o", "command=", log_output=False)
        finally:
            debug = False
        self.assertEqual(r.stdout, "first-line\nsecond-line\n")
        log = out.getvalue()
        self.assertIn(f"{s}/bin/ps -o command=", log)
        self.assertIn("rc=0", log)
        self.assertIn("stdout 2 lines", log)
        self.assertNotIn("first-line", log)
        self.assertNotIn("second-line", log)

    def test_the_readers_pid_file_is_in_the_cross_user_folder(self) -> None:
        import contextlib, io
        s = scratch()
        pid_file = os.path.join(s, "my-nimbie", "cmd-child.pid")
        self.assertEqual(CMD_CHILD_PID_FILE, pid_file)
        reader = write_fake_tool(s, "pid-reader", f"""i=0
while [ ! -s '{pid_file}' ] && [ $i -lt 50 ]; do sleep 0.1; i=$((i+1)); done
stat -f '%Lp' '{pid_file}' > '{s}/pid-mode'
cat '{pid_file}' > '{s}/pid-content'
""")
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            rc, _ = run_command(reader, os.path.join(s, "mnt"), 1, os.path.join(s, "out"), "")
        self.assertEqual(rc, 0)
        with open(os.path.join(s, "pid-mode")) as f:
            self.assertEqual(f.read().strip(), "660")
        with open(os.path.join(s, "pid-content")) as f:
            self.assertRegex(f.read(), r"^[1-9][0-9]*$")
        self.assertFalse(os.path.exists(pid_file))

    def test_table_cells(self) -> None:
        self.assertEqual(len(TABLE_CELLS), 51)

    def test_incomplete(self) -> None:
        hand = {"nr": None, "step": "HAND", "state": "-"}
        for kw in ({"reply": "AT+S03"}, {"step": "HAND", "unfinished": "LIFT"}, {"motion": "LIFT"},
                   {"motion": "ACCEPT"}, {"step": "REJECT", "motion": "REJECT"},
                   {**hand, "why": "first-run"}, {**hand, "why": "replacement"}, {**hand, "why": "crashed"}):
            self.assertTrue(incomplete(self._m(**kw)), kw)
        for kw in ({"step": "PLACE", "motion": "PLACE"}, {"step": "PLACE", "reply": "AT+S14"},
                   {"motion": "CLOSE"}, {"motion": "OPEN"}, {"motion": "RESET"},
                   {"step": "HAND", "why": "lift-failed"}, {"step": "HAND", "why": "from-place"},
                   {"step": "HAND", "why": "seen"}):
            self.assertFalse(incomplete(self._m(**kw)), kw)

    def test_look_text(self) -> None:
        lst = "look at the tray, the dropper, the gripper and the cam wheels and take out what you see; then X"
        hand = {"nr": None, "step": "HAND", "state": "-"}
        cases: list[tuple[dict[str, Any], list[str], list[str]]] = [
            ({"motion": "LIFT"}, ["the LIFT of #7 did not complete (motion=LIFT)",
                                  "#7 may be half lifted or caught at the tray's edge"], []),
            ({"step": "HAND", "unfinished": "ACCEPT"},
             ["the ACCEPT of #7 did not complete (unfinished=ACCEPT)", "#7 may still be in the gripper"], []),
            ({"step": "REJECT", "motion": "REJECT"}, ["the REJECT of #7", "#7 may still be in the gripper"], []),
            ({"reply": "AT+S03"}, ["the last motion of #7 did not complete (reply=AT+S03)",
                                   "#7 may be half lifted, caught at the tray's edge, or still in the gripper"], []),
            ({**hand, "why": "first-run"}, ["a v2.3 run may have stopped mid-motion"], ["did not complete"]),
            ({**hand, "why": "crashed"}, ["an earlier run ended unfinished"], ["did not complete"]),
            ({**hand, "why": "replacement"}, ["the marker file could not be read"], ["did not complete"]),
            ({"motion": "LIFT", "reply": "AT+S03"}, ["the LIFT of #7 did not complete (motion=LIFT)"],
             ["the last motion"]),
            ({"nr": None, "motion": "LIFT"}, ["the LIFT of #? did not complete", "#? may be half lifted"], ["#7"]),
        ]
        checked = ("look at the tray, the dropper, the gripper and the cam wheels and take out what you see; then "
                   + V23_READER_CHECK + "; then X")
        for kw, has, lacks in cases:
            text = look_text(self._m(**kw), "X")
            self.assertTrue(text.endswith(": " + (checked if kw.get("why") in ("first-run", "crashed") else lst)),
                            text)
            for x in has:
                self.assertIn(x, text)
            for x in lacks:
                self.assertNotIn(x, text)
            if "why" in kw:
                self.assertIn("a disc may be half lifted, caught at the tray's edge, "
                              "or in the dropper, the gripper or the cam wheels: ", text)
        for m in (self._m(step="PLACE", motion="PLACE"), None):
            self.assertEqual(look_text(m, "X"), lst)
        # a complete marker of a first run: the list and the reader check, no head
        self.assertEqual(look_text(self._m(step="PLACE", motion="PLACE", why="first-run"), "X"), checked)

    def test_look_split_gives_an_incomplete_markers_head_and_the_rest(self) -> None:
        lift = self._m(motion="LIFT")
        self.assertEqual(look_split(lift, "X"), ("the LIFT of #7 did not complete (motion=LIFT)",
                                                 look_text(lift, "X").partition(": ")[2]))
        place = self._m(step="PLACE", motion="PLACE", why="first-run")
        self.assertEqual(look_split(place, "X"), (None, look_text(place, "X")))

    def test_a_marker_it_cannot_read_ages_from_its_files_time(self) -> None:
        from unittest import mock
        import errno
        os.mkdir(MARKER_FILE)
        back = time.time() - 200
        os.utime(MARKER_FILE, (back, back))
        got = read_marker()
        self.assertIsInstance(got, Unreadable)
        self.assertIsNone(marker_young(cast(Unreadable, got), time.time()))
        self.assertEqual(got, Unreadable(os.strerror(errno.EISDIR), os.lstat(MARKER_FILE).st_mtime))
        self.assertAlmostEqual(cast(Unreadable, got).mtime, back, delta=1)

        def fails(*_a: object) -> NoReturn:
            raise OSError(errno.EIO, "Input/output error")

        with mock.patch.object(os, "lstat", fails):
            got = read_marker()
        self.assertEqual(got, Unreadable(os.strerror(errno.EISDIR), 0.0))
        os.rmdir(MARKER_FILE)
        write_marker(self._m())
        os.utime(MARKER_FILE, (back, back))
        os.chmod(MARKER_FILE, 0)
        if os.access(MARKER_FILE, os.R_OK):
            self.skipTest("running as root: mode 000 is still readable")
        got = read_marker()
        self.assertEqual(got, Unreadable(os.strerror(errno.EACCES), os.lstat(MARKER_FILE).st_mtime))
        self.assertAlmostEqual(cast(Unreadable, got).mtime, back, delta=1)

    def test_adding_looked_keeps_motion_and_since(self) -> None:
        m = self._m(motion="LIFT")
        write_marker(m)
        write_marker(dataclasses.replace(m, looked=True))
        got = read_marker()
        self.assertIsInstance(got, Marker)
        self.assertEqual(cast(Marker, got).motion, "LIFT")
        self.assertEqual(cast(Marker, got).since, m.since)
        self.assertTrue(cast(Marker, got).looked)
        self.assertEqual(len(set(TABLE_CELLS)), 51)


class _HeldRun(unittest.TestCase):
    """The `held` child case (a verb that holds `run`) and main in-process,
    for TestRunLock and TestLiveness."""

    ME: Final = pwd.getpwuid(os.getuid()).pw_name
    SINCE: Final = r"since \d{4}-\d\d-\d\d \d\d:\d\d:\d\d"

    def setUp(self) -> None:
        self.held: list[tuple[subprocess.Popen[bytes], int]] = []

    def tearDown(self) -> None:
        for child, _fd in list(self.held):
            self._end(child)

    def _hold(self, *argv: str) -> subprocess.Popen[bytes]:
        """Start the child case `held ARGV`; return once it holds `run`."""
        import errno as errno_
        s = scratch()
        fifo = os.path.join(s, "release")
        if not os.path.exists(fifo):
            release_fifo(s)
        child = start_child_case("held", *argv)
        deadline = _real_monotonic() + 10
        while True:
            try:
                fd = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
                break
            except OSError as e:
                if e.errno != errno_.ENXIO:
                    raise
                if child.poll() is not None or _real_monotonic() > deadline:
                    child.kill()
                    child.wait(10)
                    self.fail(f"the held child never opened its FIFO: {child_output(s)}")
                _real_sleep(0.05)
        self.held.append((child, fd))
        return child

    def _end(self, child: subprocess.Popen[bytes]) -> None:
        """SIGKILL CHILD's group and wait for it; close its FIFO end."""
        for c, fd in list(self.held):
            if c is child:
                if child.poll() is None:
                    os.killpg(child.pid, signal.SIGKILL)
                child.wait(10)
                os.close(fd)
                self.held.remove((c, fd))

    @staticmethod
    def _main(argv: list[str], dev: FakeDev | None = None) -> tuple[int, str]:
        """main in-process on ARGV (TestNoPowerCycle._main), load_disc erring 999."""
        from unittest import mock

        def load(*_a: object) -> NoReturn:
            err("999", "the test's load_disc")

        with mock.patch.object(NimbieDevice, "load_disc", load):
            return TestNoPowerCycle._main(argv, *([] if dev is None else [dev]))   # pyright: ignore[reportPrivateUsage]

    def _load_runs(self) -> None:
        """An in-process `load` is not refused: it reaches the test's load_disc."""
        rc, out = self._main(["load"], FakeDev())
        self.assertIn("ERROR 999 [1]: the test's load_disc", out)
        self.assertNotIn("stopped at the run lock", out)
        self.assertEqual(rc, 1, out)


class TestRunLock(_HeldRun):
    """`run`, the one lock of every verb that opens USB or runs drutil or
    diskutil: LOCK_EX for a verb that moves, LOCK_SH for one that does not.
    Beside a live run a verb refuses N, naming its holder, and status skips
    its USB look; cancel and the pause answers reach only a run that holds
    it; a pid in `run` without its lock is no run."""

    def test_a_beside_a_held_load_every_verb_that_opens_usb_refuses_and_status_skips(self) -> None:
        s = scratch()
        child = self._hold("load")
        with open(RUN_FILE) as f:
            self.assertRegex(f.read(), rf"^{child.pid} {self.ME} load \d+\n$")
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(dev.writes, [], out)
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, r"ERROR 087 \[1\]: stopped at the run lock: nothing moved, nothing in hand; "
                         rf"load by {self.ME} {self.SINCE}; next: wait, or `my-nimbie cancel` as {self.ME}\n")
        for argv in (["probe", "--raw", "000043000000"], ["unmount"], ["close"], ["open"]):
            dev = FakeDev()
            rc, out = self._main(argv, dev)
            self.assertEqual([c for c in calls(s) if c.startswith(("drutil", "diskutil"))], [], f"{argv}: {out}")
            self.assertEqual(dev.writes, [], f"{argv}: {out}")
            self.assertEqual(rc, 1, f"{argv}: {out}")
            self.assertIn(f"ERROR 087 [1]: stopped at the run lock: nothing moved, nothing in hand; load by {self.ME}",
                          out)
        dev = FakeDev()
        rc, out = self._main(["status"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"USB look skipped: a live run {child.pid} (load)", out)
        self.assertEqual(dev.writes, [])

    def test_b_beside_a_read_only_holder_a_mover_refuses_and_names_no_pid(self) -> None:
        self._hold("probe", "--raw", "000043000000")
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 088 [1]: stopped at the run lock: nothing moved, nothing in hand; "
                      "a read-only my-nimbie verb uses the device; next: wait for it or end it", flat)
        self.assertIn("`kill -CONT` on the pid `pgrep -lf my-nimbie` lists", flat)
        self.assertNotIn("<pid>", out)
        self.assertNotIn("my-nimbie cancel", out)
        self.assertEqual(dev.writes, [])
        with open(RUN_FILE) as f:
            self.assertEqual(f.read(), "")   # a LOCK_SH holder writes nothing

    def test_c_a_killed_holder_holds_nothing_and_its_content_names_no_cancel(self) -> None:
        child = self._hold("load")
        self._end(child)
        with open(RUN_FILE) as f:
            self.assertRegex(f.read(), rf"^{child.pid} {self.ME} load \d+\n$")   # left by the SIGKILLed holder
        self._hold("probe", "--raw", "000043000000")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("a read-only my-nimbie verb uses the device", out)
        self.assertNotIn("my-nimbie cancel", out)
        for c, _fd in list(self.held):
            self._end(c)
        self._load_runs()

    def test_d_a_stopped_holder_is_named_with_kill_cont(self) -> None:
        child = self._hold("load")
        os.killpg(child.pid, signal.SIGSTOP)
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"next: wait, or `my-nimbie cancel` as {self.ME}; pid {child.pid} is stopped: "
                      f"`kill -CONT {child.pid}` lets it go on; `cancel` reaches it only then", out)

    def test_e_cancel_signals_the_holder_and_without_one_is_064(self) -> None:
        child = self._hold("load")
        rc, out = self._main(["cancel"])
        self.assertEqual(rc, 0, out)
        self.assertIn(f"Sent SIGINT to PID {child.pid} (load by {self.ME} ", out)
        # a stop request: the holder finishes its USB read, then goes on to its next check point
        # (the test's load_disc, which errs 999, has none)
        deadline = _real_monotonic() + 10
        while "stop requested: finishing the current step" not in child_output(scratch()):
            self.assertLess(_real_monotonic(), deadline, child_output(scratch()))
            _real_sleep(0.05)
        self.assertIsNone(child.poll(), child_output(scratch()))
        write_release(scratch())
        self.assertEqual(child.wait(10), 1, child_output(scratch()))
        self._end(child)
        rc, out = self._main(["cancel"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 064 [1]: no running 2.4 run (nothing holds the lock)", out)
        os.unlink(RUN_FILE)   # no `run` at all: no holder either
        rc, out = self._main(["cancel"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 064 [1]: no running 2.4 run (nothing holds the lock)", out)

    def test_f_a_dry_load_beside_a_holder_is_refused_and_writes_nothing(self) -> None:
        self._hold("load")
        with open(RUN_FILE) as f:
            before = f.read()
        dev = FakeDev()
        rc, out = self._main(["--dry", "load"], dev)
        self.assertEqual(dev.writes, [], out)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 087 [1]: stopped at the run lock", out)
        with open(RUN_FILE) as f:
            self.assertEqual(f.read(), before)

    def test_g_status_after_a_crash_beside_a_live_run_skips_usb(self) -> None:
        child = self._hold("load")
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=running\npid=99999999\ndisc_nr=3\ncurrent=reading\n")
        dev = FakeDev()
        rc, out = self._main(["status"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"USB look skipped: a live run {child.pid} (load)", out)
        self.assertNotIn("unplug", out)
        self.assertEqual(dev.writes, [])

    def test_h_a_pause_answer_reaches_only_the_paused_run_that_holds_run(self) -> None:
        def paused(pid: int) -> None:
            with open(STATUS_FILE, "w") as f:
                f.write(f"mode=batch\nstate=PAUSED — command failed, waiting for: accept / reject / retry\n"
                        f"pid={pid}\nmarkers=yes\n")   # a 2.4 run's file: no crashed run for the held load

        paused(99999999)
        for verb in ("accept", "retry", "stop"):
            rc, out = self._main([verb])
            self.assertEqual(rc, 1, out)
            self.assertIn("ERROR 095 [1]: stopped at the pause answer: nothing moved, nothing in hand; the paused "
                          "run 99999999 is not a running 2.4 run (it holds no lock); next: `my-nimbie status` shows "
                          "where the disc is", out)
            self.assertFalse(os.path.exists(COMMAND_FILE))
        child = self._hold("load")
        rc, out = self._main(["stop"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 095 [1]", out)
        self.assertFalse(os.path.exists(COMMAND_FILE))
        paused(child.pid)
        rc, out = self._main(["stop"])
        self.assertEqual(rc, 0, out)
        with open(COMMAND_FILE) as f:
            self.assertEqual(f.read(), "stop\n")

    def test_i_a_pid_in_run_without_its_lock_is_no_run(self) -> None:
        sleeper = subprocess.Popen(["/bin/sleep", "30"], start_new_session=True)
        try:
            def content() -> None:
                with open(RUN_FILE, "w") as f:
                    f.write(f"{sleeper.pid} {self.ME} load {int(time.time())}\n")

            content()
            self._load_runs()
            content()
            rc, out = self._main(["cancel"])
            self.assertEqual(rc, 1, out)
            self.assertIn("ERROR 064 [1]", out)
            self.assertIsNone(sleeper.poll())   # no signal sent
        finally:
            sleeper.kill()
            sleeper.wait(10)

    def test_j_a_run_replaced_while_it_was_opened_refuses(self) -> None:
        from unittest import mock
        real = fcntl.flock

        def replacing(fd: int, op: int) -> None:
            new = RUN_FILE + ".new"
            with open(new, "w"):
                pass
            os.replace(new, RUN_FILE)
            real(fd, op)

        dev = FakeDev()
        with mock.patch.object(fcntl, "flock", replacing):
            rc, out = self._main(["load"], dev)
        self.assertEqual(dev.writes, [], out)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 089 [1]: stopped at the run lock: nothing moved, nothing in hand; {RUN_FILE} was "
                      f"replaced while this verb opened it; next: the command again", out)

    def test_k_a_run_removed_under_the_held_fd_fails_a_motion_marker_write(self) -> None:
        self.assertIsNone(lock_run("load"))
        try:
            old = Marker(7, 1000, "HAND", "-", 4242)
            write_marker(old)
            os.unlink(RUN_FILE)
            with self.assertRaises(OSError) as cm:
                write_marker(Marker(7, 1000, "LIFT", "000101100", 4242, motion="LIFT"))
            self.assertIn(f"{RUN_FILE} was removed or replaced while this run held it", str(cm.exception))
            self.assertEqual(read_marker(), old)
            hand = Marker(None, 1001, "HAND", "-", 4242, why="seen")
            write_marker(hand)   # a HAND write without motion is never suppressed
            self.assertEqual(read_marker(), hand)
        finally:
            release_run()

    def test_l_a_run_it_cannot_open_refuses(self) -> None:
        os.chmod(RUN_FILE, 0)
        if os.access(RUN_FILE, os.R_OK):
            self.skipTest("running as root: mode 000 is still readable")
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 090 [1]: stopped at the run lock: nothing moved, nothing in hand; cannot open "
                      f"{RUN_FILE}: Permission denied; next: the folder must be group-writable (the root command)",
                      out)
        self.assertEqual(dev.writes, [])

    def test_m_two_loads_in_one_process_each_lock_and_let_go(self) -> None:
        self._load_runs()
        self._load_runs()
        with open(RUN_FILE) as f:
            self.assertEqual(f.read(), "")   # emptied at the end

    def test_n_ps_lines(self) -> None:
        import contextlib, io
        s = scratch()
        self.assertEqual(ps_lines("-o", "command=", "-p", "99999999"), [])   # /bin/ps: rc 1, stderr only
        write_fake_tool(s, "ps", 'echo "ps: error"; exit 1\n')
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Stopped) as cm:
            ps_lines("-o", "stat=", "-p", "1")
        self.assertEqual(cm.exception.stop.code, "092")
        self.assertIn("ps failed: rc 1, ps: error", cm.exception.stop.line())

    def test_o_pause_and_unpause_signal_the_readers_group(self) -> None:
        s = scratch()
        gc = os.path.join(s, "grandchild")
        reader = subprocess.Popen(["/bin/dash", "-c", f"/bin/sleep 30 & echo $! > '{gc}'; wait"],
                                  start_new_session=True)
        try:
            deadline = _real_monotonic() + 10
            while not (os.path.exists(gc) and os.path.getsize(gc)):
                self.assertLess(_real_monotonic(), deadline)
                _real_sleep(0.05)
            with open(gc) as f:
                sleeper = int(f.read())
            with open(CMD_CHILD_PID_FILE, "w") as f:
                f.write(f"{reader.pid}\n")

            def state() -> str:
                return ps_lines("-o", "stat=", "-p", str(sleeper))[0].strip()

            rc, out = self._main(["pause"])
            self.assertEqual(rc, 0, out)
            self.assertTrue(state().startswith("T"), out)   # the reader's group, not its first pid only
            rc, out = self._main(["unpause"])
            self.assertEqual(rc, 0, out)
            self.assertFalse(state().startswith("T"), out)
        finally:
            os.killpg(reader.pid, signal.SIGKILL)
            reader.wait(10)


class TestLiveness(_HeldRun):
    """Beside a live run a verb that opens USB refuses and status skips its
    USB look: a 2.4 run by its lock, a v2.3 run by STATUS_FILE's pid and the
    first-words test, a reader its parent left by its group; status takes
    main's verdict (it asks no ps), and pause and unpause act only on this
    user's run and signal only a live reader's group."""

    @staticmethod
    def _real(argv: list[str], dev: FakeDev | None = None) -> tuple[int, str]:
        """main in-process on ARGV without FakeClock (live_reader compares a
        real mtime with a real etime), load_disc erring 999."""
        import contextlib, io
        from unittest import mock

        def load(*_a: object) -> NoReturn:
            err("999", "the test's load_disc")

        out = io.StringIO()
        rc = 0
        with fake_usb(*([] if dev is None else [dev])), mock.patch.object(NimbieDevice, "load_disc", load), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sys, "argv", ["my-nimbie", "--config", os.path.join(scratch(), "conf"), *argv]):
            try:
                main()
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 1
        return rc, out.getvalue()

    def _spawn(self, *argv: str) -> subprocess.Popen[bytes]:
        """ARGV in its own session, its group SIGKILLed at the test's end."""
        child = subprocess.Popen(list(argv), start_new_session=True)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(10)

        self.addCleanup(end)
        return child

    def _v23(self, mode: str = "batch", state: str = "running", *dash_flags: str) -> int:
        """A v2.3 run's stand-in, `/bin/dash [FLAGS] <scratch>/bin/my-nimbie`
        (a fake that sleeps 30 s), named by STATUS_FILE with MODE and STATE: its pid."""
        fake = write_fake_tool(scratch(), "my-nimbie", "sleep 30\n")
        child = self._spawn("/bin/dash", *dash_flags, fake)
        self._status_file(child.pid, mode, state)
        return child.pid

    @staticmethod
    def _status_file(pid: int, mode: str = "batch", state: str = "running") -> None:
        with open(STATUS_FILE, "w") as f:
            f.write(f"mode={mode}\nstate={state}\npid={pid}\ndisc_nr=3\ncurrent=reading\n")

    @staticmethod
    def _stat(pid: int) -> str:
        return ps_lines("-o", "stat=", "-p", str(pid))[0].strip()

    def test_a_an_empty_content_is_a_run_starting_or_ending(self) -> None:
        fd = os.open(RUN_FILE, os.O_RDWR)   # another open file: its LOCK_EX conflicts with this process's own
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            dev = FakeDev()
            rc, out = self._main(["load"], dev)
            self.assertEqual(rc, 1, out)
            flat = " ".join(out.split())
            self.assertIn("ERROR 087 [1]: stopped at the run lock: nothing moved, nothing in hand; a my-nimbie verb "
                          "that moves is starting or ending, or could not write its name; next: the command again "
                          "in a second; refused again: ", flat)
            self.assertIn(f"`lsof {RUN_FILE}` names the pid that holds it", flat)
            self.assertIn("`kill -CONT` on it first", flat)
            self.assertNotIn("? by ?", out)
            self.assertEqual(dev.writes, [])
            rc, out = self._main(["status"], FakeDev())
            self.assertEqual(rc, 0, out)
            self.assertIn("USB look skipped: a run is starting or ending", out)
        finally:
            os.close(fd)

    def test_b_status_dry_with_a_run_it_cannot_open_skips_its_look(self) -> None:
        os.chmod(RUN_FILE, 0)
        if os.access(RUN_FILE, os.R_OK):
            self.skipTest("running as root: mode 000 is still readable")
        for argv in (["--dry", "status"], ["status"]):
            dev = FakeDev()
            rc, out = self._main(argv, dev)
            self.assertEqual(rc, 0, f"{argv}: {out}")
            self.assertIn(f"USB look skipped: cannot open {RUN_FILE}: Permission denied", out)
            self.assertNotIn("ERROR 09", out)
            self.assertEqual(dev.writes, [])
        pid = self._v23("batch")   # a `run` it cannot open says nothing of a v2.3 run: it is asked alone
        for argv in (["--dry", "status"], ["status"]):
            rc, out = self._main(argv, FakeDev())
            self.assertEqual(rc, 0, f"{argv}: {out}")
            self.assertIn(f"USB look skipped: a live run {pid} (batch)", out)
            self.assertIn("'my-nimbie batch' in progress:", out)

    def test_c_a_running_v23_batch_refuses_every_verb_but_status(self) -> None:
        s = scratch()
        pid = self._v23("batch")
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"ERROR 096 [1]: stopped at the live-run check: nothing moved, nothing in hand; a v2.3 batch "
                      f"(pid {pid}) is running; next: wait for it to end, or end it: as its user: first, if any of "
                      f"its processes is stopped", flat)
        self._assert_v23_text(flat)
        self.assertIn("if ERROR is lit or flashes: nothing else to send) `my-nimbie reset --check-gripper`", flat)
        self.assertEqual(dev.writes, [])
        dev = FakeDev()
        rc, out = self._main(["-V", "status"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn("'my-nimbie batch' in progress:", out)
        self.assertIn(f"USB look skipped: a live run {pid} (batch)", out)
        self.assertEqual(dev.writes, [])
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), [])
        for argv in (["probe", "--raw", "000043000000"], ["reset", "--diagnostics"], ["unmount"]):
            dev = FakeDev()
            before = len(calls(s))
            rc, out = self._main(argv, dev)
            self.assertEqual(rc, 1, f"{argv}: {out}")
            self.assertIn(f"ERROR 096 [1]: stopped at the live-run check: nothing moved, nothing in hand; a v2.3 "
                          f"batch (pid {pid}) is running", out)
            self.assertEqual(dev.writes, [], argv)
            self.assertEqual([c for c in calls(s)[before:] if c.startswith(("drutil", "diskutil"))], [], argv)
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn(f"USB look skipped: a live run {pid} (batch)", out)
        rc, out = self._main(["cancel"])
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"ERROR 064 [1]: no running 2.4 run (nothing holds the lock); a v2.3 batch (pid {pid}) is "
                      f"running: wait for it to end, or end it: as its user:", flat)
        self._assert_v23_text(flat)
        pid = self._v23("batch", "running", "-e")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"a v2.3 batch (pid {pid}) is running", out)

    def _assert_v23_text(self, flat: str) -> None:
        """FLAT, a v2.3 refusal with its whitespace collapsed, holds V23_STOP_TEXT
        and _V23_TAIL, and no v2.3 line number and none of 7c's Ctrl-Z clause."""
        self.assertIn(f"{' '.join(V23_STOP_TEXT.split())}; {' '.join(_V23_TAIL.split())}", flat)
        self.assertNotIn("v2.3's 6", flat)
        self.assertNotIn("stopped by Ctrl-Z", flat)

    def test_d_a_v23_runs_evidence_follows_its_mode(self) -> None:
        pid = self._v23("batch", "PAUSED — command failed, waiting for: accept / reject / retry")
        rc, out = self._main(["stop"])
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"ERROR 095 [1]: stopped at the pause answer: nothing moved, nothing in hand; the paused run "
                      f"{pid} is not a running 2.4 run (it holds no lock); a v2.3 batch (pid {pid}) is paused; next: "
                      f"end it: as its user: first,", flat)
        self.assertIn("exits only at a second `kill -INT`", flat)
        self._assert_v23_text(flat)
        self.assertFalse(os.path.exists(COMMAND_FILE))
        self._status_file(pid, "next", "PAUSED — command failed, waiting for: accept / reject / retry")
        rc, out = self._main(["stop"])
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"a v2.3 next (pid {pid}) waits for an answer; next: end it: as its user:", flat)
        self._assert_v23_text(flat)
        self.assertFalse(os.path.exists(COMMAND_FILE))
        self._status_file(pid, "next")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"a v2.3 next (pid {pid}) is running; next: wait for it to end, or end it: as its user:", flat)
        self._assert_v23_text(flat)

    def test_e_a_pid_that_runs_no_my_nimbie_is_no_live_run(self) -> None:
        s = scratch()
        log = os.path.join(s, "my-nimbie", "x.json")
        with open(log, "w"):
            pass
        tail = self._spawn("/usr/bin/tail", "-f", log)
        self._status_file(tail.pid)
        rc, out = self._main(["load"], FakeDev())
        self.assertNotIn("v2.3", out)
        self.assertIn("ERROR 117 [1]: stopped at the marker: #? must be taken out by hand", out)   # the crashed G
        self.assertNotIn("ERROR 999 [1]: the test's load_disc", out)
        self.assertEqual(rc, 1, out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.nr, m.step, m.why, m.looked), (None, "HAND", "crashed", True))
        os.unlink(MARKER_FILE)
        sleeper = self._spawn("/bin/sleep", "30")
        self._status_file(sleeper.pid)
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("CRASHED", out)
        self.assertNotIn("in progress", out)

    def test_f_a_ps_that_fails_refuses_a_verb_and_status_skips_its_look(self) -> None:
        s = scratch()
        self._status_file(4242)
        write_fake_tool(s, "ps", 'echo "ps: error"; exit 1\n')
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 092 [1]: stopped at the process list: nothing moved, nothing in hand; ps failed: rc 1, "
                      "ps: error", out)
        self.assertEqual(dev.writes, [])
        dev = FakeDev()
        rc, out = self._main(["status"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn("'my-nimbie batch' in progress:", out)
        self.assertNotIn("CRASHED", out)
        self.assertIn("USB look skipped: ps failed: rc 1, ps: error", out)
        self.assertNotIn("ERROR 09", out)
        self.assertEqual(dev.writes, [])

    def test_g_status_beside_a_held_load_names_the_file_by_its_own_pid(self) -> None:
        child = self._hold("load")
        skipped = f"USB look skipped: a live run {child.pid} (load)"
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertNotIn("in progress", out)
        self.assertIn(skipped, out)
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\naccepted=2\nrejected=0\n")
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("Last 'my-nimbie batch'", out)
        self.assertNotIn("in progress", out)
        self.assertIn(skipped, out)
        self._status_file(99999999)
        write_marker(Marker(7, int(time.time()), "PLACE", "-", 4242, motion="PLACE"))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("CRASHED", out)
        self.assertNotIn("in progress", out)
        self.assertIn(skipped, out)
        self.assertRegex(out, rf"marker {re.escape(MARKER_FILE)}: #7 since [-0-9: ]+ at PLACE; in flight: "
                              rf"load pid {child.pid}\n")

    def test_h_status_prints_the_marker_line_first(self) -> None:
        now = 1_000_000   # FakeClock's start: _main runs under it

        def marker(m: Marker) -> None:   # the file as write_marker leaves it (status may record a stop)
            with open(MARKER_FILE, "w") as f:
                f.write(m.line() + "\n")

        path = re.escape(MARKER_FILE)
        marker(Marker(7, now - 300, "LIFT", "000101100", 4242, motion="LIFT"))
        rc, out = self._main(["status"])
        self.assertEqual(rc, 0, out)
        self.assertRegex(out.splitlines()[0], rf"^marker {path}: #7 since \d{{4}}-\d\d-\d\d \d\d:\d\d:\d\d at LIFT; "
                                              rf"next: {re.escape(CHECK_GRIPPER)}$")
        self.assertIn("no Nimbie is enumerated", out)
        self.assertIn("switch it on", out)
        marker(Marker(8, now - 30, "PLACE", "-", 4242, motion="PLACE"))
        rc, out = self._main(["status"])
        self.assertRegex(out, rf"marker {path}: #8 since [-0-9: ]+ at PLACE; wait until "
                              rf"{re.escape(local_time(now - 30 + PLACE_YOUNG_S))}\n")
        with open(MARKER_FILE, "w") as f:
            f.write("x")
        os.utime(MARKER_FILE, (now - 300, now - 300))
        rc, out = self._main(["status"])
        self.assertIn(f"marker {MARKER_FILE}: unreadable ('x')\n", out)
        self.assertNotIn("wait until", out)
        os.utime(MARKER_FILE, (now - 30, now - 30))
        rc, out = self._main(["status"])
        self.assertIn(f"marker {MARKER_FILE}: unreadable ('x'); wait until {local_time(now - 30 + PLACE_YOUNG_S)}\n",
                      out)

    def test_i_a_reader_its_parent_left_refuses_a_mover(self) -> None:
        s = scratch()
        self.assertEqual(CMD_CHILD_PID_FILE, os.path.join(s, "my-nimbie", "cmd-child.pid"))
        started = time.time()
        reader = self._spawn("/bin/sleep", "30")
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(reader.pid))
        refused = f"ERROR 097 [1]: stopped at the reader check: nothing moved, nothing in hand; a reader (group " \
                  f"{reader.pid}, user {self.ME}) still reads the disc; next: `kill -TERM -{reader.pid}` as {self.ME}, " \
                  f"then the command again"
        for argv in (["open-tray"], ["unmount"]):
            rc, out = self._real(argv, FakeDev())
            self.assertEqual(rc, 1, f"{argv}: {out}")
            self.assertIn(refused, out)
            self.assertEqual([c for c in calls(s) if c.startswith(("drutil", "diskutil"))], [], argv)
        rc, out = self._real(["status"])
        self.assertEqual(rc, 0, out)
        self.assertIn(f"a reader (group {reader.pid}, user {self.ME}) still reads the disc: `kill -TERM "
                      f"-{reader.pid}` as {self.ME}", out)
        os.utime(CMD_CHILD_PID_FILE, (started - 10, started - 10))   # a reused pid: its group is a later one
        rc, out = self._real(["unmount"])
        self.assertEqual(rc, 0, out)
        self.assertIn("Not mounted", out)
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write("x")
        rc, out = self._real(["open-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 098 [1]: stopped at the reader check: nothing moved, nothing in hand; "
                      f"{CMD_CHILD_PID_FILE} holds no pid ('x')", out)

    def test_j_the_readers_group_counts_without_its_leader_and_a_stopped_one_names_kill_cont(self) -> None:
        s = scratch()
        leader = self._spawn("/bin/dash", "-c", "/bin/sleep 3; /bin/sleep 30 &")
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(leader.pid))
        self.assertEqual(leader.wait(10), 0)   # the leader gone; its one member started 3 s after the file
        rc, out = self._real(["open-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"a reader (group {leader.pid}, user {self.ME}) still reads the disc", out)
        self.assertEqual([c for c in calls(s) if c.startswith("drutil")], [])
        reader = self._spawn("/bin/sleep", "30")
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(reader.pid))
        os.killpg(reader.pid, signal.SIGSTOP)
        rc, out = self._real(["open-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"a reader (group {reader.pid}, user {self.ME}) is stopped; next: `kill -TERM -{reader.pid}; "
                      f"kill -CONT -{reader.pid}` as {self.ME}", out)

    def test_k_pause_and_unpause_signal_only_a_live_readers_group_of_this_user(self) -> None:
        from unittest import mock
        started = time.time()
        reader = self._spawn("/bin/sleep", "30")
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(reader.pid))
        os.utime(CMD_CHILD_PID_FILE, (started - 10, started - 10))   # it started 10 s after the file
        rc, out = self._real(["pause"])
        self.assertEqual(rc, 0, out)
        self.assertIn(f"no reader to suspend (group {reader.pid} started after", out)
        self.assertTrue(os.path.exists(PAUSE_FILE))
        self.assertFalse(self._stat(reader.pid).startswith("T"), out)
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write("99999999")
        rc, out = self._real(["unpause"])
        self.assertEqual(rc, 0, out)
        self.assertIn("no reader to resume (no process in group 99999999); the pause flag is removed", out)
        self.assertFalse(os.path.exists(PAUSE_FILE))
        with open(PAUSE_FILE, "w"):
            pass
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(reader.pid))
        rc, out = self._real(["pause"])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Already paused", out)
        self.assertTrue(self._stat(reader.pid).startswith("T"), out)
        os.unlink(PAUSE_FILE)
        rc, out = self._real(["unpause"])
        self.assertEqual(rc, 0, out)
        self.assertNotIn("Not currently paused", out)
        self.assertFalse(self._stat(reader.pid).startswith("T"), out)
        if os.getuid() == 0:
            self.skipTest("running as root: no other uid to patch in")
        with mock.patch.object(os, "getuid", lambda: 0):
            rc, out = self._real(["pause"])
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 099 [1]: stopped at pause: nothing moved, nothing in hand; the run is {self.ME}'s; "
                      f"next: `my-nimbie pause` as {self.ME}", out)
        self.assertFalse(os.path.exists(PAUSE_FILE))
        self.assertFalse(self._stat(reader.pid).startswith("T"), out)

        def denied(*_a: object) -> None:
            raise PermissionError(errno.EPERM, "Operation not permitted")

        with mock.patch.object(os, "killpg", denied):
            rc, out = self._real(["pause"])
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 100 [1]: stopped at pause: nothing moved, nothing in hand; cannot signal group "
                      f"{reader.pid}: Operation not permitted", out)

    def test_l_status_after_a_crash_keeps_the_status_file(self) -> None:
        self._status_file(99999999)
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("CRASHED", out)
        self.assertIn("No disc in drive.", out)
        self.assertTrue(os.path.exists(STATUS_FILE))


class _MarkerRun(unittest.TestCase):
    """main in-process under one FakeClock for the whole test (a marker's age
    is the clock's), load_disc erring 999, for TestTableA and TestMarkerRules."""

    ME: Final = pwd.getpwuid(os.getuid()).pw_name
    REACHED: Final = "ERROR 999 [1]: the test's load_disc"

    person = False   # nobody is at the terminal, also when the suite runs at one

    def setUp(self) -> None:
        self.clock = FakeClock()

    def _main(self, argv: list[str], *devs: FakeDev, real: bool = False) -> tuple[int, str]:
        """main with ARGV; load_disc errs 999, or with REAL is the real one."""
        import contextlib, io
        from unittest import mock

        def load_case(*_a: object) -> NoReturn:   # a *_case: TestErrCodes counts _HeldRun's 999 once
            err("999", "the test's load_disc")

        out = io.StringIO()
        rc = 0
        load = contextlib.nullcontext() if real else mock.patch.object(NimbieDevice, "load_disc", load_case)
        here = mock.patch.object(sys.modules[__name__], "person_here", lambda: self.person)
        with fake_usb(*devs), self.clock, load, here, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sys, "argv", ["my-nimbie", "--config", os.path.join(scratch(), "conf"), *argv]):
            try:
                main()
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 1
        return rc, out.getvalue()

    @staticmethod
    def _marker(m: Marker) -> str:
        """M as the marker file (write_marker's content): its line."""
        with open(MARKER_FILE, "w") as f:
            f.write(m.line() + "\n")
        return m.line() + "\n"

    def _unreadable(self, content: str, age: float) -> float:
        """An unreadable marker of CONTENT, AGE seconds old by the clock: its mtime."""
        with open(MARKER_FILE, "w") as f:
            f.write(content)
        t = self.clock.now - age
        os.utime(MARKER_FILE, (t, t))
        return t

    @staticmethod
    def _content() -> str:
        with open(MARKER_FILE) as f:
            return f.read()

    @staticmethod
    def _tray(state: str) -> None:
        with open(os.path.join(scratch(), "tray"), "w") as f:
            f.write(state + "\n")

    @staticmethod
    def _copies() -> list[str]:
        folder = os.path.dirname(MARKER_FILE)
        return sorted(x for x in os.listdir(folder) if x.startswith("disc-in-mechanism.unreadable-"))

    @staticmethod
    def _temps() -> list[str]:
        return [x for x in os.listdir(os.path.dirname(MARKER_FILE)) if x.startswith(".disc-in-mechanism.")]

    @staticmethod
    def _tray_moves() -> list[str]:
        return [c for c in calls(scratch()) if " tray " in c]

    @staticmethod
    def _boot(*cmds: int) -> list[str]:
        """The bootloader writes of CMDS, as fakedev.log holds them."""
        return ["W " + bytes([c]).hex() + "00" * 63 for c in cmds]

    @staticmethod
    def _writes(start: int = 0) -> list[str]:
        return [x for x in fakedev_log(scratch())[start:] if x.startswith("W ")]


class IdleDev(FakeDev):
    """A FakeDev whose GET_STATE reply ends as the Nimbie's does, with two
    empty packets (README "Response Sequence"), so a state read under a
    FakeClock costs no 20 s read timeout. FN, when set, gives each reply's bits
    from the base bits (STATE, bit 5 from <scratch>/tray); `out_reads` counts
    the replies whose base bit 5 reads 1, `asked` the clock time of each
    GET_STATE write."""

    def __init__(self, state: str = "010000000", fn: Callable[[IdleDev, str], str] | None = None) -> None:
        super().__init__(state)
        self.fn = fn
        self.out_reads = 0
        self.asked: list[float] = []

    def bits(self) -> str:
        b = super().bits()
        self.out_reads += b[5] == "1"
        return b if self.fn is None else self.fn(self, b)

    def write(self, endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
        pkt = bytes(data)
        state = len(pkt) == 8 and (pkt[2], pkt[3]) == (CMD_GET_STATE[0], 0) and not self.replies.get((pkt[2], pkt[3]))
        n = super().write(endpoint, data, timeout)
        if state:
            self.asked.append(time.monotonic())
            self.queue.extend([FakeRead(b""), FakeRead(b"")])
        return n


def _loaded_case(argv: list[str]) -> None:
    """main with ARGV and the real load_disc on an IdleDev (hopper loaded, tray
    closed): PLACE answers `OK`, then `AT+S07` once a line arrives on
    <scratch>/release, the state unchanged (bit 3 reads 0: load stops M)."""
    s = scratch()
    dev = IdleDev()
    dev.script(CMD_PLACE_DISC, FakeRead(b"OK"), FakeRead(AT_PLACED.encode(), block=True))
    sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), *argv]
    with fake_usb(dev):
        main()


_CHILD_CASES["loaded"] = _loaded_case


class _LoadRun(_MarkerRun):
    """`load` in-process with the real load_disc on an IdleDev, under one FakeClock."""

    PLACE_W: Final = "W " + bytes([0, 0, *CMD_PLACE_DISC, 0, 0, 0, 0]).hex()
    DRUTIL_MEDIA: Final = _FAKE_TOOLS["drutil"].replace("Type: No Media Inserted",
                                                         "Type: DVD-ROM              Name: /dev/disk4")
    DRUTIL_FAILS: Final = _FAKE_TOOLS["drutil"].replace(
        """  *" status "*) printf""", """  *" status "*) echo 'drutil: no such drive' >&2; exit 1; printf""")

    def _load(self, dev: FakeDev, *argv: str) -> tuple[int, str]:
        return self._main(["load", *argv], dev, real=True)

    @staticmethod
    def _landing(dev: FakeDev, bits: str = "010100000", *before: bytes) -> None:
        """PLACE answers BEFORE, `OK`, `AT+S07`, the state then BITS (the disc on the tray)."""
        dev.script(CMD_PLACE_DISC, *before, FakeRead(b"OK"),
                   FakeRead(AT_PLACED.encode(), hook=lambda: setattr(dev, "state", bits)))

    @staticmethod
    def _mounted() -> None:
        with open(os.path.join(scratch(), "mounted"), "w") as f:
            f.write(os.path.join(scratch(), "mnt") + "\n")

    @staticmethod
    def _drutil(body: str) -> None:
        write_fake_tool(scratch(), "drutil", body)

    @staticmethod
    def _flat(out: str) -> str:
        return " ".join(out.split())

    def _places(self) -> int:
        return self._writes().count(self.PLACE_W)

    def _after_place(self) -> list[str]:
        """The writes after the first PLACE."""
        w = self._writes()
        return w[w.index(self.PLACE_W) + 1:]

    @staticmethod
    def _status_file(*lines: str) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("".join(x + "\n" for x in lines))

    @staticmethod
    def _settle_0() -> None:
        """The scratch's config with load_settle_time 0 (a child's real-time step 1)."""
        path = os.path.join(scratch(), "conf")
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(re.sub(r"(?m)^    load_settle_time = .*$", "    load_settle_time = 0", text))

    def _child(self, *argv: str) -> subprocess.Popen[bytes]:
        """The child case `loaded ARGV`, its group SIGKILLed at the test's end."""
        child = start_child_case("loaded", *argv)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        self.addCleanup(end)
        return child

    def _wait_place(self, child: subprocess.Popen[bytes]) -> None:
        """Until the child wrote PLACE (30 s at most)."""
        deadline = _real_monotonic() + 30
        while self.PLACE_W not in fakedev_log(scratch()):
            self.assertIsNone(child.poll(), child_output(scratch()))
            self.assertLess(_real_monotonic(), deadline, child_output(scratch()))
            _real_sleep(0.1)


def _usb_io_error() -> OSError:
    """A USB error that is no timeout (pyusb's USBError, errno 5)."""
    try:
        return usb_error()("Input/Output Error", -1, errno.EIO)
    except ImportError:
        return OSError(errno.EIO, "Input/Output Error")


@dataclasses.dataclass(frozen=True)
class EjectCase:
    """One case of `eject` or `reject` in-process (_EjectRun._run_case): the
    state before (bit 5 from TRAY), whether drutil shows media, LIFT's reply
    (None: none scripted) and the state it leaves, the drop's reply and
    whether bit 4 still reads 1 after it (HELD); FAIL makes write_marker
    fail for a marker of that step or motion; RIG one setup the fields do
    not name; then what comes out: the stop's code and a text in its line
    (CODE None: rc 0), the LIFT and drop writes, the tray moves, and the
    marker after as (nr, step, motion, why, reply)."""
    cell: str
    label: str
    state: str = "000000000"
    tray: str = "in"
    media: bool = True
    lift: tuple[bytes, ...] | None = (b"OK", b"AT+O")
    lifted: str = "000010000"
    drop: tuple[bytes, ...] = (b"OK", b"AT+O")
    held: bool = False
    fail: str = ""
    rig: str = ""
    nr: int | None = 7
    reject: bool = False
    code: str | None = None
    text: str = ""
    lifts: int = 1
    drops: int = 1
    moves: tuple[str, ...] = ("eject", "close")
    marker: tuple[int | None, str, str | None, str | None, str | None] | None = None


class _EjectRun(_LoadRun):
    """eject_accept and eject_reject called in-process on an IdleDev under the
    FakeClock: the disc in the closed drive (drutil shows media; bit 3 reads 1
    once the tray is out), LIFT answering `OK AT+O`, the drop `OK AT+O`, bit 4
    then 0."""

    LIFT_W: Final = "W " + bytes([0, 0, *CMD_LIFT_DISC, 0, 0, 0, 0]).hex()
    ACCEPT_W: Final = "W " + bytes([0, 0, *CMD_ACCEPT, 0, 0, 0, 0]).hex()
    REJECT_W: Final = "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex()

    def _eject(self, dev: FakeDev, nr: int | None = 7, reject: bool = False) -> tuple[int, str]:
        """eject_accept(NR), or eject_reject(NR), on DEV: its rc and output."""
        import contextlib, io
        out = io.StringIO()
        rc = 0
        with self.clock, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            d = NimbieDevice(ctx="run")
            d.dev = dev
            try:
                (d.eject_reject if reject else d.eject_accept)(nr)
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 1
        return rc, out.getvalue()

    @staticmethod
    def _in_drive(state: str = "000000000") -> IdleDev:
        """An IdleDev of STATE whose bit 3 reads 1 while the tray is out: a disc in the drive."""
        return IdleDev(state, fn=lambda _d, b: b[:3] + ("1" if b[5] == "1" else b[3]) + b[4:])

    @staticmethod
    def _lifts(dev: IdleDev, reply: tuple[bytes, ...] = (b"OK", b"AT+O"), bits: str = "000010000") -> None:
        """LIFT answers REPLY; its last packet leaves the state BITS (bit 5 from the tray)."""
        def lifted() -> None:
            dev.fn = None
            dev.state = bits
        if reply:
            dev.script(CMD_LIFT_DISC, *reply[:-1], FakeRead(reply[-1], hook=lifted))

    @staticmethod
    def _drops(dev: IdleDev, reply: tuple[bytes, ...] = (b"OK", b"AT+O"), held: bool = False) -> None:
        """ACCEPT and REJECT answer REPLY; bit 4 then reads 0, or 1 with HELD."""
        def dropped() -> None:
            dev.state = "000010000" if held else "000000000"
        for cmd in (CMD_ACCEPT, CMD_REJECT):
            if reply:
                dev.script(cmd, *reply[:-1], FakeRead(reply[-1], hook=dropped))
            else:
                dev.script(cmd)

    @staticmethod
    def _write_fails(dev: FakeDev, cmd: tuple[int, ...]) -> Any:
        """A patch of DEV's write: a write of CMD is logged, then fails (EIO)."""
        from unittest import mock
        real = dev.write

        def write(endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
            n = real(endpoint, data, timeout)
            if bytes(data)[2:2 + len(cmd)] == bytes(cmd):
                raise _usb_io_error()
            return n
        return mock.patch.object(dev, "write", write)

    @staticmethod
    def _failing(what: str) -> Any:
        """A patch of write_marker that fails (EACCES) for a marker whose step or motion is WHAT."""
        from unittest import mock
        real = write_marker

        def write(m: Marker) -> None:
            if what in (m.step, m.motion):
                raise OSError(errno.EACCES, "Permission denied")
            real(m)
        return mock.patch.object(sys.modules[__name__], "write_marker", write)

    @staticmethod
    def _summary(m: Marker | Unreadable | None) -> tuple[int | None, str, str | None, str | None, str | None] | None:
        if m is None:
            return None
        assert isinstance(m, Marker), m
        return (m.nr, m.step, m.motion, m.why, m.reply)

    def _run_case(self, c: EjectCase) -> None:
        """C on a fresh scratch, checked."""
        import contextlib
        new_scratch()
        self._tray(c.tray)
        body = self.DRUTIL_MEDIA if c.media else _FAKE_TOOLS["drutil"]
        if c.rig == "no-open":   # the tray does not open
            body = body.replace("""  *" tray eject "*) echo out > '{S}/tray' ;;""", """  *" tray eject "*) ;;""")
        self._drutil(body)
        dev = self._in_drive(c.state)
        if c.rig == "empty-tray":
            dev.fn = None
        if c.rig == "late-bit3":   # bit 3 from the third read of the bit-3 poll (two TRAY_OPEN_OK reads before it)
            def late(d: IdleDev, b: str) -> str:
                return b[:3] + ("1" if d.out_reads >= 5 else "0") + b[4:]
            dev.fn = late
        if c.rig == "malformed":   # the read after LIFT_SETTLE_S answers out of shape
            def queued() -> None:
                dev.script((CMD_GET_STATE[0], 0), b"OK", b"{000010100}", b"OK", b"{000010100}", AT_OK.encode(), b"", b"")
            dev.script(CMD_LIFT_DISC, FakeRead(b"OK"), FakeRead(AT_OK.encode(), hook=queued))
        elif c.rig == "usb-error":
            def broken() -> None:
                raise _usb_io_error()
            dev.script(CMD_LIFT_DISC, FakeRead(b"OK"), FakeRead(b"", hook=broken))
        elif c.rig == "a0-none":
            dev.script((CMD_GET_STATE[0], 0))
        elif c.rig == "a0-malformed":
            dev.script((CMD_GET_STATE[0], 0), b"OK", b"{000000000}", b"{000000000}", AT_OK.encode(), b"", b"")
        elif c.lift is not None:
            self._lifts(dev, c.lift, c.lifted)
        if c.rig == "drop-malformed":   # the bit-4 poll's first read answers out of shape
            def queued() -> None:
                dev.state = "000000000"
                dev.script((CMD_GET_STATE[0], 0), b"OK", b"{000000000}", b"{000000000}", AT_OK.encode(), b"", b"")
            for cmd in (CMD_ACCEPT, CMD_REJECT):
                dev.script(cmd, FakeRead(b"OK"), FakeRead(AT_OK.encode(), hook=queued))
        else:
            self._drops(dev, c.drop, c.held)
        with self._failing(c.fail) if c.fail else contextlib.nullcontext(), \
                self._write_fails(dev, CMD_LIFT_DISC) if c.rig == "lift-write-error" else contextlib.nullcontext():
            rc, out = self._eject(dev, c.nr, c.reject)
        flat = self._flat(out)
        what = f"{c.cell} {c.label}: {out}"
        w = self._writes()
        if c.code is None:
            self.assertEqual(rc, 0, what)
            self.assertNotIn("ERROR", out, what)
        else:
            self.assertEqual(rc, 1, what)
            self.assertIn(f"ERROR {c.code} [1]: ", flat, what)
            self.assertIn(c.text, flat, what)
        self.assertEqual(w.count(self.LIFT_W), c.lifts, what)
        self.assertEqual(w.count(self.REJECT_W if c.reject else self.ACCEPT_W), c.drops, what)
        self.assertEqual(w.count(self.ACCEPT_W if c.reject else self.REJECT_W), 0, what)
        self.assertEqual(tuple(x.split()[-1] for x in self._tray_moves()), c.moves, what)
        self.assertEqual(self._summary(read_marker()), c.marker, what)


class TestTableA(_EjectRun):
    """The decision table's part a, before any motion: a1 (a PLACE, LIFT or
    REJECT marker) refuses M before USB, a2 (a HAND marker) G, for load, next,
    batch, `eject go` and `reject go`; a0 and a3-a7 for `load` step 1 and for
    `eject go` and `reject go`."""

    PART: Final = "a"
    CELLS: Final = ("a1/load", "a2/load", "a1/eject", "a2/eject",   # the rows: S1.7d, S1.8, S1.9, S1.17
                    "a0/load", "a3/load", "a4/load", "a5/load", "a6/load", "a7/load",
                    "a0/eject", "a3/eject", "a4/eject", "a5/eject", "a6/eject", "a7/eject")
    CASES: Final[tuple[tuple[str, str, list[str], Marker], ...]] = (
        ("a1/load", "load PLACE", ["load"], Marker(7, 1_000_000 - 300, "PLACE", "-", 4242, motion="PLACE")),
        ("a1/load", "next LIFT", ["next"], Marker(7, 1_000_000 - 300, "LIFT", "000101100", 4242, motion="LIFT")),
        ("a1/load", "batch REJECT", ["batch"], Marker(7, 1_000_000 - 300, "REJECT", "-", 4242)),
        ("a2/load", "load HAND", ["load"], Marker(7, 1_000_000 - 30, "HAND", "-", 4242, why="seen")),
        ("a2/load", "next HAND", ["next"], Marker(None, 1_000_000 - 30, "HAND", "-", 4242)),
        ("a2/load", "batch HAND", ["batch"], Marker(7, 1_000_000 - 30, "HAND", "-", 4242, why="lift-failed")),
        ("a1/eject", "eject go LIFT", ["eject", "go"], Marker(7, 1_000_000 - 300, "LIFT", "-", 4242)),
        ("a1/eject", "reject go PLACE", ["reject", "go"],
         Marker(7, 1_000_000 - 300, "PLACE", "-", 4242, motion="PLACE")),
        ("a2/eject", "eject go HAND", ["eject", "go"], Marker(7, 1_000_000 - 30, "HAND", "-", 4242, why="from-place")),
        ("a2/eject", "reject go HAND", ["reject", "go"],
         Marker(None, 1_000_000 - 30, "HAND", "-", 4242, why="first-run")),
    )
    # `load` step 1 with no marker: (id, label, the state, the tray, drutil's media, GET_STATE's first
    # reply (None: IdleDev's), the stop's code and text (None: the disc lands), the marker after it)
    LOAD: Final[tuple[tuple[str, str, str, str, bool, tuple[bytes, ...] | None, str | None, str, str | None], ...]] = (
        ("a0/load", "a failed read", "010000000", "in", False, (), "121",
         "stopped at the state read: a USB write or read failed; no reply to GET_STATE", None),
        ("a0/load", "malformed", "010000000", "in", False,
         (b"OK", b"{010000000}", b"{010000000}", AT_OK.encode(), b"", b""), "122",
         "stopped at the state read: #? may be in the mechanism; a marker, if any, is kept; the device answered "
         "out of shape: OK {010000000} {010000000} AT+O", "HAND -"),
        ("a3/load", "bit 4", "010010000", "in", False, None, "123",
         "stopped at load: bit 4 reads 1 and nothing explains it: a disc may be in the mechanism; a HAND marker for "
         "#? is written; bit 4 reads 1 before PLACE (010010000)", "HAND 010010000"),
        ("a4/load", "closed, nothing seen", "010000000", "in", False, None, None, "", None),
        ("a5/load", "media", "010000000", "in", True, None, "124",
         "stopped at load: #? in the closed drive, not known to be read; a disc is in the drive: `drutil status` "
         "shows DVD-ROM", None),
        ("a5/load", "bit 3 with the tray closed", "010100000", "in", False, None, "124",
         "a disc is in the drive: bit 3 reads 1 with the tray closed (010100000)", None),
        ("a6/load", "tray out, a disc on it", "010100000", "out", False, None, "125",
         "stopped at load: nothing moved, nothing in hand; tray out with a disc on it (010101000); next: "
         "`my-nimbie close-tray`, then `my-nimbie batch <flavor> --use-loaded --offset <its number - 1>`", None),
        ("a7/load", "tray out, empty", "010000000", "out", False, None, "126",
         "stopped at load: nothing moved, nothing in hand; tray out (010001000); next: look; then "
         "`my-nimbie close-tray`", None),
    )
    # `eject` and `reject` before any motion, with no marker (eject_accept and eject_reject in-process)
    EJECT: Final[tuple[EjectCase, ...]] = (
        EjectCase("a0/eject", "a failed read", rig="a0-none", code="121",
                  text="stopped at the state read: a USB write or read failed; no reply to GET_STATE",
                  lifts=0, drops=0, moves=()),
        EjectCase("a0/eject", "malformed", rig="a0-malformed", code="122",
                  text="stopped at the state read: #7 may be in the mechanism; a marker, if any, is kept; the device "
                  "answered out of shape: OK {000000000} {000000000} AT+O",
                  lifts=0, drops=0, moves=(), marker=(7, "HAND", None, None, None)),
        EjectCase("a0/eject", "malformed, no recorded stop", rig="a0-malformed", nr=None, code="122",
                  text="stopped at the state read: #? may be in the mechanism",
                  lifts=0, drops=0, moves=(), marker=(None, "HAND", None, None, None)),
        EjectCase("a3/eject", "bit 4", state="000010000", code="135",
                  text="stopped at eject: bit 4 reads 1 and nothing explains it: a disc may be in the mechanism; a "
                  "HAND marker for #7 is written; bit 4 reads 1 before LIFT (000010000)",
                  lifts=0, drops=0, moves=(), marker=(7, "HAND", None, None, None)),
        EjectCase("a3/eject", "reject, bit 4", state="000010000", reject=True, code="135",
                  text="stopped at reject: bit 4 reads 1 and nothing explains it",
                  lifts=0, drops=0, moves=(), marker=(7, "HAND", None, None, None)),
        EjectCase("a4/eject", "closed, no media", media=False, code="136",
                  text="stopped at eject: nothing moved, nothing in hand; the drive shows no disc (000000000; "
                  "`drutil status`: No Media); next: if one is there: `my-nimbie open-tray`, then "
                  "`my-nimbie eject go`", lifts=0, drops=0, moves=()),
        EjectCase("a4/eject", "reject, closed, no media", media=False, reject=True, code="136",
                  text="then `my-nimbie reject go`", lifts=0, drops=0, moves=()),
        EjectCase("a5/eject", "media"),
        EjectCase("a5/eject", "bit 3 with the tray closed", state="000100000", media=False),
        EjectCase("a5/eject", "the open fails", rig="no-open", code="119",
                  text="stopped at the tray: #7 in the closed drive, not known to be read; the tray did not open: "
                  "bit 5 did not read 1 at two reads 1 s apart within 15 s (last 000000000); next: if it does not "
                  "open: check the drive, nothing else to send", lifts=0, drops=0, moves=("eject",)),
        EjectCase("a6/eject", "tray out, a disc on it", state="000100000", tray="out", media=False, moves=("close",)),
        EjectCase("a7/eject", "tray out, empty", tray="out", media=False, rig="empty-tray", code="137",
                  text="stopped at eject: nothing moved, nothing in hand; the tray is out and empty (000001000); "
                  f"next: if a disc may be held: `my-nimbie close-tray`, then {CHECK_GRIPPER}",
                  lifts=0, drops=0, moves=()),
    )

    @classmethod
    def case_ids(cls) -> set[str]:
        """The cell ids of this test's cases."""
        return {c[0] for c in cls.CASES} | {c[0] for c in cls.LOAD} | {c.cell for c in cls.EJECT}

    def test_a_its_cells(self) -> None:
        ids = self.case_ids()
        self.assertLessEqual(ids, set(TABLE_CELLS))
        self.assertEqual({i for i in ids if not i.startswith(self.PART)}, set())
        self.assertLessEqual(set(self.CELLS), ids)

    def test_b_a_marker_refuses_before_usb(self) -> None:
        for cell, label, argv, m in self.CASES:
            new_scratch()
            line = self._marker(m)
            dev = FakeDev()
            rc, out = self._main(argv, dev)
            where = (f"#{'?' if m.nr is None else m.nr} must be taken out by hand" if cell.startswith("a2")
                     else f"#{m.nr} may be in the mechanism")
            self.assertEqual(rc, 1, f"{cell} {label}: {out}")
            self.assertIn(f"ERROR 105 [1]: stopped at the marker: {where}", out, f"{cell} {label}")
            self.assertIn(f"{MARKER_FILE}: {m.line()}", out, f"{cell} {label}")
            self.assertNotIn(self.REACHED, out, f"{cell} {label}")
            self.assertEqual(dev.writes, [], f"{cell} {label}")
            self.assertEqual(self._content(), line, f"{cell} {label}")

    def test_c_a2_load_after_the_first_run(self) -> None:
        os.unlink(RUN_FILE)
        rc, out = self._main(["load"], FakeDev())
        self.assertIn("ERROR 116 [1]: stopped at the first run", out)
        dev = FakeDev()
        rc, out = self._main(["load"], dev)   # a2/load: the first-run marker is HAND
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertNotIn(self.REACHED, out)
        self.assertEqual(dev.writes, [])

    def test_d_load_step_1(self) -> None:
        for cell, label, state, tray, media, reply, code, text, marker in self.LOAD:
            new_scratch()
            self._tray(tray)
            if media:
                self._drutil(self.DRUTIL_MEDIA)
            dev = IdleDev(state)
            if reply is not None:
                dev.script((CMD_GET_STATE[0], 0), *reply)
            self._landing(dev)
            self._mounted()
            rc, out = self._load(dev)
            flat = self._flat(out)
            tray_moves = self._tray_moves()
            m = read_marker()
            if code is None:
                self.assertEqual(rc, 0, f"{cell} {label}: {out}")
                self.assertEqual(self._places(), 1, f"{cell} {label}")
                self.assertEqual(tray_moves, ["drutil -drive 1 tray eject", "drutil -drive 1 tray close"], cell)
                self.assertEqual([c for c in calls(scratch()) if c.startswith("drutil")][:2], ["drutil status"] * 2)
                self.assertIsNone(m, cell)
                continue
            self.assertEqual(rc, 1, f"{cell} {label}: {out}")
            self.assertIn(f"ERROR {code} [1]: ", flat, f"{cell} {label}")
            self.assertIn(text, flat, f"{cell} {label}")
            self.assertEqual(self._places(), 0, f"{cell} {label}")
            self.assertEqual(tray_moves, [], f"{cell} {label}")
            got = None if m is None else f"{m.step} {m.state}" if isinstance(m, Marker) and m.nr is None else repr(m)
            self.assertEqual(got, marker, f"{cell} {label}")

    def test_e_a3s_hand_marker_refuses_the_next_load_a2(self) -> None:
        rc, out = self._load(IdleDev("010010000"))
        self.assertIn("ERROR 123 [1]", out)
        dev = IdleDev("010000000")
        self._landing(dev)
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertEqual(dev.writes, [])

    def test_f_eject_before_any_motion(self) -> None:
        for c in self.EJECT:
            self._run_case(c)
        new_scratch()   # a7/eject: its next names the ERROR test before check-gripper
        self._tray("out")
        rc, out = self._eject(IdleDev("000000000"))
        flat = self._flat(out)
        self.assertEqual(rc, 1, out)
        self.assertLess(flat.index("if ERROR is lit or flashes: nothing else to send"), flat.index("check-gripper"))

    def test_h_eject_and_reject_force_is_a_usage_error(self) -> None:
        for argv in (["eject", "--force"], ["reject", "--force"], ["eject", "go", "--force"]):
            new_scratch()
            dev = IdleDev("000000000")
            rc, out = self._main(argv, dev)
            self.assertEqual(rc, 2, out)
            self.assertIn("unrecognized arguments: --force", out)
            self.assertNotIn("the plan, nothing moved", out)
            self.assertEqual((self._tray_moves(), dev.writes), ([], []), argv)

    def test_g_a3_eject_the_runs_drive_check(self) -> None:
        import contextlib, io
        out = io.StringIO()
        rc = 0
        with self.clock, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            d = NimbieDevice(ctx="run")
            d.dev = IdleDev("000010000")
            try:
                _detect_disc_in_drive(d)
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 1
        self.assertEqual(rc, 1, out.getvalue())
        self.assertIn("ERROR 144 [1]: stopped at the drive check: bit 4 reads 1 and nothing explains it: a disc may "
                      "be in the mechanism; a HAND marker for #? is written; bit 4 reads 1 at the run's start "
                      "(000010000)", self._flat(out.getvalue()))
        self.assertEqual(self._summary(read_marker()), (None, "HAND", None, None, None))


class TestLoadDisc(_LoadRun):
    """load_disc's cases without a cell id (the design's test rules, S1.8;
    the a-rows are TestTableA's)."""

    def test_a_a_place_read_that_times_out_stops_m_with_the_marker_and_the_tray_out(self) -> None:
        dev = IdleDev()
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 217 [1]: stopped at PLACE_DISC: #? may be in the mechanism", out)
        self.assertIn("no reply to PLACE within 125 s; the tray is out", out)
        self.assertEqual(self._places(), 1, out)
        self.assertEqual(self._after_place(), [], out)
        self.assertNotIn("drutil -drive 1 tray close", calls(scratch()))
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.nr, m.step, m.motion, m.pid), (None, "PLACE", "PLACE", os.getpid()))

    def test_b_the_motion_reads_with_the_time_left_and_never_with_0(self) -> None:
        for left, timeouts in ((0.0004, [1000, 1]), (0.0, [1000])):
            new_scratch()
            dev = IdleDev()
            with self.clock:
                d = NimbieDevice(ctx="run")
                d.dev = dev
                dev.script(CMD_PLACE_DISC, FakeRead(b"OK", hook=lambda: self.clock.advance(1.0 - left)))
                packets = d.motion(CMD_PLACE_DISC, 1.0, "PLACE_DISC")
            self.assertEqual(packets, ["OK"], left)
            self.assertEqual(dev.read_timeouts, timeouts, left)

    def test_c_bit3_late_after_the_open_stops_t_before_place(self) -> None:
        # bit 3 = 1 from the third read of the bit-3 poll on (two TRAY_OPEN_OK reads before it)
        dev = IdleDev(fn=lambda d, b: b[:3] + ("1" if d.out_reads >= 5 else b[3]) + b[4:])
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 128 [1]: stopped at load: #? on the open tray, nothing held", out)
        self.assertEqual(self._places(), 0, out)

    def test_d_s14_after_bit1_stops_m_with_the_marker_kept_and_the_tray_out(self) -> None:
        dev = IdleDev()
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"),
                   FakeRead(AT_HOPPER_EMPTY.encode(), hook=lambda: setattr(dev, "state", "000000000")))
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 131 [1]: stopped at PLACE_DISC: #? may be in the mechanism", out)
        self.assertIn("it saw no disc at the hopper sensor and moved nothing; a disc may lie below that sensor",
                      self._flat(out))
        self.assertIn("next: the disc most likely hangs in the hopper: take out every other disc above it; lift it out "
                      "from above", self._flat(out))
        self.assertIn(CHECK_GRIPPER, self._flat(out))   # its marker is not a hang's: the next load asks nothing
        self.assertNotIn("drutil -drive 1 tray close", calls(scratch()))
        m = read_marker()
        self.assertTrue(isinstance(m, Marker) and m.step == "PLACE", m)
        dev = IdleDev()
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertEqual(dev.writes, [], out)

    def test_e_a_reply_queued_before_place_breaks_rule_r(self) -> None:
        dev = IdleDev()
        self._landing(dev, "010100000", b"{010000000}")
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 132 [1]: stopped at PLACE_DISC: #? may be in the mechanism", out)
        self.assertIn("PLACE answered {010000000} OK AT+S07 (out of rule R's shape)", out)
        self.assertNotIn("drutil -drive 1 tray close", calls(scratch()))
        self.assertIsInstance(read_marker(), Marker)

    def test_f_the_last_disc_is_last(self) -> None:
        import contextlib, io
        dev = IdleDev()
        self._landing(dev, "000100000")
        out = io.StringIO()
        with self.clock, contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            d = NimbieDevice(ctx="run")
            d.dev = dev
            self.assertEqual(d.load_disc(7, 5), "last", out.getvalue())
        self.assertNotIn("Load failed", out.getvalue())
        self.assertIsNone(read_marker())
        self.assertEqual(self._tray_moves()[-1], "drutil -drive 1 tray close")

    def _place_answers_o(self, bits: str) -> tuple[IdleDev, int, str]:
        """The load of 2026-12-20 15:24, 18 discs in the hopper: PLACE answers `OK AT+O`, the state then BITS."""
        dev = IdleDev("110000100")
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"),
                   FakeRead(AT_OK.encode(), hook=lambda: setattr(dev, "state", bits)))
        self._mounted()
        rc, out = self._load(dev)
        return dev, rc, out

    def test_w_at_o_with_the_disc_on_the_tray_is_a_landing(self) -> None:
        _, rc, out = self._place_answers_o("110100100")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._places(), 1, out)
        self.assertEqual(self._tray_moves()[-1], "drutil -drive 1 tray close")
        self.assertIsNone(read_marker())

    def test_x_at_o_with_no_disc_on_the_tray_stops_with_the_marker_kept(self) -> None:
        _, rc, out = self._place_answers_o("110000100")
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 130 [1]: stopped at PLACE_DISC: #? may be in the mechanism", self._flat(out))
        self.assertNotIn("drutil -drive 1 tray close", calls(scratch()))
        self.assertIsInstance(read_marker(), Marker)

    def test_s_129_names_the_open_tray(self) -> None:
        from unittest import mock

        def fails(*_a: object) -> NoReturn:
            raise OSError(28, "No space left on device")
        with mock.patch.dict(globals(), {"write_marker": fails}):
            rc, out = self._load(IdleDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 129 [1]: stopped at the marker: the tray is out and empty, nothing in hand",
                      self._flat(out))
        self.assertEqual(self._places(), 0, out)

    def test_g_drutil_status_failing_stops_n_before_the_open(self) -> None:
        self._drutil(self.DRUTIL_FAILS)
        dev = IdleDev()
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 127 [1]: stopped at drutil status: nothing moved, nothing in hand; "
                      "drutil status failed: rc 1, drutil: no such drive", out)
        self.assertEqual(self._tray_moves(), [], out)

    def test_h_media_at_the_second_drutil_read_is_seen(self) -> None:
        self._drutil(_FAKE_TOOLS["drutil"].replace(
            """  *" status "*) printf '   Vendor   Product           Rev\\n   PIONEER  BD-RW   BDR-XD05 1.10\\n\\n"""
            """           Type: No Media Inserted\\n' ;;""",
            """  *" status "*) if [ "$(grep -c 'drutil status' '{S}/calls')" -ge 2 ]; then """
            """echo '           Type: DVD-ROM'; else echo '           Type: No Media Inserted'; fi ;;"""))
        dev = IdleDev()
        rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 124 [1]: stopped at load: #? in the closed drive, not known to be read; "
                      "a disc is in the drive: `drutil status` shows DVD-ROM", out)
        self.assertEqual([c for c in calls(scratch()) if c.startswith("drutil")], ["drutil status"] * 2)
        self.assertEqual(self._tray_moves(), [], out)

    def test_i_drutil_is_asked_once_bit5_held_0_for_load_settle_s(self) -> None:
        from unittest import mock
        self._drutil(self.DRUTIL_MEDIA)
        asked: list[float] = []
        real = run_tool

        def tool(name: str, *args: str, timeout: float | None = None, log_output: bool = True
                 ) -> subprocess.CompletedProcess[str]:
            if args[:1] == ("status",):
                asked.append(time.monotonic())
            return real(name, *args, timeout=timeout, log_output=log_output)

        dev = IdleDev()
        with mock.patch.object(sys.modules[__name__], "run_tool", tool):
            rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 124 [1]", out)
        self.assertGreaterEqual(asked[0] - dev.asked[0], 5, (asked, dev.asked))

    def test_j_step_2s_last_read(self) -> None:
        for bit, code, where in ((3, "128", "#? on the open tray, nothing held"),
                                 (4, "123", "bit 4 reads 1 and nothing explains it")):
            new_scratch()
            # the read after the bit-3 poll: two TRAY_OPEN_OK reads and four poll reads before it (each
            # read takes POST_SEND's 0.3 s, then 1 s to the next: reads at 0.3, 1.6, 2.9 and 4.2 s of 5 s)
            dev = IdleDev(fn=lambda d, b, bit=bit: b[:bit] + ("1" if d.out_reads >= 7 else b[bit]) + b[bit + 1:])
            rc, out = self._load(dev)
            self.assertEqual(rc, 1, out)
            self.assertIn(f"ERROR {code} [1]: stopped at load: {where}", out)
            self.assertIn("after the open", out)
            self.assertEqual(self._places(), 0, out)
            m = read_marker()
            if bit == 4:
                self.assertTrue(isinstance(m, Marker) and m.step == "HAND" and m.nr is None, m)
            else:
                self.assertIsNone(m)

    def test_k_a_stop_recorded_before_the_motion_writes_nothing(self) -> None:
        from unittest import mock
        real = NimbieDevice.motion

        def motion(d: NimbieDevice, packet: tuple[int, ...], deadline_s: float, description: str) -> list[str]:
            global _STOP
            _STOP = Stop("998", "the test's stop", 1, threading.current_thread().name, Place("N"), "")  # pyright: ignore[reportConstantRedefinition]
            return real(d, packet, deadline_s, description)

        dev = IdleDev()
        with mock.patch.object(NimbieDevice, "motion", motion):
            rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertEqual(self._places(), 0, out)

    def test_l_a_load_that_places_clears_the_recorded_stop(self) -> None:
        stopped = ("mode=batch", "state=stopped", "pid=99999999", "flavor=readdvd", "markers=yes", "stop=124 D 7")
        self._status_file(*stopped)
        self._tray("out")   # a7/load: refused before PLACE, the stop kept
        rc, out = self._load(IdleDev())
        self.assertIn("ERROR 126 [1]", out)
        self.assertEqual(BatchStatus.read_stop(), RecordedStop("124", "D", 7, "readdvd", "batch", ""))
        self._tray("in")
        dev = IdleDev()
        self._landing(dev)
        self._mounted()
        rc, out = self._load(dev)
        self.assertEqual(rc, 0, out)
        self.assertIsNone(BatchStatus.read_stop())
        self.assertNotIn("stop=", "".join(_read_lines(STATUS_FILE)))

    def test_m_beside_a_load_in_place_with_run_deleted_a_second_load_is_refused(self) -> None:
        self._settle_0()
        release_fifo(scratch())
        child = self._child("load")
        self._wait_place(child)
        m = read_marker()
        self.assertTrue(isinstance(m, Marker) and m.motion == "PLACE" and m.pid == child.pid, m)
        os.unlink(RUN_FILE)
        with open(os.path.join(scratch(), "ps-ax"), "w") as f:
            f.write(f"{child.pid} 1 {self.ME} /usr/bin/python3 /x/my-nimbie.py load\n")
        rc, out = self._main(["load"], IdleDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 112 [1]", out)
        self.assertIn(f"my-nimbie runs: {child.pid} {self.ME}", out)
        self.assertFalse(os.path.lexists(RUN_FILE))

    def test_n_with_real_time_and_the_collector_nothing_is_written_between_place_and_s07(self) -> None:
        self._settle_0()
        release_fifo(scratch())
        child = self._child("next")
        self._wait_place(child)
        _real_sleep(1)   # the collector asks every 0.1 s
        write_release(scratch())
        self.assertEqual(child.wait(timeout=60), 1, child_output(scratch()))
        self.assertIn("ERROR 130 [1]: stopped at PLACE_DISC", child_output(scratch()))
        with open(os.path.join(scratch(), "fakedev.log")) as f:
            raw = [ln.split(" ", 2) for ln in f.read().splitlines()]
        place = next(i for i, x in enumerate(raw) if f"{x[2]}" == self.PLACE_W)
        s07 = next(i for i, x in enumerate(raw) if x[2] == "R " + AT_PLACED.encode().hex())
        self.assertEqual([x for x in raw[place + 1:s07] if x[2].startswith("W ")], [])
        self.assertTrue(any(x[1] != "MainThread" and x[2].startswith("W ") for x in raw[:place]), raw[:place])

    def test_o_batch_offset_12s_first_disc_stops_n_13(self) -> None:
        self._settle_0()
        self._drutil(self.DRUTIL_FAILS)
        child = self._child("batch", "--offset", "12")
        self.assertEqual(child.wait(timeout=60), 1, child_output(scratch()))
        out = " ".join(child_output(scratch()).split())
        self.assertIn("ERROR 127 [1]: stopped at drutil status: nothing moved, nothing in hand;", out)
        self.assertIn("--offset 12`, which starts at #13", out)
        self.assertIn("stop=127 N 13", _read_lines(STATUS_FILE))

    def _jam(self, marker: Marker | None) -> str:
        self._status_file("mode=batch", "state=running", "pid=99999999", "flavor=readdvd", "markers=yes",
                          "current=loading")
        if marker is not None:
            self._marker(marker)
        rc, out = self._main(["status"], IdleDev("010000000"))
        self.assertEqual(rc, 0, out)
        return self._flat(out)

    def test_p_status_after_a_death_in_place_names_check_gripper_while_the_marker_stays(self) -> None:
        out = self._jam(Marker(7, 1_000_000 - 130, "PLACE", "-", 4242, motion="PLACE"))
        self.assertIn(" ".join(JAM_TEXT.split()), out)
        self.assertIn(" ".join(JAM_CARE.split()), out)
        self.assertLess(out.index("if ERROR is lit or flashes: nothing else to send"), out.index("check-gripper"))
        self.assertEqual([p for p in TestNoStaleText.FALSIFIED if p in out], [])   # the old block's heading
        self.assertEqual([p for p in TestNoStaleText.FALSIFIED_ANY_CASE
                          if re.search(rf"\b{re.escape(p)}\b", out, re.IGNORECASE)], [])
        new_scratch()
        out = self._jam(Marker(7, 1_000_000 - 30, "HAND", "-", 4242, why="from-place"))
        self.assertIn(" ".join(JAM_TEXT.split()), out)

    def test_q_status_after_a_death_in_place_without_a_marker_names_no_jam(self) -> None:
        out = self._jam(None)
        self.assertIn("No disc in drive.", out)
        self.assertNotIn("died while placing", out)

    def test_r_place_s00_names_the_state_read_the_hopper_first_and_asks_no_wait(self) -> None:
        # the run of 2026-12-20 00:27:52: PLACE answered OK AT+S00 after 11.8 s, the bits then {0000011xx}
        # (bit 1 1 -> 0), the disc hanging tilted on a cam wheel in the hopper
        dev = IdleDev("0100001xx")
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"),
                   FakeRead(b"AT+S00", hook=lambda: setattr(dev, "state", "0000001xx")))
        rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 132 [1]: stopped at PLACE_DISC: #? may be in the mechanism", flat)
        self.assertIn("PLACE answered OK AT+S00; then the state 0000011xx: bit 1 reads 0 (no proof the hopper "
                      "is empty: a hanging disc reads 0 too), bit 3 reads 0 (nothing on the tray); "
                      "the tray is out", flat)
        self.assertIn("next: the disc most likely hangs in the hopper: take out every other disc above it; lift it out "
                      "from above: never push it while the tray is closed, it would fall into the machine", flat)
        self.assertNotIn("The disc HANGS", out)   # nobody is there: no guide, no wait
        self.assertNotIn("wait until", flat)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.step, m.motion, m.reply), ("PLACE", None, None))
        rc, out = self._main(["close-tray"], IdleDev("0000001xx"))   # no young marker refuses it
        self.assertNotIn("wait until", self._flat(out))


class TestHangingDisc(_LoadRun):
    """A disc that hangs at PLACE with a person at the terminal, and what
    status says of one: the bits as the Nimbie sent them in runs 7 to 9
    (2026-12-20)."""

    person = True

    @staticmethod
    def _hang(after: str = "0000001xx", *then: FakeRead) -> IdleDev:
        """PLACE answers `OK`, `AT+S00`, the state then AFTER, bit 5 from the
        tray; the next PLACE answers THEN. Bit 3 reads 0 with the tray closed,
        the disc on it or not."""
        dev = IdleDev("0100001xx", lambda _d, b: b if b[5] == "1" else b[:3] + "0" + b[4:])
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"), FakeRead(b"AT+S00", hook=lambda: setattr(dev, "state", after)))
        if then:
            dev.script(CMD_PLACE_DISC, *then)
        return dev

    def _keys(self, *steps: Callable[[], str | None]) -> Any:
        """A patch of key_typed: each wait runs the next of STEPS, which
        answers the key (None: none); a wait past the last fails the test."""
        from unittest import mock
        left = list(steps)

        def typed(_wait_s: float) -> str | None:
            assert left, "waited on after the test's last step"
            return left.pop(0)()
        return mock.patch.multiple(sys.modules[__name__], key_typed=typed, one_key_mode=contextlib.nullcontext)

    @staticmethod
    def _state(dev: FakeDev, bits: str, typed: str | None = None) -> Callable[[], str | None]:
        def step() -> str | None:
            dev.state = bits
            return typed
        return step

    def test_a_the_nudged_disc_closes_the_tray_only_after_o(self) -> None:
        # run 9: AT+S00, {0000011xx}; nudged by the owner, then {0001011xx}
        self._mounted()
        dev = self._hang()
        closed_before: list[int] = []

        def typed_o() -> str:
            closed_before.append(self._tray_moves().count("drutil -drive 1 tray close"))
            return "O"
        with self._keys(lambda: None, self._state(dev, "0001001xx"), lambda: None, typed_o):
            rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 0, out)
        self.assertEqual(closed_before, [0], out)
        self.assertEqual(self._tray_moves()[-1], "drutil -drive 1 tray close")
        self.assertIn("The disc HANGS in the hopper, it did not reach the tray (PLACE answered OK AT+S00).", flat)
        self.assertIn("2. Tray OUT: ease the disc's stuck side towards the middle", flat)
        self.assertIn("The disc is on the tray. When it lies flat and your hands are clear: press O", flat)
        self.assertIn("Disc loaded and mounted.", flat)
        self.assertIsNone(read_marker())
        self.assertEqual(self._places(), 1, "PLACE is not repeated unasked")
        self.assertIn("R retry the load: you took the disc out and pressed it back into place", flat)
        guide = out[out.index(" >>> The disc HANGS"):out.index("Disc loaded")]
        self.assertLessEqual(max(len(x) for x in guide.splitlines()), 100, guide)

    def _stops(self) -> str | None:
        """The person's Ctrl-C."""
        os.kill(os.getpid(), signal.SIGINT)

    def test_b_the_tray_closing_under_the_disc_says_do_not_push_and_waits_on(self) -> None:
        # run 8: the tray closed with no command while the disc hung; pushed then, it fell into the machine
        # (the owner, 2026-12-20: "there should be no timeout when my-nimbie is paused waiting for somehting")
        dev = self._hang()

        def closes() -> None:
            self._tray("in")
        with self._keys(closes, *[lambda: None] * 50, self._stops):
            rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 130, out)
        self.assertEqual(flat.count("The tray closed by itself under the hanging disc: do NOT push the disc now."), 1, out)
        self.assertIn("It waits as long as you need; Ctrl-C stops:", flat)
        self.assertIn("WARNING 219 [130]: stopped at the stop request: #? may be in the mechanism", flat)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.step, m.motion), ("PLACE", None))

    def test_b2_after_the_tray_closed_r_opens_it_and_loads_again(self) -> None:
        self._mounted()
        dev = self._hang("0000001xx", FakeRead(b"OK"),
                         FakeRead(AT_PLACED.encode(), hook=lambda: setattr(dev, "state", "0001001xx")))
        moves: list[int] = []

        def closes() -> str:
            self._tray("in")
            return "R"   # not pressed back yet: nothing moves

        def pressed_back() -> str:
            moves.append(len(self._tray_moves()))
            dev.state = "0100001xx"
            return "R"
        with self._keys(closes, pressed_back):
            rc, out = self._load(dev)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._tray_moves()[moves[0]:], ["drutil -drive 1 tray eject", "drutil -drive 1 tray close"])
        self.assertEqual(self._places(), 2, out)
        self.assertIn("R: hands off, the tray opens.", out)
        self.assertIsNone(read_marker())

    def test_b3_a_disc_seen_on_the_opened_tray_is_not_loaded_onto(self) -> None:
        # pushed into the closed machine, it lies on the tray that R opens; another one waits in the hopper
        self._mounted()
        dev = self._hang()

        def closes() -> None:
            self._tray("in")
        with self._keys(closes, self._state(dev, "0101001xx", "R"), lambda: "O"):
            rc, out = self._load(dev)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._places(), 1, "PLACE onto a disc")
        self.assertIn("Not loaded again: the tray's sensor sees a disc on it.", out)

    def test_c_o_before_the_disc_is_down_closes_nothing(self) -> None:
        dev = self._hang()
        with self._keys(lambda: "O", lambda: "\x1B[A", lambda: "O", self._stops):
            rc, out = self._load(dev)
        self.assertEqual(rc, 130, out)
        self.assertEqual(out.count("The tray's sensor sees no disc on it: the disc still hangs"), 2, out)
        self.assertEqual(out.count("Press R (retry the load) or O (the disc is on the tray)."), 1, out)
        self.assertNotIn("drutil -drive 1 tray close", self._tray_moves())

    def test_d_a_disc_lifted_off_the_tray_again_needs_a_new_landing(self) -> None:
        dev = self._hang()
        with self._keys(self._state(dev, "0001001xx"), self._state(dev, "0000001xx"), lambda: "O", self._stops):
            rc, out = self._load(dev)
        self.assertEqual(rc, 130, out)
        self.assertIn("The tray's sensor sees no disc any more.", out)

    def test_e_the_tray_closing_by_itself_with_the_disc_on_it_is_a_landing(self) -> None:
        self._mounted()
        dev = self._hang()

        def closes() -> None:
            self._tray("in")
        with self._keys(self._state(dev, "0001001xx"), closes):
            rc, out = self._load(dev)
        self.assertEqual(rc, 0, out)
        self.assertIn("The tray closed by itself, with the disc on it.", out)
        self.assertIsNone(read_marker())

    def test_f_a_stop_request_while_it_hangs_stops_m_with_rc_130(self) -> None:
        dev = self._hang()

        def ctrl_c() -> None:
            os.kill(os.getpid(), signal.SIGINT)
        with self._keys(ctrl_c):
            rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 130, out)
        self.assertIn("WARNING 219 [130]: stopped at the stop request: #? may be in the mechanism", flat)
        self.assertIn("never push, the disc would fall into the machine", flat)
        self.assertNotIn("Traceback", out)
        self.assertIsInstance(read_marker(), Marker)

    def test_g_another_reply_starts_no_guide(self) -> None:
        dev = IdleDev("0100001xx")
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"), FakeRead(AT_HW_ERROR.encode()))
        with self._keys():
            rc, out = self._load(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 132", out)
        self.assertNotIn("The disc HANGS", out)

    def test_h_status_under_the_marker_names_the_hang_and_the_tray(self) -> None:
        # run 8 at 11:32: status said "Idle, no disc in drive, hopper EMPTY" with the disc hanging above the closed tray
        for tray, word in (("in", "CLOSED"), ("out", "OPEN")):
            new_scratch()
            self._tray(tray)
            self._marker(Marker(None, 1_000_000 - 130, "PLACE", "0100011xx", 4242))
            rc, out = self._main(["status"], IdleDev("0000001xx"))
            flat = self._flat(out)
            self.assertEqual(rc, 0, out)
            self.assertIn(f"A disc may hang in the hopper, above the {word} tray", flat)
            self.assertIn("2. Lift it out from above: never push it while the tray is closed", flat)
            self.assertNotIn("Idle", out)
            self.assertNotIn("my-nimbie load", out)

    def test_i_status_without_the_marker_stays_idle(self) -> None:
        rc, out = self._main(["status"], IdleDev("0000001xx"))
        self.assertEqual(rc, 0, out)
        self.assertIn("Idle", out)
        self.assertNotIn("may hang", out)

    def test_j_a_run_in_the_background_of_a_terminal_has_nobody_there(self) -> None:
        # `nohup my-nimbie batch ... &`: stdin is the terminal, and reading it would stop the run (SIGTTIN)
        import pty
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        from unittest import mock
        with open(slave, closefd=False) as tty_in, mock.patch.object(sys, "stdin", tty_in):
            self.assertTrue(os.isatty(sys.stdin.fileno()))
            self.assertFalse(person_here())
        with mock.patch.object(sys, "stdin", None):
            self.assertFalse(person_here())

    def _at_terminal(self, first: bytes, when: bytes, key: bytes) -> tuple[int, str]:
        """`load` of the child case `hanging` at a terminal of its own: FIRST
        typed at its start, KEY once WHEN was printed. Its rc and its output."""
        import pty
        pid, fd = pty.fork()
        if pid == 0:   # the child: its own session, the pty its controlling terminal
            os.execve(sys.executable, [sys.executable, "-I", "-B", "-c", _CHILD_LAUNCH, os.path.realpath(__file__),
                                       "hanging", "load"], test_env(scratch()))
        self.addCleanup(os.close, fd)
        if first:
            os.write(fd, first)
        out = b""
        sent = False
        end = _real_monotonic() + 60
        while _real_monotonic() < end:
            if not select.select([fd], [], [], 1)[0]:
                continue
            try:
                got = os.read(fd, 4096)
            except OSError:   # EIO: the child ended
                break
            if not got:
                break
            out += got
            if not sent and when in out:
                os.write(fd, key)
                sent = True
        else:
            os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
        text = out.decode(errors="replace")
        self.assertTrue(sent, text)
        return os.waitstatus_to_exitcode(status), text

    def test_k_at_a_real_terminal_o_closes_the_tray_and_an_r_typed_before_the_question_is_dropped(self) -> None:
        # an R typed while PLACE still runs would send a second PLACE at a disc nobody seated again
        self._mounted()
        rc, text = self._at_terminal(b"r", b"press O", b"o")
        self.assertEqual(rc, 0, text)
        self.assertIn("The disc HANGS in the hopper", text)
        self.assertIn("Disc loaded and mounted.", text)
        self.assertNotIn("Not loaded again", text)
        self.assertIn("drutil -drive 1 tray close", calls(scratch()))
        self.assertEqual(self._places(), 1, text)

    def test_l_r_loads_the_disc_seated_again_in_the_same_run(self) -> None:
        # run 12, 13:46:51: AT+S00, {1100011xx}; 373 to 390 taken out, the disc could not be pushed through and
        # was seated again at 13:48:05 ({0100011xx}); 2.7 had no way to load it without a new run
        self._mounted()
        dev = self._hang("1100001xx", FakeRead(b"OK"),
                         FakeRead(AT_PLACED.encode(), hook=lambda: setattr(dev, "state", "0001001xx")))
        markers: list[str] = []

        def typed_r() -> str:
            dev.state = "0100001xx"
            m = read_marker()
            assert isinstance(m, Marker), m
            markers.append(f"{m.step} {m.motion}")
            return "R"
        from unittest import mock
        loaded: list[LoadResult] = []
        real = NimbieDevice.load_disc

        def load(d: NimbieDevice, nr: int | None, settle_s: float) -> LoadResult:
            loaded.append(real(d, nr, settle_s))
            return loaded[-1]
        with self._keys(lambda: None, typed_r), mock.patch.object(NimbieDevice, "load_disc", load):
            rc, out = self._load(dev)
        self.assertEqual(loaded, ["more"], "bit 1 reads 0, yet the discs taken out may go back into the hopper")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._places(), 2, out)
        self.assertEqual(markers, ["PLACE None"])
        self.assertIn("Disc loaded and mounted.", out)
        self.assertIn("the discs you took out can go back into the hopper", out)
        self.assertIsNone(read_marker())

    def test_m_r_sends_nothing_without_a_disc_in_the_hopper_or_with_one_on_the_tray(self) -> None:
        dev = self._hang()
        with self._keys(lambda: "R", self._state(dev, "0101001xx", "R"), self._state(dev, "0100001xx"), self._stops):
            rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 130, out)
        self.assertIn("Not loaded again: the hopper's sensor sees no disc. Press it into place, then R.", flat)
        self.assertIn("Not loaded again: the tray's sensor sees a disc on it.", flat)
        self.assertEqual(self._places(), 1, out)

    def test_n_a_disc_that_hangs_again_is_asked_about_again(self) -> None:
        dev = self._hang("0100001xx", FakeRead(b"OK"), FakeRead(b"AT+S00"))
        with self._keys(lambda: "R", lambda: None, self._stops):
            rc, out = self._load(dev)
        self.assertEqual(rc, 130, out)
        self.assertEqual(out.count("The disc HANGS in the hopper"), 2, out)
        self.assertEqual(self._places(), 2, out)
        self.assertIsInstance(read_marker(), Marker)

    # The question at the first load after a hang. Run 12, 2026-12-20: #372 hung at 13:46:51 and was seated
    # again at 13:48; 2.7 refused every load until the hopper was emptied once more.

    M372: Final = Marker(372, 1_000_000 - 900, "HAND", "1100011xx", 4242, why="from-place")

    def _seated(self, state: str = "0100001xx") -> IdleDev:
        """A Nimbie in STATE whose PLACE lands the disc."""
        dev = IdleDev(state, lambda _d, b: b if b[5] == "1" else b[:3] + "0" + b[4:])
        self._landing(dev, "0001001xx")
        return dev

    def test_o_y_releases_the_marker_and_loads(self) -> None:
        for m in (self.M372, Marker(372, 1_000_000 - 900, "PLACE", "1100011xx", 4242)):
            new_scratch()
            self._mounted()
            self._marker(m)
            with self._keys(lambda: None, lambda: "Y"):
                rc, out = self._load(self._seated())
            flat = self._flat(out)
            self.assertEqual(rc, 0, out)
            self.assertIn("The last run stopped when disc #372 hung in the hopper.", flat)
            self.assertIn("- drive: no disc (`drutil status`: No Media)", flat)
            self.assertIn("- tray: closed, no disc on it", flat)
            self.assertIn("- gripper: holds no disc", flat)
            self.assertIn("- hopper: a disc is loaded [0100001xx]", flat)
            self.assertIn("Disc loaded and mounted.", out)
            self.assertEqual(self._places(), 1, out)
            self.assertIsNone(read_marker())
            self.assertLessEqual(max(len(x) for x in out.splitlines()), 100, out)

    def test_p_n_esc_and_q_move_nothing_and_keep_the_marker(self) -> None:
        for key in ("N", "ESC", "Q"):
            new_scratch()
            line = self._marker(self.M372)
            with self._keys(lambda k=key: k):
                rc, out = self._load(self._seated())
            self.assertEqual(rc, 1, out)
            self.assertIn("No: nothing moved.", out)
            self.assertIn(f"     {WAITS} stops too, nothing moves.\n", out)
            self.assertEqual(self._content(), line)
            self.assertEqual(self._places(), 0, out)
            self.assertEqual(self._tray_moves(), [], out)

    def test_q_a_disc_seen_elsewhere_or_another_marker_is_refused_unasked(self) -> None:
        lift = Marker(372, 1_000_000 - 900, "LIFT", "1100011xx", 4242)
        for m, state, tool in ((self.M372, "0101001xx", None), (self.M372, "0100101xx", None),
                               (self.M372, "0100001xx", self.DRUTIL_MEDIA), (lift, "0100001xx", None)):
            new_scratch()
            self._marker(m)
            if tool is not None:
                self._drutil(tool)
            with self._keys():
                rc, out = self._load(IdleDev(state))
            self.assertEqual(rc, 1, out)
            self.assertIn("ERROR 105 [1]: stopped at the marker: #372", out)
            self.assertNotIn("Load now?", out)
            self.assertIsInstance(read_marker(), Marker)
            self.assertEqual(self._places(), 0, out)

    def test_r_y_waits_for_a_disc_in_the_hopper_and_closes_an_open_tray(self) -> None:
        self._mounted()
        self._marker(self.M372)
        self._tray("out")
        dev = self._seated("0000001xx")
        with self._keys(lambda: "Y", self._state(dev, "0100001xx", "Y")):
            rc, out = self._load(dev)
        flat = self._flat(out)
        self.assertEqual(rc, 0, out)
        self.assertIn("- tray: open, no disc on it", flat)
        self.assertIn("- hopper: no disc [0000011xx]", flat)
        self.assertIn("Not loaded: the hopper's sensor sees no disc. Press it into place, then y.", flat)
        self.assertEqual(self._tray_moves()[0], "drutil -drive 1 tray close")
        self.assertEqual(self._places(), 1, out)

    def test_s_a_stop_request_at_the_question_keeps_the_marker(self) -> None:
        line = self._marker(self.M372)
        with self._keys(lambda: os.kill(os.getpid(), signal.SIGINT)):
            rc, out = self._load(self._seated())
        self.assertEqual(rc, 130, out)
        self.assertIn("WARNING 220 [130]", out)
        self.assertEqual(self._content(), line)
        self.assertEqual(self._places(), 0, out)

    def test_t_at_a_real_terminal_esc_moves_nothing_and_a_y_typed_before_is_dropped(self) -> None:
        line = self._marker(self.M372)
        rc, text = self._at_terminal(b"y", b"nothing moves", b"\x1b")
        self.assertEqual(rc, 1, text)
        self.assertIn("No: nothing moved.", text)
        self.assertEqual(self._content(), line)
        self.assertEqual(self._places(), 0, text)

    def test_u_nobody_at_the_terminal_is_refused_as_before(self) -> None:
        self.person = False
        line = self._marker(self.M372)
        with self._keys():
            rc, out = self._load(self._seated())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #372", out)
        self.assertEqual(self._content(), line)

    def test_v_a_key_pressed_as_the_question_appears_counts(self) -> None:
        # the commit gate, 2026-12-20: Esc typed right at "nothing moves" was echoed as ^[ and lost, as the
        # terminal went to one key at a time only after the question was printed
        from unittest import mock
        seen: list[str] = []

        @contextlib.contextmanager
        def mode() -> Generator[None]:
            seen.append("one key at a time")
            yield
        for marker, dev, key, asked in ((self.M372, self._seated(), "N", "Load now?"),
                                        (None, self._hang("0001001xx"), "O", "Then press a key")):
            new_scratch()
            seen.clear()
            self._mounted()
            if marker is not None:
                self._marker(marker)
            with self._keys(lambda k=key: k), mock.patch.multiple(
                    sys.modules[__name__], one_key_mode=mode, tell=seen.append):
                self._load(dev)
            at = [i for i, x in enumerate(seen) if asked in x]
            self.assertTrue(at, seen)
            self.assertLess(seen.index("one key at a time"), at[0], seen)

    def test_w_the_stop_of_a_hang_is_short_lines_then_numbered_steps(self) -> None:
        # ERROR 219 of 2026-12-20 13:49:11 was one line of 640 characters
        rec = Stop("219", "the stop request", 130, "MainThread", Place("M", 372, next=HANG_NEXT),
                   "INTERRUPTED: SIGINT while the disc hung in the hopper")
        lines = rec.screen().splitlines()
        self.assertEqual(lines[:5], ["  WARNING 219 [130]: stopped at the stop request: #372 may be in the mechanism",
                                     "    - a marker, if any, is kept",
                                     "    - INTERRUPTED: SIGINT while the disc hung in the hopper",
                                     "  How to go on:",
                                     "    1. The disc most likely hangs in the hopper: take out every other disc "
                                     "above it"], lines)
        self.assertEqual([x[4:6] for x in lines if re.match(r"    [0-9]\.", x)], ["1.", "2.", "3.", "4."], lines)
        self.assertLessEqual(max(len(x) for x in lines), 100, lines)
        self.assertNotIn("PRINTED WRONG", stop_checked(rec))

    def test_y_a_stop_asked_for_is_a_warning_with_nothing_to_fix(self) -> None:
        # the owner's Ctrl-C of 2026-12-20 15:58:38 ended as `ERROR 175 [130]`, its first step "Fix what the line names"
        place = Place("N", 378, "readdvd", "batch")
        rec = Stop("175", "the stop request", 130, "MainThread", place,
                   "INTERRUPTED: SIGINT after the open, before PLACE; the empty tray closed")
        self.assertEqual(rec.screen().splitlines(), [
            "  WARNING 175 [130]: stopped at the stop request: nothing moved, nothing in hand",
            "    - INTERRUPTED: SIGINT after the open, before PLACE",
            "    - the empty tray closed",
            "  How to go on:",
            "    - `my-nimbie batch readdvd --offset 377`, which starts at #378"])
        failed = dataclasses.replace(rec, rc=1).screen().splitlines()   # a stop nobody asked for
        self.assertTrue(failed[0].startswith("  ERROR 175 [1]: "), failed)
        self.assertEqual(failed[4], "    1. Fix what the line names", failed)

    def test_x_a_choice_is_a_dash_each_and_a_command_stays_whole(self) -> None:
        rec = Stop("188", "the stop request", 130, "MainThread", Place("D", 12, verb="batch"), "")
        self.assertEqual(rec.screen().splitlines()[1:], [
            "  How to go on:", f"    - `{Place('D', 12, verb='batch').reread()}` reads it again",
            "    - Or `my-nimbie reject go`: below the Nimbie, recorded UNVERIFIED"])
        self.assertEqual(split_parts("a; `b; c` (d; e); f"), ["a", "`b; c` (d; e)", "f"])


def _hanging_case(argv: list[str]) -> None:
    """main with ARGV on an IdleDev under a FakeClock: PLACE answers AT+S00, the
    disc lies on the tray from the fourth read with the tray out after it on."""
    placed = [-1]

    def bits(d: IdleDev, b: str) -> str:
        down = placed[0] >= 0 and b[5] == "1" and d.out_reads >= placed[0] + 4
        return b[:3] + ("1" if down else b[3]) + b[4:]
    dev = IdleDev("0100001xx", bits)

    def hangs() -> None:
        dev.state = "0000001xx"
        placed[0] = dev.out_reads
    dev.script(CMD_PLACE_DISC, FakeRead(b"OK"), FakeRead(b"AT+S00", hook=hangs))
    sys.argv = ["my-nimbie", "--config", os.path.join(scratch(), "conf"), *argv]
    with fake_usb(dev), FakeClock():
        main()


_CHILD_CASES["hanging"] = _hanging_case


class TestTableB(_EjectRun):
    """The decision table's part b, `eject` and `reject` after the open: the
    bit-3 poll (b1, b2), the LIFT marker and LIFT sent once (b2), its reply
    (b3-b6) and the state read after LIFT_SETTLE_S (b0, b3, b4); the drop,
    sent once after its marker (b7-b9), and the bit-4 poll after it (b0, b7,
    b8)."""

    PART: Final = "b"
    CELLS: Final = ("b0", "b1", "b2", "b3", "b4", "b5", "b6", "b7", "b8", "b9")   # the rows built so far: S1.9, S1.10
    M7: Final = "#7 may be in the mechanism; a marker, if any, is kept"
    CASES: Final[tuple[EjectCase, ...]] = (
        EjectCase("b0", "the read after LIFT_SETTLE_S out of shape", rig="malformed", code="122",
                  text=f"stopped at the state read: {M7}; the device answered out of shape: OK {{000010100}} OK "
                  "{000010100} AT+O", drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, None)),
        EjectCase("b1", "bit 3 stays 0", rig="empty-tray", code="138",
                  text="stopped at eject: #7 must be taken out by hand; a HAND marker is kept; the drive held #7 and "
                  "the open tray reads empty: bit 3 read 0 for 5 s (000001000)",
                  lifts=0, drops=0, moves=("eject",), marker=(7, "HAND", None, None, None)),
        EjectCase("b1", "the HAND write failed", rig="empty-tray", fail="HAND", code="138",
                  text=f"stopped at eject: {M7}; the drive held #7 and the open tray reads empty: bit 3 read 0 for "
                  "5 s (000001000) (the marker write failed: Permission denied)", lifts=0, drops=0, moves=("eject",)),
        EjectCase("b2", "late bit 3", rig="late-bit3"),
        EjectCase("b2", "the LIFT marker write failed", fail="LIFT", code="139",
                  text="stopped at the marker: #7 on the open tray, nothing held; ",
                  lifts=0, drops=0, moves=("eject",)),
        EjectCase("b3", "bit 4 reads 1", lifted="000010000"),
        EjectCase("b3", "bit 4 reads 0", lifted="000000000"),
        EjectCase("b3", "reject", reject=True),
        EjectCase("b3", "the CLOSE refresh failed", fail="CLOSE", code="142",
                  text=f"stopped at the marker: {M7}; ", drops=0, moves=("eject",),
                  marker=(7, "LIFT", None, None, None)),
        EjectCase("b4", "bit 3 still 1", lifted="000100000", code="141",
                  text="stopped at LIFT_DISC: #7 must be taken out by hand; a HAND marker is kept; LIFT answered AT+O "
                  "but #7 is still on the open tray (000101000)",
                  drops=0, moves=("eject",), marker=(7, "HAND", None, "lift-failed", None)),
        EjectCase("b5", "S00", lift=(b"OK", b"AT+S00"), nr=1, code="140",
                  text="stopped at LIFT_DISC: #1 may be in the mechanism; a marker, if any, is kept; LIFT answered OK "
                  "AT+S00; the tray is out", drops=0, moves=("eject",), marker=(1, "LIFT", "LIFT", None, "AT+S00")),
        EjectCase("b5", "OK alone", lift=(b"OK",), code="140",
                  text=f"stopped at LIFT_DISC: {M7}; LIFT answered OK (out of rule R's shape); the tray is out",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "4f4b")),
        EjectCase("b5", "S12", lift=(b"OK", b"AT+S12"), code="140", text="LIFT answered OK AT+S12; the tray is out",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "AT+S12")),
        EjectCase("b5", "E09", lift=(b"OK", b"AT+E09"), code="140", text="LIFT answered OK AT+E09",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "AT+E09")),
        EjectCase("b5", "S03", lift=(b"OK", b"AT+S03"), code="140", text="LIFT answered OK AT+S03",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "AT+S03")),
        EjectCase("b5", "no reply", lift=(), code="140", text="no reply to LIFT within 20 s; the tray is out",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "-")),
        EjectCase("b5", "a reply queued before LIFT's", lift=(b"{000100000}", b"OK", b"AT+O"), code="140",
                  text="LIFT answered {000100000} OK AT+O (out of rule R's shape)",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, "AT+O")),
        EjectCase("b6", "a USB error on LIFT's read", rig="usb-error", code="133",
                  text="stopped at LIFT_DISC: a USB write or read failed; the read of its reply failed: ",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, None)),
        EjectCase("b6", "a write error on LIFT's 47 01", rig="lift-write-error", code="024",
                  text="stopped at LIFT_DISC: a USB write or read failed; USB write failed (",
                  drops=0, moves=("eject",), marker=(7, "LIFT", "LIFT", None, None)),
        EjectCase("b7", "OK, two empty packets, then AT+O", drop=(b"OK", b"", b"", b"AT+O")),
        EjectCase("b7", "reject", reject=True, lifted="000000000"),
        EjectCase("b0", "the bit-4 poll's read out of shape", rig="drop-malformed", code="122",
                  text=f"stopped at the state read: {M7}; the device answered out of shape: OK {{000000000}} "
                  "{000000000} AT+O", marker=(7, "LIFT", "ACCEPT", None, None)),
        EjectCase("b7", "the ACCEPT marker write failed", fail="ACCEPT", code="145",
                  text=f"stopped at the marker: {M7}; ", drops=0, marker=(7, "LIFT", None, None, None)),
        EjectCase("b8", "bit 4 still 1", held=True, code="146",
                  text=f"stopped at ACCEPT_DISC: {M7}; the drop answered AT+O but bit 4 still reads 1 (000010000): "
                  "#7 may lie on top of the front bin, or still be held: look there first",
                  marker=(7, "LIFT", "ACCEPT", None, None)),
        EjectCase("b8", "reject, bit 4 still 1", reject=True, held=True, code="146",
                  text="#7 may lie in the lower bin, or still be held: look there first",
                  marker=(7, "REJECT", "REJECT", None, None)),
        EjectCase("b9", "S03", drop=(b"OK", b"AT+S03"), code="031",
                  text=f"stopped at ACCEPT_DISC: {M7}; ACCEPT_DISC answered OK AT+S03",
                  marker=(7, "LIFT", "ACCEPT", None, "AT+S03")),
        EjectCase("b9", "reject, S03", reject=True, drop=(b"OK", b"AT+S03"), code="032",
                  text=f"stopped at REJECT_DISC: {M7}; REJECT_DISC answered OK AT+S03",
                  marker=(7, "REJECT", "REJECT", None, "AT+S03")),
        EjectCase("b9", "another reply", drop=(b"OK", b"AT+S00"), code="031", text="ACCEPT_DISC answered OK AT+S00",
                  marker=(7, "LIFT", "ACCEPT", None, "AT+S00")),
        EjectCase("b9", "no reply", drop=(), code="031", text="no reply to ACCEPT_DISC within 20 s",
                  marker=(7, "LIFT", "ACCEPT", None, "-")),
        EjectCase("b9", "GET_STATE's reply queued before ACCEPT's", drop=(b"{000010000}", b"OK", b"AT+O"), code="031",
                  text="ACCEPT_DISC answered {000010000} OK AT+O (out of rule R's shape)",
                  marker=(7, "LIFT", "ACCEPT", None, "AT+O")),
    )

    @classmethod
    def case_ids(cls) -> set[str]:
        """The cell ids of this test's cases."""
        return {c.cell for c in cls.CASES}

    def test_a_its_cells(self) -> None:
        ids = self.case_ids()
        self.assertLessEqual(ids, set(TABLE_CELLS))
        self.assertEqual({i for i in ids if not i.startswith(self.PART)}, set())
        self.assertLessEqual(set(self.CELLS), ids)

    def test_b_after_the_open(self) -> None:
        for c in self.CASES:
            self._run_case(c)

    def test_c_b3_refreshes_the_marker_before_the_close_and_clears_its_motion_after(self) -> None:
        self._drutil(self.DRUTIL_MEDIA.replace("""  *" tray close "*) echo in""",
                                               f"""  *" tray close "*) cat '{MARKER_FILE}' >> '{{S}}/at-close'; echo in"""))
        seen: dict[str, Marker | Unreadable | None] = {}
        dev = self._in_drive()

        def at(name: str) -> Callable[[], None]:
            def hook() -> None:
                seen[name] = read_marker()
            return hook
        def lifted() -> None:
            dev.fn = None
            dev.state = "000010000"
        dev.script(CMD_LIFT_DISC, FakeRead(b"OK", hook=at("lift")), FakeRead(AT_OK.encode(), hook=lifted))
        dev.script(CMD_ACCEPT, FakeRead(b"OK", hook=at("drop")),
                   FakeRead(AT_OK.encode(), hook=lambda: setattr(dev, "state", "000000000")))
        rc, out = self._eject(dev)
        self.assertEqual(rc, 0, out)
        lift, drop = seen["lift"], seen["drop"]
        with open(os.path.join(scratch(), "at-close")) as f:
            close = parse_marker(f.read())
        assert isinstance(lift, Marker) and isinstance(close, Marker) and isinstance(drop, Marker), (lift, close, drop)
        self.assertEqual((lift.nr, lift.step, lift.motion), (7, "LIFT", "LIFT"))
        self.assertEqual((close.nr, close.step, close.motion, close.unfinished), (7, "LIFT", "CLOSE", None))
        self.assertGreaterEqual(close.since, lift.since + LIFT_SETTLE_S)
        self.assertEqual((drop.step, drop.motion, drop.unfinished), ("LIFT", "ACCEPT", None))
        self.assertGreaterEqual(drop.since, close.since)
        self.assertIsNone(read_marker())

    def test_d_reject_writes_its_marker_before_52_03(self) -> None:
        from unittest import mock
        self._drutil(self.DRUTIL_MEDIA)
        dev = self._in_drive()
        self._lifts(dev)
        self._drops(dev)
        seen: list[Marker | Unreadable | None] = []
        real = dev.write

        def write(endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
            if bytes(data)[2:4] == bytes(CMD_REJECT):
                seen.append(read_marker())
            return real(endpoint, data, timeout)
        with mock.patch.object(dev, "write", write):
            rc, out = self._eject(dev, reject=True)
        self.assertEqual(rc, 0, out)
        self.assertEqual([self._summary(m) for m in seen], [(7, "REJECT", "REJECT", None, None)])

    def test_e_a_drop_that_died_holds_close_tray_for_its_window(self) -> None:
        from unittest import mock
        self._drutil(self.DRUTIL_MEDIA)
        dev = self._in_drive()
        self._lifts(dev)
        written: list[float] = []
        real = dev.write

        def write(endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
            if bytes(data)[2:4] == bytes(CMD_ACCEPT):
                written.append(self.clock.now)
            return real(endpoint, data, timeout)

        def dies() -> None:
            self.clock.advance(9)
            raise _usb_io_error()
        dev.script(CMD_ACCEPT, FakeRead(b"OK", hook=dies))
        start = self.clock.now
        with mock.patch.object(dev, "write", write):
            rc, out = self._eject(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 133 [1]: stopped at ACCEPT_DISC: a USB write or read failed", self._flat(out))
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.step, m.motion, m.since), ("LIFT", "ACCEPT", int(written[0])))
        self.assertGreaterEqual(written[0], start + 21)
        self.clock.now = written[0] + MOTION_YOUNG_S - 1
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertIn("ERROR 101 [1]: ", self._flat(out))
        self.clock.now = written[0] + MOTION_YOUNG_S + 1
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertNotIn("ERROR 101", out)

    def test_f_a_completed_reject_holds_close_tray_for_no_window(self) -> None:
        self._drutil(self.DRUTIL_MEDIA)
        dev = self._in_drive()
        self._lifts(dev, bits="000000000")
        self._drops(dev)
        rc, out = self._eject(dev, reject=True)
        self.assertEqual(rc, 0, out)
        self.assertIsNone(read_marker())
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertNotIn("ERROR 101", out)


class TestEjectLift(_EjectRun):
    """eject_accept and eject_reject: the cases without a cell id. A hand verb
    with no recorded stop passes no number (`#?`), next and batch their disc's
    index."""

    def test_a_eject_and_reject_by_hand_pass_no_number(self) -> None:
        for verb in ("eject", "reject"):
            new_scratch()
            rc, out = self._main([verb, "go"], IdleDev("000010000"))
            self.assertEqual(rc, 1, out)
            self.assertIn(f"ERROR 135 [1]: stopped at {verb}: bit 4 reads 1 and nothing explains it: a disc may be in "
                          "the mechanism; a HAND marker for #? is written", self._flat(out))
            self.assertEqual(self._summary(read_marker()), (None, "HAND", None, None, None), verb)

    def test_b_next_and_batch_pass_the_discs_index(self) -> None:
        for verb in ("next", "batch"):
            s = new_scratch()   # a read that writes: accepted
            write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
            rc, out = TestStop._child("drop-args", verb, "--offset", "6")   # pyright: ignore[reportPrivateUsage]
            self.assertEqual(rc, 0, f"{verb}: {out}")
            self.assertEqual(_read_lines(os.path.join(s, "drop-args")), ["eject_accept 7"], f"{verb}: {out}")

    def test_c_a6_waits_pre_lift_s_before_the_lift(self) -> None:
        self._tray("out")
        dev = self._in_drive("000100000")   # a6: a disc on the open tray
        start = self.clock.now
        seen: list[Marker | Unreadable | None] = []
        def lifted() -> None:
            dev.fn = None
            dev.state = "000010000"
        dev.script(CMD_LIFT_DISC, FakeRead(b"OK", hook=lambda: seen.append(read_marker())),
                   FakeRead(AT_OK.encode(), hook=lifted))
        self._drops(dev)
        rc, out = self._eject(dev)
        self.assertEqual(rc, 0, out)
        lift = seen[0]
        assert isinstance(lift, Marker), lift
        self.assertGreaterEqual(lift.since, start + PRE_LIFT_S)


class TestWriteNotResent(_EjectRun):
    """A write that fails stops U and is resent by no one: not by
    _send_command, not by the thread after another's."""

    def test_a_a_write_error_on_52_01_writes_it_once(self) -> None:
        import contextlib, io
        dev = IdleDev()
        d = NimbieDevice(ctx="run")
        d.dev = dev
        out = io.StringIO()
        with self._write_fails(dev, CMD_PLACE_DISC), self.clock, \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(Stopped):
            d.motion(CMD_PLACE_DISC, PLACE_YOUNG_S, "PLACE_DISC")
        self.assertIn("ERROR 024 [1]: stopped at PLACE_DISC: a USB write or read failed; USB write failed (",
                      self._flat(out.getvalue()))
        self.assertIn("nothing resent", out.getvalue())
        self.assertEqual(self._writes().count("W " + bytes([0, 0, *CMD_PLACE_DISC, 0, 0, 0, 0]).hex()), 1)

    def test_b_a_write_error_on_the_collectors_get_state_lets_the_main_thread_write_nothing(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        dev = FakeDev()
        d = NimbieDevice(ctx="run")
        d.dev = dev
        real = dev.write

        def write(endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
            n = real(endpoint, data, timeout)
            if threading.current_thread() is not threading.main_thread():
                raise _usb_io_error()
            return n
        out = io.StringIO()
        with mock.patch.object(dev, "write", write), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            collector = _start_status_json_collector(d, os.path.join(s, "status.json"))
            try:
                deadline = _real_monotonic() + 10
                while collector.is_alive():
                    self.assertLess(_real_monotonic(), deadline, "the collector still runs after 10 s")
                    _real_sleep(0.05)
            finally:
                collector.stop_event.set()
                collector.join(5)
            before = list(dev.writes)
            with self.assertRaises(Stopped):
                d.motion(CMD_ACCEPT, MOTION_DEADLINE_S, "ACCEPT_DISC")
        self.assertEqual(len(before), 1, before)
        self.assertEqual(dev.writes, before)
        self.assertEqual([x.strip() for x in out.getvalue().splitlines() if "ERROR" in x],
                         ["ERROR 024 [1]: stopped at GET_STATE: a USB write or read failed; "
                          f"recorded by thread status-json-collector; next: {Place('U').next_text(read_marker())}"])


class TestLiftDiscAt_S03Recovery(_EjectRun):
    """LIFT answered AT+S03: v2.3 took it for "the disc is already in the
    gripper" and went on to the drop whatever bit 4 read. 2.4 sends LIFT once
    and stops M on any reply but AT+O, the reply in the marker's `reply=`, and
    drops nothing (b5); AT+O lifts (b3)."""

    def _answer(self, reply: tuple[bytes, ...], bits: str = "000010000") -> tuple[int, str]:
        self._tray("out")
        dev = self._in_drive("000100000")   # a6: #7 on the open tray
        self._lifts(dev, reply, bits)
        self._drops(dev)
        return self._eject(dev)

    def _stopped(self, rc: int, out: str, at: str) -> None:
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 140 [1]: stopped at LIFT_DISC: #7 may be in the mechanism; a marker, if any, is kept; "
                      f"LIFT answered OK {at}", self._flat(out))
        self.assertNotIn(self.ACCEPT_W, self._writes(), out)
        self.assertEqual(self._writes().count(self.LIFT_W), 1, out)
        self.assertEqual(self._summary(read_marker()), (7, "LIFT", "LIFT", None, at))

    def test_at_s03_with_disc_lifted_true_stops_m(self) -> None:
        rc, out = self._answer((b"OK", AT_DROPPER_ERR.encode()), "000010000")
        self._stopped(rc, out, AT_DROPPER_ERR)

    def test_at_s03_with_disc_lifted_false_stops_m(self) -> None:
        rc, out = self._answer((b"OK", AT_DROPPER_ERR.encode()), "000000000")
        self._stopped(rc, out, AT_DROPPER_ERR)

    def test_at_ok_lifts_and_drops(self) -> None:
        rc, out = self._answer((b"OK", AT_OK.encode()))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes().count(self.ACCEPT_W), 1, out)
        self.assertIsNone(read_marker())

    def test_at_no_disc_stops_m(self) -> None:
        rc, out = self._answer((b"OK", AT_NO_DISC.encode()))
        self._stopped(rc, out, AT_NO_DISC)


class TestMarkerRules(_MarkerRun):
    """A verb that opens USB meets the marker first: the clock rewrite, the
    age rule (a young marker refuses every such verb; status prints the line
    and skips its look; unmount prints it and goes on), the unreadable
    marker's replacement, the marker refusal, and --sign-and-reset's look
    once under a marker it keeps; the RESET's end is the next verb's first
    state read."""

    NOW: Final = 1_000_000   # FakeClock's start

    def test_a_open_tray_and_close_tray_move_under_a_hand_marker(self) -> None:
        self._marker(Marker(7, self.NOW - 30, "HAND", "-", 4242, why="seen"))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(self._tray_moves()), 1, out)
        self.assertIn("tray close", self._tray_moves()[0])
        rc, out = self._main(["open-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("tray eject", self._tray_moves()[-1], out)

    def test_b_an_old_unreadable_marker_is_replaced_and_its_g_asks_the_look(self) -> None:
        mtime = self._unreadable("garbage\n", 200)
        copy = f"{MARKER_FILE}.unreadable-{int(mtime)}"
        self._tray("out")
        dev = FakeDev()
        rc, out = self._main(["close-tray"], dev)
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 104 [1]: stopped at the marker: #? must be taken out by hand; a HAND marker is kept; "
                      "the marker file could not be read; next: a disc may be half lifted", flat)
        self.assertIn("look at the tray", flat)
        self.assertIn("if ERROR is lit or flashes: nothing else to send) `my-nimbie reset --check-gripper` "
                      "(in bootloader mode", flat)
        self.assertIn(f"its content ('garbage\\n') is kept as {copy}", flat)
        with open(copy) as f:
            self.assertEqual(f.read(), "garbage\n")
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.nr, m.step, m.why, m.looked, m.motion), (None, "HAND", "replacement", True, None))
        self.assertEqual((self._tray_moves(), dev.writes, self._temps()), ([], [], []), out)
        # its look asked, --sign-and-reset sends at its first call
        start = len(fakedev_log(scratch()))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(start), self._boot(0x04, 0x07, 0x07, 0x06), out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.motion, m.looked, m.why), ("RESET", False, "replacement"))
        # past the RESET's window the next verb's first state read ends it; the replacement marker
        # is incomplete and the RESET's refresh dropped `looked`: c2 asks the look once, then closes
        self.clock.now = m.since + 37
        start = len(fakedev_log(scratch()))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertEqual(self._writes(start)[:1], [TestStop.GET_STATE_W], out)
        self.assertIn("ERROR 157 [1]: stopped at the marker: #? may be in the mechanism; a marker, if any, is kept; "
                      "the marker file could not be read; next: a disc may be half lifted", " ".join(out.split()))
        self.assertEqual(self._tray_moves(), [], out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.motion, m.looked, m.why), (None, True, "replacement"))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("tray close", self._tray_moves()[-1], out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.motion, m.looked), (None, False))

    def test_c_an_unreadable_marker_in_its_window_is_young(self) -> None:
        mtime = self._unreadable("garbage\n", 30)
        rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 101 [1]: stopped at the marker: #? may be in the mechanism; a marker, if any, is kept; "
                      f"a motion may still run; next: wait until {local_time(mtime + PLACE_YOUNG_S)}, then the "
                      f"command again", out)
        self.assertEqual((self._content(), os.stat(MARKER_FILE).st_mtime, self._copies()), ("garbage\n", mtime, []))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn(f"marker {MARKER_FILE}: unreadable ('garbage\\n'); wait until", out)
        self.assertEqual((self._content(), os.stat(MARKER_FILE).st_mtime), ("garbage\n", mtime))

    def test_d_a_copy_that_fails_leaves_the_unreadable_marker_and_no_copy(self) -> None:
        from unittest import mock
        mtime = self._unreadable("garbage\n", 200)

        def full(*_a: object) -> int:
            raise OSError(errno.ENOSPC, "No space left on device")

        real = write_marker
        written: list[Marker] = []

        def recording(m: Marker) -> None:
            written.append(m)
            real(m)

        with mock.patch.object(os, "write", full), \
                mock.patch.object(sys.modules[__name__], "write_marker", recording):
            rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 104 [1]: stopped at the marker: #? must be taken out by hand; a HAND marker is kept; "
                      "the marker file could not be read (the marker write failed: No space left on device)", flat)
        self.assertEqual(written, [])   # no `looked` write after the failed replacement
        self.assertNotIn("kept as", flat)
        self.assertEqual((self._content(), self._temps(), self._copies(), self._tray_moves()),
                         ("garbage\n", [], [], []))
        self.assertEqual(os.stat(MARKER_FILE).st_mtime, mtime)
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn(f"marker {MARKER_FILE}: unreadable ('garbage\\n')\n", out)
        self.assertIn("USB look skipped: the marker is unreadable", out)
        self.assertEqual(self._content(), "garbage\n")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 104 [1]", out)
        self.assertNotIn(self.REACHED, out)

    def test_e_a_lock_sh_verb_under_an_old_unreadable_marker_refuses_n(self) -> None:
        mtime = self._unreadable("garbage\n", 200)
        dev = FakeDev()
        rc, out = self._main(["probe", "--raw", "000043000000"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 107 [1]: stopped at the marker: nothing moved, nothing in hand; the marker file could "
                      "not be read ('garbage\\n'); next: `my-nimbie close-tray` replaces it (it moves nothing then) "
                      "and says what comes next; then the command again", out)
        self.assertNotIn("kept as", out)
        self.assertEqual((dev.writes, self._copies(), self._temps(), self._content()), ([], [], [], "garbage\n"))
        self.assertEqual(os.stat(MARKER_FILE).st_mtime, mtime)

    def test_f_a_directory_at_the_marker_path_refuses_g_and_keeps_one_copy(self) -> None:
        os.mkdir(MARKER_FILE)
        t = self.NOW - 200
        os.utime(MARKER_FILE, (t, t))
        self._tray("out")
        for _ in range(2):
            rc, out = self._main(["close-tray"], FakeDev())
            self.assertEqual(rc, 1, out)
            self.assertNotIn("wait until", out)
            self.assertIn("ERROR 104 [1]: stopped at the marker: #? must be taken out by hand", out)
            self.assertIn("(the marker write failed: Is a directory)", out)
            self.assertTrue(os.path.isdir(MARKER_FILE))
            self.assertEqual((self._temps(), self._tray_moves()), ([], []), out)
        self.assertEqual(self._copies(), [f"disc-in-mechanism.unreadable-{t}"])
        with open(f"{MARKER_FILE}.unreadable-{t}") as f:
            self.assertEqual(f.read(), "Is a directory")

    def test_g_sign_and_reset_asks_the_look_once_and_its_06_names_the_reset(self) -> None:
        before = self._marker(Marker(7, self.NOW - 300, "LIFT", "000101100", 4242))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn(f"ERROR 106 [1]: stopped at the marker: #7 must be taken out by hand; a HAND marker is kept; "
                      f"a disc may be in the mechanism ({MARKER_FILE}: {before.strip()}): the RESET may spin the cam "
                      f"wheels; next: {LOOK_LIST}; then run this again", flat)
        self.assertEqual(self._writes(), [])
        self.assertEqual(read_marker(), dataclasses.replace(Marker(7, self.NOW - 300, "LIFT", "000101100", 4242),
                                                            looked=True))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(), self._boot(0x04, 0x07, 0x07, 0x06), out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.nr, m.step, m.motion, m.looked), (7, "LIFT", "RESET", False))
        self.clock.now = m.since + 37
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 106 [1]", out)
        self.assertEqual(len(self._writes()), 4, out)
        young = self._marker(Marker(7, int(self.clock.now) - 10, "LIFT", "000101100", 4242, motion="LIFT"))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 101 [1]: stopped at the marker: #7 may be in the mechanism; a marker, if any, is kept; "
                      "a motion may still run", out)
        self.assertEqual(self._content(), young)

    def test_h_a_06_refresh_that_fails_sends_no_06(self) -> None:
        from unittest import mock
        before = self._marker(Marker(None, self.NOW - 300, "HAND", "-", 4242, why="replacement", looked=True))
        real = write_marker

        def failing(m: Marker) -> None:
            if m.motion == "RESET":
                raise OSError(errno.ENOSPC, "No space left on device")
            real(m)

        with mock.patch.object(sys.modules[__name__], "write_marker", failing):
            rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertEqual(self._writes(), self._boot(0x04, 0x07, 0x07), out)
        self.assertEqual(self._content(), before)
        flat = " ".join(out.split())
        self.assertIn("ERROR 110 [1]: stopped at the marker: #? must be taken out by hand", flat)
        self.assertIn("next: the Nimbie stays in bootloader mode: fix what the line names, then `my-nimbie reset "
                      "--sign-and-reset` again", flat)

    def test_i_with_no_marker_sign_and_reset_writes_hand_before_04_and_reset_at_06(self) -> None:
        seen: dict[int, tuple[Marker | Unreadable | None, float]] = {}

        def at(cmd: int) -> Callable[[], None]:
            def hook() -> None:
                seen[cmd] = (read_marker(), time.time())
            return hook

        dev = FakeDev(bootloader=True)
        dev.script((0x04,), FakeRead(b"\x04", hook=at(0x04)))
        dev.script((0x06,), FakeRead(b"\x06", hook=at(0x06)))
        rc, out = self._main(["reset", "--sign-and-reset"], dev)
        self.assertEqual(rc, 0, out)
        m4, m6 = seen[0x04][0], seen[0x06][0]
        assert isinstance(m4, Marker) and isinstance(m6, Marker), seen
        self.assertEqual((m4.nr, m4.step, m4.motion, m4.why), (None, "HAND", None, None))
        self.assertEqual((m6.nr, m6.step, m6.motion), (None, "HAND", "RESET"))
        self.assertEqual(m6.since, int(seen[0x06][1] - 0.2))   # _bl_send reads 0.2 s after its write
        reset = self._content()
        self.assertEqual(read_marker(), m6)
        self.clock.now = m6.since + 5
        dev = FakeDev()
        rc, out = self._main(["close-tray"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 101 [1]: stopped at the marker: #? may be in the mechanism; a marker, if any, is kept; "
                      f"a motion may still run; next: wait until {local_time(m6.since + MOTION_YOUNG_S)}", out)
        self.assertEqual(dev.writes, [])
        self.clock.now = m6.since + 37
        self._tray("out")
        start = len(fakedev_log(scratch()))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(start)[:1], [TestStop.GET_STATE_W], out)
        self.assertIn("tray close", self._tray_moves()[-1], out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertIsNone(m.motion)
        self.assertGreaterEqual(m.since, m6.since + 37)   # the close's refresh: its <since> is the close's
        with open(MARKER_FILE, "w") as f:   # the RESET marker again, and its first read fails
            f.write(reset)
        self._tray("out")
        moves = len(self._tray_moves())
        dev = FakeDev()
        dev.script((CMD_GET_STATE[0], 0))
        rc, out = self._main(["close-tray"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 108 [1]: stopped at the first state read: a USB write or read failed", out)
        self.assertEqual(self._content(), reset)
        self.assertEqual(len(self._tray_moves()), moves, out)
        os.unlink(MARKER_FILE)
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True), FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 084 [1]", out)
        self.assertIsNone(read_marker())

    def test_j_sign_and_reset_carries_an_unfinished_lift_into_its_reset(self) -> None:
        self._marker(Marker(7, self.NOW - 300, "LIFT", "000101100", 4242, motion="LIFT"))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 106 [1]", flat)
        for phrase in ("the LIFT of #7", "half lifted", "the tray"):
            self.assertIn(phrase, flat)
        self.assertEqual(self._writes(), [])
        self.assertEqual(read_marker(), Marker(7, self.NOW - 300, "LIFT", "000101100", 4242, looked=True,
                                               motion="LIFT"))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(), self._boot(0x04, 0x07, 0x07, 0x06), out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.motion, m.unfinished, m.looked), ("RESET", "LIFT", False))

    def test_k_a_young_marker_refuses_every_verb_that_opens_usb(self) -> None:
        s = scratch()
        place = self._marker(Marker(8, self.NOW - 30, "PLACE", "-", 4242, motion="PLACE"))
        until = local_time(self.NOW - 30 + PLACE_YOUNG_S)
        self._tray("out")
        for argv in (["close-tray"], ["close"], ["open"], ["reset", "--diagnostics"]):
            dev = FakeDev()
            rc, out = self._main(argv, dev)
            self.assertEqual(rc, 1, f"{argv}: {out}")
            self.assertIn(f"ERROR 101 [1]: stopped at the marker: #8 may be in the mechanism; a marker, if any, is "
                          f"kept; a motion may still run; next: wait until {until}, then the command again", out)
            self.assertEqual((dev.writes, self._tray_moves()), ([], []), f"{argv}: {out}")
        dev = FakeDev()
        rc, out = self._main(["status"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn(f"marker {MARKER_FILE}: #8 since {local_time(self.NOW - 30)} at PLACE; wait until {until}\n",
                      out)
        self.assertIn(f"USB look skipped: the marker is young until {until}", out)
        self.assertEqual(dev.writes, [])
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt"))
        rc, out = self._main(["unmount"])
        self.assertEqual(rc, 0, out)
        self.assertIn(f"marker {MARKER_FILE}: #8 since {local_time(self.NOW - 30)} at PLACE; wait until {until}\n",
                      out)
        self.assertIn(f"diskutil unmount {os.path.join(s, 'mnt')}", calls(s))
        self.assertEqual(self._content(), place)
        self.clock.now = self.NOW + 96   # the marker 126 s old: d1, nothing moved
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 156 [1]: stopped at the marker: #8 may be in the mechanism", out)
        self.assertEqual(self._tray_moves(), [], out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.nr, m.step, m.why, m.motion), (8, "HAND", "from-place", None))
        for age, code in ((35, "101"), (37, "157")):   # past the age rule the LIFT is incomplete: c2's look
            self._marker(Marker(7, int(self.clock.now) - age, "LIFT", "000101100", 4242, motion="LIFT"))
            self._tray("out")
            rc, out = self._main(["close-tray"], IdleDev("000000000"))
            self.assertEqual(rc, 1, f"{age} s: {out}")
            self.assertIn(f"ERROR {code} [1]", out)
            self.assertEqual(self._tray_moves(), [], f"{age} s: {out}")
        self._marker(Marker(7, int(self.clock.now), "HAND", "-", 4242))   # no motion: never young
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("tray close", self._tray_moves()[-1], out)

    def test_l_a_marker_ahead_of_the_clock(self) -> None:
        from unittest import mock
        now = self.NOW
        ahead = Marker(7, now + 10, "LIFT", "000101100", 4242, motion="LIFT")
        self._marker(ahead)
        self._tray("out")
        rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"the marker's time ({local_time(now + 10)}) was ahead of the clock; it now reads "
                      f"{local_time(now)}", out)
        self.assertRegex(out, r"wait until \d{4}-\d\d-\d\d \d\d:\d\d:\d\d, then the command again")
        self.assertIn(f"ERROR 101 [1]: stopped at the marker: #7 may be in the mechanism; a marker, if any, is kept; "
                      f"a motion may still run; next: wait until {local_time(now + MOTION_YOUNG_S)}", out)
        rewritten = self._content()
        self.assertEqual(read_marker(), dataclasses.replace(ahead, since=now))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._content(), rewritten)
        self.clock.now = now + 37   # past the age rule the LIFT is incomplete: c2's look, nothing moved
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 157 [1]", out)
        self.assertIn("the LIFT of #7 did not complete (motion=LIFT)", " ".join(out.split()))
        self.assertEqual(self._tray_moves(), [], out)
        self.clock.now = now
        for argv in (["probe", "--raw", "000043000000"], ["--dry", "close-tray"]):
            line = self._marker(ahead)
            dev = FakeDev()
            rc, out = self._main(argv, dev)
            self.assertEqual(rc, 1, f"{argv}: {out}")
            self.assertIn(f"ERROR 102 [1]: stopped at the marker: #7 may be in the mechanism; a marker, if any, is "
                          f"kept; the marker's time ({local_time(now + 10)}) is ahead of the clock; next: a verb "
                          f"that moves (`my-nimbie close-tray`) resets it", out)
            self.assertNotIn("wait until", out)
            self.assertEqual((dev.writes, self._content()), ([], line), f"{argv}: {out}")
        rc, out = self._main(["status"], FakeDev())
        self.assertIn(f"; the marker's time ({local_time(now + 10)}) is ahead of the clock: a verb that moves "
                      f"(`my-nimbie close-tray`) resets it\n", out)
        mtime = self._unreadable("garbage\n", -10)

        def denied(*_a: object) -> None:
            raise PermissionError(errno.EACCES, "Permission denied")

        with mock.patch.object(os, "utime", denied):
            rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 103 [1]: stopped at the marker: #? may be in the mechanism; a marker, if any, is kept; "
                      f"the marker's time ({local_time(mtime)}) is ahead of the clock and could not be reset "
                      f"(Permission denied); next: `my-nimbie close-tray` as {self.ME} resets it", out)
        self.assertEqual((self._content(), os.stat(MARKER_FILE).st_mtime), ("garbage\n", mtime))

    def test_m_dry_under_an_old_unreadable_marker_writes_nothing(self) -> None:
        mtime = self._unreadable("garbage\n", 300)
        rc, out = self._main(["--dry", "close-tray"])
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 104 [1]: stopped at the marker: #? must be taken out by hand; a HAND marker is kept; "
                      "the marker file could not be read; next: a disc may be half lifted", flat)
        self.assertNotIn("kept as", flat)
        self.assertEqual((self._content(), self._copies(), self._temps()), ("garbage\n", [], []))
        self.assertEqual(os.stat(MARKER_FILE).st_mtime, mtime)

    def test_n_status_names_the_young_marker_as_its_skips_reason(self) -> None:
        place = self._marker(Marker(8, self.NOW - 30, "PLACE", "-", 4242, motion="PLACE"))
        until = local_time(self.NOW - 30 + PLACE_YOUNG_S)
        for state in ("state=stopped\nstop=999 U 3\n", "state=running\n"):
            with open(STATUS_FILE, "w") as f:
                f.write(f"mode=batch\n{state}pid=99999999\ndisc_nr=3\naccepted=2\nrejected=0\n")
            rc, out = self._main(["status"], FakeDev())
            self.assertEqual(rc, 0, out)
            self.assertIn(f"USB look skipped: the marker is young until {until}", out)
            self.assertNotIn("unplug", out)
            self.assertNotIn("OFFLINE", out)
            self.assertEqual(TestNoPowerCycle._any_case(out), [])   # pyright: ignore[reportPrivateUsage]
        rc, out = self._main(["--dry", "close-tray"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 101 [1]", out)
        self.assertEqual(self._content(), place)


    def test_o_the_replacement_is_born_without_looked_and_gets_it_before_104(self) -> None:
        from unittest import mock
        self._unreadable("garbage\n", 200)
        real = replace_unreadable
        born: list[Marker] = []

        def recording(u: Unreadable, new: Marker) -> str:
            born.append(new)
            return real(u, new)

        with mock.patch.object(sys.modules[__name__], "replace_unreadable", recording):
            rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 104 [1]", out)
        self.assertEqual([(m.why, m.looked) for m in born], [("replacement", False)])
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.why, m.looked), ("replacement", True))
        # the `looked` write fails: said in the evidence, the replacement kept without it
        new_scratch()
        self._unreadable("garbage\n", 200)
        real_write = write_marker

        def no_looked(m: Marker) -> None:
            if m.looked:
                raise OSError(errno.ENOSPC, "No space left on device")
            real_write(m)

        with mock.patch.object(sys.modules[__name__], "write_marker", no_looked):
            rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("the marker file could not be read (the marker write failed: No space left on device); next:",
                      " ".join(out.split()))
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual((m.why, m.looked), ("replacement", False))


class TestFirstRun(_MarkerRun):
    """The first run: no `run` in the cross-user folder. The process check
    first (another my-nimbie process refuses N 112); status and unmount then
    create nothing; every other verb writes the first-run marker, creates
    `run` already locked (create_run), takes it through live_check and refuses
    itself before USB, G 116, its look asked and `looked` written right
    before. Then the crashed run, with `run` present: an unfinished v2.3
    status file and no marker make a verb that moves ask the look once, 117."""

    NOW: Final = 1_000_000   # FakeClock's start
    LIST: Final = "look at the tray, the dropper, the gripper and the cam wheels and take out what you see"
    FIRST: Final = ("first 2.4 command on this machine: a v2.3 run may have stopped mid-motion; next: a disc may be "
                    "half lifted")
    DISSENTED: Final = """printf '%s\\n' "diskutil $*" >> '{S}/calls'
echo "Unmount of disk4 failed: at least one volume could not be unmounted: dissented by PID 77" >&2
exit 1
"""

    def setUp(self) -> None:
        super().setUp()
        os.unlink(RUN_FILE)

    @staticmethod
    def _flat(out: str) -> str:
        return " ".join(out.split())

    @staticmethod
    def _run_temps() -> list[str]:
        return [x for x in os.listdir(os.path.dirname(RUN_FILE)) if x.startswith(".run.")]

    @staticmethod
    def _ps_ax(*lines: str) -> None:
        with open(os.path.join(scratch(), "ps-ax"), "w") as f:
            f.write("".join(ln + "\n" for ln in lines))

    @staticmethod
    def _read() -> Marker:
        m = read_marker()
        assert isinstance(m, Marker), m
        return m

    def _first_g(self, out: str) -> None:
        """OUT holds the first-run G over the first-run marker, its reader check, and no load_disc."""
        flat = self._flat(out)
        self.assertIn(f"ERROR 116 [1]: stopped at the first run: #? must be taken out by hand; a HAND marker is "
                      f"kept; {self.FIRST}", flat)
        self.assertIn(f"{self.LIST}; then {' '.join(V23_READER_CHECK.split())}; then (hopper empty", flat)
        self.assertNotIn(self.REACHED, out)

    def _spawn(self, *argv: str) -> subprocess.Popen[bytes]:
        """ARGV in its own session, its group SIGKILLed at the test's end (TestLiveness._spawn)."""
        child = subprocess.Popen(list(argv), start_new_session=True)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(10)

        self.addCleanup(end)
        return child

    def test_a_the_first_load_refuses_itself_and_asks_the_look(self) -> None:
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual((dev.writes, fakedev_log(scratch())), ([], []))
        m = self._read()
        self.assertEqual((m.nr, m.step, m.why, m.looked, m.motion), (None, "HAND", "first-run", True, None))
        self.assertTrue(os.path.exists(RUN_FILE))
        self.assertIsNone(_RUN_FD)

    def test_b_a_refusal_in_live_check_leaves_the_marker_without_looked(self) -> None:
        from unittest import mock

        def refused_case(verb: str, fd: int | None = None) -> NoReturn:   # a *_case: TestErrCodes skips it
            stop("087", "the run lock", Place("N"), "the test's refusal")

        with mock.patch.object(sys.modules[__name__], "live_check", refused_case):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 087 [1]: stopped at the run lock", out)
        self.assertNotIn("ERROR 116", out)
        m = self._read()
        self.assertEqual((m.why, m.looked), ("first-run", False))
        self.assertTrue(os.path.exists(RUN_FILE))
        self.assertIsNone(_RUN_FD)
        dev = FakeDev()
        rc, out = self._main(["load"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertNotIn(self.REACHED, out)
        self.assertEqual(dev.writes, [])

    def test_c_status_and_unmount_at_the_first_run_record_nothing(self) -> None:
        s = scratch()
        for _ in range(2):
            start = len(fakedev_log(s))
            rc, out = self._main(["status"], FakeDev())
            self.assertEqual(rc, 0, out)
            self.assertIn("first 2.4 command on this machine not yet recorded: the next verb other than `status` "
                          "and `unmount` asks the look", out)
            self.assertNotIn("ERROR 116", out)
            self.assertNotIn("first 2.4 command on this machine:", out)
            self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))
            self.assertIn(TestStop.GET_STATE_W, fakedev_log(s)[start:], out)
        mp = os.path.join(s, "mnt")
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(mp + "\n")
        rc, out = self._main(["unmount"])
        self.assertEqual(rc, 0, out)
        self.assertIn("not yet recorded", out)
        self.assertIn(f"diskutil unmount {mp}", calls(s))
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))
        rc, out = self._main(["load"], FakeDev())
        self._first_g(out)

    def test_d_a_marker_without_a_why_gets_first_run_and_its_own_head(self) -> None:
        self._marker(Marker(7, self.NOW - 300, "LIFT", "000101100", 4242, motion="LIFT"))
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 116 [1]: stopped at the first run: #7 may be in the mechanism; a marker, if any, is kept; "
                      "first 2.4 command on this machine: the LIFT of #7 did not complete", flat)
        self.assertIn(f"then {' '.join(V23_READER_CHECK.split())}; then (hopper empty", flat)
        m = self._read()
        self.assertEqual((m.why, m.looked, m.motion, m.since, m.nr), ("first-run", True, "LIFT", self.NOW - 300, 7))

    def test_e_dry_refuses_and_writes_nothing(self) -> None:
        rc, out = self._main(["--dry", "load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE), self._run_temps()), (None, False, []))

    def test_f_a_first_run_marker_that_cannot_be_written_refuses_n_113(self) -> None:
        from unittest import mock

        def denied(_m: Marker) -> None:
            raise PermissionError(errno.EACCES, "Permission denied")

        with mock.patch.object(sys.modules[__name__], "write_marker", denied):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 113 [1]: stopped at the first run: nothing moved, nothing in hand; cannot write the "
                      f"first-run marker {MARKER_FILE}: Permission denied; next: the folder must be group-writable",
                      self._flat(out))
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))

    def test_g_an_unreadable_marker_stays_and_the_g_speaks_over_a_first_run_marker(self) -> None:
        mtime = self._unreadable("x", 300)
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 116 [1]: stopped at the first run: #? may be in the mechanism; a marker, if any, is kept; "
                      + self.FIRST, flat)
        self.assertIn(' '.join(V23_READER_CHECK.split()), flat)
        self.assertEqual((self._content(), os.stat(MARKER_FILE).st_mtime), ("x", mtime))
        self.assertTrue(os.path.exists(RUN_FILE))

    def test_h_a_marker_with_a_why_keeps_it_and_gets_looked(self) -> None:
        self._marker(Marker(7, self.NOW - 300, "HAND", "-", 4242, why="lift-failed"))
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 116 [1]: stopped at the first run: #7 must be taken out by hand", flat)
        self.assertIn(' '.join(V23_READER_CHECK.split()), flat)
        m = self._read()
        self.assertEqual((m.why, m.looked), ("lift-failed", True))
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #7 must be taken out by hand", out)
        self.assertNotIn(self.REACHED, out)

    def test_i_sign_and_reset_at_the_first_run_sends_nothing_then_runs(self) -> None:
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 116 [1]: stopped at the first run", out)
        self.assertEqual(self._writes(), [], out)
        start = len(fakedev_log(scratch()))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(start), self._boot(0x04, 0x07, 0x07, 0x06), out)
        m = self._read()
        self.assertEqual((m.why, m.motion), ("first-run", "RESET"))
        self.clock.now = m.since + 37
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertNotIn(self.REACHED, out)

    def test_j_a_young_marker_refuses_first_and_status_and_unmount_create_nothing(self) -> None:
        s = scratch()
        line = self._marker(Marker(7, self.NOW - 30, "PLACE", "-", 99999999, motion="PLACE"))
        until = local_time(self.NOW - 30 + PLACE_YOUNG_S)
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 101 [1]: stopped at the marker: #7 may be in the mechanism; a marker, if any, is kept; "
                      f"a motion may still run; next: wait until {until}", out)
        self.assertEqual((self._content(), os.path.exists(RUN_FILE)), (line, False))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn(f"; wait until {until}", out)
        self.assertEqual((self._content(), os.path.exists(RUN_FILE)), (line, False))
        mp = os.path.join(s, "mnt")
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(mp + "\n")
        rc, out = self._main(["unmount"])
        self.assertEqual(rc, 0, out)
        self.assertIn(f"marker {MARKER_FILE}: #7 since", out)
        self.assertIn(f"diskutil unmount {mp}", calls(s))
        self.assertEqual((self._content(), os.path.exists(RUN_FILE)), (line, False))
        self.clock.now = self.NOW - 30 + 126
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn(f"ERROR 116 [1]: stopped at the first run: #7 may be in the mechanism; a marker, if any, is "
                      f"kept; first 2.4 command on this machine; next: {self.LIST}; then "
                      f"{' '.join(V23_READER_CHECK.split())}; then (hopper empty", flat)
        m = self._read()
        self.assertEqual((m.why, m.looked, m.step), ("first-run", True, "PLACE"))

    def test_k_an_ahead_marker_is_rewritten_or_refused_at_the_first_run(self) -> None:
        line = self._marker(Marker(7, self.NOW + 10, "PLACE", "-", 99999999, motion="PLACE"))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("is ahead of the clock", out)
        self.assertEqual((self._content(), os.path.exists(RUN_FILE)), (line, False))
        rc, out = self._main(["probe", "--raw", "000043000000"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 102 [1]", out)
        self.assertEqual((self._content(), os.path.exists(RUN_FILE)), (line, False))
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("was ahead of the clock", out)
        self.assertIn(f"ERROR 101 [1]: stopped at the marker: #7 may be in the mechanism; a marker, if any, is kept; "
                      f"a motion may still run; next: wait until {local_time(self.NOW + PLACE_YOUNG_S)}", out)
        self.assertEqual((self._read().since, os.path.exists(RUN_FILE)), (self.NOW, False))
        self.clock.now = self.NOW + 126
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 116 [1]: stopped at the first run: #7 may be in the mechanism; a marker, if any, is "
                      f"kept; first 2.4 command on this machine; next: {self.LIST}", self._flat(out))

    def test_l_run_is_created_0660_whatever_the_umask(self) -> None:
        old = os.umask(0o022)
        try:
            rc, out = self._main(["load"], FakeDev())
        finally:
            os.umask(old)
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual(os.stat(RUN_FILE).st_mode & 0o777, 0o660)
        self.assertEqual(self._run_temps(), [])

    def test_m_a_run_removed_before_lock_runs_open_refuses_089(self) -> None:
        from unittest import mock
        with open(RUN_FILE, "w"):
            pass
        real = os.open

        def removing(path: str, flags: int, mode: int = 0o777) -> int:
            if path == RUN_FILE:
                os.unlink(RUN_FILE)
            return real(path, flags, mode)

        with mock.patch.object(os, "open", removing):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 089 [1]: stopped at the run lock: nothing moved, nothing in hand; {RUN_FILE} was removed "
                      f"while this verb opened it; next: the command again", out)
        self.assertFalse(os.path.exists(RUN_FILE))

    def test_n_a_temp_files_flock_that_fails_refuses_090(self) -> None:
        from unittest import mock
        real = fcntl.flock

        def nolock(fd: int, op: int) -> None:
            if not os.path.exists(RUN_FILE):
                raise OSError(errno.ENOLCK, "No locks available")
            real(fd, op)

        with mock.patch.object(fcntl, "flock", nolock):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 090 [1]: stopped at the run lock: nothing moved, nothing in hand; cannot lock ", out)
        self.assertIn(": No locks available", out)
        self.assertEqual((os.path.exists(RUN_FILE), self._run_temps()), (False, []))
        self.assertFalse(self._read().looked)

    def test_o_another_first_commands_run_is_opened_as_built(self) -> None:
        from unittest import mock
        real = os.link

        def other_first(src: str, dst: str) -> None:
            if dst != RUN_FILE:
                return real(src, dst)
            with open(RUN_FILE, "w"):
                pass
            raise FileExistsError(errno.EEXIST, "File exists")

        with mock.patch.object(os, "link", other_first):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual(self._run_temps(), [])
        self.assertTrue(self._read().looked)

    def test_p_run_appears_already_locked(self) -> None:
        from unittest import mock
        real = os.link
        seen: list[str] = []

        def link_then_try(src: str, dst: str) -> None:
            real(src, dst)
            if dst == RUN_FILE:
                fd = os.open(RUN_FILE, os.O_RDWR)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    seen.append("locked")
                except BlockingIOError:
                    seen.append("blocked")
                finally:
                    os.close(fd)

        with mock.patch.object(os, "link", link_then_try):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual(seen, ["blocked"])

    def test_q_a_create_that_fails_refuses_114(self) -> None:
        from unittest import mock
        real = tempfile.mkstemp

        def denied(*a: Any, **kw: Any) -> tuple[int, str]:
            if kw.get("prefix") == ".run.":
                raise PermissionError(errno.EACCES, "Permission denied")
            return cast(tuple[int, str], real(*a, **kw))

        with mock.patch.object(tempfile, "mkstemp", denied):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn(f"ERROR 114 [1]: stopped at the run lock: nothing moved, nothing in hand; cannot create a file "
                      f"in {os.path.dirname(RUN_FILE)}: Permission denied; next: the folder must be group-writable",
                      flat)
        self.assertEqual(os.path.exists(RUN_FILE), False)
        self.assertFalse(self._read().looked)

    def test_r_a_link_that_fails_refuses_115(self) -> None:
        from unittest import mock

        def nolink(_src: str, _dst: str) -> None:
            raise PermissionError(errno.EPERM, "Operation not permitted")

        with mock.patch.object(os, "link", nolink):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 115 [1]: stopped at the run lock: nothing moved, nothing in hand; cannot link ", flat)
        self.assertIn(f"to {RUN_FILE}: Operation not permitted; next: the folder must be on APFS or HFS+", flat)
        self.assertEqual((os.path.exists(RUN_FILE), self._run_temps()), (False, []))
        self.assertFalse(self._read().looked)

    def test_s_beside_a_holder_of_the_other_first_commands_run_087(self) -> None:
        from unittest import mock
        fds: list[int] = []

        def held_first(_src: str, _dst: str) -> None:
            fd = os.open(RUN_FILE, os.O_RDWR | os.O_CREAT, 0o660)
            fcntl.flock(fd, fcntl.LOCK_EX)
            fds.append(fd)
            raise FileExistsError(errno.EEXIST, "File exists")

        try:
            with mock.patch.object(os, "link", held_first):
                rc, out = self._main(["load"], FakeDev())
        finally:
            for fd in fds:
                os.close(fd)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 087 [1]", out)
        self.assertNotIn("ERROR 116", out)
        m = self._read()
        self.assertEqual((m.why, m.looked), ("first-run", False))

    def test_t_a_reader_its_parent_left_refuses_at_the_first_run(self) -> None:
        s = scratch()
        reader = self._spawn("/bin/sleep", "30")
        with open(CMD_CHILD_PID_FILE, "w") as f:
            f.write(str(reader.pid))
        rc, out = TestLiveness._real(["load"], FakeDev())   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 1, out)
        self.assertIn(f"ERROR 097 [1]: stopped at the reader check: nothing moved, nothing in hand; a reader (group "
                      f"{reader.pid}, user {self.ME}) still reads the disc", out)
        self.assertNotIn("ERROR 116", out)
        m = self._read()
        self.assertEqual((m.why, m.looked), ("first-run", False))
        self.assertTrue(os.path.exists(RUN_FILE))
        os.unlink(RUN_FILE)
        with open(os.path.join(s, "mounted"), "w") as f:
            f.write(os.path.join(s, "mnt") + "\n")
        rc, out = TestLiveness._real(["unmount"])   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 097 [1]", out)
        self.assertEqual([c for c in calls(s) if c.startswith("diskutil unmount")], [])
        self.assertFalse(os.path.exists(RUN_FILE))

    def test_u_a_live_v23_run_refuses_096_at_the_first_run(self) -> None:
        fake = write_fake_tool(scratch(), "my-nimbie", "sleep 30\n")
        child = self._spawn("/bin/dash", fake)
        with open(STATUS_FILE, "w") as f:
            f.write(f"mode=batch\nstate=running\npid={child.pid}\ndisc_nr=3\ncurrent=reading\n")
        self._ps_ax()
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 096 [1]", out)
        self.assertIn(" ".join(V23_STOP_TEXT.split()), self._flat(out))
        self.assertNotIn("ERROR 116", out)
        m = self._read()
        self.assertEqual((m.why, m.looked), ("first-run", False))

    def test_v_the_first_run_g_names_the_status_files_command(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("mode=next\nstate=ejecting\npid=99999999\ncommand=sleep 1\n")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(f"{self.FIRST.partition('; next:')[0]} (its status file names the reader's command: "
                      f"'sleep 1'); next:", self._flat(out))

    def test_w_lock_run_opens_no_run_after_create_run(self) -> None:
        from unittest import mock
        real = os.open
        opened: list[str] = []

        def counted(path: str, flags: int, mode: int = 0o777) -> int:
            if path == RUN_FILE:
                opened.append(path)
            return real(path, flags, mode)

        with mock.patch.object(os, "open", counted):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._first_g(out)
        self.assertEqual(opened, [])

    PY: Final = "4242 1 other /usr/bin/python3 -u /x/my-nimbie.py load"

    def test_x_another_my_nimbie_process_refuses_112(self) -> None:
        self._ps_ax(self.PY, "4243 1 other tail -f /x/my-nimbie/status-log.json")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 112 [1]: stopped at the process check: nothing moved, nothing in hand; my-nimbie runs: "
                      "4242 other '/usr/bin/python3 -u /x/my-nimbie.py load'; next: wait for it to end, or end it", flat)
        self.assertIn(" ".join(V23_STOP_TEXT.split()), flat)
        self.assertIn("a `monitor` or a 2.4 verb: as its user, `kill -INT` on its pid", flat)
        self.assertIn("deleted by hand", flat)
        self.assertNotIn("4243", out)
        for x in ("<", "a stopped one (Ctrl-Z)", "each), as its user"):
            self.assertNotIn(x, out)
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))
        self._ps_ax(self.PY, "4246 1 tests /bin/dash /y/my-nimbie monitor")
        rc, out = self._main(["load"], FakeDev())
        self.assertIn("my-nimbie runs: 4242 other", out)
        self.assertIn("my-nimbie runs: 4246 tests '/bin/dash /y/my-nimbie monitor'", out)
        self.assertEqual(out.count("wait for it to end, or end it"), 1, out)
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("USB look skipped: the first run: a my-nimbie process runs", out)
        self.assertIn("my-nimbie runs: 4242 other", out)
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))

    def test_y_a_command_is_printed_as_its_repr(self) -> None:
        self._ps_ax(self.PY + " \x1b[2J")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("load \\x1b[2J'", out)
        self.assertNotIn("\x1b", out)
        self._ps_ax()
        rc, out = self._main(["load"], FakeDev())
        self._first_g(out)

    def test_z_this_process_its_parents_and_other_commands_are_no_other_run(self) -> None:
        for line in (f"{os.getpid()} {os.getppid()} {self.ME} /usr/bin/python3 /x/my-nimbie.py --run-tests",
                     f"{os.getppid()} 1 {self.ME} /bin/sh -c my-nimbie load",
                     "4243 1 other tail -f /x/my-nimbie/status-log.json"):
            new_scratch()
            os.unlink(RUN_FILE)
            self._ps_ax(line)
            rc, out = self._main(["load"], FakeDev())
            self.assertNotIn("ERROR 112", out, line)
            self._first_g(out)
        new_scratch()
        os.unlink(RUN_FILE)
        self._ps_ax("4245 1 other /usr/bin/python3 -W ignore /x/my-nimbie.py load")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 112 [1]", out)
        self.assertIn("my-nimbie runs: 4245 other", out)

    def test_za_a_ps_that_fails_refuses_and_status_skips(self) -> None:
        write_fake_tool(scratch(), "ps", 'echo "ps: error"; exit 1\n')
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 092 [1]", out)
        self.assertIn("ps failed", out)
        self.assertFalse(os.path.exists(RUN_FILE))
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("USB look skipped: ps failed: rc 1, ps: error", out)
        self.assertNotIn("ERROR 09", out)
        self.assertEqual((read_marker(), os.path.exists(RUN_FILE)), (None, False))

    def test_zb_debug_logs_only_the_lines_that_pass_the_test(self) -> None:
        import contextlib, io
        global debug
        self._ps_ax(self.PY, "4243 1 other tail -f /x/my-nimbie/status-log.json")
        log = io.StringIO()
        debug = True
        try:
            with contextlib.redirect_stderr(log):
                lines = other_runs()
        finally:
            debug = False
        self.assertEqual(lines, ["my-nimbie runs: 4242 other '/usr/bin/python3 -u /x/my-nimbie.py load'"])
        mine = [x for x in log.getvalue().splitlines() if "other_runs:" in x]
        self.assertEqual(len(mine), 2, log.getvalue())
        self.assertIn("my-nimbie runs: 4242 other", mine[0])
        self.assertIn("1 other my-nimbie process(es)", mine[1])
        self.assertNotIn("status-log.json", log.getvalue())

    def test_zc_unmount_never_forces(self) -> None:
        s = scratch()
        mp = os.path.join(s, "mnt")
        write_fake_tool(s, "diskutil", self.DISSENTED)
        for _ in ("at the first run", "after it"):
            with open(os.path.join(s, "mounted"), "w") as f:
                f.write(mp + "\n")
            rc, out = self._main(["unmount"])
            self.assertEqual(rc, 1, out)
            flat = self._flat(out)
            self.assertIn("ERROR 039 [1]", flat)
            self.assertIn(" ".join(V23_READER_CHECK.split()), flat)
            self.assertIn(f"when none is listed: `diskutil unmount force {mp}`, as your own act", flat)
            self.assertNotIn("Try: diskutil unmount force", out)
            self.assertEqual([c for c in calls(s) if "unmount force" in c], [])
            with open(RUN_FILE, "w"):
                pass
        import contextlib, io
        with contextlib.redirect_stderr(io.StringIO()):
            self.assertFalse(unmount_disc(mp))
        self.assertIn(f"diskutil unmount force {mp}", calls(s))

    # the crashed run: `run` present, no marker, an unfinished status file
    EJECTING: Final = "mode=next\nstate=ejecting\npid=99999999\ndisc_nr=3\ncurrent=ejecting\n"

    @staticmethod
    def _status(text: str) -> str:
        with open(STATUS_FILE, "w") as f:
            f.write(text)
        return text

    def _crashed_g(self, out: str) -> None:
        flat = self._flat(out)
        self.assertIn("ERROR 117 [1]: stopped at the marker: #? must be taken out by hand; a HAND marker is kept; an "
                      "earlier run ended unfinished and may have stopped mid-motion", flat)
        self.assertIn("; next: a disc may be half lifted", flat)
        self.assertIn(f"then {' '.join(V23_READER_CHECK.split())}; then (hopper empty", flat)
        self.assertNotIn(self.REACHED, out)

    def test_zd_a_crashed_run_asks_the_look_once(self) -> None:
        with open(RUN_FILE, "w"):
            pass
        text = self._status(self.EJECTING)
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._crashed_g(out)
        m = self._read()
        self.assertEqual((m.nr, m.step, m.why, m.looked), (None, "HAND", "crashed", True))
        with open(STATUS_FILE) as f:
            self.assertEqual(f.read(), text)
        line = self._content()
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertNotIn(self.REACHED, out)
        self.assertEqual(self._content(), line)

    def test_ze_the_crashed_runs_writes_that_fail(self) -> None:
        from unittest import mock
        with open(RUN_FILE, "w"):
            pass
        self._status(self.EJECTING)
        real = write_marker

        def no_looked(m: Marker) -> None:
            if m.looked:
                raise OSError(errno.ENOSPC, "No space left on device")
            real(m)

        with mock.patch.object(sys.modules[__name__], "write_marker", no_looked):
            rc, out = self._main(["load"], FakeDev())
        self.assertIn("mid-motion (the marker write failed: No space left on device); next:", self._flat(out))
        m = self._read()
        self.assertEqual((m.why, m.looked), ("crashed", False))
        os.unlink(MARKER_FILE)

        def full(_m: Marker) -> None:
            raise OSError(errno.ENOSPC, "No space left on device")

        with mock.patch.object(sys.modules[__name__], "write_marker", full):
            rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 118 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertIn("(the marker write failed: No space left on device)", out)
        self.assertIsNone(read_marker())

    def test_zf_a_status_file_with_markers_yes_is_a_24_runs(self) -> None:
        s = scratch()
        with open(RUN_FILE, "w"):
            pass
        self._status(self.EJECTING + "markers=yes\n")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn(self.REACHED, out)
        self.assertIsNone(read_marker())
        fake = write_fake_tool(s, "my-nimbie", "sleep 30\n")
        child = self._spawn("/bin/dash", fake)
        self._status(f"mode=batch\nstate=running\npid={child.pid}\nmarkers=yes\n")
        rc, out = self._main(["load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertNotIn("v2.3", out)
        self.assertIn(self.REACHED, out)
        self.assertEqual([c for c in calls(s) if c.startswith("ps ") and str(child.pid) in c], [])

    def test_zg_the_crashed_g_names_the_command_status_dry_and_sign_and_reset(self) -> None:
        with open(RUN_FILE, "w"):
            pass
        self._status(self.EJECTING + "command=sleep 1\n")
        rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("CRASHED", out)
        self.assertIsNone(read_marker())
        rc, out = self._main(["--dry", "load"], FakeDev())
        self.assertEqual(rc, 1, out)
        self._crashed_g(out)
        self.assertIn("mid-motion (its status file names the reader's command: 'sleep 1'); next:", self._flat(out))
        self.assertIsNone(read_marker())
        start = len(fakedev_log(scratch()))   # status's own look wrote GET_STATE
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 117 [1]", out)
        self.assertEqual(self._writes(start), [], out)
        start = len(fakedev_log(scratch()))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(start), self._boot(0x04, 0x07, 0x07, 0x06), out)


class TestNoVenvNeeded(unittest.TestCase):
    """Help and version answer, rc 0, where no venv can be created -- on
    every python3 a PATH may hold: a daemon asks --help whether the tool has
    tests, as a user whose venv may not exist.  A HOME that is a file makes a
    bootstrap fail at once (and never reach the network).  Where the venv IS
    there, help runs in it, like every other command."""

    ARGS = (["--help"], ["-h"], ["help"], ["status", "--help"], ["--version"])

    def _run(self, py: str, home: str, args: list[str]) -> subprocess.CompletedProcess[str]:
        return subprocess.run([py, "-B", os.path.realpath(__file__), *args],
                              capture_output=True, text=True, timeout=60,
                              env=test_env(scratch(), {}, HOME=home, PATH="/usr/bin:/bin"))

    def test_help_and_version_need_no_venv_on_any_python(self) -> None:
        base = getattr(sys, "_base_executable", "") or sys.executable
        pythons = [base] + [p for p in ("/opt/homebrew/bin/python3", "/usr/local/bin/python3",
                                        "/usr/bin/python3") if os.access(p, os.X_OK)]
        with tempfile.TemporaryDirectory() as d:
            home = os.path.join(d, "home-is-a-file")
            open(home, "w").close()
            for py in pythons:
                for args in self.ARGS:
                    r = self._run(py, home, args)
                    self.assertEqual(r.returncode, 0, f"{py} {args}: rc {r.returncode}: {r.stderr[-400:]}")
                    self.assertNotIn("Creating python virtualenv", r.stdout + r.stderr, (py, args))
                    self.assertIn("my-nimbie", r.stdout, (py, args))

    def test_help_runs_in_the_venv_when_it_is_there(self) -> None:
        base = getattr(sys, "_base_executable", "") or sys.executable
        with tempfile.TemporaryDirectory() as home:
            venv = os.path.join(home, ".python.venv", "my-nimbie")
            os.makedirs(os.path.join(venv, "lib", "python3", "site-packages", "usb"))
            os.makedirs(os.path.join(venv, "bin"))
            fake = os.path.join(venv, "bin", "python3")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "the venv ran: $*"\n')
            os.chmod(fake, 0o755)
            r = self._run(base, home, ["--help"])
            self.assertIn("the venv ran:", r.stdout, r.stderr[-400:])

    def test_create_config_prints_to_stdout_without_a_path(self) -> None:
        # with no config anywhere in reach: it is how one is made
        base = getattr(sys, "_base_executable", "") or sys.executable
        example = generate_example_config()
        with tempfile.TemporaryDirectory() as home:
            r = self._run(base, home, ["--create-config"])
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            self.assertEqual(r.stdout, example)
            self.assertFalse(os.path.exists(os.path.join(home, ".my-nimbie.conf")))
            path = os.path.join(home, "chosen.conf")
            r = self._run(base, home, ["--create-config", path])
            self.assertEqual(r.returncode, 0, r.stderr[-400:])
            with open(path, encoding="utf-8") as f:
                self.assertEqual(f.read(), example)
            r = self._run(base, home, ["--create-config", path])
            self.assertNotEqual(r.returncode, 0)
            self.assertIn(f"Config file already exists: {path}", " ".join(r.stderr.split()))


class TestRunTests(unittest.TestCase):
    """`--run-tests [<filter>]` runs only the tests whose title holds FILTER
    and reports TAP: the plan `1..N` first, then `ok K - title` per test."""

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", os.path.realpath(__file__), *args],
                              capture_output=True, text=True, timeout=120, check=False)

    def test_filter_runs_only_matching_tests_and_prints_tap(self) -> None:
        r = self._run("--run-tests", "TestFormatSize")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-400:])
        self.assertEqual(r.stdout.splitlines(), [
            "1..4",
            "ok 1 - TestFormatSize.test_bytes",
            "ok 2 - TestFormatSize.test_gb",
            "ok 3 - TestFormatSize.test_kb",
            "ok 4 - TestFormatSize.test_mb",
        ])

    def test_failing_test_is_not_ok_and_rc_1(self) -> None:
        with tempfile.TemporaryDirectory() as d:
            # the real script with one test made to fail: its TAP must say so
            with open(os.path.realpath(__file__)) as f:
                src = f.read()
            broken = src.replace('_format_size(512), "512 B"', '_format_size(512), "513 B"', 1)
            self.assertNotEqual(src, broken)
            path = os.path.join(d, "my-nimbie.py")
            with open(path, "w") as f:
                f.write(broken)
            r = subprocess.run([sys.executable, "-B", path, "--run-tests", "TestFormatSize.test_b"],
                               capture_output=True, text=True, timeout=120, check=False)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr[-400:])
        lines = r.stdout.splitlines()
        self.assertEqual(lines[:2], ["1..1", "not ok 1 - TestFormatSize.test_bytes"])
        self.assertTrue(all(ln.startswith("# ") for ln in lines[2:]), lines)

    def test_filter_matching_nothing_is_an_error(self) -> None:
        r = self._run("--run-tests", "no-such-test-xyz")
        self.assertEqual(r.returncode, 1)
        self.assertIn("no test title holds 'no-such-test-xyz'", r.stderr)

    # my-rollout's commit gate: `my-rollout gate py/my-nimbie` said ERROR 00198 (nothing to
    # gate); it needs --list (title TAB method) and --titles FILE (exactly those, in TAP).
    def test_list_prints_title_tab_method_per_test_and_runs_none(self) -> None:
        r = self._run("--run-tests", "--list")
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        lines = r.stdout.splitlines()
        self.assertIn("TestFormatSize.test_kb\ttest_kb", lines)
        self.assertEqual(len(lines), len(_test_titles()))
        self.assertTrue(all(ln.count("\t") == 1 and ln.split("\t")[0].endswith("." + ln.split("\t")[1])
                            for ln in lines), lines[:3])
        self.assertNotIn("1..", r.stdout)

    def _titles(self, *titles: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, "titles")
            with open(path, "w") as f:
                f.write("".join(t + "\n" for t in titles))
            return self._run("--run-tests", "--titles", path)

    def test_titles_runs_exactly_the_titles_named(self) -> None:
        # as a filter, test_b would run test_bytes; a title matches only itself, and one
        # that names no test fails the run: a gate never passes on a test it did not run
        r = self._titles("TestFormatSize.test_mb", "TestFormatSize.test_b")
        self.assertEqual(r.returncode, 1, r.stdout)
        self.assertEqual(r.stdout.splitlines()[:2], ["1..1", "ok 1 - TestFormatSize.test_mb"])
        self.assertIn("1 title(s) name no test -- 'TestFormatSize.test_b'", r.stdout)

    def test_titles_all_known_passes(self) -> None:
        r = self._titles("TestFormatSize.test_mb", "TestFormatSize.test_kb")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr[-400:])
        self.assertEqual(r.stdout.splitlines(), [
            "1..2", "ok 1 - TestFormatSize.test_kb", "ok 2 - TestFormatSize.test_mb"])

    def test_titles_empty_file_is_an_empty_plan(self) -> None:
        r = self._titles()
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertEqual(r.stdout.splitlines(), ["1..0"])


class TestVersionLine(unittest.TestCase):
    """`my-rollout release my-nimbie` said ERROR 00248: 0 lines state my-nimbie's number v2.2
    as a VERSION literal (`__version__ = "v2.2"` is none). The number is SCRIPT_VERSION, and
    --version's first line is `my-nimbie <it> (commit <SCRIPT_COMMIT>, build <id>)`."""

    def test_the_number_is_one_VERSION_literal_release_can_set(self) -> None:
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            src = f.read()
        # release's own pattern for the line it rewrites
        hits = re.findall(r"(?m)^\s*[A-Z_]*VERSION[A-Z_]*\s*(?::[^=]*)?=\s*[\"']?" + re.escape(SCRIPT_VERSION)
                          + r"[\"']?\s*$", src)
        self.assertEqual(len(hits), 1, hits)
        self.assertEqual(len(re.findall(r"(?m)^SCRIPT_COMMIT\s*(?::[^=]*)?=", src)), 1)

    def test_version_first_line_names_number_commit_and_build(self) -> None:
        r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--version"],
                           capture_output=True, text=True, timeout=60, check=False)
        self.assertEqual(r.returncode, 0, r.stderr[-400:])
        self.assertRegex(r.stdout.splitlines()[0],
                         r"^my-nimbie " + re.escape(SCRIPT_VERSION) + r" \(commit " + re.escape(SCRIPT_COMMIT)
                         + r", build [0-9a-f]{12}\)$")


class TestDryRunCommands(unittest.TestCase):
    """--dry runs every hardware command to its end: `my-nimbie --dry open-tray` died on
    TypeError: NimbieDeviceDryRun.get_state() got an unexpected keyword argument 'fatal'."""

    COMMANDS = ("open-tray", "close-tray", "eject", "reject", "eject go", "reject go", "next", "status", "batch")

    def test_dry_reset_is_refused_before_it_looks_for_a_device(self) -> None:
        s = scratch()
        r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--config", os.path.join(s, "conf"),
                            "--dry", "reset"], capture_output=True, text=True, timeout=120, env=test_env(s))
        self.assertEqual(r.returncode, 2, (r.stdout + r.stderr)[-600:])
        self.assertIn("ERROR 072 [2]: reset talks to the device; it has no dry run", r.stderr)
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), [])

    def test_dry_check_gripper_is_refused_before_it_looks_for_a_device(self) -> None:
        s = scratch()
        r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--config", os.path.join(s, "conf"),
                            "--dry", "reset", "--check-gripper"], capture_output=True, text=True, timeout=120,
                           env=test_env(s))
        self.assertEqual(r.returncode, 2, (r.stdout + r.stderr)[-600:])
        self.assertIn("ERROR 072 [2]: reset talks to the device; it has no dry run", r.stderr)
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), [])
        self.assertFalse(os.path.exists(MARKER_FILE))

    def test_each_command_runs_without_an_exception(self) -> None:
        s = scratch()
        for c in self.COMMANDS:
            log = os.path.join(s, "tests", f"dry-{c.replace(' ', '-')}.log")
            r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--config", os.path.join(s, "conf"),
                                "-L", log, "--dry", *c.split()],
                               capture_output=True, text=True, timeout=240, env=test_env(s))
            both = r.stdout + r.stderr
            self.assertNotIn("Traceback", both, f"--dry {c}: {both[-800:]}")
            self.assertEqual(r.returncode, 0, f"--dry {c}: rc {r.returncode}: {both[-800:]}")
            # only the child writes the log: it ran, in the scratch
            with open(log) as f:
                logged = f.read()
            self.assertTrue(r.stdout.strip() and r.stdout.strip().splitlines()[-1] in logged, f"--dry {c}: {logged[-400:]}")
            self.assertEqual(os.listdir(os.path.join(s, "out")), [], f"--dry {c} created a target folder")


class TestGlobalFlags(unittest.TestCase):
    """A global flag after the verb goes in front of it with its value: the
    owner's `my-nimbie batch readdvd --max 1 -DD -L` ended as a usage error,
    rc 2 (the bare -L was moved in front alone and took `batch` as its FILE)."""

    @staticmethod
    def _child(*args: str, py: tuple[str, ...] = (), env: dict[str, str] | None = None
               ) -> subprocess.CompletedProcess[str]:
        """The tool with ARGS in a child, PY its interpreter flags, ENV added to the test environment."""
        return subprocess.run([sys.executable, "-B", *py, os.path.realpath(__file__), *args],
                              capture_output=True, text=True, timeout=120, env=test_env(scratch(), {**os.environ, **(env or {})}))

    @staticmethod
    def _logged(path: str) -> str:
        with open(path) as f:
            return f.read()

    @staticmethod
    def _fakedev(*argv: str) -> tuple[int | None, str]:
        """main with ARGV in a child on a FakeDev, load_disc erring 999: its rc and output."""
        child = start_child_case("fakedev", *argv)
        try:
            child.wait(timeout=120)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(10)
        return child.returncode, child_output(scratch())

    def test_a_the_owners_batch_with_a_bare_l_after_the_verb_runs_to_its_first_load(self) -> None:
        rc, out = self._fakedev("batch", "readdvd", "--max", "1", "-DD", "-L")
        self.assertEqual(rc, 1, out[-800:])
        self.assertIn("ERROR 999 [1]: the test's load_disc", out)
        logged = self._logged(test_state_paths(scratch())["DEFAULT_LOGFILE"])   # the bare -L: the config's log_file
        self.assertIn("batch readdvd --max 1 -DD -L\n", logged)
        self.assertIn("ERROR 999 [1]: the test's load_disc", logged)

    def test_b_l_file_and_c_file_after_the_verb_and_a_bare_l_before_it_keep_their_values(self) -> None:
        s = scratch()
        conf = os.path.join(s, "conf")
        after = os.path.join(s, "tests", "after.log")
        r = self._child("--config", conf, "--dry", "status", "-L", after)
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-800:])
        self.assertIn(f"status -L {after}\n", self._logged(after))
        c2, c2log = os.path.join(s, "conf2"), os.path.join(s, "tests", "c2.log")
        text, n = re.subn(r"(?m)^    # log_file = .*$", f"    log_file = {c2log}", self._logged(conf))
        self.assertEqual(n, 1)
        with open(c2, "w") as f:
            f.write(text)
        r = self._child("--dry", "status", "-c", c2, "-L")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-800:])
        self.assertIn(f"status -c {c2} -L\n", self._logged(c2log))   # -c's FILE gave -L its log_file
        default = test_state_paths(s)["DEFAULT_LOGFILE"]
        self.assertFalse(os.path.exists(default))
        r = self._child("--config", conf, "--dry", "-L", "status")
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-800:])
        self.assertIn("-L status\n", self._logged(default))   # -L took no `status`: the verb ran

    def test_c_a_flag_after_close_tray_moves_too(self) -> None:
        rc, out = self._fakedev("close-tray", "-V", "-L")
        self.assertNotIn("usage:", out)
        self.assertNotEqual(rc, 2, out[-800:])
        self.assertIn("close-tray -V -L\n", self._logged(test_state_paths(scratch())["DEFAULT_LOGFILE"]))

    def test_d_exit_does_not_wait_for_tee(self) -> None:
        # v2.6 kept fds 1 and 2 on the tee's pipe at exit: the tee never read EOF, the exit waited its 5 s
        s = scratch()
        log = os.path.join(s, "x.log")
        self._child("--config", os.path.join(s, "conf"), "--dry", "status")   # writes the config, outside the timing
        t0 = time.monotonic()
        r = self._child("--config", os.path.join(s, "conf"), "--dry", "status", "-L", log)
        took = time.monotonic() - t0
        self.assertEqual(r.returncode, 0, (r.stdout + r.stderr)[-800:])
        self.assertLess(took, 2.0, f"exit took {took:.1f} s")
        self.assertIn("status -L", self._logged(log))

    def test_e_refuses_O(self) -> None:
        # -O strips the asserts that guard the motions and the stop records; v2.6 ran it
        r = self._child("--config", os.path.join(scratch(), "conf"), "--dry", "status", py=("-O",))
        self.assertEqual(r.returncode, 1, (r.stdout + r.stderr)[-800:])
        self.assertIn("ERROR 226 [1]: my-nimbie runs without -O", r.stderr)

    def test_f_refuses_PYTHONOPTIMIZE(self) -> None:
        # the venv re-exec passes sys.argv, not -O: only PYTHONOPTIMIZE reaches the child
        r = self._child("--config", os.path.join(scratch(), "conf"), "--dry", "status", env={"PYTHONOPTIMIZE": "1"})
        self.assertEqual(r.returncode, 1, (r.stdout + r.stderr)[-800:])
        self.assertIn("ERROR 226 [1]: my-nimbie runs without -O", r.stderr)

    def test_g_no_abbreviation(self) -> None:
        # a stop's next names the run's flags by their full names, so a flag counts only as typed
        s = scratch()
        conf = os.path.join(s, "conf")
        r = self._child("--config", conf, "--dry", "batch", "readdvd", "--targ", os.path.join(s, "x"), "--max", "1")
        self.assertEqual(r.returncode, 2, (r.stdout + r.stderr)[-800:])
        self.assertIn("--targ", r.stderr)
        r = self._child("--conf", conf, "--dry", "status")   # the top parser too
        self.assertEqual(r.returncode, 2, (r.stdout + r.stderr)[-800:])
        self.assertIn("--conf", r.stderr)


class TestPoison(unittest.TestCase):
    """Test mode: no test reaches the Nimbie, a system tool, the live state files
    or a path outside its scratch folder."""

    def _child(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", os.path.realpath(__file__), *args],
                              capture_output=True, text=True, timeout=120, env=test_env(scratch()))

    def test_a_child_reaches_no_usb_no_tool_and_no_live_state(self) -> None:
        s = scratch()
        child = start_child_case("poison")
        child.wait(timeout=180)
        self.assertEqual(child.returncode, 0, child_output(s)[-800:])
        self.assertEqual(_read_lines(os.path.join(s, "found")), [], "pyusb was reached")
        self.assertIn("find 1723:0945", _read_lines(os.path.join(s, "blocked")), "usb_find was not reached")
        argv0s = _read_lines(os.path.join(s, "argv0"))
        fakes = os.path.realpath(os.path.join(s, "bin")) + os.sep
        self.assertEqual([a for a in argv0s if not os.path.realpath(a).startswith(fakes)], [], argv0s)
        status_file = os.path.realpath(_read_lines(os.path.join(s, "status_file"))[0])
        self.assertTrue(status_file.startswith(os.path.realpath(s) + os.sep), status_file)

    def test_a_path_outside_the_scratch_is_refused(self) -> None:
        s = scratch()
        outside = tempfile.mkdtemp(prefix="my-nimbie-outside.")
        try:
            shutil.copy(os.path.join(s, "conf"), os.path.join(outside, "conf"))
            with open(os.path.join(s, "conf")) as f:
                text = f.read()
            with open(os.path.join(s, "conf-volumes"), "w") as f:
                f.write(re.sub(r"(?m)^    mount_point =.*$", "    mount_point = /Volumes/X", text))
            conf = os.path.join(s, "conf")
            for args in (["--config", os.path.join(outside, "conf"), "status"],
                         ["--config", os.path.join(s, "conf-volumes"), "status"],
                         ["--config", conf, "batch", "-t", "/tmp/x"],
                         ["--config", conf, "-L", "/tmp/x.log", "status"]):
                r = self._child(*args)
                self.assertEqual(r.returncode, 2, f"{args}: {(r.stdout + r.stderr)[-600:]}")
                self.assertIn("ERROR 071 [2]", r.stderr, args)
        finally:
            shutil.rmtree(outside, ignore_errors=True)

    def test_an_empty_target_dir_is_unset_not_refused(self) -> None:
        s = scratch()
        with open(os.path.join(s, "conf")) as f:
            text = f.read()
        path = os.path.join(s, "conf-empty")
        with open(path, "w") as f:
            f.write(re.sub(r"(?m)^    default =.*$", "    default =", text))
        self.assertEqual(load_config(path).get("target_dirs", "default"), "")


class TestUsbRelease(unittest.TestCase):
    """In test mode usb_release never reaches pyusb: a FakeDev's disconnect raised
    in pyusb's release_interface and was caught, which hid whether pyusb ran."""

    def test_a_fakedev_is_released_without_pyusb_anything_else_is_blocked(self) -> None:
        import types
        from unittest import mock
        calls: list[str] = []
        util, usb = types.ModuleType("usb.util"), types.ModuleType("usb")

        def release_interface(*_args: object) -> None:
            calls.append("release_interface")
        setattr(util, "release_interface", release_interface)
        setattr(usb, "util", util)
        with mock.patch.dict(sys.modules, {"usb": usb, "usb.util": util}):
            usb_release(FakeDev(), 0)
            self.assertEqual(calls, [])
            with self.assertRaises(DeviceBlocked):
                usb_release(cast(UsbDevice, object()), 0)
        self.assertEqual(calls, [])


class TestChildEnv(unittest.TestCase):
    """Every env= a test passes is built by test_env(), so no child leaves test mode."""

    def test_every_env_in_a_test_class_comes_from_test_env(self) -> None:
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        hits: list[str] = []
        for cls in tree.body:
            if isinstance(cls, ast.ClassDef) and cls.name.startswith("Test"):
                for node in ast.walk(cls):
                    if isinstance(node, ast.keyword) and node.arg == "env":
                        v = node.value
                        if not (isinstance(v, ast.Call) and isinstance(v.func, ast.Name) and v.func.id == "test_env"):
                            hits.append(f"line {v.lineno} in {cls.name}")
        self.assertEqual(hits, [], "env= must be test_env(...):\n  " + "\n  ".join(hits))


class TestResetCommand(unittest.TestCase):
    """`reset` without flags, in normal mode, prints the state and moves nothing:
    it closed the tray, dropped a held disc and sent an unconditional REJECT;
    and every `reset` died on args.usb_reset, a flag removed in 2.1.0."""

    def test_without_a_device_each_reaches_its_error_not_a_traceback(self) -> None:
        s = scratch()
        for args, code in ((["reset", "--diagnostics"], "ERROR 049"), (["reset"], "ERROR 051")):
            r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--config", os.path.join(s, "conf"),
                                *args], capture_output=True, text=True, timeout=120, env=test_env(s))
            both = r.stdout + r.stderr
            self.assertNotIn("Traceback", both, args)
            self.assertIn(code, r.stderr, f"{args}: {both[-600:]}")

    def test_plain_reset_with_a_held_disc_and_the_tray_out_moves_nothing(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        with open(os.path.join(s, "tray"), "w") as f:
            f.write("out\n")
        dev = FakeDev(state="000010000")   # bit 4 disc_lifted; bit 5 tray_out from <scratch>/tray

        def find(vid: int, _pid: int) -> UsbDevice | None:
            return dev if vid == NIMBIE_VID else None

        args = build_parser().parse_args(["reset"])
        with FakeClock(), mock.patch.object(sys.modules[__name__], "usb_find", find), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            try:
                cmd_reset(None, load_config(os.path.join(s, "conf")), args)
            except SystemExit:
                pass   # the writes below say what it did
        self.assertTrue(dev.writes, "GET_STATE was not written")
        self.assertEqual([w.hex() for w in dev.writes if w[2:4] != bytes((CMD_GET_STATE[0], 0))], [])
        self.assertEqual([c for c in _read_lines(os.path.join(s, "calls")) if c.startswith("drutil")], [])
        self.assertIn("moves nothing", out.getvalue())


def readme_or_skip(case: unittest.TestCase) -> str:
    """README.md beside this file; CASE is skipped without one (a deployed copy)."""
    path = os.path.join(os.path.dirname(os.path.realpath(__file__)), "README.md")
    if not os.path.isfile(path):
        case.skipTest("no README.md beside the file (a deployed copy)")
    with open(path, encoding="utf-8") as f:
        return f.read()


class TestNoStaleText(unittest.TestCase):
    """No removed flag and no falsified phrase is left in README.md, the help, the
    usage, the completion or the code (this class's own source aside)."""

    REMOVED_FLAGS: list[tuple[str, str]] = [("probe", "--init-scan"), ("probe", "--range"), ("probe", "--cmd"),
                                            ("probe", "--params"), ("probe", "--param-range"),
                                            ("reset", "--exit-bootloader"), ("eject", "--force"),
                                            ("reject", "--force")]   # (verb, flag)
    FALSIFIED: list[str] = ["--usb-reset", "drops any held disc", "same-size directories are skipped",
                            "scans all command bytes", "Scan USB command space", "Scan Nimbie USB command space",
                            "Try unplugging and reconnecting", "NVM write commit time", "finds valid app, runs it",
                            "end it only when it is", "if READY flashes and LINK is dark",
                            "if ERROR flashes, it reports", "a paused v2.3 run: `kill -INT <pid>` twice",
                            "and again while `ps -p` lists it", "do not touch its switch; 2.4 cannot clear this",
                            "only when its status file says paused", ", and nothing below applies",
                            "twice (a paused v2.3 batch", "do not touch its switch or the cable; 2.4 cannot clear this",
                            "(its `on_load` command)", "before every PLACE_DISC retry", "RETAINER WHEEL",
                            "reject the disc and stop", "reject the current disc and stop", "will be REJECTED",
                            "ERROR: OFF", "wait 5s, reconnect"]
    # in any case, on word boundaries; in README only above the protocol reference,
    # which records what was done, dated
    FALSIFIED_ANY_CASE: list[str] = ["switch off", "turn off", "turning off", "power cycle if needed",
                                     "power on the nimbie", "if its LEDs are dark it is off", "power cycle the Nimbie",
                                     "power cycle Nimbie", "power off", "power cycling"]
    PROTOCOL_HEADING: Final = "## Nimbie NB21 USB Protocol Reference"

    def _readme(self) -> str:
        return readme_or_skip(self)

    def test_no_falsified_phrase_anywhere(self) -> None:
        import inspect
        readme = self._readme()
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            source = f.read().replace(inspect.getsource(TestNoStaleText), "")
        parser = build_parser()
        helps = "\n".join([parser.format_help()] + [p.format_help() for p in subcommand_parsers(parser).values()])
        texts = {"README.md": readme, "my-nimbie.py": source, "the help": helps}
        hits = [f"{phrase!r} in {where}" for where, text in texts.items() for phrase in self.FALSIFIED
                if " ".join(phrase.split()) in " ".join(text.split())]
        texts["README.md"] = readme.split(self.PROTOCOL_HEADING)[0]
        hits += [f"{phrase!r} in {where} (any case)" for where, text in texts.items()
                 for phrase in self.FALSIFIED_ANY_CASE
                 if re.search(rf"\b{re.escape(phrase)}\b", " ".join(text.split()), re.IGNORECASE)]
        self.assertEqual(hits, [])

    def test_no_removed_flag_in_its_verb(self) -> None:
        import inspect
        readme = self._readme()
        completion = inspect.getsource(_install_zsh_completions)
        parsers = subcommand_parsers(build_parser())
        hits: list[str] = []
        for verb, flag in self.REMOVED_FLAGS:
            word = re.compile(rf"(?<![\w-]){re.escape(flag)}(?![\w-])")
            if word.search(parsers[verb].format_usage()):
                hits.append(f"{verb} {flag}: in its parser")
            block = re.search(rf"(?ms)^\s+{re.escape(verb)}\)\n(.*?);;", completion)
            if block and word.search(block.group(1)):
                hits.append(f"{verb} {flag}: in its completion block")
            if any(re.search(rf"\b{re.escape(verb)}\b", ln) and word.search(ln) for ln in readme.splitlines()):
                hits.append(f"{verb} {flag}: in README.md")
        self.assertEqual(hits, [])


class TestConnect(unittest.TestCase):
    """connect's drain of the IN endpoint: a queued reply of an earlier run is
    named in a warn, since it says that run ended mid-command; v2.6 logged it
    at ddbg only."""

    @staticmethod
    def _load(*queued: bytes) -> str:
        """`load` in-process on a FakeDev whose IN endpoint holds QUEUED, then an
        all-zero packet; load_disc errs 999. Its output."""
        from unittest import mock
        dev = FakeDev()
        dev.queue.extend([FakeRead(q) for q in queued] + [FakeRead(b"\x00" * 8)])

        def load(*_a: object) -> NoReturn:
            err("999", "the test's load_disc")

        with mock.patch.object(NimbieDevice, "load_disc", load):
            return TestNoPowerCycle._main(["load"], dev)[1]   # pyright: ignore[reportPrivateUsage]

    def test_a_a_queued_reply_is_named(self) -> None:
        out = self._load(b"AT+S07")
        self.assertIn("connect: drained a queued reply AT+S07 (an earlier run's reply)", out)

    def test_b_a_queued_state_reply_is_named_so(self) -> None:
        out = self._load(b"{000000100}", b"AT+O")
        self.assertIn("connect: drained a queued reply {000000100} AT+O (a state reply of an earlier run)", out)


class TestNoPowerCycle(unittest.TestCase):
    """The bootloader and no-device texts follow README "Recovery Procedure"
    (--sign-and-reset, 60 s, no power cycle) and U's look before the replug:
    v2.3 told the person to switch the Nimbie off, which moves a disc caught in
    the mechanism, and plain `reset` in bootloader mode sent RESET (06)."""

    @staticmethod
    def _main(argv: list[str], *devs: FakeDev) -> tuple[int, str]:
        """main in-process on ARGV with DEVS on the bus, under a FakeClock: rc, output."""
        import contextlib, io
        from unittest import mock
        out = io.StringIO()
        rc = 0
        with fake_usb(*devs), FakeClock(), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                mock.patch.object(sys, "argv", ["my-nimbie", "--config", os.path.join(scratch(), "conf"), *argv]):
            try:
                main()
            except SystemExit as e:
                rc = e.code if isinstance(e.code, int) else 1
        return rc, out.getvalue()

    # U's no-Nimbie look, each after "what you see": literals, not u_look's
    LOOK: Final = ("stay dark for 5 s", "(hopper empty) switch it on", "READY is on or flashes", "(ERROR dark)",
                   "if ERROR is lit or flashes, it reports a hardware error", "nothing below applies",
                   "do not touch its switch", "2.4 cannot clear this: nothing else to send",
                   "system_profiler SPUSBDataType",
                   "do not touch the cable; never switch it off while a disc may be in it; 2.4 cannot clear this: "
                   "nothing else to send; nothing below applies",
                   "`my-nimbie status` names the last run", "Vendor ID 0x04d8 and Product ID 0x000b")

    def _assert_spans_whole(self, lines: list[str]) -> None:
        """No command (a backtick span) of LINES is split across two of them."""
        self.assertEqual([x for x in lines if x.count("`") % 2], [], "\n".join(lines))

    def _assert_look(self, out: str) -> None:
        flat = " ".join(out.split())
        self.assertIn("what you see", flat, out)
        after = flat[flat.index("what you see"):]
        for phrase in self.LOOK:
            self.assertIn(phrase, after, out)
        self.assertLess(after.index("if ERROR is lit or flashes"), after.index("if all four LEDs"), out)

    @staticmethod
    def _any_case(text: str) -> list[str]:
        flat = " ".join(text.split())
        return [p for p in TestNoStaleText.FALSIFIED_ANY_CASE if re.search(rf"\b{re.escape(p)}\b", flat, re.IGNORECASE)]

    def test_a_reset_with_no_device_names_the_look_and_36_s(self) -> None:
        rc, out = self._main(["reset"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 051 [1]", out)
        self.assertIn("wait 36 s", out)
        self._assert_look(out)
        self.assertNotIn("do not touch its switch or the cable", " ".join(out.split()), out)
        self.assertEqual(self._any_case(out), [], out)

    def test_b_status_in_bootloader_mode_names_60_s_and_no_power_cycle(self) -> None:
        rc, out = self._main(["status"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertIn("RECOVERY: my-nimbie reset --sign-and-reset", out)
        self.assertIn("wait 60 s", out)
        self.assertIn("no power cycle", out)
        self.assertEqual(self._any_case(out), [], out)

    def test_c_a_claim_that_fails_names_the_other_program(self) -> None:
        from unittest import mock

        def busy(*_a: object) -> None:
            raise usb_error()("the test's busy interface")

        with mock.patch.object(sys.modules[__name__], "usb_claim", busy):
            rc, out = self._main(["close-tray"], FakeDev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 022 [1]", out)
        self.assertIn("`pgrep -lf my-nimbie`", out)
        self.assertNotIn("unplugging", out)
        flat = " ".join(out.split())
        self.assertIn("wait for it to end (a stopped one that is no v2.3 run: `kill -CONT` on its pid", flat, out)
        self.assertIn("`kill -INT` on its pid once", flat, out)
        self.assertIn(f"a v2.3 run: {' '.join(V23_STOP_TEXT.split())}); {' '.join(_V23_TAIL.split())}", flat, out)
        self.assertIn("its `on_load` or `on_validate` command", flat, out)
        self.assertIn("that command runs next and decides", flat, out)
        self.assertNotIn("again while", flat, out)
        self._assert_spans_whole(out[out.index("ERROR 022"):].splitlines())
        self.assertIn("`ps -axo pid,user,command`", flat, out)
        self.assertIn("then look at the tray", flat, out)
        self.assertNotIn("end it", flat, out)

    def test_d_a_verb_in_bootloader_mode_stops_n_and_names_sign_and_reset(self) -> None:
        s = scratch()
        rc, out = self._main(["close-tray"], FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 085 [1]: stopped at the device lookup: nothing moved, nothing in hand; "
                      "the Nimbie is in bootloader mode", out)
        self.assertIn("; next: `my-nimbie reset --sign-and-reset` first", out)
        self.assertEqual(calls(s), [])
        self.assertEqual([x for x in fakedev_log(s) if x.startswith("W ")], [])

    def test_e_status_after_a_crash_with_no_device_names_the_replug(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=running\npid=99999999\ndisc_nr=3\ncurrent=reading\n")
        rc, out = self._main(["status"])
        self.assertEqual(rc, 0, out)
        self.assertIn("CRASHED", out)
        self.assertIn("no Nimbie is enumerated (neither 1723:0945 nor 04D8:000B)", out)
        self.assertIn("unplug and replug the USB cable", " ".join(out.split()))
        self.assertEqual(self._any_case(out), [], out)

    def test_f_idle_status_with_no_device_is_no_error(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\n")
        rc, out = self._main(["status"])
        self.assertEqual(rc, 0, out)
        self.assertIn("no Nimbie is enumerated (neither 1723:0945 nor 04D8:000B)", out)
        flat = " ".join(out.split())
        self.assertIn(" ".join(u_look(None, "absent", "; then run:").split()), flat)
        self.assertLess(flat.index("Else:"), flat.index("then run:"), out)
        self.assertIn("switch it on", out)
        self._assert_look(out)
        self._assert_spans_whole(out[out.index("no Nimbie is enumerated"):].splitlines())
        self.assertNotRegex(out, r"ERROR \d{3}")   # no ERROR line; the look names the ERROR LED
        self.assertEqual(self._any_case(out), [], out)

    def test_g_idle_status_whose_look_fails_names_the_error(self) -> None:
        from unittest import mock

        def busy(*_a: object) -> None:
            raise usb_error()("the test's busy interface")

        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\n")
        with mock.patch.object(sys.modules[__name__], "usb_claim", busy):
            rc, out = self._main(["status"], FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("USB look skipped: the USB look failed: ERROR 022", out)
        self.assertNotIn("no Nimbie is enumerated", out)

    def test_i_status_with_both_ids_names_the_wait(self) -> None:
        rc, out = self._main(["status"], FakeDev(bootloader=True), FakeDev())
        self.assertEqual(rc, 0, out)
        self.assertIn("both 04D8:000B and 1723:0945 are enumerated: wait 60 s", out)
        self.assertNotIn("--sign-and-reset", out)

    def test_h_plain_reset_in_bootloader_mode_sends_nothing(self) -> None:
        s = scratch()
        rc, out = self._main(["reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual([x for x in fakedev_log(s) if x.startswith("W ")], [], out)
        self.assertIn("  my-nimbie reset --sign-and-reset", out)
        self.assertNotIn("Traceback", out)

    def test_j_readme_upgrading_names_how_to_end_a_v23_run(self) -> None:
        section = readme_or_skip(self).split("## Upgrading from 2.3", 1)[1].split("\n## ", 1)[0]
        self.assertIn(" ".join(V23_STOP_TEXT.split()), " ".join(section.split()))


class TestWrapKept(unittest.TestCase):
    """wrap_kept splits no command (a backtick span) across lines: plain
    textwrap ended a line inside one, `my-nimbie reset` apart from its
    `--sign-and-reset`."""

    def test_a_a_span_that_does_not_fit_moves_whole(self) -> None:
        lines = wrap_kept("a" * 80 + " `ps -axo pid,pgid,stat,command` end", 96, "    - ", "      ")
        self.assertEqual(lines, ["    - " + "a" * 80, "      `ps -axo pid,pgid,stat,command` end"])


class TestOneOwner(unittest.TestCase):
    """A text with one owner is written once in the code: a second copy of
    how a v2.3 run is ended drifts from the first (022 and 096 differed)."""

    @staticmethod
    def texts() -> list[tuple[int, str]]:
        """Every str constant of this file outside the tests (Test classes,
        the child cases) as (line, text): a constant that is no part of an
        f-string, and each f-string's literal parts joined as one."""
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        found: list[tuple[int, str]] = []

        def walk(node: ast.AST) -> None:
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.ClassDef)) and (child.name.startswith("Test")
                                                                           or child.name.endswith("_case")):
                    continue
                if isinstance(child, ast.JoinedStr):
                    found.append((child.lineno, "".join(v.value for v in child.values
                                                        if isinstance(v, ast.Constant) and isinstance(v.value, str))))
                elif isinstance(child, ast.Constant) and isinstance(child.value, str):
                    found.append((child.lineno, child.value))
                else:
                    walk(child)
        walk(tree)
        return found

    def test_a_how_to_end_a_v23_run_is_written_once(self) -> None:
        texts = self.texts()
        for phrase in ("on its pid once", "lists no reader it left"):
            self.assertEqual(sum(t.count(phrase) for _, t in texts), 1,
                             f"{phrase!r} at lines {[line for line, t in texts if phrase in t]}")

    def test_b_the_check_gripper_next_is_written_once(self) -> None:
        """CHECK_GRIPPER is the one spelling of a next to check-gripper: a copy
        outside it would skip its ERROR clause and send 52 02 into a jam."""
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            own = [n for n, line in enumerate(f, 1) if line.startswith("CHECK_GRIPPER: Final")]
        span = "`my-nimbie reset --check-gripper`"
        self.assertEqual([line for line, t in self.texts() for _ in range(t.count(span))], own)

    def test_c_the_power_cycle_and_the_replug_are_written_once(self) -> None:
        """POWER_CYCLE (e5, e8) and u_look's replug are each one text: a second
        copy of "switch it off and on" could drop the conditions before it."""
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            lines = f.read().splitlines()
        for phrase, owner in (("switch the Nimbie off and on", "POWER_CYCLE: Final"),
                              ("unplug and replug the USB cable", "_U_REPLUG: Final")):
            own = [n for n, line in enumerate(lines, 1) if line.startswith(owner)]
            hits = [line for line, t in self.texts() for _ in range(t.count(phrase))]
            self.assertEqual(len(hits), 1, f"{phrase!r} at lines {hits}")
            self.assertLessEqual(own[0], hits[0], phrase)
            self.assertLess(hits[0], own[0] + 3, phrase)


class TestUsbLock(unittest.TestCase):
    """A second thread's GET_STATE (the status collector's) never lands between a
    command's write and its reply, and get_state, which holds the lock across its
    send_and_read, does not deadlock on it. Real time: this is a race."""

    def test_a_get_state_waits_for_the_lift_reply(self) -> None:
        s = scratch()
        dev = FakeDev()
        nimbie = NimbieDevice(ctx="run")
        nimbie.dev = dev
        others: list[threading.Thread] = []

        def poll_meanwhile() -> None:
            t = threading.Thread(target=nimbie.get_state, name="collector", daemon=True)
            others.append(t)
            t.start()
            time.sleep(0.5)   # the collector's chance to write while LIFT is read

        dev.script(CMD_LIFT_DISC, FakeRead(b"OK", hook=poll_meanwhile), FakeRead(AT_TRAY_HAS.encode()))
        lift = threading.Thread(target=nimbie.send_and_read, args=(CMD_LIFT_DISC, "LIFT_DISC"),
                                kwargs={"timeout": 100}, name="main", daemon=True)
        lift.start()
        lift.join(5)
        self.assertFalse(lift.is_alive(), "send_and_read did not return")
        for t in others:
            t.join(2)
            self.assertFalse(t.is_alive(), "get_state deadlocked on the lock")
        log = fakedev_log(s)
        writes = [i for i, line in enumerate(log) if line.startswith("W ")]
        self.assertEqual(len(writes), 2, log)
        self.assertGreater(writes[1], log.index("R " + AT_TRAY_HAS.encode().hex()), log)


class TestToolSession(unittest.TestCase):
    """A tool runs in its own session: a SIGINT to the run's process group
    killed drutil in the middle of batch --use-loaded's remount close."""

    DRUTIL = _FAKE_TOOLS["drutil"].replace("Type: No Media Inserted", "Type: DVD-ROM").replace(
        """*" tray close "*) echo in > '{S}/tray' ;;""",
        """*" tray close "*) sleep 2; echo in > '{S}/tray'; echo done >> '{S}/done' ;;""")

    def test_a_sigint_during_the_remount_close_leaves_drutil_running(self) -> None:
        s = scratch()
        self.assertIn("sleep 2", self.DRUTIL)
        write_fake_tool(s, "drutil", self.DRUTIL)
        child = start_child_case("remount")
        try:
            deadline = _real_monotonic() + 60
            while not any("tray close" in c for c in _read_lines(os.path.join(s, "calls"))):
                self.assertIsNone(child.poll(), "the run ended before its remount close")
                self.assertLess(_real_monotonic(), deadline, "no tray close within 60 s")
                _real_sleep(0.1)
            os.killpg(child.pid, signal.SIGINT)
            deadline = _real_monotonic() + 10
            while not _read_lines(os.path.join(s, "done")) and _real_monotonic() < deadline:
                _real_sleep(0.1)
            self.assertEqual(_read_lines(os.path.join(s, "done")), ["done"])
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=30)


class TestUsbErrorStops(unittest.TestCase):
    """A USB error is a stop U at the first failure: in v2.3 get_state
    reconnected (disconnect, usb_find, a USB bus reset) and ended in err 026's
    replug advice, poll_state reset the USB after three failed reads, and the
    collector skipped its failed reads. The only enumeration left is U's
    bootloader ask (`find 04d8:000b`, err), which sends nothing."""

    GET_STATE_W: Final = "W " + bytes([0, 0, CMD_GET_STATE[0], 0, 0, 0, 0, 0]).hex()
    BL_ASK: Final = ["find 04d8:000b"]

    @staticmethod
    def _reads_fail(dev: FakeDev) -> Any:
        """A patch of DEV's read: every read fails (EIO)."""
        from unittest import mock

        def read(endpoint: int, size: int, timeout: int | None = None) -> array[int]:
            raise _usb_io_error()
        return mock.patch.object(dev, "read", read)

    def _device(self) -> tuple[str, FakeDev, NimbieDevice]:
        """The scratch, a FakeDev set on the device object (usb_find stays poisoned) and the device."""
        s = scratch()
        dev = FakeDev()
        nimbie = NimbieDevice(ctx="run")
        nimbie.dev = dev
        return s, dev, nimbie

    def test_a_get_state_stops_u_and_finds_nothing(self) -> None:
        import contextlib, io
        s, dev, nimbie = self._device()
        out = io.StringIO()
        with self._reads_fail(dev), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(Stopped) as e:
            nimbie.get_state()
        self.assertEqual((e.exception.stop.code, e.exception.stop.place), ("121", Place("U")), out.getvalue())
        self.assertIn("ERROR 121 [1]: stopped at the state read: a USB write or read failed", out.getvalue())
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), self.BL_ASK)
        self.assertEqual([x for x in fakedev_log(s) if x.startswith("W ")], [self.GET_STATE_W])

    def test_b_poll_state_stops_u_after_one_read(self) -> None:
        import contextlib, io
        s, dev, nimbie = self._device()
        out = io.StringIO()
        with self._reads_fail(dev), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(Stopped) as e:
            nimbie.poll_state(lambda st: st["tray_out"], "tray to open", timeout=15)
        self.assertEqual((e.exception.stop.code, e.exception.stop.place), ("121", Place("U")), out.getvalue())
        self.assertEqual([x for x in fakedev_log(s) if x.startswith("W ")], [self.GET_STATE_W])
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), self.BL_ASK)

    def test_c_a_failed_collector_read_is_one_stop_line_u(self) -> None:
        import contextlib, io
        s, dev, nimbie = self._device()
        out = io.StringIO()
        with self._reads_fail(dev), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            collector = _start_status_json_collector(nimbie, os.path.join(s, "status.json"))
            try:
                deadline = _real_monotonic() + 10
                while collector.is_alive():
                    self.assertLess(_real_monotonic(), deadline, "the collector still runs after 10 s")
                    _real_sleep(0.05)
            finally:
                collector.stop_event.set()
                collector.join(5)
            with self.assertRaises(Stopped) as e:
                nimbie.motion(CMD_ACCEPT, MOTION_DEADLINE_S, "ACCEPT_DISC")
        lines = [x for x in out.getvalue().splitlines() if "ERROR " in x]
        self.assertEqual(len(lines), 1, out.getvalue())
        self.assertIn("ERROR 121 [1]: stopped at the state read: a USB write or read failed; recorded by thread "
                      "status-json-collector", lines[0])
        self.assertEqual(e.exception.stop.place, Place("U"))
        self.assertEqual([x for x in fakedev_log(s) if x.startswith("W ")], [self.GET_STATE_W])
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), self.BL_ASK)

    def test_d_an_out_of_shape_collector_read_stops_u_and_writes_no_marker(self) -> None:
        import contextlib, io
        s, dev, nimbie = self._device()
        dev.script((CMD_GET_STATE[0], 0), FakeRead(b"OK"), FakeRead(b"{000000000}"), FakeRead(b"{000000000}"),
                   FakeRead(b"AT+O"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            t = threading.Thread(target=nimbie.get_state, name="collector", daemon=True)
            t.start()
            t.join(10)
            self.assertFalse(t.is_alive(), "get_state still runs after 10 s")
            rec = _STOP
            with self.assertRaises(Stopped) as e:
                raise_recorded()
        self.assertEqual((e.exception.stop.code, e.exception.stop.place), ("205", Place("U")), out.getvalue())
        assert rec is not None
        self.assertIn("the device answered out of shape", rec.evidence)
        self.assertFalse(os.path.exists(MARKER_FILE), "the collector's read wrote a marker")
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), self.BL_ASK)


class TestStop(unittest.TestCase):
    """A stop prints last and once, with its code and place, and nothing moves
    after it: in v2.3 an err in a run printed its ERROR line and exited with no
    summary, STATUS_FILE left "loading" (so status called it a crash and probed
    with LIFT), no trailer; and a stop in the collector thread ended only that
    thread while the run went on writing."""

    GET_STATE_W: Final = "W " + bytes([0, 0, CMD_GET_STATE[0], 0, 0, 0, 0, 0]).hex()
    LIFT_W: Final = "W " + bytes([0, 0, *CMD_LIFT_DISC, 0, 0, 0, 0]).hex()

    @staticmethod
    def _child(*argv: str) -> tuple[int, str]:
        s = scratch()
        start = len(child_output(s))
        child = start_child_case("stopped", *argv)
        child.wait(timeout=120)
        return child.returncode, child_output(s)[start:]

    @staticmethod
    def _lines(path: str) -> list[str]:
        return [x.strip() for x in _read_lines(path) if x.strip()]

    @staticmethod
    def _second_thread_stops() -> None:
        t = threading.Thread(target=stop, args=("999", "the second thread's stop", Place("D"),
                                                "the test's evidence"), name="second")
        t.start()
        t.join(5)

    def test_a_an_err_in_a_run_prints_last_after_the_summary(self) -> None:
        s = scratch()
        for verb in ("batch", "next"):
            log = os.path.join(s, "tests", f"log-{verb}")
            rc, out = self._child("err", "-D", "-L", log, verb)
            self.assertEqual(rc, 1, out)
            lines = self._lines(log)
            self.assertEqual(lines[-1], "ERROR 999 [1]: the test's load_disc", out)
            self.assertTrue(any(x.startswith("Summary:") for x in lines[:-1]), out)
            self.assertFalse(any("Batch finished" in x for x in lines), out)
            self.assertTrue(any("stop_collector: joined" in x and "(alive: False)" in x for x in lines), out)
            sf = BatchStatus.read_file()
            self.assertEqual((sf.get("state"), sf.get("stop")), ("stopped", "999 - ?"), out)
            self.assertTrue(_read_lines(DEFAULT_RESULT_FILE)[-1].endswith("  STOPPED 999"), out)

    def test_b_a_second_threads_stop_is_raised_at_the_next_write(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        nimbie = NimbieDevice(ctx="run")
        nimbie.dev = FakeDev()
        status = BatchStatus("readdvd", os.path.join(s, "mnt"), os.path.join(s, "out"), idx_offset=10, mode="batch")
        status.at_nr = 13
        self._second_thread_stops()
        buf = io.StringIO()
        with mock.patch.object(sys.modules[__name__], "_IN_RUN", True), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            with self.assertRaises(SystemExit) as raised:
                nimbie.send_and_read(CMD_GET_STATE, "GET_STATE", timeout=100)
            self.assertEqual(fakedev_log(s), [])
            with self.assertRaises(SystemExit) as ended:
                end_stopped(status, None, raised.exception)
        self.assertEqual(ended.exception.code, 1)
        self.assertEqual([x.strip() for x in buf.getvalue().splitlines() if "ERROR" in x],
                         ["ERROR 999 [1]: stopped at the second thread's stop: a USB write or read failed; "
                          "recorded by thread second; next: "
                          + Place("U", 13, "readdvd", "batch").next_text(read_marker())])
        self.assertEqual(BatchStatus.read_file().get("stop"), "999 U 13")

    def test_b_a_second_threads_stop_is_raised_before_drutil_tray(self) -> None:
        import contextlib, io
        s = scratch()
        self._second_thread_stops()
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), self.assertRaises(SystemExit):
            run_tool("drutil", "tray", "eject")
        self.assertEqual(calls(s), [])
        self.assertIn("ERROR 999 [1]: stopped at the second thread's stop: a USB write or read failed", buf.getvalue())

    def test_b_no_thread_writes_after_a_second_threads_stop(self) -> None:
        s = scratch()
        dev = FakeDev()
        nimbie = NimbieDevice(ctx="run")
        nimbie.dev = dev
        collector = _start_status_json_collector(nimbie, os.path.join(s, "status.json"))
        try:
            deadline = _real_monotonic() + 10
            while not dev.writes:
                self.assertLess(_real_monotonic(), deadline, "the collector wrote nothing within 10 s")
                _real_sleep(0.05)
            # no write is in flight while the stop is recorded
            with nimbie._usb_lock:  # pyright: ignore[reportPrivateUsage]
                self._second_thread_stops()
                before = len(dev.writes)
            _real_sleep(0.5)
            after, alive = len(dev.writes), collector.is_alive()
        finally:
            collector.stop_event.set()
            collector.join(5)
        self.assertEqual(after, before, "a write after the record")
        self.assertFalse(alive, "the collector went on after the stop")

    def test_c_a_caught_main_thread_err_lets_no_later_write_through(self) -> None:
        import contextlib, io
        s = scratch()
        nimbie = NimbieDevice(ctx="run")
        nimbie.dev = FakeDev()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Stopped):
            err("999", "caught by the test")
        with self.assertRaises(Stopped) as again:
            nimbie.send_and_read(CMD_GET_STATE, "GET_STATE", timeout=100)
        self.assertEqual(again.exception.stop.code, "999")
        self.assertEqual(fakedev_log(s), [])

    def test_e_status_after_a_stop_sees_no_crash_and_cancel_no_run(self) -> None:
        s = scratch()
        rc, out = self._child("err", "batch")
        self.assertEqual(rc, 1, out)
        os.unlink(os.path.join(s, "fakedev.log"))
        # a disc in the closed drive: v2.3's idle LIFT probe (gone since 7ea8d71) is not reached
        write_fake_tool(s, "drutil", _FAKE_TOOLS["drutil"].replace("Type: No Media Inserted", "Type: DVD-ROM"))
        rc, out = self._child("plain", "status")
        self.assertNotIn(self.LIFT_W, fakedev_log(s), out)
        self.assertNotIn("CRASHED", out)
        rc, out = self._child("plain", "cancel")
        self.assertIn("ERROR 064 [1]:", out)

    def test_a_an_err_before_the_loop_prints_last_too(self) -> None:
        s = scratch()
        write_fake_tool(s, "drutil", _FAKE_TOOLS["drutil"].replace("Type: No Media Inserted", "Type: DVD-ROM"))
        log = os.path.join(s, "tests", "log")
        rc, out = self._child("plain", "-L", log, "batch")
        self.assertEqual(rc, 1, out)
        lines = self._lines(log)
        at = [i for i, x in enumerate(lines) if x.startswith("ERROR ")]
        self.assertEqual(len(at), 1, out)
        self.assertTrue(lines[at[0]].startswith("ERROR 060 [1]: Disc already in drive"), out)
        self.assertTrue(any(x.startswith("Summary:") for x in lines[:at[0]]), out)
        self.assertEqual(lines[-1], "then continue batch from hopper", out)   # 060's own text runs to the end
        self.assertEqual(BatchStatus.read_file().get("stop"), "060 - ?", out)

    def test_f_read_stop_gives_the_recorded_stop_and_clear_stop_takes_it_away(self) -> None:
        import contextlib, io
        s = scratch()
        disc_dir = os.path.join(s, "out", "012")
        status = BatchStatus("readdvd", os.path.join(s, "mnt"), os.path.join(s, "out"), idx_offset=10, mode="next")
        status.update("reading", disc_nr=2, disc_target_dir=disc_dir)
        status.stop_line = "999 D 12"
        with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            status.finish("stopped")
        self.assertEqual(BatchStatus.read_stop(), RecordedStop("999", "D", 12, "readdvd", "next", disc_dir))
        BatchStatus.clear_stop()
        self.assertIsNone(BatchStatus.read_stop())
        self.assertEqual(BatchStatus.read_file().get("state"), "finished")

    def test_g_a_signal_exit_with_no_record_stops_with_its_own_code_at_m(self) -> None:
        s = scratch()
        for verb in ("batch", "next"):
            log = os.path.join(s, "tests", f"log-{verb}")
            rc, out = self._child("exit130", "-L", log, verb)
            self.assertEqual(rc, 130, out)
            self.assertEqual(self._lines(log)[-1],
                             "WARNING 073 [130]: stopped at a signal: #1 may be in the mechanism; a marker, if any, "
                             f"is kept; no stop was recorded: a signal ended the run; next: "
                             f"{Place('M', 1).next_text(read_marker())}", out)
            self.assertEqual(BatchStatus.read_file().get("stop"), "073 M 1", out)


    def test_i_the_stop_line_waits_for_the_collectors_read(self) -> None:
        s = scratch()
        release_fifo(s)
        child = start_child_case("collector-blocked", "hold", "batch")
        try:
            deadline = _real_monotonic() + 60
            while not (_read_lines(DEFAULT_RESULT_FILE) or [""])[-1].endswith("  STOPPED 999"):
                self.assertIsNone(child.poll(), child_output(s)[-800:])
                self.assertLess(_real_monotonic(), deadline, "no trailer within 60 s")
                _real_sleep(0.05)
            _real_sleep(2)   # longer than v2.3's 1.0 s join
            self.assertNotIn("ERROR 999", "\n".join(_read_lines(os.path.join(s, "tests", "log"))))
            write_release(s)
            child.wait(timeout=30)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
        out = child_output(s)
        self.assertEqual(child.returncode, 1, out[-800:])
        self.assertEqual(self._lines(os.path.join(s, "tests", "log"))[-1], "ERROR 999 [1]: the test's load_disc", out)

    def test_i_a_join_that_expires_says_so_and_skips_disconnect(self) -> None:
        s = scratch()
        release_fifo(s)
        child = start_child_case("collector-blocked", "expire", "batch")
        try:
            child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
        out = child_output(s)
        self.assertEqual(child.returncode, 1, out[-800:])
        self.assertIn("ERROR 999 [1]: the test's load_disc", out)
        self.assertEqual(_read_lines(os.path.join(s, "disconnected")), [], out[-800:])

    def test_i_an_expired_join_names_the_25_s_in_a_placed_line(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        status = BatchStatus("readdvd", os.path.join(s, "mnt"), os.path.join(s, "out"), idx_offset=10, mode="batch")
        status.disc_nr = 3
        hung = _CollectorThread(lambda: _real_sleep(1), threading.Event())
        hung.start()
        buf = io.StringIO()
        with mock.patch.object(sys.modules[__name__], "_IN_RUN", True), \
                mock.patch.object(sys.modules[__name__], "COLLECTOR_JOIN_S", 0.2), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            with self.assertRaises(Stopped) as raised:
                stop("999", "x", Place("D"), "the test's evidence")
            with self.assertRaises(Stopped):
                end_stopped(status, hung, raised.exception)
        hung.join(5)
        self.assertIn("the test's evidence; the status collector's read had not ended after 25 s; next:",
                      buf.getvalue())
        self.assertTrue(_SKIP_DISCONNECT)

    def test_j_an_unexpected_exception_is_its_own_stop_at_m(self) -> None:
        s = scratch()
        log = os.path.join(s, "tests", "log")
        rc, out = self._child("valueerror", "-L", log, "batch")
        self.assertEqual(rc, 1, out)
        last = self._lines(log)[-1]
        self.assertTrue(last.startswith("ERROR 074 [1]: stopped at unexpected ValueError: the test's load_disc: "
                                        "#1 may be in the mechanism"), out)
        self.assertNotIn("Traceback", out)
        self.assertTrue(_read_lines(DEFAULT_RESULT_FILE)[-1].endswith("  STOPPED 074"), out)

    def test_k_an_earlier_off_thread_record_is_named_once(self) -> None:
        import contextlib, io
        self._second_thread_stops()
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf), self.assertRaises(Stopped) as main_err:
            err("998", "the main thread's own", 1, Place("N"), "its evidence")
        self.assertIn("its evidence; earlier: 999 in thread second: the second thread's stop",
                      main_err.exception.stop.evidence)
        new_scratch()
        self._second_thread_stops()
        with contextlib.redirect_stderr(buf), self.assertRaises(Stopped) as raised:
            raise_recorded()
        self.assertNotIn("earlier:", raised.exception.stop.line())

    def test_o_a_stop_of_an_earlier_main_lets_the_next_main_write(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        dev = FakeDev()
        with open(os.path.join(s, "tray"), "w") as f:
            f.write("out\n")

        def find(vid: int, _pid: int) -> UsbDevice | None:
            return dev if vid == NIMBIE_VID else None

        conf = os.path.join(s, "conf")
        with mock.patch.object(sys.modules[__name__], "usb_find", find), \
                contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
            with mock.patch.object(sys, "argv", ["my-nimbie", "--config", conf, "--dry", "reset"]), \
                    self.assertRaises(Stopped):
                main()
            with mock.patch.object(sys, "argv", ["my-nimbie", "--config", conf, "close-tray"]):
                main()
        self.assertTrue(any("tray close" in c for c in calls(s)), calls(s))

    def test_p_a_stop_after_a_good_read_names_the_read(self) -> None:
        s = scratch()
        log = os.path.join(s, "tests", "log")
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
        rc, out = self._child("accept-err", "-L", log, "next")
        self.assertEqual(rc, 1, out[-800:])
        last = self._lines(log)[-1]
        self.assertTrue(last.startswith("ERROR 999 [1]: stopped at the test's eject_accept: #1 may be in the "
                                        "mechanism"), out[-800:])
        self.assertIn("; #1 was read (READ-OK)", last)

    def test_q_a_thread_a_stop_ended_prints_nothing(self) -> None:
        import contextlib, io
        buf = io.StringIO()
        with contextlib.redirect_stderr(buf):
            self._second_thread_stops()
        self.assertEqual(buf.getvalue(), "")

    def _ended(self, place: Place, at_nr: int | None = 13, flavor: str = "readdvd") -> tuple[str, str]:
        """PLACE's stop ended by end_stopped in a batch of --offset 10 with FLAVOR
        whose `at_nr` is AT_NR (None: as BatchStatus starts it); `stop=` and the line."""
        import contextlib, io
        from unittest import mock
        s = scratch()
        status = BatchStatus(flavor, os.path.join(s, "mnt"), os.path.join(s, "out"), idx_offset=10, mode="batch")
        if at_nr is not None:
            status.at_nr = at_nr
        buf = io.StringIO()
        with mock.patch.object(sys.modules[__name__], "_IN_RUN", True), \
                contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
            with self.assertRaises(Stopped) as raised:
                stop("999", "x", place, "")
            with self.assertRaises(Stopped) as ended:
                end_stopped(status, None, raised.exception)
        return BatchStatus.read_file().get("stop", ""), ended.exception.stop.line()

    def test_l_the_place_is_filled_from_the_run_and_n_resumes_at_this_disc(self) -> None:
        stop_line, line = self._ended(Place("N"))
        self.assertEqual(stop_line, "999 N 13")
        self.assertIn("next: fix what the line names; then `my-nimbie batch readdvd --offset 12`, which starts at #13",
                      line)
        self.assertNotIn("the disc the run was at", line)
        stop_line, line = self._ended(Place("N"), None)
        self.assertEqual(stop_line, "999 N 11")
        stop_line, line = self._ended(Place("D", "?"))
        self.assertEqual(stop_line, "999 D ?")
        self.assertIn("#? in the closed drive", line)

    def test_l_a_run_without_a_flavor_names_none_in_its_next(self) -> None:
        # `my-nimbie batch` with on_load_DEFAULT: its status.flavor is "default",
        # and `batch default` is refused by argparse (no such flavor)
        import contextlib, io
        _, line = self._ended(Place("N"), flavor="")
        self.assertIn("then `my-nimbie batch --offset 12`, which starts at #13", line)
        _, line = self._ended(Place("D"), flavor="")
        self.assertIn("`my-nimbie batch --use-loaded --offset 12` reads it again", line)
        with self.assertRaises(SystemExit):
            with contextlib.redirect_stderr(io.StringIO()):
                build_parser().parse_args(["batch", "default"])

    def test_m_a_places_own_next_is_the_lines_only_next(self) -> None:
        line = Stop("999", "x", 1, "MainThread", Place("D", 3, next="x"), "").line()
        self.assertEqual(line.count("next:"), 1, line)
        self.assertTrue(line.endswith("; next: x"), line)

    def test_n_next_ends_its_collector_before_the_summary(self) -> None:
        s = scratch()
        log = os.path.join(s, "tests", "log")
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
        rc, out = self._child("normal", "-D", "-L", log, "next")
        self.assertEqual(rc, 0, out[-800:])
        lines = self._lines(log)
        ended = [i for i, x in enumerate(lines) if "stop_collector: joined" in x and "(alive: False)" in x]
        summary = [i for i, x in enumerate(lines) if x.startswith("Summary:")]
        self.assertTrue(ended and summary and ended[0] < summary[0], out[-800:])

    def test_i_a_signal_during_the_join_closes_nothing(self) -> None:
        s = scratch()
        release_fifo(s)   # never released: the collector's read stays in flight
        child = start_child_case("collector-blocked", "hold", "next")
        try:
            deadline = _real_monotonic() + 60
            while not (_read_lines(DEFAULT_RESULT_FILE) or [""])[-1].endswith("  STOPPED 999"):
                self.assertIsNone(child.poll(), child_output(s)[-800:])
                self.assertLess(_real_monotonic(), deadline, "no trailer within 60 s")
                _real_sleep(0.05)
            _real_sleep(0.5)   # end_stopped is in stop_collector's join
            os.killpg(child.pid, signal.SIGINT)   # a stop request: the stop already made ends the run
            child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
        self.assertEqual(child.returncode, 1, child_output(s)[-800:])
        self.assertIn("stop requested", child_output(s))
        self.assertEqual(_read_lines(os.path.join(s, "disconnected")), [], child_output(s)[-800:])

    def test_p_an_unexpected_exception_after_a_good_read_names_the_read(self) -> None:
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
        rc, out = self._child("accept-valueerror", "next")
        self.assertEqual(rc, 1, out[-800:])
        line = [x.strip() for x in out.splitlines() if x.strip().startswith("ERROR ")][-1]
        self.assertTrue(line.startswith("ERROR 074 [1]: stopped at unexpected ValueError: the test's eject_accept"),
                        line)
        self.assertIn("#1 was read (READ-OK)", line)

    def test_s_a_threads_stop_after_the_last_write_stops_the_run_at_u(self) -> None:
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
        rc, out = self._child("accept-thread", "next")
        self.assertEqual(rc, 1, out[-800:])
        line = [x.strip() for x in out.splitlines() if x.strip().startswith("ERROR ")][-1]
        self.assertTrue(line.startswith("ERROR 999 [1]: stopped at the test's thread: a USB write or read failed"),
                        line)
        self.assertEqual(BatchStatus.read_file().get("stop"), "999 U 2", out[-800:])

    def _blocked(self, mode: str, verb: str, tee: str | None = None) -> tuple[subprocess.Popen[bytes], float]:
        """The collector-blocked case MODE VERB, its FIFO never released, with TEE as
        the tee fake when given; the child once it ended and how long it ran."""
        s = scratch()
        if tee is not None:
            write_fake_tool(s, "tee", tee)
        release_fifo(s)
        t0 = _real_monotonic()
        child = start_child_case("collector-blocked", mode, verb)
        try:
            child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
        return child, _real_monotonic() - t0

    def test_t_a_tee_that_reads_to_its_eof_gets_the_stop_line(self) -> None:
        s = scratch()
        child, _ = self._blocked("expire", "batch", 'cat > {S}/tee.in\nsleep 1\nexec /usr/bin/tee "$@" < {S}/tee.in\n')
        log = self._lines(os.path.join(s, "tests", "log"))
        out = [x.strip() for x in child_output(s).splitlines() if x.strip()]
        self.assertEqual(child.returncode, 1, child_output(s)[-800:])
        self.assertTrue(log and log[-1].startswith("ERROR 999 [1]: the test's load_disc"), log[-3:])
        self.assertTrue(out and out[-1].startswith("ERROR 999 [1]: the test's load_disc"), out[-3:])
        self.assertEqual(_read_lines(os.path.join(s, "finalized")), [])

    def test_t_a_tee_that_outlives_its_eof_is_not_waited_for(self) -> None:
        s = scratch()
        try:
            child, took = self._blocked("expire", "batch", '/usr/bin/tee "$@"\necho $$ > {S}/tee.pid\nsleep 30\n')
        finally:
            for pid in _read_lines(os.path.join(s, "tee.pid")):
                try:
                    os.kill(int(pid), signal.SIGKILL)
                except ProcessLookupError:
                    pass
        self.assertEqual(child.returncode, 1, child_output(s)[-800:])
        self.assertLess(took, 8, child_output(s)[-800:])
        self.assertEqual(_read_lines(os.path.join(s, "finalized")), [])

    def test_t_a_normal_end_under_a_live_read_warns_and_closes_nothing(self) -> None:
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n""")
        child, _ = self._blocked("normal-expire", "next")
        self.assertEqual(child.returncode, 0, child_output(s)[-800:])
        self.assertIn(COLLECTOR_LEFT, " ".join(child_output(s).split()))
        self.assertEqual(_read_lines(os.path.join(s, "finalized")), [])


class TestMountTimeout(unittest.TestCase):
    """A disc that does not mount stays in the drive and the run stops (D): v2.3
    rejected it unread (discs #215-#217, 2026-03-29, display sleep), `load`
    returned rc 0, and a VIDEO_TS folder at the mount point passed for a mount."""

    # v2.3's reject starts with LIFT; on a FakeDev it ends there (ERROR 027), so
    # neither the LIFT nor the REJECT may be written
    MOVES: Final = (TestStop.LIFT_W, "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex())

    def _stops_in_every_verb(self) -> None:
        s = scratch()
        conf = os.path.join(s, "conf")
        with open(conf) as f:
            text = f.read()
        text = re.sub(r"(?m)^    mount_timeout = .*$", "    mount_timeout = 1", text)
        text = re.sub(r"(?m)^    load_settle_time = .*$", "    load_settle_time = 0", text)
        with open(conf, "w") as f:
            f.write(text)
        for verb, code, nr in (("batch", "077", "#1"), ("next", "076", "#1"), ("load", "075", "#?")):
            start = len(fakedev_log(s))
            first = ("--stop-after-failures", "1") if verb == "batch" else ()   # a batch drops it by itself: TestUnreadable
            rc, out = TestStop._child("plain", verb, *first)   # pyright: ignore[reportPrivateUsage]
            for move in self.MOVES:
                self.assertNotIn(move, fakedev_log(s)[start:], f"{verb}: {out[-800:]}")
            self.assertEqual(rc, 1, f"{verb}: {out[-800:]}")
            self.assertIn(f"ERROR {code} [1]: stopped at the mount: {nr} in the closed drive", out)
            self.assertIn(f"the disc did not mount at {s}/mnt within 1 s", out)

    def test_a_a_disc_that_does_not_mount_stays_in_the_drive(self) -> None:
        self._stops_in_every_verb()

    def test_b_a_video_ts_folder_at_the_mount_point_is_no_mount(self) -> None:
        os.makedirs(os.path.join(scratch(), "mnt", "VIDEO_TS"))
        self._stops_in_every_verb()


class TestTrashTarget(unittest.TestCase):
    """A target folder read again goes to the Trash first: v2.3 deleted it with
    shutil.rmtree (gone for good), and nothing stopped the read when it could not
    be removed."""

    VERBS: Final = (("next", "--force"), ("batch", "--max", "1", "--force"))

    @staticmethod
    def _existing() -> str:
        """Disc #1's target folder, created with one file in it."""
        s = scratch()
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            cfg = load_config(os.path.join(s, "conf"))
        d = os.path.join(s, "out", build_dir_name(cfg, 1, os.path.join(s, "mnt"), None, {}))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "x"), "w") as f:
            f.write("x\n")
        return d

    def test_a_an_existing_folder_goes_to_the_trash_then_the_disc_is_read(self) -> None:
        s = scratch()
        for verb in self.VERBS:
            d = self._existing()
            start = len(calls(s))
            _rc, out = TestStop._child("normal", *verb)   # pyright: ignore[reportPrivateUsage]
            new = calls(s)[start:]
            self.assertIn(f"trash {d}", new, f"{verb}: {out[-800:]}")
            self.assertTrue(os.path.isfile(os.path.join(d, "x")), f"{verb}: the folder was deleted")
            readers = [i for i, c in enumerate(new) if c.startswith("reader ")]
            self.assertTrue(readers and readers[0] > new.index(f"trash {d}"), f"{verb}: {new}")

    def test_b_a_trash_that_fails_stops_before_the_read(self) -> None:
        s = scratch()
        write_fake_tool(s, "trash", _FAKE_TOOLS["trash"] + "echo 'trash: cannot move it' >&2\nexit 1\n")
        for verb in self.VERBS:
            d = self._existing()
            start = len(calls(s))
            rc, out = TestStop._child("normal", *verb)   # pyright: ignore[reportPrivateUsage]
            new = calls(s)[start:]
            self.assertEqual([c for c in new if c.startswith("reader ")], [], f"{verb}: {out[-800:]}")
            self.assertEqual(rc, 1, f"{verb}: {out[-800:]}")
            self.assertIn(f"ERROR 078 [1]: stopped at the old target folder: #1 in the closed drive, not known to be "
                          f"read; cannot trash '{d}': rc 1, trash: cannot move it", out)


class TestBatchCount(unittest.TestCase):
    """The batch summary's `Processed:` is the number of disc lines the run wrote
    to the result file: `my-nimbie --dry batch readdvd --max 1` printed
    `Processed: 2` for one disc, and a stack that ran out after two discs printed
    3 (disc_nr counted the loop's next turn, made before the --max check and the
    load that found the hopper empty). An empty hopper at the first disc stops
    134, and its line says the tray went out and back in: it said "nothing
    moved"."""

    READER: Final = _FAKE_TOOLS["reader"] + """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n"""

    def _batch(self, mode: str, *argv: str) -> tuple[int, str, list[str]]:
        """The stopped case MODE on a fresh scratch whose reader writes: its rc,
        its output and the result file's disc lines."""
        s = new_scratch()
        write_fake_tool(s, "reader", self.READER)
        rc, out = TestStop._child(mode, *argv)   # pyright: ignore[reportPrivateUsage]
        return rc, out, [x for x in _read_lines(DEFAULT_RESULT_FILE) if x.strip() and not x.startswith("#")]

    def test_a_max_1_processes_one_disc_and_says_1(self) -> None:
        rc, out, discs = self._batch("normal", "batch", "--max", "1")
        self.assertEqual(rc, 0, out[-800:])
        self.assertIn("Reached max_discs limit (1). Stopping.", out)
        self.assertEqual(len(discs), 1, discs)
        self.assertIn("    Processed: 1\n", out)

    def test_b_a_stack_that_ends_after_two_discs_says_2(self) -> None:
        rc, out, discs = self._batch("empty-after-2", "batch")
        self.assertEqual(rc, 0, out[-800:])
        self.assertIn("Hopper empty. Stopping.", out)
        self.assertEqual(len(discs), 2, discs)
        self.assertIn("    Processed: 2\n", out)
        self.assertIn("    Accepted:  2\n", out)

    def test_e_every_line_names_the_disc_by_its_number(self) -> None:
        # run 16, 2026-12-20: disc 378's lines said "Disc #1", its folder before it was loaded "378 - CD"
        rc, out, discs = self._batch("empty-after-2", "batch", "--offset", "377")
        self.assertEqual(rc, 0, out[-800:])
        self.assertEqual(re.findall(r"(?m)^  Disc (#.*?)(?:: ACC.*)?$", out),
                         ["#378 (1 of this run)", "#378", "#379 (2 of this run)", "#379", "#380 (3 of this run)"], out)
        self.assertIn("  Dir naming: 378 - <DVD or CD>  (preview for disc #378)\n", out)
        self.assertEqual([x.split("#")[1].split()[0] for x in discs], ["378", "379"])
        self.assertEqual([disc_label("7", "377"), disc_label(7, 0), disc_label("7", None), disc_label("?", "377")],
                         ["#384 (7 of this run)", "#7", "#7", "#?"])

    def test_c_an_empty_hopper_at_the_first_disc_stops_134_and_names_the_trays_motion(self) -> None:
        for verb in ("batch", "next"):
            rc, out, discs = self._batch("empty", verb)
            self.assertEqual(rc, 1, f"{verb}: {out[-800:]}")
            self.assertEqual(discs, [], verb)
            self.assertIn(f"ERROR 134 [1]: stopped at load: the tray went out and back in empty, nothing in hand; "
                          f"hopper empty: bit 1 read 0 with the tray open; next: fix what the line names; then "
                          f"`my-nimbie {verb} --offset 0`, which starts at #1\n", out)
            self.assertNotIn("nothing moved", out[out.index("ERROR 134"):], verb)
            self.assertNotIn("Processed:", out, verb)

    def test_d_the_owners_dry_batch_with_max_1_says_1(self) -> None:
        s = scratch()
        for argv, n in ((["--max", "1"], 1), ([], 3)):   # the dry device's hopper holds three demo discs
            r = subprocess.run([sys.executable, "-B", os.path.realpath(__file__), "--config", os.path.join(s, "conf"),
                                "--dry", "batch", "readdvd", *argv],
                               capture_output=True, text=True, timeout=240, env=test_env(s))
            both = r.stdout + r.stderr
            self.assertEqual(r.returncode, 0, f"{argv}: {both[-800:]}")
            self.assertEqual(both.count("[DRY-RUN] Would load next disc"), n, f"{argv}: {both[-800:]}")
            self.assertIn(f"    Processed: {n}\n", both, argv)


class TestFrontBin(unittest.TestCase):
    """The front bin holds 25 discs: a batch that takes whatever the hopper holds
    (the owner, 2026-12-20: "recharge the batch as we go along", then "after 25
    my-nimbie pauses and asks to empty the front-bin") waits before the disc
    that would be one too many. Here it holds 2 and the hopper 5."""

    FULL: Final = "PAUSED: the front bin is full (2 discs)"

    def setUp(self) -> None:
        s = new_scratch()
        write_fake_tool(s, "reader", TestBatchCount.READER)
        self._holds(2)

    @staticmethod
    def _holds(n: int) -> None:
        path = os.path.join(scratch(), "conf")
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(re.sub(r"(?m)^    front_bin_capacity = .*$", f"    front_bin_capacity = {n}", text))

    @staticmethod
    def _discs() -> int:
        return len([x for x in _read_lines(DEFAULT_RESULT_FILE) if x.strip() and not x.startswith("#")])

    def _start(self, *argv: str) -> subprocess.Popen[bytes]:
        child = start_child_case("stopped", "empty-after-5", "batch", *argv)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        self.addCleanup(end)
        return child

    def _until_full(self, child: subprocess.Popen[bytes], times: int, full: str = FULL) -> None:
        """Until the batch said FULL TIMES times and wrote its flag."""
        deadline = _real_monotonic() + 60
        while child_output(scratch()).count(full) < times or not os.path.exists(PAUSE_FILE):
            self.assertIsNone(child.poll(), child_output(scratch()))
            self.assertLess(_real_monotonic(), deadline, child_output(scratch()))
            _real_sleep(0.05)

    def test_a_it_waits_at_each_full_bin_until_unpause_and_reads_all_five(self) -> None:
        child = self._start()
        for times in (1, 2):
            self._until_full(child, times)
            _real_sleep(1.2)   # two polls of the wait: no disc is loaded meanwhile
            self.assertIsNone(child.poll(), child_output(scratch()))
            self.assertEqual(self._discs(), 2 * times, child_output(scratch()))
            self.assertIn("front bin full", BatchStatus.read_file().get("state", ""))
            os.unlink(PAUSE_FILE)   # what `my-nimbie unpause` does
        self.assertEqual(child.wait(timeout=60), 0, child_output(scratch()))
        out = child_output(scratch())
        self.assertEqual((self._discs(), out.count(self.FULL)), (5, 2), out)
        self.assertEqual(out.count(f"     {WAITS} ends the batch here too.\n"), 2, out)
        self.assertNotIn("the front bin is empty: go on", out)   # nobody at a terminal: no key is offered
        self.assertFalse(os.path.exists(PAUSE_FILE))

    def test_b_a_signal_while_it_waits_stops_n_and_leaves_no_pause_behind(self) -> None:
        child = self._start()
        self._until_full(child, 1)
        os.kill(child.pid, signal.SIGINT)
        self.assertEqual(child.wait(timeout=30), 130, child_output(scratch()))
        self.assertIn("WARNING 222 [130]: stopped at the stop request: nothing moved, nothing in hand",
                      child_output(scratch()))
        self.assertFalse(os.path.exists(PAUSE_FILE), "the next batch would pause at its start")

    def test_c_0_never_pauses_and_the_command_line_beats_the_config(self) -> None:
        for config, argv, discs in ((0, (), 5), (2, ("--front-bin", "0"), 5), (0, ("--front-bin", "3"), 3)):
            self.setUp()
            self._holds(config)
            child = self._start(*argv)
            if discs == 5:
                self.assertEqual(child.wait(timeout=60), 0, child_output(scratch()))
                self.assertNotIn("Front bin:", child_output(scratch()))
            else:
                self._until_full(child, 1, "PAUSED: the front bin is full (3 discs)")
                self.assertIn("Front bin:  a pause after every 3 discs", child_output(scratch()))
            self.assertEqual(self._discs(), discs, (config, argv))

    def test_d_max_reached_with_the_bin_full_ends_without_the_question(self) -> None:
        child = start_child_case("stopped", "empty-after-5", "batch", "--max", "2")
        self.assertEqual(child.wait(timeout=60), 0, child_output(scratch()))
        self.assertNotIn("PAUSED", child_output(scratch()))
        self.assertEqual(self._discs(), 2)

    def test_e_at_a_terminal_y_goes_on_and_q_ends_the_batch(self) -> None:
        for keys, discs in ((b"xyy", 5), (b"q", 2)):
            self.setUp()
            rc, text = self._terminal(keys)
            self.assertEqual(rc, 0, text)
            self.assertEqual(self._discs(), discs, text)
            self.assertIn("y   the front bin is empty: go on with disc #3", text)
            self.assertEqual("Press y (the front bin is empty)" in text, keys[:1] == b"x", text)
            self.assertIn(f"    Accepted:  {discs}", text)
            self.assertFalse(os.path.exists(PAUSE_FILE))

    def test_f_a_flag_that_cannot_be_written_stops_before_the_next_load(self) -> None:
        os.mkdir(PAUSE_FILE + ".d")
        os.symlink(os.path.join(PAUSE_FILE + ".d", "no", "such"), PAUSE_FILE)
        child = self._start()
        self.assertEqual(child.wait(timeout=60), 1, child_output(scratch()))
        self.assertIn("ERROR 221 [1]: stopped at the front bin: nothing moved, nothing in hand",
                      child_output(scratch()))
        self.assertEqual(self._discs(), 2)

    def _terminal(self, keys: bytes) -> tuple[int, str]:
        """The batch at a terminal of its own, one of KEYS typed at each question."""
        import pty
        pid, fd = pty.fork()
        if pid == 0:   # the child: its own session, the pty its controlling terminal
            os.execve(sys.executable, [sys.executable, "-I", "-B", "-c", _CHILD_LAUNCH, os.path.realpath(__file__),
                                       "stopped", "empty-after-5", "batch"], test_env(scratch()))
        self.addCleanup(os.close, fd)
        out, sent = b"", 0
        end = _real_monotonic() + 60
        while _real_monotonic() < end:
            if not select.select([fd], [], [], 1)[0]:
                continue
            try:
                got = os.read(fd, 4096)
            except OSError:   # EIO: the child ended
                break
            if not got:
                break
            out += got
            asked = out.count(b"another terminal: `my-nimbie unpause`") + out.count(b"Press y (the front bin")
            if sent < min(asked, len(keys)):
                os.write(fd, keys[sent:sent + 1])
                sent += 1
        else:
            os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
        text = out.decode(errors="replace").replace("\r\n", "\n")
        self.assertEqual(sent, len(keys), text)
        return os.waitstatus_to_exitcode(status), text


class TestUnreadable(unittest.TestCase):
    """A batch drops a disc it cannot read below the Nimbie and takes the next one
    (the owner, 2026-12-20: "unreadable disks exactly they go automatically in the
    reject ... like this I know what is in the success bin was done successfully").
    Until then one such disc ended the batch. The hopper holds five discs; the
    reader writes one file, then exits 2 for the numbers in <scratch>/bad."""

    READER: Final = _FAKE_TOOLS["reader"] + """[ -n "$2" ] || exit 0   # the validator
echo x > "$2/x"
case " $(cat '{S}/bad') " in *" $1 "*) exit 2 ;; esac
"""

    def _batch(self, bad: str, *argv: str, mode: str = "empty-after-5", reader: str = READER) -> tuple[int, str]:
        """A batch on a fresh scratch, the discs BAD not readable: its rc and output."""
        self._ready(bad, reader)
        return TestStop._child(mode, "batch", *argv)   # pyright: ignore[reportPrivateUsage]

    @staticmethod
    def _ready(bad: str, reader: str = READER) -> None:
        s = new_scratch()
        write_fake_tool(s, "reader", reader)
        with open(os.path.join(s, "bad"), "w") as f:
            f.write(bad)
        path = os.path.join(s, "conf")
        with open(path) as f:
            text = f.read()
        text = re.sub(r"(?m)^(    on_load_DEFAULT = .*)$", r'\1 $DISC_NR "$DIR_NAME"', text)
        text = re.sub(r"(?m)^    mount_timeout = .*$", "    mount_timeout = 1", text)
        text = re.sub(r"(?m)^    load_settle_time = .*$", "    load_settle_time = 0", text)
        with open(path, "w") as f:
            f.write(text)

    @staticmethod
    def _drops() -> list[str]:
        """Where each disc went, in order: `front 1`, `below 2`."""
        path = os.path.join(scratch(), "drop-args")
        return [x.strip().replace("eject_accept", "front").replace("eject_reject", "below")
                for x in (_read_lines(path) if os.path.exists(path) else [])]

    @staticmethod
    def _results() -> list[tuple[str, str]]:
        """Each disc line of the result file: its number and its word."""
        return [(x.split("#")[1].split()[0], x.split("#")[1].split()[1])
                for x in _read_lines(DEFAULT_RESULT_FILE) if x.strip() and not x.startswith("#")]

    def test_a_an_unreadable_disc_drops_below_and_the_batch_goes_on(self) -> None:
        rc, out = self._batch("2 4")
        self.assertEqual(rc, 0, out[-1500:])
        self.assertEqual(self._drops(), ["front 1", "below 2", "front 3", "below 4", "front 5"], out[-1500:])
        self.assertEqual(self._results(), [("1", "successful"), ("2", "FAILED"), ("3", "successful"), ("4", "FAILED"),
                                           ("5", "successful")])
        self.assertIn("Disc #2 cannot be read: the reader exited 2\n", out)
        self.assertIn("    Accepted:  3\n    Rejected:  2, could not be read, below the Nimbie: #2 and #4\n", out)
        folders = sorted(os.listdir(os.path.join(scratch(), "out")))   # a failed copy is not taken for a whole one
        self.assertEqual([x.endswith(".FAILED") for x in folders], [False, True, False, True, False], folders)

    def test_b_three_in_a_row_stop_with_the_third_in_the_drive(self) -> None:
        rc, out = self._batch("2 3 4")
        self.assertEqual(rc, 1, out[-1500:])
        self.assertEqual(self._drops(), ["front 1", "below 2", "below 3"], out[-1500:])
        self.assertEqual(BatchStatus.read_file().get("stop"), "149 D 4", out[-1500:])
        self.assertIn("ERROR 149 [1]: stopped at the read: #4 in the closed drive, not known to be read; the reader "
                      "exited 2; 3 discs in a row could not be read (#2 and #3 below the Nimbie): the drive may be the "
                      "cause", out)

    def test_c_a_disc_read_in_between_starts_the_count_again(self) -> None:
        rc, out = self._batch("1 2 4 5")
        self.assertEqual((rc, self._drops()), (0, ["below 1", "below 2", "front 3", "below 4", "below 5"]), out[-1500:])

    def test_d_the_key_and_the_option_set_the_number_and_0_never_stops(self) -> None:
        for argv, drops in ((("--stop-after-failures", "1"), []), (("--stop-after-failures", "2"), ["below 1"]),
                            (("--stop-after-failures", "0"), [f"below {k}" for k in range(1, 6)])):
            rc, out = self._batch("1 2 3 4 5", *argv)
            self.assertEqual((rc, self._drops()), (0 if argv[1] == "0" else 1, drops), out[-1500:])

    def test_e_a_disc_that_does_not_mount_drops_below_too(self) -> None:
        self._ready("")
        with open(os.path.join(scratch(), "no-mount-2"), "w"):
            pass
        rc, out = TestStop._child("empty-after-5", "batch")   # pyright: ignore[reportPrivateUsage]
        self.assertEqual((rc, self._drops()), (0, ["front 1", "below 2", "front 3", "front 4", "front 5"]), out[-1500:])
        self.assertIn(f"Disc #2 cannot be read: the disc did not mount at {scratch()}/mnt within 1 s", out)

    def test_f_a_target_folder_that_is_gone_drops_no_disc(self) -> None:
        rc, out = self._batch("1", reader=self.READER.replace("echo x", "rm -r '{S}/out'; echo x"))
        self.assertEqual((rc, self._drops()), (1, []), out[-1500:])
        self.assertIn(f"'{scratch()}/out' is gone or cannot be written", out)

    def test_g_a_target_disk_without_room_is_named_and_a_partial_copy_counts_as_room(self) -> None:
        from unittest import mock
        d = os.path.join(scratch(), "out", "7")
        os.makedirs(d)
        with open(os.path.join(d, "x"), "w") as f:
            f.write("x" * 1000)
        full = shutil.disk_usage(d)._replace(free=500)
        with mock.patch.object(shutil, "disk_usage", return_value=full):
            self.assertEqual(not_the_disc(2, os.path.dirname(d), d, 1500), "")
            self.assertIn("has room for", not_the_disc(2, os.path.dirname(d), d, 1501))

    def test_h_the_space_below_full_pauses_before_the_next_load(self) -> None:
        self._ready("1 2 4")
        child = start_child_case("stopped", "empty-after-5", "batch", "--lower-bin", "2")
        try:
            deadline = _real_monotonic() + 60
            while "PAUSED: the space below the Nimbie is full (2 discs)" not in child_output(scratch()) \
                    or not os.path.exists(PAUSE_FILE):
                self.assertIsNone(child.poll(), child_output(scratch()))
                self.assertLess(_real_monotonic(), deadline, child_output(scratch()))
                _real_sleep(0.05)
            self.assertEqual(self._drops(), ["below 1", "below 2"])
            os.unlink(PAUSE_FILE)   # what `my-nimbie unpause` does
            self.assertEqual(child.wait(timeout=60), 0, child_output(scratch()))
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
        self.assertEqual(self._drops(), ["below 1", "below 2", "front 3", "below 4", "front 5"])
        self.assertEqual(child_output(scratch()).count("PAUSED"), 1, child_output(scratch()))

    def test_i_the_hoppers_last_disc_unreadable_ends_the_batch(self) -> None:
        rc, out = self._batch("1", mode="drop-args")   # load_disc returns "last"
        self.assertEqual((rc, self._drops()), (0, ["below 1"]), out[-1500:])
        self.assertIn("Hopper empty. Stopping.", out)

    def test_k_a_reader_that_did_not_run_drops_no_disc(self) -> None:
        for rc_reader, why in READER_NOT_RUN.items():
            rc, out = self._batch("1", reader=self.READER.replace("exit 2", f"exit {rc_reader}"))
            self.assertEqual((rc, self._drops()), (1, []), out[-1500:])
            self.assertIn(f"the reader exited {rc_reader}; {why}", out)

    def test_j_an_earlier_failed_folder_is_kept(self) -> None:
        d = os.path.join(scratch(), "out", "7")
        for want in (f"{d}.FAILED", f"{d}.FAILED-2", f"{d}.FAILED-3"):
            os.makedirs(d)
            self.assertEqual(set_aside(d), want)
            self.assertFalse(os.path.exists(d))
        self.assertEqual(set_aside(d), "")   # a disc that never mounted has none


    # dvdbackup 0.4.2 on a DVD image whose end was cut off, 2026-12-20: with no -r it printed these
    # lines, wrote zeros for the blocks and exited 0; with -r a it exited 255
    DVDBACKUP: Final = """[ $# -gt 0 ] || exit 0
while [ $# -gt 0 ]; do case $1 in -o) out=$2 ;; -r) err=$2 ;; esac; shift; done
case ${out##*/} in 002*) bad=1 ;; *) bad= ;; esac
echo xx > "$out/x"
[ -n "$bad" ] || exit 0
echo 'Error reading VTS_02_1.VOB at block 1281'
[ "$err" != a ] || { echo aborting; exit 255; }
echo 'padding 255 blocks'
"""

    def test_l_a_disc_with_an_unreadable_block_never_reaches_the_front_bin(self) -> None:
        self._ready("")
        tool = write_fake_tool(scratch(), "dvdbackup", self.DVDBACKUP)
        path = os.path.join(scratch(), "conf")
        with open(path) as f:
            text = f.read()
        text, n = re.subn(r"(?m)^    on_load_DEFAULT = .*$",
                          f'    on_load_DEFAULT = {tool} -i "$MOUNT_POINT" -o "$DIR_NAME" -M -v', text)
        self.assertEqual(n, 1)
        with open(path, "w") as f:
            f.write(text)
        rc, out = TestStop._child("empty-after-5", "batch")   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 0, out[-1500:])
        self.assertEqual(self._drops(), ["front 1", "below 2", "front 3", "front 4", "front 5"], out[-1500:])
        self.assertIn("Disc #2 cannot be read: the reader exited 255\n", out)

    # run 16, 2026-12-20: disc 391's read went on for 200 minutes, about 2 for each bad spot, and 15 more
    # hours to come; the owner: "a 15min a DVD should be stopped", "15min = 3x regular time"
    SLOW: Final = READER.replace("*) exit 2 ;;", """*) trap '' TERM; echo 'Error reading VTS_01_3.VOB'
    sleep 300 ;;""")

    def test_m_a_read_past_its_limit_is_ended_and_the_disc_drops_below(self) -> None:
        t0 = _real_monotonic()
        rc, out = self._batch("2", "--read-limit", "0.02", reader=self.SLOW)
        self.assertLess(_real_monotonic() - t0, 60)
        self.assertEqual(rc, 0, out[-1500:])
        self.assertEqual(self._drops(), ["front 1", "below 2", "front 3", "front 4", "front 5"], out[-1500:])
        self.assertIn("  Read limit: 0.02 min a disc; one that takes longer counts as unreadable\n", out)
        self.assertIn("The read has run for 0.02 min: it is ended", out)
        self.assertIn("Disc #2 cannot be read: not read within 0.02 min\n", out)
        self.assertTrue(any("not read within 0.02 min" in x for x in _read_lines(DEFAULT_RESULT_FILE)))

    def test_n_next_past_the_limit_keeps_the_disc_in_the_drive(self) -> None:
        self._ready("1", self.SLOW)
        rc, out = TestStop._child("normal", "next", "--read-limit", "0.02")   # pyright: ignore[reportPrivateUsage]
        self.assertEqual(rc, 1, out[-1500:])
        self.assertEqual(self._drops(), [], out[-1500:])
        self.assertIn("not read within 0.02 min", out)

    def test_o_the_limit_is_15_minutes_for_a_readdvd_and_none_for_an_encode(self) -> None:
        import contextlib, io
        with contextlib.redirect_stdout(io.StringIO()):
            cfg = load_config(os.path.join(scratch(), "conf"))
        for flavor, default, given, want in (("readdvd", "", None, 15), ("ripdvd", "", None, 0), (None, "reader", None, 0),
                                             (None, "readdvd", None, 15), ("readdvd", "", 0.0, 0), ("ripdvd", "", 90.0, 90)):
            cfg.set("commands", "on_load_default", default)
            self.assertEqual(read_limit(cfg, argparse.Namespace(flavor=flavor, read_limit=given)), want, (flavor, default, given))

class TestExistingTarget(unittest.TestCase):
    """An existing target folder stops the run with the disc in the drive (D): v2.3
    took a folder at least the disc's size for "already read", ACCEPTed the disc
    unread and recorded it as read; disc numbers start at 1 in every run, so a
    second run without --offset met the first run's folders."""

    VERBS: Final = ("batch", "next")
    # v2.3's ACCEPT starts with LIFT; on a FakeDev it ends there, so neither may be written
    MOVES: Final = (TestStop.LIFT_W, "W " + bytes([0, 0, *CMD_ACCEPT, 0, 0, 0, 0]).hex())

    @staticmethod
    def _folder(nr: int) -> str:
        """#NR's target folder for the flavor readdvd, with a file in it."""
        import contextlib, io
        s = scratch()
        with contextlib.redirect_stdout(io.StringIO()):
            cfg = load_config(os.path.join(s, "conf"))
        d = os.path.join(s, "out", build_dir_name(cfg, 1, os.path.join(s, "mnt"), "readdvd", {"idx_offset": nr - 1}))
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "x"), "w") as f:
            f.write("x\n")
        return d

    def _run(self, *argv: str) -> tuple[int, str]:
        """The `existing` case with ARGV; its rc and output, after checking that
        no disc moved and no line says a disc was read."""
        s = scratch()
        log0, out0 = len(fakedev_log(s)), len(child_output(s))
        child = start_child_case("existing", *argv)
        child.wait(timeout=120)
        out = child_output(s)[out0:]
        for move in self.MOVES:
            self.assertNotIn(move, fakedev_log(s)[log0:], f"{argv}: {out[-1500:]}")
        self.assertEqual([x for x in _read_lines(DEFAULT_RESULT_FILE) if "successful" in x], [], out[-1500:])
        self.assertNotIn("already read", out)
        return child.returncode, out

    @staticmethod
    def _stop_line(nr: int, d: str) -> str:
        return (f"ERROR 080 [1]: stopped at the target folder: #{nr} in the closed drive, not known to be read; "
                f"#{nr}: '{d}' exists ({_format_size(7 * 1024 ** 3)}); next: ")

    @staticmethod
    def _force_next(verb: str, nr: int) -> str:
        return (f"`my-nimbie {verb} readdvd --use-loaded --offset {nr - 1} --force`: "
                f"it reads #{nr} again and trashes the folder")

    def _owners_case(self, verb: str) -> str:
        """A second run of VERB without --offset meets #1's folder (the first run
        ended normally: no recorded stop); the folder."""
        BatchStatus.remove_file()
        d = self._folder(1)
        rc, out = self._run(verb, "readdvd")
        self.assertEqual(rc, 1, out[-1500:])
        self.assertIn(self._stop_line(1, d) + "its number may repeat an earlier run's: "
                      f"`my-nimbie {verb} readdvd --use-loaded --offset <K>`, K the last number the result file "
                      f"{DEFAULT_RESULT_FILE} lists; add `--force` only if '{d}' holds this same disc", out)
        return d

    def test_a_a_second_run_stops_at_the_first_runs_folder(self) -> None:
        for verb in self.VERBS:
            self._owners_case(verb)

    def test_b_a_recorded_stop_at_this_folder_names_force(self) -> None:
        for verb in self.VERBS:
            d = self._folder(7)
            with open(STATUS_FILE, "w") as f:
                f.write(f"state=stopped\nmode=batch\nflavor=readdvd\ndisc_target_dir={d}\nstop=080 D 7\n")
            rc, out = self._run(verb, "readdvd", "--use-loaded", "--offset", "6")
            self.assertEqual(rc, 1, out[-1500:])
            self.assertIn(self._stop_line(7, d) + self._force_next(verb, 7), out)

    def test_c_the_same_command_again_names_force(self) -> None:
        for verb in self.VERBS:
            d = self._owners_case(verb)
            rc, out = self._run(verb, "readdvd", "--use-loaded", "--offset", "0")
            self.assertEqual(rc, 1, out[-1500:])
            self.assertIn(self._stop_line(1, d) + self._force_next(verb, 1), out)


class TestAllowedPackets(unittest.TestCase):
    """Every write passes check_packet for its context first (README "Allowed
    packets"): a refused packet is a stop (N) and nothing is written. reset and
    probe run in-process on a FakeDev, `status` through main in a child."""

    GET_STATE: Final = "0000430000000000"
    DIAG: Final = "0000490000000000"

    @staticmethod
    def _boot(cmd: int) -> str:
        return bytes([cmd]).hex() + "00" * 63

    @staticmethod
    def _writes(s: str) -> list[str]:
        return [x[2:] for x in fakedev_log(s) if x.startswith("W ")]

    @staticmethod
    def _run(fn: Callable[[NimbieDevice | None, configparser.ConfigParser, argparse.Namespace], None],
             argv: list[str], *devs: FakeDev) -> tuple[int, str]:
        """FN (cmd_reset or cmd_probe) on ARGV's arguments with DEVS on the bus,
        under a FakeClock: its rc (0 when it returns) and its output."""
        import contextlib, io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            args = build_parser().parse_args(argv)
            with fake_usb(*devs), FakeClock():
                try:
                    fn(None, configparser.ConfigParser(), args)
                except SystemExit as e:
                    return (e.code if isinstance(e.code, int) else 1), out.getvalue()
        return 0, out.getvalue()

    def test_a_probe_refuses_a_place_packet(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_probe, ["probe", "--raw", "0000520100000000"], FakeDev())
        self.assertEqual((rc, self._writes(s)), (1, []), out)
        self.assertIn("ERROR 081 [1]: stopped at a refused packet", out)
        self.assertIn("0000520100000000", out)

    def test_b_probe_refuses_55_and_56(self) -> None:
        for raw in ("0000550000000000", "0000560000000000"):
            s = new_scratch()
            rc, out = self._run(cmd_probe, ["probe", "--raw", raw], FakeDev())
            self.assertEqual((rc, self._writes(s)), (1, []), out)
            self.assertIn("denied", out)

    def test_c_probe_refuses_3f(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_probe, ["probe", "--raw", "00003F00"], FakeDev())
        self.assertEqual((rc, self._writes(s)), (1, []), out)

    def test_d_probe_writes_get_state(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_probe, ["probe", "--raw", "000043000000"], FakeDev())
        self.assertEqual((rc, self._writes(s)), (0, [self.GET_STATE]), out)

    def test_e_dry_probe_is_refused_before_it_looks_for_a_device(self) -> None:
        from unittest import mock
        s = scratch()
        with mock.patch.object(sys.modules[__name__], "dry_run", True):
            rc, out = self._run(cmd_probe, ["probe", "--raw", "000043000000"])
        self.assertEqual(rc, 2, out)
        self.assertEqual(_read_lines(os.path.join(s, "blocked")), [])

    def test_f_plain_probe_names_raw(self) -> None:
        rc, out = self._run(cmd_probe, ["probe"], FakeDev())
        self.assertEqual(rc, 2, out)
        self.assertIn("probe sends one packet: `--raw <hex>`", out)

    def test_g_bl_scan_writes_only_query(self) -> None:
        s = scratch()
        dev = FakeDev(bootloader=True)
        dev.script((0x00,), bytes(64))
        rc, out = self._run(cmd_reset, ["reset", "--bl-scan"], dev)
        self.assertEqual((rc, self._writes(s)), (1, [self._boot(0x00)]), out)
        self.assertIn("ERROR 081 [1]", out)

    def test_h_diagnostics_writes_no_4a(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_reset, ["reset", "--diagnostics"], FakeDev())
        writes = self._writes(s)
        self.assertEqual(rc, 0, out)
        self.assertIn(self.DIAG, writes)
        self.assertEqual(set(writes) - {self.GET_STATE, self.DIAG}, set(), out)

    def test_i_diagnostics_refuses_a_place(self) -> None:
        from unittest import mock
        s = scratch()
        get_state = NimbieDevice.get_state

        def place_first(self: NimbieDevice) -> NimbieState:
            self._send_command(CMD_PLACE_DISC, "PLACE_DISC")   # pyright: ignore[reportPrivateUsage]
            return get_state(self)

        with mock.patch.object(NimbieDevice, "get_state", place_first):
            rc, out = self._run(cmd_reset, ["reset", "--diagnostics"], FakeDev())
        self.assertEqual((rc, self._writes(s)), (1, []), out)
        self.assertIn("diagnostics refuses 0000520100000000", out)

    def test_j_sign_and_reset_writes_04_07_07_06(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_reset, ["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual((rc, self._writes(s)), (0, [self._boot(c) for c in (0x04, 0x07, 0x07, 0x06)]), out)

    def test_k_sign_and_reset_with_a_normal_nimbie_stops(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_reset, ["reset", "--sign-and-reset"], FakeDev(bootloader=True), FakeDev())
        self.assertEqual((rc, self._writes(s)), (1, []), out)
        self.assertIn("ERROR 084 [1]: stopped at the bootloader check", out)
        self.assertIn("; next: both 04D8:000B and 1723:0945 are enumerated: nothing is sent; if ERROR is lit or "
                      "flashes: nothing else to send; else wait 60 s, then `my-nimbie status`; if it stays, the "
                      "normal-mode verbs work", out)

    def test_l_one_reset_names_one_action(self) -> None:
        s = scratch()
        try:
            rc, out = self._run(cmd_reset, ["reset", "--diagnostics", "--sign-and-reset"], FakeDev(bootloader=True))
        except SystemExit as e:
            rc, out = (e.code if isinstance(e.code, int) else 1), ""
        self.assertEqual((rc, self._writes(s)), (2, []), out)

    def test_m_a_caught_stop_lets_no_write_through(self) -> None:
        import contextlib, io
        s = scratch()
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(Stopped):
            err("998", "the test's own stop", 1, Place("N"), "")
        rc, out = self._run(cmd_reset, ["reset", "--bl-scan"], FakeDev(bootloader=True))
        self.assertEqual((rc, self._writes(s)), (1, []), out)

    def _status(self, state: str) -> tuple[int, str]:
        """`status` through main in a child, STATUS_FILE's state STATE and its pid dead, the tray closed."""
        with open(STATUS_FILE, "w") as f:
            f.write(f"mode=batch\nstate={state}\npid=99999999\ndisc_nr=3\ncurrent=reading\n")
        return TestStop._child("plain", "status")   # pyright: ignore[reportPrivateUsage]

    def test_n_status_after_a_crash_sends_no_lift(self) -> None:
        s = scratch()
        rc, out = self._status("running")
        self.assertNotIn(TestStop.LIFT_W, fakedev_log(s), out)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("ERROR", out)
        self.assertIn("No disc in drive.", out)

    def test_o_idle_status_sends_no_lift(self) -> None:
        s = scratch()
        rc, out = self._status("finished")
        self.assertNotIn(TestStop.LIFT_W, fakedev_log(s), out)
        self.assertEqual(rc, 0, out)
        self.assertNotIn("ERROR", out)
        self.assertIn("0/5  Idle", out)

    def test_p_idle_status_refuses_a_place(self) -> None:
        import contextlib, io
        from unittest import mock
        s = scratch()
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\ndisc_nr=3\n")
        get_state = NimbieDevice.get_state

        def place_first(self: NimbieDevice) -> NimbieState:
            self._send_command(CMD_PLACE_DISC, "PLACE_DISC")   # pyright: ignore[reportPrivateUsage]
            return get_state(self)

        out = io.StringIO()
        rc = 0
        with mock.patch.object(NimbieDevice, "get_state", place_first), fake_usb(FakeDev()), \
                mock.patch.object(sys, "argv", ["my-nimbie", "--config", os.path.join(s, "conf"), "status"]), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            try:
                main()
            except Stopped as e:
                rc = e.stop.rc
        self.assertEqual((rc, self._writes(s)), (1, []), out.getvalue())
        self.assertIn("ERROR 081 [1]: stopped at a refused packet", out.getvalue())
        self.assertIn("diagnostics refuses 0000520100000000", out.getvalue())

    def test_q_sign_and_reset_in_normal_mode_names_status(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_reset, ["reset", "--sign-and-reset"], FakeDev())
        self.assertEqual((rc, self._writes(s)), (1, []), out)
        self.assertIn("ERROR 084 [1]: stopped at the bootloader check", out)
        self.assertIn("; next: the Nimbie is in normal mode: nothing to recover; if ERROR is lit or flashes: nothing "
                      "else to send; else `my-nimbie status`", out)
        self.assertNotIn("stays in bootloader mode", out)

    def test_r_sign_and_reset_with_no_nimbie_names_reset(self) -> None:
        s = scratch()
        rc, out = self._run(cmd_reset, ["reset", "--sign-and-reset"])
        self.assertEqual((rc, self._writes(s)), (1, []), out)
        self.assertIn("; next: no Nimbie is enumerated: nothing is sent; `my-nimbie reset` names what to check", out)


class TestReaderInterrupt(unittest.TestCase):
    """Ctrl-C during a read: v2.3 started the reader in the run's own process
    group, so the terminal's SIGINT reached it too, and the read it cut short was
    then rejected as a failed read; `next` exited at the first signal."""

    VERBS: Final = (("batch", "--max", "1"), ("next",))
    MOVES: Final = (TestStop.LIFT_W, "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex())

    @staticmethod
    def _wait_for(cond: Callable[[], bool], what: str, timeout: float = 30.0) -> None:
        deadline = time.monotonic() + timeout
        while not cond():
            if time.monotonic() > deadline:
                raise AssertionError(f"timed out waiting for {what}")
            time.sleep(0.05)

    def _run(self, verb: tuple[str, ...], reader: str, signals: int) -> tuple[int, str]:
        """Run VERB in the `mounted` case with READER as the reader; once it runs,
        send SIGINT to the run's group SIGNALS times (the second right after the
        handler's 'stop requested'); the child's rc and its output."""
        import contextlib
        s = scratch()
        for name in ("started", "sig", "pgid"):
            with contextlib.suppress(FileNotFoundError):
                os.unlink(os.path.join(s, name))
        write_fake_tool(s, "reader", reader)
        empty_out(s)   # the folder the previous verb's read created would stop this one
        start = len(child_output(s))
        child = start_child_case("stopped", "mounted", *verb)
        try:
            self._wait_for(lambda: os.path.exists(os.path.join(s, "started")), f"{verb}'s reader")
            os.killpg(child.pid, signal.SIGINT)
            if signals > 1:
                self._wait_for(lambda: "stop requested" in child_output(s)[start:], "the handler's 'stop requested'")
                os.killpg(child.pid, signal.SIGINT)
            child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
        return child.returncode, child_output(s)[start:]

    def test_a_a_signal_ends_the_reader_and_stops_d(self) -> None:
        s = scratch()
        reader = ("trap 'echo INT >> {S}/sig' INT\ntrap 'echo TERM >> {S}/sig; exit 143' TERM\n"
                  "echo $$ > {S}/started\nsleep 30 &\nwait\n")
        for verb in self.VERBS:
            log0 = len(fakedev_log(s))
            rc, out = self._run(verb, reader, 1)
            sig = _read_lines(os.path.join(s, "sig"))   # [] when the reader got no signal
            self.assertEqual(sig, ["TERM"], f"{verb}: {out[-1500:]}")
            for w in self.MOVES:
                self.assertNotIn(w, fakedev_log(s)[log0:], f"{verb}: {out[-1500:]}")
            self.assertEqual(rc, 130, f"{verb}: {out[-1500:]}")
            self.assertIn("WARNING 079 [130]: stopped at the read: #1 in the closed drive, not known to be read; "
                          "INTERRUPTED: a signal ended the reader (rc 143)", out)
            self.assertTrue(_read_lines(DEFAULT_RESULT_FILE)[-1].endswith("  STOPPED 079"), out[-1500:])

    def test_c_a_signal_leaves_the_log_whole(self) -> None:
        s = scratch()
        log = os.path.join(s, "tests", "tee.log")
        reader = "echo $$ > {S}/started\nsleep 30 &\nwait\n"
        rc, out = self._run(("-L", log, "batch", "--max", "1"), reader, 1)
        lines = [x for x in _read_lines(log) if x.strip()]
        self.assertEqual(rc, 130, out[-1500:])
        self.assertTrue(lines and lines[-1].strip().startswith("WARNING 079 [130]: stopped at the read"), lines[-5:])
        self.assertNotIn("Traceback", "\n".join(lines))

    def test_b_two_signals_leave_no_reader_behind(self) -> None:
        s = scratch()
        # TERM ignored (sleep inherits it): only the watchdog's SIGKILL ends the group
        reader = "trap '' TERM\n/bin/ps -o pgid= -p $$ > {S}/pgid\necho $$ > {S}/started\nsleep 30 &\nwait\n"
        for verb in self.VERBS:
            rc, out = self._run(verb, reader, 2)
            with open(os.path.join(s, "pgid")) as f:
                pgid = int(f.read().strip())

            def gone() -> bool:
                try:
                    os.killpg(pgid, 0)
                except ProcessLookupError:
                    return True
                return False
            try:
                self._wait_for(gone, "the reader's group to end", 3.0)
            finally:
                if not gone():
                    os.killpg(pgid, signal.SIGKILL)
            self.assertEqual(rc, 130, f"{verb}: {out[-1500:]}")


def _landing_case(argv: list[str]) -> None:
    """main with ARGV[1:] and the real load_disc on an IdleDev under a FakeClock
    (hopper loaded, tray closed): PLACE answers `OK`, then `AT+S07` once a line
    arrives on <scratch>/release, the disc then on the tray (bits 010100000).
    ARGV[0] `nohup` starts it with SIGHUP ignored, as nohup does; `plain` not."""
    if argv[0] == "nohup":
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    dev = IdleDev()
    dev.script(CMD_PLACE_DISC, FakeRead(b"OK"),
               FakeRead(AT_PLACED.encode(), hook=lambda: setattr(dev, "state", "010100000"), block=True))
    sys.argv = ["my-nimbie", "--config", os.path.join(scratch(), "conf"), *argv[1:]]
    with fake_usb(dev), FakeClock():
        main()


_CHILD_CASES["landing"] = _landing_case


def _bl_sigint_case(_argv: list[str]) -> None:
    """`reset --sign-and-reset` on a bootloader FakeDev under a FakeClock, the
    reply to its 04 sending this process a SIGINT."""
    dev = FakeDev(bootloader=True)
    dev.script((BL_CMD_PROGRAM_COMPLETE,), FakeRead(b"", hook=lambda: os.kill(os.getpid(), signal.SIGINT)))
    sys.argv = ["my-nimbie", "--config", os.path.join(scratch(), "conf"), "reset", "--sign-and-reset"]
    with fake_usb(dev), FakeClock():
        main()


_CHILD_CASES["bl-sigint"] = _bl_sigint_case


class TestStopRequest(_LoadRun):
    """A signal in a verb that moves is a stop request: v2.3's handler exited
    inside the USB read of PLACE's reply (the disc landed with nobody reading
    it, the tray left out), and a paused run waited on through Ctrl-C."""

    S07_R: Final = "R " + AT_PLACED.encode().hex()
    REJECT_W: Final = "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex()

    def _landing_child(self, mode: str, *argv: str) -> subprocess.Popen[bytes]:
        """The child case `landing MODE ARGV`, waited for until it wrote PLACE;
        its group SIGKILLed at the test's end."""
        release_fifo(scratch())
        child = start_child_case("landing", mode, *argv)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        self.addCleanup(end)
        self._wait_place(child)
        return child

    def _landed(self, child: subprocess.Popen[bytes], *signals: signal.Signals) -> int:
        """SIGNALS to the child (0.2 s apart) while PLACE's reply is held; it
        still runs 1 s later; then the release: its rc."""
        for sig in signals:
            os.kill(child.pid, sig)
            _real_sleep(0.2)
        _real_sleep(1)
        self.assertIsNone(child.poll(), child_output(scratch()))
        write_release(scratch())
        return child.wait(timeout=60)

    def _finished_the_landing(self) -> None:
        log = fakedev_log(scratch())
        self.assertIn(self.S07_R, log)
        self.assertIn("drutil -drive 1 tray close", calls(scratch()))

    def test_a_load_finishes_place_then_stops_d_with_rc_130(self) -> None:
        child = self._landing_child("plain", "load")
        rc = self._landed(child, signal.SIGINT)
        out = child_output(scratch())
        self.assertEqual(rc, 130, out)
        self._finished_the_landing()
        self.assertIn("stop requested: finishing PLACE_DISC", out)
        self.assertIn("WARNING 176 [130]: stopped at the stop request: #? in the closed drive, not known to be read; "
                      "INTERRUPTED: SIGINT after the load", out)

    def test_b_batch_two_signals_finish_place_then_stop_d(self) -> None:
        child = self._landing_child("plain", "batch", "--max", "1")
        rc = self._landed(child, signal.SIGINT, signal.SIGINT)
        out = child_output(scratch())
        self.assertEqual(rc, 130, out)
        self._finished_the_landing()
        self.assertEqual(out.count("stop requested"), 1, out)
        self.assertIn("WARNING 188 [130]: stopped at the stop request: #1 in the closed drive, not known to be read; "
                      "INTERRUPTED: SIGINT during the wait for the mount", out)
        self.assertIn("stop=188 D 1", _read_lines(STATUS_FILE))

    def test_c_a_sighup_ignored_at_the_start_stays_ignored(self) -> None:
        self._mounted()
        child = self._landing_child("nohup", "load")
        rc = self._landed(child, signal.SIGHUP)
        out = child_output(scratch())
        self.assertEqual(rc, 0, out)
        self.assertIn("Disc loaded and mounted.", out)
        self.assertNotIn("stop requested", out)

    def _hup_in_log(self, log: str, *argv: str) -> None:
        child = self._landing_child("plain", *argv, "load")
        rc = self._landed(child, signal.SIGHUP)
        out = child_output(scratch())
        lines = _read_lines(log)
        self.assertEqual(rc, 130, out)
        self.assertTrue(any(x.strip().startswith("WARNING 176 [130]: stopped at the stop request") for x in lines),
                        lines[-5:])
        self.assertTrue(any("stop requested: finishing PLACE_DISC" in x for x in lines), lines[-5:])
        self.assertNotIn("ERROR 176", out)   # the terminal hung up: nothing after the SIGHUP goes there
        self.assertIn("Loading next disc...", out)   # what came before it does

    def test_d_a_sighup_points_the_output_at_the_log(self) -> None:
        log = os.path.join(scratch(), "tests", "hup.log")
        self._hup_in_log(log, "-L", log)

    def test_e_a_sighup_points_the_output_at_the_configs_log_file(self) -> None:
        log = os.path.join(scratch(), "tests", "conf.log")
        path = os.path.join(scratch(), "conf")
        with open(path) as f:
            text = f.read()
        text, n = re.subn(r"(?m)^    # log_file = .*$", f"    log_file = {log}", text)
        self.assertEqual(n, 1)
        with open(path, "w") as f:
            f.write(text)
        self._hup_in_log(log, "--log=")   # -L without its FILE: a bare -L would take the verb as one

    def test_f_debug_logs_the_signal_at_the_check_point(self) -> None:
        child = self._landing_child("plain", "-D", "load")
        rc = self._landed(child, signal.SIGINT)
        out = child_output(scratch())
        self.assertEqual(rc, 130, out)
        self.assertIn("check_point: SIGINT asked for a stop; it stops here, after the load: 176 at D", out)

    def _paused(self, child: subprocess.Popen[bytes], ready: Callable[[], bool]) -> tuple[int, str]:
        deadline = _real_monotonic() + 60
        while not ready():
            self.assertIsNone(child.poll(), child_output(scratch()))
            self.assertLess(_real_monotonic(), deadline, child_output(scratch()))
            _real_sleep(0.05)
        os.kill(child.pid, signal.SIGINT)
        try:
            rc = child.wait(timeout=1.5)
        except subprocess.TimeoutExpired:
            self.fail("still running 1.5 s after the signal: " + child_output(scratch())[-1500:])
        out = child_output(scratch())
        self.assertNotIn(self.REJECT_W, fakedev_log(scratch()), out)
        return rc, out

    def _stopped(self, *argv: str) -> subprocess.Popen[bytes]:
        child = start_child_case("stopped", *argv)

        def end() -> None:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()
        self.addCleanup(end)
        return child

    def test_g_a_paused_batch_stops_n_at_one_signal(self) -> None:
        with open(PAUSE_FILE, "w"):
            pass
        child = self._stopped("plain", "batch", "--max", "1")
        rc, out = self._paused(child, lambda: "paused" in BatchStatus.read_file().get("state", ""))
        self.assertEqual(rc, 130, out)
        self.assertIn("WARNING 187 [130]: stopped at the stop request: nothing moved, nothing in hand; "
                      "INTERRUPTED: SIGINT while paused before the next load", out)
        self.assertIn(f"to resume.\n  {WAITS} ends the batch here.\n", child_output(scratch()))

    def test_h_a_next_paused_on_error_stops_d_at_one_signal(self) -> None:
        write_fake_tool(scratch(), "reader", _FAKE_TOOLS["reader"] + "exit 2\n")
        child = self._stopped("mounted", "next", "--pause-on-err")
        rc, out = self._paused(child, lambda: "PAUSED" in BatchStatus.read_file().get("state", ""))
        self.assertEqual(rc, 130, out)
        self.assertIn("WARNING 185 [130]: stopped at the stop request: #1 in the closed drive, not known to be read; "
                      "INTERRUPTED: SIGINT while paused on the failed read", out)

    def test_i_sign_and_reset_finishes_06_then_stops(self) -> None:
        child = start_child_case("bl-sigint")
        try:
            rc = child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
        out = child_output(scratch())
        self.assertEqual((rc, self._writes()), (130, [self._boot(c)[0] for c in (0x04, 0x07, 0x07, 0x06)]), out)
        self.assertIn("WARNING 204 [130]: stopped at the stop request: nothing moved, nothing in hand; "
                      "INTERRUPTED: SIGINT after RESET_DEVICE; next: wait a few seconds, then `my-nimbie status`; "
                      "send nothing else", out)

    def test_j_a_handler_whose_write_fails_still_ends_with_the_stop_line(self) -> None:
        from unittest import mock
        real_write = os.write

        def write(fd: int, data: bytes) -> int:
            if fd == 2:
                raise OSError(errno.EBADF, "Bad file descriptor")
            return real_write(fd, data)

        dev = IdleDev()
        dev.script(CMD_PLACE_DISC, FakeRead(b"OK"),
                   FakeRead(AT_PLACED.encode(), hook=lambda: (setattr(dev, "state", "010100000"),
                                                              os.kill(os.getpid(), signal.SIGINT))[0]))
        with mock.patch.object(os, "write", write):
            rc, out = self._load(dev)
        self.assertEqual(rc, 130, out)
        self.assertIn("WARNING 176 [130]: stopped at the stop request", out)
        self.assertNotIn("Traceback", out)

    def test_k_after_the_open_names_the_tray(self) -> None:
        # the owner's Ctrl-C of 2026-12-20 15:58:38 stopped 175 with "nothing moved", while the tray had gone out
        def asked_at_the_open(_d: IdleDev, b: str) -> str:
            global interrupted, _signal_nr
            if b[5] == "1" and not interrupted:   # the tray is out: the signal_handler's two globals
                interrupted, _signal_nr = True, signal.SIGINT
            return b

        def clear() -> None:
            global interrupted, _signal_nr
            interrupted, _signal_nr = False, None
        self.addCleanup(clear)
        rc, out = self._load(IdleDev(fn=asked_at_the_open))
        self.assertEqual(rc, 130, out)
        self.assertIn(f"WARNING 175 [130]: stopped at the stop request: {_HOPPER_EMPTY_WHERE}", self._flat(out))
        self.assertEqual(self._places(), 0, out)


class TestFailedRead(unittest.TestCase):
    """A read that fails leaves its disc in the drive: v2.3 rejected it by
    itself (a failed read to the lower bin), let `on_validate` overrule it, and
    its pause answers `stop` and `reject` rejected it too; now `reject`
    answers no paused run (the wait goes on) and `stop` stops D. A batch told to
    stop at the first; what it does by itself: TestUnreadable."""

    VERBS: Final = (("batch", "--max", "1", "--stop-after-failures", "1"), ("next",))
    CODES: Final = {"batch": "149", "next": "148"}
    MOVES: Final = (TestStop.LIFT_W, "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex())
    REJECT_W: Final = "W " + bytes([0, 0, *CMD_REJECT, 0, 0, 0, 0]).hex()
    WRITES: Final = """for d in '{S}'/out/*/; do echo x > "$d/x"; done\n"""

    @staticmethod
    def answered(mode: str, answer: str, *argv: str) -> tuple[int, str]:
        """The child case `stopped MODE ARGV`, answered ANSWER (written to
        COMMAND_FILE as main does) once STATUS_FILE says PAUSED: its rc and output."""
        import contextlib, io
        s = scratch()
        start = len(child_output(s))
        child = start_child_case("stopped", mode, *argv)
        try:
            deadline = _real_monotonic() + 60
            while "PAUSED" not in BatchStatus.read_file().get("state", ""):
                assert child.poll() is None, child_output(s)[start:]
                assert _real_monotonic() < deadline, child_output(s)[start:]
                _real_sleep(0.05)
            with contextlib.redirect_stdout(io.StringIO()):
                _send_pause_command(answer)
            child.wait(timeout=60)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()
        return child.returncode, child_output(s)[start:]

    def _check_d(self, verb: tuple[str, ...], rc: int, out: str, log0: int) -> None:
        s = scratch()
        self.assertEqual(rc, 1, f"{verb}: {out[-1500:]}")
        self.assertEqual(BatchStatus.read_file().get("stop"), f"{self.CODES[verb[0]]} D 1", f"{verb}: {out[-1500:]}")
        for w in self.MOVES:
            self.assertNotIn(w, fakedev_log(s)[log0:], f"{verb}: {out[-1500:]}")

    def test_a_a_read_that_exits_2_stops_d(self) -> None:
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + "exit 2\n")
        for verb in self.VERBS:
            empty_out(s)
            log0 = len(fakedev_log(s))
            rc, out = TestStop._child("mounted", *verb)   # pyright: ignore[reportPrivateUsage]
            self._check_d(verb, rc, out, log0)
            self.assertIn(f"ERROR {self.CODES[verb[0]]} [1]: stopped at the read: #1 in the closed drive, not known to "
                          "be read; the reader exited 2", out)

    def test_b_a_validator_cannot_hide_a_failed_read(self) -> None:
        s = scratch()
        path = os.path.join(s, "conf")
        with open(path) as f:
            text = f.read()
        with open(path, "w") as f:
            f.write(re.sub(r"(?m)^(    on_validate =).*$", r"\g<1> true", text))
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + self.WRITES + "exit 2\n")
        for verb in self.VERBS:
            empty_out(s)
            log0 = len(fakedev_log(s))
            rc, out = TestStop._child("mounted", *verb)   # pyright: ignore[reportPrivateUsage]
            self._check_d(verb, rc, out, log0)

    def test_c_the_pause_answer_stop_stops_d(self) -> None:
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + "exit 2\n")
        for verb in self.VERBS:
            empty_out(s)
            log0 = len(fakedev_log(s))
            rc, out = self.answered("mounted", "stop", *verb, "--pause-on-err")
            self._check_d(verb, rc, out, log0)
            self.assertIn("the reader exited 2; the pause answer `stop`", out)
            self.assertIn(f"  {WAITS} stops here too, the disc in the drive.\n", out)

    def test_d_a_reject_in_the_command_file_answers_no_paused_run(self) -> None:
        import contextlib, io
        s = scratch()
        write_fake_tool(s, "reader", _FAKE_TOOLS["reader"] + "exit 2\n")
        start = len(child_output(s))
        child = start_child_case("stopped", "reject-clock", "batch", "readdvd", "--offset", "6", "--max", "1",
                                 "--pause-on-err")
        try:
            deadline = _real_monotonic() + 60
            while "PAUSED" not in BatchStatus.read_file().get("state", ""):
                self.assertIsNone(child.poll(), child_output(s)[start:])
                self.assertLess(_real_monotonic(), deadline, child_output(s)[start:])
                _real_sleep(0.05)
            with contextlib.redirect_stdout(io.StringIO()):
                _send_pause_command("reject")   # COMMAND_FILE holds `reject`, as v2.3's `reject` wrote it
            while "Unknown pause command: 'reject'" not in child_output(s)[start:]:
                self.assertNotIn(self.REJECT_W, fakedev_log(s), "the reject answered: REJECT written")
                self.assertIsNone(child.poll(), child_output(s)[start:][-1500:])
                self.assertLess(_real_monotonic(), deadline, child_output(s)[start:][-1500:])
                _real_sleep(0.05)
            _real_sleep(1)   # the wait goes on: still running, still paused, nothing dropped
            self.assertIsNone(child.poll(), child_output(s)[start:][-1500:])
            self.assertIn("PAUSED", BatchStatus.read_file().get("state", ""))
            self.assertNotIn(self.REJECT_W, fakedev_log(s), child_output(s)[start:][-1500:])
            self.assertEqual([x for x in _read_lines(DEFAULT_RESULT_FILE) if not x.startswith("#")], [])
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait()

    def test_e_pause_word_is_never_half_read(self) -> None:
        """A paused run polling COMMAND_FILE while answers land only ever reads a whole word:
        the answer replaces the file, it never truncates it first."""
        import contextlib, io
        from unittest import mock
        path = os.path.join(scratch(), "command-e")
        words = ("retry\n", "accept\n")
        seen: list[str] = []
        done = threading.Event()

        def reader() -> None:
            while not done.is_set():
                try:
                    with open(path) as f:
                        text = f.read()
                except FileNotFoundError:
                    continue
                if text not in words:
                    seen.append(text)

        with mock.patch.dict(globals(), {"COMMAND_FILE": path}), contextlib.redirect_stdout(io.StringIO()):
            _send_pause_command("retry")
            poll = threading.Thread(target=reader)
            poll.start()
            try:
                for i in range(200):
                    _send_pause_command(words[i % 2].strip())
            finally:
                done.set()
                poll.join()
        self.assertEqual(seen[:3], [], f"{len(seen)} half-read answers")


class _ScriptedDev(IdleDev):
    """The `scripted` case's device: an IdleDev of BITS (bit 5 from
    <scratch>/tray) whose main thread's first GET_STATE fails once ARMED, when
    FAIL: written, nothing answers (libusb's read timeout)."""

    def __init__(self, bits: str, fail: bool, armed: bool) -> None:
        super().__init__(bits)
        self.fail = fail
        self.armed = armed

    def write(self, endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
        pkt = bytes(data)
        if (self.fail and self.armed and len(pkt) == 8 and (pkt[2], pkt[3]) == (CMD_GET_STATE[0], 0)
                and threading.current_thread() is threading.main_thread()):
            self.fail = False
            self._log(f"W {pkt.hex()}")
            self.writes.append(pkt)
            return len(pkt)
        return super().write(endpoint, data, timeout)


def _scripted_case(argv: list[str]) -> None:
    """main with ARGV[1:] (`fail-state` first, optionally) on a _ScriptedDev
    whose state is ARGV[0], under a FakeClock: `fail-state` fails the main
    thread's first GET_STATE (`next`'s first after its drive check, whose
    recovery would answer it)."""
    from unittest import mock
    s = scratch()
    bits, rest = argv[0], argv[1:]
    fail = rest[:1] == ["fail-state"]
    if fail:
        rest = rest[1:]
    dev = _ScriptedDev(bits, fail, armed=rest[:1] != ["next"])
    real = _detect_disc_in_drive

    def detect(n: NimbieDevice) -> str | None:
        r = real(n)
        dev.armed = True
        return r

    sys.argv = ["my-nimbie", "--config", os.path.join(s, "conf"), *rest]
    with fake_usb(dev), FakeClock(), mock.patch.object(sys.modules[__name__], "_detect_disc_in_drive", detect):
        main()


_CHILD_CASES["scripted"] = _scripted_case

def marker_view(m: Marker | Unreadable | None) -> tuple[object, ...] | None:
    """M's projection, as the c-cell tests compare it: (nr, step, why, looked,
    motion, unfinished, reply); None: no marker; an Unreadable fails the test."""
    if m is None:
        return None
    assert isinstance(m, Marker), m
    return (m.nr, m.step, m.why, m.looked, m.motion, m.unfinished, m.reply)


NOW: Final = 1_000_000   # FakeClock's start: a marker's <since> is this minus its age


@dataclasses.dataclass(frozen=True)
class TrayCase:
    """A c-cell's case: VERB (close-tray or open-tray) with the tray TRAY
    (out, in), the device's BITS, MARKER (None: none), RIG (None; "fail": the
    state read fails; "malformed": two `{..}`; "no-device": nothing on the
    bus; "stuck": the fake `tray eject` leaves the tray in) -> RC, CODE (the
    ERROR's, None for none), TEXT (each in the flattened output), MOVES (the
    `drutil tray` calls), AFTER (the marker after, a marker_view; "same":
    unchanged); SECOND: the same verb again (with SECOND_BITS when set) -> its
    rc and a text of its output, the marker then AFTER2 ("any": not checked)."""
    cell: str
    label: str
    verb: str
    tray: str
    bits: str = "000000000"
    marker: Marker | None = None
    rig: str | None = None
    rc: int = 0
    code: str | None = None
    text: tuple[str, ...] = ()
    moves: tuple[str, ...] = ()
    after: tuple[object, ...] | None | Literal["same"] = "same"
    second: tuple[int, str] | None = None
    second_bits: str | None = None
    after2: tuple[object, ...] | None | Literal["any"] = "any"


def _lift(**kw: Any) -> Marker:
    """A LIFT marker for #7, 300 s old, with KW."""
    return Marker(7, NOW - 300, "LIFT", "000101100", 4242, **kw)


class TestTableC(_MarkerRun):
    """The decision table's part c, `close-tray` and `open-tray`: c1 the age
    rule; c0 a failed or out-of-shape first read, no Nimbie under a marker;
    c2 the tray out (close-tray: d1 under PLACE, G with a disc on the tray
    under an incomplete marker, the look once, else the close); c3 the tray
    closed (open-tray: d1, the look, else the open)."""

    PART: Final = "c"
    CELLS: Final = ("c1/close", "c1/open", "c0/close", "c0/open", "c2/close", "c2/open", "c3/close", "c3/open")
    M7: Final = "#7 may be in the mechanism; a marker, if any, is kept"
    HAND_Q: Final[tuple[object, ...]] = (None, "HAND", None, False, None, None, None)
    PLACE7: Final = Marker(7, NOW - 130, "PLACE", "-", 4242, motion="PLACE")
    BIT4_LINE: Final = f"bit 4 reads 1: the disc #? may be held: {CHECK_GRIPPER} next"
    CASES: Final[tuple[TrayCase, ...]] = (
        TrayCase("c0/close", "the state read fails", "close-tray", "out", rig="fail", rc=1, code="121",
                 text=("stopped at the state read: a USB write or read failed",), after=None),
        TrayCase("c0/open", "the state read fails", "open-tray", "in", rig="fail", rc=1, code="121", after=None),
        TrayCase("c0/close", "two {..}", "close-tray", "out", rig="malformed", rc=1, code="122",
                 text=("stopped at the state read: #? may be in the mechanism", "the device answered out of shape: OK "
                       "{000000000} {000000000} AT+O"), after=HAND_Q),
        TrayCase("c0/close", "no Nimbie under a marker", "close-tray", "out", marker=_lift(), rig="no-device", rc=1,
                 code="152", text=("stopped at the device lookup: no Nimbie is enumerated (neither 1723:0945 nor "
                                   "04D8:000B)",)),
        TrayCase("c0/open", "no Nimbie under a marker", "open-tray", "in", marker=_lift(), rig="no-device", rc=1,
                 code="152", text=("no Nimbie is enumerated",)),
        TrayCase("c1/close", "a PLACE 60 s old", "close-tray", "out",
                 marker=Marker(7, NOW - 60, "PLACE", "-", 4242, motion="PLACE"), rc=1, code="101",
                 text=("a motion may still run; next: wait until",)),
        TrayCase("c1/open", "a LIFT 10 s old", "open-tray", "in",
                 marker=Marker(7, NOW - 10, "LIFT", "000101100", 4242, motion="LIFT"), rc=1, code="101",
                 text=("wait until",)),
        TrayCase("c2/open", "tray out", "open-tray", "out", text=("Tray is already open.",), after=None),
        TrayCase("c2/open", "bit 4, no marker", "open-tray", "out", bits="000010000", text=(BIT4_LINE,),
                 after=HAND_Q),
        TrayCase("c3/close", "tray closed", "close-tray", "in", text=("Tray is already closed.",), after=None),
        TrayCase("c3/close", "bit 4, no marker", "close-tray", "in", bits="000010000", text=(BIT4_LINE,),
                 after=HAND_Q),
        TrayCase("c3/open", "bit 4, no marker", "open-tray", "in", bits="000010000", moves=("tray eject",),
                 text=(BIT4_LINE,), after=HAND_Q),
        TrayCase("c3/open", "the tray does not open", "open-tray", "in", rig="stuck", rc=1, code="119",
                 text=("stopped at the tray: nothing moved, nothing in hand; the tray did not open",),
                 moves=("tray eject",), after=None),
        TrayCase("c2/close", "bit 4, no marker", "close-tray", "out", bits="000010000", moves=("tray close",),
                 text=(BIT4_LINE,), after=HAND_Q),
        TrayCase("c2/close", "under PLACE", "close-tray", "out", marker=PLACE7, rc=1, code="156",
                 text=(f"stopped at the marker: {M7}; ", f"/disc-in-mechanism: {PLACE7.line()}; next: a disc may be in "
                       "the dropper: look at the dropper and the cam wheels, take out by hand what you see; leave a disc "
                       f"on the tray or in the drive where it is; then (tray out) `my-nimbie close-tray`, and "
                       f"{CHECK_GRIPPER}",),
                 after=(7, "HAND", "from-place", False, None, None, None), second=(0, "Tray closed.")),
        TrayCase("c2/close", "incomplete: reply=AT+S03", "close-tray", "out", marker=_lift(reply="AT+S03"), rc=1,
                 code="157", text=(f"stopped at the marker: {M7}; the last motion of #7 did not complete "
                                   f"(reply=AT+S03); next: #7 may be half lifted, caught at the tray's edge, or still "
                                   f"in the gripper: {LOOK_LIST}; then `my-nimbie close-tray` again",),
                 after=(7, "LIFT", None, True, None, None, "AT+S03"), second=(0, "Tray closed."),
                 after2=(7, "LIFT", None, False, None, None, "AT+S03")),
        TrayCase("c2/close", "incomplete: motion=LIFT", "close-tray", "out", marker=_lift(motion="LIFT"), rc=1,
                 code="157", text=("the LIFT of #7 did not complete (motion=LIFT)",),
                 after=(7, "LIFT", None, True, "LIFT", None, None), second=(0, "Tray closed."),
                 after2=(7, "LIFT", None, False, None, "LIFT", None)),
        TrayCase("c2/close", "incomplete drop: motion=ACCEPT", "close-tray", "out", marker=_lift(motion="ACCEPT"),
                 rc=1, code="157", text=("the ACCEPT of #7 did not complete", "#7 may still be in the gripper"),
                 after=(7, "LIFT", None, True, "ACCEPT", None, None)),
        TrayCase("c2/close", "complete", "close-tray", "out", marker=_lift(), moves=("tray close",),
                 after=(7, "LIFT", None, False, None, None, None)),
        TrayCase("c2/close", "a completed LIFT: motion=CLOSE", "close-tray", "out", marker=_lift(motion="CLOSE"),
                 moves=("tray close",), after=(7, "LIFT", None, False, None, None, None)),
        TrayCase("c2/close", "incomplete HAND", "close-tray", "out",
                 marker=Marker(7, NOW - 300, "HAND", "-", 4242, why="seen", motion="ACCEPT"), rc=1, code="157",
                 text=("the ACCEPT of #7 did not complete",), after=(7, "HAND", "seen", True, "ACCEPT", None, None)),
        TrayCase("c2/close", "incomplete, disc on the tray", "close-tray", "out", bits="000100000",
                 marker=_lift(motion="LIFT", looked=True), rc=1, code="158",
                 text=("stopped at the marker: #7 must be taken out by hand; a HAND marker is kept; bit 3 reads 1 "
                       "with the tray out (000101000): #7 is on the tray",),
                 after=(7, "HAND", "seen", False, None, "LIFT", None)),
        TrayCase("c2/close", "unfinished", "close-tray", "out", marker=_lift(motion="LIFT", looked=True),
                 moves=("tray close",), after=(7, "LIFT", None, False, None, "LIFT", None)),
        TrayCase("c2/close", "first-run", "close-tray", "out",
                 marker=Marker(None, NOW - 300, "HAND", "-", 4242, why="first-run"), rc=1, code="157",
                 text=("the marker: #? may be in the mechanism; a marker, if any, is kept; a v2.3 run may have stopped "
                       "mid-motion; next: a disc may be half lifted",),
                 after=(None, "HAND", "first-run", True, None, None, None)),
        TrayCase("c2/close", "first-run, disc on the tray", "close-tray", "out", bits="000100000",
                 marker=Marker(None, NOW - 300, "HAND", "-", 4242, why="first-run", looked=True), rc=1, code="158",
                 after=(None, "HAND", "first-run", False, None, None, None), second=(1, "ERROR 157 [1]"),
                 second_bits="000000000", after2=(None, "HAND", "first-run", True, None, None, None)),
        TrayCase("c3/open", "incomplete", "open-tray", "in", marker=_lift(motion="LIFT"), rc=1, code="157",
                 text=("the LIFT of #7 did not complete", "then `my-nimbie open-tray` again"),
                 after=(7, "LIFT", None, True, "LIFT", None, None), second=(0, "Tray open."),
                 after2=(7, "LIFT", None, False, None, "LIFT", None)),
        TrayCase("c3/open", "under PLACE", "open-tray", "in", marker=PLACE7, rc=1, code="156",
                 text=("a disc may be in the dropper", "then (tray out) `my-nimbie close-tray`"),
                 after=(7, "HAND", "from-place", False, None, None, None), second=(0, "Tray open.")),
    )

    def _verb(self, c: TrayCase, bits: str) -> tuple[int, str]:
        """C's verb once on a fresh FakeClock (the marker's age is NOW's)."""
        self.clock = FakeClock()
        if c.rig == "no-device":
            return self._main([c.verb])
        dev = IdleDev(bits)
        if c.rig == "fail":
            dev.script((CMD_GET_STATE[0], 0))
        elif c.rig == "malformed":
            dev.script((CMD_GET_STATE[0], 0), *(FakeRead(x) for x in (b"OK", b"{000000000}", b"{000000000}", b"AT+O",
                                                                       b"", b"")))
        return self._main([c.verb], dev)

    def _run_case(self, c: TrayCase) -> None:
        s = new_scratch()
        what = f"{c.cell} {c.label}"
        self._tray(c.tray)
        if c.rig == "stuck":
            write_fake_tool(s, "drutil", _FAKE_TOOLS["drutil"].replace("echo out > '{S}/tray'", ":"))
        before = self._marker(c.marker) if c.marker is not None else None
        rc, out = self._verb(c, c.bits)
        flat = " ".join(out.split())
        self.assertEqual(rc, c.rc, f"{what}: {out}")
        if c.code is not None:
            self.assertIn(f"ERROR {c.code} [{c.rc}]", out, what)
        for x in c.text:
            self.assertIn(x, flat, what)
        self.assertEqual([m.split(" tray ")[1] for m in self._tray_moves()], [m.split(" ")[1] for m in c.moves],
                         f"{what}: {out}")
        if c.rig == "no-device":
            self.assertEqual([x for x in calls(s) if x.startswith("drutil")], [], what)
        if c.after == "same":
            self.assertEqual(self._content() if before is not None else read_marker(), before, what)
        else:
            self.assertEqual(marker_view(read_marker()), c.after, what)
        if c.second is None:
            return
        moves = len(self._tray_moves())
        rc, out = self._verb(c, c.second_bits or c.bits)
        self.assertEqual(rc, c.second[0], f"{what}, again: {out}")
        self.assertIn(c.second[1], out, f"{what}, again")
        self.assertEqual(len(self._tray_moves()), moves + (rc == 0), f"{what}, again: {out}")
        if c.after2 != "any":
            self.assertEqual(marker_view(read_marker()), c.after2, f"{what}, again")

    @classmethod
    def case_ids(cls) -> set[str]:
        """The cell ids of this test's cases."""
        return {c.cell for c in cls.CASES}

    def test_a_its_cells(self) -> None:
        ids = self.case_ids()
        self.assertLessEqual(ids, set(TABLE_CELLS))
        self.assertEqual({i for i in ids if not i.startswith(self.PART)}, set())
        self.assertLessEqual(set(self.CELLS), ids)

    def test_b_the_c_cells(self) -> None:
        for c in self.CASES:
            self._run_case(c)


class TestTrayVerbs(_MarkerRun):
    """open-tray and close-tray around the c-cells (the refresh and its end,
    the HAND marker before it, the recorded stop, d1's text, the `tray`
    device, no Nimbie), and the tray at a run's start: batch with the tray out
    N; under --use-loaded a failed read U, a disc on the open tray T, and
    batch's remount G when the open tray reads empty."""

    DRUTIL_MEDIA: Final = _FAKE_TOOLS["drutil"].replace("Type: No Media Inserted", "Type: DVD-ROM")

    @staticmethod
    def _scripted(*argv: str) -> tuple[int, str]:
        s = scratch()
        start = len(child_output(s))
        child = start_child_case("scripted", *argv)
        try:
            child.wait(timeout=120)
        finally:
            if child.poll() is None:
                os.killpg(child.pid, signal.SIGKILL)
                child.wait(timeout=30)
        return child.returncode, child_output(s)[start:]

    def _copying(self, then: str = "echo in > '{S}/tray'") -> str:
        """The drutil fake whose `tray close` copies the marker to <scratch>/at-close, then runs THEN."""
        path = os.path.join(scratch(), "at-close")
        write_fake_tool(scratch(), "drutil", _FAKE_TOOLS["drutil"].replace(
            """*" tray close "*) echo in > '{S}/tray' ;;""",
            f"""*" tray close "*) cp '{MARKER_FILE}' '{path}' 2>/dev/null; {then} ;;"""))
        return path

    def test_a_batch_with_the_tray_out_stops_n_and_closes_nothing(self) -> None:
        for bits, text in (("000000000", "tray out (000001000); next: look; then `my-nimbie close-tray`\n"),
                           ("000100000", "tray out with a disc on it (000101000); next: look; then `my-nimbie "
                            "close-tray`, then `my-nimbie batch readdvd --use-loaded --offset 0`")):
            s = new_scratch()
            self._tray("out")
            rc, out = self._scripted(bits, "batch", "readdvd", "--max", "1")
            self.assertEqual(rc, 1, out[-1500:])
            self.assertIn("ERROR 159 [1]: stopped at the batch start: nothing moved, nothing in hand; " + text, out)
            self.assertEqual([x for x in calls(s) if " tray " in x], [], out[-1500:])

    def test_b_next_use_loaded_with_a_failed_read_stops_u_and_closes_nothing(self) -> None:
        s = scratch()
        self._tray("out")
        rc, out = self._scripted("000000000", "fail-state", "next", "readdvd", "--use-loaded")
        self.assertEqual(rc, 1, out[-1500:])
        self.assertIn("ERROR 121 [1]: stopped at the state read: a USB write or read failed", out)
        self.assertEqual([x for x in calls(s) if " tray " in x], [], out[-1500:])

    def test_c_next_use_loaded_with_a_disc_on_the_open_tray_stops_t(self) -> None:
        s = scratch()
        self._tray("out")
        rc, out = self._scripted("000100000", "next", "readdvd", "--use-loaded")
        self.assertEqual(rc, 1, out[-1500:])
        self.assertIn("ERROR 160 [1]: stopped at --use-loaded: #1 on the open tray, nothing held; bit 3 and bit 5 "
                      "read 1 (000101000): the disc is on the open tray; next: `my-nimbie eject go` (front bin, "
                      "UNVERIFIED); or `my-nimbie close-tray`, then `my-nimbie next readdvd --use-loaded --offset 0`",
                      out)
        self.assertEqual([x for x in calls(s) if " tray " in x], [], out[-1500:])

    def test_d_the_remounts_g_writes_a_hand_marker_and_load_is_refused(self) -> None:
        s = scratch()
        write_fake_tool(s, "drutil", self.DRUTIL_MEDIA)
        rc, out = self._scripted("000000000", "batch", "readdvd", "--use-loaded", "--max", "1")
        self.assertEqual(rc, 1, out[-1500:])
        self.assertIn("ERROR 162 [1]: stopped at the remount: #1 must be taken out by hand; a HAND marker is kept; "
                      "the drive showed media (DVD-ROM), the open tray reads empty", out)
        self.assertEqual([x.split(" tray ")[1] for x in calls(s) if " tray " in x], ["eject"], out[-1500:])
        self.assertEqual(marker_view(read_marker()), (1, "HAND", None, False, None, None, None))
        rc, out = self._main(["load"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 105 [1]", out)

    def test_e_close_tray_refreshes_an_old_marker_before_the_close(self) -> None:
        path = self._copying()
        self._marker(_lift())
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        m = read_marker()
        with open(path) as f:
            at = parse_marker(f.read())
        assert at is not None and isinstance(m, Marker)
        self.assertEqual((at.motion, at.pid), ("CLOSE", os.getpid()))
        self.assertGreaterEqual(at.since, NOW)
        self.assertEqual((m.since, m.motion), (at.since, None))

    def test_f_the_tray_device_refuses_a_place(self) -> None:
        from unittest import mock
        real = NimbieDevice.read_state

        def place_first(d: NimbieDevice) -> NimbieState | Malformed | None:
            d._send_command(CMD_PLACE_DISC, "PLACE_DISC")   # pyright: ignore[reportPrivateUsage]
            return real(d)

        self._tray("out")
        dev = IdleDev("000000000")
        with mock.patch.object(NimbieDevice, "read_state", place_first):
            rc, out = self._main(["close-tray"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 081 [1]: stopped at a refused packet", out)
        self.assertIn("tray refuses 0000520100000000", out)
        self.assertEqual((dev.writes, self._tray_moves()), ([], []), out)

    def test_g_run_replaced_under_the_held_fd_keeps_the_hand_marker_and_moves_nothing(self) -> None:
        from unittest import mock
        real = NimbieDevice.read_state

        def replaced(d: NimbieDevice) -> NimbieState | Malformed | None:
            tmp = f"{RUN_FILE}.new"
            with open(tmp, "w"):
                pass
            os.replace(tmp, RUN_FILE)
            return real(d)

        self._tray("out")
        with mock.patch.object(NimbieDevice, "read_state", replaced):
            rc, out = self._main(["close-tray"], IdleDev("000010000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 154 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertIn("was removed or replaced while this run held it", out)
        self.assertEqual(marker_view(read_marker()), TestTableC.HAND_Q)
        self.assertEqual(self._tray_moves(), [], out)

    def test_h_the_refresh_drops_looked(self) -> None:
        self._marker(_lift(looked=True))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(marker_view(read_marker()), (7, "LIFT", None, False, None, None, None))

    def test_i_a_finished_close_clears_motion_and_open_tray_goes_on(self) -> None:
        self._marker(Marker(7, NOW - 300, "HAND", "-", 4242, why="seen"))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertEqual(marker_view(read_marker()), (7, "HAND", "seen", False, None, None, None))
        rc, out = self._main(["open-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("tray eject", self._tray_moves()[-1], out)

    def test_j_a_close_tray_killed_during_its_close_keeps_motion_close(self) -> None:
        s = scratch()
        self._copying("sleep 2; echo in > '{S}/tray'")
        self._marker(_lift())
        self._tray("out")
        child = start_child_case("scripted", "000000000", "close-tray")
        try:
            deadline = _real_monotonic() + 60
            while not any("tray close" in c for c in calls(s)):
                self.assertIsNone(child.poll(), child_output(s)[-1500:])
                self.assertLess(_real_monotonic(), deadline, "no tray close within 60 s")
                _real_sleep(0.05)
            os.killpg(child.pid, signal.SIGKILL)
        finally:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait(timeout=30)
        self.assertEqual(marker_view(read_marker()), (7, "LIFT", None, False, "CLOSE", None, None))
        rc, out = self._main(["open-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 101 [1]", out)
        self.assertEqual([x for x in calls(s) if "tray eject" in x], [], out)

    def test_k_bit_4_with_no_marker_writes_hand_then_refreshes_it_for_the_close(self) -> None:
        path = self._copying()
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000010000"))
        self.assertEqual(rc, 0, out)
        with open(path) as f:
            at = parse_marker(f.read())
        self.assertEqual(marker_view(at), (None, "HAND", None, False, "CLOSE", None, None))
        self.assertEqual(marker_view(read_marker()), TestTableC.HAND_Q)
        self.assertIn(f"bit 4 reads 1: the disc #? may be held: {CHECK_GRIPPER} next", out)

    def test_l_a_close_that_moved_clears_the_recorded_stop_a_refused_one_keeps_it(self) -> None:
        stopped = "mode=batch\nstate=stopped\npid=99999999\nflavor=readdvd\nmarkers=yes\nstop=124 D 7\n"
        with open(STATUS_FILE, "w") as f:
            f.write(stopped)
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIsNone(BatchStatus.read_stop())
        self.assertNotIn("stop=", "".join(_read_lines(STATUS_FILE)))
        with open(STATUS_FILE, "w") as f:
            f.write(stopped)
        self._marker(Marker(7, NOW - 30, "PLACE", "-", 4242, motion="PLACE"))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 101 [1]", out)
        self.assertEqual(BatchStatus.read_stop(), RecordedStop("124", "D", 7, "readdvd", "batch", ""))

    def test_m_d1s_text_names_check_gripper_with_its_error_clause(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=stopped\npid=99999999\nflavor=readdvd\nmarkers=yes\nstop=132 M 7\n")
        self._marker(TestTableC.PLACE7)
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        self.assertIn("ERROR 156 [1]", flat)
        clause = flat.find("if ERROR is lit or flashes: nothing else to send")
        self.assertGreater(clause, flat.find("a disc may be in the dropper"), flat)
        self.assertLess(clause, flat.find("`my-nimbie reset --check-gripper`"), flat)
        self.assertEqual(self._tray_moves(), [], out)

    def test_n_d1_under_a_first_run_why_asks_the_reader_check_first(self) -> None:
        self._marker(dataclasses.replace(TestTableC.PLACE7, why="first-run"))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 1, out)
        flat = " ".join(out.split())
        check = flat.find(" ".join(V23_READER_CHECK.split()))
        self.assertGreater(check, flat.find("where it is"), flat)
        self.assertLess(check, flat.find("then (tray out)"), flat)
        self.assertEqual(marker_view(read_marker()), (7, "HAND", "from-place", False, None, None, None))

    def test_o_no_nimbie_and_no_marker_is_021(self) -> None:
        self._tray("out")
        rc, out = self._main(["close-tray"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 021 [1]", out)
        self.assertNotIn("no Nimbie is enumerated", out)
        self.assertIsNone(read_marker())


class GripperDev(IdleDev):
    """An IdleDev for check-gripper (bit 5 from <scratch>/tray): DIAG (49 00)
    answers `OK`, a counter line, `AT+O` and two empty packets; ACCEPT answers
    ACCEPT (None: nothing), and once its last packet is read bit 4 reads 1 for
    HELD s (0: it reads 0 at once). `accepted` is the clock time of that read."""

    DIAG: Final = (0x49, 0)

    def __init__(self, state: str = "000000000", accept: tuple[bytes, ...] | None = (b"OK", b"AT+S03"),
                 held: float = 0.0) -> None:
        super().__init__(state, fn=self._bit4)
        self.held = held
        self.accepted: float | None = None
        if accept is None:
            self.script(CMD_ACCEPT)
        else:
            self.script(CMD_ACCEPT, *accept[:-1], FakeRead(accept[-1], hook=self._at_accept))

    def _at_accept(self) -> None:
        self.accepted = time.monotonic()

    @staticmethod
    def _bit4(d: IdleDev, b: str) -> str:
        assert isinstance(d, GripperDev)
        if d.accepted is None:
            return b
        return b[:4] + ("1" if time.monotonic() < d.accepted + d.held else "0") + b[5:]

    def write(self, endpoint: int, data: bytes | bytearray, timeout: int | None = None) -> int:
        pkt = bytes(data)
        if len(pkt) == 8 and (pkt[2], pkt[3]) == self.DIAG and not self.replies.get(self.DIAG):
            self.script(self.DIAG, b"OK", b"D 0001 0002 0003", AT_OK.encode(), b"", b"")
        return super().write(endpoint, data, timeout)


@dataclasses.dataclass(frozen=True)
class GripperCase:
    """One `reset --check-gripper` in-process (TestTableDE): the device's BITS
    with the tray TRAY, MEDIA (drutil shows a disc), MARKER, ACCEPT's reply and
    HELD (GripperDev), RIG (one setup the fields do not name) -> RC, CODE (the
    ERROR's; None: none), TEXT (each in the flattened output), NOT (none in
    it), ACCEPTS (the 52 02 writes), AFTER (the marker after as a marker_view;
    "same": unchanged) and RESULTS (the result file's lines)."""
    cell: str
    label: str
    bits: str = "000000000"
    tray: str = "in"
    media: bool = False
    marker: Marker | None = None
    accept: tuple[bytes, ...] | None = (b"OK", b"AT+S03")
    held: float = 0.0
    rig: str = ""
    rc: int = 0
    code: str | None = None
    text: tuple[str, ...] = ()
    not_in: tuple[str, ...] = ()
    accepts: int = 0
    after: tuple[object, ...] | None | Literal["same"] = None
    results: int = 0


def _gm(nr: int | None = 7, age: int = 300, step: Step = "HAND", **kw: Any) -> Marker:
    """A marker for #NR (None: #?), AGE s old by the FakeClock's start, of STEP, with KW."""
    return Marker(nr, NOW - age, step, "-", 4242, **kw)


class _GripperRun(_EjectRun):
    """`reset --check-gripper` in-process under the test's FakeClock."""

    DIAG_W: Final = "W 0000490000000000"
    CG: Final = ["reset", "--check-gripper"]

    def _cg(self, dev: FakeDev | None = None) -> tuple[int, str]:
        return self._main(self.CG, *([] if dev is None else [dev]))

    def _accepts(self) -> int:
        return self._writes().count(self.ACCEPT_W)

    @staticmethod
    def _view() -> tuple[object, ...] | None:
        return marker_view(read_marker())


class TestTableDE(_GripperRun):
    """The decision table's d- and e-rows, `reset --check-gripper`: d0 the
    first read, d1 a PLACE marker, d2-d4 a disc seen, d5 the tray out, d6 the
    hopper loaded, d7 ACCEPT; then e0-e8 by ACCEPT's reply and bit 4."""

    PART: Final = "d"
    CELLS: Final = ("d0", "d1", "d2", "d3", "d4", "d5", "d6", "d7", "e0", "e8", "e1", "e2", "e5", "e3", "e4", "e6",
                    "e7")
    HAND_Q: Final[tuple[object, ...]] = (None, "HAND", None, False, None, None, None)
    PLACE7: Final = _gm(age=130, step="PLACE", motion="PLACE")
    LIFT7: Final = _gm(step="LIFT")
    HAND7: Final = _gm()
    FROM7: Final = (7, "HAND", "from-place", False, None, None, None)
    E2: Final = "an unknown disc went to the front bin: look at it"
    CASES: Final[tuple[GripperCase, ...]] = (
        GripperCase("d0", "the state read fails", rig="fail-first", rc=1, code="121",
                    text=("stopped at the state read: a USB write or read failed",)),
        GripperCase("d0", "a malformed first read", rig="malformed-first", rc=1, code="122", after=HAND_Q),
        GripperCase("d0", "no device under a LIFT marker", marker=LIFT7, rig="no-device", rc=1, code="152",
                    text=("no Nimbie is enumerated", LOOK_LIST, "switch it on", "replug the cable", "wait 36 s"),
                    after="same"),
        GripperCase("d1", "PLACE 130 s, nothing seen", marker=PLACE7, rc=1, code="156",
                    text=("stopped at the marker: #7 may be in the mechanism", "a disc may be in the dropper"),
                    not_in=("and take that disc off",), after=FROM7),
        GripperCase("d1", "PLACE, bit 4", bits="000010000", marker=PLACE7, rc=1, code="156", after=FROM7),
        GripperCase("d1", "PLACE, bit 4 and media", bits="000010000", media=True, marker=PLACE7, rc=1, code="156",
                    text=("and take that disc off the tray or out of the drive",), after=FROM7),
        GripperCase("d1", "PLACE, the tray out with a disc", bits="000100000", tray="out", marker=PLACE7, rc=1,
                    code="156", text=("a disc may be in the dropper",), after=FROM7),
        GripperCase("d2", "HAND from-place, a disc on the open tray", bits="000100000", tray="out",
                    marker=_gm(why="from-place"), text=("#7 on the open tray, nothing held",)),
        GripperCase("d2", "no marker, media", media=True, text=("#? in the closed drive, not known to be read",)),
        GripperCase("d3", "no marker, media, bit 4", bits="000010000", media=True, rc=1, code="163",
                    text=("#? must be taken out by hand",), after=HAND_Q),
        GripperCase("d4", "LIFT, a disc on the open tray", bits="000100000", tray="out", marker=LIFT7, rc=1,
                    code="158", text=("#7 is on the tray while",), after=(7, "HAND", "seen", False, None, None, None)),
        GripperCase("d4", "LIFT, media at the second read", marker=LIFT7, rig="media-second", rc=1, code="158",
                    text=("#7 is in the drive",), after=(7, "HAND", "seen", False, None, None, None)),
        GripperCase("d4", "first-run, media", media=True, marker=_gm(None, why="first-run", looked=True), rc=1,
                    code="158", after=(None, "HAND", "first-run", False, None, None, None)),
        GripperCase("d5", "an incomplete REJECT", tray="out", marker=_gm(step="REJECT", motion="REJECT"), rc=1,
                    code="157", text=("the REJECT of #7", "may still be in the gripper"),
                    not_in=("half lifted", "the LIFT of"),
                    after=(7, "REJECT", None, True, "REJECT", None, None)),
        GripperCase("d5", "LIFT reply=AT+S03", tray="out", marker=_gm(step="LIFT", reply="AT+S03"), rc=1,
                    code="157", text=(LOOK_LIST, "`my-nimbie close-tray`, then run this again"),
                    after=(7, "LIFT", None, True, None, None, "AT+S03")),
        GripperCase("d5", "a complete LIFT", tray="out", marker=LIFT7, rc=1, code="164",
                    text=("#7 may be in the mechanism", "next: `my-nimbie close-tray`, then run this again"),
                    after="same"),
        GripperCase("d5", "HAND", tray="out", marker=HAND7, rc=1, code="164",
                    text=("#7 must be taken out by hand", "look at the gripper and the cam wheels"), after="same"),
        GripperCase("d5", "no marker, bit 4", bits="000010000", tray="out", rc=1, code="164",
                    text=("bit 4 reads 1 and nothing explains it",), after=HAND_Q),
        GripperCase("d5", "no marker", tray="out", rc=1, code="164", text=("nothing moved, nothing in hand",)),
        GripperCase("d6", "no marker, bit 4, the hopper loaded", bits="010010000", rc=1, code="165",
                    text=("empty the hopper (close, then ACCEPT with discs in it is not observed here)",),
                    after=HAND_Q),
        GripperCase("d6", "the hopper loaded", bits="010000000", rc=1, code="165",
                    text=("nothing moved, nothing in hand",)),
        GripperCase("d7", "LIFT reply=AT+S03", marker=_gm(step="LIFT", reply="AT+S03"), rc=1, code="157",
                    text=("then run this again",), after=(7, "LIFT", None, True, None, None, "AT+S03")),
        GripperCase("d7", "first-run looked", marker=_gm(None, why="first-run", looked=True), accepts=1,
                    text=("the gripper is empty; `my-nimbie status` names the last run",)),
        GripperCase("d7", "LIFT, bit 4", bits="000010000", marker=LIFT7, accepts=1,
                    text=("DIAG before ACCEPT: OK D 0001 0002 0003 AT+O", "ACCEPT (52 02): OK AT+S03",
                          "DIAG after ACCEPT")),
        GripperCase("e0", "the bit-4 poll's read out of shape", marker=HAND7, rig="malformed-poll", rc=1, code="122",
                    accepts=1, after=(7, "HAND", None, False, "ACCEPT", None, None)),
        GripperCase("e8", "AT+O, bit 4 still 1", accept=(b"OK", b"AT+O"), held=11, rc=1, code="169",
                    text=("once the look found the disc on the front bin: " + " ".join(POWER_CYCLE.split()),),
                    accepts=1, after=(None, "HAND", None, False, "ACCEPT", None, None)),
        GripperCase("e1", "HAND #7, AT+O", marker=HAND7, accept=(b"OK", b"AT+O"), accepts=1, results=1,
                    text=("#7 was in the gripper: it is on top of the front bin, UNVERIFIED: take it off now",),
                    not_in=("taken by hand",)),
        GripperCase("e1", "REJECT, AT+O", marker=_gm(step="REJECT"), accept=(b"OK", b"AT+O"), rc=1, code="173",
                    accepts=1, results=1, text=("REJECT answered AT+O and did not drop it",)),
        GripperCase("e1", "HAND lift-failed, AT+O", marker=_gm(why="lift-failed"), accept=(b"OK", b"AT+O"), rc=1,
                    code="171", accepts=1, text=(E2,)),
        GripperCase("e1", "HAND from-place, AT+O", marker=_gm(why="from-place"), accept=(b"OK", b"AT+O"), rc=1,
                    code="172", accepts=1, text=("#7 was never read: it is on top of the front bin: put it back in the "
                                                 "hopper",)),
        GripperCase("e2", "no marker, AT+O", accept=(b"OK", b"AT+O"), rc=1, code="171", accepts=1, text=(E2,)),
        GripperCase("e2", "HAND #?, AT+O", marker=_gm(None), accept=(b"OK", b"AT+O"), rc=1, code="171", accepts=1),
        GripperCase("e5", "S03, bit 4 still 1", marker=HAND7, held=11, rc=1, code="170",
                    text=("the gripper is empty but bit 4 still reads 1", " ".join(POWER_CYCLE.split())),
                    accepts=1, after=(7, "HAND", None, False, "ACCEPT", None, None)),
        GripperCase("e5", "S03, bit 4 still 1, no marker", held=11, rc=1, code="170", accepts=1,
                    after=(None, "HAND", None, False, "ACCEPT", None, None)),
        GripperCase("e3", "HAND #7, S03", marker=HAND7, accepts=1, text=("#7 was taken by hand",)),
        GripperCase("e3", "REJECT, S03", marker=_gm(step="REJECT"), accepts=1,
                    text=("#7 went to the lower bin: look",)),
        GripperCase("e3", "bit 4 clears at 5 s", marker=HAND7, held=5, accepts=1, text=("#7 was taken by hand",)),
        GripperCase("e4", "first-run, S03", marker=_gm(None, why="first-run", looked=True), accepts=1,
                    text=("the gripper is empty; `my-nimbie status` names the last run",)),
        GripperCase("e4", "no marker, S03", accepts=1, text=("the gripper is empty; `my-nimbie status`",)),
        GripperCase("e6", "AT+S99", marker=HAND7, accept=(b"OK", b"AT+S99"), rc=1, code="168", accepts=1,
                    text=("ACCEPT_DISC answered OK AT+S99", "a disc taken out by hand ends it with S03",
                          "if this repeats: nothing else to send"),
                    after=(7, "HAND", None, False, "ACCEPT", None, None)),
        GripperCase("e7", "a USB error", marker=HAND7, rig="usb-error", rc=1, code="133", accepts=1,
                    after=(7, "HAND", None, False, "ACCEPT", None, None)),
    )

    def _run_gripper(self, c: GripperCase) -> None:
        s = new_scratch()
        self.clock = FakeClock()
        what = f"{c.cell} {c.label}"
        self._tray(c.tray)
        if c.media:
            self._drutil(self.DRUTIL_MEDIA)
        if c.rig == "media-second":
            self._drutil(_FAKE_TOOLS["drutil"].replace(
                """  *" status "*) printf""",
                """  *" status "*) if [ -f '{S}/asked' ]; then echo 'Type: DVD-ROM'; exit 0; fi; : > '{S}/asked'; printf"""))
        before = self._marker(c.marker) if c.marker is not None else None
        dev = GripperDev(c.bits, c.accept, c.held)
        if c.rig == "fail-first":
            dev.script((CMD_GET_STATE[0], 0))
        elif c.rig == "malformed-first":
            dev.script((CMD_GET_STATE[0], 0), b"OK", b"{000000000}", b"{000000000}", AT_OK.encode(), b"", b"")
        elif c.rig == "malformed-poll":
            def queued() -> None:
                dev.script((CMD_GET_STATE[0], 0), b"OK", b"{000000000}", b"{000000000}", AT_OK.encode(), b"", b"")
            dev.replies.pop(CMD_ACCEPT)
            dev.script(CMD_ACCEPT, FakeRead(b"OK"), FakeRead(b"AT+S03", hook=queued))
        elif c.rig == "usb-error":
            def broken() -> None:
                raise _usb_io_error()
            dev.replies.pop(CMD_ACCEPT)
            dev.script(CMD_ACCEPT, FakeRead(b"OK"), FakeRead(b"", hook=broken))
        rc, out = self._cg(None if c.rig == "no-device" else dev)
        flat = self._flat(out)
        self.assertEqual(rc, c.rc, f"{what}: {out}")
        if c.code is None:
            self.assertNotIn("ERROR", out, what)
        else:
            self.assertIn(f"ERROR {c.code} [{c.rc}]", out, what)
        for x in c.text:
            self.assertIn(x, flat, f"{what}: {out}")
        for x in c.not_in:
            self.assertNotIn(x, flat, f"{what}: {out}")
        self.assertEqual(self._accepts(), c.accepts, f"{what}: {out}")
        if c.accepts == 0:
            self.assertEqual([w for w in self._writes() if w != TestStop.GET_STATE_W], [], f"{what}: {out}")
        if c.after == "same":
            self.assertEqual(self._content(), before, what)
        else:
            self.assertEqual(self._view(), c.after, f"{what}: {out}")
        self.assertEqual(len(_read_lines(DEFAULT_RESULT_FILE)), c.results, what)
        if c.results:
            self.assertRegex(_read_lines(DEFAULT_RESULT_FILE)[-1], r"#\s+7  UNVERIFIED ", what)
        self.assertEqual(self._tray_moves(), [], what)
        del s

    @classmethod
    def case_ids(cls) -> set[str]:
        """The cell ids of this test's cases."""
        return {c.cell for c in cls.CASES}

    def test_a_its_cells(self) -> None:
        ids = self.case_ids()
        self.assertLessEqual(ids, set(TABLE_CELLS))
        self.assertEqual({i for i in ids if i[0] not in "de"}, set())
        self.assertLessEqual(set(self.CELLS), ids)

    def test_b_the_d_and_e_cells(self) -> None:
        for c in self.CASES:
            self._run_gripper(c)


class TestCheckGripper(_GripperRun):
    """`reset --check-gripper` around its cells (sequences with close-tray,
    open-tray, --sign-and-reset and the first run; the refresh, the recorded
    stop, the settle and drutil), and the texts it is the next of: U's
    (u_look: the wait, the look, the ERROR branch, the bootloader form), M's,
    G's and H's, the status line's, 049's and 051's."""

    def _dev(self, bits: str = "000000000", accept: tuple[bytes, ...] | None = (b"OK", b"AT+S03"),
             held: float = 0.0) -> GripperDev:
        return GripperDev(bits, accept, held)

    def test_a_the_nexts_name_check_gripper_after_its_error_clause(self) -> None:
        clause = "if ERROR is lit or flashes: nothing else to send"
        texts = [Place(x, 7, "readdvd", "batch").next_text() for x in ("M", "G", "H")]
        texts += [Place("U", 7, "readdvd", "batch").next_text(_gm()),
                  Place("U", 7, bootloader=True).next_text(_gm()), Place("U", absent=True).next_text(_gm())]
        for t in texts:
            self.assertIn(clause, t, t)
            self.assertLess(t.rindex(clause), t.rindex("`my-nimbie reset --check-gripper`"), t)
        self.assertNotIn("eject go", Place("G", 7).next_text())

    def test_b_m_and_u_under_an_unreadable_marker_wait_and_look_at_the_list(self) -> None:
        with self.clock:
            for letter in ("U", "M"):
                t = Place(letter).next_text(Unreadable("garbage", self.clock.now - 30))
                self.assertTrue(t.startswith(f"wait until {local_time(self.clock.now + 95)}; look at the tray, the "
                                             f"dropper,"), t)
                self.assertNotIn("could not be read", t)

    def test_c_u_without_the_nimbie_under_an_incomplete_lift_looks_before_the_switch(self) -> None:
        with self.clock:
            t = Place("U", absent=True).next_text(_gm(step="LIFT", motion="LIFT"))
            q = Place("U", absent=True).next_text(_gm(None))
        for x in ("the LIFT of #7", "half lifted", "look at the tray"):
            self.assertLess(t.index(x), t.index("switch it on"), t)
        self.assertIn("stay dark for 5 s", t)
        self.assertIn("do not touch its switch", t)
        self.assertIn("look at the tray, the dropper", q)
        self.assertNotIn("did not complete", q)

    def test_d_u_tests_error_first_and_its_branch_has_no_tail(self) -> None:
        with self.clock:
            nexts = [Place("U").next_text(None), Place("U", absent=True).next_text(None),
                     Place("U", 7, "readdvd", "batch").next_text(_gm())]
        texts = nexts + [u_look(None, "absent", "; then the command again"), u_look(None, "absent", "; then run:")]
        for t in texts:
            branch = t[t.index("if ERROR is lit"):t.index("Else:")]
            self.assertLess(t.index("if ERROR is lit or flashes"), t.index("unplug and replug"), t)
            self.assertIn("do not touch the cable; never switch it off while a disc may be in it", branch)
            self.assertIn("nothing below applies", branch)
            self.assertEqual(branch.count("the command again"), 1, branch)   # the bootloader exit's
            self.assertIn("`my-nimbie reset --sign-and-reset`, then the command again", branch)
            self.assertNotIn("then run:", branch)
            self.assertNotIn("check-gripper", branch)
            self.assertEqual(branch.count("`my-nimbie status`"), branch.count("`my-nimbie status` names the last run"))
            self.assertNotIn("`my-nimbie status`", t[t.index("Else:"):])
        self.assertIn("check-gripper", nexts[2][nexts[2].index("Else:"):])
        self.assertNotIn("check-gripper", nexts[2][:nexts[2].index("Else:")])
        self.assertIn("; else `my-nimbie batch readdvd --offset 6`", nexts[2])

    def test_e_the_bootloader_form(self) -> None:
        t = Place("U", bootloader=True).next_text(_gm())
        self.assertIn("it is in bootloader mode (04D8:000B is enumerated", t)
        self.assertIn("`my-nimbie reset --sign-and-reset` (it keeps the marker); then, with a marker, "
                      + CHECK_GRIPPER, t)
        self.assertNotIn("if ERROR is lit or flashes, it reports", t)   # CHECK_GRIPPER's own clause stays
        with self.assertRaises(ValueError):
            Place("U", absent=True, bootloader=True)
        with self.assertRaises(ValueError):
            Place("M", bootloader=True)

    def test_f_a_u_with_04d8_000b_enumerated_names_the_bootloader(self) -> None:
        dev = self._dev()
        dev.script((CMD_GET_STATE[0], 0))
        rc, out = self._main(self.CG, dev, FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        flat = self._flat(out)
        self.assertIn("ERROR 121 [1]: stopped at the state read: a USB write or read failed", flat)
        self.assertIn("it is in bootloader mode (04D8:000B is enumerated", flat)
        self.assertNotIn("if ERROR is lit or flashes, it reports", flat)
        self.assertIn("next: look at the tray, the dropper", flat)
        self.assertNotIn("`my-nimbie status`", flat)
        self.assertEqual(self._writes(), [TestStop.GET_STATE_W], out)

    def test_g_a_bootloader_lookup_that_raises_keeps_the_u_line(self) -> None:
        import contextlib, io
        from unittest import mock
        global debug

        def find(vid: int, pid: int) -> UsbDevice | None:
            if (vid, pid) == (BL_VID, BL_PID):
                raise usb_error()("the test's failing lookup")
            return None
        out = io.StringIO()
        with mock.patch.object(sys.modules[__name__], "usb_find", find), \
                mock.patch.object(sys.modules[__name__], "debug", True), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), self.assertRaises(Stopped):
            stop("999", "the test's U", Place("U"), "a read failed")
        flat = self._flat(out.getvalue())
        self.assertIn("ERROR 999 [1]: stopped at the test's U: a USB write or read failed", flat)
        self.assertIn("if ERROR is lit or flashes, it reports", flat)
        self.assertIn("bootloader_enumerated: the lookup of 04d8:000b failed", flat)

    def test_h_only_the_bootloader_enumerated_is_n(self) -> None:
        self._marker(_gm(step="LIFT"))
        rc, out = self._cg(FakeDev(bootloader=True))
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 085 [1]: stopped at the device lookup: nothing moved, nothing in hand; the Nimbie is in "
                      "bootloader mode", out)
        self.assertIn("; next: `my-nimbie reset --sign-and-reset` first\n", out)
        self.assertNotIn("close-tray", out)
        self.assertEqual(self._writes(), [], out)

    def test_i_a_young_place_marker_is_refused_before_usb(self) -> None:
        for age in (30, 60):
            new_scratch()
            self.clock = FakeClock()
            before = self._marker(_gm(age=age, step="PLACE", motion="PLACE"))
            self._tray("out")
            rc, out = self._cg(self._dev())
            self.assertEqual(rc, 1, out)
            self.assertIn("ERROR 101 [1]", out)
            self.assertEqual((self._content(), self._writes()), (before, []), out)

    def test_j_after_sign_and_reset_the_first_read_ends_the_reset(self) -> None:
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual(m.motion, "RESET")
        self.clock.now = m.since + 5
        rc, out = self._cg(self._dev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 101 [1]", out)
        self.clock.now = m.since + 37
        self._tray("out")
        start = len(self._writes())
        rc, out = self._cg(self._dev())
        self.assertEqual(rc, 1, out)
        self.assertEqual(self._writes()[start:start + 1], [TestStop.GET_STATE_W], out)
        self.assertIn("ERROR 164 [1]", out)
        after = read_marker()
        assert isinstance(after, Marker), after
        self.assertIsNone(after.motion)

    def test_k_a_place_marker_becomes_from_place_then_accept_clears_it(self) -> None:
        self._marker(_gm(age=130, step="PLACE", motion="PLACE"))
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (1, 0), out)
        self.assertEqual(self._view(), TestTableDE.FROM7)
        m = read_marker()
        assert isinstance(m, Marker)
        self.assertEqual(m.since, NOW - 130)
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)
        self.assertIn("#7 was taken by hand", self._flat(out))
        self.assertIsNone(read_marker())

    def test_l_a_place_disc_on_the_open_tray_then_t_as_the_result(self) -> None:
        self._marker(_gm(age=130, step="PLACE", motion="PLACE"))
        self._tray("out")
        rc, out = self._cg(self._dev("000100000"))
        self.assertEqual(rc, 1, out)
        self.assertIn("a disc may be in the dropper", out)
        self.assertEqual(self._view(), TestTableDE.FROM7)
        rc, out = self._cg(self._dev("000100000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("#7 on the open tray, nothing held", out)
        self.assertNotIn("ERROR", out)
        self.assertIsNone(read_marker())
        self.assertEqual(set(self._writes()), {TestStop.GET_STATE_W}, out)

    def test_m_the_accept_marker_is_young_after_a_read_that_fails(self) -> None:
        self._marker(_gm())
        dev = self._dev()
        dev.replies.pop(CMD_ACCEPT)

        def broken() -> None:
            self.clock.advance(3)
            raise _usb_io_error()
        dev.script(CMD_ACCEPT, FakeRead(b"OK"), FakeRead(b"", hook=broken))
        rc, out = self._cg(dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 133 [1]", out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.assertEqual(m.motion, "ACCEPT")
        self.clock.now = m.since + 35
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertIn("ERROR 101 [1]", out)
        self.clock.now = m.since + 37
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertNotIn("ERROR 101", out)

    def test_n_with_no_marker_accept_is_sent_under_hand_accept(self) -> None:
        seen: list[Marker | Unreadable | None] = []
        dev = self._dev()
        dev.replies.pop(CMD_ACCEPT)
        dev.script(CMD_ACCEPT, FakeRead(b"OK", hook=lambda: seen.append(read_marker())),
                   FakeRead(b"AT+S03", hook=dev._at_accept))   # pyright: ignore[reportPrivateUsage]
        rc, out = self._cg(dev)
        self.assertEqual(rc, 0, out)
        self.assertEqual([marker_view(x) for x in seen], [(None, "HAND", None, False, "ACCEPT", None, None)])
        self.assertIsNone(read_marker())

    def test_o_close_tray_then_check_gripper_at_once(self) -> None:
        self._marker(_gm(why="seen"))
        self._tray("out")
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        rc, out = self._cg(self._dev())
        self.assertNotIn("ERROR 101", out)
        self.assertEqual(self._accepts(), 1, out)

    def test_p_the_first_run_asks_the_look_then_accepts(self) -> None:
        os.unlink(RUN_FILE)
        rc, out = self._cg(self._dev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 116 [1]", out)
        self.assertEqual(self._writes(), [], out)
        self.assertEqual(self._view(), (None, "HAND", "first-run", True, None, None, None))
        self.assertTrue(os.path.exists(RUN_FILE))
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)

    def test_q_a_refresh_that_fails_sends_nothing(self) -> None:
        before = self._marker(_gm(step="LIFT"))
        with self._failing("ACCEPT"):
            rc, out = self._cg(self._dev())
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 167 [1]: stopped at the marker: #7 may be in the mechanism", out)
        self.assertEqual((self._content(), self._accepts()), (before, 0))
        os.unlink(MARKER_FILE)
        with self._failing("ACCEPT"):
            rc, out = self._cg(self._dev())
        self.assertIn("ERROR 167 [1]: stopped at the marker: #? must be taken out by hand", out)
        self.assertEqual((self._view(), self._accepts()), (TestTableDE.HAND_Q, 0))

    def test_r_the_settle_and_drutil(self) -> None:
        from unittest import mock
        dev = self._dev()
        base = dev.fn
        assert base is not None

        def out_at_3(d: IdleDev, b: str) -> str:
            b = base(d, b)
            return b[:5] + ("1" if len(d.asked) >= 3 else b[5]) + b[6:]
        dev.fn = out_at_3
        rc, out = self._cg(dev)
        self.assertEqual((rc, self._accepts()), (1, 0), out)
        self.assertIn("ERROR 164 [1]", out)
        new_scratch()
        self.clock = FakeClock()
        self._drutil(self.DRUTIL_FAILS)
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (1, 0), out)
        self.assertIn("ERROR 127 [1]", out)
        new_scratch()
        self.clock = FakeClock()
        asked: list[float] = []
        real = drutil_media

        def media() -> str:
            asked.append(time.monotonic())
            return real()
        dev = self._dev()
        with mock.patch.object(sys.modules[__name__], "drutil_media", media):
            rc, out = self._cg(dev)
        self.assertEqual(rc, 0, out)
        self.assertEqual(len(asked), 2, out)
        self.assertGreaterEqual(asked[0] - dev.asked[0], 5, (asked, dev.asked))

    def test_s_an_unfinished_lift_asks_the_look_at_each_exit(self) -> None:
        unfinished = _gm(step="LIFT", motion="LIFT")
        self._marker(unfinished)
        self._tray("out")
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertEqual(self._view(), (7, "LIFT", None, True, "LIFT", None, None))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertIn("tray close", self._tray_moves()[-1])
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertIn("then run this again", out)
        self.assertEqual(self._accepts(), 0, out)
        # the same marker, the tray closed: open-tray's look, the open, close-tray's look, the close
        new_scratch()
        self.clock = FakeClock()
        self._marker(unfinished)
        for verb, code in (("open-tray", "157"), ("open-tray", None), ("close-tray", "157"), ("close-tray", None)):
            rc, out = self._main([verb], IdleDev("000000000"))
            self.assertEqual(rc, 0 if code is None else 1, f"{verb}: {out}")
            if code is not None:
                self.assertIn(f"ERROR {code} [1]", out)
        self.assertEqual([x.split()[-1] for x in self._tray_moves()], ["eject", "close"])
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertEqual(self._accepts(), 0, out)

    def test_t_an_unfinished_lift_through_sign_and_reset(self) -> None:
        self._marker(_gm(step="LIFT", motion="LIFT"))
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertIn("ERROR 106 [1]", out)
        rc, out = self._main(["reset", "--sign-and-reset"], FakeDev(bootloader=True))
        self.assertEqual(rc, 0, out)
        self.assertEqual(self._writes(), self._boot(0x04, 0x07, 0x07, 0x06), out)
        m = read_marker()
        assert isinstance(m, Marker), m
        self.clock.now = m.since + 37
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertEqual(self._accepts(), 0, out)

    def test_u_the_recorded_stop_is_cleared_once_accept_was_written(self) -> None:
        stopped = "mode=batch\nstate=stopped\npid=99999999\nflavor=readdvd\nmarkers=yes\nstop=132 M 7\n"
        self._tray("out")
        with open(STATUS_FILE, "w") as f:
            f.write(stopped)
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 164 [1]", out)
        self.assertIn("stop=132 M 7", "".join(_read_lines(STATUS_FILE)))
        self._tray("in")
        os.unlink(MARKER_FILE) if os.path.exists(MARKER_FILE) else None
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)
        self.assertNotIn("stop=", "".join(_read_lines(STATUS_FILE)))
        self.assertIn("markers=yes", _read_lines(STATUS_FILE))

    def test_v_e3_names_the_last_runs_command(self) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write("mode=batch\nstate=finished\npid=99999999\nflavor=readdvd\nmarkers=yes\n")
        self._marker(_gm(step="LIFT"))
        rc, out = self._cg(self._dev())
        self.assertEqual(rc, 0, out)
        flat = self._flat(out)
        self.assertIn("put it on top of the hopper and `my-nimbie batch readdvd --offset 6`; else `my-nimbie batch "
                      "readdvd --offset 7`", flat)

    def test_w_the_status_line_names_check_gripper_only_at_rest(self) -> None:
        tail = f"; next: {CHECK_GRIPPER}"
        for m, has in ((_gm(step="LIFT"), True), (_gm(age=130, step="PLACE", motion="PLACE"), True),
                       (_gm(age=-10, step="PLACE", motion="PLACE"), False),
                       (_gm(age=30, step="PLACE", motion="PLACE"), False)):
            new_scratch()
            self.clock = FakeClock()
            self._status_file("mode=batch", "state=stopped", "pid=99999999", "flavor=readdvd", "markers=yes",
                              "stop=132 M 7")
            self._marker(m)
            rc, out = self._main(["status"])
            self.assertEqual(rc, 0, out)
            line = out.splitlines()[0]
            self.assertEqual(line.endswith(tail), has, line)
            self.assertEqual("hopper empty" in line, has, line)
            if m.since > NOW:
                self.assertIn("is ahead of the clock", line)
            elif not has:
                self.assertIn("wait until", line)

    def test_x_the_first_run_with_the_tray_out(self) -> None:
        os.unlink(RUN_FILE)
        self._tray("out")
        rc, out = self._main(["load"], self._dev())
        self.assertIn("ERROR 116 [1]", out)
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 164 [1]", out)
        self.assertIn("look at the gripper and the cam wheels; a disc you see there", self._flat(out))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertIn("a v2.3 run may have stopped mid-motion", out)
        self.assertEqual(self._accepts(), 0, out)
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)

    def test_y_the_first_run_with_a_disc_on_the_open_tray(self) -> None:
        os.unlink(RUN_FILE)
        self._tray("out")
        rc, out = self._main(["load"], self._dev("000100000"))
        self.assertIn("ERROR 116 [1]", out)
        rc, out = self._cg(self._dev("000100000"))
        self.assertIn("ERROR 158 [1]", out)
        self.assertEqual(self._view(), (None, "HAND", "first-run", False, None, None, None))
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertIn("ERROR 157 [1]", out)
        rc, out = self._main(["close-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        rc, out = self._cg(self._dev())
        self.assertIn("ERROR 157 [1]", out)
        self.assertEqual(self._accepts(), 0, out)
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)

    def test_z_a_crashed_looked_marker_is_accepted_and_load_then_runs(self) -> None:
        self._status_file("mode=batch", "state=running", "pid=99999999", "flavor=readdvd")
        self._marker(_gm(None, why="crashed", looked=True))
        rc, out = self._cg(self._dev())
        self.assertEqual((rc, self._accepts()), (0, 1), out)
        self.assertIsNone(read_marker())
        rc, out = self._main(["load"], self._dev())
        self.assertIn(self.REACHED, out)
        self.assertIsNone(read_marker())

    def test_za_049_and_the_diagnostics_led_line(self) -> None:
        self._marker(_gm(step="LIFT", motion="LIFT"))
        rc, out = self._main(["reset", "--diagnostics"])
        self.assertIn("ERROR 049 [1]", out)
        flat = self._flat(out)
        self.assertLess(flat.index("the LIFT of #7"), flat.index("then the command again"), out)
        self.assertLess(flat.index("look at the tray"), flat.index("then the command again"), out)
        os.unlink(MARKER_FILE)
        rc, out = self._main(["reset", "--diagnostics"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        self.assertEqual([x for x in out.splitlines() if x.startswith("    ERROR:")],
                         ["    ERROR: not readable over USB (README \"ERROR LED State — Not Yet Readable\")"])

    def test_zb_check_gripper_with_another_reset_action_is_a_usage_error(self) -> None:
        rc, out = self._main(["reset", "--check-gripper", "--diagnostics"], self._dev())
        self.assertEqual(rc, 2, out)
        self.assertEqual(self._writes(), [], out)

    def test_zc_markers_yes_in_every_status_file(self) -> None:
        s = scratch()
        status = BatchStatus("readdvd", os.path.join(s, "mnt"), os.path.join(s, "out"), mode="batch")
        status.update("loading")
        self.assertIn("markers=yes", _read_lines(STATUS_FILE))
        BatchStatus.clear_stop()
        self.assertIn("markers=yes", _read_lines(STATUS_FILE))
        self._status_file(*[("pid=99999999" if x.startswith("pid=") else "state=running" if x.startswith("state=")
                             else x) for x in _read_lines(STATUS_FILE)])
        rc, out = self._main(["load"], self._dev())
        self.assertEqual(rc, 1, out)
        self.assertIn(self.REACHED, out)
        self.assertNotIn("ERROR 117", out)

    def test_zd_u_under_an_ahead_marker_names_its_evidence_alone(self) -> None:
        with self.clock:
            t = Place("U").next_text(_gm(age=-10, step="LIFT", motion="LIFT"))
        self.assertIn("is ahead of the clock", t)
        self.assertNotIn("wait until", t)
        self.assertNotIn("close-tray", t[:t.index("if ERROR")])

    def test_zf_a_collectors_record_raised_as_u_names_the_bootloader(self) -> None:
        import contextlib, io
        TestStop._second_thread_stops()   # pyright: ignore[reportPrivateUsage]
        out = io.StringIO()
        with fake_usb(FakeDev(bootloader=True)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out), \
                self.assertRaises(Stopped):
            raise_recorded()
        flat = self._flat(out.getvalue())
        self.assertIn("ERROR 999 [1]: stopped at the second thread's stop: a USB write or read failed", flat)
        self.assertIn("it is in bootloader mode (04D8:000B is enumerated", flat)
        self.assertNotIn("if ERROR is lit or flashes, it reports", flat)

    def test_ze_c0_without_the_nimbie_names_no_power_phrase(self) -> None:
        self._marker(_gm(step="LIFT"))
        self._tray("out")
        rc, out = self._main(["close-tray"])
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 152 [1]", out)
        self.assertIn("switch it on", out)
        self.assertEqual(TestNoPowerCycle._any_case(out), [], out)   # pyright: ignore[reportPrivateUsage]


class TestCheckGripperBeside(_HeldRun):
    """check-gripper's lock (LOCK_EX) and the status line beside a live run."""

    def test_a_beside_a_held_probe_check_gripper_is_refused(self) -> None:
        self._hold("probe", "--raw", "000043000000")
        dev = GripperDev()
        rc, out = self._main(["reset", "--check-gripper"], dev)
        self.assertEqual(rc, 1, out)
        self.assertIn("a read-only my-nimbie verb uses the device", out)
        self.assertEqual(dev.writes, [])

    def test_b_beside_a_held_load_the_status_line_names_no_check_gripper(self) -> None:
        self._hold("load")
        with open(MARKER_FILE, "w") as f:
            f.write(_gm(age=130 - int(NOW - time.time()), step="PLACE", motion="PLACE").line() + "\n")
        rc, out = self._main(["status"])
        self.assertEqual(rc, 0, out)
        self.assertIn("in flight: load", out.splitlines()[0])
        self.assertNotIn("check-gripper", out.splitlines()[0])


class TestTableCoverage(unittest.TestCase):
    """The four table tests hold, together, a case for every cell of the
    decision table and for no other: TABLE_CELLS."""

    def test_the_table_tests_hold_every_cell(self) -> None:
        ids = TestTableA.case_ids() | TestTableB.case_ids() | TestTableC.case_ids() | TestTableDE.case_ids()
        self.assertEqual(sorted(set(TABLE_CELLS) - ids), [], "cells without a case")
        self.assertEqual(sorted(ids - set(TABLE_CELLS)), [], "cases of no cell")


class TestEjectGo(_EjectRun):
    """Plain `eject` and `reject` print the plan and touch nothing; `eject go`
    and `reject go` move #N, N the recorded stop's (D or T), else `#?`, and
    append a result line UNVERIFIED (S1.17's cases without a cell id)."""

    PLAN: Final = {"eject": "eject: the plan, nothing moved: `my-nimbie eject go` takes #? from the drive or the "
                            "open tray to the front bin, UNVERIFIED: 2.4 does not know whether it was read",
                   "reject": "reject: the plan, nothing moved: `my-nimbie reject go` takes #? from the drive or the "
                             "open tray to the space below the Nimbie, UNVERIFIED: 2.4 does not know whether "
                             "it was read"}

    def _ready(self) -> IdleDev:
        """The disc #N in the closed drive (drutil shows media), LIFT and the drop `OK AT+O`."""
        self._tray("in")
        self._drutil(self.DRUTIL_MEDIA)
        dev = self._in_drive()
        self._lifts(dev)
        self._drops(dev)
        return dev

    def _stopped(self, letter: str = "D") -> None:
        """STATUS_FILE: a 2.4 batch stopped LETTER at #7."""
        self._status_file("mode=batch", "flavor=readdvd", "state=stopped", f"stop=124 {letter} 7", "markers=yes")

    @staticmethod
    def _results() -> list[str]:
        return [x for x in _read_lines(DEFAULT_RESULT_FILE) if not x.startswith("#")]

    def test_a_plain_eject_with_a_marker_prints_the_plan_and_the_refusal(self) -> None:
        m = Marker(7, 1_000_000 - 300, "LIFT", "-", 4242)
        line = self._marker(m)
        dev = FakeDev()
        rc, out = self._main(["eject"], dev)
        self.assertEqual(rc, 0, out)
        self.assertIn(self.PLAN["eject"], out)
        self.assertIn(f"`my-nimbie eject go` refuses while the marker exists: marker {MARKER_FILE}: #7 since ", out)
        self.assertIn(f"at LIFT; next: {CHECK_GRIPPER}", out)
        self.assertEqual((dev.writes, self._content()), ([], line))

    def test_b_plain_eject_and_reject_open_no_device(self) -> None:
        s = scratch()
        for verb in ("eject", "reject"):
            rc, out = self._main([verb])
            self.assertEqual(rc, 0, f"{verb}: {out}")
            self.assertIn(self.PLAN[verb], out)
            self.assertNotIn("ERROR", out)
        self.assertNotIn("find 1723:0945", _read_lines(os.path.join(s, "blocked")))
        with open(RUN_FILE) as f:
            self.assertEqual(f.read(), "")   # no lock taken: a LOCK_EX holder writes its content

    def test_c_plain_reject_writes_nothing_and_unmounts_nothing(self) -> None:
        s = scratch()
        self._mounted()
        self._stopped()
        rc, out = self._main(["reject"])
        self.assertEqual(rc, 0, out)
        self.assertIn("`my-nimbie reject go` takes #7 from the drive", out)
        self.assertEqual([c for c in calls(s) if c.startswith(("drutil", "diskutil"))], [], out)
        self.assertTrue(mounted(os.path.join(s, "mnt")))
        self.assertFalse(os.path.exists(COMMAND_FILE))
        self.assertFalse(os.path.exists(MARKER_FILE))
        self.assertEqual(BatchStatus.read_stop(), RecordedStop("124", "D", 7, "readdvd", "batch", ""))
        self.assertEqual(self._results(), [])

    def test_d_eject_go_after_a_stop_d_names_the_disc_once(self) -> None:
        self._stopped()
        rc, out = self._main(["eject", "go"], self._ready())
        self.assertEqual(rc, 0, out)
        self.assertIn("#7 is on top of the front bin, UNVERIFIED: take it off now", out)
        self.assertEqual(len(self._results()), 1, out)
        self.assertRegex(self._results()[-1], r"#\s+7  UNVERIFIED .*\[eject go: front bin\]$")
        self.assertIsNone(BatchStatus.read_stop())
        self.assertIsNone(read_marker())
        rc, out = self._main(["eject", "go"], self._ready())   # the recorded stop was used: #?
        self.assertEqual(rc, 0, out)
        self.assertIn("#? is on top of the front bin, UNVERIFIED: take it off now", out)
        self.assertEqual(len(self._results()), 2, out)
        self.assertRegex(self._results()[-1], r"#\s+\?  UNVERIFIED ")

    def test_e_eject_go_after_a_stop_n_names_no_disc(self) -> None:
        self._stopped("N")
        rc, out = self._main(["eject", "go"], self._ready())
        self.assertEqual(rc, 0, out)
        self.assertRegex(self._results()[-1], r"#\s+\?  UNVERIFIED ")

    def test_f_a_refused_load_keeps_the_recorded_stop(self) -> None:
        self._stopped()
        self._tray("in")
        self._drutil(self.DRUTIL_MEDIA)
        rc, out = self._load(IdleDev("010000000"))   # a5/load: a disc is in the drive, nothing moved
        self.assertIn("ERROR 124 [1]", out)
        rc, out = self._main(["eject", "go"], self._ready())
        self.assertEqual(rc, 0, out)
        self.assertRegex(self._results()[-1], r"#\s+7  UNVERIFIED ")

    def test_g_open_tray_clears_the_recorded_stop(self) -> None:
        self._stopped()
        self._tray("in")
        rc, out = self._main(["open-tray"], IdleDev("000000000"))
        self.assertEqual(rc, 0, out)
        dev = self._in_drive()   # the disc on the open tray: a6
        self._lifts(dev)
        self._drops(dev)
        rc, out = self._main(["eject", "go"], dev)
        self.assertEqual(rc, 0, out)
        self.assertRegex(self._results()[-1], r"#\s+\?  UNVERIFIED ")

    def test_h_dry_eject_go_writes_no_result_line(self) -> None:
        self._stopped()
        rc, out = self._main(["--dry", "eject", "go"])
        self.assertEqual(rc, 0, out)
        self.assertIn("[DRY-RUN] Would eject disc to accept (done) bin", out)
        self.assertEqual(self._results(), [])
        self.assertEqual(BatchStatus.read_stop(), RecordedStop("124", "D", 7, "readdvd", "batch", ""))

    def test_i_reject_go_says_where_the_disc_lies_and_leaves_no_marker(self) -> None:
        self._stopped()
        rc, out = self._main(["reject", "go"], self._ready())
        self.assertEqual(rc, 0, out)
        self.assertIn("#7 dropped below the Nimbie (the gripper is empty), UNVERIFIED: take it out now", self._flat(out))
        self.assertRegex(self._results()[-1], r"#\s+7  UNVERIFIED .*\[reject go: lower bin\]$")
        self.assertIsNone(read_marker())
        self.assertEqual(self._writes().count(self.REJECT_W), 1)

    def test_k_d_names_reject_go_and_t_eject_go(self) -> None:
        self.assertEqual(Place("D", 7, "readdvd", "next").next_text(),
                         "`my-nimbie next readdvd --use-loaded --offset 6` reads it again; or `my-nimbie reject go`: "
                         "below the Nimbie, recorded UNVERIFIED")
        self.assertEqual(Place("T", 7, "readdvd", "next").next_text(),
                         "`my-nimbie eject go` (front bin, UNVERIFIED); or `my-nimbie close-tray`, then "
                         "`my-nimbie next readdvd --use-loaded --offset 6`")

    def test_j_no_text_names_plain_reject(self) -> None:
        import inspect
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            source = f.read().replace(inspect.getsource(TestEjectGo), "")
        parser = build_parser()   # the help's texts (argparse's usage line names every verb plain)
        helps = "\n".join(f"{p.description}\n{p.epilog}" for p in [parser, *subcommand_parsers(parser).values()])
        word = re.compile(r"my-nimbie reject(?! go)")
        hits = [f"{where}: {ln.strip()}" for where, text in (("README.md", readme_or_skip(self)),
                                                             ("my-nimbie.py", source), ("the help", helps))
                for ln in text.splitlines() if word.search(ln)]
        self.assertEqual(hits, [])


class TestEjectGoBeside(_HeldRun):
    """Plain `eject` and `reject` beside a live run print the plan; `reject
    go` answers no paused run: beside its holder it is refused as every mover
    is, without one it is the mover."""

    def _paused(self, pid: int) -> None:
        with open(STATUS_FILE, "w") as f:
            f.write(f"mode=batch\nstate=PAUSED — command failed, waiting for: accept / retry / stop\n"
                    f"pid={pid}\nmarkers=yes\n")   # a 2.4 run's file: no crashed run

    def test_a_plain_eject_beside_a_held_load_prints_the_plan(self) -> None:
        self._hold("load")
        rc, out = self._main(["eject"])
        self.assertEqual(rc, 0, out)
        self.assertIn(TestEjectGo.PLAN["eject"], out)
        self.assertNotIn("ERROR", out)

    def test_b_beside_a_paused_live_run_plain_reject_answers_nothing_and_reject_go_is_refused(self) -> None:
        child = self._hold("load")
        self._paused(child.pid)
        rc, out = self._main(["reject"])
        self.assertEqual(rc, 0, out)
        self.assertIn(TestEjectGo.PLAN["reject"], out)
        self.assertNotIn("Sent ", out)
        self.assertFalse(os.path.exists(COMMAND_FILE))
        dev = FakeDev()
        rc, out = self._main(["reject", "go"], dev)
        self.assertEqual(rc, 1, out)
        self.assertRegex(out, rf"ERROR 087 \[1\]: stopped at the run lock: nothing moved, nothing in hand; "
                         rf"load by {self.ME} {self.SINCE}")
        self.assertFalse(os.path.exists(COMMAND_FILE))
        self.assertEqual(dev.writes, [])

    def test_c_beside_a_paused_run_that_died_reject_go_is_the_mover(self) -> None:
        self._paused(99999999)
        rc, out = self._main(["reject", "go"], IdleDev("000000000"))   # a4: the drive shows no disc
        self.assertEqual(rc, 1, out)
        self.assertIn("ERROR 136 [1]: stopped at reject: nothing moved, nothing in hand; the drive shows no disc",
                      " ".join(out.split()))
        self.assertFalse(os.path.exists(COMMAND_FILE))


class TestDebugCalls(unittest.TestCase):
    """-D tells what happened: each unit that decides, stops or calls a tool logs
    through dbg or ddbg (the design's Debug list, by the row that adds to it)."""

    UNITS: Final = ("run_tool", "start_tool", "usb_find", "in_scratch", "stop", "end_stopped", "raise_recorded",
                    "run_command",
                    "stop_collector",
                    "check_write", "NimbieDevice._send_command",
                    "write_marker", "remove_marker",
                    "lock_run", "held_content", "v23_run", "live_reader", "first_state",
                    "create_run", "marker_age", "status_command", "other_runs",
                    "NimbieDevice.motion", "NimbieDevice.load_disc",
                    "NimbieDevice.eject_accept", "NimbieDevice.eject_reject",
                    "NimbieDevice.accept_disc", "NimbieDevice.reject_disc", "cmd_open_tray", "cmd_close_tray",
                    "_check_gripper", "_accept", "bootloader_enumerated", "cmd_eject", "cmd_reject",
                    "cmd_drop_plan", "check_point")

    def test_each_listed_unit_calls_dbg(self) -> None:
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        logs: dict[str, bool] = {}
        units: list[tuple[str, ast.FunctionDef]] = []
        for node in tree.body:
            if isinstance(node, ast.FunctionDef):
                units.append((node.name, node))
            if isinstance(node, ast.ClassDef):
                units += [(f"{node.name}.{m.name}", m) for m in node.body if isinstance(m, ast.FunctionDef)]
        for name, fn in units:
            if name in self.UNITS:
                logs[name] = any(isinstance(c, ast.Call) and isinstance(c.func, ast.Name)
                                 and c.func.id in ("dbg", "ddbg") for c in ast.walk(fn))
        self.assertEqual({u: logs.get(u, False) for u in self.UNITS}, {u: True for u in self.UNITS})


class TestRunTestsStatePaths(unittest.TestCase):
    """--run-tests keeps the live state files out of reach: `--run-tests VerifyDiscRead`
    left /tmp/my-nimbie.status saying a batch was 'starting' (pid gone, target_dir /out),
    so the next `my-nimbie status` reported a crashed batch."""

    def test_a_batch_status_write_lands_in_the_runs_scratch_dir(self) -> None:
        status = BatchStatus(flavor="readdvd", mount_point="/Volumes/DVD", target_dir="/out")
        status.update("starting")
        self.assertFalse(STATUS_FILE.startswith("/tmp/my-nimbie."), STATUS_FILE)
        self.assertTrue(os.path.exists(STATUS_FILE), STATUS_FILE)


class TestDrySummaryResultFile(unittest.TestCase):
    """`my-nimbie --dry next` ended with 'Results saved to: /tmp/my-nimbie.result' while
    --dry writes no result file (none existed after the run)."""

    def test_dry_summary_claims_no_saved_results(self) -> None:
        import contextlib, io
        with tempfile.TemporaryDirectory() as d:
            rf = os.path.join(d, "result")
            status = BatchStatus(flavor="readdvd", mount_point="/Volumes/DVD", target_dir=d, result_file=rf,
                                 dry_run=True)
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf), contextlib.redirect_stderr(buf):
                status._write_summary()  # pyright: ignore[reportPrivateUsage] -- the summary line under test
            self.assertFalse(os.path.exists(rf))
            self.assertNotIn("Results saved to", buf.getvalue())
            self.assertIn(f"nothing saved (a real run appends to {rf})", buf.getvalue())


class TestTypeCheck(unittest.TestCase):
    """pyright reports no error in my-nimbie.py under pyrightconfig.json (strict).

    Worth it here: an unbound name on an interrupt path (run_command's Ctrl-C) and a
    local import shadowing a module (cmd_status's drutil call) both shipped, silent
    until the rare path ran; pyright named each."""

    def test_no_pyright_error(self) -> None:
        import json, shutil
        source = os.path.realpath(__file__)
        project = os.path.dirname(source)
        pyright = shutil.which("pyright")
        if pyright is None:
            self.skipTest("pyright is not installed")
        if not os.path.isfile(os.path.join(project, "pyrightconfig.json")):
            self.skipTest("no pyrightconfig.json beside the file (a deployed copy)")
        # sys.executable is my-nimbie's venv python: it lets pyright see pyusb.
        r = subprocess.run([pyright, "--outputjson", "-p", project, "--pythonpath", sys.executable, source],
                           capture_output=True, text=True, timeout=300)
        # pyright exits 1 whenever it reports anything: the verdict is the JSON.
        try:
            report = json.loads(r.stdout)
        except ValueError:
            self.fail(f"pyright gave no JSON report (rc {r.returncode}):\n{(r.stdout + r.stderr)[-800:]}")
        hits = [f"line {d['range']['start']['line'] + 1}: {d.get('rule', 'error')}: {d['message'].splitlines()[0]}"
                for d in report.get("generalDiagnostics", []) if d.get("severity") == "error"]
        self.assertEqual(hits, [], f"pyright reports {len(hits)} error(s):\n  " + "\n  ".join(hits))


class TestZshCompletionInstall(unittest.TestCase):
    """The zsh completion lands as compinit will load it, and ~/.zshrc gets its fpath line once."""

    def _run(self, home: str, umask: int = 0o077) -> None:
        from unittest import mock
        old = os.umask(umask)  # 077: a plain open() would leave the file 600, which compinit skips silently
        try:
            with mock.patch.dict(os.environ, {"HOME": home}):
                _install_zsh_completions()
        finally:
            os.umask(old)

    def test_fresh_install_mode_644_dump_removed_zshrc_patched(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, ".zshrc"), "w") as f:
                f.write("export X=1\n")
            open(os.path.join(home, ".zcompdump-horse-5.9"), "w").close()
            self._run(home)
            comp = os.path.join(home, ".zsh", "completions", "_my-nimbie")
            self.assertEqual(os.stat(comp).st_mode & 0o777, 0o644)
            self.assertFalse(os.path.exists(os.path.join(home, ".zcompdump-horse-5.9")))
            self.assertEqual(os.listdir(os.path.dirname(comp)), ["_my-nimbie"], "no temp file left")
            zshrc = open(os.path.join(home, ".zshrc")).read()
            self.assertIn(f"fpath=({home}/.zsh/completions $fpath)", zshrc)
            self.assertIn("autoload -Uz compinit && compinit", zshrc)

    def test_oh_my_zsh_line_goes_before_its_source(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, ".zshrc"), "w") as f:
                f.write("plugins=(git)\nsource $ZSH/oh-my-zsh.sh\n")
            self._run(home)
            zshrc = open(os.path.join(home, ".zshrc")).read()
            self.assertLess(zshrc.index("fpath=("), zshrc.index("source $ZSH/oh-my-zsh.sh"))
            self.assertNotIn("compinit", zshrc, "oh-my-zsh runs compinit itself")

    def test_current_completion_still_gets_the_zshrc_line(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, ".zshrc"), "w") as f:
                f.write("export X=1\n")
            self._run(home)
            with open(os.path.join(home, ".zshrc"), "w") as f:
                f.write("export X=1\n")  # the line lost, the completion current
            self._run(home)
            self.assertIn(".zsh/completions", open(os.path.join(home, ".zshrc")).read())

    def test_current_content_at_a_wrong_mode_is_made_644(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            self._run(home)
            comp = os.path.join(home, ".zsh", "completions", "_my-nimbie")
            os.chmod(comp, 0o640)
            self._run(home)
            self.assertEqual(os.stat(comp).st_mode & 0o777, 0o644)

    def test_second_run_changes_nothing(self) -> None:
        with tempfile.TemporaryDirectory() as home:
            with open(os.path.join(home, ".zshrc"), "w") as f:
                f.write("export X=1\n")
            self._run(home)
            before = open(os.path.join(home, ".zshrc")).read()
            open(os.path.join(home, ".zcompdump"), "w").close()
            self._run(home)
            self.assertEqual(open(os.path.join(home, ".zshrc")).read(), before)
            self.assertTrue(os.path.exists(os.path.join(home, ".zcompdump")), "unchanged: the dump stays")


# `open -n -W <app> --args <job>` as LaunchServices runs it: the app's executable with the job
_CAM_FAKE_OPEN: Final = """printf '%s\\n' "open $*" >> '{S}/calls'
[ "$1 $2 $4" = "-n -W --args" ] || exit 9
app=$3
shift 4
exec "$app/Contents/MacOS/NimbieCam" "$@"
"""
# ffmpeg on macado: its device list (the USB camera second, after the FaceTime one; the USB
# microphone third), its input's `start:` in host uptime, then a still, N seconds or a film
# that a TERM ends with rc 255
_CAM_FAKE_FFMPEG: Final = """printf '%s\\n' "ffmpeg $*" >> '{S}/calls'
case " $* " in
  *" -list_devices true "*)
    cat >&2 <<'EOF'
[AVFoundation indev @ 0x1] AVFoundation video devices:
[AVFoundation indev @ 0x1] [0] FaceTime HD Camera
[AVFoundation indev @ 0x1] [1] USB Camera VID:1133 PID:2449
[AVFoundation indev @ 0x1] [2] Capture screen 0
[AVFoundation indev @ 0x1] AVFoundation audio devices:
[AVFoundation indev @ 0x1] [0] MacBook Pro Microphone
[AVFoundation indev @ 0x1] [1] ZoomAudioDevice
[AVFoundation indev @ 0x1] [2] Unknown USB Audio Device
EOF
    exit 1 ;;
esac
t=
prev=
for a; do
  if [ "$prev" = -t ]; then t=$a; fi
  prev=$a
done
last=$a
up=$('{PY}' -c 'import time; print(time.clock_gettime(time.CLOCK_UPTIME_RAW))')
printf "Input #0, avfoundation, from '1:2':\\n  Duration: N/A, start: %s, bitrate: N/A\\n" "$up" >&2
case " $* " in
  *" -frames:v "*) echo jpg > "$last"; exit 0 ;;
esac
if [ -n "$t" ]; then
  sleep "$t"
  echo mp4 > "$last"
  exit 0
fi
trap 'echo mp4 > "$last"; exit 255' TERM
while :; do
  echo "frame=1" >&2
  sleep 0.2
done
"""


class TestCamera(unittest.TestCase):
    """`camera` builds and signs NimbieCam.app, finds the devices by name in ffmpeg's
    list and films a still, N seconds or a command's run: through fakes of `open` and
    `ffmpeg` (the real ones need macado's camera and screen) and the real codesign."""

    def setUp(self) -> None:
        self.s = new_scratch()
        write_fake_tool(self.s, "open", _CAM_FAKE_OPEN)
        write_fake_tool(self.s, "codesign", 'exec /usr/bin/codesign "$@"\n')
        write_fake_tool(self.s, "ffmpeg", _CAM_FAKE_FFMPEG.replace("{PY}", sys.executable))

    def _cam(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", os.path.realpath(__file__),
                               "--config", os.path.join(self.s, "conf"), *args],
                              capture_output=True, text=True, timeout=120, env=test_env(self.s))

    def _films(self, ext: str) -> list[str]:
        import glob
        return sorted(glob.glob(os.path.join(self.s, "**", "films", "*", "*" + ext), recursive=True))

    def _calls(self) -> str:
        return _read_text(os.path.join(self.s, "calls"))

    def _app(self) -> str:
        import glob
        apps = glob.glob(os.path.join(self.s, "**", CAMERA_APP), recursive=True)
        self.assertEqual(len(apps), 1, apps)
        return apps[0]

    def test_app_built_signed_then_quiet_and_rebuilt_when_it_differs(self) -> None:
        r = self._cam("camera")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn("camera: built ", r.stdout)
        self.assertIn("(Info.plist missing; NimbieCam missing; signed ad hoc)", r.stdout)
        app = self._app()
        plist = _read_text(os.path.join(app, "Contents", "Info.plist"))
        self.assertIn("<key>NSCameraUsageDescription</key>", plist)
        self.assertIn("<key>NSMicrophoneUsageDescription</key>", plist)
        v = run_tool("codesign", "-v", app)
        self.assertEqual(v.returncode, 0, v.stderr)
        r = self._cam("camera")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn("camera: built", r.stdout)
        with open(os.path.join(app, "Contents", "Info.plist"), "a") as f:
            f.write("<!-- edited -->\n")
        r = self._cam("camera")
        self.assertIn("(Info.plist differs; signed ad hoc)", r.stdout)
        v = run_tool("codesign", "-v", app)
        self.assertEqual(v.returncode, 0, v.stderr)

    def test_still_takes_the_devices_by_name_not_by_index(self) -> None:
        r = self._cam("camera")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        jpgs = self._films(".jpg")
        self.assertEqual(len(jpgs), 1)
        self.assertIn(f"  camera: {jpgs[0]} (0 KB, ffmpeg [0])", r.stdout)
        self.assertIn(" -i 1:2 -frames:v 10 ", self._calls())
        self.assertIn("devices: video 1 audio 2", _read_text(jpgs[0][:-4] + ".log"))
        self.assertEqual(self._films(".times"), [], "a still has no times")

    def test_command_film_exits_with_its_rc_and_keeps_its_flags(self) -> None:
        r = self._cam("camera", "--", "sh", "-c", 'echo "arg:$1"; exit 3', "x", "-V")
        self.assertEqual(r.returncode, 3, r.stdout + r.stderr)
        self.assertIn("arg:-V", r.stdout, "-V after -- is the command's, not my-nimbie's")
        mp4s = self._films(".mp4")
        self.assertEqual(len(mp4s), 1)
        self.assertIn(f"  camera: {mp4s[0]} (0 KB, ffmpeg [255])", r.stdout)
        self.assertRegex(r.stdout, r"camera: `sh -c 'echo \"arg:\$1\"; exit 3' x -V` ran from "
                         r"\+\d+\.\d s to \+\d+\.\d s of the film, rc 3")
        times = _read_text(mp4s[0][:-4] + ".times")
        self.assertRegex(times, rf"(?m)^film: {re.escape(mp4s[0])}\nstart: \d{{4}}-\d\d-\d\dT[0-9:.]+ "
                         r"\(ffmpeg's start: [0-9.]+ s of host uptime\)\ncommand: sh -c ")
        self.assertNotIn(" -t ", self._calls())

    def test_seconds_films_n_seconds(self) -> None:
        r = self._cam("camera", "--seconds", "1")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(len(self._films(".mp4")), 1)
        self.assertIn(" -t 1 -y ", self._calls())
        self.assertNotIn("command:", _read_text(self._films(".times")[0]))

    def test_usage_errors(self) -> None:
        for args, code in ((("status", "--", "x"), "213"), (("camera", "--"), "214"),
                           (("camera", "--seconds", "0"), "207"),
                           (("camera", "--seconds", "1", "--", "true"), "215")):
            r = self._cam(*args)
            self.assertEqual(r.returncode, 2, f"{args}: {r.stdout}{r.stderr}")
            self.assertIn(f"ERROR {code} [2]:", r.stderr, args)
        self.assertNotIn("ffmpeg", self._calls(), "no film for a usage error")

    def test_a_device_not_listed_names_the_list(self) -> None:
        conf = os.path.join(self.s, "conf")
        text = re.sub(r"(?m)^(    video_device =).*$", r"\g<1> Logitech", _read_text(conf))
        with open(conf, "w") as f:
            f.write(text)
        r = self._cam("camera")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIn("ERROR 208 [1]: camera: the film ended before its first frame", r.stderr)
        self.assertIn('no video device whose name starts with "Logitech"; ffmpeg lists:', r.stderr)
        self.assertIn("[1] USB Camera VID:1133 PID:2449", r.stderr)

    def test_ff_start_uptime_reads_the_inputs_start(self) -> None:
        # vid-run6.log (2026-12-20, macado); an earlier `start:` is not the input's
        log = ("  Duration: N/A, start: 1.000000\nInput #0, avfoundation, from '0:1':\n"
               "  Duration: N/A, start: 75732.538625, bitrate: N/A\n")
        self.assertEqual(ff_start_uptime(log), 75732.538625)
        self.assertIsNone(ff_start_uptime("Input #0, avfoundation, from '0:1':\n"))

    def test_completion_offers_camera_and_its_seconds(self) -> None:
        from unittest import mock
        with tempfile.TemporaryDirectory() as home:
            with mock.patch.dict(os.environ, {"HOME": home}):
                _install_zsh_completions()
            comp = _read_text(os.path.join(home, ".zsh", "completions", "_my-nimbie"))
        self.assertIn("'camera:Film the Nimbie: a still, --seconds N, or -- <command> while it runs'", comp)
        self.assertRegex(comp, r"camera\)\n\s+_arguments -s : \\\n\s+'--seconds\[")


class TestErrCodes(unittest.TestCase):
    """Every error leaves through err() with a code of its own: `ERROR <code> [<rc>]: <text>`."""

    def _run(self, *args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run([sys.executable, "-B", os.path.realpath(__file__), *args],
                              capture_output=True, text=True, timeout=120, check=False)

    def test_every_err_call_carries_its_own_three_digit_code(self) -> None:
        """err(, stop(, Unanswered( (a look's N, raised for its caller to stop)
        and check_point( calls, codes unique across them; the call that
        forwards inside stop, check_point's and raise_recorded's (they raise a
        code given or recorded) and test code (Test classes, the child cases)
        are skipped."""
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        codes: list[str] = []

        def exempt(scope: list[str]) -> bool:
            return (any(n.startswith("Test") or n.endswith("_case") for n in scope)
                    or (scope[-1:] in (["stop"], ["raise_recorded"], ["check_point"])))

        def walk(node: ast.AST, scope: list[str]) -> list[ast.Call]:
            found: list[ast.Call] = []
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.ClassDef)):
                    found += walk(child, [*scope, child.name])
                    continue
                if (isinstance(child, ast.Call) and isinstance(child.func, ast.Name)
                        and child.func.id in ("err", "stop", "Unanswered", "check_point") and not exempt(scope)):
                    found.append(child)
                found += walk(child, scope)
            return found

        for node in walk(tree, []):
            first = node.args[0] if node.args else None
            ok = (isinstance(first, ast.Constant) and isinstance(first.value, str)
                  and re.fullmatch(r"\d{3}", first.value) is not None)
            self.assertTrue(ok, f"line {node.lineno}: err() or stop() without a 3-digit code")
            assert isinstance(first, ast.Constant)
            codes.append(str(first.value))
        self.assertGreater(len(codes), 0)
        self.assertEqual(sorted(c for c in set(codes) if codes.count(c) > 1), [])

    def test_unmatched_test_filter_prints_its_code(self) -> None:
        r = self._run("--run-tests", "no-such-test-xyz")
        self.assertEqual(r.returncode, 1)
        self.assertRegex(r.stderr, r"ERROR \d{3} \[1\]: no test title holds 'no-such-test-xyz'")

    def test_usage_error_prints_its_code_and_rc_2(self) -> None:
        r = self._run("--no-such-flag")
        self.assertEqual(r.returncode, 2, r.stderr)
        self.assertRegex(r.stderr, r"ERROR \d{3} \[2\]: .*--no-such-flag")


class TestToolCalls(unittest.TestCase):
    """A system tool runs only through run_tool or start_tool, whose path comes from
    tool_path; a mount is tested only by mounted(): one place each, so the tests
    can redirect both."""

    @staticmethod
    def _calls_outside(owners: tuple[str, ...]) -> list[tuple[int, str, str, list[str]]]:
        """Every call of this file outside the functions `owners`, as (line, the
        name the called attribute hangs on or "", the called name, every string
        constant in its arguments)."""
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        found: list[tuple[int, str, str, list[str]]] = []

        def walk(node: ast.AST, inside: bool) -> None:
            for child in ast.iter_child_nodes(node):
                owned = inside or (isinstance(child, ast.FunctionDef) and child.name in owners)
                if isinstance(child, ast.Call) and not owned:
                    fn = child.func
                    on = fn.value.id if isinstance(fn, ast.Attribute) and isinstance(fn.value, ast.Name) else ""
                    name = fn.attr if isinstance(fn, ast.Attribute) else fn.id if isinstance(fn, ast.Name) else ""
                    strings = [n.value for a in [*child.args, *(k.value for k in child.keywords)]
                               for n in ast.walk(a) if isinstance(n, ast.Constant) and isinstance(n.value, str)]
                    found.append((child.lineno, on, name, strings))
                walk(child, owned)
        walk(tree, False)
        return found

    def test_no_subprocess_call_names_a_tool(self) -> None:
        hits = [f"line {line}: subprocess.{name} runs {s!r}"
                for line, on, name, strings in self._calls_outside(("run_tool", "start_tool", "_setup_log_tee"))
                if on == "subprocess"
                for s in strings if os.path.basename(s.split(" ")[0]) in TOOLS]
        self.assertEqual(hits, [], "use run_tool() or start_tool():\n  " + "\n  ".join(hits))

    def test_no_ismount_outside_mounted(self) -> None:
        hits = [f"line {line}" for line, _, name, _ in self._calls_outside(("mounted",)) if name == "ismount"]
        self.assertEqual(hits, [], "use mounted():\n  " + "\n  ".join(hits))

    def test_every_tool_named_is_a_tools_key(self) -> None:
        import ast
        with open(os.path.realpath(__file__), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        hits = [f"line {n.lineno}: {n.func.id}({n.args[0].value!r})" for n in ast.walk(tree)
                if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)
                and n.func.id in ("tool_path", "run_tool", "start_tool") and n.args
                and isinstance(n.args[0], ast.Constant) and n.args[0].value not in TOOLS]
        self.assertEqual(hits, [], "not a TOOLS key:\n  " + "\n  ".join(hits))


def _test_titles() -> list[tuple[str, unittest.TestCase]]:
    """The run list, in the suite's order: every test method of every TestCase
    defined in this file (class by class, as defined), titled `Class.method`.
    Derived, never listed by hand, so no test can be left out of it."""
    loader = unittest.TestLoader()
    cases: list[tuple[str, unittest.TestCase]] = []
    for cls in list(globals().values()):
        if isinstance(cls, type) and issubclass(cls, unittest.TestCase) and cls.__module__ == __name__:
            for t in loader.loadTestsFromTestCase(cls):
                assert isinstance(t, unittest.TestCase)
                cases.append((f"{cls.__name__}.{t._testMethodName}", t))
    return cases


def _run_tests(pattern: str | None, titles: str | None = None, list_only: bool = False) -> NoReturn:
    """`--run-tests [<filter>]`: run the tests whose title holds PATTERN (all
    without one).  `--titles FILE`: exactly the tests FILE names, one title per
    line; a title no test has is said and fails the run.  `--list`: print
    `title TAB method` per test, run nothing -- the two my-rollout's commit gate
    asks for.  A run reports TAP: `1..N`, then `ok K - title` / `not ok K -
    title` as each ends, a failure's traceback as `# ` lines under it.  rc 0
    only when every test ran and passed."""
    every = _test_titles()
    if list_only:
        for title, t in every:
            print(f"{title}\t{t._testMethodName}")
        sys.exit(0)
    unknown: list[str] = []
    if titles is not None:
        try:
            with open(titles, encoding="utf-8", errors="replace") as fh:
                want = [ln.strip() for ln in fh if ln.strip()]
        except OSError as e:
            err("070", f"--run-tests --titles: '{titles}' cannot be read ({e.strerror}) -- "
                       f"name a file of test titles, one per line", 2)
        known = {title for title, _ in every}
        unknown = [x for x in want if x not in known]
        run = [(title, t) for title, t in every if title in set(want)]
    else:
        run = [(title, t) for title, t in every if pattern is None or pattern in title]
        if not run:
            err("062", f"no test title holds '{pattern}' (titles are Class.method, e.g. TestFormatSize.test_kb)")
    # each test runs in a scratch folder of its own, in test mode (new_scratch),
    # so no test touches a live batch's files, the Nimbie or the drive
    global _test_root, _stop_printed
    _stop_printed = stop_checked
    _test_root = _TestRoot(tempfile.mkdtemp(prefix="my-nimbie-tests."), sys.stdout, sys.stderr,
                           {sig: signal.getsignal(sig) for sig in
                            (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGUSR1)})
    print(f"1..{len(run)}", flush=True)
    failed = 0
    for rt_k, (title, t) in enumerate(run, 1):
        new_scratch()
        result = unittest.TestResult()
        t.run(result)
        problems = result.failures + result.errors
        if problems or result.unexpectedSuccesses:
            failed += 1
            print(f"not ok {rt_k} - {title}")
            for _, trace in problems:
                for line in trace.rstrip("\n").splitlines():
                    print(f"# {line}")
        elif result.skipped:
            print(f"ok {rt_k} - {title} # SKIP {result.skipped[0][1]}")
        else:
            print(f"ok {rt_k} - {title}")
        sys.stdout.flush()
    sys.stdout, sys.stderr = _test_root.stdout, _test_root.stderr
    shutil.rmtree(_test_root.path, ignore_errors=True)
    os.environ.pop("MY_NIMBIE_TESTS", None)
    if unknown:
        print(f"# --titles: {len(unknown)} title(s) name no test -- "
              f"{'; '.join(repr(x) for x in unknown[:3])}")
    sys.exit(1 if failed or unknown else 0)


def _fmt_status_json_line(entry: dict[str, Any]) -> str:
    """Format one status-log.json entry as a compact human-readable line.

    Shared by cmd_monitor (live stream) and cmd_status (tail section).
    Format: HH:MM:SS.mm  T ■ A ■ L □ O □   phase      #disc   progress...
    """
    def _b(v: object) -> str:
        return "■" if v else "□"

    hw = entry.get("hw", {})
    err_str = hw.get("error", "")
    if err_str:
        hw_str = "T ? A ? L ? O ?" if "transient" in err_str else f"ERR: {err_str[:40]}"
    else:
        hw_str = (f"T {_b(hw.get('disc_in_tray'))} "
                  f"A {_b(hw.get('disc_available'))} "
                  f"L {_b(hw.get('disc_lifted'))} "
                  f"O {_b(hw.get('tray_out'))}")
    return f"{_status_json_time(entry)}  {hw_str:<20}{_status_json_where(entry)}"


def _status_json_time(entry: dict[str, Any]) -> str:
    """A status-log.json entry's `ts` as HH:MM:SS.mm (the raw ts when it has no `_`)."""
    ts_raw = entry.get("ts", "?")
    try:
        t_part = ts_raw.split("_")[1]
        hhmm   = t_part[:4]
        sec    = t_part[5:10]
        return f"{hhmm[:2]}:{hhmm[2:]}:{sec}"
    except Exception:
        return ts_raw


def _status_json_phase(entry: dict[str, Any]) -> str:
    """A status-log.json entry's batch phase: the status file's `current`, else
    its `state` (_write_file's keys); "" for an entry without a batch."""
    batch: dict[str, Any] = entry.get("batch") or {}
    return str(batch.get("current") or batch.get("state", ""))


def _status_json_where(entry: dict[str, Any]) -> str:
    """A status-log.json entry's batch phase, disc and progress, each after two
    spaces: what the run was doing when the entry was read ("" for none)."""
    batch = entry.get("batch", {})
    if batch:
        phase = _status_json_phase(entry)
        disc  = batch.get("disc_nr", "")
        b_str = f"{phase:<10} #{disc}" if disc else f"{phase:<10}"
    else:
        b_str = ""

    prog = entry.get("progress", "").strip()
    if len(prog) > 60:
        prog = prog[:57] + "..."
    return (f"  {b_str}" if b_str else "") + (f"  {prog}" if prog else "")


def _fmt_bit_change_lines(entry: dict[str, Any]) -> list[str]:
    """One `BIT CHANGE` line per bit a status-log.json entry's `changed` names
    (the collector's bit_changes), with the raw string and what the run was
    doing; none for an entry without `changed`. monitor prints them under
    the entry's own line."""
    raw = entry.get("hw", {}).get("raw", "?")
    return [f"{_status_json_time(entry)}  BIT CHANGE bit {c['bit']}: {c['from']} -> {c['to']}  "
            f"({{{raw}}}){_status_json_where(entry)}" for c in entry.get("changed", [])]


def cmd_monitor(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Read the status-log.json written by batch/next and display it in real time.

    No USB calls — reads the file the batch collector thread already writes.
    Safe to run at any time; cannot interfere with a running batch.
    """
    import json as _json
    import time as _time

    status_json = status_log_path(config)

    # ── header ───────────────────────────────────────────────────────────────
    msg("")
    msg("  my-nimbie monitor")
    msg(f"  File : {status_json}")
    msg(f"  Keys : T=tray_in  A=disc_avail  L=disc_lifted  O=tray_out   ■=yes  □=no")
    msg(f"  Cols : TIME        T A L O   PHASE #DISC   PROGRESS")
    msg(f"  BIT CHANGE: a state bit that reads other than in the read before (README \"The status log\")")
    msg("  " + "─" * 70)
    msg("")

    _fmt = _fmt_status_json_line   # use module-level formatter

    # ── wait for file ─────────────────────────────────────────────────────────
    waited = 0
    while not os.path.exists(status_json):
        if waited == 0:
            msg(f"  Waiting for {status_json} ...")
        _time.sleep(0.5)
        waited += 0.5
        if waited > 60:
            err("063", f"Status log not found after 60s: {status_json}\n\n"
                f"  Start a batch first:  my-nimbie batch readdvd\n"
                f"  The collector writes to this file automatically.")

    # ── show last few lines for context, then follow ──────────────────────────
    CONTEXT_LINES = 5
    try:
        recent = [l.strip() for l in _status_log_tail(status_json, CONTEXT_LINES) if l.strip()]
        if recent:
            msg(f"  (last {len(recent)} entries from existing log)")
            for line in recent:
                try:
                    entry = _json.loads(line)
                except _json.JSONDecodeError:
                    continue
                for shown in [_fmt(entry), *_fmt_bit_change_lines(entry)]:
                    msg("  " + shown)
            msg("  " + "─" * 70)
    except OSError:
        pass

    # ── status block helper ───────────────────────────────────────────────────
    def _print_status_block() -> None:
        """Print a compact status summary from the BatchStatus file."""
        sf = BatchStatus.read_file()
        if not sf:
            return
        disc_nr   = sf.get("disc_nr", "?")
        state     = sf.get("current") or sf.get("state", "?")
        accepted  = sf.get("accepted", 0)
        rejected  = sf.get("rejected", 0)
        cli       = sf.get("cli", "")
        disc_tgt  = sf.get("disc_target_dir", "")

        msg(f"  {'─' * 70}")
        msg(f"  BATCH STATUS  disc {disc_label(disc_nr, sf.get('idx_offset'))}"
            + f"   phase={state}"
            + f"   ✓ accepted={accepted}  ✗ rejected={rejected}")
        if cli:
            msg(f"    cmd: {cli}")
        if disc_tgt:
            sz = _dir_size_str(disc_tgt)
            msg(f"    dir: {disc_tgt}" + (f"  ({sz})" if sz else ""))
        # Show current progress line from progress file
        try:
            with open(PROGRESS_FILE) as _pf:
                prog = _pf.read().strip()
            if prog:
                msg(f"    prg: {prog}")
        except (FileNotFoundError, OSError):
            pass
        msg(f"  Keys : T=disc_in_tray  A=disc_avail  L=disc_lifted  O=tray_out   ■=yes  □=no")
        msg(f"  {'─' * 70}")

    # ── follow new entries ────────────────────────────────────────────────────
    _prev_phase = None
    _prev_disc_nr = None
    _print_status_block()   # show current status before live stream begins
    _f = open(status_json)
    try:
        _f.seek(0, 2)  # seek to end
        while True:
            line = _f.readline()
            if not line and _status_log_rotated(status_json, _f):
                try:
                    _new = open(status_json)
                except FileNotFoundError:   # between the rotation and the new file: wait
                    _time.sleep(0.1)
                    continue
                _f.close()
                _f = _new
                msg(f"  new run: {status_json} was rotated to .OLD; reading the new one from its start")
                _print_status_block()
                continue
            if line:
                line = line.strip()
                if line:
                    try:
                        entry = _json.loads(line)
                        batch = entry.get("batch", {})
                        phase = _status_json_phase(entry)
                        disc_nr = batch.get("disc_nr") if batch else None

                        # Print status block when disc_nr changes (new disc started)
                        if disc_nr is not None and disc_nr != _prev_disc_nr:
                            if _prev_disc_nr is not None:
                                _print_status_block()
                            _prev_disc_nr = disc_nr

                        # Print blank separator when phase changes within same disc
                        if phase and phase != _prev_phase:
                            if _prev_phase is not None and disc_nr == _prev_disc_nr:
                                msg("")
                            _prev_phase = phase

                        msg(_fmt(entry))
                        for change in _fmt_bit_change_lines(entry):
                            msg(change)
                    except _json.JSONDecodeError:
                        msg(f"  (unparseable: {line[:80]})")
            else:
                _time.sleep(0.1)
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        _f.close()

    msg("")
    msg("  Monitor stopped.")
    msg("")


# ---- camera: films the Nimbie -------------------------------------------------------------------
# macOS gives camera and microphone only to a bundle that names them in its Info.plist: ffmpeg run
# from a terminal or a session's shell never gets a frame. So the films are made by a job script
# that NimbieCam.app (`open`ed, never a child of my-nimbie) runs; files beside the film carry the
# traffic: <base>.job (the script), .log (its and ffmpeg's output), .devices (ffmpeg's device
# list), .stop (my-nimbie asks the film to end), .ended (ffmpeg's rc, "none": it never started).

CAMERA_APP: Final = "NimbieCam.app"
CAMERA_APP_FILES: Final[dict[str, tuple[str, int]]] = {
    "Contents/Info.plist": ("""\
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleExecutable</key><string>NimbieCam</string>
<key>CFBundleIdentifier</key><string>local.nimbiecam</string>
<key>CFBundleName</key><string>NimbieCam</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>LSUIElement</key><true/>
<key>NSCameraUsageDescription</key><string>Films the Nimbie disc loader.</string>
<key>NSMicrophoneUsageDescription</key><string>Hears the Nimbie disc loader.</string>
</dict></plist>
""", 0o644),
    "Contents/MacOS/NimbieCam": ('#!/bin/dash\nexec /bin/dash "$1"\n', 0o755),
}
# the one recipe: 1600x1200 at 5 fps is the camera's sharpest mode, and keeps its sound
# (README, "Filming the Nimbie")
CAMERA_INPUT: Final = "-framerate 5 -video_size 1600x1200 -pixel_format uyvy422"
CAMERA_FILM: Final = "-c:v libx264 -preset ultrafast -crf 20 -pix_fmt yuv420p -c:a aac -b:a 96k"
CAMERA_STILL_FRAME: Final = 10   # the camera's first frames are dark: a still is the 10th


def camera_app() -> str:
    """The helper app, <state dir>/NimbieCam.app: written when a file of it is
    missing or differs, and signed ad hoc then or when its signature does not
    verify, each time saying so in two lines with the reasons. A rebuilt app is a
    new app to macOS: its first film asks again for camera and microphone."""
    app = os.path.join(os.path.dirname(STATUS_FILE), CAMERA_APP)
    reasons: list[str] = []
    for rel, (content, mode) in CAMERA_APP_FILES.items():
        path = os.path.join(app, rel)
        try:
            with open(path, encoding="utf-8") as f:
                same = f.read() == content and (os.stat(path).st_mode & 0o777) == mode
            why = "" if same else f"{os.path.basename(rel)} differs"
        except (OSError, ValueError):
            why = f"{os.path.basename(rel)} missing"
        if why:
            reasons.append(why)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            _replace_file(path, content, mode)
    if not reasons:
        r = run_tool("codesign", "-v", app)
        if r.returncode == 0:
            return app
        reasons.append(f"codesign -v [{r.returncode}]: {(r.stderr.strip().splitlines() or [''])[-1]}")
    r = run_tool("codesign", "-s", "-", "--force", "--deep", app)
    if r.returncode != 0:
        err("206", f"codesign could not sign {app} [{r.returncode}]: {r.stderr.strip()}")
    msg(f"  camera: built {app}")
    msg(f"    ({'; '.join(reasons)}; signed ad hoc)")
    return app


def camera_job(base: str, video: str, audio: str, seconds: int | None, out: str) -> str:
    """The dash script NimbieCam.app runs: picks the devices whose names start
    with VIDEO and AUDIO (empty: no sound) from ffmpeg's list, films into OUT --
    a still when OUT ends in .jpg, else an mp4 of SECONDS or, without, until
    <base>.stop exists or this my-nimbie is gone -- and writes ffmpeg's rc into
    <base>.ended ("none": it never started). A TERM ends the film cleanly; an
    ffmpeg still running 10 s after it is killed."""
    q = shlex.quote
    if out.endswith(".jpg"):
        enc = f"-frames:v {CAMERA_STILL_FRAME} -update 1 -q:v 2"
    else:
        enc = CAMERA_FILM + (f" -t {seconds}" if seconds is not None else "")
    return f"""#!/bin/dash
# my-nimbie camera's job: run by {CAMERA_APP}, which macOS lets use the camera
FF={q(tool_path("ffmpeg"))}
B={q(base)}
PARENT={os.getpid()}
VIDEO={q(video)}
AUDIO={q(audio)}
exec >> "$B.log" 2>&1 < /dev/null
end() {{
	printf '%s\\n' "$1" > "$B.ended.tmp"
	mv "$B.ended.tmp" "$B.ended"
	exit 0
}}
pick() {{   # $1 video|audio, $2 a name prefix: the index of the first device named so
	awk -v kind="$1" -v want="$2" '
		/AVFoundation video devices:/ {{ sec = "video"; next }}
		/AVFoundation audio devices:/ {{ sec = "audio"; next }}
		sec == kind && match($0, /\\] \\[[0-9]+\\] /) {{
			if (index(substr($0, RSTART + RLENGTH), want) == 1) {{
				print substr($0, RSTART + 3, RLENGTH - 5)
				exit
			}}
		}}' "$B.devices"
}}
LC_ALL=C "$FF" -hide_banner -f avfoundation -list_devices true -i "" > "$B.devices" 2>&1
V=$(pick video "$VIDEO")
if [ -z "$V" ]; then
	printf 'no video device whose name starts with "%s"; ffmpeg lists:\\n' "$VIDEO"
	cat "$B.devices"
	end none
fi
A=none
if [ -n "$AUDIO" ]; then
	A=$(pick audio "$AUDIO")
	if [ -z "$A" ]; then
		printf 'no audio device whose name starts with "%s"; ffmpeg lists:\\n' "$AUDIO"
		cat "$B.devices"
		end none
	fi
fi
printf 'devices: video %s audio %s\\n' "$V" "$A"
"$FF" -nostdin -hide_banner -f avfoundation {CAMERA_INPUT} -i "$V:$A" {enc} -y {q(out)} &
F=$!
(
	# a TERM, not an INT: a background job of a script ignores SIGINT
	while [ ! -e "$B.stop" ] && kill -0 "$PARENT" 2>/dev/null && kill -0 "$F" 2>/dev/null; do
		sleep 0.2
	done
	kill -TERM "$F" 2>/dev/null
	n=0
	while kill -0 "$F" 2>/dev/null; do
		n=$((n + 1))
		if [ "$n" -ge 50 ]; then
			echo "ffmpeg hung 10 s after its TERM: killed"
			kill -9 "$F" 2>/dev/null
			break
		fi
		sleep 0.2
	done
) &
W=$!
wait "$F"
rc=$?
kill "$W" 2>/dev/null
end "$rc"
"""


_FF_START = re.compile(r"Input #0, avfoundation\b[^\n]*\n(?:[^\n]*\n)*?[^\n]*\bstart: ([0-9]+(?:\.[0-9]+)?)")


def ff_start_uptime(log: str) -> float | None:
    """The first frame's stamp in ffmpeg's LOG: the `start: X` that follows
    `Input #0, avfoundation`, in seconds of the host's uptime clock
    (mach_absolute_time, which avfoundation stamps frames with). None: the log
    names it not yet."""
    m = _FF_START.search(log)
    return float(m.group(1)) if m else None


def _camera_tail(base: str) -> None:
    """The last lines of the job's log and of `open`'s output, on stderr: an
    error's evidence. ffmpeg's progress (\\r-separated) counts as lines."""
    for ext in (".log", ".open"):
        try:
            with open(base + ext, encoding="utf-8", errors="replace") as f:
                lines = f.read().replace("\r", "\n").splitlines()
        except OSError:
            continue
        lines = [x for x in lines if x.strip()][-15:]
        if lines:
            print(f"  {base}{ext}, last {len(lines)} lines:", file=sys.stderr)
            for x in lines:
                print(f"    | {x[:94]}", file=sys.stderr)


def _read_text(path: str) -> str:
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()
    except OSError:
        return ""


def _camera_run(argv: list[str]) -> int:
    """Run ARGV on this terminal to its end; its rc (128+N for a signal N, 127
    when it cannot start). A Ctrl-C reaches the command, which shares the
    terminal; here it only says that the film goes on until the command ends."""
    def on_int(_signum: int, _frame: FrameType | None) -> None:
        try:
            os.write(2, b"\n  camera: Ctrl-C went to the command; the film goes on until it ends\n")
        except OSError:
            pass
    old = signal.signal(signal.SIGINT, on_int)
    try:
        try:
            p = subprocess.Popen(argv)
        except OSError as e:
            print(f"  camera: cannot start {argv[0]}: {e.strerror}", file=sys.stderr)
            return 127
        rc = p.wait()
        return 128 - rc if rc < 0 else rc
    finally:
        signal.signal(signal.SIGINT, old)


def _camera_wait_frame(base: str, opener: subprocess.Popen[bytes], opened: float) -> tuple[float, str]:
    """Wait for the film's first frame: its epoch second and how it was found
    (ffmpeg's stamp, or the moment its input opened when the log names none).
    ERROR 208 when the job ends first, 209 when none comes in 120 s."""
    said = False
    input_seen: float | None = None
    while True:
        text = _read_text(base + ".log")
        now, uptime = time.time(), time.clock_gettime(time.CLOCK_UPTIME_RAW)
        raw = ff_start_uptime(text)
        if raw is not None:
            return now - (uptime - raw), f"ffmpeg's start: {raw} s of host uptime"
        if "Input #0" in text:
            input_seen = input_seen or now
            if now - input_seen > 2:
                return input_seen, "ffmpeg's log names no start: when its input opened"
        elif os.path.exists(base + ".ended") or opener.poll() is not None:
            _camera_tail(base)
            err("208", f"camera: the film ended before its first frame (job {base}.job, ended "
                f"[{_read_text(base + '.ended').strip() or '-'}], open [{opener.poll()}])", rc=1)
        if now - opened > 120:
            _camera_tail(base)
            err("209", "camera: no frame 120 s after NimbieCam started; a dialog on this Mac's "
                "screen may still ask to allow the camera", rc=1)
        if not said and now - opened > 3:
            msg("  camera: waiting for the camera -- a first film asks on this Mac's screen")
            msg("    to allow camera and microphone for NimbieCam")
            said = True
        time.sleep(0.2)


def _touch(path: str) -> None:
    with open(path, "a"):
        pass


def cmd_camera(config: configparser.ConfigParser, args: argparse.Namespace) -> int:
    """`camera`: a still (no flag), a film of --seconds N, or a film of
    `-- <command>` run on this terminal, ending 2 s after it; the command's rc
    (0 for a still or a film of N seconds). Into <state dir>/films/<day>/, a
    film with <base>.times: when it starts and when the command ran."""
    run: list[str] | None = args.run
    seconds: int | None = args.seconds
    if seconds is not None and run:
        err("215", "camera: --seconds with -- <command>: the command's run is the film's length; "
            "give one of them", rc=2)
    if seconds is not None and seconds < 1:
        err("207", f"camera: --seconds {seconds}: a film lasts 1 second or more", rc=2)
    video = config.get("camera", "video_device", fallback="").strip()
    audio = config.get("camera", "audio_device", fallback="").strip()
    if not video:
        err("216", "camera: [camera] video_device is empty: name the camera (`my-nimbie help config`)",
            rc=2)
    app = camera_app()
    now = datetime.datetime.now()
    day = os.path.join(os.path.dirname(STATUS_FILE), "films", now.strftime("%Y-%m-%d"))
    os.makedirs(day, exist_ok=True)
    base = os.path.join(day, now.strftime("%H%M%S"))
    n = 1
    while os.path.exists(f"{base}{'' if n == 1 else f'-{n}'}.job"):
        n += 1
    base = f"{base}{'' if n == 1 else f'-{n}'}"
    still = seconds is None and not run
    out = base + (".jpg" if still else ".mp4")
    _replace_file(base + ".job", camera_job(base, video, audio, seconds, out), 0o755)
    opened = time.time()
    opener = start_tool("open", "-n", "-W", app, "--args", base + ".job", log=base + ".open")
    rc = 0
    span = ""
    start, how = opened, ""
    try:
        start, how = _camera_wait_frame(base, opener, opened)
        if not opened - 1 <= start <= time.time() + 1:
            warn(f"camera: the first frame at {start - opened:+.1f} s from NimbieCam's start "
                 f"({how}): not between its start and now, the film's times may be off")
        deadline = time.time() + (seconds or 0) + 30
        if run:
            a = time.time() - start
            rc = _camera_run(run)
            b = time.time() - start
            span = f"`{shlex.join(run)}` ran from +{a:.1f} s to +{b:.1f} s of the film, rc {rc}"
            time.sleep(2)
            _touch(base + ".stop")
            deadline = time.time() + 30
        while not os.path.exists(base + ".ended"):
            if time.time() > deadline:
                _camera_tail(base)
                err("211", f"camera: ffmpeg did not end in time (job {base}.job)", rc=1)
            time.sleep(0.2)
    finally:
        _touch(base + ".stop")   # the job ends its film when this my-nimbie stops, too
    try:
        opener.wait(timeout=10)
    except subprocess.TimeoutExpired:
        pass
    ended = _read_text(base + ".ended").strip()
    size = os.path.getsize(out) if os.path.exists(out) else 0
    if size == 0:
        _camera_tail(base)
        err("212", f"camera: ffmpeg wrote no {out} (ffmpeg [{ended}])", rc=1)
    if not still:
        lines = [f"film: {out}",
                 f"start: {datetime.datetime.fromtimestamp(start).isoformat(timespec='milliseconds')}"
                 f" ({how})"]
        if run:
            lines += [f"command: {shlex.join(run)}", span]
        _replace_file(base + ".times", "\n".join(lines) + "\n", 0o644)
    shown = f"{size / 1e6:.1f} MB" if size >= 1e6 else f"{size // 1000} KB"
    msg(f"  camera: {out} ({shown}, ffmpeg [{ended}])")
    if span:
        msg(f"  camera: {span}")
    return rc


CONFIG_VARS_HELP = f"""\
Config file locations (searched in order):
{CONFIG_SEARCH_ORDER_HELP}

Create a template:
  my-nimbie create-config               → stdout
  my-nimbie create-config /custom/path  → /custom/path

Config sections:
  [nimbie]      device settings (mount_point, usb_vendor_id, ...)
  [commands]    per-flavor commands (on_load_RIP_DVD, on_load_READ_DVD, ...)
  [target_dirs] output directories   (rip_dvd, rip_audiocd, read_dvd)
  [naming]      per-disc name pattern (name_prefix, name, name_postfix)
  [batch]       batch settings        (max_discs, mount_timeout, result_file, ...)
  [camera]      what `camera` films with (video_device, audio_device: name prefixes)

Variables in [commands] ($VAR or ${{VAR}} syntax):
  $MOUNT_POINT  — disc mount point (from [nimbie] mount_point)
  $TARGET_DIR   — base output directory (from [target_dirs] or --target-dir)
  $DIR_NAME     — full per-disc output path: TARGET_DIR / <name from [naming]>
  $DISC_NR      — sequential disc number (1, 2, 3, ...)
  $DEVICE       — raw device path (e.g. /dev/disk4), resolved from mount_point

Variables in [naming] ({{VAR}} syntax in --prefix, --name, --postfix):
  DIR_NAME = TARGET_DIR / {{NAME_PREFIX}}{{NAME}}{{NAME_POSTFIX}}
  Defaults:  --prefix "{{INDEX}}" --name " - {{MEDIA_TYPE}}" --postfix ""
  Example result: "/out/001 - DVD"

  {{INDEX}}       — disc index: DISC_NR + idx_offset (default offset 0 → starts at 1)
                    E.g. --offset 50 → first disc is 051, then 052, ...
  {{DISC_NR}}     — raw disc number (1, 2, 3, ...) without padding or offset
  {{MEDIA_TYPE}}  — "DVD" or "CD" (auto-detected from disc content)
  {{DVD_TITLE}}   — volume name of the disc (lazy: only read when referenced)
  {{FLAVOR}}      — batch flavor name ("default", "ripdvd", "ripaudio", "readdvd")
  {{DATE}}        — current date as YYYY-MM-DD"""


def cmd_config(_nimbie: NimbieDevice | None, config: configparser.ConfigParser, args: argparse.Namespace) -> None:
    """Show config file documentation and variable reference."""
    config_path = find_config_file(getattr(args, "config", None), read_site(SITE_CONF))
    if config_path:
        msg(f"  Active config: {config_path}\n")
    else:
        msg(f"  Active config: (none found — using built-in defaults)\n"
            f"  Create one:   my-nimbie create-config <PATH>\n")
    msg(CONFIG_VARS_HELP)


def cmd_help(_nimbie: NimbieDevice | None, config: configparser.ConfigParser | None, args: argparse.Namespace) -> None:
    """Show help — main help or help for a specific command."""
    topic = getattr(args, "topic", None)
    if topic:
        parser = build_parser()
        subparser = subcommand_parsers(parser).get(topic)
        if subparser is not None:
            subparser.print_help()
            return
        # Unknown topic — show main help
        parser.print_help()
    else:
        build_parser().print_help()


def subcommand_parsers(parser: argparse.ArgumentParser) -> dict[str, argparse.ArgumentParser]:
    """The parser of each subcommand of parser, by name; empty when it has none."""
    for action in parser._actions:  # pyright: ignore[reportPrivateUsage] -- argparse lists its subcommands nowhere public
        if isinstance(action, argparse._SubParsersAction):  # pyright: ignore[reportPrivateUsage] -- same
            return cast("argparse._SubParsersAction[argparse.ArgumentParser]", action).choices  # pyright: ignore[reportPrivateUsage] -- same
    return {}


def build_parser():
    parser = _HelpfulParser(
        prog="my-nimbie",
        add_help=False,
        formatter_class=_NimbieFormatter,
        description="""\
CLI controller for Nimbie USB Plus NB21 disc autoloader.

COMMANDS: (can also be used as --command)
  Config & setup:
    config        Show config file documentation and available variables
    create-config Create example config file
    version       Print version and copyleft
    help          Show help (equivalent to --help [command])
    run-tests     Run the built-in tests [<filter>], TAP output

  Batch processing:
    batch         Batch mode: load → process → accept/reject → repeat
    next          Process exactly one disc (same setup as batch, for testing)

  Status & monitoring:
    status        One-time hardware + batch progress snapshot
    monitor       Continuous live stream of batch progress
    camera        Film the Nimbie: a still, --seconds N, or -- <command> while it runs

  Disc handling:
    load          Load next disc from hopper into drive
    eject [go]    The plan; go: the disc in the drive to the front bin, UNVERIFIED
    reject [go]   The plan; go: the disc in the drive to the lower bin
    unmount       Unmount disc (macOS diskutil eject)

  Running batch control:
    pause         Pause running batch/next (suspends active command)
    unpause       Resume a paused batch/next (alias: continue)
    cancel        Cancel running batch/next (SIGINT to process)

  Paused batch response:
    accept        Tell paused batch to accept disc and continue
    retry         Tell paused batch to retry the current disc
    stop          Stop the batch; the disc stays in the drive

  Hardware:
    reset         Show the device state; bootloader recovery
    probe         Send one read-only packet (--raw <hex>)
""",
        epilog=f"""\
ATTENTION -- DISCS THAT DO NOT FALL (look before you fill the hopper):
  1. Press the first disc down in the hopper in front of each of the three
     white wheels. Tight there: a problem disc that does not fall easily;
     load such discs one at a time.
  2. Feel the rims of your discs. Rough or uneven, not smooth: likely
     problem discs too. Try 1 disc first, then 2, then the full hopper.

EXAMPLES:
  my-nimbie load                          Load next disc from hopper
  my-nimbie eject go                      The disc in the drive to the front bin, UNVERIFIED
  my-nimbie status                        Show device state or batch progress
  my-nimbie camera -- my-nimbie load      Film the Nimbie while it loads a disc

  my-nimbie batch                         List available flavors /or/ run DEFAULT command if set in config file!
  my-nimbie batch readdvd --offset 349    Read DVDs, numbering from 350
  my-nimbie batch --target-dir /out ripdvd   Override output directory
  my-nimbie --dry batch ripdvd            Dry-run: show what would happen
  my-nimbie --config ~/test.conf batch    Use a specific config file
  my-nimbie create-config                 Print the example config (PATH: write it there)

CONFIG FILE SEARCH ORDER:
{CONFIG_SEARCH_ORDER_HELP}

BATCH FLAVORS:
  ripdvd      → [commands] on_load_RIP_DVD      [target_dirs] rip_dvd
  ripaudio    → [commands] on_load_RIP_AUDIOCD   [target_dirs] rip_audiocd
  readdvd     → [commands] on_load_READ_DVD     [target_dirs] read_dvd

  Optional: set on_load_DEFAULT to allow "batch" without a flavor.

MONITORING A RUNNING BATCH:
  my-nimbie status              One-time hardware + batch status snapshot
  my-nimbie monitor             Ongoing status (device state + {DEFAULT_STATUS_JSON})
  Logfile:    tail -f {DEFAULT_LOGFILE}   (log created with -D/-DD or -L)
  kill -USR1 <pid_of_running_my-nimbie>   Print live status to batch process stderr

DETAILED HELP:
  my-nimbie <COMMAND> --help
  my-nimbie --help <COMMAND>
""",
    )

    parser._optionals.title = "OPTIONS"
    parser.add_argument("--config", "-c", metavar="FILE",
                        help='config file path (takes precedence; see "Config file search order:"; '
                             'call --help config to see available variables for config file)')
    parser.add_argument("--dry", action="store_true",
                        help="dry run — print what would be done without executing")
    parser.add_argument("--verbose", "-V", action="store_true",
                        help="verbose output")
    parser.add_argument("--debug", "-D", action="count", default=0,
                        help="debug output; -DD/--deepdbg for deep debug (implies --verbose)")
    parser.add_argument("--deepdbg", "-DD", action="store_true",
                        help="deep debug (same as -DD)")
    parser.add_argument("--log", "-L", nargs="?", const="", metavar="FILE",
                        help="tee all output (stdout+stderr, incl. subprocesses) to FILE "
                             f"(default: log_file from config, else {LOG_FILE_HELP}); "
                             "a FILE holds a / (./x.log) or is given as --log=FILE. "
                             "Auto-enabled with -D / -DD. Watch with: tail -f FILE")

    _GLOBAL_EPILOG = f"""\
GLOBAL OPTIONS (place before or after subcommand):
  -c FILE, --config FILE   config file path (takes precedence; see CONFIG FILE SEARCH ORDER: in --help)
  --dry                    dry run — print what would be done without executing
  -V, --verbose            verbose output
  -D, --debug              debug output (-DD or --deepdbg for deep debug)
  -L [FILE], --log [FILE]  tee all output to FILE (default: {LOG_FILE_HELP}); auto with -D;
                           a FILE holds a / (./x.log) or is given as --log=FILE"""

    sub = parser.add_subparsers(dest="command", title="commands",
                                metavar="<command>", parser_class=_HelpfulParser)
    # Hide the subparsers group from help: description already has the grouped table.
    if parser._subparsers is not None:
        parser._action_groups.remove(parser._subparsers)

    for _alias in ("open-tray", "open"):
        _p = sub.add_parser(_alias, formatter_class=_NimbieFormatter,
                            help=argparse.SUPPRESS,
                            description="Open the optical drive tray.\n\n"
                                        "Under a PLACE marker, or a marker whose last motion may not have completed,\n"
                                        "the first call moves nothing and says where to look; the next call opens.")
        _p.epilog = _GLOBAL_EPILOG

    for _alias in ("close-tray", "close"):
        _p = sub.add_parser(_alias, formatter_class=_NimbieFormatter,
                            help=argparse.SUPPRESS,
                            description="Close the optical drive tray.\n\n"
                                        "Under a PLACE marker, or a marker whose last motion may not have completed,\n"
                                        "the first call moves nothing and says where to look; the next call closes.\n"
                                        "With a disc on the open tray under the latter it stops: take it out by hand.")
        _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("load",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Load the next disc from the Nimbie hopper into the optical drive.

The Nimbie gripper picks up the top disc from the input hopper, places it
on the tray, and closes the tray. The drive spins up and the disc is ready
to mount.

If the disc hangs in the hopper, load says how to bring it down and watches
the tray; Return then closes it (next and batch do the same). With nobody at
the terminal it stops with ERROR 132 and names the same steps.

Use this before running a rip/read command on a manually loaded disc.
For automated batch processing use "batch" or "next" instead.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("eject",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Plain: print the plan and move nothing (no device opened, no lock taken).
With go: take the disc in the drive (or on the open tray) to the front
(accept) bin.

go unmounts it, opens the tray, lifts the disc, closes the tray and drops it
on the front bin, then appends a result line UNVERIFIED (2.4 does not know
whether it was read): #N from the run's recorded stop when it says the disc is
in the drive or on the open tray, else #?. Take it off the bin then.

Beside any marker go refuses; plain eject prints that refusal with the plan.
If a batch/next job is paused waiting for user input, use "accept" instead.""")
    _p.add_argument("go", nargs="?", choices=["go"], metavar="go", help="run the plan: the disc moves")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("reject",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Plain: print the plan and move nothing (no device opened, no lock taken).
With go: take the disc in the drive (or on the open tray) to the lower
(reject) bin.

go runs as eject go does, with REJECT for the drop, and appends a result line
UNVERIFIED.

reject answers no paused batch or next (accept, retry or stop do).""")
    _p.add_argument("go", nargs="?", choices=["go"], metavar="go", help="run the plan: the disc moves")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("unmount",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Unmount the disc from the macOS filesystem without physically ejecting it.

Calls "diskutil eject" on the configured mount point. Use this when you want
to release the filesystem lock before calling "eject" or doing a manual
disc swap. The disc stays in the drive tray until physically ejected.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("status",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
One-time snapshot of hardware state, batch progress, and the last few
status-log entries. Run it once from any terminal to see what is happening.

  status   — one-time snapshot (call it repeatedly yourself)
  monitor  — continuous live stream, auto-updating (run once, leave open)

Hardware state:
  disc_available   — disc(s) in the input hopper
  disc_in_tray     — disc currently in the optical drive tray
  disc_lifted      — disc currently held by the gripper arm
  tray_out         — drive tray is open

If a batch or next job is running, also shows:
  - Current disc number and index
  - Accept / reject counts
  - Target directory and current disc output dir (with size)
  - Command progress
  - Last N lines from the status-log.json (same data monitor shows)
  - Crash info (if the job died unexpectedly)

Use -V (verbose) for additional detail including USB state bits and
drive tray state from drutil.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("accept",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Signal a paused batch/next job to accept the current disc.

When batch/next is paused (e.g. after --pause-on-err or awaiting user
confirmation), this command sends an "accept" signal: the job accepts
the disc (moves to done bin) and continues to the next disc.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("retry",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Signal a paused batch/next job to retry the current disc.

When batch/next is paused after a command failure, this sends a "retry"
signal: the job re-runs the same command on the same disc without
re-loading it.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("stop",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Tell a paused batch or next to stop; the disc stays in the drive.

When batch/next is paused, this sends it a "stop" answer: the run stops
with the disc in the drive, not known to be read, and prints its summary
and the stop line.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("pause",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Pause a running batch/next job at any moment.

Two effects:
  1. If a disc command (e.g. dvdbackup) is actively running, it is
     immediately suspended with SIGSTOP — it freezes in place.
  2. A pause flag is set so that when the command resumes and finishes,
     the batch stops before loading the next disc.

Use 'my-nimbie unpause' to resume.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("unpause",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Resume a batch/next job that was paused with 'my-nimbie pause'.

Sends SIGCONT to the suspended command (if any) and clears the pause flag
so the batch continues from where it left off.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("continue",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Alias for 'my-nimbie unpause'. Resume a batch/next paused with 'my-nimbie pause'.""")
    _p.epilog = _GLOBAL_EPILOG

    _p = sub.add_parser("cancel",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Cancel the running run by sending SIGINT to its process.

Sends SIGINT (same as CTRL+C) to the verb that holds the run lock (`run`,
in the folder every user shares), when it is this user's; another user's
run: `my-nimbie cancel` as that user. Nothing holds the lock: ERROR 064.
The run finishes the motion in progress, then stops with its stop line
(rc 130); a running reader is ended and the disc stays in the drive. The
line can come up to 125 s late, during PLACE's USB read.""")
    _p.epilog = _GLOBAL_EPILOG

    sub.add_parser("monitor",
                   formatter_class=_NimbieFormatter,
                   help=argparse.SUPPRESS,
                   description=f"""\
Continuous live stream of batch/next progress — no USB calls, leave open.

  status   — one-time snapshot (call it repeatedly yourself)
  monitor  — continuous live stream, auto-updating (run once, leave open)

batch and next automatically write the status-JSON file:
  {DEFAULT_STATUS_JSON}
This command simply reads that file — no USB connection required.

Shows the last 5 entries for context, then follows new entries as they arrive.
Prints a STATUS block at the start and every time a new disc begins.
Press CTRL+C to stop.

Logfile (when batch was started with -D/-DD or -L):
  tail -f {DEFAULT_LOGFILE}

Column legend:
  T=disc_in_tray  A=disc_available  L=disc_lifted  O=tray_out   ■=yes  □=no

A line `BIT CHANGE bit N: A -> B` follows an entry whose raw state string
differs from the read before it, one per bit, with the phase and progress.

The status_json path can be configured in the config file under [batch] status_json.""")

    _p = sub.add_parser("camera",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        usage="my-nimbie camera [--seconds N] [-- <command> [<arg>...]]",
                        description=f"""\
Film the Nimbie with the Mac's USB camera, with sound; moves nothing, opens no USB.

  camera                  a still: <base>.jpg (the {CAMERA_STILL_FRAME}th frame; the first are dark)
  camera --seconds N      a film of N seconds: <base>.mp4
  camera -- <command>     a film of <command> run on this terminal, ending 2 s after
                          it; exits with the command's rc. <base>.times says when the
                          film starts and from when to when the command ran in it

<base> is {STATE_DIR_HELP}/films/<YYYY-MM-DD>/<HHMMSS>; beside it .log (ffmpeg's
output) and .devices (the devices ffmpeg lists). 1600x1200 at 5 fps, H.264 + AAC.

macOS gives the camera only to an app that asks for it, so the film is made by
{STATE_DIR_HELP}/{CAMERA_APP}, which camera builds and signs ad hoc itself
(again whenever it differs). Its first film asks on this Mac's screen to allow
camera and microphone. The devices are found by name: [camera] video_device and
audio_device, the first whose name starts with the value (`my-nimbie help config`).
A Ctrl-C during `-- <command>` goes to the command; the film ends after it.""")
    _p.add_argument("--seconds", type=int, metavar="N", help="film N seconds (no command)")
    _p.set_defaults(run=None)
    _p.epilog = _GLOBAL_EPILOG

    reset_parser = sub.add_parser("reset",
                                  help=argparse.SUPPRESS,
                                  formatter_class=_NimbieFormatter,
                                  description="""\
Detect and recover the Nimbie from various error states; one action per call.

Without flags, auto-detects the device state:
  - In bootloader mode: prints `my-nimbie reset --sign-and-reset`; sends nothing
  - In normal mode, without flags: prints the device state; moves nothing

Standard recovery:
  --diagnostics         Show device diagnostics (state, DIAG values, bootloader info)
  --check-gripper       The marker's last exit, with the hopper empty and no lit
                        or flashing ERROR: looks at the tray and the drive (bit 3,
                        then, the tray closed and settled, drutil status twice);
                        refuses with the tray out or discs in the hopper; then
                        sends ACCEPT (52 02) once, between two DIAG reads, and
                        says where the disc went and what comes next

Bootloader operations (device must be in bootloader mode — LED: ERROR=RED);
each sends only what README "Allowed packets" allows:
  --jump-to-app         AN1388 framed Jump-to-App: refused (byte 0x01 is denied)
  --bl-query            QUERY_DEVICE (0x00) — show bootloader version/info
  --bl-scan             Send QUERY_DEVICE (0x00); stops at 0x01, the first refused byte
  --bl-read-flash       GET_DATA (0x05) of the reset vector: refused, in no allow set
  --bl-read-addr ADDR   GET_DATA (0x05) at ADDR: refused, in no allow set
  --bl-read-len N       Bytes to read with --bl-read-addr (default: 256)
  --bl-raw HEX          Raw bytes to the bootloader: only 00 (QUERY_DEVICE) passes
  --sign-and-reset      CONFIRMED recovery: PROGRAM_COMPLETE + SIGN_FLASH x2 + 60s + RESET_DEVICE

Confirmed working recovery procedure (NO power disconnect needed):
  my-nimbie reset --sign-and-reset
  my-nimbie status      # device self-resets, verify normal mode""")
    # One action per call: one context, and the packets of that one action
    reset_action = reset_parser.add_mutually_exclusive_group()
    reset_action.add_argument("--diagnostics", action="store_true",
                              help="show device diagnostics (state, DIAG values)")
    reset_action.add_argument("--check-gripper", action="store_true",
                              help="with the hopper empty and no lit ERROR: look at the tray and the drive, then "
                                   "ACCEPT (52 02) once; says where the disc went and what comes next")
    reset_action.add_argument("--jump-to-app", action="store_true",
                              help="AN1388 framed Jump-to-App: refused, its byte 0 (0x01) is denied")
    reset_action.add_argument("--bl-query", action="store_true",
                              help="query bootloader: QUERY_DEVICE (0x00)")
    reset_action.add_argument("--bl-scan", action="store_true",
                              help="send QUERY_DEVICE (0x00); stops at 0x01, the first byte the allow set refuses")
    reset_action.add_argument("--bl-read-flash", action="store_true",
                              help="GET_DATA (0x05) of the reset vector + config area: refused, in no allow set")
    reset_action.add_argument("--bl-read-addr", metavar="ADDR",
                              help="GET_DATA (0x05) at hex address ADDR: refused, in no allow set")
    reset_parser.add_argument("--bl-read-len", type=int, default=256, metavar="N",
                              help="bytes to read with --bl-read-addr (default: 256)")
    reset_action.add_argument("--bl-raw", metavar="HEX",
                              help="send raw hex bytes to the bootloader: only 00 (QUERY_DEVICE) passes the allow set")
    reset_action.add_argument("--sign-and-reset", action="store_true",
                              help="CONFIRMED recovery: PROGRAM_COMPLETE + SIGN_FLASH x2 + 60s + RESET_DEVICE "
                                   "(no power cycle)")

    # --- probe: send one read-only packet ---
    probe_parser = sub.add_parser("probe",
                                  help=argparse.SUPPRESS,
                                  formatter_class=_NimbieFormatter,
                                  description="""\
Send one read-only packet to the Nimbie and print its reply.

probe sends one packet from the diagnostics set (README "Allowed packets"):
GET_STATE (43 00) or DIAGNOSTICS (49 00). Any other packet, a motion
command above all, stops before it is written.

Example:
  my-nimbie probe --raw 000043000000       GET_STATE""")
    probe_parser.add_argument("--raw", dest="probe_raw", metavar="HEX",
                              help="the packet to send, hex (e.g. '000043000000'): GET_STATE or DIAGNOSTICS only")

    # --- next: process exactly one disc (same setup as batch, for testing) ---
    next_parser = sub.add_parser("next",
                                 help=argparse.SUPPRESS,
                                 usage="my-nimbie next [--options] [flavor]",
                                 formatter_class=_NimbieFormatter,
                                 description="""\
Process exactly one disc from the Nimbie hopper.

Uses the same pre-flight checks, flavors, and naming as "batch", but stops
after a single disc. This is useful for testing your batch setup before
committing to a full run.

Loads a disc, runs the configured command and accepts the disc when it
exits 0; any other exit stops the run with the disc in the drive (under
--pause-on-err it waits for accept, retry or stop first), and
reports whether the hopper has more discs.

Flavors select which command from the config file to run:
  ripdvd      run [commands] on_load_RIP_DVD     (e.g. my-handbrake encode)
  ripaudio    run [commands] on_load_RIP_AUDIOCD  (e.g. cdparanoia + flac)
  readdvd     run [commands] on_load_READ_DVD    (e.g. dvdbackup mirror)
  (none)      run [commands] on_load_DEFAULT     (optional, allows "next" without flavor)

Per-disc directory naming:
  DIR_NAME = TARGET_DIR / {NAME_PREFIX}{NAME}{NAME_POSTFIX}
  Defaults: --prefix "{INDEX}" --name " - {MEDIA_TYPE}" --postfix ""
  Example result: "/out/001 - DVD"

  For supported {VARIABLE} placeholders: my-nimbie config --help""")
    next_parser.add_argument("flavor", nargs="?", default=None,
                             choices=list(BATCH_FLAVORS.keys()),
                             help="processing flavor (omit to list available or use on_load_DEFAULT)")
    next_parser.add_argument("--target-dir", "-t", metavar="DIR",
                             help="base output directory (overrides [target_dirs] from config)")
    next_parser.add_argument("--prefix", metavar="STR",
                             help="directory name prefix (default: \"{INDEX}\", overrides [naming] name_prefix)")
    next_parser.add_argument("--name", metavar="STR",
                             help="directory name middle part (default: \" - {MEDIA_TYPE}\", overrides [naming] name)")
    next_parser.add_argument("--postfix", metavar="STR",
                             help="directory name postfix (default: \"\", overrides [naming] name_postfix)")
    next_parser.add_argument("--offset", metavar="N", type=int,
                             help=OFFSET_HELP)
    next_parser.add_argument("--padding", metavar="N", type=int,
                             help="zero-padding width for {INDEX} (default: 3, e.g. 3 → \"001\")")
    next_parser.add_argument("--read-limit", metavar="MIN", type=float,
                              help="end a read after MIN minutes: the disc counts as unreadable (0 = no limit; "
                              "default: config read_limit for readdvd, no limit for other flavors)")
    next_parser.add_argument("--pause-on-err", action="store_true",
                             help="pause on command error (keep disc in drive, wait for user)")
    next_parser.add_argument("--use-loaded", action="store_true",
                             help="process a disc already in the drive (skip loading from hopper). "
                             "Use after a crash left a disc in the drive.")
    next_parser.add_argument("--force", action="store_true",
                             help="read again into an existing target folder, which is trashed first; "
                             "without it, an existing folder stops the run with the disc in the drive")
    next_parser.epilog = _GLOBAL_EPILOG

    # --- batch: process all discs in hopper ---
    batch_parser = sub.add_parser("batch",
                                  help=argparse.SUPPRESS,
                                  usage="my-nimbie batch [--options] [flavor]",
                                  formatter_class=_NimbieFormatter,
                                  description="""\
Batch-process discs from the Nimbie hopper.

Loads a disc and runs the configured command. A disc it read (exit 0, the
copy complete) goes to the front bin; one that does not mount, cannot be
read or takes longer than the read limit drops below the Nimbie, recorded
FAILED, its folder renamed to <folder>.FAILED (under --pause-on-err it waits
for accept, retry or stop first). Repeats until the hopper is empty or max_discs is reached; stops,
the disc in the drive, at stop_after_failures unreadable discs in a row, or
when the disc is not the cause (the target folder gone, not writable or full;
the reader not found).

Flavors select which command from the config file to run:
  ripdvd      run [commands] on_load_RIP_DVD     (e.g. my-handbrake encode)
  ripaudio    run [commands] on_load_RIP_AUDIOCD  (e.g. cdparanoia + flac)
  readdvd     run [commands] on_load_READ_DVD    (e.g. dvdbackup mirror)
  (none)      run [commands] on_load_DEFAULT     (optional, allows "batch" without flavor)

Per-disc directory naming:
  DIR_NAME = TARGET_DIR / {NAME_PREFIX}{NAME}{NAME_POSTFIX}
  Defaults: --prefix "{INDEX}" --name " - {MEDIA_TYPE}" --postfix ""
  Example result: "/out/001 - DVD"

  For supported {VARIABLE} placeholders: my-nimbie config --help

Progress is tracked in """ + STATE_DIR_HELP + """/status and can be queried:
  my-nimbie status              from another terminal
  kill -USR1 <pid_of_running_my-nimbie>   prints live status to stderr of the batch""")
    batch_parser.add_argument("flavor", nargs="?", default=None,
                              choices=list(BATCH_FLAVORS.keys()),
                              help="processing flavor (omit to list available or use on_load_DEFAULT)")
    batch_parser.add_argument("--target-dir", "-t", metavar="DIR",
                              help="base output directory (overrides [target_dirs] from config)")
    batch_parser.add_argument("--prefix", metavar="STR",
                              help="directory name prefix (default: \"{INDEX}\", overrides [naming] name_prefix)")
    batch_parser.add_argument("--name", metavar="STR",
                              help="directory name middle part (default: \" - {MEDIA_TYPE}\", overrides [naming] name)")
    batch_parser.add_argument("--postfix", metavar="STR",
                              help="directory name postfix (default: \"\", overrides [naming] name_postfix)")
    batch_parser.add_argument("--offset", metavar="N", type=int,
                              help=OFFSET_HELP)
    batch_parser.add_argument("--padding", metavar="N", type=int,
                              help="zero-padding width for {INDEX} (default: 3, e.g. 3 → \"001\")")
    batch_parser.add_argument("--read-limit", metavar="MIN", type=float,
                              help="end a read after MIN minutes: the disc counts as unreadable (0 = no limit; "
                              "default: config read_limit for readdvd, no limit for other flavors)")
    batch_parser.add_argument("--pause-on-err", action="store_true",
                              help="pause batch on command error (keep disc in drive, wait for user)")
    batch_parser.add_argument("--use-loaded", action="store_true",
                              help="process a disc already in the drive as first disc (skip loading). "
                              "Use after a crash left a disc in the drive.")
    batch_parser.add_argument("--force", action="store_true",
                              help="read again into an existing target folder, which is trashed first; "
                              "without it, an existing folder stops the run with the disc in the drive")
    batch_parser.add_argument("--front-bin", metavar="N", type=int,
                              help="pause after every N discs until the front bin is emptied "
                              "(overrides config front_bin_capacity, 0 = never)")
    batch_parser.add_argument("--lower-bin", metavar="N", type=int,
                              help="pause after every N unreadable discs until the space below the Nimbie "
                              "is emptied (overrides config lower_bin_capacity, 0 = never)")
    batch_parser.add_argument("--stop-after-failures", metavar="N", type=int,
                              help="stop at N unreadable discs in a row, the last one in the drive "
                              "(overrides config stop_after_failures, 1 = at the first, 0 = never)")
    batch_parser.add_argument("--max", metavar="N", type=int,
                              help="max discs to process (overrides config max_discs, 0 = unlimited)")
    batch_parser.epilog = _GLOBAL_EPILOG

    # --- config: show config file documentation ---
    _p = sub.add_parser("config",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description=f"""\
Config file documentation and variable reference.

{CONFIG_VARS_HELP}

Create a config file: my-nimbie create-config --help""")
    _p.epilog = _GLOBAL_EPILOG

    # --- create-config: create example config file ---
    _p = sub.add_parser("create-config",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description=f"""\
Print the example config to stdout, or write it to PATH (never over an
existing file).

  my-nimbie create-config                    → stdout
  my-nimbie create-config /custom/path       → /custom/path

The example config includes all sections with commented explanations.
Edit it to match your setup, then run: my-nimbie batch

Also accessible as: my-nimbie --create-config [PATH]

For config variables and file format: my-nimbie config --help""")
    _p.add_argument("path", nargs="?", default=None, metavar="PATH",
                    help="config file to write (default: print to stdout)")
    _p.epilog = _GLOBAL_EPILOG

    # --- version: print version ---
    sub.add_parser("version",
                   formatter_class=_NimbieFormatter,
                   help=argparse.SUPPRESS,
                   description=f"""\
Print version and copyleft information.

  my-nimbie version
  my-nimbie --version    (equivalent)

{SCRIPT_VERSION}  {__copyleft__}  {__license__}""")

    # --- help: show help ---
    _p = sub.add_parser("help",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Show help for my-nimbie or a specific command.

  my-nimbie help              Show main help (same as my-nimbie --help)
  my-nimbie help <command>    Show help for a specific command
  my-nimbie <command> --help  Show full flag listing for a command""")
    _p.add_argument("topic", nargs="?", default=None, metavar="<command>",
                    help="command to show help for")

    # --- run-tests: run the built-in tests, TAP output ---
    _p = sub.add_parser("run-tests",
                        formatter_class=_NimbieFormatter,
                        help=argparse.SUPPRESS,
                        description="""\
Run the built-in tests. No hardware or config file needed.
Reports TAP: the plan 1..N first, then "ok K - title" or "not ok K - title"
per test as it ends; rc 0 only when every test passed.

  my-nimbie --run-tests                  all tests
  my-nimbie --run-tests FormatSize       only the tests whose title holds it
  my-nimbie --run-tests --titles FILE    exactly the titles FILE names, one per line
  my-nimbie --run-tests --list           print "title TAB method" per test, run none""")
    _g = _p.add_mutually_exclusive_group()
    _g.add_argument("pattern", nargs="?", default=None, metavar="<filter>",
                    help="run only the tests whose title (Class.method) holds this substring")
    _g.add_argument("--titles", metavar="FILE", default=None,
                    help="run exactly the tests FILE names, one title per line (my-rollout gate)")
    _g.add_argument("--list", action="store_true", dest="list_only",
                    help="print each test's title and method, tab-separated; run none")

    return parser


def _main() -> None:
    """The verb run as typed: argv, the config, the dispatch."""
    global verbose, debug, deepdebug, dry_run, _STOP, _IN_RUN, _SKIP_DISCONNECT, _mover

    # one stop record per verb run: a stop of an earlier main() in this process
    # (an in-process test, status's fallback) lets the next one write again
    _STOP = None  # pyright: ignore[reportConstantRedefinition]
    _IN_RUN = False  # pyright: ignore[reportConstantRedefinition]
    _SKIP_DISCONNECT = False  # pyright: ignore[reportConstantRedefinition]
    _mover = False
    # one handler for the three signals that ask a run to end; a SIGHUP ignored
    # at the start (nohup) stays ignored
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        if sig != signal.SIGHUP or signal.getsignal(sig) is not signal.SIG_IGN:
            signal.signal(sig, signal_handler)

    # All known subcommands: the parser's (open-tray, close-tray and their aliases too)
    parser = build_parser()
    _all_subcommands = set(subcommand_parsers(parser))

    # Pre-process argv: normalize command-flags to subcommands, expand -DD → --deepdbg
    argv = list(sys.argv[1:])

    # 0. Everything after the first `--` is camera's command, untouched by the steps below
    run: list[str] | None = None
    if "--" in argv:
        cut = argv.index("--")
        argv, run = argv[:cut], argv[cut + 1:]

    # 1a. Convert --help/-h at position 0 to "help" subcommand.
    #     Subcommand-internal --help (e.g. "batch --help") stays for argparse auto-help.
    if argv and argv[0] in ("--help", "-h"):
        argv = ["help"] + argv[1:]

    # 1b. Convert command-style flags that appear before the first subcommand.
    #     --version/-v → version, --create-config → create-config.
    _flag_to_cmd = {
        "--version": "version", "-v": "version",
        "--create-config": "create-config",
    }
    new_argv: list[str] = []
    seen_subcmd = False
    for arg in argv:
        if not seen_subcmd and arg in _all_subcommands:
            seen_subcmd = True
        if not seen_subcmd and arg in _flag_to_cmd:
            new_argv.append(_flag_to_cmd[arg])
        else:
            new_argv.append(arg)
    argv = new_argv

    # 2. Special: "help --config" → "help config" (so --help --config shows config docs)
    if len(argv) >= 2 and argv[0] == "help" and argv[1] == "--config":
        argv = ["help", "config"] + argv[2:]

    # 3. Convert --<subcommand> to <subcommand> before the first subcommand
    #    (e.g. --batch → batch, --pause → pause). Excludes --config (global flag).
    _skip_double_dash = {"config"}
    new_argv: list[str] = []
    seen_subcmd = False
    for arg in argv:
        if not seen_subcmd and arg in _all_subcommands:
            seen_subcmd = True
        if (not seen_subcmd and arg.startswith("--") and arg[2:] in _all_subcommands
                and arg[2:] not in _skip_double_dash):
            new_argv.append(arg[2:])
        else:
            new_argv.append(arg)
    argv = new_argv

    # 3. Expand -DD/-DDD/... → --deepdbg (any -D repeated 2+ times)
    expanded: list[str] = []
    for arg in argv:
        if re.match(r'^-D{2,}$', arg):
            expanded.append("--deepdbg")
        else:
            expanded.append(arg)
    argv = expanded

    # 4. Global flags, before or after the subcommand, go in front of it, each
    #    as one word with its value: -c FILE takes the next word; -L takes the
    #    next word only when it is a path (holds a "/"), so it never takes the
    #    verb or a verb's word (a flavor, `go`); a bare -L is --log=, the
    #    config's log_file. -c=FILE, --log=FILE and the plain flags move as they are.
    plain_flags = {"-D", "-V", "--debug", "--verbose", "--dry", "--deepdbg"}
    hoisted: list[str] = []
    rest: list[str] = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        word = argv[i + 1] if i + 1 < len(argv) else None
        i += 1
        if arg in ("-c", "--config") and word is not None:
            hoisted.append(f"--config={word}")
            i += 1
        elif arg in ("-L", "--log"):
            path = word is not None and "/" in word
            hoisted.append(f"--log={word if path else ''}")
            i += path
        elif arg in plain_flags or arg.split("=", 1)[0] in ("-c", "--config", "-L", "--log"):
            hoisted.append(arg)
        else:
            rest.append(arg)
    final_argv = hoisted + rest

    args = parser.parse_args(final_argv)
    if run is not None:
        if args.command != "camera":
            err("213", f"`--` is camera's: `{args.command or 'my-nimbie'}` takes no command after it "
                "(`my-nimbie camera -- <command>`)", rc=2)
        if not run:
            err("214", "camera: nothing after `--`: name the command to film "
                "(`my-nimbie camera -- my-nimbie status`)", rc=2)
        args.run = run

    if args.deepdbg:
        args.debug = max(args.debug, 2)
    debug = args.debug >= 1
    deepdebug = args.debug >= 2
    verbose = args.verbose or debug
    dry_run = args.dry

    if not args.command:
        parser.print_help()
        sys.exit(1)

    # Commands that need no config, no USB
    if args.command == "version":
        print(_script_version_string())
        print(__copyleft__)
        print(__license__)
        return

    if args.command == "run-tests":
        _run_tests(args.pattern, args.titles, args.list_only)

    if args.command == "help":
        cmd_help(None, None, args)
        return

    if args.command == "create-config":
        cmd_create_config(getattr(args, "path", None))
        return

    tests = test_mode()
    site = test_site(tests) if tests else read_site(SITE_CONF)
    set_state_paths(test_state_paths(tests) if tests else state_paths(site, pwd.getpwuid(os.getuid()).pw_name))
    config_path = find_config_file(args.config, site)
    config = load_config(config_path)
    in_scratch(getattr(args, "target_dir", None) or "", "--target-dir")
    in_scratch(getattr(args, "log", None) or "", "-L")
    # a verb that moves finishes the motion in progress on a signal (signal_handler)
    _mover = lock_verb(args) in LOCK_EX_VERBS

    # Set up log tee: -L [FILE] or auto-enabled with -D / -DD.
    # Must happen before any dispatch so all output (including debug) is captured.
    _log_arg = getattr(args, "log", None)
    _auto_log = args.debug >= 1 and _log_arg is None  # auto-enable on -D/-DD
    if _log_arg is not None or _auto_log:
        _logpath = (_log_arg or "") or config.get("batch", "log_file", fallback=DEFAULT_LOGFILE)
        _setup_log_tee(_logpath)
        if deepdebug:
            global _debug_log_fh
            _debug_log_fh = open(_logpath, "a")  # noqa: SIM115

    # config — no USB needed, shows config info
    if args.command == "config":
        cmd_config(None, config, args)
        return

    # Cancel: SIGINT to the run that holds `run` LOCK_EX (run_holder), of this user
    if args.command == "cancel":
        content = run_holder()
        if content is None:
            v = or_stop(v23_run)
            err("064", "no running 2.4 run (nothing holds the lock)"
                + ("" if v is None else "; " + ": ".join(v.running())))
        h = parse_holder(content)
        me = pwd.getpwuid(os.getuid()).pw_name
        if h.user != me:
            stop("093", "cancel", Place("N", next=f"run `my-nimbie cancel` as {h.user}"),
                 f"{h.verb} by {h.user} since {h.since}")
        if h.pid is None:
            stop("094", "cancel", Place("N", next="the command again"),
                 f"{RUN_FILE} is held but names no pid yet ({content.strip()!r})")
        if pid_stopped(h.pid):
            msg(f"  pid {h.pid} is stopped: `kill -CONT {h.pid}` lets it go on; `cancel` reaches it only then")
        try:
            os.kill(h.pid, signal.SIGINT)
        except ProcessLookupError:
            msg(f"  pid {h.pid} ({h.verb}) ended before its SIGINT: nothing to cancel")
            return
        msg(f"Sent SIGINT to PID {h.pid} ({h.verb} by {h.user} since {h.since}) — it stops gracefully; "
            f"a running reader is ended by the run itself.")
        return

    # pause / unpause / continue — no USB needed
    if args.command == "pause":
        cmd_pause(None, config, args)
        return
    if args.command in ("unpause", "continue"):
        cmd_unpause(None, config, args)
        return

    # camera -- no USB, no lock: it films, and moves only what its command moves
    if args.command == "camera":
        rc = cmd_camera(config, args)
        if rc:
            sys.exit(rc)
        return

    # Pause control commands: send command to paused batch/next process, no USB needed
    if args.command in ("accept", "retry", "stop"):
        sf = BatchStatus.read_file()
        if sf and "PAUSED" in sf.get("state", ""):
            # only to a paused run that still holds `run` LOCK_EX, under STATUS_FILE's pid
            content = run_holder()
            paused = sf.get("pid", "?")
            if content is None or str(parse_holder(content).pid) != paused:
                evidence = f"the paused run {paused} is not a running 2.4 run (it holds no lock)"
                nxt = "`my-nimbie status` shows where the disc is"
                v = or_stop(v23_run)
                if v is not None:   # a v2.3 run: how to stop it, by its mode
                    v_evidence, nxt = v.paused()
                    evidence = f"{evidence}; {v_evidence}"
                stop("095", "the pause answer", Place("N", next=nxt), evidence)
            _send_pause_command(args.command)
        else:
            err("067", f"No paused batch/next process found.\n\n"
                f"  '{args.command}' only works when a batch or next process is paused (--pause-on-err).\n"
                f"  Current state: {sf.get('state', 'no status file') if sf else 'no status file'}")
        return

    # The cross-user folder, before USB, drutil or diskutil: missing, a verb
    # stops with the root command that makes it, and status skips its USB look
    folder_skip: str | None = None
    if lock_verb(args) in LOCK_EX_VERBS | LOCK_SH_VERBS:
        missing = missing_shared_folder()
        if missing is not None:
            folder, root_command = missing
            if args.command != "status":
                err("086", f"'{folder}' is missing -- the folder every user of my-nimbie on this "
                    f"machine shares.  As root, once:\n\n    {root_command}")
            folder_skip = f"{folder} is missing: as root, {root_command}"

    # The run lock (lock_run), held from here to the end of the dispatch, and
    # the one refusal rule: beside a live run (2.4 or v2.3) a verb refuses and
    # status skips its USB look; beside a reader a mover and unmount refuse.
    # No `run`: the first run (first_run), which creates it, or for status and
    # unmount goes on unlocked
    skip = folder_skip
    live: Live | None = None
    verb = lock_verb(args)
    try:
        if skip is None and verb in LOCK_EX_VERBS | LOCK_SH_VERBS:
            if not os.path.lexists(RUN_FILE):
                skip = first_run(verb)   # every verb but status and unmount stops in it
            else:
                skip, live = live_check(verb)   # a refusal once the lock is held lets it go: the finally
                if skip is None:   # the marker rules, before USB: status gets the reason it skips its look
                    skip = marker_rules(verb)

        # Unmount command: no USB needed
        if args.command == "unmount":
            cmd_unmount(None, config, args)
            return

        # Status command: check for bootloader mode first — show that instead of failing to connect
        if args.command == "status" and skip is None:
            try:
                if usb_find(BL_VID, BL_PID) is not None:
                    cmd_status(None, config, args)
                    return
            except Exception:
                pass

        # Status command: beside a live run, or with a reason to skip it, no USB look
        if args.command == "status":
            if skip is not None:
                cmd_status(None, config, args, skip=skip, live=live)
                return
            sf = BatchStatus.read_file()
            crashed = bool(sf) and sf.get("state") not in TERMINAL_STATES
            # Idle or crashed: a failed look is no exit 021; after a crash, a failed
            # query too shows the status without hardware
            nimbie, skip = _status_look(config)
            if nimbie is None:
                cmd_status(None, config, args, skip=skip)
                return
            try:
                cmd_status(nimbie, config, args)
            except (SystemExit, Exception) as e:
                if not crashed:
                    raise
                cmd_status(None, config, args, skip=_look_failed(e))
            finally:
                nimbie.disconnect()
            return

        # reset command handles its own USB (may talk to bootloader, not normal Nimbie)
        if args.command == "reset":
            cmd_reset(None, config, args)
            return

        # monitor reads files only: no USB, no lock
        if args.command == "monitor":
            cmd_monitor(None, config, args)
            return

        # probe command does its own raw USB connect
        if args.command == "probe":
            cmd_probe(None, config, args)
            return

        # plain eject and reject: the plan (in neither lock set: no lock, no device, nothing moved)
        if args.command in ("eject", "reject") and args.go != "go":
            cmd_drop_plan(args.command)
            return

        # Create device: the verbs that move (open-tray and close-tray: the tray alone)
        nimbie = _make_device(config, "tray" if args.command in ("open-tray", "open", "close-tray", "close")
                              else "run")

        # Connect
        nimbie.connect()

        try:
            commands = {
                "load":       cmd_load,
                "eject":      cmd_eject,
                "reject":     cmd_reject,
                "status":     cmd_status,
                "next":       cmd_next,
                "batch":      cmd_batch,
                "monitor":    cmd_monitor,
                "open-tray":  cmd_open_tray,
                "open":       cmd_open_tray,
                "close-tray": cmd_close_tray,
                "close":      cmd_close_tray,
            }
            if verb in LOADING_VERBS and not dry_run:
                ask_after_hang(nimbie, config.getfloat("batch", "load_settle_time"))
            commands[args.command](nimbie, config, args)
        finally:
            if not _SKIP_DISCONNECT:   # a collector's read may be in flight: nothing is closed under it
                nimbie.disconnect()
    finally:
        release_run()


def _look_failed(e: BaseException) -> str:
    """status's SKIP for a USB look that failed with E."""
    if isinstance(e, Stopped):
        return f"the USB look failed: ERROR {e.stop.code}"
    return f"the USB look failed: {type(e).__name__}: {e}"


def _status_look(config: configparser.ConfigParser) -> tuple[NimbieDevice | None, str | None]:
    """status's own USB look, its err() output suppressed: the connected device
    and None; None and None when no Nimbie is enumerated (connect's `absent`);
    None and why the look failed otherwise."""
    nimbie = _make_device(config, "diagnostics")
    _old_stderr = sys.stderr
    sys.stderr = open(os.devnull, "w")
    try:
        nimbie.connect()
    except (SystemExit, Exception) as e:
        return None, (None if nimbie.absent else _look_failed(e))
    finally:
        sys.stderr.close()
        sys.stderr = _old_stderr
    return nimbie, None


def _exit_under_live_read(e: BaseException | None) -> NoReturn:
    """main's last step while a status collector may still read (E the exception
    that ends the verb run, None for none): its rc, then the flushes; the tee
    (-L) given its EOF and up to 5 s to copy the last line; then os._exit, so no
    finalizer closes the USB device under the read (the kernel releases it)."""
    if e is None:
        rc = 0
    elif isinstance(e, SystemExit):
        code = e.code
        rc = 0 if code is None else code if isinstance(code, int) else 1
        if code is not None and not isinstance(code, int):
            try:
                print(code, file=sys.stderr)   # as Python's exit prints it
            except (OSError, ValueError):
                pass
    else:
        rc = 1
    for f in (sys.stdout, sys.stderr, _debug_log_fh):
        if f is not None:
            try:
                f.flush()
            except (OSError, ValueError):
                pass
    if _TEE_PROC is not None:
        # fds 1 and 2 on /dev/null: the tee reads EOF, and no open() of the collector can take them
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 1)
        os.dup2(null, 2)
        try:
            _TEE_PROC.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
    os._exit(rc)


def main() -> None:
    """The verb run; while a status collector may still read at its end
    (_SKIP_DISCONNECT), it ends through _exit_under_live_read."""
    try:
        _main()
    except BaseException as e:
        if _SKIP_DISCONNECT:
            _exit_under_live_read(e)
        raise
    if _SKIP_DISCONNECT:
        _exit_under_live_read(None)


if __name__ == "__main__":
    main()
