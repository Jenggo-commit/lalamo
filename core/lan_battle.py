import json
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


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


BATTLE_HTML = """<!doctype html>
<html>
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Lalamo 1v1 Quiz Battle</title>
<style>
  body { font-family: system-ui, sans-serif; background: #0B1120; color: #F8FAFC; margin: 0; padding: 18px; }
  .card { background: #111827; border: 1px solid #1F2937; border-radius: 14px; padding: 18px; max-width: 520px; margin: 0 auto 14px; }
  h2 { margin: 0 0 8px; color: #06B6D4; }
  input, button { width: 100%; box-sizing: border-box; padding: 12px; border-radius: 10px; border: 1px solid #334155; font-size: 16px; margin-top: 8px; }
  input { background: #0F172A; color: #F8FAFC; }
  button { background: #06B6D4; color: #0B1120; font-weight: 700; border: none; cursor: pointer; }
  button.opt { background: #1E293B; color: #F8FAFC; text-align: left; }
  button.opt:hover { background: #334155; }
  .row { display: flex; justify-content: space-between; padding: 6px 0; border-bottom: 1px solid #1F2937; }
  .muted { color: #94A3B8; font-size: 13px; }
</style>
</head>
<body>
<div class="card" id="app">
  <h2>Lalamo 1v1 Battle</h2>
  <p class="muted">Enter your name and answer as fast as you can!</p>
  <input id="name" placeholder="Your name (e.g. Player 2)">
  <button onclick="startGame()">Join & Start</button>
</div>
<div class="card">
  <h3 style="margin-top:0">Live Leaderboard</h3>
  <div id="board" class="muted">Waiting for players...</div>
</div>
<script>
let quiz = [], idx = 0, score = 0, startTime = 0, player = "";
async function startGame() {
  player = document.getElementById("name").value.trim();
  if (player.length < 2) { alert("Enter a username with at least 2 characters."); return; }
  player = player.slice(0, 24);
  const res = await fetch("/quiz");
  quiz = await res.json();
  idx = 0; score = 0; startTime = Date.now();
  renderQ();
}
function renderQ() {
  const app = document.getElementById("app");
  if (idx >= quiz.length) {
    const elapsed = ((Date.now() - startTime) / 1000).toFixed(2);
    fetch("/submit", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({ name: player, score, total: quiz.length, time_sec: Number(elapsed) }) });
    const key = "lalamo-battle-scores";
    const history = JSON.parse(localStorage.getItem(key) || "[]");
    history.push({ name: player, score, total: quiz.length, time_sec: Number(elapsed), at: new Date().toISOString() });
    history.sort((a, b) => (b.score / b.total) - (a.score / a.total) || a.time_sec - b.time_sec);
    localStorage.setItem(key, JSON.stringify(history.slice(0, 20)));
    const best = history[0];
    app.innerHTML = `<h2>Finished!</h2><p><b>${player}</b>: ${score}/${quiz.length} in <b>${elapsed}s</b></p><p class="muted">Your result was sent to the host leaderboard. Best on this device: ${best.score}/${best.total} in ${best.time_sec.toFixed(2)}s.</p><button onclick="location.reload()">Play Again</button>`;
    refreshBoard();
    return;
  }
  const q = quiz[idx];
  app.innerHTML = `<div class="muted">Question ${idx+1} / ${quiz.length}</div><p style="font-size:17px">${q.question}</p>` +
    q.options.map(o => `<button class="opt" onclick='pick(${JSON.stringify(o)})'>${o}</button>`).join("");
}
function pick(opt) {
  if (opt === quiz[idx].answer) score++;
  idx++;
  renderQ();
}
async function refreshBoard() {
  const res = await fetch("/leaderboard");
  const rows = await res.json();
  const el = document.getElementById("board");
  if (!rows.length) { el.innerHTML = "Waiting for players..."; return; }
  el.innerHTML = rows.map((r, i) => `<div class="row"><span>#${i+1} ${r.name}</span><span>${r.score}/${r.total} · ${r.time_sec.toFixed(2)}s</span></div>`).join("");
}
setInterval(refreshBoard, 2000);
refreshBoard();
</script>
</body>
</html>
"""


class BattleServer:
    def __init__(self, quiz: list[dict[str, Any]], port: int = 8765) -> None:
        self.quiz = quiz
        self.port = port
        self.results: dict[str, dict[str, Any]] = {}
        self._lock = threading.Lock()
        self._server: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    def sorted_leaderboard(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted(
                self.results.values(),
                key=lambda r: (-r["score"], r["time_sec"]),
            )

    def submit_result(self, name: str, score: int, total: int, time_sec: float) -> None:
        with self._lock:
            self.results[name] = {
                "name": name,
                "score": int(score),
                "total": int(total),
                "time_sec": float(time_sec),
            }

    def start(self) -> str:
        battle = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                pass

            def do_GET(self) -> None:
                if self.path == "/quiz":
                    payload = json.dumps(battle.quiz).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(payload)
                elif self.path == "/leaderboard":
                    payload = json.dumps(battle.sorted_leaderboard()).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(payload)
                else:
                    payload = BATTLE_HTML.encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "text/html; charset=utf-8")
                    self.end_headers()
                    self.wfile.write(payload)

            def do_POST(self) -> None:
                if self.path == "/submit":
                    length = int(self.headers.get("Content-Length", "0"))
                    raw = self.rfile.read(length).decode("utf-8")
                    data = json.loads(raw)
                    battle.submit_result(
                        name=str(data.get("name", "Player")),
                        score=int(data.get("score", 0)),
                        total=int(data.get("total", len(battle.quiz))),
                        time_sec=float(data.get("time_sec", 0.0)),
                    )
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.end_headers()
                    self.wfile.write(b'{"ok":true}')
                else:
                    self.send_response(404)
                    self.end_headers()

        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return f"http://{get_local_ip()}:{self.port}"

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()
            self._server = None
