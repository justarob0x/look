#!/usr/bin/env python3
"""look: see the Chrome tab a person is on, from another machine, and point at things in it.

A small stand-in for the browser half of boldsoftware/shoulder for Chrome on Windows: Chrome runs on a
Windows PC, this script runs anywhere that can SSH to it. Look-only: it reads the page, draws a highlight box,
blinks the tab and can speak; it never clicks, types or navigates.

  look look [N]            title, URL, visible text (N chars, default 6000) and numbered things you can act on
  look shot                screenshot of the tab -> prints the JPEG path
  look point WHAT [NOTE]   highlight an element: a number from `look`, "css:SELECTOR", or text it contains
  look flash [NOTE]        blink the tab's title and icon, and the taskbar button if set up, for 25 s (point does this too)
  look say TEXT            speak TEXT through the tab (Chrome's built-in voice, the PC's speakers)
  look clear               remove the highlight and stop the blinking
  look tabs                every tab, marked FRONT (focused) or visible (shown in its window)
  look stop                end the session (closes the connection and the tunnel)

  --profile NAME           which Chrome (default main = the person's everyday Chrome); see config below
  --tab ID                 use this tab instead of the front one (id prefix from `tabs`)

main needs, once: chrome://inspect/#remote-debugging -> "Allow remote debugging for this browser instance".
Chrome then asks "Allow remote debugging?" when a session starts. A session is one background process that
keeps one connection open (so Chrome asks once), and ends after 3 idle hours or on `stop`.

Config: ~/.config/look/config.json (optional), e.g.
  {"ssh_host": "mypc", "profiles": {"debug": 9222}, "taskbar_flash": "..."}
ssh_host is the SSH alias of the Windows PC (or set LOOK_SSH_HOST). A profile is either a port (a Chrome started
with --remote-debugging-port=PORT) or the path of a Chrome user data directory on the PC. taskbar_flash is a
command for the PC that runs windows/look-flash.ps1 in the signed-in desktop session (see README).
"""
import base64, json, os, socket, subprocess, sys, time

STATE = os.path.expanduser("~/.local/state/look")
CONFIG = os.path.expanduser("~/.config/look/config.json")
# "main" is resolved on the PC itself, so no user name is needed here.
PROFILES = {"main": r"$env:LOCALAPPDATA\Google\Chrome\User Data"}
SSH_HOST = os.environ.get("LOOK_SSH_HOST", "")
TASKBAR_FLASH = ""   # remote command that flashes Chrome's taskbar button; {title_b64} = the tab's title
if os.path.exists(CONFIG):
    _c = json.load(open(CONFIG))
    PROFILES.update(_c.get("profiles", {}))
    SSH_HOST = SSH_HOST or _c.get("ssh_host", "")
    TASKBAR_FLASH = _c.get("taskbar_flash", "")
IDLE_SECONDS = 3 * 3600

JS_FRONT = "({v: document.visibilityState, f: document.hasFocus()})"

JS_LOOK = r"""((limit) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 3 && r.height > 3 && s.visibility !== 'hidden' && s.display !== 'none'
      && r.bottom > 0 && r.top < innerHeight && r.right > 0 && r.left < innerWidth; };
  const sel = 'a[href],button,input,select,textarea,summary,[role=button],[role=link],[role=tab],[role=menuitem],[role=checkbox],[role=switch]';
  const els = [...document.querySelectorAll(sel)].filter(vis).slice(0, 200);
  window.__look_els = els;
  const label = e => (e.getAttribute('aria-label') || e.innerText || e.value || e.placeholder || e.title || e.name || '')
      .replace(/\s+/g, ' ').trim().slice(0, 70);
  const items = els.map((e, i) => {
    const kind = e.tagName === 'INPUT' ? 'input:' + (e.type || 'text') : (e.getAttribute('role') || e.tagName.toLowerCase());
    return i + ' ' + kind + ' | ' + label(e);
  }).filter(s => !s.endsWith('| '));
  const text = (document.body ? document.body.innerText : '').replace(/\n{3,}/g, '\n\n');
  return { title: document.title, url: location.href,
    scroll: Math.round(scrollY) + ' of ' + Math.max(0, Math.round(document.documentElement.scrollHeight - innerHeight)),
    textLength: text.length, text: text.slice(0, limit), items };
})"""

JS_POINT = r"""((what, note, ttl) => {
  const vis = e => { const r = e.getBoundingClientRect(), s = getComputedStyle(e);
    return r.width > 3 && r.height > 3 && s.visibility !== 'hidden' && s.display !== 'none'; };
  let el = null;
  if (/^\d+$/.test(what)) { el = (window.__look_els || [])[+what]; if (el && !el.isConnected) el = null;
    if (!el) return { error: 'number ' + what + ' is stale: run look again' }; }
  else if (what.startsWith('css:')) { el = document.querySelector(what.slice(4)); }
  else {
    const q = what.toLowerCase(), hit = e => ((e.getAttribute('aria-label') || '') + ' ' + (e.innerText || '') + ' '
      + (e.value || '') + ' ' + (e.placeholder || '')).toLowerCase().includes(q);
    const all = [...document.querySelectorAll('body *')].filter(e => vis(e) && hit(e));
    const act = 'A,BUTTON,INPUT,SELECT,TEXTAREA,SUMMARY,LABEL';
    const size = e => { const r = e.getBoundingClientRect(); return r.width * r.height; };
    const leaf = all.filter(e => ![...e.children].some(c => all.includes(c)));
    const pick = leaf.map(e => e.closest('a,button,[role=button],[role=tab],[role=menuitem],summary,label') || e);
    pick.sort((a, b) => (act.includes(b.tagName) - act.includes(a.tagName)) || size(a) - size(b));
    el = pick[0] || null;
  }
  if (!el) return { error: 'nothing found for: ' + what };
  el.scrollIntoView({ block: 'center', inline: 'center' });
  document.getElementById('__look_pointer')?.remove();
  const box = document.createElement('div'); box.id = '__look_pointer';
  box.style.cssText = 'position:fixed;z-index:2147483647;pointer-events:none;border:3px solid #ff3b30;border-radius:8px;'
    + 'box-shadow:0 0 0 5px rgba(255,59,48,.28),0 0 24px rgba(255,59,48,.55);box-sizing:border-box;';
  const tag = document.createElement('div');
  tag.textContent = note || 'here';
  tag.style.cssText = 'position:absolute;left:-3px;background:#ff3b30;color:#fff;font:600 14px/1.3 system-ui,sans-serif;'
    + 'padding:5px 10px;border-radius:6px;white-space:nowrap;max-width:60vw;overflow:hidden;text-overflow:ellipsis;';
  box.appendChild(tag); document.documentElement.appendChild(box);
  const place = () => { if (!box.isConnected) return; const r = el.getBoundingClientRect();
    box.style.left = (r.left - 6) + 'px'; box.style.top = (r.top - 6) + 'px';
    box.style.width = (r.width + 12) + 'px'; box.style.height = (r.height + 12) + 'px';
    if (r.top > 48) { tag.style.top = ''; tag.style.bottom = 'calc(100% + 6px)'; }
    else { tag.style.bottom = ''; tag.style.top = 'calc(100% + 6px)'; }
    requestAnimationFrame(place); };
  place();
  try { box.animate([{ opacity: 1 }, { opacity: .35 }, { opacity: 1 }], { duration: 1100, iterations: 6 }); } catch (e) {}
  setTimeout(() => box.remove(), ttl * 1000);
  const r = el.getBoundingClientRect();
  return { pointed: el.tagName.toLowerCase() + ' | ' + ((el.getAttribute('aria-label') || el.innerText || el.value || '')
    .replace(/\s+/g, ' ').trim().slice(0, 80)), at: [Math.round(r.left), Math.round(r.top), Math.round(r.width), Math.round(r.height)],
    seconds: ttl };
})"""


JS_FLASH = r"""((note, ttl) => {
  if (window.__look_flash) window.__look_flash();
  const title = document.title, head = document.head || document.documentElement;
  const orig = [...document.querySelectorAll('link[rel~="icon"]')];
  const dot = c => 'data:image/svg+xml,' + encodeURIComponent('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><circle cx="16" cy="16" r="15" fill="' + c + '"/></svg>');
  const mine = document.createElement('link'); mine.rel = 'icon'; mine.id = '__look_icon'; mine.href = dot('#ff3b30');
  orig.forEach(l => l.remove()); head.appendChild(mine);
  let on = false;
  const tick = () => { on = !on; document.title = on ? '\u{1F534} ' + (note || 'LOOK HERE') : '⚪ ' + title;
    mine.href = dot(on ? '#ff3b30' : '#ffffff'); };
  tick(); const iv = setInterval(tick, 600);
  const stop = () => { clearInterval(iv); clearTimeout(to); document.title = title; mine.remove();
    if (orig.length) orig.forEach(l => head.appendChild(l));
    else { const l = document.createElement('link'); l.rel = 'icon'; l.href = location.origin + '/favicon.ico'; head.appendChild(l); }
    window.__look_flash = null; };
  const to = setTimeout(stop, ttl * 1000); window.__look_flash = stop;
  return 'flashing the tab for ' + ttl + ' s';
})"""


# ---------------------------------------------------------------- server (one per profile)

class Session:
    def __init__(self, profile):
        import websocket
        self.profile = profile
        fixed = PROFILES[profile]
        if isinstance(fixed, int):          # a Chrome started with --remote-debugging-port: no port file
            port, path = fixed, None
        else:
            out = subprocess.run(["ssh", "-n", SSH_HOST, 'Get-Content "%s\\DevToolsActivePort"' % fixed],
                                 capture_output=True, text=True, timeout=40)
            lines = [l.strip() for l in out.stdout.splitlines() if l.strip()]
            if len(lines) < 2 or not lines[0].isdigit():
                raise RuntimeError("remote debugging is off in the %s Chrome (no DevToolsActivePort). In that Chrome open "
                                   "chrome://inspect/#remote-debugging and tick 'Allow remote debugging for this browser "
                                   "instance', then try again." % profile)
            port, path = int(lines[0]), lines[1]
        s = socket.socket(); s.bind(("127.0.0.1", 0)); local = s.getsockname()[1]; s.close()
        self.tunnel = subprocess.Popen(["ssh", "-n", "-N", "-o", "ExitOnForwardFailure=yes", "-L",
                                        "127.0.0.1:%d:127.0.0.1:%d" % (local, port), SSH_HOST],
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            c = socket.socket()
            if c.connect_ex(("127.0.0.1", local)) == 0:
                c.close(); break
            c.close(); time.sleep(0.25)
        else:
            raise RuntimeError("could not open the SSH tunnel to %s" % SSH_HOST + "")
        if path is None:
            import urllib.request
            v = json.load(urllib.request.urlopen("http://127.0.0.1:%d/json/version" % local, timeout=15))
            path = "/devtools/browser/" + v["webSocketDebuggerUrl"].rsplit("/", 1)[1]
        # Chrome holds the handshake until the person clicks Allow.
        self.ws = websocket.create_connection("ws://127.0.0.1:%d%s" % (local, path), timeout=180, suppress_origin=True)
        self.ws.settimeout(40)
        self.n = 0
        self.sessions = {}

    def call(self, method, params=None, sid=None):
        self.n += 1
        msg = {"id": self.n, "method": method, "params": params or {}}
        if sid:
            msg["sessionId"] = sid
        self.ws.send(json.dumps(msg))
        while True:
            r = json.loads(self.ws.recv())
            if r.get("id") == self.n:
                if "error" in r:
                    raise RuntimeError("%s: %s" % (method, r["error"].get("message")))
                return r.get("result", {})

    def sid(self, target):
        if target not in self.sessions:
            self.sessions[target] = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        return self.sessions[target]

    def ev(self, target, expr, gesture=False):
        params = {"expression": expr, "returnByValue": True, "userGesture": gesture}
        try:
            r = self.call("Runtime.evaluate", params, self.sid(target))
        except RuntimeError:
            self.sessions.pop(target, None)
            r = self.call("Runtime.evaluate", params, self.sid(target))
        if "exceptionDetails" in r:
            raise RuntimeError("page script failed: %s" % (r["exceptionDetails"].get("exception", {}).get("description")
                                                           or r["exceptionDetails"].get("text")))
        return r.get("result", {}).get("value")

    def visible(self):
        """Visible tab of each window, the focused one first."""
        out = []
        for t in self.call("Target.getTargets")["targetInfos"]:
            if t["type"] != "page" or t["url"].startswith(("devtools://", "chrome-extension://")):
                continue
            try:
                st = self.ev(t["targetId"], JS_FRONT)
            except Exception:
                continue
            if st and st.get("v") == "visible":
                out.append({"id": t["targetId"], "title": t["title"], "url": t["url"], "focused": bool(st.get("f"))})
        out.sort(key=lambda x: not x["focused"])
        return out

    def target(self, want):
        if want:
            for t in self.call("Target.getTargets")["targetInfos"]:
                if t["type"] == "page" and t["targetId"].lower().startswith(want.lower()):
                    return t["targetId"], ""
            raise RuntimeError("no tab with id starting %s" % want)
        v = self.visible()
        if not v:
            raise RuntimeError("no visible tab (is the Chrome window minimised?)")
        note = ""
        if len(v) > 1 and not v[0]["focused"]:
            note = "note: %d windows are visible and none has focus; using '%s'. Others: %s" % (
                len(v), v[0]["title"][:50], "; ".join("%s %s" % (x["id"][:6], x["title"][:40]) for x in v[1:]))
        return v[0]["id"], note

    def handle(self, req):
        cmd, args, tab = req["cmd"], req.get("args", []), req.get("tab")
        if cmd == "tabs":
            rows = []
            for x in self.call("Target.getTargets")["targetInfos"]:
                if x["type"] != "page" or x["url"].startswith(("devtools://", "chrome-extension://")):
                    continue
                try:
                    st = self.ev(x["targetId"], JS_FRONT) or {}
                except Exception:
                    st = {}
                mark = "FRONT  " if st.get("f") else "visible" if st.get("v") == "visible" else "       "
                rows.append("%s %s | %s | %s" % (x["targetId"][:6], mark, x["title"][:60], x["url"][:110]))
            return "\n".join(sorted(rows, key=lambda r: r[7:14] == "       ")) or "no tabs"
        t, note = self.target(tab)
        if cmd == "look":
            limit = int(args[0]) if args else 6000
            d = self.ev(t, "%s(%d)" % (JS_LOOK, limit))
            more = "" if d["textLength"] <= limit else "\n[text cut: %d of %d chars shown]" % (limit, d["textLength"])
            return "\n".join(filter(None, [note, "TITLE: " + d["title"], "URL: " + d["url"], "SCROLL: " + d["scroll"],
                                           "", "--- visible things you can act on (number | kind | label)", *d["items"],
                                           "", "--- page text", d["text"] + more]))
        if cmd == "shot":
            r = self.call("Page.captureScreenshot", {"format": "jpeg", "quality": 70}, self.sid(t))
            p = os.path.join(STATE, "shot-%s.jpg" % self.profile)
            with open(p, "wb") as f:
                f.write(base64.b64decode(r["data"]))
            return "\n".join(filter(None, [note, p]))
        if cmd == "point":
            if not args:
                raise RuntimeError("point needs a number, css:SELECTOR or some text")
            r = self.ev(t, "%s(%s,%s,%d)" % (JS_POINT, json.dumps(args[0]), json.dumps(" ".join(args[1:])), 25))
            if isinstance(r, dict) and "pointed" in r:
                r["tab"] = self.flash(t, " ".join(args[1:]))
            return "\n".join(filter(None, [note, json.dumps(r, ensure_ascii=False)]))
        if cmd == "flash":
            return self.flash(t, " ".join(args))
        if cmd == "say":
            # Chrome's built-in voice, played by the tab itself on the PC's speakers.
            r = self.ev(t, "(t=>{if(!window.speechSynthesis)return 'no speech in this page';speechSynthesis.cancel();"
                           "const u=new SpeechSynthesisUtterance(t);u.lang='en-US';speechSynthesis.speak(u);"
                           "return 'speaking: '+speechSynthesis.getVoices().length+' voices'})(%s)" % json.dumps(" ".join(args)),
                        gesture=True)
            return str(r)
        if cmd == "clear":
            self.ev(t, "document.getElementById('__look_pointer')?.remove(); window.__look_flash && window.__look_flash()")
            return "cleared"
        raise RuntimeError("unknown command %s" % cmd)

    def flash(self, t, note, ttl=25):
        """Blink the tab's title and icon, and the window's taskbar button if a command is configured."""
        if TASKBAR_FLASH:
            title = self.ev(t, "window.__look_flash ? '' : document.title") or ""
            b64 = base64.b64encode(title[:60].encode()).decode()
            subprocess.Popen(["ssh", "-n", SSH_HOST, TASKBAR_FLASH.replace("{title_b64}", b64)],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return self.ev(t, "%s(%s,%d)" % (JS_FLASH, json.dumps(note), ttl)) + (" + taskbar" if TASKBAR_FLASH else "")

    def close(self):
        try:
            self.ws.close()
        except Exception:
            pass
        self.tunnel.terminate()


def serve(profile):
    os.makedirs(STATE, exist_ok=True)
    sock, err = os.path.join(STATE, profile + ".sock"), os.path.join(STATE, profile + ".err")
    for p in (sock, err):
        if os.path.exists(p):
            os.unlink(p)
    try:
        sess = Session(profile)
    except Exception as e:
        open(err, "w").write(str(e))
        return
    srv = socket.socket(socket.AF_UNIX)
    srv.bind(sock); os.chmod(sock, 0o600); srv.listen(4); srv.settimeout(IDLE_SECONDS)
    try:
        while True:
            try:
                c, _ = srv.accept()
            except socket.timeout:
                break
            c.settimeout(60)
            req = json.loads(c.makefile().readline())
            if req["cmd"] == "stop":
                c.sendall(b"stopped"); c.close(); break
            try:
                out = sess.handle(req)
            except Exception as e:
                out = "ERROR: %s" % e
                if "closed" in str(e).lower() or "Broken pipe" in str(e):
                    c.sendall((out + "\nsession ended; run the command again to start a new one").encode()); c.close(); break
            c.sendall(out.encode()); c.close()
    finally:
        sess.close()
        if os.path.exists(sock):
            os.unlink(sock)


# ---------------------------------------------------------------- client

def ask(sock, req):
    c = socket.socket(socket.AF_UNIX); c.connect(sock)
    c.sendall((json.dumps(req) + "\n").encode())
    buf = b""
    while True:
        b = c.recv(65536)
        if not b:
            return buf.decode()
        buf += b


def main():
    a = sys.argv[1:]
    profile, tab = "main", None
    while a and a[0].startswith("--"):
        if a[0] == "--profile":
            profile = a[1]; a = a[2:]
        elif a[0] == "--tab":
            tab = a[1]; a = a[2:]
        else:
            raise SystemExit(__doc__)
    if not a or profile not in PROFILES:
        raise SystemExit(__doc__)
    if not SSH_HOST:
        raise SystemExit("set the Windows PC's SSH alias: LOOK_SSH_HOST or ssh_host in %s" % CONFIG)
    if a[0] == "_serve":
        return serve(profile)
    os.makedirs(STATE, exist_ok=True)
    sock, err = os.path.join(STATE, profile + ".sock"), os.path.join(STATE, profile + ".err")
    req = {"cmd": a[0], "args": a[1:], "tab": tab}
    try:
        print(ask(sock, req)); return
    except (FileNotFoundError, ConnectionRefusedError):
        if a[0] == "stop":
            print("no session"); return
    if os.path.exists(sock):
        os.unlink(sock)
    if os.path.exists(err):
        os.unlink(err)
    subprocess.Popen([sys.executable, os.path.abspath(__file__), "--profile", profile, "_serve"], start_new_session=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                     stderr=open(os.path.join(STATE, profile + ".log"), "a"))
    print("starting a session with the %s Chrome; if Chrome asks 'Allow remote debugging?', click Allow..." % profile,
          file=sys.stderr)
    for _ in range(400):
        if os.path.exists(err):
            raise SystemExit(open(err).read())
        if os.path.exists(sock):
            try:
                print(ask(sock, req)); return
            except ConnectionRefusedError:
                pass
        time.sleep(0.5)
    raise SystemExit("no session after 200 s (was Allow clicked?). Log: %s" % os.path.join(STATE, profile + ".log"))


if __name__ == "__main__":
    main()
