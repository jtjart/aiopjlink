# aiopjlink2

A typed asyncio library for controlling [PJLink](https://pjlink.jbmia.or.jp/english/) projectors over TCP.


[![PyPI](https://img.shields.io/pypi/v/aiopjlink2?logo=python&logoColor=%23cccccc)](https://pypi.org/project/aiopjlink2)
![PyPI - License](https://img.shields.io/pypi/l/aiopjlink2)
![PyPI - Python Version](https://img.shields.io/pypi/pyversions/aiopjlink2)
![PyPI - Downloads](https://img.shields.io/pypi/dm/aiopjlink2)

## What is PJLink?

PJLink is a manufacturer-independent protocol for operating data projectors over `TCP/IP`. It is defined in two parts:
- [Class 1](https://pjlink.jbmia.or.jp/english/data/5-1_PJLink_eng_20131210.pdf) (basic control and status) and
- [Class 2](https://pjlink.jbmia.or.jp/english/data_cl2/PJLink_5-1.pdf) (extensions for higher resolutions, more inputs, and extra queries and notifications).

## Features

* High-level, fully typed asyncio API (`py.typed`) with one command group per feature
* One connection reused for follow-up commands, opened lazily and replaced when the projector drops it
* One overall deadline per command, whatever stage it is in
* A per-command connection mode for projectors that cannot handle more
* Password authentication with SHA256 (specification 2.10) and automatic fallback to MD5
* Searching the network for projectors by UDP broadcast (§3.2), by IPv4 or IPv6
* Listening for the status notifications projectors send on their own (§3.3): power, errors, input, link-up
* Python 3.11–3.14; tested on Linux, macOS and Windows

## Supported commands

| Group | Class 1 | Class 2 |
|---|---|---|
| `power` | `POWR` | |
| `sources` | `INPT`, `INST` | `INNM`, `IRES`, `RRES`, `INPT`/`INST` with extended indexes (`A`–`Z`) |
| `mute` | `AVMT` | |
| `errors` | `ERST` | |
| `lamps` | `LAMP` | `RLMP` |
| `filter` | | `FILT`, `RFIL` |
| `speaker`, `microphone` | | `SVOL`, `MVOL` |
| `freeze` | | `FREZ` |
| `info` | `NAME`, `INF1`, `INF2`, `INFO`, `CLSS` | `SNUM`, `SVER` |

Finding projectors on the network (`SRCH`/`ACKN`, §3.2) is done by `search()`, see [below](#searching-for-projectors).
Status notifications (`LKUP`, `ERST`, `POWR`, `INPT`, §3.3) are received by `listen_notifications()`, see [below](#status-notifications).

## Installation

```bash
pip install aiopjlink2
```

## Usage

Create one `PJLink` object and call its command groups. The first command connects, later ones reuse the connection, and leaving the `async with` block (or calling `close()`) releases it.

```python
import asyncio

from aiopjlink2 import PJLink


async def main() -> None:
    async with PJLink(address="192.168.1.120", password="secret") as link:
        await link.power.turn_on()
        await asyncio.sleep(5)
        print("errors =", await link.errors.query())
        await link.power.turn_off()


asyncio.run(main())
```

One object may be shared between tasks: commands are sent one after the other.

## Searching for projectors

`search()` finds the projectors on the network (§3.2). It broadcasts one UDP datagram and yields each projector as it answers:

```python
import asyncio
from aiopjlink2 import search


async def main() -> None:
    async for found in search(duration_seconds=12):
        print(found.address, found.mac_address)  # 192.168.1.120 00:11:22:33:44:55


asyncio.run(main())
```

To wait for all of them, collect them: `found = [result async for result in search(duration_seconds=12)]`.

A `SearchResult` has the `address` the answer came from, which goes straight into `PJLink(address=...)`, and the projector's `mac_address` (lower case, `aa:bb:cc:dd:ee:ff`), which stays the same when the address changes. No password is needed to search (§6).

**To stop as soon as the one you want has answered,** leave the loop and close the generator, so the socket is released at once:

```python
from contextlib import aclosing
from aiopjlink2 import search


async def find_address(mac_address: str) -> str | None:
    async with aclosing(search()) as results:
        async for result in results:
            if result.mac_address == mac_address:
                return result.address
    return None
```

**Time.** The spec has the controller listen for 30 seconds, and that is the default `duration_seconds`. Projectors wait a random time of up to 10 seconds before they answer, so about 12 seconds is enough for a person who is waiting, and shorter risks missing some.

**Networks.** The default target, `255.255.255.255`, only reaches the one network the operating system chooses. On a machine with several (Home Assistant often has), give the broadcast address of each, or `ff02::1` for IPv6, with the interface (`ff02::1%eth0`) when there are several:

```python
await search(broadcast_address=["192.168.1.255", "10.0.0.255"])
```

The address of a single projector works as well. Host names do not: they are not broadcast addresses. A broadcast does not cross a router, and does not leave a container that is not on the host network.

**Reliability.** The search is UDP, so a datagram can get lost (§6), and a projector that has just been switched on may not answer yet. Nothing found is not proof that nothing is there: search again. Device search is defined by PJLink Class 2, so a projector that only speaks Class 1 is not expected to answer.

**Local port.** Both ends use UDP port 4352 (Fig. 1 of the spec leaves open whether a projector answers the port the request came from, or port 4352), so the search sends from, and listens on, port 4352. That means one search at a time per local address: a second one, or another program using the port, raises `PJLinkNoConnectionError`. Pass `local_port=0` to let the operating system choose a port; that only works with projectors that answer the port the request came from. `local_address` picks the local interface.

Anything else that arrives on the port is ignored. Nothing authenticates the sender, so after 1024 different answers the rest are dropped, and a flood of made-up answers cannot fill the memory. Problems on this machine (the port is in use, there is no network) raise `PJLinkNoConnectionError`, and a wrong argument raises `ValueError`.

## Status notifications

A projector can report changes of its state by itself (§3.3): it started warming up or cooling down, an error appeared or went away, an input switch is completed, or its PJLink communication became ready (the power cable was connected). `listen_notifications()` yields each of them as it arrives:

```python
import asyncio

from aiopjlink2 import ErrorsChanged, InputChanged, LinkUp, PowerChanged, listen_notifications


async def main() -> None:
    async for notification in listen_notifications():
        match notification.event:
            case PowerChanged(powered_on=powered_on):
                print(notification.address, "power", "on" if powered_on else "off")
            case InputChanged(mode=mode, index=index):
                print(notification.address, "input", mode, index)
            case ErrorsChanged(levels=levels):
                print(notification.address, "errors", levels)
            case LinkUp(mac_address=mac_address):
                print(notification.address, "is ready again:", mac_address)


asyncio.run(main())
```

A `Notification` has the `address` it came from (what you give `PJLink(address=...)`) and an `event`: `LinkUp`, `ErrorsChanged` (the same table as `link.errors.query()`), `PowerChanged` or `InputChanged` (the same mode and index as `link.sources.get()`). One listener serves every projector on the network, so with several projectors, run **one** listener and pass each notification on by its `address`. Stop it by canceling the task, or, to release the socket at once when you leave a loop, with `contextlib.aclosing`, as for `search()` above.

**The projector has to be set up to send them.** The specification says the projector sends to "the IP address registered in advance", and leaves open how that is done: look for a notification or "status notification" destination in the projector's network settings, and enter the address of the machine the listener runs on. The library only listens, and it needs no password.

**Do not rely on them alone.** The protocol is UDP (§6): a notification can get lost, and a projector that was not reachable when the state changed never says so. Nothing authenticates the sender either, so anyone on the network can send one. Treat a notification as the cue to ask the projector over the authenticated connection (`link.power.get()`, `link.errors.query()`, ...), and keep polling at a long interval as a safety net.

**What they say.**

* `PowerChanged` has two values only: `powered_on` is true for "on" and "warming up", false for "off" and "cooling down" (§3.3.2). Ask `link.power.get()` for the exact `Power.State`.
* A projector that has no warm-up or cooling time reports the switch to on or off itself.
* Datagrams that are not notifications, or hold a value this library does not know, are ignored (and logged at `DEBUG`).

**Local port.** Projectors send to UDP port 4352 (§3.3), so the listener binds it, on all IPv4 interfaces. `local_address` picks one interface, or `"::"` for IPv6 (a listener is for one IP version). Only one program can use the port at a time, and **the search uses it too**: while a listener runs, `search()` fails with `PJLinkNoConnectionError`, unless it is given another `local_port`. `search(local_port=0)` works with projectors that answer the port the request came from, but not with those that answer port 4352 (see [above](#searching-for-projectors)). The way out is to search before listening starts, or to stop listening while searching. In a container, the datagrams only arrive if it is on the host network, and a firewall has to let UDP port 4352 in.

If more than 256 notifications are waiting to be taken, the newest are dropped, so a flood of datagrams cannot fill the memory. A socket that cannot be opened (the port is in use, ...) raises `PJLinkNoConnectionError`, and a wrong argument raises `ValueError`.

## Connection handling

```python
PJLink(address)  # reuse the connection, release it after 25 s idle
PJLink(address, idle_timeout_seconds=2)  # one connection per burst of commands (e.g. per poll)
PJLink(address, persistent=False)  # one connection per command
```

| Mode | Behavior | Use it for |
|---|---|---|
| Default (`idle_timeout_seconds=25`) | One connection reused across polls; authentication sent once per connection. | Long-running programs polling every few seconds. |
| `idle_timeout_seconds=2` | One connection per poll, closed 2 s after the last command. | Freeing the projector between polls. |
| `persistent=False` | One connection and one authentication per command; nothing to close. | Projectors that cannot handle several commands per connection. |

The spec allows both styles (§5.3, §5.4). With `persistent=True`:

* **Reconnecting is automatic.** A connection the projector dropped (it does so after 30 s of silence) is replaced by the next command.
* **A failed command never poisons the next one.** After a timeout, cancellation or any unexpected error the connection is dropped, so a late answer is never mistaken for the next answer.
* **Data the projector sends unasked is discarded.** Some projectors volunteer a status line of their own (one was seen to send `%1powr=0` after a power-on command). Nothing can be the answer to a command that has not been sent yet, so whatever has arrived by then is thrown away before the next command goes out, and shows up in the debug log as `discarded unsolicited data`.
* **Queries are repeated once** on a new connection if the kept one turns out to be dead. Commands that change something (power, input, volume, ...) are not: the projector may already have carried them out, so you get `PJLinkConnectionClosedError` and decide.

Every command has a single deadline, `timeout_seconds` (default 4), covering connect, greeting, send and answer. A command waiting behind others in the queue is bound by `timeout_seconds` for each of them.

`timeout_seconds` is how long a projector may take to answer. The exception is a command that carries a password: a projector answers a wrong password only after two seconds (§5.1), so such a command is given at least 3 s to be answered, whatever `timeout_seconds` is, and a wrong password is reported as `PJLinkAuthenticationError` rather than as a dead connection. There is therefore no minimum for `timeout_seconds`.

## Authentication

A projector with a password uses MD5 (PJLink up to 2.00) or SHA256 (PJLink 2.10, §5.1). By default the library does what the spec describes for a controller that knows both: after the projector's greeting it asks `PJLINK 2`. A projector that supports SHA256 answers with a random number and is authenticated with it. For any other reaction (`ERR1`, `ERR2`, `ERRA`, an echo, hanging up, silence) the library drops the connection and reconnects with MD5, as the spec and the JBMIA application guideline (§6) prescribe.

```python
PJLink(address, password="secret")  # SHA256 if the projector can, otherwise MD5
PJLink(address, password="secret", authentication=PJAuth.SHA256)  # never MD5: PJLinkNotSupportedError if it cannot
PJLink(address, password="secret", authentication=PJAuth.MD5)  # never asks for SHA256
```

* **The answer is remembered.** Once a projector has not said yes to the question (it answered with an error, hung up, or stayed silent), MD5 is assumed from then on and new connections go straight to MD5, so only the first one pays for the question. That also protects a projector that cannot cope with the question (it may lock up for 30 s, guideline behavior 6) from being put out of action again by every new connection.
* **A rejected MD5 digest is retried at once.** If MD5 is rejected by a projector that never said it lacks SHA256 (the question was skipped because MD5 was assumed or worked before, or went unanswered), it may have been switched to SHA256 or just missed the question. The same command then asks again on a new connection, for SHA256 only, with a deadline of its own (a command can thus make two attempts, each bounded by `timeout_seconds`). A projector that did answer the question with an error is not asked again, and a wrong password is never tried twice. A rejected command was not carried out, so this is safe for commands that change something.
* **A silent projector costs time once.** The question is bound by 2 s, and by half of `timeout_seconds`, so that the command can still reconnect. For a projector that cannot cope with the question at all, use `PJAuth.MD5`.
* **`ERRA` in answer to the question is not a wrong password.** Some MD5-only projectors answer it that way. A wrong password is reported as `PJLinkAuthenticationError` once the digest has been sent.
* **With `persistent=False`** every command does the whole handshake (question included) on its own connection.
* **Security note.** The fallback can be provoked by anyone who can tamper with the traffic. If all your projectors support SHA256, use `PJAuth.SHA256`.

## Error handling

Everything the library raises derives from `PJLinkError`:

```
PJLinkError
├── PJLinkConnectionError            projector unreachable or not talking
│   ├── PJLinkNoConnectionError      refused / no greeting / no response in time / no search socket
│   └── PJLinkConnectionClosedError  closed or reset by the projector
├── PJLinkAuthenticationError        password missing or wrong
├── PJLinkProtocolError              what the projector sent is not valid PJLink
├── PJLinkUnexpectedValueError       valid PJLink, but a value the library does not know
└── PJLinkProjectorError             the projector answered with an error
    ├── PJLinkNotSupportedError      ERR1    not supported ("no lamp", "no speaker installed", SHA256 when required, ...)
    ├── PJLinkInvalidParameterError  ERR2    parameter out of range
    ├── PJLinkNotReadyError          ERR3    unavailable now (standby, warming up, `OK` to a status query)
    └── PJLinkMalfunctionError       ERR4    projector or display failure
```

```python
try:
    state = await link.power.get()
except PJLinkNotReadyError:
    state = Power.State.OFF  # standby or not ready
except PJLinkConnectionError:
    ...  # unavailable, try again later
except PJLinkAuthenticationError:
    ...  # ask for a (new) password
except PJLinkError:
    ...  # anything else
```

`ValueError` is raised for invalid arguments (a programming error). The full table of situations is in `aiopjlink2/exceptions.py`.

## Debug logging

Traffic is logged at `DEBUG` level on the `aiopjlink2` logger (authentication tokens are redacted):

```python
import logging

logging.basicConfig(level=logging.DEBUG)
```

## Issues & Support

- **Home Assistant integration issues:** Please report bugs with the Home Assistant `pjlink` integration in the [Home Assistant Core issue tracker](https://github.com/home-assistant/core/issues/new?template=bug_report.yml&integration_link=https://www.home-assistant.io/integrations/pjlink/).
- **Standalone library issues:** If you encounter a protocol bug, projector compatibility quirk, or issue directly in `aiopjlink2`, please open an issue in [this repository](https://github.com/jtjart/aiopjlink/issues).

## Development

The easiest way to start is the [dev container](.devcontainer/devcontainer.json): open the repository in VS Code and choose "Reopen in Container". Python 3.14, [uv](https://docs.astral.sh/uv/), the dependencies and the pre-commit hooks are set up automatically.
Working without the container is possible too. See [CONTRIBUTING.md](CONTRIBUTING.md) for the setup, the checks and the code layout.

Only names exported from `aiopjlink2` are public API.

## Honorable mentions

Based on [HEInventions/aiopjlink](https://github.com/HEInventions/aiopjlink) and [Kwull/aiopjlink](https://github.com/Kwull/aiopjlink), and maintained as an independent project.
