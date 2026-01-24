#!/usr/bin/env python3
"""
Dashboard Web pour Solscan Analyzer - Version 3.0
- Page détail trader
- Export CSV
- Filtres par date
- Auto-refresh
- Watchlist
- PnL non réalisé
- Score de manipulation (Gini, bundles, timing)
- Monitoring temps réel
"""

from http.server import HTTPServer, SimpleHTTPRequestHandler
import json
import urllib.parse
from database import Database
from manipulation_detector import ManipulationDetector, analyze_token_manipulation
from helius_api import HeliusAPI

DB_PATH = "solscan_data.db"
HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

import threading
import subprocess

# Variable globale pour le status de l'analyse
analysis_status = {
    "running": False,
    "token": "",
    "progress": "",
    "logs": [],  # Liste des logs
    "error": "",
    "completed": False
}


class DashboardHandler(SimpleHTTPRequestHandler):
    """Handler pour le dashboard web."""

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)

        if path == '/' or path == '/index.html':
            self.send_dashboard()
        elif path == '/api/stats':
            self.send_json(self.get_stats())
        elif path == '/api/traders':
            limit = int(query.get('limit', [100])[0])
            self.send_json(self.get_traders(limit))
        elif path == '/api/tokens':
            self.send_json(self.get_tokens())
        elif path == '/api/recurring':
            self.send_json(self.get_recurring())
        elif path == '/api/early-buyers':
            token = query.get('token', [None])[0]
            self.send_json(self.get_early_buyers(token))
        elif path.startswith('/api/trader/'):
            address = path.replace('/api/trader/', '')
            self.send_json(self.get_trader_detail(address))
        elif path.startswith('/api/token/'):
            address = path.replace('/api/token/', '')
            self.send_json(self.get_token_detail(address))
        elif path == '/api/watchlist':
            self.send_json(self.get_watchlist())
        elif path.startswith('/api/export/'):
            table = path.replace('/api/export/', '')
            self.send_csv(table)
        elif path == '/api/analyze/status':
            self.send_json(analysis_status)
        elif path.startswith('/api/manipulation/'):
            token = path.replace('/api/manipulation/', '')
            self.send_json(self.get_manipulation_score(token))
        elif path == '/api/realtime/status':
            self.send_json(self.get_realtime_status())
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
            address = data.get('address', '')
            label = data.get('label', '')
            db = Database(DB_PATH)
            success = db.add_to_watchlist(address, label)
            self.send_json({'success': success})
        elif path == '/api/watchlist/remove':
            address = data.get('address', '')
            db = Database(DB_PATH)
            success = db.remove_from_watchlist(address)
            self.send_json({'success': success})
        elif path == '/api/analyze':
            token_address = data.get('token', '')
            if token_address and not analysis_status["running"]:
                # Lancer l'analyse en background
                thread = threading.Thread(target=self.run_analysis, args=(token_address,))
                thread.daemon = True
                thread.start()
                self.send_json({'success': True, 'message': 'Analyse démarrée'})
            elif analysis_status["running"]:
                self.send_json({'success': False, 'message': 'Une analyse est déjà en cours'})
            else:
                self.send_json({'success': False, 'message': 'Adresse token requise'})
        else:
            self.send_error(404)

    def run_analysis(self, token_address: str):
        """Lance l'analyse d'un token en background."""
        global analysis_status
        analysis_status = {
            "running": True,
            "token": token_address,
            "progress": "Démarrage...",
            "logs": ["[START] Analyse de " + token_address],
            "error": "",
            "completed": False
        }

        try:
            # Lancer le script d'analyse
            process = subprocess.Popen(
                ["python3", "analyze_token.py", token_address, "--save"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                bufsize=1
            )

            # Lire la sortie en temps réel
            for line in process.stdout:
                line = line.strip()
                if line:
                    analysis_status["progress"] = line
                    analysis_status["logs"].append(line)
                    # Garder max 200 lignes
                    if len(analysis_status["logs"]) > 200:
                        analysis_status["logs"] = analysis_status["logs"][-200:]

            process.wait()

            if process.returncode == 0:
                analysis_status["completed"] = True
                analysis_status["progress"] = "Analyse terminée!"
                analysis_status["logs"].append("[OK] Analyse terminée avec succès!")
            else:
                analysis_status["error"] = "Erreur lors de l'analyse"
                analysis_status["logs"].append("[ERROR] Erreur lors de l'analyse")

        except Exception as e:
            analysis_status["error"] = str(e)
            analysis_status["logs"].append("[ERROR] " + str(e))
        finally:
            analysis_status["running"] = False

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
            self.send_header('Access-Control-Allow-Origin', '*')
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

    def get_manipulation_score(self, token_address: str):
        """Calcule le score de manipulation pour un token."""
        try:
            api = HeliusAPI(HELIUS_API_KEY)

            # Récupérer les transactions
            sigs = api.get_signatures_for_address(token_address, limit=500)
            if not sigs:
                return {"error": "No transactions found", "score": None}

            sig_list = [s["signature"] for s in sigs]
            transactions = api.parse_transactions(sig_list[:100])

            if not transactions:
                return {"error": "Could not parse transactions", "score": None}

            # Analyser
            detector = ManipulationDetector()
            score = detector.analyze(transactions, token_address)

            return score.to_dict()

        except Exception as e:
            return {"error": str(e), "score": None}

    def get_realtime_status(self):
        """Retourne le status du monitoring temps réel."""
        return {
            "websocket_available": True,
            "polling_available": True,
            "watchlist_count": len(Database(DB_PATH).get_watchlist()),
            "instructions": {
                "realtime": "python realtime_watchlist.py realtime",
                "polling": "python realtime_watchlist.py polling 30",
                "new_tokens": "python realtime_listener.py"
            }
        }

    def send_dashboard(self):
        html = '''<!DOCTYPE html>
<html lang="fr">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>Solscan Analyzer Dashboard v2.0</title>
    <style>
        * { margin: 0; padding: 0; box-sizing: border-box; }
        body {
            font-family: 'Segoe UI', system-ui, sans-serif;
            background: #0a0a0f;
            color: #e0e0e0;
            min-height: 100vh;
        }
        .container { max-width: 1600px; margin: 0 auto; padding: 20px; }
        h1 {
            text-align: center;
            padding: 30px 0;
            background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            font-size: 2.5em;
        }
        .stats {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
            gap: 15px;
            margin-bottom: 30px;
        }
        .stat-card {
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            border-radius: 12px;
            padding: 20px;
            text-align: center;
            border: 1px solid #333;
        }
        .stat-value {
            font-size: 1.8em;
            font-weight: bold;
            color: #00ff88;
        }
        .stat-value.secondary { color: #ffd700; }
        .stat-label { color: #888; margin-top: 5px; font-size: 0.9em; }
        .tabs {
            display: flex;
            gap: 10px;
            margin-bottom: 20px;
            border-bottom: 2px solid #333;
            padding-bottom: 10px;
            flex-wrap: wrap;
        }
        .tab {
            padding: 10px 20px;
            background: #1a1a2e;
            border: none;
            color: #888;
            cursor: pointer;
            border-radius: 8px 8px 0 0;
            font-size: 1em;
            transition: all 0.2s;
        }
        .tab.active { background: #667eea; color: white; }
        .tab:hover { background: #333; }
        .toolbar {
            display: flex;
            gap: 10px;
            margin-bottom: 20px;
            flex-wrap: wrap;
            align-items: center;
        }
        .search {
            flex: 1;
            min-width: 200px;
            padding: 12px 20px;
            background: #1a1a2e;
            border: 1px solid #333;
            border-radius: 8px;
            color: white;
            font-size: 1em;
        }
        .search:focus { outline: none; border-color: #667eea; }
        .btn {
            padding: 12px 20px;
            background: #667eea;
            border: none;
            color: white;
            border-radius: 8px;
            cursor: pointer;
            font-size: 0.9em;
            transition: all 0.2s;
        }
        .btn:hover { background: #5a6fd6; }
        .btn-secondary { background: #333; }
        .btn-secondary:hover { background: #444; }
        .btn-success { background: #00aa55; }
        .btn-danger { background: #cc3333; }
        table {
            width: 100%;
            border-collapse: collapse;
            background: #1a1a2e;
            border-radius: 12px;
            overflow: hidden;
        }
        th, td {
            padding: 12px 15px;
            text-align: left;
            border-bottom: 1px solid #333;
        }
        th {
            background: #16213e;
            color: #667eea;
            font-weight: 600;
            position: sticky;
            top: 0;
        }
        tr:hover { background: #252540; }
        .address {
            font-family: 'Courier New', monospace;
            font-size: 0.85em;
            color: #00ff88;
            cursor: pointer;
        }
        .address:hover { text-decoration: underline; }
        .positive { color: #00ff88; }
        .negative { color: #ff4444; }
        .neutral { color: #888; }
        .badge {
            display: inline-block;
            padding: 3px 8px;
            border-radius: 12px;
            font-size: 0.75em;
            font-weight: bold;
            margin-left: 5px;
        }
        .badge-hold { background: #00ff8833; color: #00ff88; }
        .badge-sold { background: #ff444433; color: #ff4444; }
        .badge-early { background: #ffd70033; color: #ffd700; }
        .badge-watch { background: #667eea33; color: #667eea; }
        .badge-safe { background: #00ff8833; color: #00ff88; }
        .badge-low { background: #88ff8833; color: #88ff88; }
        .badge-medium { background: #ffd70033; color: #ffd700; }
        .badge-high { background: #ff884433; color: #ff8844; }
        .badge-critical { background: #ff444433; color: #ff4444; }
        .risk-meter {
            display: flex;
            align-items: center;
            gap: 10px;
            margin: 15px 0;
            padding: 15px;
            background: #16213e;
            border-radius: 8px;
        }
        .risk-bar {
            flex: 1;
            height: 20px;
            background: #333;
            border-radius: 10px;
            overflow: hidden;
        }
        .risk-fill {
            height: 100%;
            border-radius: 10px;
            transition: width 0.5s ease;
        }
        .risk-fill.safe { background: linear-gradient(90deg, #00ff88, #00cc66); }
        .risk-fill.low { background: linear-gradient(90deg, #88ff88, #66cc66); }
        .risk-fill.medium { background: linear-gradient(90deg, #ffd700, #ffaa00); }
        .risk-fill.high { background: linear-gradient(90deg, #ff8844, #ff6622); }
        .risk-fill.critical { background: linear-gradient(90deg, #ff4444, #cc2222); }
        .manipulation-details {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(120px, 1fr));
            gap: 10px;
            margin-top: 10px;
        }
        .manipulation-item {
            background: #1a1a2e;
            padding: 10px;
            border-radius: 6px;
            text-align: center;
        }
        .manipulation-item .value {
            font-size: 1.2em;
            font-weight: bold;
        }
        .manipulation-item .label {
            font-size: 0.8em;
            color: #888;
        }
        .loading {
            text-align: center;
            padding: 50px;
            color: #666;
        }
        .copy-btn {
            background: #333;
            border: none;
            color: #888;
            padding: 5px 10px;
            border-radius: 4px;
            cursor: pointer;
            font-size: 0.8em;
            margin-left: 5px;
        }
        .copy-btn:hover { background: #444; color: white; }
        .modal {
            display: none;
            position: fixed;
            top: 0;
            left: 0;
            width: 100%;
            height: 100%;
            background: rgba(0,0,0,0.8);
            z-index: 1000;
            overflow-y: auto;
        }
        .modal.active { display: flex; justify-content: center; align-items: flex-start; padding: 50px 20px; }
        .modal-content {
            background: #1a1a2e;
            border-radius: 12px;
            padding: 30px;
            max-width: 1000px;
            width: 100%;
            border: 1px solid #333;
        }
        .modal-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            margin-bottom: 20px;
        }
        .modal-title { font-size: 1.5em; color: #667eea; }
        .close-btn {
            background: none;
            border: none;
            color: #888;
            font-size: 2em;
            cursor: pointer;
        }
        .close-btn:hover { color: white; }
        .detail-stats {
            display: grid;
            grid-template-columns: repeat(auto-fit, minmax(150px, 1fr));
            gap: 15px;
            margin-bottom: 20px;
        }
        .refresh-indicator {
            display: inline-block;
            width: 10px;
            height: 10px;
            background: #00ff88;
            border-radius: 50%;
            margin-left: 10px;
            animation: pulse 2s infinite;
        }
        @keyframes pulse {
            0%, 100% { opacity: 1; }
            50% { opacity: 0.3; }
        }
        .auto-refresh { display: flex; align-items: center; gap: 10px; }
        .auto-refresh input { width: 60px; }
        .analyze-form {
            display: flex;
            gap: 15px;
            margin-bottom: 25px;
            padding: 20px;
            background: linear-gradient(135deg, #1a1a2e 0%, #16213e 100%);
            border-radius: 12px;
            border: 1px solid #333;
            align-items: center;
            flex-wrap: wrap;
        }
        .analyze-form .search { min-width: 300px; }
        .progress-bar {
            height: 4px;
            background: #333;
            border-radius: 2px;
            overflow: hidden;
            margin-top: 8px;
        }
        .progress-bar-fill {
            height: 100%;
            background: linear-gradient(90deg, #667eea, #764ba2);
            animation: progress 2s ease-in-out infinite;
        }
        @keyframes progress {
            0% { width: 0%; }
            50% { width: 70%; }
            100% { width: 100%; }
        }
        .status-success { color: #00ff88; }
        .status-error { color: #ff4444; }
        .status-running { color: #ffd700; }

        /* Console de debug */
        .debug-console {
            position: fixed;
            bottom: 0;
            left: 0;
            right: 0;
            background: #0d0d12;
            border-top: 2px solid #333;
            z-index: 999;
            transition: height 0.3s ease;
        }
        .debug-console.collapsed { height: 40px; }
        .debug-console.expanded { height: 300px; }
        .debug-header {
            display: flex;
            justify-content: space-between;
            align-items: center;
            padding: 8px 15px;
            background: #1a1a2e;
            cursor: pointer;
            border-bottom: 1px solid #333;
        }
        .debug-header:hover { background: #252540; }
        .debug-title {
            display: flex;
            align-items: center;
            gap: 10px;
            font-weight: 600;
            color: #667eea;
        }
        .debug-status {
            display: inline-block;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            background: #666;
        }
        .debug-status.running {
            background: #ffd700;
            animation: pulse 1s infinite;
        }
        .debug-status.success { background: #00ff88; }
        .debug-status.error { background: #ff4444; }
        .debug-controls { display: flex; gap: 10px; }
        .debug-controls button {
            background: #333;
            border: none;
            color: #888;
            padding: 5px 10px;
            border-radius: 4px;
            cursor: pointer;
            font-size: 0.8em;
        }
        .debug-controls button:hover { background: #444; color: white; }
        .debug-body {
            height: calc(100% - 40px);
            overflow-y: auto;
            padding: 10px 15px;
            font-family: 'Courier New', monospace;
            font-size: 12px;
            line-height: 1.6;
        }
        .debug-line {
            color: #aaa;
            white-space: pre-wrap;
            word-break: break-all;
        }
        .debug-line.info { color: #00ff88; }
        .debug-line.warn { color: #ffd700; }
        .debug-line.error { color: #ff4444; }
        .debug-line.start { color: #667eea; font-weight: bold; }
        .debug-line:hover { background: #1a1a2e; }
        .container { padding-bottom: 60px; }
    </style>
</head>
<body>
    <div class="container">
        <h1>Solscan Analyzer Dashboard v2.0 <span class="refresh-indicator" id="refresh-indicator"></span></h1>

        <!-- Formulaire d'analyse -->
        <div class="analyze-form" id="analyze-form">
            <input type="text" id="token-input" placeholder="Entrez l'adresse du token à analyser..." class="search" style="flex:2">
            <button class="btn" onclick="startAnalysis()" id="analyze-btn">Analyser</button>
            <div id="analyze-status" style="display:none; margin-left:15px; padding:10px; background:#1a1a2e; border-radius:8px; flex:1">
                <span id="status-text">...</span>
            </div>
        </div>

        <div class="stats" id="stats">
            <div class="stat-card">
                <div class="stat-value" id="total-tokens">-</div>
                <div class="stat-label">Tokens Analyses</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" id="total-traders">-</div>
                <div class="stat-label">Traders Trackes</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" id="recurring-traders">-</div>
                <div class="stat-label">Traders Recurrents</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" id="total-profit">-</div>
                <div class="stat-label">Profit Realise (SOL)</div>
            </div>
            <div class="stat-card">
                <div class="stat-value secondary" id="total-unrealized">-</div>
                <div class="stat-label">Profit Non-Realise (SOL)</div>
            </div>
            <div class="stat-card">
                <div class="stat-value" id="total-early">-</div>
                <div class="stat-label">Early Buyers</div>
            </div>
        </div>

        <div class="tabs">
            <button class="tab active" onclick="showTab('traders')">Top Traders</button>
            <button class="tab" onclick="showTab('recurring')">Recurrents</button>
            <button class="tab" onclick="showTab('early')">Early Buyers</button>
            <button class="tab" onclick="showTab('tokens')">Tokens</button>
            <button class="tab" onclick="showTab('watchlist')">Watchlist</button>
        </div>

        <div class="toolbar">
            <input type="text" class="search" id="search" placeholder="Rechercher une adresse..." oninput="filterTable()">
            <div class="auto-refresh">
                <label>Auto-refresh:</label>
                <input type="number" id="refresh-interval" value="30" min="5" max="300">
                <span>sec</span>
                <button class="btn btn-secondary" onclick="toggleAutoRefresh()" id="auto-refresh-btn">Activer</button>
            </div>
            <button class="btn btn-secondary" onclick="exportCSV('traders')">Export Traders CSV</button>
            <button class="btn btn-secondary" onclick="exportCSV('tokens')">Export Tokens CSV</button>
        </div>

        <div id="content">
            <div class="loading">Chargement...</div>
        </div>
    </div>

    <!-- Console de debug -->
    <div class="debug-console collapsed" id="debug-console">
        <div class="debug-header" onclick="toggleDebugConsole()">
            <div class="debug-title">
                <span class="debug-status" id="debug-status-indicator"></span>
                <span>Console de Debug</span>
                <span id="debug-status-text" style="color:#888;font-weight:normal;font-size:0.9em"></span>
            </div>
            <div class="debug-controls">
                <button onclick="event.stopPropagation(); clearDebugLogs()">Effacer</button>
                <button onclick="event.stopPropagation(); copyDebugLogs()">Copier</button>
                <span id="debug-toggle-icon">▲</span>
            </div>
        </div>
        <div class="debug-body" id="debug-body">
            <div class="debug-line">En attente d'une analyse...</div>
        </div>
    </div>

    <!-- Modal pour les details -->
    <div class="modal" id="modal">
        <div class="modal-content">
            <div class="modal-header">
                <div class="modal-title" id="modal-title">Detail</div>
                <button class="close-btn" onclick="closeModal()">&times;</button>
            </div>
            <div id="modal-body"></div>
        </div>
    </div>

    <script>
        let currentTab = 'traders';
        let allData = { traders: [], recurring: [], tokens: [], early: [], watchlist: [] };
        let autoRefreshInterval = null;
        let autoRefreshEnabled = false;

        async function loadStats() {
            try {
                const res = await fetch('/api/stats');
                const stats = await res.json();
                document.getElementById('total-tokens').textContent = stats.total_tokens || 0;
                document.getElementById('total-traders').textContent = stats.total_traders || 0;
                document.getElementById('recurring-traders').textContent = stats.recurring_traders || 0;
                document.getElementById('total-profit').textContent = (stats.total_profit_sol || 0).toFixed(2);
                document.getElementById('total-unrealized').textContent = (stats.total_unrealized_profit_sol || 0).toFixed(2);
                document.getElementById('total-early').textContent = stats.total_early_buyers || 0;
            } catch (e) {
                console.error('Error loading stats:', e);
            }
        }

        async function loadData() {
            try {
                const [traders, recurring, tokens, early, watchlist] = await Promise.all([
                    fetch('/api/traders?limit=200').then(r => r.json()),
                    fetch('/api/recurring').then(r => r.json()),
                    fetch('/api/tokens').then(r => r.json()),
                    fetch('/api/early-buyers').then(r => r.json()),
                    fetch('/api/watchlist').then(r => r.json())
                ]);
                allData = { traders, recurring, tokens, early, watchlist };
                renderTable();
            } catch (e) {
                document.getElementById('content').innerHTML = '<div class="loading">Erreur de chargement</div>';
            }
        }

        function showTab(tab) {
            currentTab = tab;
            document.querySelectorAll('.tab').forEach(t => t.classList.remove('active'));
            event.target.classList.add('active');
            renderTable();
        }

        function filterTable() {
            renderTable();
        }

        function renderTable() {
            const search = document.getElementById('search').value.toLowerCase();
            const content = document.getElementById('content');
            let data = allData[currentTab] || [];

            if (search) {
                data = data.filter(d =>
                    (d.address || '').toLowerCase().includes(search) ||
                    (d.trader_address || '').toLowerCase().includes(search) ||
                    (d.name || '').toLowerCase().includes(search) ||
                    (d.symbol || '').toLowerCase().includes(search) ||
                    (d.label || '').toLowerCase().includes(search)
                );
            }

            if (currentTab === 'traders' || currentTab === 'recurring') {
                content.innerHTML = renderTradersTable(data);
            } else if (currentTab === 'tokens') {
                content.innerHTML = renderTokensTable(data);
            } else if (currentTab === 'early') {
                content.innerHTML = renderEarlyBuyersTable(data);
            } else if (currentTab === 'watchlist') {
                content.innerHTML = renderWatchlistTable(data);
            }
        }

        function renderTradersTable(data) {
            if (!data.length) return '<div class="loading">Aucun trader trouve</div>';

            let html = `<table>
                <thead>
                    <tr>
                        <th>#</th>
                        <th>Adresse</th>
                        <th>Tokens</th>
                        <th>Win Rate</th>
                        <th>PnL Realise</th>
                        <th>PnL Non-Realise</th>
                        <th>PnL Total</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>`;

            data.forEach((t, i) => {
                const totalPnl = (t.total_pnl_sol || 0) + (t.total_unrealized_pnl_sol || 0);
                const pnlClass = totalPnl >= 0 ? 'positive' : 'negative';
                html += `<tr>
                    <td>${i + 1}</td>
                    <td>
                        <span class="address" onclick="showTraderDetail('${t.address}')">${t.address}</span>
                        <button class="copy-btn" onclick="copyAddress('${t.address}')">Copy</button>
                    </td>
                    <td>${t.tokens_analyzed}</td>
                    <td>${(t.win_rate || 0).toFixed(1)}%</td>
                    <td class="${t.total_pnl_sol >= 0 ? 'positive' : 'negative'}">${(t.total_pnl_sol || 0).toFixed(4)} SOL</td>
                    <td class="${(t.total_unrealized_pnl_sol || 0) >= 0 ? 'positive' : 'neutral'}">${(t.total_unrealized_pnl_sol || 0).toFixed(4)} SOL</td>
                    <td class="${pnlClass}"><strong>${totalPnl.toFixed(4)} SOL</strong></td>
                    <td>
                        <button class="btn btn-secondary" onclick="showTraderDetail('${t.address}')">Detail</button>
                        <button class="btn btn-success" onclick="addToWatchlist('${t.address}')">Watch</button>
                    </td>
                </tr>`;
            });

            html += '</tbody></table>';
            return html;
        }

        function renderTokensTable(data) {
            if (!data.length) return '<div class="loading">Aucun token analyse</div>';

            let html = `<table>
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
                <tbody>`;

            data.forEach((t, i) => {
                html += `<tr>
                    <td>${i + 1}</td>
                    <td>
                        <span class="address" onclick="showTokenDetail('${t.address}')">${t.address}</span>
                        <button class="copy-btn" onclick="copyAddress('${t.address}')">Copy</button>
                    </td>
                    <td>${t.name || '-'}</td>
                    <td>${t.symbol || '-'}</td>
                    <td>${(t.current_price_sol || 0).toFixed(10)}</td>
                    <td>${t.total_wallets}</td>
                    <td>${t.total_holders}</td>
                    <td>
                        <button class="btn btn-secondary" onclick="showTokenDetail('${t.address}')">Traders</button>
                    </td>
                </tr>`;
            });

            html += '</tbody></table>';
            return html;
        }

        function renderEarlyBuyersTable(data) {
            if (!data.length) return '<div class="loading">Aucun early buyer trouve</div>';

            let html = `<table>
                <thead>
                    <tr>
                        <th>#</th>
                        <th>Trader</th>
                        <th>Token</th>
                        <th>Depense (SOL)</th>
                        <th>PnL Realise</th>
                        <th>PnL Non-Realise</th>
                        <th>Status</th>
                        <th>Actions</th>
                    </tr>
                </thead>
                <tbody>`;

            data.forEach((t, i) => {
                const totalPnl = (t.pnl_sol || 0) + (t.unrealized_pnl_sol || 0);
                const status = t.is_holding ? '<span class="badge badge-hold">HOLD</span>' : '<span class="badge badge-sold">SOLD</span>';
                html += `<tr>
                    <td>${i + 1}</td>
                    <td>
                        <span class="address" onclick="showTraderDetail('${t.trader_address}')">${t.trader_address.slice(0,12)}...</span>
                        <button class="copy-btn" onclick="copyAddress('${t.trader_address}')">Copy</button>
                    </td>
                    <td>${t.token_symbol} (${t.token_name.slice(0,15)})</td>
                    <td>${(t.spent_sol || 0).toFixed(4)}</td>
                    <td class="${t.pnl_sol >= 0 ? 'positive' : 'negative'}">${(t.pnl_sol || 0).toFixed(4)} SOL</td>
                    <td class="${(t.unrealized_pnl_sol || 0) >= 0 ? 'positive' : 'neutral'}">${(t.unrealized_pnl_sol || 0).toFixed(4)} SOL</td>
                    <td>${status}</td>
                    <td>
                        <button class="btn btn-success" onclick="addToWatchlist('${t.trader_address}')">Watch</button>
                    </td>
                </tr>`;
            });

            html += '</tbody></table>';
            return html;
        }

        function renderWatchlistTable(data) {
            if (!data.length) return '<div class="loading">Watchlist vide. Ajoutez des traders depuis les autres onglets.</div>';

            let html = `<table>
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
                <tbody>`;

            data.forEach((t, i) => {
                html += `<tr>
                    <td>${i + 1}</td>
                    <td>
                        <span class="address" onclick="showTraderDetail('${t.address}')">${t.address}</span>
                        <button class="copy-btn" onclick="copyAddress('${t.address}')">Copy</button>
                    </td>
                    <td>${t.label || '-'}</td>
                    <td>${t.tokens_analyzed}</td>
                    <td>${(t.win_rate || 0).toFixed(1)}%</td>
                    <td class="${t.total_pnl_sol >= 0 ? 'positive' : 'negative'}">${(t.total_pnl_sol || 0).toFixed(4)} SOL</td>
                    <td>
                        <button class="btn btn-secondary" onclick="showTraderDetail('${t.address}')">Detail</button>
                        <button class="btn btn-danger" onclick="removeFromWatchlist('${t.address}')">Retirer</button>
                    </td>
                </tr>`;
            });

            html += '</tbody></table>';
            return html;
        }

        async function showTraderDetail(address) {
            document.getElementById('modal-title').textContent = 'Detail Trader: ' + address.slice(0,16) + '...';
            document.getElementById('modal-body').innerHTML = '<div class="loading">Chargement...</div>';
            document.getElementById('modal').classList.add('active');

            try {
                const res = await fetch('/api/trader/' + address);
                const data = await res.json();

                let totalRealized = 0;
                let totalUnrealized = 0;
                let wins = 0;

                data.history.forEach(h => {
                    totalRealized += h.pnl_sol || 0;
                    totalUnrealized += h.unrealized_pnl_sol || 0;
                    if (h.pnl_sol > 0) wins++;
                });

                let html = `
                    <div class="detail-stats">
                        <div class="stat-card">
                            <div class="stat-value">${data.history.length}</div>
                            <div class="stat-label">Tokens</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-value">${wins}/${data.history.length}</div>
                            <div class="stat-label">Wins</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-value ${totalRealized >= 0 ? 'positive' : 'negative'}">${totalRealized.toFixed(4)}</div>
                            <div class="stat-label">PnL Realise (SOL)</div>
                        </div>
                        <div class="stat-card">
                            <div class="stat-value secondary">${totalUnrealized.toFixed(4)}</div>
                            <div class="stat-label">PnL Non-Realise (SOL)</div>
                        </div>
                    </div>
                    <p style="margin-bottom:15px">
                        <button class="btn" onclick="copyAddress('${address}')">Copier Adresse Complete</button>
                        ${data.in_watchlist ?
                            '<button class="btn btn-danger" onclick="removeFromWatchlist(\\''+address+'\\')">Retirer de Watchlist</button>' :
                            '<button class="btn btn-success" onclick="addToWatchlist(\\''+address+'\\')">Ajouter a Watchlist</button>'
                        }
                    </p>
                    <table>
                        <thead>
                            <tr>
                                <th>Token</th>
                                <th>Achete</th>
                                <th>Vendu</th>
                                <th>PnL Realise</th>
                                <th>PnL Non-Realise</th>
                                <th>Status</th>
                            </tr>
                        </thead>
                        <tbody>`;

                data.history.forEach(h => {
                    const status = h.is_holding ? '<span class="badge badge-hold">HOLD</span>' : '<span class="badge badge-sold">SOLD</span>';
                    const early = h.is_early_buyer ? '<span class="badge badge-early">EARLY</span>' : '';
                    html += `<tr>
                        <td>${h.token_symbol} ${early}</td>
                        <td>${(h.total_spent_sol || 0).toFixed(4)} SOL</td>
                        <td>${(h.total_received_sol || 0).toFixed(4)} SOL</td>
                        <td class="${h.pnl_sol >= 0 ? 'positive' : 'negative'}">${(h.pnl_sol || 0).toFixed(4)} SOL</td>
                        <td class="${(h.unrealized_pnl_sol || 0) >= 0 ? 'positive' : 'neutral'}">${(h.unrealized_pnl_sol || 0).toFixed(4)} SOL</td>
                        <td>${status}</td>
                    </tr>`;
                });

                html += '</tbody></table>';
                document.getElementById('modal-body').innerHTML = html;
            } catch (e) {
                document.getElementById('modal-body').innerHTML = '<div class="loading">Erreur de chargement</div>';
            }
        }

        async function showTokenDetail(address) {
            document.getElementById('modal-title').textContent = 'Traders du Token: ' + address.slice(0,16) + '...';
            document.getElementById('modal-body').innerHTML = '<div class="loading">Chargement des traders et analyse de manipulation...</div>';
            document.getElementById('modal').classList.add('active');

            try {
                // Charger les données en parallèle
                const [tradersRes, manipRes] = await Promise.all([
                    fetch('/api/token/' + address),
                    fetch('/api/manipulation/' + address)
                ]);

                const data = await tradersRes.json();
                const manipData = await manipRes.json();

                // Afficher le score de manipulation
                let manipHtml = '';
                if (manipData && !manipData.error) {
                    const riskClass = manipData.risk_level.toLowerCase();
                    const riskColors = {
                        'safe': '#00ff88',
                        'low': '#88ff88',
                        'medium': '#ffd700',
                        'high': '#ff8844',
                        'critical': '#ff4444'
                    };
                    const riskColor = riskColors[riskClass] || '#888';

                    manipHtml = `
                        <div class="risk-meter">
                            <div>
                                <strong style="color:${riskColor}">RISK: ${manipData.risk_level}</strong>
                                <div style="font-size:0.9em;color:#888">Score: ${manipData.total_score}/100</div>
                            </div>
                            <div class="risk-bar">
                                <div class="risk-fill ${riskClass}" style="width:${manipData.total_score}%"></div>
                            </div>
                        </div>
                        <div class="manipulation-details">
                            <div class="manipulation-item">
                                <div class="value" style="color:${manipData.timing_cluster_score > 50 ? '#ff4444' : '#00ff88'}">${manipData.timing_cluster_score}%</div>
                                <div class="label">Timing Clusters</div>
                            </div>
                            <div class="manipulation-item">
                                <div class="value" style="color:${manipData.bundle_score > 50 ? '#ff4444' : '#00ff88'}">${manipData.bundle_score}%</div>
                                <div class="label">Bundles</div>
                            </div>
                            <div class="manipulation-item">
                                <div class="value" style="color:${manipData.uniform_amount_score > 50 ? '#ff4444' : '#00ff88'}">${manipData.uniform_amount_score}%</div>
                                <div class="label">Uniform Amounts</div>
                            </div>
                            <div class="manipulation-item">
                                <div class="value">${manipData.gini_coefficient.toFixed(3)}</div>
                                <div class="label">Gini Coef</div>
                            </div>
                            <div class="manipulation-item">
                                <div class="value">${manipData.bundles_detected}</div>
                                <div class="label">Bundles Found</div>
                            </div>
                            <div class="manipulation-item">
                                <div class="value">${manipData.suspicious_wallets_count}</div>
                                <div class="label">Suspect Wallets</div>
                            </div>
                        </div>
                    `;
                } else {
                    manipHtml = '<div style="color:#888;padding:10px">Analyse de manipulation non disponible</div>';
                }

                let html = `
                    ${manipHtml}
                    <p style="margin:15px 0">
                        <button class="btn" onclick="copyAddress('${address}')">Copier Adresse Token</button>
                        <button class="btn btn-secondary" onclick="analyzeManipulation('${address}')">Re-analyser Manipulation</button>
                    </p>
                    <table>
                        <thead>
                            <tr>
                                <th>#</th>
                                <th>Trader</th>
                                <th>Depense (SOL)</th>
                                <th>Recu (SOL)</th>
                                <th>PnL Total</th>
                                <th>Status</th>
                            </tr>
                        </thead>
                        <tbody>`;

                data.traders.forEach((t, i) => {
                    const totalPnl = (t.pnl_sol || 0) + (t.unrealized_pnl_sol || 0);
                    const status = t.is_holding ? '<span class="badge badge-hold">HOLD</span>' : '<span class="badge badge-sold">SOLD</span>';
                    const early = t.is_early ? '<span class="badge badge-early">EARLY</span>' : '';
                    html += `<tr>
                        <td>${i + 1}</td>
                        <td>
                            <span class="address" onclick="showTraderDetail('${t.address}')">${t.address.slice(0,16)}...</span>
                            ${early}
                            <button class="copy-btn" onclick="copyAddress('${t.address}')">Copy</button>
                        </td>
                        <td>${(t.spent_sol || 0).toFixed(4)}</td>
                        <td>${(t.received_sol || 0).toFixed(4)}</td>
                        <td class="${totalPnl >= 0 ? 'positive' : 'negative'}">${totalPnl.toFixed(4)} SOL</td>
                        <td>${status}</td>
                    </tr>`;
                });

                html += '</tbody></table>';
                document.getElementById('modal-body').innerHTML = html;
            } catch (e) {
                document.getElementById('modal-body').innerHTML = '<div class="loading">Erreur de chargement</div>';
            }
        }

        function closeModal() {
            document.getElementById('modal').classList.remove('active');
        }

        async function addToWatchlist(address) {
            const label = prompt('Label (optionnel):', '');
            try {
                await fetch('/api/watchlist/add', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ address, label: label || '' })
                });
                alert('Ajoute a la watchlist!');
                loadData();
            } catch (e) {
                alert('Erreur');
            }
        }

        async function removeFromWatchlist(address) {
            if (!confirm('Retirer de la watchlist?')) return;
            try {
                await fetch('/api/watchlist/remove', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ address })
                });
                loadData();
                closeModal();
            } catch (e) {
                alert('Erreur');
            }
        }

        function copyAddress(address) {
            navigator.clipboard.writeText(address);
            const btn = event.target;
            const original = btn.textContent;
            btn.textContent = 'OK!';
            setTimeout(() => btn.textContent = original, 1000);
        }

        function exportCSV(table) {
            window.open('/api/export/' + table, '_blank');
        }

        async function analyzeManipulation(tokenAddress) {
            const btn = event.target;
            btn.disabled = true;
            btn.textContent = 'Analyse...';

            try {
                const res = await fetch('/api/manipulation/' + tokenAddress);
                const data = await res.json();

                if (data && !data.error) {
                    alert('Score de manipulation: ' + data.total_score + '/100 (' + data.risk_level + ')');
                    // Recharger le modal
                    showTokenDetail(tokenAddress);
                } else {
                    alert('Erreur: ' + (data.error || 'Analyse impossible'));
                }
            } catch (e) {
                alert('Erreur: ' + e.message);
            } finally {
                btn.disabled = false;
                btn.textContent = 'Re-analyser Manipulation';
            }
        }

        function toggleAutoRefresh() {
            autoRefreshEnabled = !autoRefreshEnabled;
            const btn = document.getElementById('auto-refresh-btn');
            const indicator = document.getElementById('refresh-indicator');

            if (autoRefreshEnabled) {
                const interval = parseInt(document.getElementById('refresh-interval').value) * 1000;
                autoRefreshInterval = setInterval(() => {
                    loadStats();
                    loadData();
                }, interval);
                btn.textContent = 'Desactiver';
                btn.classList.remove('btn-secondary');
                btn.classList.add('btn-success');
                indicator.style.display = 'inline-block';
            } else {
                clearInterval(autoRefreshInterval);
                btn.textContent = 'Activer';
                btn.classList.remove('btn-success');
                btn.classList.add('btn-secondary');
                indicator.style.display = 'none';
            }
        }

        // Close modal on escape
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') closeModal();
        });

        // Debug console functions
        let debugLogs = [];
        let debugExpanded = false;

        function toggleDebugConsole() {
            const console = document.getElementById('debug-console');
            const icon = document.getElementById('debug-toggle-icon');
            debugExpanded = !debugExpanded;
            if (debugExpanded) {
                console.classList.remove('collapsed');
                console.classList.add('expanded');
                icon.textContent = '▼';
                scrollDebugToBottom();
            } else {
                console.classList.remove('expanded');
                console.classList.add('collapsed');
                icon.textContent = '▲';
            }
        }

        function updateDebugConsole(logs, status) {
            const body = document.getElementById('debug-body');
            const indicator = document.getElementById('debug-status-indicator');
            const statusText = document.getElementById('debug-status-text');

            // Update status indicator
            indicator.className = 'debug-status';
            if (status.running) {
                indicator.classList.add('running');
                statusText.textContent = '- Analyse en cours...';
            } else if (status.error) {
                indicator.classList.add('error');
                statusText.textContent = '- Erreur';
            } else if (status.completed) {
                indicator.classList.add('success');
                statusText.textContent = '- Termine';
            } else {
                statusText.textContent = '';
            }

            // Only update if logs changed
            if (JSON.stringify(logs) !== JSON.stringify(debugLogs)) {
                debugLogs = logs;
                body.innerHTML = logs.map(line => {
                    let lineClass = 'debug-line';
                    if (line.startsWith('[START]')) lineClass += ' start';
                    else if (line.startsWith('[OK]') || line.includes('✓') || line.includes('✅')) lineClass += ' info';
                    else if (line.startsWith('[ERROR]') || line.includes('❌') || line.includes('Erreur')) lineClass += ' error';
                    else if (line.includes('⚠') || line.includes('WARNING')) lineClass += ' warn';
                    return '<div class="' + lineClass + '">' + escapeHtml(line) + '</div>';
                }).join('');
                scrollDebugToBottom();
            }
        }

        function scrollDebugToBottom() {
            const body = document.getElementById('debug-body');
            body.scrollTop = body.scrollHeight;
        }

        function clearDebugLogs() {
            debugLogs = [];
            document.getElementById('debug-body').innerHTML = '<div class="debug-line">Console effacee.</div>';
        }

        function copyDebugLogs() {
            const text = debugLogs.join('\\n');
            navigator.clipboard.writeText(text);
            alert('Logs copies dans le presse-papier!');
        }

        function escapeHtml(text) {
            const div = document.createElement('div');
            div.textContent = text;
            return div.innerHTML;
        }

        // Analyse functions
        let analysisCheckInterval = null;

        async function startAnalysis() {
            const tokenInput = document.getElementById('token-input');
            const token = tokenInput.value.trim();

            if (!token) {
                alert('Veuillez entrer une adresse de token');
                return;
            }

            // Valider le format (adresse Solana = 32-44 caractères)
            if (token.length < 32 || token.length > 50) {
                alert('Adresse de token invalide');
                return;
            }

            const btn = document.getElementById('analyze-btn');
            const statusDiv = document.getElementById('analyze-status');
            const statusText = document.getElementById('status-text');

            btn.disabled = true;
            btn.textContent = 'Analyse en cours...';
            statusDiv.style.display = 'block';
            statusText.innerHTML = '<span class="status-running">Demarrage...</span><div class="progress-bar"><div class="progress-bar-fill"></div></div>';

            try {
                const res = await fetch('/api/analyze', {
                    method: 'POST',
                    headers: { 'Content-Type': 'application/json' },
                    body: JSON.stringify({ token })
                });
                const data = await res.json();

                if (data.success) {
                    // Commencer à vérifier le status
                    analysisCheckInterval = setInterval(checkAnalysisStatus, 1000);
                } else {
                    statusText.innerHTML = '<span class="status-error">' + data.message + '</span>';
                    btn.disabled = false;
                    btn.textContent = 'Analyser';
                }
            } catch (e) {
                statusText.innerHTML = '<span class="status-error">Erreur de connexion</span>';
                btn.disabled = false;
                btn.textContent = 'Analyser';
            }
        }

        async function checkAnalysisStatus() {
            try {
                const res = await fetch('/api/analyze/status');
                const status = await res.json();

                const statusText = document.getElementById('status-text');
                const btn = document.getElementById('analyze-btn');

                // Update debug console
                updateDebugConsole(status.logs || [], status);

                // Auto-expand debug console when analysis starts
                if (status.running && !debugExpanded) {
                    toggleDebugConsole();
                }

                if (status.running) {
                    // Afficher le progress
                    let progress = status.progress || 'En cours...';
                    // Tronquer si trop long
                    if (progress.length > 60) progress = progress.slice(0, 60) + '...';
                    statusText.innerHTML = '<span class="status-running">' + progress + '</span><div class="progress-bar"><div class="progress-bar-fill"></div></div>';
                } else {
                    // Analyse terminée
                    clearInterval(analysisCheckInterval);
                    btn.disabled = false;
                    btn.textContent = 'Analyser';

                    if (status.error) {
                        statusText.innerHTML = '<span class="status-error">Erreur: ' + status.error + '</span>';
                    } else if (status.completed) {
                        statusText.innerHTML = '<span class="status-success">Analyse terminee! Rechargement...</span>';
                        // Recharger les données
                        setTimeout(() => {
                            loadStats();
                            loadData();
                            document.getElementById('token-input').value = '';
                            setTimeout(() => {
                                document.getElementById('analyze-status').style.display = 'none';
                            }, 3000);
                        }, 1000);
                    }
                }
            } catch (e) {
                console.error('Error checking status:', e);
            }
        }

        // Enter key pour lancer l'analyse
        document.addEventListener('DOMContentLoaded', () => {
            document.getElementById('token-input').addEventListener('keypress', (e) => {
                if (e.key === 'Enter') startAnalysis();
            });
        });

        // Init
        document.getElementById('refresh-indicator').style.display = 'none';
        loadStats();
        loadData();
    </script>
</body>
</html>'''

        self.send_response(200)
        self.send_header('Content-Type', 'text/html')
        self.end_headers()
        self.wfile.write(html.encode())


def run_dashboard(port: int = 8080):
    """Lance le serveur dashboard."""
    server = HTTPServer(('localhost', port), DashboardHandler)
    print(f"\n{'='*60}")
    print(f"Dashboard v2.0 demarre sur http://localhost:{port}")
    print(f"{'='*60}")
    print("Appuyez sur Ctrl+C pour arreter\n")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nDashboard arrete.")
        server.shutdown()


if __name__ == '__main__':
    import sys
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8080
    run_dashboard(port)
