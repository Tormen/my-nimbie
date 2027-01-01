# my-nimbie

CLI controller for the **Acronova Nimbie USB Plus NB21** disc autoloader on macOS.

Drives the Nimbie loader/unloader mechanism via USB HID and orchestrates batch disc
processing with configurable commands (e.g. DVD ripping, audio CD extraction, full
disc backup).

---

## Table of Contents

- [Installation](#installation)
- [Upgrading from 2.3](#upgrading-from-23)
- [Quick Start](#quick-start)
- [Commands](#commands)
- [Batch Flavors](#batch-flavors)
- [Configuration](#configuration)
- [Per-Disc Directory Naming](#per-disc-directory-naming)
- [Naming Recordings with `catalog`](#naming-recordings-with-catalog)
- [Monitoring](#monitoring)
- [Filming the Nimbie](#filming-the-nimbie)
- [Error Recovery](#error-recovery)
- [Nimbie NB21 USB Protocol Reference](#nimbie-nb21-usb-protocol-reference)
  - [Device Identification](#device-identification)
  - [Endpoint Configuration](#endpoint-configuration)
  - [Command Packet Format](#command-packet-format)
  - [Command Table](#command-table)
  - [AT+ Response Codes](#at-response-codes)
  - [State Bit String Format](#state-bit-string-format)
  - [Response Sequence](#response-sequence)
  - [Timing Requirements](#timing-requirements)
  - [Mechanical Operation Sequence](#mechanical-operation-sequence)
- [Bootloader Mode](#bootloader-mode)
  - [How It Happens](#how-it-happens)
  - [Bootloader Device Identity](#bootloader-device-identity)
  - [Bootloader Commands](#bootloader-commands)
  - [Recovery Procedure](#recovery-procedure)
- [Type Checking](#type-checking)
- [Critical Implementation Notes](#critical-implementation-notes)
  - [Allowed packets](#allowed-packets)
  - [USB Read Timeout](#usb-read-timeout)
  - [PLACE_DISC and USB Bus Death](#place_disc-and-usb-bus-death)
  - [Dropper Retraction Delay](#dropper-retraction-delay)
  - [USB Recovery via dev.reset()](#usb-recovery-via-devreset)
  - [Disc in Closed Drive Detection](#disc-in-closed-drive-detection)
- [Diagnostic Commands](#diagnostic-commands)
- [Reference Implementations](#reference-implementations)
- [BS Utility (Windows) — Reverse Engineering](#bs-utility-windows--reverse-engineering)
  - [Binary Identity](#binary-identity)
  - [Runtime Platform: Delphi](#runtime-platform-delphi)
  - [AT+ Protocol Evidence](#at-protocol-evidence)
  - [Error Message Strings](#error-message-strings)
  - [Operational Step Labels](#operational-step-labels)
  - [Device Model Support](#device-model-support)
  - [USB Enumeration Strings](#usb-enumeration-strings)
  - [Undocumented Commands: AT+I00 and AT+I99](#undocumented-commands-ati00-and-ati99)
- [Known Issues / Crash Log](#known-issues--crash-log)
  - [LIFT_DISC AT+E09 — Batch Crash 2026-03-29](#lift_disc-ate09--batch-crash-2026-03-29)
  - [macOS Display Sleep Causes DVD Mount Failure → Bad Reject (2026-03-29)](#macos-display-sleep-causes-dvd-mount-failure--bad-reject-2026-03-29)
  - [A Weak Charger Empties the Battery Under a Run (2026-12-30)](#a-weak-charger-empties-the-battery-under-a-run-2026-12-30)

---

## Installation

No manual installation needed. On first run, my-nimbie automatically creates a
Python virtualenv at `~/.python.venv/my-nimbie` and installs its only dependency
(`pyusb`). You need `libusb` on the system:

```bash
brew install libusb
```

Create a symlink so it is on your PATH:

```bash
ln -s /path/to/my-nimbie.py /usr/local/bin/my-nimbie
chmod +x /path/to/my-nimbie.py
```

The first run bootstraps the venv automatically. The `--create-config` command does
NOT require the venv and can be run immediately.

### Prerequisites

- macOS (uses `drutil` for tray control, `diskutil` for mount/unmount)
- Python 3.9+
- `libusb` (via Homebrew)
- An optical drive connected to the Nimbie
- GNU `ddrescue` (via Homebrew), only with `dvd_rescue` set

### USB Permissions

macOS may block new USB accessories. If my-nimbie cannot find the device, check:

**System Settings > Privacy & Security > Accessories** -- set to "Automatically When Unlocked"

---

## Upgrading from 2.3

Once per machine, before the first 2.4 command, as root, make the folder every
user of my-nimbie on this machine shares (see "State and log files"):

```bash
install -d -m 2770 -o root -g <group> $DATA_BASE_DIR/my-nimbie
```

`<group>` is the group of `$DATA_BASE_DIR`; each user who runs my-nimbie must be in
it. Without the folder a verb that opens USB or runs `drutil` or `diskutil` stops
with ERROR 086 and this command, its group and path filled in; `status` prints it
and skips its USB look.

Before the first 2.4 command, stop every user's v2.3 run and every `monitor`, as its
user. A v2.3 run: end it as its user: first, if any of its processes is stopped (a T
in the STAT column of `ps -axo pid,pgid,stat,command`: Ctrl-Z, or its `pause` on
its reader): `kill -CONT` on its group (its pgid with a minus sign before it); then
`kill -INT` on its pid once: a next or hand verb (load, eject, reject, reset)
exits at once, wherever the disc is; a running batch finishes its disc, then
stops (wait while `ps -p` on that pid lists it and its status file
(`my-nimbie status`, as its user) does not say paused; a reader that does not end:
`kill -TERM` on each process of its `on_load` or `on_validate` command (the `sh -c`
and what it started), and the batch then rejects that disc and stops (under
`--pause-on-err`: pauses; with `on_validate`, after a TERM'd `on_load` that command
runs next and decides); while it loads, settles or waits for the mount it rejects
that disc unread, to the lower bin: read it again); a batch whose status file
says paused exits only at a second `kill -INT`; then check that
`ps -axo pid,pgid,stat,command` lists no reader it left (its `on_load` or
`on_validate` command): if one is listed, wait for it to end, or, as its user,
`kill -TERM` on its group (its pgid with a minus sign before it) once `ps` lists no
other process of that group, else on the reader's pid (a T in its STAT column:
`kill -CONT` on the same target right after the `kill -TERM`), and check again; never
open the tray (`my-nimbie open-tray` or an eject) while one is listed; then look at
the tray, the dropper, the gripper and the cam wheels, take out what you see, and run
(hopper empty; if ERROR is lit or flashes: nothing else to send)
`my-nimbie reset --check-gripper`. 2.4 does not see a reader a v2.3 run left: its pid
file is in the old user folder, and its group was the dead run's. A live v2.3 `batch`
or `next` refuses every 2.4 verb that opens USB with ERROR 096, naming how to stop
it; `status` prints its status file and skips its USB look.

The first 2.4 command on a machine (no `run` in the shared folder yet) refuses with
ERROR 112 while `ps` shows a my-nimbie process of any user, each one listed with how
to end it; then it refuses itself before USB with ERROR 116 and asks the look, with
the reader check above: do what it names, then the command again. `status` and
`unmount` before it record nothing. `unmount` never forces: refused (ERROR 039), it
names the reader check, then `diskutil unmount force <mount point>` as your own act.
A v2.3 run that ended unfinished (its status file not finished, its process gone)
makes the next verb that moves ask the look once (ERROR 117). Another user's v2.3 run
started after the first 2.4 command is seen only through ERROR 022 (2.4 reads only
the invoking user's status file). A hand verb of an older copy (v2.3's `load`,
`eject`, `reject`, `reset`: no status file, no marker) is seen by the process check
only while it runs, so one that ended or died mid-motion after the first 2.4 command
is seen by nothing: look at the mechanism before the next command.

---

## Quick Start

```bash
# 1. Create a config file (without a path it prints the config to stdout)
my-nimbie --create-config ~/.my-nimbie.conf

# 2. Edit the config file to set your mount point and commands
vim ~/.my-nimbie.conf

# 3. Check device status (moves nothing; the first run is not recorded yet)
my-nimbie

# 4. The first command that moves (any but status and unmount) moves nothing:
#    it stops with ERROR 116 ("no run is recorded on this machine yet") and names
#    the look at the Nimbie; until step 5 every such command stops (ERROR 105)
my-nimbie next readdvd

# 5. After the look, with the hopper empty and ERROR dark: the marker's last exit
my-nimbie reset --check-gripper

# 6. Fill the hopper (which discs need care: ATTENTION, below); process one disc (test your setup)
my-nimbie next readdvd

# 7. Batch process all discs in the hopper; -L: the output in the log too
my-nimbie batch readdvd --target-dir /Volumes/ext-data/ -L
```

**ATTENTION: discs that do not fall** (the owner, 2026-12-20 and 2026-12-23; `my-nimbie --help`
says the same; per-model count: 2026-12-23 11:44, below). Look before you fill the hopper:

1. A disc model you have not loaded before: put in ONE disc, do not press it, run
   `my-nimbie load`. It lands on the tray: fill the hopper with that model, nothing to press.
   It hangs: load that model one disc at a time, each pressed down in front of each of the
   three white wheels until it goes no deeper.
2. Rims that feel rough or uneven: treat them like a model that hangs.
3. Loosen the discs from each other before filling the hopper (stuck discs can drop two at once).
4. Load one brand and type at a time — do not mix brands in the hopper.

See also the vendor's [Operation manual](#operation-manual-the-vendors).

---

## Commands

| Command | Description |
|---------|-------------|
| `load` | Load the next disc from the hopper into the drive |
| `eject [go]` | Plain: prints the plan, moves nothing. `go`: the disc in the drive (or on the open tray) to the front (accept) bin, a result line UNVERIFIED (#N from the run's recorded stop D or T, else `#?`); successful, with its recorded folder, when the run's READ-OK line names #N |
| `reject [go]` | Plain: prints the plan, moves nothing. `go`: the disc in the drive (or on the open tray) to the lower (reject) bin, the space below the Nimbie, a result line UNVERIFIED (the plan says so too for a disc its READ-OK line names) |
| `unmount` | Unmount the disc from the optical drive (no USB needed) |
| `status`, or no command | The running batch or next, else the device state; and how full both bins are |
| `next <flavor>` | Process exactly one disc (same setup as batch, for testing) |
| `batch <flavor>` | Batch mode: load and read disc after disc until the hopper is empty; a disc it read goes to the front bin, one it cannot read drops below the Nimbie |
| `monitor` | The running batch and the USB bus, live, until Ctrl-C |
| `pause`, `unpause` (or `continue`) | Hold a running batch/next at any moment, its read included, and let it go on |
| `accept` | Tell a paused batch/next to accept the current disc if its folder passes the read check (else it is a failed read) |
| `retry` | Tell a paused batch/next to retry the command |
| `stop` | Tell a paused batch or next to stop; the disc stays in the drive |
| `empty [below]` | Once you emptied the front bin (plain `empty`) or the space below the Nimbie (`empty below`), with or without a batch running: sets its count to 0, prints old/new count and next pause, and resumes a batch paused for that full bin |
| `cancel` | Cancel a running batch/next (sends SIGINT to the process) |
| `reset` | Show the device state; bootloader recovery; `--check-gripper`, the marker's last exit |
| `probe [--raw HEX]` | Send one read-only packet, the state or the diagnostics, and print the reply; refuses any other |
| `catalog` | List the recordings on the finished DVD copies, one list for each show, give them to an encoder, and bring its films into the library (see [Naming Recordings with `catalog`](#naming-recordings-with-catalog)) |
| `config`, `create-config [PATH]` | Explain the config file and its variables; print the example config, or write it to PATH |
| `help [COMMAND]`, `version`, `run-tests [FILTER]` | The help; version, commit and build; the built-in tests, which need no hardware |

### Global Options

`-c`, `--dry`, `-V`, `-D` and `-L` go before or after the command; `--create-config`,
`-v`, `-h` and `--run-tests` stand for a command and come before any other.

| Option | Description |
|--------|-------------|
| `-c, --config FILE` | Use a specific config file |
| `--create-config [PATH]` | Print the example config to stdout, or write it to PATH (never over an existing file) |
| `--dry` | Dry run: print what would be done without executing |
| `-V, --verbose` | Verbose output |
| `-D, --debug` | Debug output; `-DD` or `--deepdbg` for deep debug |
| `-L [FILE], --log [FILE]` | Tee all output to FILE (default: `log_file` from the config, else `$LOG_BASE_DIR/<user>/my-nimbie.log`); on with `-D`. A FILE holds a `/` (`./x.log`) or is given as `--log=FILE`: `-L` never takes the command or its flavor |
| `-v, --version` | Print the version and the copyleft |
| `-h, --help [COMMAND]` | The help, or the help of COMMAND |
| `--run-tests [FILTER]` | Run the built-in tests whose title (`Class.method`) holds FILTER, all without one; TAP output (no hardware needed) |
| `--run-tests --titles FILE` / `--list` | Run exactly the titles FILE names, one per line / print `title TAB method` per test -- what `my-rollout gate` asks; `my-nimbie.py.tests.links` links the tests that run the tool as a program to the functions they exercise |

### Batch/Next Options

| Option | Description |
|--------|-------------|
| `-t, --target-dir DIR` | Base output directory (overrides config) |
| `--prefix STR` | Directory name prefix (default: `{{INDEX}}`) |
| `--name STR` | Directory name middle part (default: `" - {{MEDIA_TYPE}}"`) |
| `--postfix STR` | Directory name postfix (default: empty) |
| `--offset N` | The first disc is N+1: `--offset 205` reads #206 first |
| `--padding N` | Zero-padding width for `{{INDEX}}` (default: 3) |
| `--pause-on-err` | On command error, keep disc in drive, wait for user action |
| `--use-loaded` | Process a disc already in the drive (skip loading from hopper) |
| `--read-limit MIN` | End a read after MIN minutes standing still in all (<10 MB/min); a slow steady read is waited out (0 = no limit; default: `read_limit`, 15, for `readdvd`, no limit for other flavors) |
| `--rescue-limit MIN` | End the rescue of a damaged DVD after MIN minutes standing still in all (0 = no limit; default: config `rescue_limit`, 30) |
| `--resume DIR` | `next readdvd`: go on with the rescue saved in DIR (`<folder>.RESCUE`), no first read |
| `--max N` | Max discs to process (batch only, 0 = unlimited) |
| `--front-bin N` | The front bin holds N discs: pause once so many lie in it, until it is emptied (batch only, 0 = never; default: `front_bin_capacity`, 30) |
| `--lower-bin N` | The same for the space below the Nimbie, where unreadable discs drop (batch only, 0 = never; default: `lower_bin_capacity`, 15) |
| `--stop-after-failures N` | Stop at N unreadable discs in a row, the last one in the drive (batch only, 1 = at the first, 0 = never; default: `stop_after_failures`, 3) |

A flag is taken only as written: `--targ` is refused (rc 2), so a stop's
next can name the run's flags exactly.

### Reset Options

| Option | Description |
|--------|-------------|
| (none) | Normal mode: prints the device state, moves nothing (to move a disc: `eject go`, `reject go`, `close-tray`). Bootloader mode: prints `my-nimbie reset --sign-and-reset`, sends nothing |
| `--diagnostics` | Show device diagnostics (state, DIAG values, bootloader info) |
| `--check-gripper` | With the hopper empty and no lit or flashing ERROR: looks at the tray and the drive, then sends ACCEPT (`52 02`) once and says where the disc went (see "Error Recovery") |
| `--sign-and-reset` | Bootloader recovery: PROGRAM_COMPLETE, SIGN_FLASH twice, 60 s, RESET_DEVICE |

One `reset` runs one action: its action flags exclude each other. The bootloader
research flags (`--bl-*`, `--jump-to-app`) send only what
[Allowed packets](#allowed-packets) allows.

---

## Batch Flavors

Each flavor maps to a command in the config file:

| CLI Flavor | Config Key | Description |
|------------|------------|-------------|
| `ripdvd` | `on_load_RIP_DVD` | Encode DVD titles to MKV |
| `ripaudio` | `on_load_RIP_AUDIOCD` | Rip audio CD tracks to FLAC |
| `readdvd` | `on_load_READ_DVD` | Full DVD backup via dvdbackup |
| (none) | `on_load_DEFAULT` | Default command or synonym for another flavor |

The special command value `pause` loads the disc but runs no command. The disc stays
mounted and my-nimbie waits for an interactive command (`accept`, `retry`, `stop`)
from another terminal.

---

## Configuration

Config file search order (first found wins):

1. `$CONFIG_SEARCH_DIR/my-nimbie.conf`, then `$CONFIG_SEARCH_DIR/my-nimbie`
2. `~/.my-nimbie.conf`
3. `/etc/my-nimbie.conf`
4. `/usr/local/etc/my-nimbie.conf`

`/LINKS/default/site.conf`, when it exists, is read first — plain
`KEY="value"` lines, parsed, never executed. It gives `CONFIG_SEARCH_DIR`
(without the file, no such directory is searched), and `CONFIG_OFFER_DIR`
with `CONFIG_OFFER_NOTE`: when no config is found, the tool offers to write
one there (only while `CONFIG_SEARCH_DIR` is searched), then in `/etc`, then
in `~`. There but unreadable is an error. Environment variables are never
read for any of this.

Or specify explicitly: `my-nimbie --config /path/to/config <command>`

Create an example config with: `my-nimbie --create-config <PATH>` (without
a path it is printed to stdout)

### Config Sections

**`[nimbie]`** -- device identification (the disc's mount point is asked from the optical drive on macOS, whatever volume label the disc has):

```ini
[nimbie]
    vid = 0x1723                # USB Vendor ID
    pid = 0x0945                # USB Product ID
```

**`[commands]`** -- shell commands executed for each batch flavor:

```ini
[commands]
    on_load_RIP_DVD = /LINKS/bin/my-handbrake dvd "$MOUNT_POINT" --all encode tvDVD
    on_load_RIP_AUDIOCD = mkdir -p "$DIR_NAME" && cd "$DIR_NAME" && cdparanoia -B -- -0 && flac --best *.wav && rm -f *.wav
    on_load_READ_DVD = mkdir -p "$DIR_NAME" && dvdbackup -i "$MOUNT_POINT" -o "$DIR_NAME" -M -v
    # dvd_rescue = ddrescue     # in case of read error(s): read what
    #                           # the disc still gives with GNU
    #                           # ddrescue; empty: no rescue
    dvd_rescue =
    film =                               # films every movement (see "Filming the Nimbie")
    send_words =                         # takes what you write at a question (see "Words written at a question")
    # on_load_DEFAULT = ripdvd          # synonym for an existing flavor
    on_validate =                        # optional validation command
    get_episode_infos =                  # `catalog`'s lookup, e.g. my-plex --get-episode-infos {{series}}
    encode =                             # `catalog`'s encoder (see "Encoder interface")
    sort_episodes =                      # `catalog`'s sort command (see "Into the library")
```

Available variables in commands (`$VAR` or `${VAR}` syntax):

| Variable | Description |
|----------|-------------|
| `$MOUNT_POINT` | Where macOS mounted the disc in the Nimbie's drive |
| `$TARGET_DIR` | Base output directory |
| `$DIR_NAME` | Full per-disc output path: `TARGET_DIR/<generated name>` |
| `$DISC_NR` | Sequential disc number (1, 2, 3, ...) |
| `$DEVICE` | Raw device path (e.g. `/dev/disk4`), resolved from the mounted disc |

**`[target_dirs]`** -- base output directories per flavor:

```ini
[target_dirs]
    rip_dvd = /Volumes/ext-data/
    rip_audiocd = /Volumes/ext-data/
    read_dvd = /Volumes/ext-data/
    encoded =                            # where `catalog`'s encoder writes to, and `--import` takes from
```

**`[naming]`** -- per-disc subdirectory naming:

```ini
[naming]
    name_prefix = {{INDEX}}
    name = " - {{MEDIA_TYPE}}"
    name_postfix =
    idx_padding = 3
    idx_offset = 0
```

**`[batch]`** -- timing and limits:

```ini
[batch]
    max_discs = 0               # 0 = unlimited
    front_bin_capacity = 30     # discs the front bin holds: the batch pauses to have it emptied; 0 = never
    lower_bin_capacity = 15     # the same for the space below the Nimbie, where unreadable discs drop
    stop_after_failures = 3     # unreadable discs in a row at which a batch stops; 0 = never
    read_limit = 15             # minutes a readdvd may stand still in all (<10 MB/min); slow steady reads wait; 0 = no limit
    rescue_limit = 30           # minutes the rescue of a damaged DVD
                                # may stand still in all (<10 MB/min);
                                # 0 = no limit
    load_settle_time = 5        # seconds after loading before mount check
    mount_timeout = 60          # seconds to wait for disc to mount
    poll_interval = 2           # seconds between mount-point polls
    # result_file = $DATA_BASE_DIR/<user>/my-nimbie/result   (unset: that path)
```

**`[catalog]`** and **`[series]`** -- what `catalog` lists, and the shows it knows (see
[Naming Recordings with `catalog`](#naming-recordings-with-catalog)):

```ini
[catalog]
    min_minutes = 2                        # shorter titles are clips and not listed
    recording_tag = D-{{disc}}.{{title}}   # a recording's name for good
    sort_folder =                          # a show's folder for new recordings (see "Into the library")

[series]
    # <its list> = <its name in the library> | <other words the menus use for it>, ...
    quiz-night = Quiz Night | quiz night, qn
```

## State and log files

Every state file of a user lives in `$DATA_BASE_DIR/<user>/my-nimbie/` (mode 700):
`status`, `progress`, `command`, `monitor.pid`, `pause`, `result`, `status-log.json`;
the log (`-L`) is `$LOG_BASE_DIR/<user>/my-nimbie.log`. What every user shares, since
there is one machine, lives in `$DATA_BASE_DIR/my-nimbie/` (mode 2770, the group of
`$DATA_BASE_DIR`; see "Upgrading from 2.3"): `cmd-child.pid`, the running reader's
pid, `run`, the lock every verb that opens USB or runs `drutil` or `diskutil`
holds (see "Monitoring"), `disc-in-mechanism`, the marker (see "Error Recovery"), and
`discs-in-front-bin` and `discs-below-nimbie`, one line for each disc that lies there
(`my-nimbie empty` removes the file). The words written at a question are in
`words/` of the user's folder (see "Words written at a question"). Both bases
come from `/LINKS/default/site.conf` (`DATA_BASE_DIR`, `LOG_BASE_DIR`); without it
they are `/var/db` and `/var/log`. `<user>` is the user my-nimbie runs as.
A missing `<base>/<user>` stops the run with ERROR 068 and the one root command that
makes it (`install -d -m 700 -o <user> <dir>`). `result_file`, `status_json` and
`log_file` in `[batch]` still override their path.

---

## Per-Disc Directory Naming

The per-disc subdirectory is `name_prefix`, `name` and `name_postfix` joined. The placeholders,
in upper or lower case; any other brace stops the run before a disc is moved (ERROR 245):

| Variable | Description |
|----------|-------------|
| `{{INDEX}}` | Disc index: `DISC_NR + idx_offset`, zero-padded to `idx_padding` digits |
| `{{DISC_NR}}` | Raw disc number (1, 2, 3, ...) without padding or offset |
| `{{MEDIA_TYPE}}` | `"DVD"` or `"CD"` (auto-detected from disc content) |
| `{{DVD_TITLE}}` | Volume name of the disc (lazy: only read when referenced) |
| `{{FLAVOR}}` | Batch flavor name |
| `{{DATE}}` | Current date as `YYYY-MM-DD` |

### Examples

```bash
# Default naming: "001 - DVD", "002 - DVD", ...
my-nimbie batch readdvd

# Named by disc title: "LOTR_DISC_1 (001)", "LOTR_DISC_2 (002)", ...
my-nimbie batch --prefix "{{DVD_TITLE}}" --name " ({{INDEX}})" readdvd

# Continue numbering from a previous batch of 50 discs
my-nimbie batch --offset 50 readdvd
# First disc: 051, then 052, 053, ...

# Date-stamped: "2026-03-28_001 - LOTR_DISC_1"
my-nimbie batch --prefix "{{DATE}}_{{INDEX}}" --name " - {{DVD_TITLE}}" readdvd
```

---

## Naming Recordings with `catalog`

`my-nimbie catalog` lists the recordings on the finished DVD copies in `[target_dirs]
read_dvd`. It reads the folders named `<number> - DVD`, as `batch` names them by default,
and no other. Beside them it writes one list for each show of `[series]`, such as
`quiz-night.tsv`; recordings of no known show stand in `unknown.tsv`. A copy on another
disk is linked in, one link for each disc, such as `200 - DVD` pointing at that disc's
copy. It needs no drive and no Nimbie. The DVDs' menus are read with `ffmpeg` and the
Mac's own text recognition, whose reader is built once per version (`swiftc`, from the
Xcode Command Line Tools).

**Read the lists.** Each row is a recording. Short clips are not listed; unfinished and
damaged copies are named on the screen.

| Column | Meaning |
|---|---|
| `recording` | Its name for good: `D-042.2` is disc 42, title 2 |
| `proposed` | The one day that the order of the discs, the weekday and the length leave |
| `length` | How long it runs |
| `date` | Its day, from the menu or from your answer. Of a day without a year, the one nearest to the disc's own date is taken, and `note` says so |
| `episode`, `folge` | The guide's number for that day, and the running number where the guide's title is one, such as `Folge 788` |
| `library` | What your library has of it: the numbers of the file, or its name. One number of a double is enough, as its file may hold both; `note` then says which it is. A file with its number under another day does not count and is named in `note` |
| `menu` | The text of the DVD's menu |
| `note` | What speaks for the proposal, and whether the library has that day already, or the days to choose from when there are several; why something is missing, or why your answer does not count |
| `dir`, `copy` | The DVD folder, empty when the copy is gone, and six characters naming its content |

The lists are made anew by every run and are read-only. Write into `answers.tsv`
instead. A list saved under another name is yours: no run touches it.

**Answer in `answers.tsv`**, beside the lists. The file is yours: the first run makes it,
and no run writes into it again. A line is a recording, by its name, and what is right:

    D-042.2  2017-01-23              a day: also 23.1.17, 23.1.2017
    D-042.3  Quiz Night              the show
    D-042.4  Quiz Night 23.1.17      both
    D-042.5  S03E07-E08              the episode, when a day has several
    D-042.6  omit                    never encode it, such as a second copy of another one

A proposal is a guess, and `note` says what speaks for it: of 72 days proposed in trials for
recordings whose day was known, 4 were wrong. Where several days fit, none is proposed and
`note` names them. Compare a proposal with what you know of the recording. To accept proposals,
copy the columns `recording` and `proposed` into the file; the header may come along. What a
line says takes the place of what the menu says. Deleting a line takes the answer back. Several
lines for one recording add up, such as its show in one and its day in another; where two
contradict each other, none of them counts. Lines starting with `#` are yours to use. A line
that does not count is named by every run, with its reason.

**Numbers.** `[commands] get_episode_infos` prints the episode guide and the library's
files of one show, offline; the show's name takes the place of `{{series}}`, as one
argument. A recording's number comes from the guide, by its day. A day with two entries
that follow each other in one season gives a double, `S03E07-E08`, when the recording runs
80 minutes or more. A shorter one, or a day with other entries, gets no number until you
type its episode. A recording without a day, or with a day the guide does not have, has no
number either. While a show's guide has gaps, no day is proposed, as any day may be one it
lacks, and the note names the days it has; an episode you type that it lacks is taken as
typed, and the note says that it is not checked. Without `get_episode_infos` the lists are
made without numbers.

**Shows.** A show is known when it has a line in `[series]`: the name of its list, in small
letters, then its name as the library has it, then the other words menus use for it; the
longest match wins. A show whose key changes gets a new list, and the old one goes to the
trash. A file of that name that `catalog` did not make is left as it is, and named. What
stands in `unknown.tsv` is in no show's selection: it is not encoded until you say its
show, or give `[series]` a line for it.

**Encoding.** `--encode SERIES` starts the encoder of `[commands] encode` with the
recordings of that show that are not encoded yet; name some, such as `D-042.2`, to take
only those. `--ready SERIES` prints the same selection and starts nothing. Both bring the
lists up to date first, so an answer typed a moment ago counts. `--encode` starts the
encoder once for each film. Progress runs from `1/N` to `N/N` and the final line counts
the results for the whole selection. The exit status is that of the last film that
failed, if any. On a battery-powered Mac, it checks `pmset -g adapter` and `pmset -g batt` before each film (and `batch`
before each disc): on battery, below 45 W AC, discharging, or below 20 % battery, it waits
and says why in one line until enough power is attached. The encoder names each
film by the recording and its copy, `[D-042.2] 3f9a21.mkv`, in the folder `[target_dirs]
encoded`. A day or a number that is still open holds nothing, as the name for good is
enough to find the film again. To encode one again, move its film away first. Leave a DVD
folder alone while it is being encoded.

A recording is held, and named with the reason, when its copy is gone, when you said
`omit`, when your answer does not count, and when the library has it: a file with its
name, or one of its show and day, unless that has the number of another episode of that
day. All of a show is held while the library cannot be asked. `-F` or `--force` takes all
the same what the library has or may have. A recording without a day can only be found
there by its name, and a file of the library that has neither a day nor a number of the
guide can be any recording: how many there are of both is said. A film in the library goes
by its file's name: what is wrong there is corrected there, not in `answers.tsv`. While a
line of `answers.tsv` that says `omit`, or cannot be read, names no recording of the lists,
nothing is encoded or imported: it may be meant for one that would be. A `#` in front keeps
such a line for later.

**Encoder interface.** `--ready` prints, and `--encode` passes on standard input, a table in
UTF-8 with a tab between the columns and a header: `disc title length dir output`. Under
`--encode` each start of the encoder gets the header and one film's row. `dir` is
the absolute folder that holds `VIDEO_TS`, `title` the title in it to encode, `length`,
`H:MM:SS`, how long that runs, and `output` the absolute path of the film to write, without
its suffix: `.mkv`, `.mp4`, `.m4v` or `.avi`. Until the film is whole, it has another name,
such as `<output>.mkv.UNFINISHED`. An encoder also gets the descriptor of a lock that it
holds until it ends, so a second one is refused. The copy of a damaged disc can have holes:
an encoder has to read on behind them, as HandBrake does with `--no-dvdnav`. One that does
all this is [my-handbrake](https://github.com/Tormen/my-handbrake), with its settings by
name: `encode = my-handbrake table encode tvDVD`.

Look at the first film before you encode a whole show. A DVD recorder may mark 16:9
broadcasts as 4:3, and everybody in the film is then too slim: use settings that say 16:9,
with HandBrake `--custom-anamorphic --pixel-aspect 64:45` for PAL.

**Into the library.** `--import SERIES` gives each encoded film of the series its name,
moves it into the show's folder for new recordings and runs your sort command, which puts
it into its season:

    S03E05 - 2017-01-23 [D-042.1] Quiz Night.mkv

Answer first what you can, such as from the discs' sleeves: until a film is moved,
`answers.tsv` says what it is; from then on its name does. Encoding need not wait.

A recording without a number in `episode` waits: its day may still be found. `-F` takes it
too, as `SxxExx`, and the sort command gives it the show's next number:

    SxxExx - [D-042.2] Quiz Night.mkv   becomes   S04E13 - [D-042.2] ...

Where the show has no next number, it says why, and the film stays; an episode you type in
`answers.tsv` helps then. A recording for which the list proposes a day, or whose day has
several episodes, waits for your answer, also with `-F`.

With recordings named, only those are moved; the sort command takes all that waits for the
show, as it always does. Then it says where each film is: `arrived`, `still waiting` in the
folder, `nowhere`, or `not known` while the library cannot be asked. Whether Plex shows it
already is said by the sort command.

To another disk a film is copied, which can take many minutes; a terminal shows how far it
is. The one in the encoder's folder then goes into the Trash, where it takes room until you
empty it.

Nothing is overwritten, and no other film is put away for you: where a name is taken, or
another file has a film's tag, the encoded film stays in its folder, all of them are named,
and you choose. What waits is sorted all the same. After a stop run the command again,
before you change an answer. Where the stop left a film in both places, it says so: put one
into the Trash.

The name in brackets is how a film is found again: keep it when you rename one. A film that
waits is yours: write its number at the start of its name and run the command again. A film
that is gone from the library is offered by `--encode` again; `--encode -F` encodes the
others again too, and the next import leaves such a second film where it is and names both.
A film whose recording is in no show's list is named too, and stays.

When a disc with a bad copy was read again, put the film made from the bad copy into the
Trash yourself: an old film is known by its copy's six characters alone, and they stay the
same where only the picture's bytes changed.

The show's folder has to be reachable from the machine that has the copies, and one catalog
imports into a library, not two. `--dry` shows each move and the command that would follow,
and does neither; whether a film is there already it tells only by its tag.

```ini
[catalog]
    sort_folder = ,new

[commands]
    sort_episodes = my-plex {{series}} --sort-new
```

`sort_folder` is the folder, in each show's own, that your sort command takes new
recordings from; it is made when it is missing.

A show the library does not have yet: `get_episode_infos` ends with a failure for it, so
`--import` runs your sort command once before any film moves, then looks up again. If the
show is known now, the import goes on; if not, its films stay where they are, and it says
so. The sort command runs on your terminal, so it can ask: `my-plex {{series}} --sort-new`
shows the new show and asks before it makes the folder, and which library it goes into when
several hold series. Over ssh that takes `ssh -t`. With `--yes` nothing is asked, and with
several such libraries my-plex makes the folder only when its own config names
`LIBRARY_FOR_NEW_SERIES`.

`--ready`, `--encode` and `--import` take a show by its list too: `quiz-night.tsv`.

**What is kept.** `.catalog/discs.json`, beside the copies, holds what was read from each
disc, so a menu is read once, and a recording keeps its row when you remove its copy.
Without that file everything is read again, from the copies that are left. It also holds
the form of the recordings' names, `recording_tag`, from the first disc or answer on, as
your answers go by them: a form that begins with a letter and holds `{{disc}}` and
`{{title}}`. To change it later, delete the file, and name the recordings anew in your
answers.

`--dry` reads and says the same, writes no list and starts no encoder. `-V` also names each
recording on the screen. While one run brings the lists up to date, another is refused;
while an encoder is at work, so is a second one, but the lists can be made and `--ready` asked.
An import is refused while another one, or its sort command, is at work.

**Exit status.** 0: done; copies that are not usable are only named. 1 with an `ERROR`:
it stopped there. When the config is refused, `answers.tsv` is gone or cannot be read, or
another run is active, the lists stay as they were. 1 without one: an answer, a menu or a
show's guide could not be read, or a list is not `catalog`'s to write; the rest was done.
2: usage. 130: interrupted. `--encode` ends with its encoder's status. `--import` ends with
0 when each film arrived or waits for an answer, also when there was none, and with 1 when a
film did not arrive, one was left for another reason, or a command failed.

---

## Monitoring

While a batch is running:

```bash
# From another terminal (the same as my-nimbie status)
my-nimbie

# Send SIGUSR1 for live status dump to stderr
kill -USR1 <pid>

# in $DATA_BASE_DIR/<user>/my-nimbie/ (see "State and log files"):
cat status      # machine-readable status
cat progress    # copy progress (updated in real time)
cat result      # per-disc result log
```

The status file contains key=value pairs: `state`, `mode`, `pid`, `flavor`,
`disc_nr`, `accepted`, `rejected`, `started`, `last_update`, etc.

`my-nimbie` alone says how full the bins are, with a run or without:

```
  Front bin:   19 of 30 (pauses after 11 more)
  Below:       0 of 15
```

No sensor sees a bin, so my-nimbie counts every disc it drops there: those of a `batch`,
of `eject go`, `reject go` and `reset --check-gripper`. **The count outlives the run**: a new
batch, after a crash or a Ctrl-C too, goes on counting where the last one stopped, and only
`my-nimbie empty` (front bin) or `my-nimbie empty below` (space below the Nimbie) sets it to
0. So say it each time you emptied one, whether a batch runs or not.

A `batch` without `--max` reads until the hopper is empty, so discs can be added on
top while it runs: once a disc has dropped and the tray is closed, the reader runs for
minutes and no wheel turns. That holds for the hopper's last disc too: once it is out, the
batch looks at the hopper again. With `front_bin_capacity` discs in the front bin (30;
`--front-bin N`) it pauses with nothing in the drive, `PAUSED: the front bin is full`,
until the bin is emptied: `y` at its terminal (`q` and `b` end the batch), or `my-nimbie empty`
(or `my-nimbie unpause`) from another one. Each of them sets the count to 0. A bin emptied
before that is told with `my-nimbie empty` too, while the batch goes on: it prints the old
and new count and after how many more discs the next pause comes.

**Only discs that were read lie in the front bin.** A `batch` accepts a disc when the reader
exited 0 and the copy is complete, or a rescue got every sector of its files. A disc that does
not mount or cannot be read drops below the Nimbie, and the batch takes the next one: the
result file says `FAILED` with the reason, its incomplete folder is renamed to
`<folder>.FAILED`, so its number can be read again (`--offset <N - 1>`), and the summary names
the numbers. It pauses as above with
`lower_bin_capacity` of them below the Nimbie (15; `--lower-bin N`), until `my-nimbie empty
below`. If the drive stops recognising a faulty disc
after the read (reporting No Media to `drutil`), the batch opens the tray to check bit 3
(stopping with ERROR 138 if the open tray reads empty), waits, closes the tray again, and
asks `drutil` again before opening to reject the disc below the Nimbie and continue with
the next one; `eject go` and `reject go` typed by hand keep their ERROR 136 stop.

`dvdbackup` by itself does not tell a damaged disc: for blocks it cannot read it writes zeros
and exits 0. So my-nimbie adds `-r a` to a `dvdbackup` in `[commands]` that has no `-r` of its
own: the read ends at the first such block, with rc 255. `-r m` in the command keeps the rest
of a damaged disc, but then exit 0 no longer says that it is complete. After a successful read,
while the disc is still mounted, my-nimbie copies the disc's own timestamps onto the copy's
`VIDEO_TS` folder and its files so the copy keeps the time the recorder finished the disc.

**A slow read is waited out; only one that stands still is ended.** A slow disc without read
errors (e.g. 2x, ~159 MB/min, 24 min for 3.7 GB) is read to its end; about 2 minutes in, when
its pace puts the end past 15 minutes, my-nimbie prints one `Slow disc:` line with the rate
and estimated time. `read_limit` (15; `--read-limit MIN`, `0` = no limit) counts only the
minutes in which the read stood still (moved less than 10 MB, the same figure `Progress:`
shows), added up over the disc. A damaged disc whose drive retries each bad spot for about
2 minutes adds up to `read_limit`; that ends the read (reason: `stood still for N min in all
(at X of Y)`). The end can come 2 minutes late, as nothing interrupts the
drive. Other flavors have no limit by themselves: an encode takes longer.

**A DVD with bad spots gives back all it can.** With `[commands] dvd_rescue = ddrescue` (GNU
ddrescue; empty: no rescue), a `readdvd` that failed because of the disc is followed by a
rescue, in `batch` and in `next`: `ddrescue` copies the raw disc into
`<folder>.RESCUE/disc.iso`. It takes the good parts first and comes back to the bad spots last.
Then your `on_load_READ_DVD` runs again, with that image as `$MOUNT_POINT`, and writes the
files as it always does. A disc whose recorder never finalised it (`drutil status`: `Sessions: 0`,
`Writability: appendable`) skips the rescue, drops below the Nimbie in `batch` (or stops in
`next`/`load`), and reports in one line that it was never finalised together with the recorded
tracks from `drutil trackinfo`.

- **Every sector of the disc's files was read:** the disc counts as read and goes to the front
  bin. The result file says `successful`, with `[rescued]`. Your `on_validate` runs on it too;
  the disc may not be mounted any more by then.
- **Something is missing:** the disc drops below the Nimbie, as every unreadable one.
  `<folder>.RESCUE/copy` holds the files with zeros where the disc gave nothing, and
  `MISSING.txt`, which names the titles, how much of each is lost, and where.

**A second try after cleaning the disc** goes on where the first one ended. Wipe the disc from
the middle straight out to the rim, put it alone into the hopper, and type the line
`MISSING.txt` ends with:

    my-nimbie next readdvd --resume '/out/042 - DVD.RESCUE'

Only what is missing is read, and the files go to `/out/042 - DVD`, whatever your naming
options say today. `--use-loaded` takes the disc already in the drive, as always; it need not
be mounted. First the disc is compared with the image: its size, and up to 32 places spread
over all the image holds. Another disc stops the run (ERROR 275), and so does an image that
holds too little to tell (ERROR 274); nothing was written.

**Good enough for you?** Give the copy its real name, `mv '/out/042 - DVD.RESCUE/copy'
'/out/042 - DVD'`, and put the rest of `.RESCUE` into the Trash, with `/out/042 - DVD.FAILED`,
the first read's half. Each lost place costs about half a second of picture more than its own
length (measured 2026-12-23 by decoding, not in a player); the times in `MISSING.txt` count
that in.

**Read it anew instead?** A saved rescue stops a plain read into the same folder before it
starts (080), so nothing is mixed; `--force` puts it into the Trash, with `<folder>`.

**The drive loses the disc at a bad spot,** though it lies in it: my-nimbie opens the tray,
waits, closes it again, and the rescue goes on: from the disc's other end, then from the middle
of the longest stretch not tried yet, again and again, and last at the edges of the bad spots.
Should another disc lie in the drive then, the run stops (ERROR 275), as above.

**A disc macOS does not mount** within `mount_timeout` goes to the rescue at once: it reads the
raw disc. Its folder's name then lacks what only the mounted disc tells (`{{DVD_TITLE}}`).

**A film behind the end of the disc:** the drive can show a disc as shorter than its own list of
files says. What lies behind that end cannot be read this way; my-nimbie names the files, and
`MISSING.txt` says how much it is and that wiping does not help there.

**It ends** when nothing is left to try, or when it stood still for `rescue_limit` minutes in
all (30; `--rescue-limit MIN`, `0` = no limit), counted as for `read_limit`, anew after the
failed read. Ctrl-C ends it too, with the disc in the drive (WARNING 079 names the line that
goes on).

**No rescue** runs

- under `--pause-on-err`: there a person decides about a failed read, as always;
- when the target has no room for image and copy (twice the disc), or the disc's size cannot be
  told (both said);
- when the reader failed for another reason than the disc, or ended with 0 and the check of the
  copy refused it;
- for other flavors than `readdvd`.

It is meant for discs without copy protection. `dvd_rescue` set and not found stops a run
before its first disc (ERROR 273).

A `batch` stops instead, the disc in the drive:

- at `stop_after_failures` unreadable discs in a row (3; `--stop-after-failures N`): then
  the drive may be the cause;
- when the disc is not the cause: the target folder is gone, not writable or full, or the
  reader did not run;
- under `--pause-on-err`, at the answer `stop`.

`next` reads one disc and drops none: a failed read stays in the drive.

A `batch` that ends normally closes with `Batch ended: <why>`, then
`Processed: <n>`: the number of disc lines it wrote to the result file. `<why>` is
`--max N reached`, `max_discs N reached (config)`, `the hopper looks empty`, or
`q typed while the front bin was full` (or the space below the Nimbie) at a bin's
pause. The batch decides "empty" from bit 1 alone, read once the hopper's last disc
is out of the drive, and a disc lying flat in the hopper reads 0 too, so the line
before it names the raw bits and says to look:

```
  #208: bit 1 reads 0 (0000001xx) after #208 was out: the hopper looks
  empty; a disc lying flat reads 0 too: look
```

When the load for the next disc finds bit 1 at 0 with the tray out, no disc is
placed and the line reads `at #209: bit 1 reads 0 (0000011xx) with the tray out:
the hopper looks empty, no disc placed; ...`. Under `--dry` it reads `#3: [DRY-RUN]
the demo hopper is empty after #3`. `next` ends with the line `#208: bit 1 reads 0 (...)
after #208 landed: ...` when bit 1 read 0 once its disc lay on the tray.

A `batch` or `next` that stops on an error ends with the summary, then its stop, last:
`ERROR <code> [<rc>]: stopped at <what>: <where the disc is>`, what is known, a `-` line
each, and `How to go on:` with the steps numbered, or a `-` line per choice; no line is over
100 columns unless a path or a command is. The status file then says `state=stopped` and
`stop=<code> <place> <disc>` (`-` for no place, `?` for no disc number), and the result file's
last line is `STOPPED <code>`. Its `cli=` (the command line as typed, shell-quoted) and
`max_discs=` (the run's limit, 0 for none) let a later verb name the run's command again. The stop line comes after the status collector's
last read, up to 25 s after the summary; when that read has not ended by then,
the line says so. A run that ends normally while that read has not ended after
25 s prints the warning "the status collector's read had not ended after 25 s;
the USB interface is left to the kernel", its rc unchanged: my-nimbie then closes
nothing under the read and exits at once, and the kernel releases the interface.
After a stop nothing is sent, by any thread: a stop in the
status collector is raised by the run before its next USB write or `drutil tray`,
and the collector writes nothing after a stop of the run.

One verb uses the Nimbie at a time. Every verb that opens USB or runs `drutil` or
`diskutil` holds `run` (see "State and log files") for its lifetime: one that moves
(`load`, `next`, `batch`, `eject go`, `reject go`, `open-tray`, `close-tray`, `reset
--sign-and-reset`, `reset --check-gripper`) alone, the others (`status`, `reset`,
`probe`, `unmount`) shared. Plain `eject` and `reject` print the plan: they open
nothing and take no lock.
Beside a run that moves, a second such verb refuses with ERROR 087, its line ending
"load by <user> since <time>; next: wait, or `my-nimbie cancel` as <user>" (and,
when that run is stopped by Ctrl-Z, "`kill -CONT <pid>` lets it go on"); beside a
read-only verb, a verb that moves refuses with ERROR 088; `status` prints the status file and skips its USB look ("USB look
skipped: a live run <pid> (<verb>)"). `--dry` takes no lock but refuses the same.
`monitor` reads files and performs read-only USB bus enumeration (no writes,
no device open/claim), holding no lock. `my-nimbie cancel` sends SIGINT to
the run that holds `run`, when it is the invoking user's (ERROR 064 when nothing
holds it); `accept`, `retry` and `stop` answer only a paused run that still holds
it (ERROR 095 otherwise, no command written). `reject` answers no paused run.

A reader a killed run left behind (its parent gone, its process group still
running) refuses the next verb that moves, and `unmount`, with ERROR 097: "a reader
(group <P>, user <U>) still reads the disc; next: `kill -TERM -<P>` as <U>"; after a
`pause` the group is stopped, and the next names `kill -TERM -<P>; kill -CONT -<P>`.
`status` prints that line. `pause` sets the pause flag and stops the reader's group,
`unpause` removes the flag and resumes it; with no live reader each says so ("no
reader to suspend (<why>)"), rc 0. Both act only on the invoking user's run (ERROR
099 otherwise). In 2.4 `pause` holds before the next load only: the disc just read
is still dropped; touch a bin only once the batch prints `*** BATCH PAUSED ***`.

The marker, `open-tray` and `close-tray` under it, and `reset --check-gripper` are in "Error Recovery".

### The status log

`batch` and `next` (not `--dry`) start the status collector, which reads `GET_STATE`
every 0.1 s and appends one JSON line per read to `status-log.json`, or the file
`[batch] status_json` names (the run before is kept as `<file>.OLD`); `status` and
`monitor` read the same file, from its end. Each line holds `ts` (when the read
returned), `usb` (`normal`, `bootloader` when `04D8:000B` is enumerated, or
`offline`), `hw` (the four named bits and `raw`, the state string between the braces),
`batch` (the status file's `state`, `current` and `disc_nr`) and the `progress` line
at that moment. When no batch is writing, `monitor` polls USB bus enumeration every
0.1 s (read-only, never opening or writing the device) and prints `usb normal`,
`usb bootloader` or `usb offline` on every change. A `monitor` left running across
runs follows the new run: when the
file it reads was renamed to `.OLD` (or cut shorter), it says
`new run: <file> was rotated to .OLD; reading the new one from its start` and goes on
in the new file.

A line whose `raw` differs from the last one written also holds `changed`, one item
per differing position, bit N being the Nth character of `raw`, from 0 (the
numbering of "State Bit String Format"):

```
{"ts": "2026-12-20_2314.05.123", "hw": {..., "raw": "0010001xx"},
 "changed": [{"bit": 2, "from": "0", "to": "1"}], "batch": {..., "current": "reading"}, ...}
```

The first line of a run is the baseline and has no `changed`; a failed read (`hw`
holds `error`) keeps the baseline it had. Nothing is debounced: a bit that flips
for one read gives two lines with `changed`. `my-nimbie monitor` prints under such
an entry one line per bit, with the phase and progress:

```
23:14:05.12  BIT CHANGE bit 2: 0 -> 1  ({0010001xx})  reading    #7  copy 12%
```

This is passive observation: it uses the reads the collector makes anyway and
sends nothing more. It exists for the bits no one understands yet (0, 2, 6, 7, 8;
see "Observations with an empty machine"): when one moves, the line says when and
during what. Afterwards: `grep '"changed"' status-log.json` (or `.OLD`), then the
lines around it for the condition.

---

## Filming the Nimbie

`[commands] film` names a command that films while another one runs, e.g.
[my-camera](https://github.com/Tormen/my-camera):

```ini
[commands]
    film = my-camera film nimbie hopper --     # empty: nothing is filmed
```

my-nimbie puts it in front of every movement of the mechanism (a load, an eject, a reject, the
tray, the ACCEPT of `reset --check-gripper`), in a batch too: one film per movement, begun before
it and ended after it. The reading of a disc is not filmed. Any command works that runs the
command given behind it, as `time` or `nice` do.

```
$ my-nimbie load
Loading next disc...
  film: nimbie: pan 30 tilt -10 (preset 1 hopper) [read back: 30, -10; 0.4 s]
  film: nimbie: /var/db/me/my-camera/films/2026-12-22/140210-nimbie.mp4 (18.2 MB, ...)
  Disc loaded and mounted.
```

- **A film never stops a movement.** One that cannot be made, or has not begun within 30 s, is a
  WARNING with the command's own reason, and the disc is loaded:

  ```
  WARNING: this load is not filmed [film rc 1]:
    ERROR 012 [1]: nimbie: no camera whose name starts with "USB Camera"
  ```

- **It ends with the movement**, also when that stops with an error or my-nimbie is killed: the
  command that is filmed only waits for my-nimbie. A question asked within a movement, such as the
  one at a disc that hangs, is filmed until it is answered.
- **It costs time:** a movement waits until its film has begun, and my-nimbie until it has ended
  (at most 60 s).

---

## Error Recovery

A disc a v2.3 run may have left in the mechanism is asked for by the first 2.4
command on a machine: "Upgrading from 2.3".

### Exit codes

| rc | Meaning |
|----|---------|
| 0 | done |
| 1 | a stop or an error (its `ERROR <code> [1]` line) |
| 2 | usage: a verb, flag or value my-nimbie does not take |
| 130 | a signal: Ctrl-C, SIGTERM, SIGHUP, SIGPIPE (closed pipe) or `my-nimbie cancel` (below) |

### Running with -O

my-nimbie refuses `python3 -O` and a set `PYTHONOPTIMIZE` with `ERROR 226 [1]`,
before it touches the device: -O strips the asserts that guard its motions and its
stop records. Run it as `my-nimbie ...` or `python3 my-nimbie.py ...`.

### Ctrl-C and other signals

Ctrl-C finishes the motion in progress, then stops (rc 130); its line (a `WARNING`,
not an `ERROR`) can come up to 125 s late, during PLACE's USB read; run under nohup
or tmux. This holds for SIGINT, SIGTERM and SIGHUP in every verb that moves (a SIGHUP ignored at the start, as under
nohup, stays ignored; on a SIGHUP the output goes on into the log file of `-L`, else
nowhere); the run writes `stop requested: finishing <what>` at once and stops at
its next check point: before its first motion and after its last, between the
open and PLACE (the empty tray closed first), before each reader, in the pause
waits, and in the wait for the mount. Every other verb exits 130 at once and says in one line
where it stopped and what that leaves:

    my-nimbie catalog: interrupted (SIGINT) while asking for the guides; the lists stay as they were
    my-nimbie status: interrupted (SIGINT); nothing moved

Ctrl-C (or `my-nimbie cancel`, which sends SIGINT to the run) during a read
ends the reader and leaves the disc in the closed drive: the reader runs in its
own session, so the signal reaches only the run, which sends SIGTERM to the
reader's process group, and SIGKILL 10 s later if any of it still runs. The run
then stops with `WARNING 079 [130]: stopped at the read`, naming the signal
(`SIGINT`, `SIGTERM`, `SIGHUP`, or `SIGPIPE`); the disc is not rejected.
While the reader runs, a second Ctrl-C does not cut that short.

**Closed stdout/stderr pipe:** if a verb that moves (`batch`, `next`, `load`,
`eject go`, `reject go`, `open-tray`, `close-tray`) writes to a pipe whose
downstream reader exits (`my-nimbie batch readdvd -L run.log 2>&1 | head -n 3`),
stdout and stderr are line-buffered and redirected on the first `BrokenPipeError`
to the `-L` log file (appending directly, since `tee` exits on `SIGPIPE`) or to
`/dev/null` when no `-L` log is active. `my-nimbie` then treats the closed pipe
as a `SIGPIPE` stop request: any in-flight motion finishes cleanly, a running
reader's process group is ended by the watchdog, the run stops with `WARNING 079
[130]` (during a read) or at its next check point (rc 130) naming `SIGPIPE`, and
the stop line still reaches `-L`.

**A pause has no time limit.** Wherever my-nimbie waits for a person (a hanging disc, the
question after one, a full bin, `my-nimbie pause`, a failed read under `--pause-on-err`) it
waits as long as it takes and says so; Ctrl-C ends the wait, and with it the run, as above.

### Where the disc is, and what comes next

A stop names one of seven places, then how to go on (the column `next:`). In a run it names the
run's command again as typed -- `--config`, `-t` and every other flag kept -- then `--offset <M>`
(M = N - 1, so it starts at #N), `--max <the discs left>` when the run had a limit, and the flags
the place needs. The limit is the run's `--max`, else the config's `max_discs`; with none left the
next says so: "nothing more: the run's `--max 5` ended at #210" (or "`max_discs = 5` (config)").
Under `--resume DIR` the line keeps that instead of `--offset <M>`: DIR says the disc's number.
`#?` is a disc whose number is not known. Every next that sends you to check-gripper reads,
in full, "(hopper empty; if ERROR is lit or flashes: nothing else to send)
`my-nimbie reset --check-gripper`".

| Place | Where | `next:` |
|-------|-------|---------|
| D | #N in the closed drive, not known to be read | `my-nimbie <the run> --offset <M> --use-loaded` reads it again; or `my-nimbie reject go`: below the Nimbie, recorded UNVERIFIED |
| T | #N on the open tray, nothing held | `my-nimbie eject go` (front bin, UNVERIFIED); or `my-nimbie close-tray`, then `my-nimbie <the run> --offset <M> --use-loaded` |
| G | #N must be taken out by hand; a HAND marker is kept | take #N off the tray or out of the drive (`my-nimbie open-tray` first), look at the dropper and the cam wheels and take out what you see; then `my-nimbie close-tray` and check-gripper |
| M | #N may be in the mechanism; a marker, if any, is kept | wait until the time it names while the marker is young; look at the gripper, the dropper and the cam wheels and take out what you see; with the tray out, `my-nimbie close-tray`; then check-gripper |
| H | bit 4 reads 1 and nothing explains it; a HAND marker is written | take out by hand what you see on the tray, in the dropper or the cam wheels; then, the tray closed, check-gripper |
| U | a USB write or read failed (or no Nimbie is enumerated) | the look first; a lit or flashing ERROR: nothing else to send; in bootloader mode `my-nimbie reset --sign-and-reset`; else the LED checks and the replug, then 36 s; then, with a marker, check-gripper, else the command again |
| N | nothing moved, nothing in hand (1) | fix what the line names; then the command again |

When the run's READ-OK line names the disc of a D or T stop, the disc was read before the
stop, and the place says so: "#N in the closed drive, read (its READ-OK line)", "#N on the
open tray, read (its READ-OK line), nothing held". Its next takes it to the front bin and
starts at the disc after it: "`my-nimbie eject go`: front bin, recorded successful (read
before the stop); then `my-nimbie <the run> --offset <N> --max <the discs left>`" (T: "(front
bin, recorded successful)"). A stop whose own next says what to do first -- 119, the tray
that did not open: "check the drive" -- keeps it and adds "; recorded successful once it
leaves". Check-gripper's D and T lines, with no marker, name the recorded stop's disc the same
way.

(1) An N stop after the tray moved says so instead: "the tray went out and back in empty,
nothing in hand" (134, the hopper empty; 175, 177, 179 and 189, a stop request after the
empty tray closed), or "the tray is out and empty, nothing in hand" (129, the marker not
written before PLACE).

No text says to switch the Nimbie off while a disc may be in it; only check-gripper's
two cases of bit 4 still reading 1 (below) say to switch it off and on, with the
Nimbie emptied and looked at.

### What a verb that moves does, by what it finds

Before any motion, `load` (its first step) and `eject go` / `reject go` decide by
the marker and the state, top down, the first match deciding:

- a PLACE, LIFT or REJECT marker: refused before USB (M); a HAND marker: refused (G);
- the state read fails: U; a reply out of shape: M, a HAND `#?` marker written;
- bit 4 reads 1: H, a HAND marker written;
- the tray closed and no disc seen: `load` goes on; `eject go` and `reject go` stop
  N (the drive shows no disc: `my-nimbie open-tray` first if one is there);
- the tray closed and a disc seen: `load` stops D; `eject go` and `reject go` open
  the tray and lift it;
- the tray out with a disc on it: `load` stops N (`my-nimbie close-tray`, then
  `--use-loaded`); `eject go` and `reject go` lift it;
- the tray out and empty: both stop N.

A disc is *seen* on the open tray at bit 3; in the closed drive when bit 3 reads 1
or `drutil status` shows media: `load` and check-gripper ask it once bit 5 has held
0 for `load_settle_time`, twice, 1 s apart; `eject go` and `reject go` once. A failed
`drutil status` stops N.

`load` then opens the tray and polls bit 3 for 5 s (a disc on it: T; bit 4: H).
With the hopper empty it closes the tray and stops N (ERROR 134, its line naming the
motion in place of N's where: "stopped at load: the tray went out and back in
empty, nothing in hand; bit 1 reads 0 (0000011xx) with the tray out: the hopper looks
empty; a disc lying flat reads 0 too: look"; later in a batch the run ends, rc 0). Else it writes the
PLACE marker and sends PLACE once (again only at a person's `r`, below), reading its reply for up to 125 s: `AT+S07`
(no disc left in the hopper) or `AT+O` (more above it) with the disc on the tray
removes the marker and closes the tray; `AT+S00` with a person at the terminal starts
the guide below; anything else stops M, the marker kept and the tray out.

Each verb's tray opens by `drutil tray eject`, then bit 5 must read 1 at two reads
1 s apart within 15 s; when it does not, the verb stops at the tray (ERROR 119)
and the line names what drutil answered after the bits: "`drutil -drive 1 tray
eject` rc 0", "... rc 1: <its first stderr line>", or "... failed: <why>" (a
timeout, drutil missing). If `drutil tray eject` is still waiting after 15 s
(for example while a macOS file system probe such as `ufsd_ExtFS.util -p diskN`
checks the disc), the run waits it out instead of killing it, prints the program
holding the disc (or waits up to 5 min when no holder is seen), retries every
5 s if `drutil` returns while a program still holds the disc, and goes on once
the tray opens; Ctrl-C ends the wait cleanly and kills the waiting `drutil`.

`eject go` and `reject go` then poll bit 3 for 5 s (no disc: G, a HAND marker),
write the LIFT marker and send LIFT. `AT+O` with bit 3 then reading 0 and bit 4
reading 1 lifted the disc: the tray closes, the drop follows (ACCEPT to the front
bin, REJECT to the lower one) and bit 4 is polled for 10 s: 0 ends it and removes
the marker, still 1 stops M. `AT+O` with the disc still on the tray stops
G (HAND `lift-failed`); any other reply M; a USB error U.

`AT+O` with bit 3 and bit 4 both reading 0 after the 16 s settle stops G (ERROR
224) with a HAND marker: the bits show the disc neither on the tray nor in the
gripper, and nothing is dropped. In `batch` and `next` the disc was read, and its
READ-OK line is written before the stop. The next says to look in the gripper and
on the tray, take a disc seen there out by hand onto the bin the verb was taking
it to (the front bin; the lower bin for `reject go`), then `my-nimbie close-tray`
and `my-nimbie reset --check-gripper`. It names the disc "read: its READ-OK line"
only when it was read. The three filmed runs of 2026-12-20 all read bit 4 1.

After a read, `batch` and `next` unmount the disc before anything moves (`diskutil
unmount`, then `diskutil unmount force` when that is refused or takes more than 30 s).
While macOS still keeps it mounted, the run waits, however long that takes: it tries
again every 10 s, says so at the first failure and every 5 minutes, and goes on by
itself once it works:

```text
  WARNING: macOS keeps #501 mounted, for 1m 00s so far: `diskutil unmount force <mount point>`
    timed out after 30 s
    - a file on it is open in: Finder (pid 88)
    - it is tried again every 10 s; the run goes on by itself once it works
    - Ctrl-C ends the run, the disc in the closed drive
  #501 is unmounted after 1m 12s: the run goes on
```

`lsof` names only your own programs; it answers "none of your programs" when macOS
itself is busy with the disc. A Ctrl-C during the wait stops D (WARNING 225 [130]) with
the disc in the closed drive and its READ-OK line written: `my-nimbie eject go` then
takes it to the front bin, recorded successful. A disc that could not be read waits the
same way before it drops below the Nimbie (WARNING 227 [130], its FAILED line written).

`batch` does not start with the tray out (ERROR 159: look, then `my-nimbie
close-tray`). On a battery-powered Mac, `batch` checks `pmset -g adapter` and `pmset -g
batt` before each disc and waits (saying why in one line; Ctrl-C stops with WARNING 283
[130]) while power is too weak: see "A Weak Charger Empties the Battery Under a Run"
in the crash log. A run's start asks `drutil status` when the tray is in and bit 3
sees no disc; its failure stops N (ERROR 127) before anything moves. Under
`--use-loaded`, a closed drive that shows no disc stops N (ERROR 218: "stopped at
--use-loaded: the drive shows no disc (000000000; `drutil status`: No Media); ...;
next: `my-nimbie open-tray` and look: a disc on the tray: `my-nimbie close-tray`,
then `<the run> --offset M --use-loaded`; none: `my-nimbie close-tray`, then `<the
run> --offset M`, which starts at #N"); `next` with a disc on the open tray stops T
(ERROR 160); `batch`'s remount of a disc in the drive that is not mounted runs only
with bit 4 reading 0 and media, and closes only once bit 3 shows the disc on the
open tray (else G, ERROR 162, a HAND marker).

`open-tray`, `close-tray` and `reset --check-gripper` decide by the marker (below).

### A disc that hangs in the hopper

**It depends on the disc model:** of the two loaded so far, one hung at 8 of 12 loads, the other at
none of 47 (the count: 2026-12-23 11:44, below). **Why, as the owner concludes (2026-12-23): rough
rims.** Such discs do not slide smoothly through the black ring below the white wheels: some hang
there, others pass but nearly hang. What differs between the two models (rim, thickness, diameter)
has not been measured. Acronova
and another owner name two more causes: discs that are not standard size, very thin or very thick,
and discs that stick together ([Other sources on jams](#other-sources-on-jams)).

`AT+S00` to PLACE means the disc did not reach the tray: every time this was filmed, it
hung on a cam wheel or on the black ring below the wheels. What brings it down:

1. Take out every other disc above it.
2. **Tray out:** ease the disc's stuck side towards the middle, off the wheel or the
   ring, then down, until the disc drops flat onto the tray.
3. **Tray closed** (it closes by itself within minutes): never push, the disc would fall
   into the machine. Lift it out from above.

With a person at the terminal (stdin is one, the run in its foreground) `load`, `next` and
`batch` print these steps on stderr, read the state twice a second and wait for a key:

- **`r`, retry the load:** you took the disc out and pressed it back into place between the
  three white wheels, with no other disc above it. my-nimbie sends PLACE again, once, with a
  disc seen in the hopper (bit 1) and none on the tray (bit 3) or in the gripper (bit 4).
- **`o`, on the tray:** the disc lies flat on the tray, which bit 3 confirms; the tray closes
  and the run goes on with that disc. No sensor shows whether it lies flat or where the
  hands are, so only the key closes the tray.

After either the discs taken out can go back into the hopper. PLACE is never repeated without
`r`, and a key pressed before the question is dropped. When the Nimbie closes the tray under the
hanging disc, the wait goes on: `r` then opens the tray first, and loads only when no disc is
seen on it. Ctrl-C stops M with WARNING 219 (rc 130), `b` with WARNING 280, the marker kept.

**The next start asks.** Under a finished `PLACE` (or `HAND from-place`) marker, `load`,
`next` and `batch` at a terminal look first:

- With no disc on the tray, in the drive (`drutil status`) or in the gripper: they say what
  each sensor shows and ask whether to load. `y` removes the marker, closes an open tray and
  loads; `n`, Esc, `q` and `b` move nothing and keep the marker (rc 1).
- With a disc on the open tray (`bit 3 = 1`, `bit 5 = 1`, `bit 4 = 0`): no need to empty the
  hopper. They show what each sensor sees (including the hopper) and ask whether the disc lies
  flat and hands are clear. `y` re-checks the tray sensor, closes the tray, removes the marker,
  waits `load_settle_time` for the drive to mount that disc and reads it (or mounts it for
  `load`), skipping a second `PLACE`; `n`, Esc, `q`, `b` or Ctrl-C move nothing and keep the marker.

A disc seen in a closed drive, held by the gripper (`bit 4 = 1`), any other marker, or a start
with nobody at the terminal is refused with ERROR 105.

With nobody there (a batch under `nohup` or `&`, a script) the run stops with ERROR 132, whose
next names the same steps. `status` under that marker says "A disc may hang in the
hopper, above the OPEN (or CLOSED) tray": the bits read as in an empty machine.

### Words written at a question

Every question of a run that moves discs has two more keys (py/my-term's prompt, `my_term.py`, a
part of the installed copy; ERROR 279 when it is missing):

- **`w`, write:** a note, pictures too; Ctrl+S saves it, the question is asked again, and the note
  goes with your answer.
- **`send [b]ack`** sends the question back with your reason and ends the run as the question
  says. Without a reason it is asked again.

Nothing moves while you write. The words are kept in
`$DATA_BASE_DIR/<user>/my-nimbie/words/<date>_<time>.txt`, with the question and how it ended:

    my-nimbie: disc #372 hangs in the hopper
    answered o: the disc is bent

`[commands] send_words` is a command that gets them too: that text as one argument, then
`--file <picture>` for each picture. It has 30 s, and no motion waits for it; when it fails, a
WARNING says why and names the file. Empty (the default): the file alone.

Keys are small letters. Several at once (a paste) count as none.

### A tray that does not close

After `PLACE` lands a disc on the open tray (`bit 3 = 1`), `drutil tray close` can return rc 0
while the disc lies slightly off centre (one side resting on the edge of its recess — 5 mm off
is enough to stop the tray). The tray meets resistance, stops after a fraction of a second, and
goes back out (observed 2026-12-23 on disc #417: `AT+O` landed one disc, `drutil -drive 1 tray
close` returned rc 0, the tray bumped back out and bits stayed `1101011xx` for 19 s; the disc
lay about 5 mm off centre under a pile of 15 discs in the hopper, invisible until the pile was
lifted out; once centred and the tray closed by hand — bits `0000001xx` — the disc read with
rc 0).

my-nimbie does not retry closing on its own, but for a tray the drive opened by itself during a
rescue (below). At a terminal, `load`, `next` and `batch` report
what happened (with the bits and `drutil`'s exit status/error) and guide you through the steps:

1. Lift the other discs out of the hopper as one pile: they hide the disc on the tray (omitted
   when bit 1 = 0, i.e. no other disc in the hopper).
2. Move the disc to the middle of its recess until it lies flat, and take away anything else in
   the tray's way.
3. Put the pile back in the same order (omitted when bit 1 = 0).

Then close the tray by hand or press a key (`Ctrl-C` stops cleanly at `T` with `WARNING 230`,
`b` with `WARNING 281`, rc 130):

- **Close the tray by hand:** once bit 5 holds 0 for 4 s with the disc in it, my-nimbie notices
  it without a key and goes on to read the disc (no second `drutil tray close`).
- **`o`, on the tray:** the disc lies flat and your hands are clear; my-nimbie sends
  `drutil tray close` and goes on with that disc.
- **`s`, skip:** you took the disc off the tray (refused while bit 3 still reads 1). my-nimbie
  closes the empty tray, records the disc `SKIPPED` (not read, keeping its number so the next
  disc does not take it), sends nothing to any bin, and `batch` continues with the next disc.

No offered way on uses `eject go`: the front bin holds only discs read with rc 0, and the
gripper must not be sent onto a disc known to lie off centre.

With nobody at the terminal (or in `my-nimbie close-tray`), the run stops with `ERROR 120`,
naming the same steps, then `my-nimbie close-tray` (or closing the tray by hand) and the
command that reads the disc with `--use-loaded`.

**A tray the drive opens by itself.** While a damaged disc is rescued, the drive can put its tray out
unasked, with the disc on it. That is no disc off centre, as the tray had closed before: my-nimbie says
so and closes it once more. If it opens again, the run stops with `ERROR 278`, the disc on the open tray.

### The close rule

2.4 closes the tray by itself only with bit 4 just read 0 (or 1 explained by a
marker) and bit 3 0, or 1 for the disc it just placed or opened out: in `load` once
the hopper read empty and after `AT+S07`; in `eject go` and `reject go` after the
lift, before the drop; in `batch --use-loaded`'s remount; on `y` at the open-tray
prompt under a PLACE marker; at a stop request
between the open and PLACE; and once in a rescue, when the drive opened the tray by
itself with the disc on it. Every other close is `my-nimbie close-tray`, your act.

### Bit 4

Bit 4 is read as "a disc may be held". It read 1 after each LIFT that answered `AT+O`
(three filmed runs, 2026-12-20) and stayed 0 with the disc in the gripper after the
LIFT that answered `AT+S12` (2026-12-19), so 2.4 never places on bit 4 reading 0
alone: with no marker, the last motion of the gripper was a drop that answered `AT+O`, or check-gripper's ACCEPT.
Bit 4 reading 1 is explained by a LIFT, REJECT or HAND marker with no disc seen.
Every decision read that shows bit 4 reading 1 with no marker writes a HAND marker
(`#N`, else `#?`) before any motion, and no verb that moves runs on it again before
check-gripper. The status collector's reads write nothing.

### The marker

The marker `disc-in-mechanism` lives in the folder every user shares
(`$DATA_BASE_DIR/my-nimbie/`, see "State and log files"): there is one mechanism,
so one user's marker holds every user's verbs. It is one line: the disc (`#N`, or
`#?`), its time, its step (PLACE, LIFT, REJECT or HAND, with why a HAND was
written), the state read, the writer's pid, and `motion=` while a motion runs. A
PLACE marker goes once the disc landed, a LIFT or REJECT marker once the drop answered and bit 4
reads 0; a HAND marker stays until check-gripper.

`status` prints the marker first, `marker <path>: #N since <t> at
<step>`, followed by "; in flight: <verb> pid <P>" beside a live run, by "; wait
until <t>" while the motion it names may still run, by the ahead text while its
time lies ahead of the clock, else by "; next: (hopper empty; if ERROR is lit or
flashes: nothing else to send) `my-nimbie reset --check-gripper`". Every status
file a run writes holds `markers=yes`: that run writes the marker before each
motion of the gripper and the dropper, so with such a file and no marker the
mechanism was at rest.

A verb that opens USB reads the marker first. While its motion may still run (a
PLACE 125 s, any other motion 36 s; an unreadable marker 125 s from its file's
time) every such verb refuses with ERROR 101, "next: wait until <t>, then the
command again"; `status` skips its USB look ("the marker is young until <t>") and
`unmount` prints the marker line and goes on. A marker's time more than 5 s ahead
of the clock is reset to now by a verb that moves, which says so; the others
refuse with ERROR 102 ("a verb that moves (`my-nimbie close-tray`) resets it").
An unreadable marker is replaced by a verb that moves with a HAND `#?` marker and
ERROR 104, which names the look; its content is kept as
`disc-in-mechanism.unreadable-<time>`. A read-only verb refuses it with ERROR 107.
Beside any marker `load`, `next`, `batch`, `eject go` and `reject go` refuse with
ERROR 105 (plain `eject` and `reject` print that refusal with their plan), but for a load
at a terminal after a hang, which asks ("A disc that hangs in the hopper");
`open-tray` and `close-tray` go on. `reset --sign-and-reset` under a marker
asks the look once (ERROR 106) and sends at the next call; it writes a HAND `#?`
marker when there is none and marks the marker `motion=RESET` at its RESET_DEVICE,
which the next verb's first state read ends.

`open-tray` and `close-tray` move the tray under a marker: they leave the marker
in place and only end its `motion=` once the tray moved (which also clears the last
run's recorded stop). `reset --check-gripper` with the hopper empty is the one
command that removes a PLACE or HAND marker. A failed state read stops U, a reply
out of shape M. Under a PLACE marker they move nothing: the marker becomes HAND
`from-place` and ERROR 156 asks the look at the dropper; the next call moves.
Under a marker whose last motion may not have completed they ask the look once
(ERROR 157) and move at the next call; `close-tray` with a disc on the open tray
then stops G (ERROR 158), the marker HAND `seen`. Bit 4 reading 1 with no marker
writes HAND `#?` first. Each rewrites the marker with `motion=OPEN` or
`motion=CLOSE` before `drutil tray` and drops `motion=` (not the marker) once the
tray moved. With a marker and no Nimbie enumerated, a verb that connects to the
Nimbie stops U (ERROR 152), the marker kept.

### `reset --check-gripper`

`reset --check-gripper` is the marker's last exit, and the one next of every
stop that leaves a disc in the mechanism (M, G, H, U with a marker, R). It wants
the hopper empty and no lit or flashing ERROR (then nothing else is sent: what
ACCEPT does to a jammed cam ring is not observed). After the refusals above it
reads the state (a failure U, a reply out of shape M), then looks: with the tray
out at bit 3, closed once bit 5 held 0 for `load_settle_time`, then at two `drutil
status` reads 1 s apart. Under a PLACE marker it sends nothing: the marker becomes
HAND `from-place`, and the look at the dropper is asked (ERROR 156). A disc seen
with no marker (or HAND `from-place`) and bit 4 reading 0: it prints where the
disc is and removes the marker, rc 0; with bit 4 reading 1: G (ERROR 163), a HAND
marker; under any other marker: G (ERROR 158), the marker HAND `seen`. With the
tray out (ERROR 164) or discs in the hopper (ERROR 165) it refuses; under a marker
whose last motion may not have completed it asks the look once (ERROR 157). Else
it writes the marker (HAND `#?` when there is none) with `motion=ACCEPT`, reads
DIAG, sends ACCEPT once, polls bit 4 for 10 s, reads DIAG again, prints the raw
replies and says what it found: AT+O with bit 4 then 0 put the held disc on top
of the front bin (a result line `UNVERIFIED` for #N; an unknown disc, a disc from
a PLACE or one a person took off the tray, rc 1); S03 with bit 4 0: the gripper is
empty; bit 4 still reading 1 after either (ERROR 169, 170) keeps the marker and
names the one case to switch the Nimbie off and on, with the Nimbie emptied and
looked at; any other reply stops M (ERROR 168), a USB error U. Once ACCEPT was
written it clears the last run's recorded stop. With a marker and neither id
enumerated it stops U (ERROR 152); in bootloader mode N (ERROR 085).

A U stop whose Nimbie is enumerated asks whether `04D8:000B` is (it only
enumerates): then its next names the bootloader and `reset --sign-and-reset`
instead of the ERROR LED's branch and the replug.

### Double Disc Loading — Prevention

The Nimbie has **no hardware detection** for double-loaded discs. Two discs can
enter the drive simultaneously in two ways:

**1. Software retry without state check (primary cause):** USB instability can
cause the PLACE_DISC polling loop to miss the `disc_in_tray=True` transition —
the mechanism fired and the disc landed, but USB dropped before the state could
be read. Without a pre-retry state check, the next PLACE_DISC attempt drops a
second disc onto the first.

**Prevention:** 2.4 sends PLACE once and never retries; it refuses PLACE while
bit3 or bit4 reads 1, the drive shows media, or the marker exists; it waits 5 s
after each open for a late bit 3.

**2. Static cling (physical):** The lacquered surfaces of DVD/CD media can
develop electrostatic charge, causing two discs to stick together in the hopper
stack and drop as a unit when PLACE_DISC fires. The iromlab guide (Royal Dutch
National Library's official Nimbie imaging tool) warns: *"Pay special attention
to only load one disc at a time — look out for discs that are stuck together."*

**Prevention:** Fan the discs before loading if static cling is suspected.

**If two discs load** (a rattling sound from the drive): press Ctrl-C: the run
ends the reader and stops with the discs in the drive; then `my-nimbie open-tray`,
take both off by hand, `my-nimbie close-tray`, put them on top of the hopper one
at a time, and run again with the stop line's `--offset` (without `--use-loaded`).
Switch the Nimbie off only if the rattling goes on after Ctrl-C. 2.4 does not
detect a double load.

---

### Disc Stuck in Drive (after crash)

```bash
my-nimbie status              # Detects crashed process, shows disc location
my-nimbie <verb> <flavor> --offset <M> --use-loaded   # Read the disc in the drive again (<M>: its number - 1)
my-nimbie eject go            # Or: the disc to the front bin, UNVERIFIED (read: successful)
my-nimbie reject go           # Or: the disc to the lower bin, recorded UNVERIFIED
```

### Nimbie in Bootloader Mode

```bash
my-nimbie reset --sign-and-reset    # PROGRAM_COMPLETE + SIGN_FLASH x2 + 60 s + RESET_DEVICE
my-nimbie status                    # Verify recovery
```

### Device Diagnostics

```bash
my-nimbie reset --diagnostics     # Show state bits, DIAG values, LED status
my-nimbie -V status               # Verbose status with hardware diagnostics
```

---

## Nimbie NB21 USB Protocol Reference

This section documents the reverse-engineered USB protocol for the Acronova Nimbie
USB Plus NB21 (internally identified as "NT21"). The protocol is completely
undocumented by Acronova. All information below was determined through USB packet
analysis, probing, and study of the reference `nimbiestatemachine` Python library
and Acronova's BS Utility Windows application.

### Device Identification

| Property | Value |
|----------|-------|
| Manufacturer string | `AUTO DUPLICATOR` |
| Product string | `NT21` |
| Vendor ID (VID) | `0x1723` (Acronova Technology Inc.) |
| Product ID (PID) | `0x0945` |
| USB standard | USB 2.0 / 3.0 |
| Interface class | 0 (Reserved / vendor-specific) |

### LED Indicators (label on the device)

Source: photo of the device's own label, P/N `749-NT21-1P02-1`, taken 2026-12-18,
stored as `,archive/nimbie-led-indicators-label.webp`. Legend on the label:
○ on, ● off, ◉ flashing. Four LEDs per row; the label is printed rotated, and the
order below (LED 1 … LED 4) is read from the photo bottom to top.

The four LEDs sit in a row on the top panel, with a small printed name above each.
Read right to left in the webcam picture `,archive/nimbie-led-panel-camera-view.webp`
(2026-12-18 22:57, named by the owner from the device): **ERROR, LINK, USB3.0,
READY**. Taken as LED 1 … LED 4, this agrees with the label table below (a flashing
LED 1 is the error rows; LED 3 is on in exactly the USB 3.0 rows). Three rows
were observed on the powered device (below).

| LED 1 | LED 2 | LED 3 | LED 4 | Meaning (label text) |
|-------|-------|-------|-------|----------------------|
| ● | ◉ | ● | ◉ | Initialization in progress… |
| ● | ○ | ○ | ○ | USB 3.0/SuperSpeed connection established (discs in loader) |
| ● | ○ | ○ | ◉ | USB 3.0/SuperSpeed connection established (disc-loader empty) |
| ● | ○ | ● | ○ | USB 2.0/Hi-speed connection established (discs in loader) |
| ● | ○ | ● | ◉ | USB 2.0/Hi-speed connection established (disc-loader empty) |
| ● | ● | ● | ○ | USB connection NOT detected (discs in loader) |
| ● | ● | ● | ◉ | USB connection NOT detected (disc-loader empty) |
| ◉ | ● | ● | ● | Hardware error (no USB connection) |
| ◉ | ○ | ○ | ● | Hardware error (USB 3.0/SuperSpeed connection) |
| ◉ | ○ | ● | ● | Hardware error (USB 2.0/Hi-speed connection) |

What follows from it, with the names above: ERROR flashing is a hardware error;
LINK on is a USB connection (flashing: initialization); USB3.0 on is SuperSpeed,
off with LINK on is USB 2.0; READY reports the loader (on: discs in loader,
flashing: empty).

### LED observations on the powered device

Sources: two webcam recordings of the LED panel, 960x720 at 15 fps, one frame
checked per LED per 0.2 s (lit = brightness above 200 of 255), hopper empty, no
disc.

#### 2026-12-18 23:03  #FROM:webcam recording 23:03:10, 90 s (USB cable not plugged in)

- Power on at 23:03:20.6: LINK and READY flash alternately (period 0.8 s, half a
  period apart) for about 8.5 s. This is the label's "Initialization" row (● ◉ ● ◉).
- Then LINK goes dark and READY keeps flashing at the same period until the end of
  the recording. USB3.0 and ERROR stay dark. This is the label's "USB connection NOT
  detected (disc-loader empty)" row (● ● ● ◉). `my-nimbie status` then fails with
  ERROR 021, the device is not on the USB bus.

#### 2026-12-18 23:07  #FROM:webcam recording 23:06:57, 75 s (USB cable plugged in)

- Before the power-off (23:06:57 to 23:07:37): USB3.0 and LINK on, READY flashing
  (period 0.8 s), ERROR dark. This is the label's "USB 3.0/SuperSpeed connection
  established (disc-loader empty)" row (● ○ ○ ◉). `my-nimbie status` reads "Idle,
  hopper empty".
- Power off at 23:07:37: all four LEDs dark within one 0.2 s step.
- Power on at 23:07:44.6 (a finger snap marks it in the sound, 47.1 s into the file):
  LINK and READY flash alternately for about 8 s; LINK goes steady at 23:07:52.6 and
  USB3.0 goes on at 23:07:53.8, 1.2 s later. READY keeps flashing.
- ERROR was never lit in either recording.

### Observations with an empty machine

#### 2026-12-22, switched on with discs in the hopper  #FROM:the owner at the machine; a still and `my-nimbie status` at 17:59

- **The cam wheels did not turn**, and the discs stayed in the hopper (seen by the owner, not
  filmed; seen once).
- Afterwards: ERROR dark, LINK, USB3.0 and READY lit; `status` reads disc available, none in the
  tray, none lifted, tray closed; the drive holds no disc.

#### Per safe command: what moves when (hopper, tray and gripper empty)

Summary of the filmed runs below. Nothing in the loader moves for any of them; the
tray moves only when the tool opens it through `drutil`. Times are seconds after the
`SEND`, from the packet logs `,archive/hardware-runs-2026-12-18.local/e*_*.out` (run
`eN`, wall clock 23:14 to 23:28 of 2026-12-18); the LED timeline of each run is the
`== LEDs` block of its `eN.ana.txt`, beside the motion and sound blocks.

| Command | Reply, and when | What moves | LEDs | Run |
|---------|-----------------|------------|------|-----|
| `43 00` GET_STATE | `OK` +0.38 s, state +0.54 s, `AT+O` +0.57 s | nothing | READY dark while the reply waits, relit within 0.1 s of the read | e1, e7 |
| `49 00` DIAGNOSTICS | `OK` +0.38 s, 8 name/value pairs, `AT+O` +0.93 s (e7) | nothing; counters unchanged (Supply-N 208, Pick-N 183, Release-N 173) | as GET_STATE | e7, e11 |
| `4a 00` COUNTERS | `AT+E09` +0.38 s | nothing | as GET_STATE | e7 |
| `47 01` LIFT_DISC | `AT+S10` tray closed, `AT+S00` tray open, +0.4 s (e1); 0.16 s in the 02:03 run | nothing | as GET_STATE | e1, lift |
| `52 01` PLACE_DISC | `AT+S14` (hopper empty), tray open or closed; read 8 s after the send, so the reply time is not measured | nothing | READY dark from the send for about 7 s, then blinks again (e8's LED block); the reply waits unread | e8 |
| `52 02` ACCEPT | `AT+S03` +0.4 s | nothing | READY blinks as idle | e10 |
| `52 03` REJECT | `AT+S03` +0.4 s | nothing | READY blinks as idle | e10 |

Not filmed with nothing in the machine: `47 99` (moved something when scanned on
2026-03-30), `52 90` (`AT+S14`) and `52 99` (`AT+S03`), all from the scan table above
("Hidden Commands"), and `3f 00`. They need a filmed run on the Mac with the camera; `47 99` moves the
cam wheels, so it is the owner's call.

#### 2026-12-20 02:03  #FROM:one filmed LIFT_DISC (47 01) with the tray open and nothing in the machine

The question: can the lifter free a disc that hangs tilted in the hopper after a PLACE
that did not land? Sent through my-nimbie's own USB code, filmed at 1600x1200 with
sound: state `{0000001xx}`, the tray opened by `drutil` (`{0000011xx}`), then one
`LIFT_DISC`.

- **The controller refuses at once:** `OK`, `AT+S00` 0.16 s after the write. A LIFT
  that lifts a disc answers `AT+O` after about 1.2 s.
- **Nothing moved:** no sound above the room's level at the LIFT (the tray's open and
  close, 22 s apart, are the only sounds), no change between frames, the state stayed
  `{0000011xx}`, and DIAG's Pick-N (187) and Release-N (177) did not change.
- **So the lifter cannot free a tilted disc:** it does not move without a disc on the open
  tray, and a tilted disc hangs above the tray. Inferred, not proven: the controller asks
  the tray sensor (bit 3) before it moves.

#### 2026-12-18 23:14 to 23:28  #FROM:11 filmed runs, no disc in hopper, tray or gripper

Each run: one command at a time, filmed (video, sound, LEDs), every USB packet logged
with its epoch. The device stayed on USB and ERROR never lit.

- **Nothing in the loader moved** for `load`, `eject`, `reject` or the raw `PLACE_DISC`
  (`52 01`), `ACCEPT` (`52 02`), `REJECT` (`52 03`): no sound, no change of the
  diagnostics counters (Supply-N 208, Pick-N 183, Release-N 173, all `-E` counters
  10/10/0/0). The only motion was the drive's own tray, moved by the tool through
  `drutil` (open about 2 s, close audible about 1.2 s after the command).
- **State string** read `{0000001xx}` idle and `{0000011xx}` tray out: seven digits
  followed by `xx`. The unknown bits 0, 2 and 6 never changed without a disc.
- **Replies with nothing in the machine:** `PLACE_DISC` gives `AT+S14` (hopper empty),
  also with the tray closed. `LIFT_DISC` (`47 01`) gives `AT+S10` with the tray
  closed and `AT+S00` with it open. `ACCEPT` and `REJECT` give `AT+S03` open or
  closed (here: nothing lifted). `4a 00` gives `AT+E09`.
- **The tray bit reads closed before the tray has finished closing:** `tray_out=0`
  read 0.7 s after the close started, the closing thump 1.2 s after it.
- **READY goes dark while a reply is waiting to be read**, even after a read-only
  `GET_STATE`; it relights within about 0.1 s of the read. Its normal blink is
  about 0.43 s on, 0.37 s off.
- **`OL-Timer`** rose 2379 (23:14:40), 2389 (23:24:25), 2392 (23:27:45): about 60 s
  per unit. Inference: powered-on minutes since the switch-on at 23:07.
- **Camera sync at 960x720, 15 fps:** avfoundation stamps the first frame 0.067 s and
  the rest with the host clock, so ffmpeg drops the sound unless
  `-use_wallclock_as_timestamps 1` and `-r 15` are given. At 1600x1200 and 5 fps the
  sound stays without them (`,archive/hardware-runs-2026-12-20.local/camera/vid-run6.log`).

#### 2026-12-19 00:48 to 00:58  #FROM:5 filmed runs with one unread disc (hopper, then tray, gripper, accept bin)

Packets are `00 00 CMD PARAM 00 00 00 00`; video times are good to about 0.5 s.

- **One disc in the hopper, tray closed:** `GET_STATE` reads `{0100001xx}`. Only bit 1
  differs from idle: bit 1 is "disc in hopper". READY is steady on (the label's
  `● ○ ○ ○` row, seen for the first time).
- **`PLACE_DISC` (`52 01`) sent without reading the reply, then `GET_STATE`:** the device
  held the `GET_STATE` reply for 12.1 s and released it together with `AT+S07`
  (`{0001011xx}`: disc on tray, tray out). The video shows the disc dropping onto the
  tray about 3 s before `AT+S07` arrived. Bit 3 is "disc on tray". `AT+S07` is a
  dependable "landed" event, and a `GET_STATE` sent during the drop blocks until then.
- **`LIFT_DISC` (`47 01`) straight after `PLACE_DISC`** (no tray close and reopen between)
  answered `AT+S12` ("tray already has a disc") 1.5 s later, yet the video shows the
  disc lifted off the tray. The state then read `{0000011xx}`: **bit 4 (disc lifted)
  stayed 0 with the disc in the gripper**; it never read 1 in this round. With the
  close and reopen between, LIFT answered `AT+O` and bit 4 read 1 (the 2026-12-20 runs
  below): inferred, the firmware expects the tray to close and reopen between placing
  and lifting.
- **`ACCEPT` (`52 02`) after closing the tray** (the v2.3 force-eject: close, then ACCEPT): replied `OK`, then
  `AT+O` 1.4 s later, with mechanism sound and the disc leaving the view within about
  1.5 s; the disc ended in the accept bin. Together with the empty-machine runs:
  `ACCEPT` answers `AT+O` when the gripper held a disc and `AT+S03` when it did not,
  which works as an "is a disc in the gripper" check even when bit 4 reads 0.
- Bits 0, 2 and 6 never changed (bit 6 always 1). The device stayed on USB throughout
  and ERROR never lit.

#### 2026-12-20 00:27 to 01:58  #FROM:6 filmed one-disc runs (v2.4; runs 5 and 6 with the v2.5 source, filmed at 1600x1200 with sound); evidence in `,archive/hardware-runs-2026-12-20.local/`

| run | disc | PLACE reply | landed |
|---|---|---|---|
| 00:27 | Maxell M1-370 | `OK`, `AT+S00` after 11.8 s | no: tilted in the hopper |
| 01:10 | Maxell M1-370 | `OK`, `AT+S00` after 11.6 s | no: tilted in the hopper |
| 01:24 | Intenso | `OK`, `AT+S07` after 11.5 s | yes, read 4.0 GB, accepted |
| 01:43 | Maxell M1-370, taken out and put back before | `OK`, `AT+S07` after 11.5 s | yes, read 3.0 GB, accepted |
| 01:50 | Maxell M1-371 | `OK`, `AT+S00` after 11.4 s | no: tilted in the hopper |
| 01:58 | Maxell M1-371, freed and put back about 100° turned | `OK`, `AT+S07` after 11.6 s | yes, read 2.9 GB, accepted |

- **The software was the same in every run:** the same packets in the same order, at the
  same times to the millisecond (runs 1 to 3 compared packet by packet: tray out 10.720 s
  before PLACE, state `{0100011xx}`, 34 state reads before the reply). The landing is not
  decided by the disc alone: both Maxells failed and landed.
- **What a PLACE does** (runs 5 and 6, from the sound; t = seconds after PLACE's write,
  when the motor starts): motor on 0 to 2.5 s with a tick at 2.0 s and a knock at 2.1 to
  2.5 s; a short burst 2.6 to 3.0 s that turns the disc back about 5°; two clicks at 3.5
  and 3.7 s; motor on again 4.3 s to 9.7 s, with a second knock at 7.8 to 8.3 s when the
  disc drops; the reply 1.65 s after the motor stops. Every step came within 0.05 s of
  the same time in both runs. The cam wheels turn the disc 13° to 180° before the drop.
- **The failed run parts from the landed one at the first knock**, 5.5 s before the drop:
  in run 5 the disc moved 2.3 mm sideways toward the left wheel in the camera's view and
  did not get smaller in the image; in run 6 it moved at most 0.9 mm and got about 1 %
  smaller (inferred: it stepped down about 2 mm, evenly); in run 3, 0.8 mm. Run 5's disc
  stayed off-centre until the drop.
- **How it ends:** in every failure on film (run 5's video, the stills of runs 1 and 2)
  the side under the two right wheels drops and the disc hangs on the left wheel, its rim
  over that wheel's dot; a landing disc drops evenly, with a gap all round.
- **The sound differs too** (one run of each): run 5's first knock was louder (peak
  −3.5 dBFS against −6.5) and 0.22 s earlier, its drop knock weaker (−7.6 against −3.1);
  run 6 had two low thumps at 3.9 and 4.07 s that run 5 lacked, with nothing moving in
  the top view.
- **Nothing seen before PLACE predicts the result:** the bits read `{0100011xx}` in every
  run, the disc lay in the same place seen from above (the gap at its right rim 13.3 px
  against 13.6 px at 1600x1200), and the wheel dots stood at the same angle before every
  run. How far the disc turns and when it drops do not predict it either.
- **Inferred, not proven:** when the wheels take the disc over at the first knock, it ends
  up off-centre toward the left wheel, sits deeper on that wheel's ledge and shallower on
  the two right ones, so those let go first. Both discs that were put back after a
  failure landed (runs 4 and 6): that fits a disc property that depends on how the disc
  is turned (a warp, a burr at the rim, uneven thickness), but nothing here shows one.
- **After a failure** bit 3 stays 0: the disc is not on the tray. Bit 1 does not tell:
  with the disc hanging tilted it read 0 (`{0000011xx}`) after runs 1 and 5, and 1 after
  run 7 (below).
- **The hopper sensor (bit 1) sees how a disc sits, not only whether one is there:** after
  the first failure it read 0 with the tilted disc still in the hopper, and before run 4
  it read 0 with the Maxell lying flat in view of the camera, then 1 once the owner took
  it out and put it back.
- **Bit 0** read 1 once right after the second failure (`{1100011xx}`, the disc hanging
  tilted) and for 4 s with the hopper empty while the owner was marking the wheels with a
  pen (`{1000001xx}`, once `{1100001xx}`); never otherwise. Inference, not proven: a
  second hopper sensor that sees something above or out of the normal disc position.
- **The cam wheels** cannot be turned by hand (owner); they move only in a PLACE cycle.
  Marked with a dot each, they stood at the same angle before and after every PLACE.
- **`ACCEPT` after each failure**, with the hopper empty, answered `AT+S03`: the gripper
  was empty.
- **LIFT after the close, the read and the reopen** (runs 3, 4 and 6, at 01:33:52,
  01:48:15 and 02:03:03): `OK`, `AT+O` 1.2 s after the write each time, never `AT+S12`.
  16 s after `AT+O` bit 3 read 0 and bit 4 read 1 (`{0000111xx}`, run 4 `{0100111xx}`).
  The `AT+S12` of 2026-12-19 came from a LIFT sent straight after PLACE; my-nimbie
  always closes and reopens between them, and stops on `AT+S12` with ERROR 140 (b5)
  rather than retry: that reply came with the disc already in the gripper.

#### 2026-12-20 10:44 to 10:57  #FROM:run 7, one filmed disc (v2.6 `load`, no read), PLACE repeated with the tray open; the owner's look and two photos; evidence in `,archive/hardware-runs-2026-12-20.local/`

Disc: Maxell M1-369, lying flat in the hopper before. "Left" is the side opposite the
LEDs, the one with a single cam wheel.

| PLACE | reply | state after | the disc |
|---|---|---|---|
| 1st, 10:44:26 | `OK`, `AT+S00` after 11.8 s | `{0100011xx}` | hung on the left wheel, as in runs 1, 2 and 5 |
| 2nd, 10:44:54 | `OK`, `AT+S00` after 11.8 s | `{0000011xx}` | came off the left wheel, dropped almost level, not onto the tray |
| 3rd, 10:45:36 and again 10:47:00 | `OK`, `AT+S14` after 0.12 s | `{0000011xx}` | nothing moved |

- **A second PLACE frees the disc from the wheel but does not land it.** It runs the full
  cycle. The disc's left rim slid about 4 mm to the right 0.9 to 2.3 s after the motor
  started (29 px at 1600x1200), and the loudest sound came at 2.9 s; after 3.5 s the disc
  moved less than 2 mm.
- **What held it then** (the owner, looking in from the side): a black ring that lies
  below the white wheels, on the left, where the disc had hung. A light push down on the
  left side dropped it onto the tray; the rim had no scratches.
- **PLACE looks at the hopper sensor before it moves anything:** with bit 1 reading 0 it
  answered `AT+S14` in 0.12 s and `Supply-N` stayed the same. So a disc stuck below the sensor
  cannot be moved by another PLACE.
- **my-nimbie must not repeat PLACE by itself:** with a stack in the hopper, the second
  PLACE may bring down the next disc on top of the stuck one.
- **DIAG's `Supply-N` counts PLACE cycles, not landed discs:** it went from 209 to 217 over
  the day's eight PLACEs that ran, three landed and five not, and stayed 217 over both
  `AT+S14`. `Supply-E` stayed 10: the machine does not count a hung disc as an error.
- **Afterwards** the tray was found closed with the disc in the drive (who closed it was
  not seen); `reset --check-gripper` twice removed the marker without sending `ACCEPT`,
  and `eject go` put the disc on the front bin.
- **Inferred, not proven:** all four failed loads up to here hung on the left side, so something favours
  that side: a machine that is not level, the left wheel sitting lower or later than the
  right two, or the black ring. The level is the cheapest to check.

#### 2026-12-20 11:20 to 11:40  #FROM:run 8, one filmed disc (v2.6 `load`, no read), the two left feet raised by a book; the owner's look; evidence in `,archive/hardware-runs-2026-12-20.local/`

The disc of run 7 (Maxell M1-369), put back flat and turned by about half.

- **PLACE:** `OK`, `AT+S00` after 11.3 s, then `{0000011xx}`.
- **The disc hung on the other side.** It came off all three wheels 7.8 s after the motor
  started, the left one included, and stopped within 0.2 s. The owner found it held on the
  right, at the front wheel. The four hangs before, feet not raised, were on the left.
- **How far it came,** from the rim's diameter in the image (1600x1200; smaller is lower):
  902 px in the hopper, 852 px stuck, 774 px for run 6's landed disc: about a third of the
  way. Run 7's disc on the black ring: 832 px, about half. Run 7's lay about 4 mm left of
  the opening's centre, run 8's within 1 mm of it.
- **The two see-through fingers on the LED side** tell a landed disc from a stuck one in
  the image: run 6's disc fell past them within 0.4 s and the upper one then lay over it;
  in runs 7 and 8 the disc hid both.
- **Inferred, not proven** (one run, and the disc was turned too): the machine's lean
  decides the side a disc hangs on, so a position between the two may let it through.
- **The tray closes without a command while a disc hangs above it.** Open after the PLACE
  (11:20:49), closed at 11:32; my-nimbie sent nothing and the owner did not touch it. Run 7
  the same: open at 10:47:12, closed at 10:56:05. In run 2 it was still open 5 min after
  PLACE. What closes it is not known (inferred: the drive's own timer).
- **So a hung disc is pushed down only with the tray seen open:** the owner pushed this
  one at 11:39 with the tray closed, and it fell through into the machine. With the tray
  closed the bits read `{0000001xx}`, as in an empty machine: only the marker tells.
- **After this run** the owner took the book out and raised both front feet by 2 to 3 mm.

#### 2026-12-20 11:57 to 12:02  #FROM:run 9, one filmed disc (v2.6 `load`, no read), both front feet raised by 2 to 3 mm; evidence in `,archive/hardware-runs-2026-12-20.local/`

Maxell M1-371, which has a rough rim (the owner), alone and flat in the hopper.

- **PLACE:** `OK`, `AT+S00` after 11.4 s, then `{0000011xx}`. The disc hung on the left wheel.
- **Raising the front did not move the side it hangs on:** left in the five hangs with the
  left feet not raised, right in the one with them raised (run 8).
- **Where it hung:** rim 865 px (902 in the hopper), its centre 36 px, about 5 mm, left of
  where it lay in the hopper.
- **The owner nudged it down with the tray open,** about 2 min after PLACE: it lay flat on
  the tray, the bits read `{0001011xx}`. `reset --check-gripper` twice removed the marker
  and sent nothing.
- **`eject go` 6 s after `close-tray`** said the drive shows no disc (ERROR 136): `drutil
  status` still read No Media. 40 s later the same command ejected the disc.
- **Next** (the owner): the front feet go back down, and rims are looked at before a disc goes in.

#### 2026-12-25 11:21  #FROM:the `VTS_*_0.IFO` and `.VOB` files and one picture each of 48 copies, every seventh of 362, of TV recordings made with one DVD recorder between 2015 and 2025; `HandBrakeCLI` 1.12.0

- **All 48 are marked 4:3, in the IFO and in the video, and all 48 pictures are 16:9:** round
  things in them are ovals, 3 wide to 4 high. The recorder writes the picture at its full height
  and the wrong mark, so a film encoded from it is shown squeezed.
- HandBrake takes the mark over. `--custom-anamorphic --pixel-aspect 64:45` (the pixel of a 16:9
  PAL DVD) sets it right: 718x574 is then shown as 1021x574.
- Nothing in the files tells such a disc from a real 4:3 one: look at a picture.

#### 2026-12-25 19:47  #FROM:the DVD-R of the next entry, asked in the same drive: `drutil trackinfo`, `readcd` 3.02a09 and SCSI read commands through IOKit's SCSITaskLib

- **The drive itself ends that disc early, at a track nobody wrote:** of its 18 tracks 11 end at
  sector 1,240,064, track 12 (240 sectors) has no last recorded address, and 13 to 18 are recorded
  again, up to 1,702,048; the fourth film lies in 16 to 18. The disc is closed, one session. Its
  READ CAPACITY gives the end of track 11.
- **No read command gets past that end:** READ(10), with and without the cache, READ(12) and its
  streaming form all read sector 1,240,063 and answer `5/21/00` (address out of range) at
  1,240,336, 1,292,992 and 1,500,000. `readcd` ends its range at the capacity by itself.
  Another drive, or the recorder that wrote the disc, may do it; not tried.
- **`drutil tray eject` hung for 15 s** right after a program had given back its exclusive access
  to the drive, and macOS was mounting the disc again; half a minute later it worked.

#### 2026-12-25 19:20  #FROM:a DVD-R (CMC MAG. AM3) of a DVD recorder with four recordings, in the HL-DT-ST BD-RE WH16NS58 through my-nimbie; `diskutil info -plist`, `drutil status` and `diskutil list` of macOS 26.6

- **macOS can end a disc behind its third film though it holds a fourth:** `Size` is 1,240,064
  sectors, exactly the end of the third title set, while `TotalSize` (the file system) is
  1,702,032 and `drutil status` counts 1,701,776 used, in 18 tracks and one session. The fourth
  title set starts at 1,292,992. Every shown sector was read without an error, and
  `dvdbackup` failed at the fourth `.IFO` in all four reads, on two days.
- **`ddrescue -s` past a device's end** ends there with exit status 0, and its list ends there too
  (tried on a small image attached with `hdiutil`).
- **`diskutil list`, `mount` and `hdiutil attach` can hang for minutes together,** seen while Time
  Machine wrote its backup over the network and `backupd` and `diskimagesiod` stood in an
  uninterruptible wait; whether the one causes the other is not proven. `drutil status` and reads
  of the other disks went on. A disc loaded shortly before did not mount within 120 s.

#### 2026-12-29 18:05  #FROM:a DVD+R (OPTODISC OR8) of a DVD recorder, asked in the HL-DT-ST BD-RE WH16NS58: `drutil status`, `drutil trackinfo`, READ(10) of single places, `ps`

- **A disc its recorder never finalised has no beginning:** track 1, kept for the index, is blank, so macOS does not
  mount it and `ddrescue` ends with "Read error found before the first good read". `drutil status` calls it
  "appendable", 0 sessions.
- **Its film is whole all the same:** `drutil trackinfo` names the recorded tracks, and READ(10) gave every one of their
  sectors (541,520 of the film's, in 1:37 min). A film track is a plain `.VOB`, one hour of it here.
- **While macOS cannot tell what a disc is, the tray stays shut:** it asks each file system it knows, and one from
  another maker (`ufsd_ExtFS.util -p`) looked for about a minute, ended and began anew. `drutil tray eject` waits for
  the end of such a look; it answered after 12 s here, and not within 15 s before.

#### 2026-12-29 17:10  #FROM:the images of two DVD-R of 2008 and 2009 from a DVD recorder, read whole (0 sectors missing), their ISO 9660 directory (`isoinfo -l`) held against the bytes at each place it names

- **A recorder's disc can name a wrong place for a spare index file:** the directory puts `VTS_01_0.BUP` and
  `VTS_02_0.BUP` 256 sectors before where they lie, into the end of the film. The `.IFO` files and all films
  are where it says.
- `dvdbackup` writes the `.IFO`'s bytes into both files, so the copy is right and only the disc's directory is
  wrong. A rescue therefore takes a `.BUP` that holds its `.IFO`'s bytes as whole.

#### 2026-12-25 18:10  #FROM:a DVD-R (Intenso, 3.96 GB) with bad spots in its outer eighth, read by `ddrescue` 1.30 (`-J`) in the HL-DT-ST BD-RE WH16NS58 through my-nimbie; `diskutil info -plist` and `drutil status` of macOS 26.6

- **At a bad spot the drive loses the whole disc:** a read stands for minutes, cannot be ended
  meanwhile, not by a signal either, and then the drive says "No Media Inserted". The tray out and
  in once brought the disc back each time my-nimbie did it.
- **The spots lie in heaps.** From the front and from the end each start met the next one after
  1 to 25 MB: five starts brought 35 MB in 32 minutes. The first start from the middle of the
  370 MB between them brought 48.5 MB in one minute.
- **The length of the disc is `Size`** in `diskutil info -plist` (3,957,260,288 bytes), mounted or
  not. `TotalSize` is that of the file system while it is mounted (3,956,701,184), 273 sectors less.
- **`drutil status` may print nothing at all, exit status 0,** right after the tray went in.
- Another disc, whose copy had lacked 47,616 sectors, was read whole on another day in the same
  drive without being cleaned; why is not known.
- `drutil tray close` 4 seconds after `drutil tray eject` did nothing once: the tray stayed out.
- **The drive can open its tray by itself** during a rescue, with the disc on it (bits 3 and 5 at 1).
- **`drutil status` can hang** while the drive is busy with a bad spot, once for 5 min 7 s: longer than
  a wait of 5 minutes, so my-nimbie asks once more when one call alone has taken all of it.
- **Reading backwards** (`ddrescue -R -c 1024`) brought the last fifth of a damaged disc quickly, where
  reading forwards met one bad spot after the other.

#### 2026-12-25 05:14  #FROM:`HandBrakeCLI` 1.12.0 on rescued copies with holes, on a damaged copy of a disc, and on seven intact ones

- **HandBrake ends a film at the first hole** (zeros in a `.VOB`) with exit status 5, `demux error!
  00 00 00`: 1:37 min of a title of 43:13 whose copy lacks 200 sectors, 45:13 of one of 48:45 whose last 64 MB are zeros.
- **With `--no-dvdnav` it reads on behind the hole,** exit status 0: 43:12 of the 43:13 min, and 43:41
  of 44:03 where 3,000 sectors are missing, which is the 22 s that `ddrescue`'s list says. It then
  does not say that something is missing: compare the film's length with the title's.
- A hole that reaches the title's end gives exit status 5 this way too; the film up to the hole is whole.
- **On seven intact discs both ways gave the same picture,** byte for byte.
- When a write of the film is refused, it ends at once with exit status 4.

#### 2026-12-25 04:55  #FROM:`dvdbackup` 0.4.2 and `ddrescue` 1.30 on an image of a whole DVD-Video disc (3.8 GB, made with `mkisofs -dvd-video` of a good copy), chosen sectors made unreadable, the files compared with the originals

- **`dvdbackup` reads an image with holes to its end** (it takes the zeros as they are), and its
  copy lacks exactly what ddrescue's list says: 200 and 3,000 sectors in two films, or the 40 of a
  spot that loses the drive at every start.
- **It wrote the `.IFO`'s bytes into both files,** the `.IFO` and its spare, the `.BUP`. So a
  hole in the `.IFO` is in both files of the copy though the disc's `.BUP` is whole, and a hole in
  the `.BUP` alone is in neither, though `MISSING.txt` names it.
- An image made by macOS (`hdiutil makehybrid -udf`) is no stand-in for a DVD-Video disc: it has no
  ISO 9660 directory, and `dvdbackup` ends in the fourth `.VOB`.

#### 2026-12-24 02:00  #FROM:the progress lines of 116 reads (M1-392 to M1-507) in my-nimbie's log, one speed per 30 s; evidence in `,archive/hardware-runs-2026-12-23.local/read-speeds-392-507.txt`

The drive (HL-DT-ST BD-RE WH16NS58) reads a DVD-R at one of four speeds, and keeps to the one it began with:

| Speed | Reads | A disc of 3.7 GB | Discs |
|---|---|---|---|
| 9.5 MB/s, rising to 16-20 | 105 | 3-5 min | all others |
| 7 to 8 MB/s, rising to 13 | 3 | 5-6 min | 467 472 476 |
| 5.3 MB/s, steady (4x) | 3 | 12 min | 445 461 488 |
| 2.6 MB/s, steady (2x) | 5 | 23 min | 402 418 457 505 506 |

- Slow is not faulty: seven of the eight reads at a steady speed ended well. 457 did not: the
  drive reported "No Media" before its end. 461 stood still for minutes and still ended well.
- Fast is not safe either: 394 and 435 failed at full speed.
- What makes the drive choose a slow speed is not known, nor whether loading the disc again
  makes it choose another one.

#### 2026-12-24 00:56  #FROM:the 141 unmounts in my-nimbie's log since 2026-12-22 with the time each took, and `tmutil listlocalsnapshots /` and `tmutil status`

How long macOS takes to unmount a read disc, and the one time it took too long:

- The 107 unmounts before 2026-12-23 18:17 took 0.25 s in the median, 1.1 s at most.
- At 18:17:43 a Time Machine backup to a network volume began, which ran for hours. The 32
  unmounts after it took 1.0 s in the median; six took 3.8, 4.7, 8.5, 9.2, 15.3 and more
  than 30 s. The last one ended the batch (ERROR 225 of 2.11), the disc read and well.
- Hours later the same disc unmounted at the first try, in 2.8 s, with no file open on it.
- Filming the machine is not it: a film ran beside the quick ones, too.

That the backup is the cause is likely, not proven: nobody looked at who held the disc while
it hung. Since then a run waits for the unmount instead of stopping, and names the
programs with a file open on the disc while it waits.

#### 2026-12-23 12:17  #FROM:an excerpt of a good copy damaged on purpose and decoded with ffmpeg, the partial copies of M1-391 and M1-394 beside their IFO files, and the reads of M1-418 and M1-419; evidence in `,archive/hardware-runs-2026-12-23.local/read-errors.txt`

- **A DVD with read errors stays usable, less what was lost.** 351 s of film (105 MB), damaged on
  purpose, all decoded to the end by ffmpeg:

  | Lost | Pictures missing or spoiled | Sound left |
  |---|---|---|
  | 1 sector (2 KB), or 16 in a row (32 KB) | 0.6 s | 100 % |
  | 100 single sectors, spread | 34.5 s in all, about 0.35 s each | 99.8 % |
  | 1 MB in a row | 4.4 s | 98.9 % |
  | 5 times 1 MB | 20.6 s | 94.6 % |
  | 10 MB in a row | 35.1 s | 90.1 % |

  One bad sector spoils the pictures up to the next complete one, so many small errors cost more film
  per lost byte than one large hole.
- **dvdbackup gives up more than the disc does:** `-r m` leaves out 512 sectors (1 MB, about 4 s of film)
  per error; `-r a` ends the read at the first one and never tries what comes after it.
- **The copies of the two faulty discs hold most of the film** (minutes worked out from the size):
  M1-391 about 158 of 194 minutes, then only errors until the read was stopped; M1-394 its first title
  whole (84 minutes) and about 94 of the 141 minutes of the second. The 47 after that were never tried.
- **Slow is not faulty:** M1-418 read at a steady 2.7 MB/s, where the others start at 9.5 and reach 20.
  Opening and closing the tray changed nothing. It took 23 min 54 s, without an error. M1-419, next in
  the same drive, read at full speed: so it was the disc. Why is open.

#### 2026-12-23 11:44  #FROM:the 59 PLACEs in my-nimbie's log since 2026-12-20 with their replies, the maker ID in `drutil status`, and the owner; evidence in `,archive/hardware-runs-2026-12-23.local/`

- **Hanging depends on the disc model:**

  | Disc | Maker ID | Discs | Loads | Hung (`AT+S00`) |
  |---|---|---|---|---|
  | Maxell DVD+R | `MBIPG101 R05` | 4 | 12 | 8: each of the four hung twice |
  | Intenso DVD-R | `CMC MAG. AM3` | 47 | 47 | 0 |

- **Only the Maxells need the first disc pressed down** in front of each of the three wheels (the
  owner). Intensos go in as a stack, 30 at once, nothing pressed.
- **So try a model you have not loaded before:** one disc, alone, not pressed, `my-nimbie load`. It
  lands: fill the hopper. It hangs: load that model one disc at a time, each pressed into place.
- **Its limits:** one type of each brand. A brand can have its discs made by several makers, so the
  maker ID says more than the print. Most Intensos lay under a stack, the Maxells alone or lowest; but
  the 7 Intensos that lay lowest in a freshly filled hopper did not hang either.

#### 2026-12-23 08:32 to 11:38  #FROM:run 18, a filmed `batch readdvd` of M1-403 to M1-417, two 4K stills of the open tray, the owner at the machine; evidence in `,archive/hardware-runs-2026-12-23.local/`

- **14 discs read in 1 h 24 min, then the tray did not close under M1-417** (ERROR 120): `drutil tray
  close` rc 0, the bits stayed `{1101011xx}` for 19 s.
- **The disc lay about 5 mm off centre,** towards the left, its rim out of the recess; seen only once
  the owner had lifted the stack out of the hopper. The gap to the recess on the LED side was about
  5 mm, and 1 mm after the owner moved the disc to the middle, as with M1-371, whose tray closed on
  2026-12-20. Then the tray closed, and the disc was read (3.7 GB, rc 0).
- **Nothing shows it before the closing:** PLACE answered `AT+O` after 11.4 s and bit 3 read 1, as for
  every good load. It was one disc, not two: the stack in the picture shrank by 7.8 px, where the
  others shrank by 7.4 to 11.9 px per disc.
- **The closing sounds different:** the good ones end with a loud click about 1.3 s after the command.
  This one stopped after 0.5 s, and a loud noise came at 5.3 s. So the drive most likely pushed against
  the raised disc and opened again (inferred).
- **Open:** why it landed off centre. The other 14 of this run did not.

#### 2026-12-23 06:37  #FROM:every sector of the 192 copies made so far, looked at read-only (949 film files, 700 GB)

- **One copy that had counted as successful has a hole:** disc 351, copied before `-r a`. The last 31375
  sectors (64 MB) of its fifth and last title are zeros, about 3.5 of its 48 m 45 s. It has to be read again.
- **All others are whole,** but for the two reads that had failed (M1-391, M1-394): no hole, and each title
  reaches the last sector its own scene table names (`VTS_C_ADT` in the title's `.IFO`).
- **Zeros alone are no hole:** 140 of the copies come from a DVD recorder, which puts its own tables
  (`DVDVIDEO-` headers) between the film's sectors, padded with runs of up to 29 zero sectors: at the start of the
  film, and in the three later files looked into, once or twice per file of 1 GB. `dvdbackup` leaves out far more
  at once: its holes were 512 sectors and longer. So a hole is a run of 32 zero sectors or more, or a shorter
  one with no such table within 64 sectors.

#### 2026-12-22 19:25 to 19:30  #FROM:two filmed `load` runs (v2.8, no read) with a stack in the hopper, each disc then sent to the front bin by `eject go`; evidence in `,archive/hardware-runs-2026-12-22.local/`

- **Both discs landed at the first PLACE:** `AT+O` after 11.8 s and 11.9 s, then `{1101011xx}`; both
  mounted, and both `eject go` ended with the disc in the front bin.
- **The first film with all three wheels, the whole disc and the LEDs in one picture.** The stack stays
  flat all through PLACE and turns clockwise, by about 76° in the first run; LINK, USB3.0 and READY stay lit.
- **The sound of a landing repeats:** in the second run the loud knocks came 2.5 s and 7.8 s after
  PLACE's write, where runs 5 and 6 had them. The first run's sound was filtered away by the camera and
  shows none of them.

#### 2026-12-20 20:34  #FROM:a filmed `reject go` of M1-391, nine discs in the hopper; evidence in `,archive/hardware-runs-2026-12-20.local/`

- **`REJECT` (`52 03`) with a disc in the gripper drops it below the Nimbie:** `OK`, then `AT+O` after
  4.3 s (`ACCEPT` takes 1.1 s), then `{1100001xx}`: the gripper empty. The owner saw the disc
  there; the film looks down on the hopper and shows its nine discs lying still.

#### 2026-12-20 15:30 to 20:33  #FROM:runs 15 and 16, two filmed `batch readdvd` runs, M1-373 to M1-391; evidence in `,archive/hardware-runs-2026-12-20.local/`

- **18 discs in a row read and accepted**, M1-373 to M1-390, 57 GB, rc 0 each, no block skipped; none
  hung. `PLACE` answered `AT+O` 18 times, 11.0 to 11.4 s after the command, `LIFT_DISC` 1.2 s and
  `ACCEPT_DISC` 1.1 s.
- **Time per disc:** 3 m 16 s to 4 m 52 s to read it, and about 52 s for everything around that.
- **M1-391 is damaged:** slow from the start (24% after 5 minutes), the first unreadable block at 81%
  after 22 minutes, then 93 of them, about 2 minutes each, until Ctrl-C after 200 minutes: some 15
  hours were still to come. `drutil status` hung as long as the drive was busy with such a block, and
  the reader ended 83 s after Ctrl-C.

#### 2026-12-20 16:43  #FROM:dvdbackup 0.4.2, `dvdbackup --help` and a small DVD-Video image whose last 6 MB were cut off

- **A read error is no failure by default:** `-r` takes `a` (abort), `b` (skip the block) or `m` (skip
  many, the default). On the cut image the default printed `Error reading VTS_02_1.VOB at block 1281`
  and more such lines, wrote 2815 sectors of zeros, gave every file its full size and exited 0.
  `-r a` printed the first line and `aborting`, and exited 255.
- **Such a gap shows afterwards:** every sector of a `.VOB` starts with `00 00 01 BA`. (Not on a disc from a DVD
  recorder: see 2026-12-23.) M1-381 has none
  without it in 1,411,033 sectors; the cut image's copy had the 2815 of zeros.

#### 2026-12-20 15:24  #FROM:run 14, a filmed `batch readdvd` with 18 discs (M1-373 to M1-390) in the hopper; evidence in `,archive/hardware-runs-2026-12-20.local/`

- **PLACE answers `AT+O` when the disc lands and more are left in the hopper:** M1-373, after
  11.6 s, then `{1101011xx}` (bit 3: a disc on the tray). The owner heard it fall; the film has
  one loud knock about 3 s before the reply, and the stack stays flat.
- **Each of the 5 `AT+S07` of this day** came with the last disc, `{0001011xx}` after it. So
  `AT+S07` seems to say "placed, the hopper is empty now" (inferred). The vendor's program takes
  both replies as landed.
- **my-nimbie up to then took `AT+O` for a hang** (ERROR 132): no batch of more than one disc
  could pass its first load. Fixed: both replies count, if bit 3 then reads 1 and bit 4 reads 0.

#### 2026-12-20 15:15 to 15:22  #FROM:run 13, a filmed `batch readdvd` of M1-372 alone (v2.7 plus R / O and the question at the start); evidence in `,archive/hardware-runs-2026-12-20.local/`

- **M1-372 hung again, alone in the hopper and pressed into place three times:** PLACE answered
  `AT+S00` after 11.7 s. So the stack above it is not what makes this disc hang, and pressing it
  in does not prevent it.
- **Where it hung** (camera still): flat, its rim against the wheel opposite the LEDs, at
  `{0000011xx}`. In run 12 the same disc hung at `{1100011xx}`: the bits do not tell a hang by
  themselves, PLACE's reply does.
- **The owner brought it down by hand, the tray open:** `{1100011xx}` at the first touch,
  `{0001011xx}` about 3 s later, on the tray 32 s after PLACE's reply. `O` closed the tray, and the
  read went on by itself: 3.9 GB in 4 m 45 s, rc 0, accepted.
- **`R` pressed while the disc still hung** loaded nothing: the hopper's sensor saw no disc.

#### 2026-12-20 13:34 to 13:49  #FROM:runs 10 to 12, three filmed `batch readdvd` runs (v2.7), the discs pressed into place by the owner; evidence in `,archive/hardware-runs-2026-12-20.local/`

**How the owner fills the hopper since run 10:** the disc lies between the three white wheels
and is pressed lightly down in front of each wheel until it goes no deeper. Before, discs were
only dropped in.

| run | in the hopper | PLACE | result |
|---|---|---|---|
| 10, 13:34 | M1-369 alone (hung in runs 7 and 8) | `AT+S07` after 11.5 s | read and accepted in 4 m 53 s |
| 11, 13:40 | M1-370 alone (hung twice, then landed) | `AT+S07` after 11.6 s | read and accepted in 4 m 36 s |
| 12, 13:46 | M1-372 with 18 discs above it | `AT+S00` after 11.7 s, `{1100011xx}` | hung |

- **Two discs that had hung before landed once pressed in.** Not proven to be the reason: 370 had
  landed before without it, and run 12's disc was pressed in too and hung.
- **The hung disc could not be pushed through** (the owner), the tray open. The 18 were taken out
  and it was seated again in the hopper: `{0100011xx}`. Bit 0 read 1 while it hung and 0 once it
  lay flat, which fits a second hopper sensor (inferred).

#### 2026-12-20 11:44  #FROM:the owner, looking at the discs of runs 1 to 8

- **The discs that keep hanging have a rough outer rim** (the edge itself is uneven). The
  owner's question: does the Nimbie's mechanism cause it, so that every retry makes it
  worse? Not settled.
- **Today's loads per disc, in order** (first PLACE of each load): M1-370 hung, hung,
  landed; M1-371 hung, landed; M1-369 hung, hung; the Intenso landed at its only load.
- **For it:** the three Maxells account for all five hangs; the cam wheels carry the disc by
  its rim and turn it 13° to 180° before the drop, so a rough spot can catch there.
- **Open:** two of the three landed after hanging, so a rough rim does not always hang; and
  the rim may have come rough from the disc's maker. After run 7 the owner saw no scratches.
- **Not pursued** (the owner, 2026-12-20 21:28): no rim photos, since seeing the damage does
  not fix the hang. Instead the two checks under "ATTENTION" in the Quick Start sort the
  problem discs out before a batch.
- **A disc that blocked goes in again only alone and with a person there** (the owner,
  2026-12-20), who nudges it down when it does not fall by itself, with the tray seen open.

### Output bins (owner's report, 2026-12-19 and 2026-12-20)

- **Success (accept) slot:** in front of the machine. The owner places a DVD spindle lid
  there. A firmer foam template that came with the Nimbie positions it: two holes take
  the machine's two front feet, and a round cutout holds the spindle. It holds 30 discs
  in the owner's container; about 100 if the machine is raised.
- **Reject slot:** there is no bin. The machine stands on four feet, each 4-5 cm high,
  and a rejected disc falls through the air onto the surface below. 18 discs fit, with
  about 2 cm of air left to the underside of the machine (measured by the owner,
  2026-12-20). It can block earlier, depending on how the discs land: a `batch` pauses with
  15 there to have them taken out. `REJECT` with a held disc put M1-391 there (2026-12-20).
- Neither place has a sensor known to the device: the reject place is air, and for the
  accept place none is known. `AT+S08` ("output bin not attached properly", the vendor
  program's text, meaning on the NB21 unknown) is the only bin-related code seen.

### Endpoint Configuration

The device uses interrupt transfer endpoints (not control transfers):

| Endpoint | Direction | Type | Max Packet Size |
|----------|-----------|------|-----------------|
| `0x02` | OUT (host to device) | Interrupt | 8 bytes |
| `0x81` | IN (device to host) | Interrupt | 64 bytes |

There is only one USB configuration and one interface `(0, 0)`.

### Command Packet Format

Commands are sent as **8-byte interrupt OUT packets**. The command byte is placed at
offset 2, with an optional parameter byte at offset 3. All other bytes are zero:

```
Byte:  [0]   [1]   [2]    [3]     [4]   [5]   [6]   [7]
       0x00  0x00  CMD    PARAM   0x00  0x00  0x00  0x00
```

Up to 6 command/parameter bytes can be placed at offsets [2] through [7], though no
known command uses more than 2.

### Command Table

#### Known Safe Commands

| CMD | PARAM | Name | Description | Response |
|-----|-------|------|-------------|----------|
| `0x43` | `0x00` | `GET_STATE` | Query hardware state bits | `"OK"`, `"{xxxxxxxxx}"`, `"AT+O"` |
| `0x47` | `0x01` | `LIFT_DISC` | Lift disc from open tray with gripper | `"AT+O"` / `"AT+S00"` / `"AT+S03"` |
| `0x49` | `0x00` | `DIAGNOSTICS` | Read internal timers and counters | `"OK"`, name/value pairs, `"AT+O"` |
| `0x4A` | `0x00` | `COUNTERS` | Read pick/release counters | name/value pairs or `"AT+E09"` |
| `0x52` | `0x01` | `PLACE_DISC` | Drop disc from hopper onto open tray | `"OK"`, then `"AT+S07"` (the last disc) or `"AT+O"` (more in the hopper) |
| `0x52` | `0x02` | `ACCEPT` | Drop lifted disc into accept (done) pile | `"AT+O"` |
| `0x52` | `0x03` | `REJECT` | Drop lifted disc into reject pile | `"AT+O"` |

#### Hidden Commands (Discovered 2026-03-30 via Full Param Scan)

Full param scan (`0x00`-`0xFF`) performed for all known command bytes on 2026-03-30
(hopper empty, tray open, no disc in machine).

| CMD | PARAM | Name | Response | Notes |
|-----|-------|------|----------|-------|
| `0x47` | `0x99` | `CAM_LOWER`? | `"OK"`, `"AT+O"` | **Caused physical movement** (observed). Returned AT+O with no disc — unlike LIFT_DISC (0x47,0x01) which returns AT+S00 with no disc. Likely runs cam wheels in the PLACE direction (downward) without hopper release. Opposite of LIFT_DISC. |
| `0x52` | `0x90` | `QUERY_HOPPER`? | `"OK"`, `"AT+S14"` | Returns AT+S14 (hopper empty) as a query — no observed mechanical action. May be an alternate hopper-status query. |
| `0x52` | `0x99` | unknown | `"OK"`, `"AT+S03"` | Returned AT+S03 (disc in gripper) with no disc present. Meaning unclear — may be a dropper mechanism query or a command that puts dropper in "gripped" state. |

#### Dangerous Commands (Do Not Send)

| CMD | PARAM | Effect |
|-----|-------|--------|
| `0x56` | `0x00` | **JUMPS TO BOOTLOADER** -- device re-enumerates as Microchip PIC HID bootloader (`0x04D8:0x000B`). Recovery: `my-nimbie reset --sign-and-reset` ("Recovery Procedure"); a power cycle alone does not fix it |
| `0x55` | `0x00` | **ALSO JUMPS TO BOOTLOADER** -- confirmed 2026-03-30. Returns `"OK"` / `"AT+O"` then device re-enumerates as bootloader. Identical effect to `0x56`. |

All other command bytes in the range `0x00`-`0xFF` either return no response or
return `"AT+E09"` (unknown command error). Sending untested commands is strongly
discouraged as it may trigger mechanical actions or enter bootloader mode.

### AT+ Response Codes

All status responses are ASCII strings prefixed with `"AT+"`:

| Code | Meaning |
|------|---------|
| `AT+O` | Operation accepted / success (generic OK) |
| `AT+S00` | No disc on the tray: after LIFT, nothing to lift; after PLACE, the disc did not land (it hung tilted in the hopper, or lay on the black ring below the wheels, 2026-12-20) |
| `AT+S01` | Error when drive picks up disc (tested only by BSUtility's dual-drive thread; meaning on NB21 unknown) |
| `AT+S03` | Dropper/mechanism error (disc already lifted, or mechanism stuck) |
| `AT+S07` | Disc successfully placed on tray; every one so far came with the hopper empty after it. With discs left PLACE answered `AT+O` (2026-12-20 15:24) |
| `AT+S08` | Output bin not attached properly (tested only by BSUtility's dual-drive thread; meaning on NB21 unknown) |
| `AT+S10` | Tray is in the wrong state (e.g. tray closed when place_disc needs it open) |
| `AT+S12` | Tray already has a disc |
| `AT+S14` | The hopper sensor (bit 1) sees no disc; nothing moves. A disc may still be stuck below the sensor (2026-12-20 10:45) |
| `AT+E09` | Hardware error / unknown command |

**Important:** a mechanical operation (`PLACE_DISC`, `LIFT_DISC`, `ACCEPT`,
`REJECT`) answers `OK` first, then one `AT+` reply once the mechanism completes:
`AT+S07` or `AT+O` for a PLACE that landed (about 12 s later), `AT+O` for an ACCEPT that
dropped a disc, an `AT+Sxx` or `AT+Exx` for a failure. For `GET_STATE`, `AT+O`
follows the state string.

### State Bit String Format

The `GET_STATE` command (`0x43`) returns a string in the format `{xxxxxxxxx}` where
each `x` is `'0'` or `'1'` (or `'x'` for unused trailing positions). The string is
typically 9 characters long inside the braces.

| Bit Position | Name | Description | Confirmed |
|-------------|------|-------------|-----------|
| 0 | (unknown) | Read `1` only with something above or out of place in the hopper: after a PLACE that did not land (2026-12-20 01:10) and while the owner's hand was in the hopper (01:33:40 to 01:33:44). Inferred, not proven: a second hopper sensor | No |
| 1 | `disc_available` | `1` when the hopper sensor sees a disc. It depends on how the disc sits: a Maxell visibly in the hopper read `0` until it was taken out and put back (2026-12-20 01:42) | Yes |
| 2 | (unknown) | Never `1` in 1 803 reads (the tool's log, 2026-12-18 to 2026-12-20) | No |
| 3 | `disc_in_tray` | `1` when a disc is on the open tray. While the tray opens it reads `1` about 0.7 s before bit 5 does (2026-12-20 01:33:46 and 02:02:57): the sensor sees the disc slide out before the tray is fully out | Yes |
| 4 | `disc_lifted` | `1` when a disc is held by the gripper mechanism. One read 0.5 s after a tray close started, the tray still out, showed `0`, the next `1` with the tray in (2026-12-20 02:03:22); the disc stayed held | Yes |
| 5 | `tray_out` | `1` when the drive tray is ejected/open, `0` when closed | Yes |
| 6 | (unknown) | Always `1` in the same 1 803 reads | No |
| 7-8 | (unknown) | Always `x` (literal character, not binary) | No |

**State string examples** (all read on this machine):

| State | Meaning |
|-------|---------|
| `{0000001xx}` | Nothing in the machine, tray closed |
| `{0100001xx}` | A disc in the hopper, tray closed |
| `{0100011xx}` | A disc in the hopper, tray out (before PLACE) |
| `{0001011xx}` | A disc on the open tray, hopper empty (after a PLACE that landed) |
| `{0000011xx}` | Tray out, nothing on it, hopper sensor empty (also after a PLACE that did not land: the disc hangs tilted in the hopper) |
| `{0000111xx}` | A disc lifted, tray out |
| `{0000101xx}` | A disc lifted, tray closed (before ACCEPT or REJECT) |

**Critical limitation:** The Nimbie state bits **cannot detect a disc inside a closed
drive**. When the tray is closed with a disc loaded, `disc_in_tray` reads `0`. This
is why my-nimbie uses `drutil status` as a secondary check for disc presence in a
closed drive.

**Historical note:** The original `nimbie-py` driver (archived as `nimbie-driver.py`)
used different bit position offsets (shifted by +1 from the AT+ response prefix),
interpreting position 2 as `disk_available`, 4 as `disk_in_open_tray`, 5 as
`disk_lifted`, and 6 as `tray_out`. The nimbiestatemachine project corrected these
to the positions documented above through systematic hardware testing.

### Response Sequence

When a command is sent, the device returns multiple interrupt IN packets:

1. **Empty/null packets** -- zero-filled 64-byte packets (idle interrupt traffic)
2. **`"OK"` string** -- null-terminated ASCII (present for `GET_STATE` and
   `DIAGNOSTICS`, not always for mechanical commands)
3. **Payload** -- the state string `{xxxxxxxxx}`, diagnostic name/value pairs, etc.
4. **`AT+xxx` status code** -- the final status response
5. **More empty packets** -- indicating end of response

Responses are null-terminated ASCII strings within 64-byte interrupt IN packets.
The reader must accumulate packets until it receives an AT+ code (or times out).

For `DIAGNOSTICS` (`0x49`), the response contains interleaved name/value pairs:

```
"OK", "OL-Timer", "00000009", "Supply-N", "00000123", "Supply-E", "00000456",
"Pulley-E", "00000789", "Pick-N", "00001234", "Pick-E", "00000012",
"Release-N", "00005678", "Release-E", "00000034", "AT+O"
```

### Timing Requirements

| Parameter | Value | Reason |
|-----------|-------|--------|
| USB IN read timeout | **20,000 ms** (20 seconds) | Required. Shorter timeouts (e.g. 3s) cause `[Errno 60]` Operation timed out, which cascades to `[Errno 5]` I/O Error, killing the USB bus entirely. |
| Post-command delay before first read | **300 ms** | Gives the microcontroller time to prepare its response buffer. |
| Tray open/close time | **0.5-1.0 s** | Mechanical tray motion. Poll `tray_out` state bit. |
| Disc placement time | **2-5 s** | Dropper picks up a disc and drops it on tray. Poll `disc_in_tray`. |
| **Dropper retraction delay** | **0.8 s** after disc placed | Critical: the dropper mechanism must retract before the tray closes. Without this delay, the tray closes on the dropper arm. |
| Disc lift time | **~2 s** | Gripper picks disc from open tray. Poll `disc_lifted`. |
| Accept/reject drop time | **~1 s** | Drop disc from gripper to bin. Poll `disc_lifted` becoming `0`. |
| USB re-enumeration after reset | **3 s** | After `dev.reset()`, wait for the device to re-appear on the bus. |
| Polling interval (state queries) | **0.1-0.5 s** | Balance between responsiveness and USB traffic. |

### Mechanical Operation Sequence

A full disc processing cycle:

```
1. OPEN TRAY     drutil tray eject     Poll: tray_out = 1        (~0.5s)
2. PLACE DISC    CMD 0x52, 0x01        Poll: disc_in_tray = 1    (~2-5s)
   [wait 0.8s for dropper retraction]
3. CLOSE TRAY    drutil tray close     Poll: tray_out = 0        (~0.5s)
4. [disc is in drive -- process it]
5. OPEN TRAY     drutil tray eject     Poll: tray_out = 1        (~0.5s)
6. LIFT DISC     CMD 0x47, 0x01        Poll: disc_lifted = 1     (~2s)
7. CLOSE TRAY    drutil tray close     Poll: tray_out = 0        (~0.5s)
8. ACCEPT/REJECT CMD 0x52, 0x02/0x03   Poll: disc_lifted = 0     (~1s)
```

Note that tray control is done via the operating system (`drutil` on macOS, `eject`
on Linux), not via USB commands to the Nimbie. The Nimbie only controls the
loader/unloader mechanism (dropper, gripper, bins). The drive tray is controlled
by the optical drive itself.

---

## Bootloader Mode

### How It Happens

Sending USB command byte `0x56` to the Nimbie causes the PIC microcontroller to
jump into its Microchip HID Bootloader. This was discovered accidentally during
USB command space probing on 2026-03-28. The device is NOT bricked -- it is
recoverable.

**Root cause:** Command `0x56` invalidates the application validity signature in
NVM. On every subsequent power-on, the bootloader checks that signature, finds it
invalid, and stays in bootloader mode instead of running the firmware. A plain power
cycle does NOT fix this -- the signature must be re-written: `my-nimbie reset
--sign-and-reset` ("Recovery Procedure"; no power cycle).

### Bootloader Device Identity

| Property | Value |
|----------|-------|
| VID | `0x04D8` (Microchip Technology Inc.) |
| PID | `0x000B` |
| Interface class | `0x00` (not HID despite "HID Bootloader" name) |
| Endpoints | EP `0x01` OUT (Bulk, 64 bytes), EP `0x81` IN (Bulk, 64 bytes) |
| Protocol | Raw single-byte commands (see Protocol section below) |
| Device family | `0x07` (non-standard; standard PIC32 family = `0x03`) |

LED pattern in bootloader mode: **ERROR: RED (solid), LINK: GREEN (solid), USB3: GREEN (solid), READY: GREEN (solid)**

**macOS note:** When the device re-enumerates with the bootloader VID/PID, macOS may
block it as an unknown accessory. Check **System Settings > Privacy & Security >
Accessories** and set to "Automatically When Unlocked".

### Bootloader Protocol — Raw Only (Framed AN1388 NOT Supported)

The Nimbie NB21 bootloader uses a **raw single-byte command protocol**, not the
framed AN1388 protocol described in Microchip application note AN1388B.pdf.

**Sources:** Microchip AN1388B.pdf (`,archive/bootloader/AN1388B.pdf`),
AN1388 Harmony variant (`,archive/bootloader/AN1388_harmony_protocol.html`),
pic32prog source (`adapter-an1388.c`).

The framed protocol (AN1388B / Harmony) uses:

```text
<SOH=0x01> [DLE-escaped data] <CRC16_low> <CRC16_high> <EOT=0x04>
```

**This does NOT work on the Nimbie bootloader.** When a 64-byte framed packet is
sent, the bootloader echoes back the first 5 bytes of the packet unchanged and
ignores the framed command. Confirmed by sending the correct framed Jump-to-App
packet (`01 05 A5 50 04`) and comparing the response -- it was an echo, not a
jump-to-application action.

Raw commands are 64-byte bulk packets with the command byte at offset 0 (all other
bytes zero). The bootloader responds with an echo of the command byte.

### Bootloader Commands

Full command space scan (`0x00-0xFF`) performed 2026-03-29. Only these responded
(what my-nimbie sends of them today: [Allowed packets](#allowed-packets)):

| CMD | Name | Response | Description | Safe? |
|-----|------|----------|-------------|-------|
| `0x00` | `QUERY_DEVICE` | `00 00 00 07` | Query bootloader info: bytes/pkt=0, family=0x07 | Yes |
| `0x04` | `PROGRAM_COMPLETE` | `04` | Signal programming is done | Yes |
| `0x05` | `GET_DATA` | `05` | Read flash at address (read-protected, returns echo only) | Yes |
| `0x06` | `RESET_DEVICE` | `06` then disconnect | Soft reset; stays in BL without valid app signature | Yes |
| `0x07` | `SIGN_FLASH` | `07` | Writes application validity signature to NVM | Yes |
| `0x32` | UNKNOWN | `32` | Echoes back `0x32`; meaning unknown | Yes |

Standard AN1388 commands that were NOT probed (destructive -- would brick the device):

| CMD | Name | Description |
|-----|------|-------------|
| `0x01` | `UNLOCK_CONFIG` | Unlock config bits |
| `0x02` | `ERASE_FLASH` | **Erases entire application flash → BRICK** |
| `0x03` | `PROGRAM_FLASH` | **Writes to flash → BRICK if wrong data** |

**RESET_DEVICE behavior:** Causes the device to self-reset and re-enumerate. If the
application validity signature is valid, the device comes back in normal mode
(VID=0x1723:0x0945) **without any hardware power disconnect**. If the signature is
not valid (or not yet committed to NVM), it re-enumerates in bootloader mode again.

Flash is read-protected on the Nimbie NB21: `GET_DATA` returns only the command echo
byte with no actual flash data.

### Recovery Procedure

**The confirmed working procedure** (verified 2026-03-30, confirmed no power disconnect needed):

```bash
my-nimbie reset --sign-and-reset
my-nimbie status                    # Verify device is back to normal mode
```

**No hardware power switch needed.** The device self-resets after `RESET_DEVICE` once
the validity signature has been written and committed to NVM.

What this does:

1. `PROGRAM_COMPLETE` (0x04) — signals to the bootloader that firmware programming
   is complete and a valid application should be present
2. `SIGN_FLASH` (0x07) — writes the application validity CRC signature to NVM
3. `SIGN_FLASH` (0x07) again — ensures the NVM write fully commits
4. **Wait 60 seconds** — critical: NVM write must fully commit before RESET_DEVICE.
   10 seconds is NOT enough. 30 seconds is marginal. 60 seconds is reliable.
5. `RESET_DEVICE` (0x06) — device self-resets, bootloader checks CRC, finds it valid,
   re-enumerates as normal Nimbie (VID=0x1723:0x0945). No power disconnect needed.

**What did NOT work (and why):**

- `RESET_DEVICE` alone — signature not written yet, bootloader stays
- `SIGN_FLASH` + 10s wait + `RESET_DEVICE` — NVM write not committed yet (too short)
- `SIGN_FLASH` + immediate power off (no RESET_DEVICE) — also failed; power-off too fast
- Framed Jump-to-App (0x05) — not processed; bootloader echoes the packet
- **Sending RESET_DEVICE immediately after recovery** — re-enters bootloader! Do not
  send any more USB commands after the device returns to normal mode.

**Disc behavior after power cycle:** When the Nimbie powers on with a disc in an
unknown state (disc was present during bootloader mode), it automatically rejects
the disc to the reject bin rather than the accept bin. This is a safety behavior --
the Nimbie cannot determine if the disc was successfully read without a completed
`ACCEPT` command. The disc is not lost; check the reject bin.

---

## Type Checking

`pyrightconfig.json` holds my-nimbie.py to pyright strict, at zero errors. pyright needs
my-nimbie's venv to see pyusb; without it, it reports pyusb's imports as unresolved:

```sh
pyright --pythonpath ~/.python.venv/my-nimbie/bin/python my-nimbie.py
python3 my-nimbie.py --run-tests TypeCheck
```

The test is the same check; it is skipped without pyright, or without
`pyrightconfig.json` beside the file (a deployed copy).

## Critical Implementation Notes

### Allowed packets

Every write passes one check first: a denied byte or packet is refused whatever
the context, then the packet must be in the allow set of the caller's context.
A refused packet stops the command (`ERROR 081`, naming its hex); nothing is written.

```
normal endpoint 0x02, 8 bytes 00 00 cc pp 00 00 00 00:
  run          43 00, 49 00, 52 01, 52 02, 52 03, 47 01
  diagnostics  43 00, 49 00
  tray         43 00
  check-gripper  43 00, 49 00, 52 02
bootloader endpoint 0x01, 64 bytes, byte 0 shown, the other 63 are 00:
  diagnostics     00
  sign-and-reset  04, 07, 06 (sent 04 07 07 06)
denied first: normal byte 2 in {55, 56, 4A}; normal bytes 2-3 in
  {52 90, 52 99, 47 99}; bootloader byte 0 in {01, 02, 03}
```

- `run`: the verbs that move (`load`, `eject go`, `reject go`, `next`, `batch`, ...).
- `diagnostics`: `status` (plain and `-V`), `reset --diagnostics`, plain
  `reset`, `probe --raw` and the bootloader research flags. A motion command is in no diagnostics set, so `probe --raw`
  cannot send one; `--bl-scan` sends QUERY (`00`) and stops at `01`; `--bl-raw`
  passes only `00`; `--bl-read-*` and `--jump-to-app` are refused.
- `tray`: `open-tray` and `close-tray`, which move the tray by `drutil` alone.
- `check-gripper`: `reset --check-gripper`, whose one motion is ACCEPT.
- `sign-and-reset`: `reset --sign-and-reset` alone, and only while the bootloader
  (`04D8:000B`) is on the bus and the normal Nimbie (`1723:0945`) is not.

### USB Read Timeout

The interrupt IN read timeout **must be at least 20 seconds** (20,000 ms). The
reference `nimbiestatemachine` code uses `in_ep.read(IN_SIZE, 20000)`.

With shorter timeouts (e.g. the common 3-second default), reads during mechanical
operations fail with `[Errno 60] Operation timed out`. This timeout error corrupts
the USB bus state, causing subsequent operations to fail with `[Errno 5] Input/output
error`. Once this cascade starts, the only recovery is `dev.reset()` followed by
device re-enumeration.

### PLACE_DISC and USB Bus Death

The `PLACE_DISC` command (`0x52, 0x01`) is the most dangerous command from a USB
stability perspective. After sending it, the device is mechanically busy for 2-5
seconds (the dropper picks up a disc and drops it on the tray). During this time,
the microcontroller is unresponsive to USB reads.

**The problem:** If you attempt to read responses from the IN endpoint during the
mechanical operation, the reads time out. With a short timeout, this triggers
`[Errno 60]` which cascades to `[Errno 5]`, killing the USB bus.

**In my-nimbie:** after PLACE, my-nimbie reads its reply (OK, then AT+S07 about
12.6 s later) for up to 125 s under the USB lock, and sends nothing meanwhile: no
`GET_STATE` between the write and the reply. A reply that is not `OK`, then one
`AT+xx` (a state reply queued from an earlier read) stops the run M, the marker
kept.

### Dropper Retraction Delay

After a disc is placed on the tray (`PLACE_DISC` completes, `disc_in_tray = 1`),
you **must wait 0.8 seconds** before closing the tray. This gives the dropper
mechanism time to retract upward. Without this delay, the tray closes while the
dropper arm is still in position, which can jam the mechanism.

This timing was determined through hardware testing and confirmed across multiple
Nimbie units.

### USB Recovery via dev.reset()

my-nimbie does not reset the USB by itself; a USB error stops. When USB
communication breaks down (timeout cascades, I/O errors), the recovery procedure
v2.3 ran is:

1. Release the USB interface: `usb.util.release_interface(dev, 0)`
2. Send USB bus reset: `dev.reset()`
3. Wait 3 seconds for device re-enumeration
4. Re-find the device: `usb.core.find(idVendor=0x1723, idProduct=0x0945)`
5. Re-configure and re-claim the interface

2.4 stops U at the first failure instead (its next names the look and the replug):
a write that fails ("USB write failed; nothing resent", since a motion written twice
moves twice and the first may have reached the device), a state read with no reply,
in every caller (a wait for the tray included), and a failed read of the status
collector, which the run's next step reports as its stop.

### Disc in Closed Drive Detection

The Nimbie state bits **cannot detect** whether a disc is inside a closed optical
drive. When the tray closes with a disc, `disc_in_tray` becomes `0` (the Nimbie only
tracks disc on an *open* tray). This creates a blind spot for crash recovery.

my-nimbie works around this by also querying `drutil status` on macOS. If `drutil`
reports media present and the Nimbie says tray is closed with no disc on tray, then
a disc is in the closed drive. A failed `drutil status` is no answer: it stops the
run (ERROR 127), never read as an empty drive. One that gives no answer, as it hangs or
prints nothing at all, is asked again for 5 minutes: a drive that still tries to read a bad
spot, or just took in a damaged disc, does that.

---

## Diagnostic Commands

The `DIAGNOSTICS` command (`0x49`) returns internal counters as interleaved
name/value pairs:

| Counter | Description |
|---------|-------------|
| `OL-Timer` | Overload timer value |
| `Supply-N` | Supply normal counter: one per PLACE that ran, landed or not (2026-12-20) |
| `Supply-E` | Supply error counter |
| `Pulley-E` | Pulley error counter |
| `Pick-N` | Pick (grab disc) normal counter |
| `Pick-E` | Pick error counter |
| `Release-N` | Release (drop disc) normal counter |
| `Release-E` | Release error counter |

Access via: `my-nimbie reset --diagnostics` or `my-nimbie -V status`

---

## Reference Implementations

The web pages read for this README are kept as PDFs in `,archive/web/`, each with its address and the day it
was saved; they are not published, the texts being other people's.

This project was informed by two reference implementations:

### nimbie-py (original)

The original Python driver by Matt Soulanille:
[github.com/mattsoulanille/nimbie-py](https://github.com/mattsoulanille/nimbie-py)

Simple, synchronous driver using `pyusb`. Uses 20-second read timeouts. Original
state bit interpretation was offset by +1 (later corrected in nimbiestatemachine).

### nimbiestatemachine

Extended driver by Ben Roeder:
[github.com/benroeder/nimbiestatemachine](https://github.com/benroeder/nimbiestatemachine)

Adds a state machine layer with polling (no hardcoded sleeps), multi-device support
via USB port path identification, pure state machine variant, hierarchical states,
and comprehensive error recovery. This was the primary reference for my-nimbie's USB
protocol implementation.

### Operation manual (the vendor's)

"Operation Manual, Nimbie USB Plus, Model # NB21 Series", version 1.2, February 2012, 28 pages. It is
for this machine: its part number is `711-NT21-9AC6-1`, the label by the LEDs says
`749-NT21-1P02-1`, and over USB the device calls itself `NT21`. Kept as
`,archive/nb21-operation-manual-v1.2.local.pdf`, not published (Acronova's copyright).

A second label, at the hopper, says `749-NT11-1P01-2` (read by camera, 2026-12-23 00:41). Probably that
part was taken over from the older NB11: a guess, stated nowhere read.

#### 2026-12-23 01:27  #FROM:<http://www.acronova.com/kb/>

- The knowledge base the manual names for more help is gone (404). That site now sells coffee measuring
  devices, and a customer account there offers no downloads for the Nimbie.

#### 2026-12-22 23:41  #FROM:<https://disc.acronova.com/file/2/download.html> (page <https://disc.acronova.com/download/file/2.html>)

- **Filling the hopper:** one disc first, firmly on the three wheels (its drawing: one at the back,
  two towards the front), then the others on top, little by little. More discs may be added while
  a job runs, as long as the hopper is not empty yet.
- **A disc stuck in the hopper:** check that it is a standard 120 mm disc, and that the discs lie
  level.
- **Two discs dropping at once:** the same two checks, and loosen the discs from each other before
  use; one brand and type at a time, never mixed.
- **Rejected discs:** 5 fit below the machine without its legs, 30 with them. It stops when they
  cannot get out.
- **An error on the LEDs:** take all discs out of the hopper, look for one stuck inside; then off,
  30 seconds, on. To switch it off, the USB cable is unplugged first.
- **Place and care:** level, standing firmly on its legs, 6 to 30 degrees C, never moved while it is
  on. Cleaned with a damp lint-free cloth, unplugged.
- **LEDs:** its table is the one on the device's label (above).
- **Not in it:** how to adjust or service the three wheels, error codes, USB commands. The product's
  web pages do not say either; an SDK is given on request only (<https://disc.acronova.com/sdk/form.html>,
  not asked).

What follows from it: the owner's way since 2026-12-20, the first disc pressed down in front of each
wheel, is the vendor's own. Books under single feet, tried on 2026-12-20, are against it.

### Other sources on jams

#### 2026-12-23 01:58  #FROM:<https://nuxx.net/blog/2016/01/17/>

An owner of the same model (NB21-DVD) who read 1241 CD albums with it, in 2016:

- It jammed now and then. Two causes as they saw it: discs sticking together, better when they are laid
  in gently; and very thin or very thick discs, which often failed to load and were read by hand.
- A disc one drive could not read without errors was often fine in another drive.

#### 2026-12-23 01:58  #FROM:<https://github.com/benroeder/nimbiestatemachine>

- Its page says nothing about hanging or double-loaded discs.

#### 2026-12-23 01:45  #FROM:<https://web.archive.org/web/2013/http://www.acronova.com/kb/>

Acronova's old knowledge base, as the Internet Archive kept it. Many of its pages were not kept, among
them the lists for the Nimbie USB and the Nimbie USB Plus.

- **Several discs at once, not unloading, or jammed** (its article 20): discs a little larger or smaller
  than standard, so try another brand; or sticky discs, so loosen them first or leave them out.
- **Many failed discs** (30): the quality of the discs (brand and batch), a drive lens near its end, or
  discs lying upside down.
- **No LED, the fan runs** (24): no power to the main board, or a damaged one.
- **On, but not found by the computer** (34): the USB cable or port. The loader found but not the drive:
  restart both, else the board between USB and the drive is defective.
- Nothing about the three wheels, the black ring or the rims of the discs.

### BS Utility (Windows)

Acronova's official Windows application for the Nimbie NB21. See the full reverse
engineering section below: [BS Utility (Windows) — Reverse Engineering](#bs-utility-windows--reverse-engineering).

---

## BS Utility (Windows) — Reverse Engineering

**Source:** Downloaded from Acronova's product page for the Nimbie USB NB21.

| Property | Value |
|----------|-------|
| Product page | <https://disc.acronova.com/download/product/auto-blu-ray-duplicator-publisher-ripper-nimbie-usb-nb21/9.html> |
| Direct download | <https://disc.acronova.com/file/22/download.html> |
| Filename | `BSUtility_3_0_0_1.exe` |
| File size | 3.4 MB |
| Version | 3.0.0.1 |
| Dates | 2017-10-20 / 2020-09-15 |
| Stored at | `,archive/BSUtility/BSUtility_3_0_0_1.exe` |
| Format | PE32 executable (GUI) Intel 80386, stripped to external PDB, for MS Windows |

### The vendor's program, read from its code (2026-12-19, 2026-12-20)

#### 2026-12-20 02:25  #FROM:`,archive/BSUtility/BSUtility_3_0_0_1.exe` (Apple objdump; the NB thread 0x40cadc-0x40dae4, annotated in `,archive/BSUtility/analysis-2026-12-20.local/`)

What the vendor's test program does around PLACE on an NB21 (static reading, no runtime
trace):

- **It neither prevents, detects nor recovers from a disc that does not land.** It counts
  PLACE as landed on `AT+O` or `AT+S07` alone. Every other reply, `AT+S00` included, shows
  "An error occurs while loading a disc." with Retry/Cancel. Retry sends `52 01` again,
  with the tray still open and no close or reopen in between, as often as a person clicks.
  Cancel stops at once and leaves the tray and the disc where they are. `AT+S12` ("tray
  already has disc") offers Try Again, Continue (close the tray as if the disc had landed)
  and Cancel.
- **One disc per click of Test, as a state machine** with one 500 ms sleep between any two
  states: device information (`43 00`; a tray found out is closed, then 1.5 s; `3F 00`;
  `49 00`; 16 EEPROM reads `49 01`), drive online, bit 1 (disc in the input bin), tray open
  (SCSI eject, then `43 00` every 500 ms, at most 21 times, until bit 5 reads 1), PLACE,
  close, open, LIFT, close, ACCEPT.
- **It sends PLACE about 0.5 s after the first state read with the tray out**; my-nimbie
  waits about 10.7 s (bit 5 read twice 1 s apart, then bit 3 polled for `BIT3_WAIT_S`).
  It reads bit 1 before opening the tray, my-nimbie after. Nothing is read after PLACE:
  the next action is the tray close, 500 ms later.
- **PLACE goes out twice by itself only when the reply lacks `OK` or `AT+`**: the sender
  joins the packets up to the first one containing `AT+` with `;` (gives up after 31
  empty reads) and re-sends after 100 ms while either is missing. With the observed `OK`,
  `AT+S00` it does not.
- **`52 90` is not an NB21 command in the vendor's flow:** only the NK50Y thread sends it,
  for its second unit (an NB11), when the drive tray did not read open within 20 passes
  and the user picked Continue; its reply is judged like PLACE's.
- **`52 99` on the NB is LIFT's recovery only** (after `AT+S12` on LIFT: close, `52 99`,
  open, LIFT again). The dual-drive (Xb) thread also sends it at the start of a test when
  the first character of its own state string reads `1`, and as a general recovery.
- **`AT+S01` and `AT+S08` are tested only in the dual-drive (Xb) thread**, never in the NB
  thread.

What follows for my-nimbie (inferred): no software cause of the tilt is in the vendor's
code; its own flow meets `AT+S00` the same way and leaves it to a person. The difference
worth a test: the 10.7 s between tray out and PLACE (no known mechanism
links it to the tilt). The vendor's repeated PLACE after `AT+S00` was tried on 2026-12-20
10:44 (see that run): it does not land the disc.

#### 2026-12-19 01:30  #FROM:`,archive/BSUtility/BSUtility_3_0_0_1.exe` (Ghidra 12.2 headless, Apple objdump)

Corrections to the sections below, from the disassembly:

- **Not a Delphi program but Borland C++Builder** (VCL underneath): the string
  `Borland C++ - Copyright 2002 Borland Corporation` at VA 0x493000, exports such as
  `@@Nbthread@Initialize`, linker 5.0, `borlndmm`. Internal string `BS DTX 3.0.0.1 Build
  Date: 2016-11-10` (VA 0x4936cb). Units: Unit1, Nk50vthread, Nk50ythread, Cd20thread,
  Xbthread, Nbthread, Unit2, Device. One 22-entry command table (VA 0x4979dc for the NB
  copy) serves all of them; the NB thread handles NB11 (PID_0923) and NB21 (PID_0945).
- **No HID.** The program opens the device through SETUPAPI with the interface GUID
  `{a5dcbf10-6530-11d2-901f-00c04fb951ed}`, reading `...\PIPE00` and writing `...\PIPE01`
  (the layout of the Windows BulkUSB sample driver; inference: a vendor kernel driver),
  synchronous, no timeout of its own.
- **`AT+I00` and `AT+I99` are log labels**, not responses: the program labels packets as
  `AT+<char cmd[2]><hex cmd[3]>`, so `49 00` is `AT+I00` and `49 99` is `AT+I99`.
- **New commands:** `3F 00` ("Get device information", the only error query the vendor
  has; sent at every test start and after every `AT+E`; reply token 2 names the model,
  e.g. NK50Y) and `49 01 <aa> <aa+7>` (EEPROM read, aa = 0x00 to 0x78 in steps of 8, 16
  reads of 8 bytes, sent at every test start). Neither was sent by us yet.
- **`52 03` (REJECT) is not in the vendor's table and is never sent by it.** The vendor
  has `52 02` ACCEPT, `52 01` PLACE, `47 01` LIFT, `52 99` (recovery after `AT+S12` on
  LIFT: close tray, `52 99`, open tray, LIFT again), `52 90` (sent only by the NK50Y
  thread: 2026-12-20 above), `47 99` (XB models only).
- **Not in the binary at all:** `4A`, `55`, `56`, any firmware or bootloader code, and the
  strings `AT+S00`, `AT+S03`, `AT+S10`, `AT+S14`, `AT+E09`. Known AT+ strings: `AT+?`,
  `AT+E`, `AT+I00`, `AT+I99`, `AT+O`, `AT+S01`, `AT+S07`, `AT+S08`, `AT+S12`.
- **State string:** the parser expects `"OK;{.........}"` (nine characters between braces).
  The NB code reads only bit 1 (disc in input bin) and bit 5 (tray out); bits 0, 2, 3, 4, 6,
  7, 8 are never read.
- **Reply rule:** the central sender re-sends a command after 100 ms unless the joined reply
  holds both `OK` and `AT+`; the result is the packets up to the first one containing `AT+`, joined by `;`; success is
  `AT+O` (PLACE also `AT+S07`). An `AT+E` reply raises Retry/Cancel and the retry sends
  `3F` instead of the motion command; the digits after `AT+E` are never parsed.
- **Timing:** no `Sleep()`; waits are 100 ms (resend and drive discovery), 500 ms (between
  passes, tray polls), 1500 ms (after closing a tray found open). Tray open or close: SCSI
  command (`1E` allow removal then `1B` eject / load), then up to 21 polls of 500 ms.
- **The drive is found** by ejecting each candidate and polling GET_STATE every 100 ms until
  tray_out reads 1 three times in a row, then closing it.

### Binary Identity

```text
file BSUtility_3_0_0_1.exe
BSUtility_3_0_0_1.exe: PE32 executable (GUI) Intel 80386 (stripped to external PDB), for MS Windows
```

Window title string found in binary: `"BS Autoloader Utility"`

Version string format: `"Test program version : %s"`

### Runtime Platform: Delphi

The BS Utility is a **Borland Delphi (Object Pascal)** application, not C or C++.
This is confirmed by the presence of Delphi-specific exception class names in the
binary strings:

- `EStreamError`
- `EOSError`
- `EListError`
- `TWindowState`
- `TConversion`
- `TConversionFormat`

It also uses `ImmGetConversionStatus` / `ImmSetConversionStatus` (Windows IME API),
indicating Japanese language input support was included.

**Implication for protocol analysis:** Delphi string handling and USB I/O library
calls differ from C/C++, but the wire protocol is identical. The Delphi runtime does
not affect the byte-level USB HID packets or the AT+ command/response encoding.

### AT+ Protocol Evidence

The following AT+ codes appear verbatim in the binary, confirming the protocol used
by my-nimbie's Python driver:

| String | Role |
| ------ | ---- |
| `AT+O` | Success / operation accepted |
| `AT+E` | Error prefix |
| `AT+S01` | Status code 01 |
| `AT+S07` | Status code 07 (disc placed on tray) |
| `AT+S08` | Status code 08 |
| `AT+S12` | Status code 12 (tray already has disc) |
| `AT+I00` | Device info query (see below) |
| `AT+I99` | Device info query (see below) |

Format string found in binary:

```text
"AT+%C%02X = %s"
```

This confirms that AT+ command opcodes consist of **one ASCII letter** (`%C`) followed
by a **two-digit hex number** (`%02X`), matching the `AT+S07`, `AT+E09`, etc. pattern
throughout the protocol.

The model-tagged variants found in strings:

```text
"(NK50Y-NB11) AT+I00"
"(NK50Y-NB11) AT+I99"
"(NK50Y-NK50) AT+I00"
"(NK50Y-NK50) AT+I99"
"AT+%C%02X = %s"
"AT+? = %s"
```

### Error Message Strings

All error strings found verbatim in `BSUtility_3_0_0_1.exe` via `strings` analysis.
These are the user-visible error descriptions shown by the Windows utility when the
device returns an error code.

```text
An error occurs when autoloader picks up a disc from the loading area.
An error occurs when autoloader picks up a disc from the tray.
An error occurs when autoloader unloads a disc in the output area.
An error occurs when autoloader moves to the waiting area.
An error occurs when a disc is flipped to the lower drive.
An error occurs when a disc is unloaded to the output bin from the lower drive.
An error occurs when a disc is unloaded to the tray.
An error occurs when discs are unloaded to the output bin from the dual drives.
An error occurs when one tray opens. The other tray is not existing.
An error occurs when pick up disc.
An error occurs when the dual drives pick up discs.
An error occurs when the dual trays close up.
An error occurs when the dual trays open.
An error occurs when the lower drive closes up.
An error occurs when the lower drive picks up a disc.
An error occurs when the lower tray already has disc on it.
An error occurs when the lower tray opens.
An error occurs when the printer ejects the tray.
An error occurs when the tray already has disc on it.
An error occurs when the tray closes up.
An error occurs when the tray opens.
An error occurs when the tray picks up a disc.
An error occurs when the trays already have discs.
An error occurs when the upper drive picks up a disc.
An error occurs when the upper tray already has disc on it.
An error occurs when the upper tray closes up.
An error occurs when the upper tray opens.
An error occurs when tray backward.
An error occurs when tray closes up.
An error occurs when tray moves to the loading area.
An error occurs when tray moves to the printing area.
An error occurs when tray moves to the reject area.
An error occurs when tray opens.
An error occurs when trays open.
An error occurs while loading a disc.
An error occurs while picking up a disc.
An error occurs while switching to CD/DVD mode.
An error occurs while switching to paper mode.
An error occurs while unloading a disc to the output bin.
An error occurs while unloading a disc.
An error occurs with DupliQ
An error occurs with NB11 of NK50Y.
An error occurs with NK50V.
An error occurs with NK50Y.
An error occurs with the motor.
An error ocurrs with motor.
An error with NB11 port.
An error with the eject ramp
An error with the motor.
An error with the printer port.
The output bin is not attached properly.
The output ramp is not open.
```

Note: `"An error ocurrs with motor."` contains a typo (`ocurrs`) — reproduced
verbatim from the binary.

Several of these messages refer to hardware features not present on the NB21 (dual
drives, lower/upper trays, printer, paper mode, flip mechanism). This confirms the
utility supports multiple Acronova product lines using a shared codebase, and the
NB21 only exercises a subset of the error conditions.

### Operational Step Labels

These strings appear to be progress/step labels shown in the utility's UI during
autoloader operations:

```text
Autoloader moves to the ready area
Check disc in the input bin
Check eject ramp
Check if tray opens
Check if trays open
Check output bin
Check output ramp
Load disc to lower tray
Load disc to the lower tray
Load disc to the tray
Load disc to the upper tray
Lower tray close
Lower tray open
Pick up disc
Pick up disc from input bin
Pick up disc from lower tray
Pick up disc from the tray
Pick up disc from upper tray
Pick up discs
Supply the loader mechanism with discs.
Supply the loading area with discs.
Tray moves to loading area
Tray moves to reject area
Tray moves to the loading area
Unload disc
Unload disc to output bin
Unload discs to output bin
Upper tray close
Upper tray open
Accept
Input/output error
```

### Device Model Support

The BS Utility supports multiple Acronova product lines from a single binary. Models
identified from string analysis:

| Model | Description |
| ----- | ----------- |
| `NB21` | The device this project controls (Nimbie USB Plus NB21) |
| `NK50Y` | Different product line; referenced repeatedly in model-tagged AT+I strings |
| `NK50V` | Referenced in error string `"An error occurs with NK50V."` |
| `NB11` | Referenced as `"(NK50Y-NB11)"` — appears to be an NB11 sub-module of NK50Y |
| `NK50` | Referenced as `"(NK50Y-NK50)"` — NK50 drive module within NK50Y |
| `DupliQ` | Duplicator product; referenced in `"An error occurs with DupliQ"` |

The presence of printer-related strings (`"An error occurs when the printer ejects the
tray."`, `"An error occurs while switching to paper mode."`, `"An error when tray moves
to the printing area."`) indicates the utility also supports Acronova's disc-printing
product variants.

### USB Enumeration Strings

Verbatim from binary:

```text
Device : USB#VID_%04X&PID_%04X#%d  %s
---------- Find USB 3.0 HUB / Device ----------
---------- End Find USB 3.0 HUB / Device ----------
```

The format string `USB#VID_%04X&PID_%04X#%d  %s` is the Windows device instance path
format (e.g. `USB#VID_1723&PID_0945#1  AUTO DUPLICATOR`). The utility enumerates USB
devices using Windows device manager APIs, not raw HID calls — consistent with Delphi
Windows application patterns.

The presence of dedicated USB 3.0 hub detection (`"---------- Find USB 3.0 HUB / Device
----------"`) suggests the utility has specific USB 3.0 detection logic, likely to
identify devices connected through USB 3.0 hubs versus direct connections.

### Undocumented Commands: AT+I00 and AT+I99

The strings `AT+I00` and `AT+I99` appear paired with model identifiers:

```text
(NK50Y-NB11) AT+I00
(NK50Y-NB11) AT+I99
(NK50Y-NK50) AT+I00
(NK50Y-NK50) AT+I99
```

These are device information query commands not documented in any public Acronova
material, and not implemented in either reference Python driver. Based on context:

- `AT+I00` — likely "device info start" or "firmware version query"
- `AT+I99` — likely "device info end" or a second info variant

The `I` prefix (letter `I` + two-digit hex) matches the `AT+%C%02X` format string
exactly: `AT+` + letter `I` + hex `00` or hex `99`.

These commands have not been probed on the NB21. They may not be supported on the
NB21 (which may use different command bytes), or they may return device identification
strings. Use caution if attempting to probe these on live hardware.

---

## Known Issues / Crash Log

### LIFT_DISC AT+E09 — Batch Crash 2026-03-29

**Date:** 2026-03-29
**Disc:** #205 in a running batch (readdvd flavor)
**Phase:** LIFT_DISC, after successful dvdbackup

#### What happened

During batch processing of disc #205, `dvdbackup` completed successfully (exit
code 0). The disc data was fully written to disk before any crash occurred.

The subsequent LIFT_DISC command (`0x47, 0x01`) returned `AT+E09` instead of
the expected `AT+O` / `AT+S` sequence.

#### Old behavior (pre-fix)

The old code called `err()` directly on any `AT+E09` response from LIFT_DISC:

```python
# old code -- crash path
if response == "AT+E09":
    err(f"LIFT_DISC returned AT+E09")   # -> sys.exit(1)
```

This caused an immediate `sys.exit(1)`, leaving the disc in the open tray and
the batch process dead. The drive tray remained open after the crash.

#### Observed consequence: "No disc in drive"

After the crash, running `drutil status` reported no disc present. This is
expected: `drutil` queries the optical drive, and the drive tray was open
(the disc was sitting on the open tray, not inside the drive). An open tray
appears as "no media" to the OS. The disc data was safe — the crash happened
after the backup completed.

#### Fix applied

2.4 sends LIFT once; E09 and S12 stop. Any reply to LIFT other than `OK` and
`AT+O` (`AT+S00`, `AT+S03`, `AT+E09`, `AT+S12`, none, or one out of shape) stops
M: the disc may be in the mechanism, the reply is kept in the marker's `reply=`,
and nothing moves after it. Retrying hid the state the reply reported: an
`AT+S12` came with the disc already lifted.

#### Recovery after this crash

```bash
my-nimbie status         # confirm disc #205 data already written, tray open
my-nimbie eject go       # lift disc #205 from the open tray, drop it to the front bin (UNVERIFIED)
                         # (or: my-nimbie close-tray, then
                         #  my-nimbie batch readdvd --use-loaded --offset 204  to read #205 again)
my-nimbie batch readdvd --offset 205   # continue from disc #206
```

Disc #205 did not need to be re-ripped.

---

### macOS Display Sleep Causes DVD Mount Failure → Bad Reject (2026-03-29)

**Date:** 2026-03-29
**Affected discs:** #215, #216, #217
**Symptom:** Three consecutive good discs rejected without being read; `wait_for_mount()` timed out (60 s) with the disc never appearing in `/Volumes/`.

#### Root cause: macOS Disk Arbitration vs. display sleep

macOS uses a subsystem called **Disk Arbitration** (`diskarbitrationd`) to detect
removable media and automatically mount them. When the display goes to sleep,
macOS aggressively throttles background I/O and Disk Arbitration events to save
power. The optical drive still spins and reads the disc, but the **"disk arrived"
notification** that triggers auto-mount is suppressed — macOS never calls mount
for the new disc, so it never appears in `/Volumes/`.

This only affects optical media (DVD/CD/BD). Hard drives and SSDs are already
mounted and not affected. Each disc insertion is a new Disk Arbitration event,
so every disc in a batch is vulnerable if the display sleeps between discs.

The display had stayed on during discs #213 and #214 (mounted in ~8 s each),
then slept during the ~3-minute inter-disc gap, causing #215–#217 to never mount.

#### Fix: caffeinate + manual-mount fallback

Two defenses were added to `cmd_batch()`:

1. **`caffeinate -d -i -w <pid>`** is launched at batch start and runs for the
   entire batch duration:
   - `-d` prevents display sleep
   - `-i` prevents system idle sleep
   - `-w <pid>` exits automatically when the batch process exits
   With the display kept on, Disk Arbitration operates normally and DVDs mount
   within seconds.

2. **`_force_mount_optical()`** as a safety net: if `wait_for_mount()` reaches
   half of its timeout without seeing the disc in `/Volumes/`, it calls
   `diskutil mount /dev/<disc>` explicitly, bypassing Disk Arbitration entirely.
   This covers edge cases where caffeinate fails to start or is killed.

**Now:** when a disc has not mounted within `mount_timeout`, its rescue reads it (`readdvd` with
`dvd_rescue` set). Without one, `next` and `load` stop with it in
the closed drive (rc 1); a `batch` drops it below the Nimbie, recorded `FAILED`, and stops
at the third in a row, so a Mac that no longer mounts discs costs two drops, not a stack.
A folder at the mount
point (a `VIDEO_TS` left there) no longer passes for a mounted disc.

#### Unmount dissent (same batch run, disc #212)

On the same day, `diskutil unmount` failed with:

```text
Unmount failed for /Volumes/...: dissented by PID 190 (loginwindow)
```

macOS Finder (via loginwindow) holds optical volumes and can veto unmount
requests. The batch crashed mid-accept sequence.

**Now:** `unmount_disc()` tries `diskutil unmount force <path>` when the plain
unmount is refused or takes more than 30 s (for `eject` and the batch,
after their own reader ended; `unmount` never forces). Force unmount overrides
the loginwindow veto. Confirmed working on subsequent discs.

---

### A Weak Charger Empties the Battery Under a Run (2026-12-30)

**Symptom:** a laptop that encoded overnight, plugged in, was off in the morning. The disk
on its USB port had lost its power in the middle of a film; the film was lost, and every
film after it failed at once, as the disk was gone.

**What the system's own record showed** (`pmset -g log`, `pmset -g adapter`): the supply gave
10 W (5 V, 2 A), as a USB port or a small charger does. macOS said "AC Power" and "charging"
all along. Two-pass hardware encoding of DVDs took the battery from 100 % at 00:49 to 73 % at
01:27, 11 % at 02:47 and 1 % at 05:37, when macOS hibernated ("Low Power Sleep"). It woke
seven hours later without a restart, and the programs went on. With 60 W the same work
charged the battery from 67 % to 100 % in 3 h.

So "plugged in" says nothing; the watts and the battery do.

**Now** (2.26): before each disc of a `batch` and each film of `catalog --encode`, my-nimbie
reads `pmset -g adapter` and `pmset -g batt`. On battery, below 45 W, while the battery
discharges, or below 20 %, it waits, says why in one line (again every 5 minutes), and goes on
by itself. What has begun is finished: a disc or a film is short beside a battery of 20 %. A
Mac without a battery is not asked. `caffeinate`, which `batch` holds, does not help here: it
keeps a Mac awake, not powered.

---

## TODO / OPEN Research Questions

### ERROR LED State — Not Yet Readable (2026-03-30)

**Status:** OPEN

The label's table (see "LED Indicators") says a flashing LED 1 is the hardware
error state; whether `GET_STATE` carries it is what is open here.

The Nimbie ERROR LED turns on when the cam ring jams (PLACE_DISC fails). We
confirmed this on 2026-03-30 (retainer wheel stuck, disc #346). `my-nimbie status`
cannot report the ERROR LED state because `GET_STATE` (0x43) only returns 9 state
bits, none of which are currently known to encode LED state.

**What is known:**

The `GET_STATE` response `{xxxxxxxxx}` has 4 confirmed bits and 5 unknown bits:

| Bit | Name                  | Confirmed |
| --- | --------------------- | --------- |
| 0   | Unknown               | No        |
| 1   | `disc_available`      | Yes       |
| 2   | Unknown               | No        |
| 3   | `disc_in_tray`        | Yes       |
| 4   | `disc_lifted`         | Yes       |
| 5   | `tray_out`            | Yes       |
| 6   | Unknown (usually `1`) | No        |
| 7   | Unknown               | No        |
| 8   | Unknown               | No        |

The ERROR LED state is almost certainly encoded in one of bits 0, 2, 6, 7, or 8 —
but the observation window was missed. The ERROR LED was lit on 2026-03-30 but
`reset --diagnostics` could not be run at that moment (USB was busy / batch had
just crashed).

**What to do next time the ERROR LED is on:**

Run immediately, before anything else:

```sh
my-nimbie reset --diagnostics
```

`reset --diagnostics` sends only reads (`43 00`, `49 00`). 2.4 sends nothing
else while ERROR is lit: what turns it off is not yet observed. If it goes off,
run `reset --diagnostics` again at once, and record here what was done before.
Compare the two raw state
strings — the bit that flips between ERROR=on and ERROR=off is the ERROR LED bit.
Record the result here.

**Also check:** The status collector of `batch` and `next` logs the raw state string
(`"raw": "0100001xx"`) and each bit that changes (see "The status log"). If the ERROR
LED lights during a run, its string is in `$DATA_BASE_DIR/<user>/my-nimbie/status-log.json`.

---

### AT+I00 and AT+I99 — Unknown Commands (2026-03-30)

**Status:** OPEN

`strings BSUtility_3_0_0_1.exe` revealed two response codes not in any public
documentation and not implemented in either reference driver:

```text
AT+I00
AT+I99
```

These follow the `AT+%C%02X` format (`I` + two-digit hex). They appear for both
NK50Y and NB11 models (the NB21 is the NB11 successor, same family). No binary
command byte is known to trigger them.

**Hypothesis:**
- `AT+I` class = device Info queries (firmware version, hardware ID, etc.)
- May be triggered by an undiscovered binary command byte (not in our 0x00-0xFF
  scan results from bootloader mode — the scan was done in bootloader, not normal mode)

**Next steps:**
1. When Nimbie is idle (no batch), run a targeted probe of unknown command bytes
   in normal firmware mode looking for `AT+I` responses:
   `my-nimbie probe` sends only the diagnostics set ([Allowed packets](#allowed-packets)):
   such a scan needs an allow set of its own first.
2. Check if `AT+I00` / `AT+I99` appear in the monitor JSON log during normal
   operation (if the device sends them unsolicited).
3. Decompile `BSUtility_3_0_0_1.exe` with Ghidra to find what binary command
   triggers the `AT+I` response handling code.
