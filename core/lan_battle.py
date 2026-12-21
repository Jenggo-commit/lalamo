import json
import random
import socket
import string
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

DISCOVERY_PORT = 8766


def get_local_ip() -> str:
    """Return the device's LAN / hotspot IP address."""
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        ip = sock.getsockname()[0]
        sock.close()
        return ip
    except Exception:
        return "127.0.0.1"


def generate_room_code(length: int = 4) -> str:
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


def discover_arenas(timeout: float = 1.5) -> list[dict[str, Any]]:
    """Listen briefly for nearby Battle Arena UDP beacons on the LAN/hotspot."""
    found: dict[str, dict[str, Any]] = {}
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        sock.bind(("", DISCOVERY_PORT))
        sock.settimeout(0.3)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                data, addr = sock.recvfrom(2048)
                payload = json.loads(data.decode("utf-8"))
                if payload.get("app") == "lalamo-arena" and payload.get("url"):
                    key = str(payload.get("code") or payload["url"])
                    found[key] = {
                        "name": str(payload.get("name", "Battle Arena")),
                        "code": str(payload.get("code", "")),
                        "url": str(payload["url"]),
                        "players": int(payload.get("players", 0)),
                        "ip": addr[0],
                    }
            except socket.timeout:
                continue
            except Exception:
                continue
    except Exception:
        pass
    finally:
        sock.close()
    return sorted(found.values(), key=lambda a: a["name"].lower())


BATTLE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lalamo Battle Arena</title>
<style>
  body { font-family: system-ui, sans-serif; background: #0B1120; color: #F8FAFC; margin: 0; padding: 16px; }
  .wrap { max-width: 640px; margin: 0 auto; }
  .card { background: #111827; border: 1px solid #1F2937; border-radius: 16px; padding: 18px; margin-bottom: 14px; }
  h2 { margin: 0 0 6px; color: #06B6D4; }
  h3 { margin: 0 0 10px; font-size: 16px; color: #E2E8F0; }
  input, select, button { width: 100%; box-sizing: border-box; padding: 12px; border-radius: 10px; border: 1px solid #334155; font-size: 15px; margin-top: 8px; }
  input, select { background: #0F172A; color: #F8FAFC; }
  button { background: #06B6D4; color: #0B1120; font-weight: 700; border: none; cursor: pointer; }
  button.opt { background: #1E293B; color: #F8FAFC; text-align: left; }
  button.opt:hover { background: #334155; }
  .row { display: flex; justify-content: space-between; align-items: center; padding: 7px 0; border-bottom: 1px solid #1F2937; gap: 10px; }
  .row:last-child { border-bottom: none; }
  .badge { font-size: 11px; padding: 3px 8px; border-radius: 999px; background: #1E293B; color: #38BDF8; font-weight: 600; }
  .status { font-size: 11px; padding: 2px 7px; border-radius: 999px; background: #0F172A; color: #94A3B8; }
  .status.fighting { color: #FBBF24; }
  .status.done { color: #34D399; }
  .muted { color: #94A3B8; font-size: 13px; }
  .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
  @media (max-width: 520px) { .grid { grid-template-columns: 1fr; } }
</style>
</head>
<body>
<div class="wrap">
  <div class="card" id="app">
    <h2>⚔️ Lalamo Battle Arena</h2>
    <p class="muted">Join a group, see who is in the area, and compete live on hotspot / Wi-Fi.</p>
    <input id="name" placeholder="Your name (e.g. Alex)">
    <select id="groupPick" onchange="syncGroupInput()">
      <option value="">Create or choose a group...</option>
      <option value="Group A">Group A</option>
      <option value="Group B">Group B</option>
      <option value="Group C">Group C</option>
    </select>
    <input id="group" placeholder="Or type a custom group name (e.g. Team Flash)">
    <button onclick="startGame()">Enter Arena & Start</button>
  </div>

  <div class="card">
    <h3>👥 Players in the Arena (<span id="playerCount">0</span>)</h3>
    <div id="players" class="muted">No one has entered the arena yet.</div>
  </div>

  <div class="grid">
    <div class="card">
      <h3>🏆 Group Leaderboard</h3>
      <div id="groups" class="muted">Waiting for groups...</div>
    </div>
    <div class="card">
      <h3>🥇 Player Leaderboard</h3>
      <div id="board" class="muted">Waiting for results...</div>
    </div>
  </div>
</div>
<script>
let quiz = [], idx = 0, score = 0, startTime = 0, player = "", groupName = "";
(function prefillFromUrl() {
  const params = new URLSearchParams(window.location.search);
  const n = params.get("name");
  const g = params.get("group");
  if (n) document.getElementById("name").value = n;
  if (g) document.getElementById("group").value = g;
})();
function syncGroupInput() {
  const val = document.getElementById("groupPick").value;
  if (val) document.getElementById("group").value = val;
}
async function startGame() {
  player = document.getElementById("name").value.trim().slice(0, 24);
  groupName = (document.getElementById("group").value.trim() || "Solo").slice(0, 24);
  if (player.length < 2) { alert("Enter a name with at least 2 characters."); return; }
  await fetch("/join", {
    method: "POST",
    headers: {"Content-Type":"application/json"},
    body: JSON.stringify({ name: player, group: groupName, status: "Fighting" })
  });
  const res = await fetch("/quiz");
  quiz = await res.json();
  idx = 0; score = 0; startTime = Date.now();
  renderQ();
  refreshArena();
}
function renderQ() {
  const app = document.getElementById("app");
  if (idx >= quiz.length) {
    const elapsed = ((Date.now() - startTime) / 1000).toFixed(2);
    fetch("/submit", {
      method: "POST",
      headers: {"Content-Type":"application/json"},
      body: JSON.stringify({ name: player, group: groupName, score, total: quiz.length, time_sec: Number(elapsed) })
    });
    app.innerHTML = `<h2>🏁 Finished!</h2><p><b>${player}</b> <span class="badge">${groupName}</span>: ${score}/${quiz.length} in <b>${elapsed}s</b></p><p class="muted">Result sent to the Arena leaderboards.</p><button onclick="location.reload()">Re-enter Arena</button>`;
    refreshArena();
    return;
  }
  const q = quiz[idx];
  app.innerHTML = `<div class="muted">${groupName} · Question ${idx+1} / ${quiz.length}</div><p style="font-size:17px">${q.question}</p>` +
    q.options.map(o => `<button class="opt" onclick='pick(${JSON.stringify(o)})'>${o}</button>`).join("");
}
function pick(opt) {
  if (opt === quiz[idx].answer) score++;
  idx++;
  renderQ();
}
async function refreshArena() {
  const [pRes, lRes] = await Promise.all([fetch("/players"), fetch("/leaderboard")]);
  const players = await pRes.json();
  const lb = await lRes.json();

  document.getElementById("playerCount").textContent = players.length;
  const pEl = document.getElementById("players");
  if (!players.length) {
    pEl.innerHTML = "No one has entered the arena yet.";
  } else {
    pEl.innerHTML = players.map(p => {
      const cls = p.status === "Finished" ? "done" : (p.status === "Fighting" ? "fighting" : "");
      return `<div class="row"><span><b>${p.name}</b> <span class="badge">${p.group}</span></span><span class="status ${cls}">${p.status}</span></div>`;
    }).join("");
  }

  const gEl = document.getElementById("groups");
  if (!lb.groups || !lb.groups.length) {
    gEl.innerHTML = "Waiting for groups...";
  } else {
    gEl.innerHTML = lb.groups.map((g, i) => `<div class="row"><span>#${i+1} <b>${g.group}</b> <span class="muted">(${g.members})</span></span><span>${g.score}/${g.total}</span></div>`).join("");
  }

  const bEl = document.getElementById("board");
  if (!lb.players || !lb.players.length) {
    bEl.innerHTML = "Waiting for results...";
  } else {
    bEl.innerHTML = lb.players.map((r, i) => `<div class="row"><span>#${i+1} ${r.name} <span class="badge">${r.group}</span></span><span>${r.score}/${r.total} · ${r.time_sec.toFixed(2)}s</span></div>`).join("");
  }
}
setInterval(refreshArena, 2000);
refreshArena();
</script>
</body>
</html>
"""


class BattleServer:
    def __init__(self, quiz: list[dict[str, Any]], port: int = 8765, arena_name: str = "Lalamo Arena") -> None:
        self.quiz = quiz
        self.port = port
        self.arena_name = (arena_name or "Lalamo Arena").strip()[:32]
        self.room_code = generate_room_code()
        self.players: dict[str, dict[str, Any]] = {}
        self.results: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._stop_beacon = threading.Event()
        self._beacon_thread: threading.Thread | None = None
        self.url: str = ""

    def register_player(self, name: str, group: str = "Solo", status: str = "In lobby") -> None:
        clean_name = (name or "Player").strip()[:24] or "Player"
        clean_group = (group or "Solo").strip()[:24] or "Solo"
        with self._lock:
            self.players[clean_name] = {
                "name": clean_name,
                "group": clean_group,
                "status": status,
                "last_seen": time.time(),
            }

    def list_players(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                self.players.values(),
                key=lambda p: (p["group"].lower(), p["name"].lower()),
            )

    def sorted_leaderboard(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                self.results.values(),
                key=lambda r: (-r["score"], r["time_sec"]),
            )

    def group_leaderboard(self) -> list[dict[str, Any]]:
        with self._lock:
            groups: dict[str, dict[str, Any]] = {}
            for r in self.results.values():
                g = r.get("group", "Solo")
                if g not in groups:
                    groups[g] = {"group": g, "score": 0, "total": 0, "members": 0, "time_sec": 0.0}
                groups[g]["score"] += int(r["score"])
                groups[g]["total"] += int(r["total"])
                groups[g]["members"] += 1
                groups[g]["time_sec"] += float(r["time_sec"])
            return sorted(groups.values(), key=lambda g: (-g["score"], g["time_sec"]))

    def submit_result(self, name: str, score: int, total: int, time_sec: float, group: str = "Solo") -> None:
        clean_name = (name or "Player").strip()[:24] or "Player"
        clean_group = (group or "Solo").strip()[:24] or "Solo"
        with self._lock:
            self.results[clean_name] = {
                "name": clean_name,
                "group": clean_group,
                "score": int(score),
                "total": int(total),
                "time_sec": float(time_sec),
            }
            self.players[clean_name] = {
                "name": clean_name,
                "group": clean_group,
                "status": "Finished",
                "last_seen": time.time(),
            }

    def start(self) -> str:
        battle = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def _send_json(self, data: Any, status: int = 200) -> None:
                payload = json.dumps(data).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self) -> None:
                if self.path == "/quiz":
                    self._send_json(battle.quiz)
                elif self.path == "/players":
                    self._send_json(battle.list_players())
                elif self.path == "/leaderboard":
                    self._send_json({
                        "players": battle.sorted_leaderboard(),
                        "groups": battle.group_leaderboard(),
                    })
                else:
                    payload = BATTLE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(payload)

            def do_POST(self) -> None:
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8") if length else "{}"
                data = json.loads(raw)
                if self.path == "/join":
                    battle.register_player(
                        name=str(data.get("name", "Player")),
                        group=str(data.get("group", "Solo")),
                        status=str(data.get("status", "In lobby")),
                    )
                    self._send_json({"ok": True})
                elif self.path == "/submit":
                    battle.submit_result(
                        name=str(data.get("name", "Player")),
                        group=str(data.get("group", "Solo")),
                        score=int(data.get("score", 0)),
                        total=int(data.get("total", len(battle.quiz))),
                        time_sec=float(data.get("time_sec", 0.0)),
                    )
                    self._send_json({"ok": True})
                else:
                    self.send_response(404)
                    self.end_headers()

        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        self.url = f"http://{get_local_ip()}:{self.port}"
        self._stop_beacon.clear()
        self._beacon_thread = threading.Thread(target=self._broadcast_loop, daemon=True)
        self._beacon_thread.start()
        return self.url

    def _broadcast_loop(self) -> None:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            while not self._stop_beacon.is_set():
                with self._lock:
                    player_count = len(self.players)
                msg = json.dumps({
                    "app": "lalamo-arena",
                    "name": self.arena_name,
                    "code": self.room_code,
                    "url": self.url,
                    "players": player_count,
                }).encode("utf-8")
                try:
                    sock.sendto(msg, ("255.255.255.255", DISCOVERY_PORT))
                except Exception:
                    pass
                self._stop_beacon.wait(1.5)
        finally:
            sock.close()

    def stop(self) -> None:
        self._stop_beacon.set()
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
