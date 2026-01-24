#!/usr/bin/env python3
"""
Database Manager pour Solscan Analyzer - Version 2.0
- Support PnL non réalisé
- Prix des tokens
- Historique des analyses
"""

import sqlite3
from datetime import datetime
from typing import Optional
from dataclasses import dataclass


@dataclass
class Token:
    address: str
    name: str = ""
    symbol: str = ""
    decimals: int = 6
    first_analyzed: str = ""
    last_analyzed: str = ""
    total_transactions: int = 0
    total_wallets: int = 0
    total_holders: int = 0
    current_price_sol: float = 0
    current_price_usd: float = 0


@dataclass
class Trader:
    address: str
    total_tokens_analyzed: int = 0
    total_profitable_trades: int = 0
    total_pnl_sol: float = 0.0
    total_unrealized_pnl_sol: float = 0.0
    win_rate: float = 0.0
    avg_roi_percent: float = 0.0
    first_seen: str = ""
    last_seen: str = ""
    tags: str = ""


class Database:
    """Gestionnaire de base de données SQLite."""

    def __init__(self, db_path: str = "solscan_data.db"):
        self.db_path = db_path
        self._init_db()

    def _init_db(self):
        """Crée toutes les tables nécessaires."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Table des tokens analysés
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS tokens (
                address TEXT PRIMARY KEY,
                name TEXT DEFAULT '',
                symbol TEXT DEFAULT '',
                decimals INTEGER DEFAULT 6,
                first_analyzed TEXT,
                last_analyzed TEXT,
                total_transactions INTEGER DEFAULT 0,
                total_wallets INTEGER DEFAULT 0,
                total_holders INTEGER DEFAULT 0,
                current_price_sol REAL DEFAULT 0,
                current_price_usd REAL DEFAULT 0
            )
        ''')

        # Table des traders (wallets)
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS traders (
                address TEXT PRIMARY KEY,
                total_tokens_analyzed INTEGER DEFAULT 0,
                total_profitable_trades INTEGER DEFAULT 0,
                total_pnl_sol REAL DEFAULT 0,
                total_unrealized_pnl_sol REAL DEFAULT 0,
                win_rate REAL DEFAULT 0,
                avg_roi_percent REAL DEFAULT 0,
                first_seen TEXT,
                last_seen TEXT,
                tags TEXT DEFAULT ''
            )
        ''')

        # Table des performances par token/trader
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS trader_token_stats (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trader_address TEXT NOT NULL,
                token_address TEXT NOT NULL,
                analysis_date TEXT,
                total_bought REAL DEFAULT 0,
                total_sold REAL DEFAULT 0,
                total_spent_sol REAL DEFAULT 0,
                total_received_sol REAL DEFAULT 0,
                realized_pnl_sol REAL DEFAULT 0,
                realized_pnl_percent REAL DEFAULT 0,
                unrealized_pnl_sol REAL DEFAULT 0,
                current_holdings REAL DEFAULT 0,
                is_early_buyer INTEGER DEFAULT 0,
                is_holding INTEGER DEFAULT 0,
                first_buy_time TEXT,
                buy_count INTEGER DEFAULT 0,
                sell_count INTEGER DEFAULT 0,
                UNIQUE(trader_address, token_address),
                FOREIGN KEY (trader_address) REFERENCES traders(address),
                FOREIGN KEY (token_address) REFERENCES tokens(address)
            )
        ''')

        # Table pour les alertes
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS alerts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                trader_address TEXT NOT NULL,
                token_address TEXT NOT NULL,
                alert_type TEXT NOT NULL,
                message TEXT,
                created_at TEXT,
                sent INTEGER DEFAULT 0,
                FOREIGN KEY (trader_address) REFERENCES traders(address),
                FOREIGN KEY (token_address) REFERENCES tokens(address)
            )
        ''')

        # Table watchlist
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS watchlist (
                address TEXT PRIMARY KEY,
                label TEXT DEFAULT '',
                added_at TEXT,
                notify_on_buy INTEGER DEFAULT 1,
                notify_on_sell INTEGER DEFAULT 1
            )
        ''')

        # Index pour accélérer les requêtes
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trader_pnl ON traders(total_pnl_sol DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trader_winrate ON traders(win_rate DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_stats_token ON trader_token_stats(token_address)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_stats_trader ON trader_token_stats(trader_address)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_stats_early ON trader_token_stats(is_early_buyer)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_alerts_trader ON alerts(trader_address)')

        # Nouveaux index pour optimisation v3.0
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_tokens_last_analyzed ON tokens(last_analyzed DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_watchlist_added ON watchlist(added_at DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_alerts_sent_created ON alerts(sent, created_at DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_stats_token_pnl ON trader_token_stats(token_address, realized_pnl_sol DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_trader_total_pnl ON traders(total_pnl_sol DESC, total_unrealized_pnl_sol DESC)')

        # Migration: ajouter les nouvelles colonnes si elles n'existent pas
        try:
            cursor.execute('ALTER TABLE tokens ADD COLUMN current_price_sol REAL DEFAULT 0')
        except:
            pass
        try:
            cursor.execute('ALTER TABLE tokens ADD COLUMN current_price_usd REAL DEFAULT 0')
        except:
            pass
        try:
            cursor.execute('ALTER TABLE traders ADD COLUMN total_unrealized_pnl_sol REAL DEFAULT 0')
        except:
            pass
        try:
            cursor.execute('ALTER TABLE trader_token_stats ADD COLUMN unrealized_pnl_sol REAL DEFAULT 0')
        except:
            pass

        conn.commit()
        conn.close()

    def save_token(self, token_address: str, name: str = "", symbol: str = "",
                   total_transactions: int = 0, total_wallets: int = 0, total_holders: int = 0,
                   current_price_sol: float = 0, current_price_usd: float = 0):
        """Sauvegarde ou met à jour un token."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        now = datetime.now().isoformat()

        cursor.execute('''
            INSERT INTO tokens (address, name, symbol, first_analyzed, last_analyzed,
                               total_transactions, total_wallets, total_holders,
                               current_price_sol, current_price_usd)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address) DO UPDATE SET
                name = COALESCE(NULLIF(?, ''), name),
                symbol = COALESCE(NULLIF(?, ''), symbol),
                last_analyzed = ?,
                total_transactions = ?,
                total_wallets = ?,
                total_holders = ?,
                current_price_sol = ?,
                current_price_usd = ?
        ''', (token_address, name, symbol, now, now, total_transactions, total_wallets, total_holders,
              current_price_sol, current_price_usd,
              name, symbol, now, total_transactions, total_wallets, total_holders,
              current_price_sol, current_price_usd))

        conn.commit()
        conn.close()

    def save_trader_stats(self, trader_address: str, token_address: str,
                          total_bought: float, total_sold: float,
                          total_spent_sol: float, total_received_sol: float,
                          realized_pnl_sol: float, realized_pnl_percent: float,
                          current_holdings: float, is_early_buyer: bool,
                          is_holding: bool, first_buy_time: str,
                          buy_count: int, sell_count: int,
                          unrealized_pnl_sol: float = 0):
        """Sauvegarde les stats d'un trader pour un token."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        now = datetime.now().isoformat()

        # Sauvegarder les stats token/trader
        cursor.execute('''
            INSERT INTO trader_token_stats
            (trader_address, token_address, analysis_date, total_bought, total_sold,
             total_spent_sol, total_received_sol, realized_pnl_sol, realized_pnl_percent,
             unrealized_pnl_sol, current_holdings, is_early_buyer, is_holding, first_buy_time,
             buy_count, sell_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(trader_address, token_address) DO UPDATE SET
                analysis_date = ?,
                total_bought = ?,
                total_sold = ?,
                total_spent_sol = ?,
                total_received_sol = ?,
                realized_pnl_sol = ?,
                realized_pnl_percent = ?,
                unrealized_pnl_sol = ?,
                current_holdings = ?,
                is_early_buyer = ?,
                is_holding = ?,
                first_buy_time = ?,
                buy_count = ?,
                sell_count = ?
        ''', (trader_address, token_address, now, total_bought, total_sold,
              total_spent_sol, total_received_sol, realized_pnl_sol, realized_pnl_percent,
              unrealized_pnl_sol, current_holdings, 1 if is_early_buyer else 0, 1 if is_holding else 0,
              first_buy_time, buy_count, sell_count,
              now, total_bought, total_sold, total_spent_sol, total_received_sol,
              realized_pnl_sol, realized_pnl_percent, unrealized_pnl_sol, current_holdings,
              1 if is_early_buyer else 0, 1 if is_holding else 0, first_buy_time,
              buy_count, sell_count))

        # Calculer les agrégats une seule fois (optimisé v3.0)
        cursor.execute('''
            SELECT
                COUNT(DISTINCT token_address) as total_tokens,
                SUM(CASE WHEN realized_pnl_sol > 0 THEN 1 ELSE 0 END) as profitable_trades,
                COALESCE(SUM(realized_pnl_sol), 0) as total_pnl,
                COALESCE(SUM(unrealized_pnl_sol), 0) as total_unrealized,
                CAST(SUM(CASE WHEN realized_pnl_sol > 0 THEN 1 ELSE 0 END) AS REAL) /
                    NULLIF(COUNT(*), 0) * 100 as win_rate,
                AVG(CASE WHEN realized_pnl_percent != 0 THEN realized_pnl_percent ELSE NULL END) as avg_roi
            FROM trader_token_stats
            WHERE trader_address = ?
        ''', (trader_address,))

        agg = cursor.fetchone()

        # Mettre à jour les stats globales du trader avec les valeurs pré-calculées
        cursor.execute('''
            INSERT INTO traders (address, total_tokens_analyzed, total_profitable_trades,
                                total_pnl_sol, total_unrealized_pnl_sol, win_rate, avg_roi_percent,
                                first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(address) DO UPDATE SET
                total_tokens_analyzed = ?,
                total_profitable_trades = ?,
                total_pnl_sol = ?,
                total_unrealized_pnl_sol = ?,
                win_rate = ?,
                avg_roi_percent = ?,
                last_seen = ?
        ''', (trader_address, agg[0], agg[1], agg[2], agg[3], agg[4] or 0, agg[5] or 0, now, now,
              agg[0], agg[1], agg[2], agg[3], agg[4] or 0, agg[5] or 0, now))

        conn.commit()
        conn.close()

    def get_top_traders(self, limit: int = 50, min_tokens: int = 1) -> list[dict]:
        """Récupère les meilleurs traders."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT address, total_tokens_analyzed, total_profitable_trades,
                   total_pnl_sol, total_unrealized_pnl_sol, win_rate, avg_roi_percent,
                   first_seen, last_seen
            FROM traders
            WHERE total_tokens_analyzed >= ?
            ORDER BY (total_pnl_sol + COALESCE(total_unrealized_pnl_sol, 0)) DESC
            LIMIT ?
        ''', (min_tokens, limit))

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'tokens_analyzed': row[1],
                'profitable_trades': row[2],
                'total_pnl_sol': row[3],
                'total_unrealized_pnl_sol': row[4] or 0,
                'win_rate': row[5] or 0,
                'avg_roi': row[6] or 0,
                'first_seen': row[7],
                'last_seen': row[8]
            })

        conn.close()
        return results

    def get_recurring_traders(self, min_appearances: int = 2) -> list[dict]:
        """Trouve les traders qui apparaissent dans plusieurs tokens."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT t.address, t.total_tokens_analyzed, t.total_profitable_trades,
                   t.total_pnl_sol, t.total_unrealized_pnl_sol, t.win_rate, t.avg_roi_percent,
                   GROUP_CONCAT(DISTINCT ts.token_address) as tokens
            FROM traders t
            LEFT JOIN trader_token_stats ts ON t.address = ts.trader_address
            WHERE t.total_tokens_analyzed >= ?
            GROUP BY t.address
            ORDER BY t.total_profitable_trades DESC, t.total_pnl_sol DESC
            LIMIT 100
        ''', (min_appearances,))

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'tokens_analyzed': row[1],
                'profitable_trades': row[2],
                'total_pnl_sol': row[3],
                'total_unrealized_pnl_sol': row[4] or 0,
                'win_rate': row[5] or 0,
                'avg_roi': row[6] or 0,
                'tokens': (row[7] or '').split(',')
            })

        conn.close()
        return results

    def get_all_tokens(self) -> list[dict]:
        """Récupère tous les tokens analysés."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT address, name, symbol, first_analyzed, last_analyzed,
                   total_transactions, total_wallets, total_holders,
                   current_price_sol, current_price_usd
            FROM tokens
            ORDER BY last_analyzed DESC
        ''')

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'name': row[1],
                'symbol': row[2],
                'first_analyzed': row[3],
                'last_analyzed': row[4],
                'total_transactions': row[5],
                'total_wallets': row[6],
                'total_holders': row[7],
                'current_price_sol': row[8] or 0,
                'current_price_usd': row[9] or 0
            })

        conn.close()
        return results

    def get_trader_history(self, trader_address: str) -> list[dict]:
        """Récupère l'historique d'un trader sur tous les tokens."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT ts.token_address, t.name, t.symbol, ts.analysis_date,
                   ts.total_bought, ts.total_sold, ts.total_spent_sol, ts.total_received_sol,
                   ts.realized_pnl_sol, ts.realized_pnl_percent, ts.unrealized_pnl_sol,
                   ts.is_holding, ts.is_early_buyer, ts.first_buy_time,
                   ts.current_holdings, t.current_price_sol
            FROM trader_token_stats ts
            LEFT JOIN tokens t ON ts.token_address = t.address
            WHERE ts.trader_address = ?
            ORDER BY ts.analysis_date DESC
        ''', (trader_address,))

        results = []
        for row in cursor.fetchall():
            results.append({
                'token_address': row[0],
                'token_name': row[1] or 'Unknown',
                'token_symbol': row[2] or '???',
                'analysis_date': row[3],
                'total_bought': row[4],
                'total_sold': row[5],
                'total_spent_sol': row[6],
                'total_received_sol': row[7],
                'pnl_sol': row[8],
                'pnl_percent': row[9],
                'unrealized_pnl_sol': row[10] or 0,
                'is_holding': bool(row[11]),
                'is_early_buyer': bool(row[12]),
                'first_buy_time': row[13],
                'current_holdings': row[14],
                'current_price_sol': row[15] or 0
            })

        conn.close()
        return results

    def get_token_traders(self, token_address: str, limit: int = 50) -> list[dict]:
        """Récupère les traders d'un token spécifique."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT trader_address, total_bought, total_sold, total_spent_sol,
                   total_received_sol, realized_pnl_sol, realized_pnl_percent,
                   unrealized_pnl_sol, current_holdings, is_early_buyer, is_holding,
                   first_buy_time, buy_count, sell_count
            FROM trader_token_stats
            WHERE token_address = ?
            ORDER BY (realized_pnl_sol + COALESCE(unrealized_pnl_sol, 0)) DESC
            LIMIT ?
        ''', (token_address, limit))

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'total_bought': row[1],
                'total_sold': row[2],
                'spent_sol': row[3],
                'received_sol': row[4],
                'pnl_sol': row[5],
                'pnl_percent': row[6],
                'unrealized_pnl_sol': row[7] or 0,
                'holdings': row[8],
                'is_early': bool(row[9]),
                'is_holding': bool(row[10]),
                'first_buy': row[11],
                'buys': row[12],
                'sells': row[13]
            })

        conn.close()
        return results

    def get_early_buyers(self, token_address: str = None, limit: int = 50) -> list[dict]:
        """Récupère les early buyers (optionnellement filtrés par token)."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        if token_address:
            cursor.execute('''
                SELECT ts.trader_address, ts.token_address, t.name, t.symbol,
                       ts.total_bought, ts.total_spent_sol, ts.realized_pnl_sol,
                       ts.unrealized_pnl_sol, ts.is_holding, ts.first_buy_time
                FROM trader_token_stats ts
                LEFT JOIN tokens t ON ts.token_address = t.address
                WHERE ts.is_early_buyer = 1 AND ts.token_address = ?
                ORDER BY (ts.realized_pnl_sol + COALESCE(ts.unrealized_pnl_sol, 0)) DESC
                LIMIT ?
            ''', (token_address, limit))
        else:
            cursor.execute('''
                SELECT ts.trader_address, ts.token_address, t.name, t.symbol,
                       ts.total_bought, ts.total_spent_sol, ts.realized_pnl_sol,
                       ts.unrealized_pnl_sol, ts.is_holding, ts.first_buy_time
                FROM trader_token_stats ts
                LEFT JOIN tokens t ON ts.token_address = t.address
                WHERE ts.is_early_buyer = 1
                ORDER BY (ts.realized_pnl_sol + COALESCE(ts.unrealized_pnl_sol, 0)) DESC
                LIMIT ?
            ''', (limit,))

        results = []
        for row in cursor.fetchall():
            results.append({
                'trader_address': row[0],
                'token_address': row[1],
                'token_name': row[2] or 'Unknown',
                'token_symbol': row[3] or '???',
                'total_bought': row[4],
                'spent_sol': row[5],
                'pnl_sol': row[6],
                'unrealized_pnl_sol': row[7] or 0,
                'is_holding': bool(row[8]),
                'first_buy': row[9]
            })

        conn.close()
        return results

    def get_stats(self) -> dict:
        """Récupère des statistiques globales (optimisé: 1 requête au lieu de 8)."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Requête unique combinant toutes les statistiques
        cursor.execute('''
            SELECT
                (SELECT COUNT(*) FROM tokens) as total_tokens,
                (SELECT COUNT(*) FROM traders) as total_traders,
                (SELECT COUNT(*) FROM traders WHERE total_tokens_analyzed >= 2) as recurring_traders,
                (SELECT COALESCE(SUM(total_pnl_sol), 0) FROM traders WHERE total_pnl_sol > 0) as total_profit,
                (SELECT COALESCE(SUM(total_unrealized_pnl_sol), 0) FROM traders WHERE total_unrealized_pnl_sol > 0) as unrealized_profit,
                (SELECT COALESCE(AVG(win_rate), 0) FROM traders WHERE total_tokens_analyzed >= 2) as avg_winrate,
                (SELECT COUNT(*) FROM trader_token_stats WHERE is_early_buyer = 1) as early_buyers
        ''')

        row = cursor.fetchone()
        conn.close()

        return {
            'total_tokens': row[0],
            'total_traders': row[1],
            'recurring_traders': row[2],
            'total_profit_sol': row[3],
            'total_unrealized_profit_sol': row[4],
            'avg_win_rate': row[5],
            'total_early_buyers': row[6]
        }

    # Watchlist methods
    def add_to_watchlist(self, address: str, label: str = "") -> bool:
        """Ajoute une adresse à la watchlist."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        now = datetime.now().isoformat()

        try:
            cursor.execute('''
                INSERT INTO watchlist (address, label, added_at)
                VALUES (?, ?, ?)
                ON CONFLICT(address) DO UPDATE SET label = ?
            ''', (address, label, now, label))
            conn.commit()
            conn.close()
            return True
        except:
            conn.close()
            return False

    def remove_from_watchlist(self, address: str) -> bool:
        """Retire une adresse de la watchlist."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('DELETE FROM watchlist WHERE address = ?', (address,))
        conn.commit()
        affected = cursor.rowcount > 0
        conn.close()
        return affected

    def get_watchlist(self) -> list[dict]:
        """Récupère la watchlist."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT w.address, w.label, w.added_at,
                   t.total_pnl_sol, t.total_tokens_analyzed, t.win_rate
            FROM watchlist w
            LEFT JOIN traders t ON w.address = t.address
            ORDER BY w.added_at DESC
        ''')

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'label': row[1],
                'added_at': row[2],
                'total_pnl_sol': row[3] or 0,
                'tokens_analyzed': row[4] or 0,
                'win_rate': row[5] or 0
            })

        conn.close()
        return results

    def is_in_watchlist(self, address: str) -> bool:
        """Vérifie si une adresse est dans la watchlist."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('SELECT 1 FROM watchlist WHERE address = ?', (address,))
        result = cursor.fetchone() is not None
        conn.close()
        return result

    # Alert methods
    def create_alert(self, trader_address: str, token_address: str,
                     alert_type: str, message: str) -> int:
        """Crée une nouvelle alerte."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        now = datetime.now().isoformat()

        cursor.execute('''
            INSERT INTO alerts (trader_address, token_address, alert_type, message, created_at)
            VALUES (?, ?, ?, ?, ?)
        ''', (trader_address, token_address, alert_type, message, now))

        alert_id = cursor.lastrowid
        conn.commit()
        conn.close()
        return alert_id

    def get_pending_alerts(self) -> list[dict]:
        """Récupère les alertes non envoyées."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, trader_address, token_address, alert_type, message, created_at
            FROM alerts
            WHERE sent = 0
            ORDER BY created_at DESC
        ''')

        results = []
        for row in cursor.fetchall():
            results.append({
                'id': row[0],
                'trader_address': row[1],
                'token_address': row[2],
                'alert_type': row[3],
                'message': row[4],
                'created_at': row[5]
            })

        conn.close()
        return results

    def mark_alert_sent(self, alert_id: int):
        """Marque une alerte comme envoyée."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()
        cursor.execute('UPDATE alerts SET sent = 1 WHERE id = ?', (alert_id,))
        conn.commit()
        conn.close()

    def export_to_csv(self, table: str = "traders") -> str:
        """Exporte une table en CSV."""
        import csv
        import io

        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        if table == "traders":
            cursor.execute('''
                SELECT address, total_tokens_analyzed, total_profitable_trades,
                       total_pnl_sol, total_unrealized_pnl_sol, win_rate, avg_roi_percent,
                       first_seen, last_seen
                FROM traders
                ORDER BY total_pnl_sol DESC
            ''')
            headers = ['address', 'tokens_analyzed', 'profitable_trades', 'realized_pnl_sol',
                      'unrealized_pnl_sol', 'win_rate', 'avg_roi_percent', 'first_seen', 'last_seen']
        elif table == "tokens":
            cursor.execute('''
                SELECT address, name, symbol, total_transactions, total_wallets,
                       total_holders, current_price_sol, current_price_usd,
                       first_analyzed, last_analyzed
                FROM tokens
                ORDER BY last_analyzed DESC
            ''')
            headers = ['address', 'name', 'symbol', 'transactions', 'wallets',
                      'holders', 'price_sol', 'price_usd', 'first_analyzed', 'last_analyzed']
        else:
            conn.close()
            return ""

        output = io.StringIO()
        writer = csv.writer(output)
        writer.writerow(headers)
        writer.writerows(cursor.fetchall())

        conn.close()
        return output.getvalue()
