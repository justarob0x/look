# look

See the Chrome tab a person is on from another machine, and point at things in it.

A small stand-in for the browser half of [boldsoftware/shoulder](https://github.com/boldsoftware/shoulder), which does not build on Windows. Chrome runs on a Windows PC; the agent runs on a Linux box and reaches Chrome's DevTools port through an SSH tunnel.

Look-only by design: it reads the page and draws a highlight. It has no commands to click, type or navigate.

## Commands

```
look look [N]            title, URL, visible text (N chars, default 6000) and numbered things you can act on
look shot                screenshot of the tab, prints the JPEG path
look point WHAT [NOTE]   highlight an element (number from `look`, "css:SELECTOR", or text); also blinks the tab
look flash [NOTE]        blink the tab's title and icon for 25 s, and the taskbar button if set up
look say TEXT            speak TEXT through the tab (Chrome's built-in voice)
look clear               remove the highlight and stop the blinking
look tabs                every tab, marked FRONT (focused) or visible
look stop                end the session

--profile NAME               which Chrome (default main)
--tab ID                     use this tab instead of the front one
```

## How it connects

- A Chrome started with `--remote-debugging-port=PORT` needs no setup: add it as a profile in the config.
- An everyday Chrome (profile `main`, Chrome 144 or later): open `chrome://inspect/#remote-debugging` once and tick "Allow remote debugging for this browser instance". Chrome then asks "Allow remote debugging?" when a session starts.
- One background process per profile keeps the connection and its own SSH tunnel open, so Chrome asks once. It ends on `stop` or after 3 idle hours.

## Setup

Python 3 with `websocket-client` (`pip install websocket-client`), and an SSH alias for the Windows PC running Chrome, with PowerShell as its SSH shell.

Optional config in `~/.config/look/config.json`:

```json
{"ssh_host": "mypc", "profiles": {"debug": 9222}}
```

- `ssh_host`: the SSH alias (or set `LOOK_SSH_HOST`).
- `profiles`: extra Chromes. A number is the port of a Chrome started with `--remote-debugging-port`; a string is the path of a Chrome user data directory on the PC. `main` is built in and points at the default Chrome profile folder.

## Taskbar flash (optional)

`windows/look-flash.ps1` flashes the taskbar button of the Chrome window that shows the tab. It has to run in the signed-in desktop session, because a program started over SSH cannot reach the desktop's windows. Copy it to the PC and set `taskbar_flash` in the config to a command that starts it there (for example through a scheduled task that runs as the signed-in user). `{title_b64}` is replaced by the tab's title, base64-encoded:

```
powershell -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File C:\Tools\look-flash.ps1 -TitleB64 {title_b64}
```

## Caution

While a session is allowed, the DevTools connection can reach every tab of that Chrome profile. The limits (front tab only, no input) are in this script, not in Chrome. Page text and screenshots go to whoever runs the command.

## Licence

MIT. See `LICENSE`.
