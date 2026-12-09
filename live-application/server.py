import json
import mimetypes
import os
import sqlite3
import threading
import time
import urllib.error
import urllib.request
import uuid
from datetime import datetime
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = BASE_DIR / "data"
LOGS_DIR = BASE_DIR / "logs"
DB_PATH = DATA_DIR / "payments.db"
LOG_FILE = LOGS_DIR / "application.log"

ANALYZER_URL = os.environ.get("AI_LOG_ANALYZER_URL", "http://127.0.0.1:8000/logs")
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8080"))

_log_lock = threading.Lock()
_settings_lock = threading.Lock()
_app_settings = {
    "forward_to_analyzer": True,
    "analyzer_url": ANALYZER_URL,
    "last_forward_status": "idle",
}


def ensure_directories():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LOGS_DIR.mkdir(parents=True, exist_ok=True)
    if not LOG_FILE.exists():
        LOG_FILE.touch()


def get_db_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _forward_log_async(payload):
    with _settings_lock:
        enabled = _app_settings["forward_to_analyzer"]
        url = _app_settings["analyzer_url"]

    if not enabled:
        return

    def _worker():
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url,
            data=body,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, timeout=2) as resp:
                status = f"connected (HTTP {resp.status})"
        except (urllib.error.URLError, TimeoutError, OSError):
            status = "offline (saved locally)"

        with _settings_lock:
            _app_settings["last_forward_status"] = status

    threading.Thread(target=_worker, daemon=True).start()


def emit_log(service: str, level: str, message: str):
    """Write a structured log line and optionally forward it to AI-Log-Analyzer."""
    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    clean_service = service.strip() or "api"
    clean_level = level.strip().upper()
    if clean_level not in {"INFO", "WARNING", "ERROR"}:
        clean_level = "INFO"
    clean_message = " ".join(message.splitlines()).strip()

    log_line = f"{timestamp} | {clean_service} | {clean_level} | {clean_message}\n"

    with _log_lock:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(log_line)

    _forward_log_async(
        {
            "timestamp": timestamp,
            "service": clean_service,
            "level": clean_level,
            "message": clean_message,
        }
    )


def init_db():
    ensure_directories()
    with get_db_connection() as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                balance REAL NOT NULL DEFAULT 0.0,
                created_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS transactions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                reference TEXT NOT NULL UNIQUE,
                account_id INTEGER NOT NULL,
                merchant TEXT NOT NULL,
                amount REAL NOT NULL,
                method TEXT NOT NULL,
                status TEXT NOT NULL,
                failure_reason TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (account_id) REFERENCES accounts(id) ON DELETE CASCADE
            )
            """
        )

        existing_count = conn.execute("SELECT COUNT(*) FROM accounts").fetchone()[0]
        if existing_count == 0:
            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            seed_accounts = [
                ("Aarav Sharma", "aarav@example.com", 2500.00, now),
                ("Priya Nair", "priya@example.com", 4200.50, now),
                ("Rohan Verma", "rohan@example.com", 850.00, now),
            ]
            conn.executemany(
                "INSERT INTO accounts (name, email, balance, created_at) VALUES (?, ?, ?, ?)",
                seed_accounts,
            )
            conn.commit()
            emit_log("database", "INFO", "Initialized SQLite database and seeded 3 accounts")
        else:
            emit_log("database", "INFO", "Connected to existing SQLite database")


def read_recent_logs(limit: int = 100, service: str = "", level: str = ""):
    if not LOG_FILE.exists():
        return []
    with _log_lock:
        lines = LOG_FILE.read_text(encoding="utf-8", errors="replace").splitlines()

    parsed = []
    for idx, line in enumerate(lines, start=1):
        parts = [p.strip() for p in line.split("|", 3)]
        if len(parts) != 4:
            continue
        ts, svc, lvl, msg = parts
        if service and svc.lower() != service.lower():
            continue
        if level and lvl.upper() != level.upper():
            continue
        parsed.append(
            {
                "id": idx,
                "timestamp": ts,
                "service": svc,
                "level": lvl,
                "message": msg,
            }
        )

    return list(reversed(parsed[-limit:]))


def process_payment(data: dict):
    account_id = data.get("account_id")
    merchant = str(data.get("merchant") or "").strip()
    method = str(data.get("method") or "Card").strip()
    simulation = str(data.get("simulation") or "normal").strip().lower()

    try:
        amount = round(float(data.get("amount", 0)), 2)
    except (TypeError, ValueError):
        emit_log("api", "WARNING", "Invalid payment amount format received")
        return HTTPStatus.BAD_REQUEST, {"error": "Amount must be a valid number"}

    if not account_id or not merchant or amount <= 0:
        emit_log("api", "WARNING", "Payment request missing required fields or non-positive amount")
        return HTTPStatus.BAD_REQUEST, {
            "error": "Account, merchant, and a positive amount are required"
        }

    reference = f"TXN-{uuid.uuid4().hex[:8].upper()}"
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    emit_log("api", "INFO", f"POST /api/payments received ({reference}, amount={amount:.2f})")

    with get_db_connection() as conn:
        account = conn.execute(
            "SELECT id, name, email, balance FROM accounts WHERE id = ?",
            (account_id,),
        ).fetchone()

        if not account:
            emit_log("database", "ERROR", f"Account ID {account_id} not found for {reference}")
            return HTTPStatus.NOT_FOUND, {"error": "Selected account not found"}

        emit_log(
            "database",
            "INFO",
            f"Fetched account {account['name']} (balance={account['balance']:.2f})",
        )

        # Simulated failure modes for testing log generation and incident chains
        if simulation == "slow_db":
            time.sleep(0.25)
            emit_log(
                "database",
                "WARNING",
                f"Slow database query detected (250ms) during {reference}",
            )
        elif simulation == "db_error":
            emit_log("database", "ERROR", "Database connection failed: pool exhausted")
            emit_log("payment", "ERROR", f"Payment {reference} aborted due to database error")
            emit_log("api", "ERROR", f"HTTP 500 - Request failed for {reference}")
            conn.execute(
                """
                INSERT INTO transactions
                    (reference, account_id, merchant, amount, method, status, failure_reason, created_at)
                VALUES (?, ?, ?, ?, ?, 'FAILED', ?, ?)
                """,
                (reference, account_id, merchant, amount, method, "Database connection failed", now),
            )
            conn.commit()
            return HTTPStatus.INTERNAL_SERVER_ERROR, {
                "error": "Simulated database connection failure",
                "reference": reference,
                "status": "FAILED",
            }
        elif simulation == "gateway_timeout":
            emit_log("payment", "WARNING", f"Payment gateway latency spike for {reference}")
            emit_log("payment", "ERROR", f"Payment service timeout for {reference}")
            emit_log("order", "ERROR", f"Order creation failed for {merchant} ({reference})")
            emit_log("api", "ERROR", f"HTTP 504 - Payment gateway timeout for {reference}")
            conn.execute(
                """
                INSERT INTO transactions
                    (reference, account_id, merchant, amount, method, status, failure_reason, created_at)
                VALUES (?, ?, ?, ?, ?, 'FAILED', ?, ?)
                """,
                (reference, account_id, merchant, amount, method, "Payment service timeout", now),
            )
            conn.commit()
            return HTTPStatus.GATEWAY_TIMEOUT, {
                "error": "Simulated payment gateway timeout",
                "reference": reference,
                "status": "FAILED",
            }

        if account["balance"] < amount:
            emit_log(
                "payment",
                "WARNING",
                f"Insufficient balance for {account['name']} on {reference} (needed={amount:.2f}, available={account['balance']:.2f})",
            )
            conn.execute(
                """
                INSERT INTO transactions
                    (reference, account_id, merchant, amount, method, status, failure_reason, created_at)
                VALUES (?, ?, ?, ?, ?, 'FAILED', ?, ?)
                """,
                (reference, account_id, merchant, amount, method, "Insufficient balance", now),
            )
            conn.commit()
            return HTTPStatus.BAD_REQUEST, {
                "error": "Insufficient account balance",
                "reference": reference,
                "status": "FAILED",
            }

        new_balance = round(account["balance"] - amount, 2)
        conn.execute(
            "UPDATE accounts SET balance = ? WHERE id = ?",
            (new_balance, account_id),
        )
        conn.execute(
            """
            INSERT INTO transactions
                (reference, account_id, merchant, amount, method, status, failure_reason, created_at)
            VALUES (?, ?, ?, ?, ?, 'SUCCESS', NULL, ?)
            """,
            (reference, account_id, merchant, amount, method, now),
        )
        conn.commit()

    emit_log(
        "database",
        "INFO",
        f"Updated balance for {account['name']} to {new_balance:.2f} and inserted {reference}",
    )
    emit_log(
        "payment",
        "INFO",
        f"Payment successful via {method} to {merchant} (${amount:.2f}, {reference})",
    )
    emit_log("order", "INFO", f"Order confirmed for {reference}")

    return HTTPStatus.CREATED, {
        "message": "Payment processed successfully",
        "reference": reference,
        "status": "SUCCESS",
        "new_balance": new_balance,
    }


class AppHandler(BaseHTTPRequestHandler):
    server_version = "PayDBLiveApp/1.0"

    def log_message(self, format, *args):
        # Suppress default noisy stderr logging; structured logs go to application.log
        return

    def _send_json(self, status_code: int, payload):
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status_code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _read_json_body(self):
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        raw = self.rfile.read(length)
        return json.loads(raw.decode("utf-8"))

    def _serve_static(self, rel_path: str):
        target = (STATIC_DIR / rel_path).resolve()
        if not str(target).startswith(str(STATIC_DIR.resolve())) or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "File not found")
            return
        mime, _ = mimetypes.guess_type(str(target))
        content = target.read_bytes()
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        query = parse_qs(parsed.query)

        if path == "/" or path == "/index.html":
            self._serve_static("index.html")
            return
        if path in {"/styles.css", "/app.js"}:
            self._serve_static(path.lstrip("/"))
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"status": "ok", "db": str(DB_PATH.name)})
            return

        if path == "/api/dashboard":
            with get_db_connection() as conn:
                accounts = [
                    dict(row)
                    for row in conn.execute(
                        "SELECT id, name, email, balance, created_at FROM accounts ORDER BY id ASC"
                    ).fetchall()
                ]
                transactions = [
                    dict(row)
                    for row in conn.execute(
                        """
                        SELECT t.id, t.reference, t.account_id, a.name AS account_name,
                               t.merchant, t.amount, t.method, t.status, t.failure_reason, t.created_at
                        FROM transactions t
                        JOIN accounts a ON a.id = t.account_id
                        ORDER BY t.id DESC
                        LIMIT 50
                        """
                    ).fetchall()
                ]
            emit_log("database", "INFO", "Queried accounts and recent transactions for dashboard")
            with _settings_lock:
                settings = dict(_app_settings)
            self._send_json(
                HTTPStatus.OK,
                {
                    "accounts": accounts,
                    "transactions": transactions,
                    "settings": settings,
                },
            )
            return

        if path == "/api/logs":
            service = query.get("service", [""])[0]
            level = query.get("level", [""])[0]
            try:
                limit = min(int(query.get("limit", ["100"])[0]), 500)
            except ValueError:
                limit = 100
            logs = read_recent_logs(limit=limit, service=service, level=level)
            with _settings_lock:
                settings = dict(_app_settings)
            self._send_json(HTTPStatus.OK, {"logs": logs, "settings": settings})
            return

        if path == "/api/logs/download":
            content = LOG_FILE.read_bytes() if LOG_FILE.exists() else b""
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="application.log"')
            self.send_header("Content-Length", str(len(content)))
            self.end_headers()
            self.wfile.write(content)
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            body = self._read_json_body()
        except json.JSONDecodeError:
            emit_log("api", "WARNING", f"Malformed JSON payload sent to {path}")
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON body"})
            return

        if path == "/api/accounts":
            name = str(body.get("name") or "").strip()
            email = str(body.get("email") or "").strip().lower()
            try:
                balance = round(float(body.get("balance", 0)), 2)
            except (TypeError, ValueError):
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid balance value"})
                return

            if not name or not email or balance < 0:
                emit_log("api", "WARNING", "Invalid account creation request")
                self._send_json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "Name, valid email, and non-negative balance are required"},
                )
                return

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            try:
                with get_db_connection() as conn:
                    cur = conn.execute(
                        "INSERT INTO accounts (name, email, balance, created_at) VALUES (?, ?, ?, ?)",
                        (name, email, balance, now),
                    )
                    conn.commit()
                    account_id = cur.lastrowid
                emit_log("user", "INFO", f"Created account for {name} ({email})")
                emit_log("database", "INFO", f"Inserted account ID {account_id} with balance {balance:.2f}")
                self._send_json(
                    HTTPStatus.CREATED,
                    {"id": account_id, "name": name, "email": email, "balance": balance},
                )
            except sqlite3.IntegrityError:
                emit_log("database", "WARNING", f"Duplicate email rejected: {email}")
                self._send_json(HTTPStatus.CONFLICT, {"error": "An account with this email already exists"})
            return

        if path == "/api/payments":
            status, result = process_payment(body)
            self._send_json(status, result)
            return

        if path == "/api/simulate-burst":
            emit_log("user", "INFO", "User logged in")
            emit_log("database", "INFO", "Database query executed: SELECT * FROM accounts")
            emit_log("payment", "INFO", "Payment authorization verified")
            emit_log("database", "ERROR", "Database connection failed")
            emit_log("payment", "ERROR", "Payment service timeout")
            emit_log("order", "ERROR", "Order creation failed")
            emit_log("api", "ERROR", "HTTP 500 - Request failed")
            emit_log("database", "INFO", "Database connection pool recovered")
            self._send_json(HTTPStatus.OK, {"message": "Generated sample failure & recovery log burst"})
            return

        if path == "/api/settings":
            with _settings_lock:
                if "forward_to_analyzer" in body:
                    _app_settings["forward_to_analyzer"] = bool(body["forward_to_analyzer"])
                settings = dict(_app_settings)
            emit_log(
                "api",
                "INFO",
                f"Log forwarding to AI-Log-Analyzer set to {settings['forward_to_analyzer']}",
            )
            self._send_json(HTTPStatus.OK, settings)
            return

        if path == "/api/logs/clear":
            with _log_lock:
                LOG_FILE.write_text("", encoding="utf-8")
            emit_log("api", "INFO", "Application log file cleared by user")
            self._send_json(HTTPStatus.OK, {"message": "Logs cleared"})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Endpoint not found"})


def run_server():
    init_db()
    emit_log("api", "INFO", f"PayDB Live Application started on http://{HOST}:{PORT}")
    server = ThreadingHTTPServer((HOST, PORT), AppHandler)
    print(f"PayDB Live Application running at http://{HOST}:{PORT}")
    print(f"SQLite Database: {DB_PATH}")
    print(f"Log File:        {LOG_FILE}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down server...")
        emit_log("api", "INFO", "PayDB Live Application shutting down")
        server.server_close()


if __name__ == "__main__":
    run_server()
