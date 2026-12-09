# PayDB Live Application

A simple Payment & SQLite Database web application that generates structured application logs in real time (`YYYY-MM-DD HH:MM:SS | service | level | message`).

## Features
- **SQLite Database (`data/payments.db`)**: Stores `accounts` and `transactions` tables, seeded automatically on first run.
- **Payment Processing**: Submit payments with real balance updates, transaction history, and optional failure simulations (`slow_db`, `db_error`, `gateway_timeout`).
- **Live Log Generation (`logs/application.log`)**: Every database query, payment attempt, and simulated incident writes structured logs and can optionally forward them to `AI-Log-Analyzer` at `http://127.0.0.1:8000/logs`.
- **Log Export**: Download `application.log` directly from the UI to upload into `AI-Log-Analyzer`.

## Run
No external dependencies required (uses Python 3 standard library):

```powershell
cd live-application
python server.py
```

Then open `http://127.0.0.1:8080` in your browser.
