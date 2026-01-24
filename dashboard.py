#!/usr/bin/env python3
"""
Dashboard Web pour Solscan Analyzer - Version 4.0
Interface moderne complète avec toutes les fonctionnalités
"""

from http.server import HTTPServer, SimpleHTTPRequestHandler
import json
import urllib.parse
import threading
import subprocess
import time
from datetime import datetime
from database import Database
from manipulation_detector import ManipulationDetector
from helius_api import HeliusAPI

DB_PATH = "solscan_data.db"
HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

# Status global pour l'analyse
analysis_status = {
    "running": False,
    "token": "",
    "progress": "",
    "logs": [],
    "error": "",
    "completed": False
}

# Status du monitoring temps réel
realtime_status = {
    "running": False,
    "mode": "",  # "websocket" ou "polling"
    "wallets_watched": 0,
    "last_activity": None,
    "trades_detected": 0
}


class DashboardHandler(SimpleHTTPRequestHandler):
    """Handler pour le dashboard web."""

    def log_message(self, format, *args):
        pass  # Silence les logs HTTP

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        routes = {
            '/': self.send_dashboard,
            '/index.html': self.send_dashboard,
            '/api/stats': lambda: self.send_json(self.get_stats()),
            '/api/traders': lambda: self.send_json(self.get_traders(int(query.get('limit', [100])[0]))),
            '/api/tokens': lambda: self.send_json(self.get_tokens()),
            '/api/recurring': lambda: self.send_json(self.get_recurring()),
            '/api/early-buyers': lambda: self.send_json(self.get_early_buyers(query.get('token', [None])[0])),
            '/api/watchlist': lambda: self.send_json(self.get_watchlist()),
            '/api/analyze/status': lambda: self.send_json(analysis_status),
            '/api/realtime/status': lambda: self.send_json(self.get_realtime_status()),
            '/api/alerts': lambda: self.send_json(self.get_alerts()),
        }

        if path in routes:
            routes[path]() if callable(routes[path]) else routes[path]
        elif path.startswith('/api/trader/'):
            self.send_json(self.get_trader_detail(path.replace('/api/trader/', '')))
        elif path.startswith('/api/token/'):
            self.send_json(self.get_token_detail(path.replace('/api/token/', '')))
        elif path.startswith('/api/manipulation/'):
            self.send_json(self.get_manipulation_score(path.replace('/api/manipulation/', '')))
        elif path.startswith('/api/export/'):
            self.send_csv(path.replace('/api/export/', ''))
        else:
            self.send_error(404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path

        content_length = int(self.headers.get('Content-Length', 0))
        body = self.rfile.read(content_length).decode('utf-8') if content_length > 0 else '{}'

        try:
            data = json.loads(body) if body else {}
        except:
            data = {}

        if path == '/api/watchlist/add':
            db = Database(DB_PATH)
            success = db.add_to_watchlist(data.get('address', ''), data.get('label', ''))
            self.send_json({'success': success})
        elif path == '/api/watchlist/remove':
            db = Database(DB_PATH)
            success = db.remove_from_watchlist(data.get('address', ''))
            self.send_json({'success': success})
        elif path == '/api/analyze':
            token_address = data.get('token', '')
            if token_address and not analysis_status["running"]:
                thread = threading.Thread(target=self.run_analysis, args=(token_address,))
                thread.daemon = True
                thread.start()
                self.send_json({'success': True, 'message': 'Analyse démarrée'})
            elif analysis_status["running"]:
                self.send_json({'success': False, 'message': 'Une analyse est déjà en cours'})
            else:
                self.send_json({'success': False, 'message': 'Adresse token requise'})
        elif path == '/api/realtime/start':
            mode = data.get('mode', 'polling')
            self.start_realtime_monitor(mode)
            self.send_json({'success': True})
        elif path == '/api/realtime/stop':
            self.stop_realtime_monitor()
            self.send_json({'success': True})
        else:
            self.send_error(404)

    def run_analysis(self, token_address: str):
        global analysis_status
        analysis_status = {
            "running": True,
            "token": token_address,
            "progress": "Démarrage...",
            "logs": [f"[{datetime.now().strftime('%H:%M:%S')}] Analyse de {token_address}"],
            "error": "",
            "completed": False
        }

        try:
            process = subprocess.Popen(
                ["python3", "analyze_token.py", token_address, "--save"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )

            for line in process.stdout:
                line = line.strip()
                if line:
                    analysis_status["progress"] = line
                    analysis_status["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] {line}")
                    if len(analysis_status["logs"]) > 500:
                        analysis_status["logs"] = analysis_status["logs"][-500:]

            process.wait()

            if process.returncode == 0:
                analysis_status["completed"] = True
                analysis_status["progress"] = "Analyse terminée!"
                analysis_status["logs"].append(f"[{datetime.now().strftime('%H:%M:%S')}] Analyse terminée avec succès!")
            else:
                analysis_status["error"] = "Erreur lors de l'analyse"

        except Exception as e:
            analysis_status["error"] = str(e)
        finally:
            analysis_status["running"] = False

    def start_realtime_monitor(self, mode: str):
        global realtime_status
        realtime_status["running"] = True
        realtime_status["mode"] = mode
        realtime_status["wallets_watched"] = len(Database(DB_PATH).get_watchlist())

    def stop_realtime_monitor(self):
        global realtime_status
        realtime_status["running"] = False

    def send_json(self, data):
        self.send_response(200)
        self.send_header('Content-Type', 'application/json')
        self.send_header('Access-Control-Allow-Origin', '*')
        self.end_headers()
        self.wfile.write(json.dumps(data, default=str).encode())

    def send_csv(self, table):
        db = Database(DB_PATH)
        csv_content = db.export_to_csv(table)
        if csv_content:
            self.send_response(200)
            self.send_header('Content-Type', 'text/csv')
            self.send_header('Content-Disposition', f'attachment; filename="{table}.csv"')
            self.end_headers()
            self.wfile.write(csv_content.encode())
        else:
            self.send_error(404)

    def get_stats(self):
        db = Database(DB_PATH)
        return db.get_stats()

    def get_traders(self, limit=100):
        db = Database(DB_PATH)
        return db.get_top_traders(limit=limit)

    def get_tokens(self):
        db = Database(DB_PATH)
        return db.get_all_tokens()

    def get_recurring(self):
        db = Database(DB_PATH)
        return db.get_recurring_traders(min_appearances=2)

    def get_early_buyers(self, token=None):
        db = Database(DB_PATH)
        return db.get_early_buyers(token_address=token, limit=100)

    def get_trader_detail(self, address):
        db = Database(DB_PATH)
        return {
            'address': address,
            'history': db.get_trader_history(address),
            'in_watchlist': db.is_in_watchlist(address)
        }

    def get_token_detail(self, address):
        db = Database(DB_PATH)
        return {
            'address': address,
            'traders': db.get_token_traders(address, limit=100)
        }

    def get_watchlist(self):
        db = Database(DB_PATH)
        return db.get_watchlist()

    def get_alerts(self):
        db = Database(DB_PATH)
        return db.get_recent_alerts(limit=50)

    def get_manipulation_score(self, token_address: str):
        try:
            api = HeliusAPI(HELIUS_API_KEY)
            sigs = api.get_signatures_for_address(token_address, limit=500)
            if not sigs:
                return {"error": "No transactions found"}

            transactions = api.parse_transactions([s["signature"] for s in sigs][:100])
            if not transactions:
                return {"error": "Could not parse transactions"}

            detector = ManipulationDetector()
            score = detector.analyze(transactions, token_address)
            return score.to_dict()

        except Exception as e:
            return {"error": str(e)}

    def get_realtime_status(self):
        return {
            **realtime_status,
            "watchlist_count": len(Database(DB_PATH).get_watchlist())
        }

    def send_dashboard(self):
        html = '''<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Solscan Analyzer Pro</title>
    <link href="https://fonts.googleapis.com/css2?family=Inter:wght@300;400;500;600;700&display=swap" rel="stylesheet">
    <style>
        :root {
            --bg-primary: #0a0a0f;
            --bg-secondary: #12121a;
            --bg-tertiary: #1a1a25;
            --bg-card: #16161f;
            --border: #2a2a3a;
            --text-primary: #ffffff;
            --text-secondary: #a0a0b0;
            --text-muted: #606070;
            --accent: #6366f1;
            --accent-hover: #5558e3;
            --success: #10b981;
            --warning: #f59e0b;
            --danger: #ef4444;
            --info: #3b82f6;
        }

        * {
            margin: 0;
            padding: 0;
            box-sizing: border-box;
        }

        body {
            font-family: 'Inter', -apple-system, sans-serif;
            background: var(--bg-primary);
            color: var(--text-primary);
            min-height: 100vh;
            display: flex;
        }

        /* Sidebar */
        .sidebar {
            width: 260px;
            background: var(--bg-secondary);
            border-right: 1px solid var(--border);
            height: 100vh;
            position: fixed;
            left: 0;
            top: 0;
            display: flex;
            flex-direction: column;
            z-index: 100;
        }

        .logo {
            padding: 24px;
            border-bottom: 1px solid var(--border);
        }

        .logo h1 {
            font-size: 1.25rem;
            font-weight: 700;
            background: linear-gradient(135deg, #6366f1, #a855f7);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
        }

        .logo span {
            font-size: 0.75rem;
            color: var(--text-muted);
        }

        .nav {
            flex: 1;
            padding: 16px 12px;
            overflow-y: auto;
        }

        .nav-section {
            margin-bottom: 24px;
        }

        .nav-section-title {
            font-size: 0.7rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-muted);
            padding: 8px 12px;
        }

        .nav-item {
            display: flex;
            align-items: center;
            gap: 12px;
            padding: 12px 16px;
            border-radius: 8px;
            color: var(--text-secondary);
            cursor: pointer;
            transition: all 0.15s;
            margin-bottom: 4px;
            font-size: 0.9rem;
        }

        .nav-item:hover {
            background: var(--bg-tertiary);
            color: var(--text-primary);
        }

        .nav-item.active {
            background: var(--accent);
            color: white;
        }

        .nav-item .icon {
            width: 20px;
            text-align: center;
        }

        .nav-item .badge {
            margin-left: auto;
            background: var(--danger);
            color: white;
            font-size: 0.7rem;
            padding: 2px 8px;
            border-radius: 10px;
        }

        /* Main Content */
        .main {
            flex: 1;
            margin-left: 260px;
            min-height: 100vh;
        }

        /* Header */
        .header {
            background: var(--bg-secondary);
            border-bottom: 1px solid var(--border);
            padding: 16px 32px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            position: sticky;
            top: 0;
            z-index: 50;
        }

        .header-left {
            display: flex;
            align-items: center;
            gap: 20px;
        }

        .page-title {
            font-size: 1.25rem;
            font-weight: 600;
        }

        .header-right {
            display: flex;
            align-items: center;
            gap: 16px;
        }

        .status-indicator {
            display: flex;
            align-items: center;
            gap: 8px;
            padding: 8px 16px;
            background: var(--bg-tertiary);
            border-radius: 20px;
            font-size: 0.85rem;
        }

        .status-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            background: var(--success);
        }

        .status-dot.warning { background: var(--warning); }
        .status-dot.danger { background: var(--danger); }
        .status-dot.pulse { animation: pulse 2s infinite; }

        @keyframes pulse {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.4; }
        }

        /* Content Area */
        .content {
            padding: 32px;
        }

        /* Stats Grid */
        .stats-grid {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
            gap: 20px;
            margin-bottom: 32px;
        }

        .stat-card {
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 24px;
        }

        .stat-card .label {
            font-size: 0.8rem;
            color: var(--text-muted);
            margin-bottom: 8px;
        }

        .stat-card .value {
            font-size: 1.75rem;
            font-weight: 700;
        }

        .stat-card .value.success { color: var(--success); }
        .stat-card .value.warning { color: var(--warning); }
        .stat-card .value.danger { color: var(--danger); }

        .stat-card .change {
            font-size: 0.8rem;
            margin-top: 8px;
        }

        .stat-card .change.positive { color: var(--success); }
        .stat-card .change.negative { color: var(--danger); }

        /* Section */
        .section {
            background: var(--bg-card);
            border: 1px solid var(--border);
            border-radius: 12px;
            margin-bottom: 24px;
        }

        .section-header {
            padding: 20px 24px;
            border-bottom: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .section-title {
            font-size: 1rem;
            font-weight: 600;
        }

        .section-body {
            padding: 24px;
        }

        /* Analyze Form */
        .analyze-box {
            background: linear-gradient(135deg, var(--bg-tertiary), var(--bg-card));
            border: 1px solid var(--border);
            border-radius: 12px;
            padding: 24px;
            margin-bottom: 32px;
        }

        .analyze-box h3 {
            margin-bottom: 16px;
            font-size: 1rem;
        }

        .analyze-form {
            display: flex;
            gap: 12px;
        }

        .input-group {
            flex: 1;
            position: relative;
        }

        .input {
            width: 100%;
            padding: 14px 20px;
            background: var(--bg-primary);
            border: 1px solid var(--border);
            border-radius: 8px;
            color: var(--text-primary);
            font-size: 0.95rem;
            font-family: 'JetBrains Mono', monospace;
        }

        .input:focus {
            outline: none;
            border-color: var(--accent);
            box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.2);
        }

        .input::placeholder {
            color: var(--text-muted);
        }

        /* Buttons */
        .btn {
            padding: 14px 24px;
            border: none;
            border-radius: 8px;
            font-size: 0.9rem;
            font-weight: 500;
            cursor: pointer;
            transition: all 0.15s;
            display: inline-flex;
            align-items: center;
            gap: 8px;
        }

        .btn-primary {
            background: var(--accent);
            color: white;
        }

        .btn-primary:hover {
            background: var(--accent-hover);
        }

        .btn-secondary {
            background: var(--bg-tertiary);
            color: var(--text-primary);
            border: 1px solid var(--border);
        }

        .btn-secondary:hover {
            background: var(--border);
        }

        .btn-success {
            background: var(--success);
            color: white;
        }

        .btn-danger {
            background: var(--danger);
            color: white;
        }

        .btn-sm {
            padding: 8px 16px;
            font-size: 0.8rem;
        }

        .btn:disabled {
            opacity: 0.5;
            cursor: not-allowed;
        }

        /* Tables */
        .table-container {
            overflow-x: auto;
        }

        table {
            width: 100%;
            border-collapse: collapse;
        }

        th, td {
            padding: 14px 16px;
            text-align: left;
            border-bottom: 1px solid var(--border);
        }

        th {
            font-size: 0.75rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.05em;
            color: var(--text-muted);
            background: var(--bg-tertiary);
        }

        tr:hover {
            background: var(--bg-tertiary);
        }

        .address {
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.85rem;
            color: var(--accent);
            cursor: pointer;
        }

        .address:hover {
            text-decoration: underline;
        }

        /* Badges */
        .badge {
            display: inline-flex;
            align-items: center;
            padding: 4px 10px;
            border-radius: 6px;
            font-size: 0.75rem;
            font-weight: 500;
        }

        .badge-success {
            background: rgba(16, 185, 129, 0.15);
            color: var(--success);
        }

        .badge-danger {
            background: rgba(239, 68, 68, 0.15);
            color: var(--danger);
        }

        .badge-warning {
            background: rgba(245, 158, 11, 0.15);
            color: var(--warning);
        }

        .badge-info {
            background: rgba(59, 130, 246, 0.15);
            color: var(--info);
        }

        /* Risk Meter */
        .risk-meter {
            display: flex;
            align-items: center;
            gap: 16px;
            padding: 20px;
            background: var(--bg-tertiary);
            border-radius: 8px;
            margin-bottom: 20px;
        }

        .risk-score {
            text-align: center;
            min-width: 80px;
        }

        .risk-score .number {
            font-size: 2rem;
            font-weight: 700;
        }

        .risk-score .label {
            font-size: 0.75rem;
            color: var(--text-muted);
        }

        .risk-bar-container {
            flex: 1;
        }

        .risk-bar {
            height: 12px;
            background: var(--bg-primary);
            border-radius: 6px;
            overflow: hidden;
        }

        .risk-bar-fill {
            height: 100%;
            border-radius: 6px;
            transition: width 0.5s ease;
        }

        .risk-bar-fill.safe { background: linear-gradient(90deg, #10b981, #34d399); }
        .risk-bar-fill.low { background: linear-gradient(90deg, #22c55e, #86efac); }
        .risk-bar-fill.medium { background: linear-gradient(90deg, #f59e0b, #fbbf24); }
        .risk-bar-fill.high { background: linear-gradient(90deg, #f97316, #fb923c); }
        .risk-bar-fill.critical { background: linear-gradient(90deg, #ef4444, #f87171); }

        .risk-details {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 12px;
            margin-top: 16px;
        }

        .risk-detail-item {
            background: var(--bg-primary);
            padding: 12px;
            border-radius: 6px;
            text-align: center;
        }

        .risk-detail-item .value {
            font-size: 1.25rem;
            font-weight: 600;
        }

        .risk-detail-item .label {
            font-size: 0.7rem;
            color: var(--text-muted);
            margin-top: 4px;
        }

        /* Modal */
        .modal-overlay {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            right: 0;
            bottom: 0;
            background: rgba(0, 0, 0, 0.7);
            z-index: 1000;
            align-items: flex-start;
            justify-content: center;
            padding: 60px 20px;
            overflow-y: auto;
        }

        .modal-overlay.active {
            display: flex;
        }

        .modal {
            background: var(--bg-secondary);
            border: 1px solid var(--border);
            border-radius: 12px;
            width: 100%;
            max-width: 900px;
        }

        .modal-header {
            padding: 20px 24px;
            border-bottom: 1px solid var(--border);
            display: flex;
            align-items: center;
            justify-content: space-between;
        }

        .modal-title {
            font-size: 1.1rem;
            font-weight: 600;
        }

        .modal-close {
            background: none;
            border: none;
            color: var(--text-muted);
            font-size: 1.5rem;
            cursor: pointer;
            padding: 4px;
        }

        .modal-close:hover {
            color: var(--text-primary);
        }

        .modal-body {
            padding: 24px;
            max-height: 70vh;
            overflow-y: auto;
        }

        /* Console */
        .console {
            position: fixed;
            bottom: 0;
            left: 260px;
            right: 0;
            background: var(--bg-secondary);
            border-top: 1px solid var(--border);
            z-index: 90;
            transition: height 0.3s ease;
        }

        .console.collapsed { height: 44px; }
        .console.expanded { height: 280px; }

        .console-header {
            padding: 12px 20px;
            display: flex;
            align-items: center;
            justify-content: space-between;
            cursor: pointer;
            border-bottom: 1px solid var(--border);
        }

        .console-header:hover {
            background: var(--bg-tertiary);
        }

        .console-title {
            display: flex;
            align-items: center;
            gap: 10px;
            font-size: 0.85rem;
            font-weight: 500;
        }

        .console-body {
            height: calc(100% - 44px);
            overflow-y: auto;
            padding: 12px 20px;
            font-family: 'JetBrains Mono', monospace;
            font-size: 0.8rem;
            line-height: 1.6;
        }

        .log-line {
            color: var(--text-secondary);
        }

        .log-line.success { color: var(--success); }
        .log-line.error { color: var(--danger); }
        .log-line.warning { color: var(--warning); }
        .log-line.info { color: var(--info); }

        /* Tabs */
        .tabs {
            display: flex;
            gap: 4px;
            background: var(--bg-tertiary);
            padding: 4px;
            border-radius: 8px;
            margin-bottom: 20px;
        }

        .tab {
            padding: 10px 20px;
            border: none;
            background: transparent;
            color: var(--text-secondary);
            font-size: 0.85rem;
            cursor: pointer;
            border-radius: 6px;
            transition: all 0.15s;
        }

        .tab:hover {
            color: var(--text-primary);
        }

        .tab.active {
            background: var(--accent);
            color: white;
        }

        /* Toolbar */
        .toolbar {
            display: flex;
            gap: 12px;
            margin-bottom: 20px;
            flex-wrap: wrap;
            align-items: center;
        }

        .search-box {
            flex: 1;
            min-width: 250px;
            position: relative;
        }

        .search-box .input {
            padding-left: 44px;
        }

        .search-box .icon {
            position: absolute;
            left: 16px;
            top: 50%;
            transform: translateY(-50%);
            color: var(--text-muted);
        }

        /* Empty State */
        .empty-state {
            text-align: center;
            padding: 60px 20px;
            color: var(--text-muted);
        }

        .empty-state .icon {
            font-size: 3rem;
            margin-bottom: 16px;
        }

        /* Realtime Panel */
        .realtime-panel {
            background: var(--bg-tertiary);
            border-radius: 8px;
            padding: 20px;
            margin-bottom: 24px;
        }

        .realtime-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 16px;
        }

        .realtime-status {
            display: flex;
            align-items: center;
            gap: 12px;
        }

        /* Page Sections */
        .page { display: none; }
        .page.active { display: block; }

        /* Scrollbar */
        ::-webkit-scrollbar {
            width: 8px;
            height: 8px;
        }

        ::-webkit-scrollbar-track {
            background: var(--bg-primary);
        }

        ::-webkit-scrollbar-thumb {
            background: var(--border);
            border-radius: 4px;
        }

        ::-webkit-scrollbar-thumb:hover {
            background: var(--text-muted);
        }

        /* Responsive */
        @media (max-width: 1024px) {
            .sidebar {
                width: 70px;
            }
            .sidebar .logo span,
            .sidebar .nav-section-title,
            .sidebar .nav-item span:not(.icon) {
                display: none;
            }
            .main {
                margin-left: 70px;
            }
            .console {
                left: 70px;
            }
        }

        @media (max-width: 768px) {
            .sidebar {
                display: none;
            }
            .main {
                margin-left: 0;
            }
            .console {
                left: 0;
            }
            .content {
                padding: 16px;
            }
            .stats-grid {
                grid-template-columns: repeat(2, 1fr);
            }
        }
    </style>
</head>
<body>
    <!-- Sidebar -->
    <aside class="sidebar">
        <div class="logo">
            <h1>Solscan Analyzer</h1>
            <span>Pro v4.0</span>
        </div>
        <nav class="nav">
            <div class="nav-section">
                <div class="nav-section-title">Principal</div>
                <div class="nav-item active" onclick="showPage('dashboard')">
                    <span class="icon">📊</span>
                    <span>Dashboard</span>
                </div>
                <div class="nav-item" onclick="showPage('analyze')">
                    <span class="icon">🔍</span>
                    <span>Analyser Token</span>
                </div>
            </div>
            <div class="nav-section">
                <div class="nav-section-title">Données</div>
                <div class="nav-item" onclick="showPage('traders')">
                    <span class="icon">👥</span>
                    <span>Top Traders</span>
                </div>
                <div class="nav-item" onclick="showPage('recurring')">
                    <span class="icon">🔄</span>
                    <span>Récurrents</span>
                </div>
                <div class="nav-item" onclick="showPage('early')">
                    <span class="icon">🚀</span>
                    <span>Early Buyers</span>
                </div>
                <div class="nav-item" onclick="showPage('tokens')">
                    <span class="icon">🪙</span>
                    <span>Tokens</span>
                </div>
            </div>
            <div class="nav-section">
                <div class="nav-section-title">Surveillance</div>
                <div class="nav-item" onclick="showPage('watchlist')">
                    <span class="icon">👁️</span>
                    <span>Watchlist</span>
                    <span class="badge" id="watchlist-badge">0</span>
                </div>
                <div class="nav-item" onclick="showPage('realtime')">
                    <span class="icon">⚡</span>
                    <span>Temps Réel</span>
                </div>
                <div class="nav-item" onclick="showPage('alerts')">
                    <span class="icon">🔔</span>
                    <span>Alertes</span>
                </div>
            </div>
            <div class="nav-section">
                <div class="nav-section-title">Outils</div>
                <div class="nav-item" onclick="showPage('manipulation')">
                    <span class="icon">⚠️</span>
                    <span>Détecteur Scam</span>
                </div>
                <div class="nav-item" onclick="exportData()">
                    <span class="icon">📥</span>
                    <span>Exporter CSV</span>
                </div>
            </div>
        </nav>
    </aside>

    <!-- Main Content -->
    <main class="main">
        <!-- Header -->
        <header class="header">
            <div class="header-left">
                <h2 class="page-title" id="page-title">Dashboard</h2>
            </div>
            <div class="header-right">
                <div class="status-indicator" id="analysis-indicator" style="display:none">
                    <span class="status-dot pulse warning"></span>
                    <span>Analyse en cours...</span>
                </div>
                <div class="status-indicator">
                    <span class="status-dot" id="connection-status"></span>
                    <span>Connecté</span>
                </div>
            </div>
        </header>

        <!-- Content -->
        <div class="content" id="content">
            <!-- Dashboard Page -->
            <div class="page active" id="page-dashboard">
                <div class="stats-grid" id="stats-grid">
                    <div class="stat-card">
                        <div class="label">Tokens Analysés</div>
                        <div class="value" id="stat-tokens">-</div>
                    </div>
                    <div class="stat-card">
                        <div class="label">Traders Trackés</div>
                        <div class="value" id="stat-traders">-</div>
                    </div>
                    <div class="stat-card">
                        <div class="label">Traders Récurrents</div>
                        <div class="value" id="stat-recurring">-</div>
                    </div>
                    <div class="stat-card">
                        <div class="label">Early Buyers</div>
                        <div class="value" id="stat-early">-</div>
                    </div>
                    <div class="stat-card">
                        <div class="label">Profit Réalisé (SOL)</div>
                        <div class="value success" id="stat-profit">-</div>
                    </div>
                    <div class="stat-card">
                        <div class="label">Profit Non-Réalisé</div>
                        <div class="value warning" id="stat-unrealized">-</div>
                    </div>
                </div>

                <!-- Quick Analyze -->
                <div class="analyze-box">
                    <h3>🔍 Analyse Rapide</h3>
                    <div class="analyze-form">
                        <div class="input-group">
                            <input type="text" class="input" id="quick-token-input" placeholder="Entrez l'adresse du token à analyser...">
                        </div>
                        <button class="btn btn-primary" onclick="startQuickAnalysis()">
                            Analyser
                        </button>
                    </div>
                </div>

                <!-- Recent Activity -->
                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">🏆 Top 10 Traders</h3>
                        <button class="btn btn-secondary btn-sm" onclick="showPage('traders')">Voir tout</button>
                    </div>
                    <div class="table-container">
                        <table id="dashboard-traders-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Adresse</th>
                                    <th>Tokens</th>
                                    <th>Win Rate</th>
                                    <th>PnL Total</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Analyze Page -->
            <div class="page" id="page-analyze">
                <div class="analyze-box" style="margin-bottom:0">
                    <h3>🔍 Analyser un Token</h3>
                    <p style="color:var(--text-muted);margin-bottom:16px;font-size:0.9rem">
                        Entrez l'adresse d'un token Solana pour analyser toutes ses transactions et identifier les traders profitables.
                    </p>
                    <div class="analyze-form">
                        <div class="input-group">
                            <input type="text" class="input" id="analyze-token-input" placeholder="Adresse du token (ex: DzvTt6hb9AGTsov7Tz2Fk9DfiKN1AfSMZgJMPYMnpump)">
                        </div>
                        <button class="btn btn-primary" id="analyze-btn" onclick="startAnalysis()">
                            Lancer l'Analyse
                        </button>
                    </div>
                    <div id="analyze-progress" style="display:none;margin-top:20px">
                        <div style="display:flex;align-items:center;gap:12px;margin-bottom:12px">
                            <span class="status-dot pulse warning"></span>
                            <span id="analyze-status-text">Initialisation...</span>
                        </div>
                        <div class="risk-bar">
                            <div class="risk-bar-fill medium" style="width:0%;animation:progress 2s infinite"></div>
                        </div>
                    </div>
                </div>
            </div>

            <!-- Traders Page -->
            <div class="page" id="page-traders">
                <div class="toolbar">
                    <div class="search-box">
                        <span class="icon">🔍</span>
                        <input type="text" class="input" id="traders-search" placeholder="Rechercher un trader..." oninput="filterTraders()">
                    </div>
                    <button class="btn btn-secondary" onclick="loadTraders()">Actualiser</button>
                    <button class="btn btn-secondary" onclick="exportCSV('traders')">Export CSV</button>
                </div>
                <div class="section">
                    <div class="table-container">
                        <table id="traders-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Adresse</th>
                                    <th>Tokens</th>
                                    <th>Win Rate</th>
                                    <th>PnL Réalisé</th>
                                    <th>PnL Non-Réalisé</th>
                                    <th>PnL Total</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Recurring Page -->
            <div class="page" id="page-recurring">
                <div class="toolbar">
                    <div class="search-box">
                        <span class="icon">🔍</span>
                        <input type="text" class="input" id="recurring-search" placeholder="Rechercher..." oninput="filterRecurring()">
                    </div>
                </div>
                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">Traders Récurrents (présents sur 2+ tokens)</h3>
                    </div>
                    <div class="table-container">
                        <table id="recurring-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Adresse</th>
                                    <th>Tokens</th>
                                    <th>Wins</th>
                                    <th>Win Rate</th>
                                    <th>PnL Total</th>
                                    <th>ROI Moyen</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Early Buyers Page -->
            <div class="page" id="page-early">
                <div class="toolbar">
                    <div class="search-box">
                        <span class="icon">🔍</span>
                        <input type="text" class="input" id="early-search" placeholder="Rechercher..." oninput="filterEarly()">
                    </div>
                    <select class="input" style="width:auto" id="early-token-filter" onchange="loadEarlyBuyers()">
                        <option value="">Tous les tokens</option>
                    </select>
                </div>
                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">🚀 Early Buyers (achat dans les 5 premières minutes)</h3>
                    </div>
                    <div class="table-container">
                        <table id="early-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Trader</th>
                                    <th>Token</th>
                                    <th>Dépensé</th>
                                    <th>PnL Réalisé</th>
                                    <th>Status</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Tokens Page -->
            <div class="page" id="page-tokens">
                <div class="toolbar">
                    <div class="search-box">
                        <span class="icon">🔍</span>
                        <input type="text" class="input" id="tokens-search" placeholder="Rechercher un token..." oninput="filterTokens()">
                    </div>
                    <button class="btn btn-secondary" onclick="exportCSV('tokens')">Export CSV</button>
                </div>
                <div class="section">
                    <div class="table-container">
                        <table id="tokens-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Adresse</th>
                                    <th>Nom</th>
                                    <th>Symbole</th>
                                    <th>Prix (SOL)</th>
                                    <th>Wallets</th>
                                    <th>Holders</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Watchlist Page -->
            <div class="page" id="page-watchlist">
                <div class="toolbar">
                    <div class="input-group" style="flex:1">
                        <input type="text" class="input" id="watchlist-add-address" placeholder="Adresse du wallet à surveiller">
                    </div>
                    <input type="text" class="input" style="width:150px" id="watchlist-add-label" placeholder="Label (optionnel)">
                    <button class="btn btn-success" onclick="addToWatchlist()">+ Ajouter</button>
                </div>
                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">👁️ Wallets Surveillés</h3>
                    </div>
                    <div class="table-container">
                        <table id="watchlist-table">
                            <thead>
                                <tr>
                                    <th>#</th>
                                    <th>Adresse</th>
                                    <th>Label</th>
                                    <th>Tokens</th>
                                    <th>Win Rate</th>
                                    <th>PnL Total</th>
                                    <th>Actions</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Realtime Page -->
            <div class="page" id="page-realtime">
                <div class="realtime-panel">
                    <div class="realtime-header">
                        <div class="realtime-status">
                            <span class="status-dot" id="realtime-status-dot"></span>
                            <span id="realtime-status-text">Inactif</span>
                        </div>
                        <div>
                            <button class="btn btn-success btn-sm" id="realtime-start-btn" onclick="startRealtimeMonitor()">
                                Démarrer
                            </button>
                            <button class="btn btn-danger btn-sm" id="realtime-stop-btn" onclick="stopRealtimeMonitor()" style="display:none">
                                Arrêter
                            </button>
                        </div>
                    </div>
                    <p style="color:var(--text-muted);font-size:0.9rem;margin-bottom:16px">
                        Le monitoring temps réel surveille les wallets de votre watchlist et vous alerte instantanément quand ils effectuent un trade.
                    </p>
                    <div style="display:grid;grid-template-columns:repeat(3,1fr);gap:12px">
                        <div class="stat-card">
                            <div class="label">Wallets Surveillés</div>
                            <div class="value" id="realtime-wallets">0</div>
                        </div>
                        <div class="stat-card">
                            <div class="label">Mode</div>
                            <div class="value" id="realtime-mode">-</div>
                        </div>
                        <div class="stat-card">
                            <div class="label">Trades Détectés</div>
                            <div class="value" id="realtime-trades">0</div>
                        </div>
                    </div>
                </div>

                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">📋 Instructions</h3>
                    </div>
                    <div class="section-body">
                        <p style="margin-bottom:16px">Pour lancer le monitoring temps réel en ligne de commande:</p>
                        <pre style="background:var(--bg-primary);padding:16px;border-radius:8px;font-size:0.85rem;overflow-x:auto">
# Mode WebSocket (latence ~50ms)
python realtime_watchlist.py realtime

# Mode Polling (plus stable, intervalle configurable)
python realtime_watchlist.py polling 30

# Écouter les nouveaux tokens pump.fun
python realtime_listener.py</pre>
                    </div>
                </div>
            </div>

            <!-- Alerts Page -->
            <div class="page" id="page-alerts">
                <div class="section">
                    <div class="section-header">
                        <h3 class="section-title">🔔 Alertes Récentes</h3>
                    </div>
                    <div class="table-container">
                        <table id="alerts-table">
                            <thead>
                                <tr>
                                    <th>Date</th>
                                    <th>Type</th>
                                    <th>Trader</th>
                                    <th>Token</th>
                                    <th>Status</th>
                                </tr>
                            </thead>
                            <tbody></tbody>
                        </table>
                    </div>
                </div>
            </div>

            <!-- Manipulation Detector Page -->
            <div class="page" id="page-manipulation">
                <div class="analyze-box">
                    <h3>⚠️ Détecteur de Manipulation / Scam</h3>
                    <p style="color:var(--text-muted);margin-bottom:16px;font-size:0.9rem">
                        Analysez un token pour détecter les signes de manipulation: achats coordonnés, bundles, concentration anormale...
                    </p>
                    <div class="analyze-form">
                        <div class="input-group">
                            <input type="text" class="input" id="manipulation-token-input" placeholder="Adresse du token à analyser">
                        </div>
                        <button class="btn btn-warning" id="manipulation-btn" onclick="analyzeManipulation()">
                            Analyser le Risque
                        </button>
                    </div>
                </div>

                <div id="manipulation-result" style="display:none">
                    <div class="risk-meter" id="risk-meter">
                        <div class="risk-score">
                            <div class="number" id="risk-score-value">0</div>
                            <div class="label">Score</div>
                        </div>
                        <div class="risk-bar-container">
                            <div style="display:flex;justify-content:space-between;margin-bottom:8px">
                                <span style="font-size:0.85rem;font-weight:600" id="risk-level">-</span>
                                <span style="font-size:0.85rem;color:var(--text-muted)" id="risk-score-percent">0/100</span>
                            </div>
                            <div class="risk-bar">
                                <div class="risk-bar-fill" id="risk-bar-fill" style="width:0%"></div>
                            </div>
                        </div>
                    </div>
                    <div class="risk-details" id="risk-details"></div>
                </div>
            </div>
        </div>
    </main>

    <!-- Console -->
    <div class="console collapsed" id="console">
        <div class="console-header" onclick="toggleConsole()">
            <div class="console-title">
                <span class="status-dot" id="console-status-dot"></span>
                <span>Console</span>
                <span style="color:var(--text-muted);font-weight:normal" id="console-status-text"></span>
            </div>
            <div>
                <button class="btn btn-secondary btn-sm" onclick="event.stopPropagation();clearConsole()">Effacer</button>
                <span id="console-toggle">▲</span>
            </div>
        </div>
        <div class="console-body" id="console-body">
            <div class="log-line">En attente...</div>
        </div>
    </div>

    <!-- Modal -->
    <div class="modal-overlay" id="modal-overlay" onclick="closeModal(event)">
        <div class="modal" onclick="event.stopPropagation()">
            <div class="modal-header">
                <h3 class="modal-title" id="modal-title">Détail</h3>
                <button class="modal-close" onclick="closeModal()">&times;</button>
            </div>
            <div class="modal-body" id="modal-body"></div>
        </div>
    </div>

    <script>
        // State
        let currentPage = 'dashboard';
        let allData = {
            traders: [],
            recurring: [],
            tokens: [],
            early: [],
            watchlist: [],
            alerts: []
        };
        let consoleExpanded = false;
        let analysisInterval = null;

        // Navigation
        function showPage(page) {
            currentPage = page;

            // Update nav
            document.querySelectorAll('.nav-item').forEach(item => {
                item.classList.remove('active');
                if (item.textContent.toLowerCase().includes(getPageName(page))) {
                    item.classList.add('active');
                }
            });
            document.querySelector(`.nav-item[onclick="showPage('${page}')"]`)?.classList.add('active');

            // Update page title
            const titles = {
                dashboard: 'Dashboard',
                analyze: 'Analyser Token',
                traders: 'Top Traders',
                recurring: 'Traders Récurrents',
                early: 'Early Buyers',
                tokens: 'Tokens Analysés',
                watchlist: 'Watchlist',
                realtime: 'Monitoring Temps Réel',
                alerts: 'Alertes',
                manipulation: 'Détecteur de Manipulation'
            };
            document.getElementById('page-title').textContent = titles[page] || page;

            // Show page
            document.querySelectorAll('.page').forEach(p => p.classList.remove('active'));
            document.getElementById('page-' + page)?.classList.add('active');

            // Load data
            loadPageData(page);
        }

        function getPageName(page) {
            const names = {
                dashboard: 'dashboard',
                analyze: 'analyser',
                traders: 'traders',
                recurring: 'récurrents',
                early: 'early',
                tokens: 'tokens',
                watchlist: 'watchlist',
                realtime: 'temps réel',
                alerts: 'alertes',
                manipulation: 'scam'
            };
            return names[page] || page;
        }

        // Data Loading
        async function loadStats() {
            try {
                const res = await fetch('/api/stats');
                const stats = await res.json();
                document.getElementById('stat-tokens').textContent = stats.total_tokens || 0;
                document.getElementById('stat-traders').textContent = stats.total_traders || 0;
                document.getElementById('stat-recurring').textContent = stats.recurring_traders || 0;
                document.getElementById('stat-early').textContent = stats.total_early_buyers || 0;
                document.getElementById('stat-profit').textContent = (stats.total_profit_sol || 0).toFixed(2);
                document.getElementById('stat-unrealized').textContent = (stats.total_unrealized_profit_sol || 0).toFixed(2);
            } catch (e) {
                console.error('Error loading stats:', e);
            }
        }

        async function loadPageData(page) {
            switch(page) {
                case 'dashboard':
                    loadStats();
                    loadDashboardTraders();
                    break;
                case 'traders':
                    loadTraders();
                    break;
                case 'recurring':
                    loadRecurring();
                    break;
                case 'early':
                    loadEarlyBuyers();
                    loadTokensForFilter();
                    break;
                case 'tokens':
                    loadTokens();
                    break;
                case 'watchlist':
                    loadWatchlist();
                    break;
                case 'realtime':
                    loadRealtimeStatus();
                    break;
                case 'alerts':
                    loadAlerts();
                    break;
            }
        }

        async function loadDashboardTraders() {
            try {
                const res = await fetch('/api/traders?limit=10');
                allData.traders = await res.json();
                renderDashboardTraders();
            } catch (e) {
                console.error(e);
            }
        }

        async function loadTraders() {
            try {
                const res = await fetch('/api/traders?limit=200');
                allData.traders = await res.json();
                renderTraders();
            } catch (e) {
                console.error(e);
            }
        }

        async function loadRecurring() {
            try {
                const res = await fetch('/api/recurring');
                allData.recurring = await res.json();
                renderRecurring();
            } catch (e) {
                console.error(e);
            }
        }

        async function loadEarlyBuyers() {
            try {
                const token = document.getElementById('early-token-filter')?.value || '';
                const url = token ? `/api/early-buyers?token=${token}` : '/api/early-buyers';
                const res = await fetch(url);
                allData.early = await res.json();
                renderEarly();
            } catch (e) {
                console.error(e);
            }
        }

        async function loadTokens() {
            try {
                const res = await fetch('/api/tokens');
                allData.tokens = await res.json();
                renderTokens();
            } catch (e) {
                console.error(e);
            }
        }

        async function loadTokensForFilter() {
            try {
                const res = await fetch('/api/tokens');
                const tokens = await res.json();
                const select = document.getElementById('early-token-filter');
                select.innerHTML = '<option value="">Tous les tokens</option>';
                tokens.forEach(t => {
                    select.innerHTML += `<option value="${t.address}">${t.symbol || t.address.slice(0,12)}</option>`;
                });
            } catch (e) {}
        }

        async function loadWatchlist() {
            try {
                const res = await fetch('/api/watchlist');
                allData.watchlist = await res.json();
                renderWatchlist();
                document.getElementById('watchlist-badge').textContent = allData.watchlist.length;
            } catch (e) {
                console.error(e);
            }
        }

        async function loadRealtimeStatus() {
            try {
                const res = await fetch('/api/realtime/status');
                const status = await res.json();
                document.getElementById('realtime-wallets').textContent = status.watchlist_count || 0;
                document.getElementById('realtime-mode').textContent = status.mode || '-';
                document.getElementById('realtime-trades').textContent = status.trades_detected || 0;

                const dot = document.getElementById('realtime-status-dot');
                const text = document.getElementById('realtime-status-text');
                if (status.running) {
                    dot.classList.add('pulse');
                    dot.style.background = 'var(--success)';
                    text.textContent = 'Actif';
                    document.getElementById('realtime-start-btn').style.display = 'none';
                    document.getElementById('realtime-stop-btn').style.display = 'inline-flex';
                } else {
                    dot.classList.remove('pulse');
                    dot.style.background = 'var(--text-muted)';
                    text.textContent = 'Inactif';
                    document.getElementById('realtime-start-btn').style.display = 'inline-flex';
                    document.getElementById('realtime-stop-btn').style.display = 'none';
                }
            } catch (e) {}
        }

        async function loadAlerts() {
            try {
                const res = await fetch('/api/alerts');
                allData.alerts = await res.json();
                renderAlerts();
            } catch (e) {
                console.error(e);
            }
        }

        // Renderers
        function renderDashboardTraders() {
            const tbody = document.querySelector('#dashboard-traders-table tbody');
            if (!allData.traders.length) {
                tbody.innerHTML = '<tr><td colspan="6" class="empty-state">Aucun trader trouvé</td></tr>';
                return;
            }
            tbody.innerHTML = allData.traders.slice(0,10).map((t, i) => {
                const total = (t.total_pnl_sol || 0) + (t.total_unrealized_pnl_sol || 0);
                return `<tr>
                    <td>${i+1}</td>
                    <td><span class="address" onclick="showTraderDetail('${t.address}')">${t.address.slice(0,16)}...</span></td>
                    <td>${t.tokens_analyzed}</td>
                    <td>${(t.win_rate||0).toFixed(1)}%</td>
                    <td class="${total>=0?'':''}"><span class="badge ${total>=0?'badge-success':'badge-danger'}">${total.toFixed(2)} SOL</span></td>
                    <td>
                        <button class="btn btn-secondary btn-sm" onclick="showTraderDetail('${t.address}')">Détail</button>
                        <button class="btn btn-success btn-sm" onclick="quickAddToWatchlist('${t.address}')">+Watch</button>
                    </td>
                </tr>`;
            }).join('');
        }

        function renderTraders() {
            const search = document.getElementById('traders-search')?.value.toLowerCase() || '';
            let data = allData.traders;
            if (search) data = data.filter(t => t.address.toLowerCase().includes(search));

            const tbody = document.querySelector('#traders-table tbody');
            if (!data.length) {
                tbody.innerHTML = '<tr><td colspan="8" class="empty-state">Aucun trader trouvé</td></tr>';
                return;
            }
            tbody.innerHTML = data.map((t, i) => {
                const total = (t.total_pnl_sol || 0) + (t.total_unrealized_pnl_sol || 0);
                return `<tr>
                    <td>${i+1}</td>
                    <td><span class="address" onclick="showTraderDetail('${t.address}')">${t.address}</span></td>
                    <td>${t.tokens_analyzed}</td>
                    <td>${(t.win_rate||0).toFixed(1)}%</td>
                    <td><span class="badge ${t.total_pnl_sol>=0?'badge-success':'badge-danger'}">${(t.total_pnl_sol||0).toFixed(4)}</span></td>
                    <td><span class="badge badge-warning">${(t.total_unrealized_pnl_sol||0).toFixed(4)}</span></td>
                    <td><strong class="${total>=0?'':'badge-danger'}">${total.toFixed(4)} SOL</strong></td>
                    <td>
                        <button class="btn btn-secondary btn-sm" onclick="showTraderDetail('${t.address}')">Détail</button>
                        <button class="btn btn-success btn-sm" onclick="quickAddToWatchlist('${t.address}')">+Watch</button>
                    </td>
                </tr>`;
            }).join('');
        }

        function renderRecurring() {
            const search = document.getElementById('recurring-search')?.value.toLowerCase() || '';
            let data = allData.recurring;
            if (search) data = data.filter(t => t.address.toLowerCase().includes(search));

            const tbody = document.querySelector('#recurring-table tbody');
            if (!data.length) {
                tbody.innerHTML = '<tr><td colspan="8" class="empty-state">Aucun trader récurrent trouvé</td></tr>';
                return;
            }
            tbody.innerHTML = data.map((t, i) => `<tr>
                <td>${i+1}</td>
                <td><span class="address" onclick="showTraderDetail('${t.address}')">${t.address}</span></td>
                <td>${t.tokens_analyzed}</td>
                <td>${t.profitable_trades}/${t.tokens_analyzed}</td>
                <td>${(t.win_rate||0).toFixed(1)}%</td>
                <td><span class="badge ${t.total_pnl_sol>=0?'badge-success':'badge-danger'}">${(t.total_pnl_sol||0).toFixed(4)} SOL</span></td>
                <td>${(t.avg_roi||0).toFixed(1)}%</td>
                <td>
                    <button class="btn btn-secondary btn-sm" onclick="showTraderDetail('${t.address}')">Détail</button>
                    <button class="btn btn-success btn-sm" onclick="quickAddToWatchlist('${t.address}')">+Watch</button>
                </td>
            </tr>`).join('');
        }

        function renderEarly() {
            const search = document.getElementById('early-search')?.value.toLowerCase() || '';
            let data = allData.early;
            if (search) data = data.filter(t => t.trader_address.toLowerCase().includes(search) || (t.token_symbol||'').toLowerCase().includes(search));

            const tbody = document.querySelector('#early-table tbody');
            if (!data.length) {
                tbody.innerHTML = '<tr><td colspan="7" class="empty-state">Aucun early buyer trouvé</td></tr>';
                return;
            }
            tbody.innerHTML = data.map((t, i) => `<tr>
                <td>${i+1}</td>
                <td><span class="address" onclick="showTraderDetail('${t.trader_address}')">${t.trader_address.slice(0,16)}...</span></td>
                <td>${t.token_symbol} (${(t.token_name||'').slice(0,12)})</td>
                <td>${(t.spent_sol||0).toFixed(4)} SOL</td>
                <td><span class="badge ${t.pnl_sol>=0?'badge-success':'badge-danger'}">${(t.pnl_sol||0).toFixed(4)} SOL</span></td>
                <td><span class="badge ${t.is_holding?'badge-success':'badge-info'}">${t.is_holding?'HOLD':'SOLD'}</span></td>
                <td>
                    <button class="btn btn-success btn-sm" onclick="quickAddToWatchlist('${t.trader_address}')">+Watch</button>
                </td>
            </tr>`).join('');
        }

        function renderTokens() {
            const search = document.getElementById('tokens-search')?.value.toLowerCase() || '';
            let data = allData.tokens;
            if (search) data = data.filter(t => t.address.toLowerCase().includes(search) || (t.name||'').toLowerCase().includes(search) || (t.symbol||'').toLowerCase().includes(search));

            const tbody = document.querySelector('#tokens-table tbody');
            if (!data.length) {
                tbody.innerHTML = '<tr><td colspan="8" class="empty-state">Aucun token trouvé</td></tr>';
                return;
            }
            tbody.innerHTML = data.map((t, i) => `<tr>
                <td>${i+1}</td>
                <td><span class="address" onclick="showTokenDetail('${t.address}')">${t.address}</span></td>
                <td>${t.name||'-'}</td>
                <td>${t.symbol||'-'}</td>
                <td>${(t.current_price_sol||0).toFixed(10)}</td>
                <td>${t.total_wallets}</td>
                <td>${t.total_holders}</td>
                <td>
                    <button class="btn btn-secondary btn-sm" onclick="showTokenDetail('${t.address}')">Traders</button>
                    <button class="btn btn-warning btn-sm" onclick="showManipulationForToken('${t.address}')">Risk</button>
                </td>
            </tr>`).join('');
        }

        function renderWatchlist() {
            const tbody = document.querySelector('#watchlist-table tbody');
            if (!allData.watchlist.length) {
                tbody.innerHTML = '<tr><td colspan="7" class="empty-state">Watchlist vide. Ajoutez des traders depuis les autres pages.</td></tr>';
                return;
            }
            tbody.innerHTML = allData.watchlist.map((t, i) => `<tr>
                <td>${i+1}</td>
                <td><span class="address" onclick="showTraderDetail('${t.address}')">${t.address}</span></td>
                <td>${t.label||'-'}</td>
                <td>${t.tokens_analyzed||0}</td>
                <td>${(t.win_rate||0).toFixed(1)}%</td>
                <td><span class="badge ${(t.total_pnl_sol||0)>=0?'badge-success':'badge-danger'}">${(t.total_pnl_sol||0).toFixed(4)} SOL</span></td>
                <td>
                    <button class="btn btn-secondary btn-sm" onclick="showTraderDetail('${t.address}')">Détail</button>
                    <button class="btn btn-danger btn-sm" onclick="removeFromWatchlist('${t.address}')">Retirer</button>
                </td>
            </tr>`).join('');
        }

        function renderAlerts() {
            const tbody = document.querySelector('#alerts-table tbody');
            if (!allData.alerts || !allData.alerts.length) {
                tbody.innerHTML = '<tr><td colspan="5" class="empty-state">Aucune alerte</td></tr>';
                return;
            }
            tbody.innerHTML = allData.alerts.map(a => `<tr>
                <td>${a.created_at || '-'}</td>
                <td><span class="badge ${a.alert_type==='BUY'?'badge-success':'badge-danger'}">${a.alert_type}</span></td>
                <td><span class="address">${(a.trader_address||'').slice(0,16)}...</span></td>
                <td><span class="address">${(a.token_address||'').slice(0,16)}...</span></td>
                <td><span class="badge ${a.sent?'badge-success':'badge-warning'}">${a.sent?'Envoyé':'En attente'}</span></td>
            </tr>`).join('');
        }

        // Filter functions
        function filterTraders() { renderTraders(); }
        function filterRecurring() { renderRecurring(); }
        function filterEarly() { renderEarly(); }
        function filterTokens() { renderTokens(); }

        // Analysis
        async function startQuickAnalysis() {
            const token = document.getElementById('quick-token-input').value.trim();
            if (!token) { alert('Entrez une adresse de token'); return; }
            document.getElementById('quick-token-input').value = '';
            document.getElementById('analyze-token-input').value = token;
            showPage('analyze');
            startAnalysis();
        }

        async function startAnalysis() {
            const token = document.getElementById('analyze-token-input').value.trim();
            if (!token) { alert('Entrez une adresse de token'); return; }

            const btn = document.getElementById('analyze-btn');
            const progress = document.getElementById('analyze-progress');

            btn.disabled = true;
            btn.textContent = 'Analyse en cours...';
            progress.style.display = 'block';
            document.getElementById('analysis-indicator').style.display = 'flex';

            // Expand console
            if (!consoleExpanded) toggleConsole();

            try {
                const res = await fetch('/api/analyze', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({token})
                });
                const data = await res.json();

                if (data.success) {
                    analysisInterval = setInterval(checkAnalysisStatus, 1000);
                } else {
                    alert(data.message);
                    resetAnalysisUI();
                }
            } catch (e) {
                alert('Erreur: ' + e.message);
                resetAnalysisUI();
            }
        }

        async function checkAnalysisStatus() {
            try {
                const res = await fetch('/api/analyze/status');
                const status = await res.json();

                updateConsole(status.logs, status);
                document.getElementById('analyze-status-text').textContent = status.progress || 'En cours...';

                if (!status.running) {
                    clearInterval(analysisInterval);
                    resetAnalysisUI();

                    if (status.completed) {
                        loadStats();
                        loadPageData(currentPage);
                    }
                }
            } catch (e) {}
        }

        function resetAnalysisUI() {
            document.getElementById('analyze-btn').disabled = false;
            document.getElementById('analyze-btn').textContent = 'Lancer l\\'Analyse';
            document.getElementById('analyze-progress').style.display = 'none';
            document.getElementById('analysis-indicator').style.display = 'none';
        }

        // Manipulation Analysis
        async function analyzeManipulation() {
            const token = document.getElementById('manipulation-token-input').value.trim();
            if (!token) { alert('Entrez une adresse de token'); return; }

            const btn = document.getElementById('manipulation-btn');
            btn.disabled = true;
            btn.textContent = 'Analyse...';

            try {
                const res = await fetch('/api/manipulation/' + token);
                const data = await res.json();

                if (data.error) {
                    alert('Erreur: ' + data.error);
                } else {
                    displayManipulationResult(data);
                }
            } catch (e) {
                alert('Erreur: ' + e.message);
            } finally {
                btn.disabled = false;
                btn.textContent = 'Analyser le Risque';
            }
        }

        function displayManipulationResult(data) {
            document.getElementById('manipulation-result').style.display = 'block';

            const score = data.total_score;
            const level = data.risk_level;
            const levelColors = {
                'SAFE': 'var(--success)',
                'LOW': '#22c55e',
                'MEDIUM': 'var(--warning)',
                'HIGH': '#f97316',
                'CRITICAL': 'var(--danger)'
            };

            document.getElementById('risk-score-value').textContent = score;
            document.getElementById('risk-score-value').style.color = levelColors[level];
            document.getElementById('risk-level').textContent = level;
            document.getElementById('risk-level').style.color = levelColors[level];
            document.getElementById('risk-score-percent').textContent = score + '/100';

            const fill = document.getElementById('risk-bar-fill');
            fill.style.width = score + '%';
            fill.className = 'risk-bar-fill ' + level.toLowerCase();

            document.getElementById('risk-details').innerHTML = `
                <div class="risk-detail-item">
                    <div class="value" style="color:${data.timing_cluster_score>50?'var(--danger)':'var(--success)'}">${data.timing_cluster_score}%</div>
                    <div class="label">Timing Clusters</div>
                </div>
                <div class="risk-detail-item">
                    <div class="value" style="color:${data.bundle_score>50?'var(--danger)':'var(--success)'}">${data.bundle_score}%</div>
                    <div class="label">Bundles</div>
                </div>
                <div class="risk-detail-item">
                    <div class="value" style="color:${data.uniform_amount_score>50?'var(--danger)':'var(--success)'}">${data.uniform_amount_score}%</div>
                    <div class="label">Uniform Amounts</div>
                </div>
                <div class="risk-detail-item">
                    <div class="value">${data.gini_coefficient.toFixed(3)}</div>
                    <div class="label">Gini Coef</div>
                </div>
            `;
        }

        function showManipulationForToken(address) {
            document.getElementById('manipulation-token-input').value = address;
            showPage('manipulation');
            analyzeManipulation();
        }

        // Modal
        async function showTraderDetail(address) {
            document.getElementById('modal-title').textContent = 'Trader: ' + address.slice(0,20) + '...';
            document.getElementById('modal-body').innerHTML = '<div class="empty-state">Chargement...</div>';
            document.getElementById('modal-overlay').classList.add('active');

            try {
                const res = await fetch('/api/trader/' + address);
                const data = await res.json();

                let totalRealized = 0, totalUnrealized = 0, wins = 0;
                data.history.forEach(h => {
                    totalRealized += h.pnl_sol || 0;
                    totalUnrealized += h.unrealized_pnl_sol || 0;
                    if (h.pnl_sol > 0) wins++;
                });

                document.getElementById('modal-body').innerHTML = `
                    <div style="display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin-bottom:20px">
                        <div class="stat-card"><div class="label">Tokens</div><div class="value">${data.history.length}</div></div>
                        <div class="stat-card"><div class="label">Wins</div><div class="value">${wins}/${data.history.length}</div></div>
                        <div class="stat-card"><div class="label">PnL Réalisé</div><div class="value ${totalRealized>=0?'success':'danger'}">${totalRealized.toFixed(4)}</div></div>
                        <div class="stat-card"><div class="label">PnL Non-Réalisé</div><div class="value warning">${totalUnrealized.toFixed(4)}</div></div>
                    </div>
                    <div style="margin-bottom:20px">
                        <button class="btn btn-secondary btn-sm" onclick="copyAddress('${address}')">Copier Adresse</button>
                        ${data.in_watchlist
                            ? `<button class="btn btn-danger btn-sm" onclick="removeFromWatchlist('${address}');closeModal()">Retirer de Watchlist</button>`
                            : `<button class="btn btn-success btn-sm" onclick="quickAddToWatchlist('${address}')">Ajouter à Watchlist</button>`
                        }
                    </div>
                    <table>
                        <thead><tr><th>Token</th><th>Dépensé</th><th>Reçu</th><th>PnL</th><th>Status</th></tr></thead>
                        <tbody>
                            ${data.history.map(h => `<tr>
                                <td>${h.token_symbol} ${h.is_early_buyer?'<span class="badge badge-warning">EARLY</span>':''}</td>
                                <td>${(h.total_spent_sol||0).toFixed(4)} SOL</td>
                                <td>${(h.total_received_sol||0).toFixed(4)} SOL</td>
                                <td><span class="badge ${h.pnl_sol>=0?'badge-success':'badge-danger'}">${(h.pnl_sol||0).toFixed(4)}</span></td>
                                <td><span class="badge ${h.is_holding?'badge-success':'badge-info'}">${h.is_holding?'HOLD':'SOLD'}</span></td>
                            </tr>`).join('')}
                        </tbody>
                    </table>
                `;
            } catch (e) {
                document.getElementById('modal-body').innerHTML = '<div class="empty-state">Erreur de chargement</div>';
            }
        }

        async function showTokenDetail(address) {
            document.getElementById('modal-title').textContent = 'Token: ' + address.slice(0,20) + '...';
            document.getElementById('modal-body').innerHTML = '<div class="empty-state">Chargement...</div>';
            document.getElementById('modal-overlay').classList.add('active');

            try {
                const [tradersRes, manipRes] = await Promise.all([
                    fetch('/api/token/' + address),
                    fetch('/api/manipulation/' + address)
                ]);
                const data = await tradersRes.json();
                const manip = await manipRes.json();

                let manipHtml = '';
                if (!manip.error) {
                    const levelColors = {'SAFE':'var(--success)','LOW':'#22c55e','MEDIUM':'var(--warning)','HIGH':'#f97316','CRITICAL':'var(--danger)'};
                    manipHtml = `
                        <div class="risk-meter">
                            <div class="risk-score">
                                <div class="number" style="color:${levelColors[manip.risk_level]}">${manip.total_score}</div>
                                <div class="label">${manip.risk_level}</div>
                            </div>
                            <div class="risk-bar-container">
                                <div class="risk-bar"><div class="risk-bar-fill ${manip.risk_level.toLowerCase()}" style="width:${manip.total_score}%"></div></div>
                            </div>
                        </div>
                    `;
                }

                document.getElementById('modal-body').innerHTML = `
                    ${manipHtml}
                    <div style="margin-bottom:20px">
                        <button class="btn btn-secondary btn-sm" onclick="copyAddress('${address}')">Copier Adresse</button>
                    </div>
                    <table>
                        <thead><tr><th>#</th><th>Trader</th><th>Dépensé</th><th>Reçu</th><th>PnL</th><th>Status</th></tr></thead>
                        <tbody>
                            ${data.traders.map((t,i) => `<tr>
                                <td>${i+1}</td>
                                <td><span class="address" onclick="showTraderDetail('${t.address}')">${t.address.slice(0,16)}...</span> ${t.is_early?'<span class="badge badge-warning">EARLY</span>':''}</td>
                                <td>${(t.spent_sol||0).toFixed(4)}</td>
                                <td>${(t.received_sol||0).toFixed(4)}</td>
                                <td><span class="badge ${((t.pnl_sol||0)+(t.unrealized_pnl_sol||0))>=0?'badge-success':'badge-danger'}">${((t.pnl_sol||0)+(t.unrealized_pnl_sol||0)).toFixed(4)}</span></td>
                                <td><span class="badge ${t.is_holding?'badge-success':'badge-info'}">${t.is_holding?'HOLD':'SOLD'}</span></td>
                            </tr>`).join('')}
                        </tbody>
                    </table>
                `;
            } catch (e) {
                document.getElementById('modal-body').innerHTML = '<div class="empty-state">Erreur de chargement</div>';
            }
        }

        function closeModal(event) {
            if (!event || event.target === document.getElementById('modal-overlay')) {
                document.getElementById('modal-overlay').classList.remove('active');
            }
        }

        // Watchlist
        async function addToWatchlist() {
            const address = document.getElementById('watchlist-add-address').value.trim();
            const label = document.getElementById('watchlist-add-label').value.trim();
            if (!address) { alert('Entrez une adresse'); return; }

            try {
                await fetch('/api/watchlist/add', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({address, label})
                });
                document.getElementById('watchlist-add-address').value = '';
                document.getElementById('watchlist-add-label').value = '';
                loadWatchlist();
            } catch (e) {
                alert('Erreur');
            }
        }

        async function quickAddToWatchlist(address) {
            const label = prompt('Label (optionnel):', '');
            try {
                await fetch('/api/watchlist/add', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({address, label: label || ''})
                });
                loadWatchlist();
                alert('Ajouté à la watchlist!');
            } catch (e) {
                alert('Erreur');
            }
        }

        async function removeFromWatchlist(address) {
            if (!confirm('Retirer de la watchlist?')) return;
            try {
                await fetch('/api/watchlist/remove', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({address})
                });
                loadWatchlist();
            } catch (e) {
                alert('Erreur');
            }
        }

        // Realtime
        async function startRealtimeMonitor() {
            try {
                await fetch('/api/realtime/start', {
                    method: 'POST',
                    headers: {'Content-Type': 'application/json'},
                    body: JSON.stringify({mode: 'polling'})
                });
                loadRealtimeStatus();
            } catch (e) {}
        }

        async function stopRealtimeMonitor() {
            try {
                await fetch('/api/realtime/stop', {method: 'POST'});
                loadRealtimeStatus();
            } catch (e) {}
        }

        // Console
        function toggleConsole() {
            const console = document.getElementById('console');
            const toggle = document.getElementById('console-toggle');
            consoleExpanded = !consoleExpanded;
            if (consoleExpanded) {
                console.classList.remove('collapsed');
                console.classList.add('expanded');
                toggle.textContent = '▼';
            } else {
                console.classList.remove('expanded');
                console.classList.add('collapsed');
                toggle.textContent = '▲';
            }
        }

        function updateConsole(logs, status) {
            const body = document.getElementById('console-body');
            const dot = document.getElementById('console-status-dot');
            const text = document.getElementById('console-status-text');

            if (status.running) {
                dot.classList.add('pulse');
                dot.style.background = 'var(--warning)';
                text.textContent = '- Analyse en cours...';
            } else if (status.error) {
                dot.classList.remove('pulse');
                dot.style.background = 'var(--danger)';
                text.textContent = '- Erreur';
            } else if (status.completed) {
                dot.classList.remove('pulse');
                dot.style.background = 'var(--success)';
                text.textContent = '- Terminé';
            } else {
                dot.classList.remove('pulse');
                dot.style.background = 'var(--text-muted)';
                text.textContent = '';
            }

            body.innerHTML = logs.map(line => {
                let cls = 'log-line';
                if (line.includes('✓') || line.includes('✅') || line.includes('[OK]')) cls += ' success';
                else if (line.includes('❌') || line.includes('[ERROR]') || line.includes('Erreur')) cls += ' error';
                else if (line.includes('⚠') || line.includes('WARNING')) cls += ' warning';
                return `<div class="${cls}">${escapeHtml(line)}</div>`;
            }).join('');
            body.scrollTop = body.scrollHeight;
        }

        function clearConsole() {
            document.getElementById('console-body').innerHTML = '<div class="log-line">Console effacée.</div>';
        }

        // Utils
        function copyAddress(address) {
            navigator.clipboard.writeText(address);
            alert('Adresse copiée!');
        }

        function exportCSV(table) {
            window.open('/api/export/' + table, '_blank');
        }

        function exportData() {
            const choice = prompt('Exporter quoi? (traders / tokens / all)', 'traders');
            if (choice === 'all') {
                exportCSV('traders');
                setTimeout(() => exportCSV('tokens'), 500);
            } else if (choice) {
                exportCSV(choice);
            }
        }

        function escapeHtml(text) {
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }

        // Keyboard shortcuts
        document.addEventListener('keydown', e => {
            if (e.key === 'Escape') closeModal();
            if (e.key === '`') toggleConsole();
        });

        // Init
        loadStats();
        loadWatchlist();
        showPage('dashboard');

        // Auto-refresh stats every 30s
        setInterval(loadStats, 30000);
    </script>
</body>
</html>'''

        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(html.encode())


def run_dashboard(port: int = 8080):
    server = HTTPServer(('localhost', port), DashboardHandler)
    print(f"\n{'='*60}")
    print(f"Solscan Analyzer Pro v4.0")
    print(f"Dashboard: http://localhost:{port}")
    print(f"{'='*60}")
    print("Ctrl+C pour arrêter\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard arrêté.")
        server.shutdown()


if __name__ == '__main__':
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    run_dashboard(port)
