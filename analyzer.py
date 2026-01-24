#!/usr/bin/env python3
"""
Solscan Token Analyzer
Analyse les transactions d'un token pour identifier les early buyers profitables.
"""

import csv
import sqlite3
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from collections import defaultdict


@dataclass
class WalletStats:
    """Statistiques d'un wallet pour un token donné."""
    address: str
    total_bought: float = 0.0  # Tokens achetés via DEX
    total_sold: float = 0.0   # Tokens vendus via DEX
    total_spent_usd: float = 0.0  # USD dépensés pour acheter
    total_received_usd: float = 0.0  # USD reçus en vendant
    first_buy_time: datetime = None
    last_activity_time: datetime = None
    buy_count: int = 0
    sell_count: int = 0
    # Transferts P2P (pas via DEX)
    tokens_received_p2p: float = 0.0  # Reçus d'autres wallets
    tokens_sent_p2p: float = 0.0  # Envoyés à d'autres wallets
    p2p_sources: list = field(default_factory=list)  # Wallets qui ont envoyé

    @property
    def current_holdings(self) -> float:
        """Tokens actuellement détenus (via DEX uniquement)."""
        return self.total_bought - self.total_sold

    @property
    def total_holdings(self) -> float:
        """Tokens détenus incluant P2P."""
        return (self.total_bought + self.tokens_received_p2p) - (self.total_sold + self.tokens_sent_p2p)

    @property
    def is_potential_insider(self) -> bool:
        """Potentiel insider: vend sans avoir acheté via DEX (reçu via P2P)."""
        return self.total_bought == 0 and self.tokens_received_p2p > 0 and self.total_sold > 0

    @property
    def avg_buy_price(self) -> float:
        """Prix d'achat moyen par token."""
        if self.total_bought == 0:
            return 0
        return self.total_spent_usd / self.total_bought

    @property
    def realized_pnl(self) -> float:
        """Profit/perte réalisé (tokens vendus)."""
        if self.total_sold == 0:
            return 0
        avg_cost = self.avg_buy_price * self.total_sold
        return self.total_received_usd - avg_cost

    @property
    def realized_pnl_percent(self) -> float:
        """% de profit réalisé."""
        if self.total_sold == 0 or self.avg_buy_price == 0:
            return 0
        cost_basis = self.avg_buy_price * self.total_sold
        if cost_basis == 0:
            return 0
        return (self.realized_pnl / cost_basis) * 100

    def unrealized_pnl(self, current_price: float) -> float:
        """Profit/perte non-réalisé (tokens détenus)."""
        if self.current_holdings <= 0:
            return 0
        current_value = self.current_holdings * current_price
        cost_basis = self.avg_buy_price * self.current_holdings
        return current_value - cost_basis

    def total_pnl(self, current_price: float) -> float:
        """Profit/perte total."""
        return self.realized_pnl + self.unrealized_pnl(current_price)

    def is_early_buyer(self, threshold_seconds: int = 300) -> bool:
        """Est-ce un early buyer (acheté dans les X premières secondes) ?"""
        return self.first_buy_time is not None

    def is_holding(self) -> bool:
        """Détient encore des tokens ?"""
        return self.current_holdings > 0


class TokenAnalyzer:
    """Analyseur de transactions de token Solana."""

    # Adresses connues de pools/DEX à ignorer
    KNOWN_POOLS = {
        'BMABLBrnycGWBpGxMTKsKp75C7LgtCFpVkMhKZ84q5nw',  # Raydium pool
    }

    def __init__(self, db_path: str = "traders.db"):
        self.db_path = db_path
        self.wallets: dict[str, WalletStats] = {}
        self.token_address: str = None
        self.first_transaction_time: datetime = None
        self._init_db()

    def _init_db(self):
        """Initialise la base de données SQLite."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        # Table des traders identifiés
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS traders (
                address TEXT PRIMARY KEY,
                total_tokens_analyzed INTEGER DEFAULT 0,
                total_profitable_trades INTEGER DEFAULT 0,
                total_pnl_usd REAL DEFAULT 0,
                avg_roi_percent REAL DEFAULT 0,
                first_seen TEXT,
                last_seen TEXT,
                tags TEXT DEFAULT ''
            )
        ''')

        # Table des analyses par token
        cursor.execute('''
            CREATE TABLE IF NOT EXISTS token_analyses (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                token_address TEXT,
                trader_address TEXT,
                analysis_date TEXT,
                total_bought REAL,
                total_sold REAL,
                total_spent_usd REAL,
                total_received_usd REAL,
                realized_pnl REAL,
                realized_pnl_percent REAL,
                is_early_buyer INTEGER,
                is_holding INTEGER,
                first_buy_time TEXT,
                UNIQUE(token_address, trader_address)
            )
        ''')

        conn.commit()
        conn.close()

    def load_csv(self, csv_path: str) -> int:
        """
        Charge et analyse un fichier CSV de Solscan.
        Retourne le nombre de transactions traitées.
        """
        self.wallets = {}
        transactions = []

        with open(csv_path, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                transactions.append(row)

        if not transactions:
            return 0

        # Extraire l'adresse du token
        self.token_address = transactions[0].get('Token Address', '').strip()

        # Trier par temps (plus ancien en premier)
        transactions.sort(key=lambda x: int(x.get('Block Time', 0)))

        # Trouver le premier achat (pas depuis une pool)
        for tx in transactions:
            from_addr = tx.get('From', '').strip()
            if from_addr in self.KNOWN_POOLS:
                time_str = tx.get('Human Time', '')
                if time_str:
                    self.first_transaction_time = datetime.fromisoformat(
                        time_str.replace('Z', '+00:00')
                    )
                break

        # Analyser chaque transaction
        for tx in transactions:
            self._process_transaction(tx)

        return len(transactions)

    def _process_transaction(self, tx: dict):
        """Traite une transaction individuelle."""
        from_addr = tx.get('From', '').strip()
        to_addr = tx.get('To', '').strip()

        # Ignorer les transactions internes aux pools
        if from_addr in self.KNOWN_POOLS and to_addr in self.KNOWN_POOLS:
            return

        try:
            amount = float(tx.get('Amount', 0)) / 1e6  # 6 décimales
            value_usd = float(tx.get('Value', 0))
            time_str = tx.get('Human Time', '')
            tx_time = None
            if time_str:
                tx_time = datetime.fromisoformat(time_str.replace('Z', '+00:00'))
        except (ValueError, TypeError):
            return

        # Achat = réception depuis une pool
        if from_addr in self.KNOWN_POOLS:
            wallet = self._get_or_create_wallet(to_addr)
            wallet.total_bought += amount
            wallet.total_spent_usd += value_usd
            wallet.buy_count += 1
            if wallet.first_buy_time is None:
                wallet.first_buy_time = tx_time
            wallet.last_activity_time = tx_time

        # Vente = envoi vers une pool
        elif to_addr in self.KNOWN_POOLS:
            wallet = self._get_or_create_wallet(from_addr)
            wallet.total_sold += amount
            wallet.total_received_usd += value_usd
            wallet.sell_count += 1
            wallet.last_activity_time = tx_time

        # Transfer P2P - tracer les mouvements entre wallets
        else:
            # Sender
            sender = self._get_or_create_wallet(from_addr)
            sender.tokens_sent_p2p += amount
            sender.last_activity_time = tx_time

            # Receiver
            receiver = self._get_or_create_wallet(to_addr)
            receiver.tokens_received_p2p += amount
            receiver.p2p_sources.append(from_addr)
            if receiver.first_buy_time is None:
                receiver.first_buy_time = tx_time
            receiver.last_activity_time = tx_time

    def _get_or_create_wallet(self, address: str) -> WalletStats:
        """Récupère ou crée les stats d'un wallet."""
        if address not in self.wallets:
            self.wallets[address] = WalletStats(address=address)
        return self.wallets[address]

    def get_early_buyers(self, max_seconds: int = 300) -> list[WalletStats]:
        """
        Retourne les wallets qui ont acheté dans les X premières secondes.
        """
        if self.first_transaction_time is None:
            return list(self.wallets.values())

        early_buyers = []
        for wallet in self.wallets.values():
            if wallet.first_buy_time is None:
                continue
            delta = (wallet.first_buy_time - self.first_transaction_time).total_seconds()
            if delta <= max_seconds:
                early_buyers.append(wallet)

        return early_buyers

    def get_profitable_holders(self, min_roi_percent: float = 0) -> list[WalletStats]:
        """
        Retourne les wallets profitables qui hold encore.
        """
        return [
            w for w in self.wallets.values()
            if w.is_holding() and w.realized_pnl_percent >= min_roi_percent
        ]

    def get_top_traders(
        self,
        n: int = 10,
        sort_by: str = 'realized_pnl',
        only_holders: bool = False,
        only_early: bool = False,
        early_threshold_seconds: int = 300
    ) -> list[WalletStats]:
        """
        Retourne les N meilleurs traders selon le critère spécifié.

        sort_by: 'realized_pnl', 'realized_pnl_percent', 'total_bought'
        """
        wallets = list(self.wallets.values())

        # Filtres
        if only_holders:
            wallets = [w for w in wallets if w.is_holding()]

        if only_early:
            wallets = self.get_early_buyers(early_threshold_seconds)
            if only_holders:
                wallets = [w for w in wallets if w.is_holding()]

        # Tri
        if sort_by == 'realized_pnl':
            wallets.sort(key=lambda w: w.realized_pnl, reverse=True)
        elif sort_by == 'realized_pnl_percent':
            wallets.sort(key=lambda w: w.realized_pnl_percent, reverse=True)
        elif sort_by == 'total_bought':
            wallets.sort(key=lambda w: w.total_bought, reverse=True)

        return wallets[:n]

    def save_top_traders_to_db(self, traders: list[WalletStats]):
        """Sauvegarde les meilleurs traders dans la base de données."""
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        now = datetime.now().isoformat()

        for trader in traders:
            # Mise à jour ou insertion du trader
            cursor.execute('''
                INSERT INTO traders (address, total_tokens_analyzed, total_profitable_trades,
                                    total_pnl_usd, first_seen, last_seen)
                VALUES (?, 1, ?, ?, ?, ?)
                ON CONFLICT(address) DO UPDATE SET
                    total_tokens_analyzed = total_tokens_analyzed + 1,
                    total_profitable_trades = total_profitable_trades + ?,
                    total_pnl_usd = total_pnl_usd + ?,
                    last_seen = ?
            ''', (
                trader.address,
                1 if trader.realized_pnl > 0 else 0,
                trader.realized_pnl,
                now, now,
                1 if trader.realized_pnl > 0 else 0,
                trader.realized_pnl,
                now
            ))

            # Sauvegarde de l'analyse pour ce token
            cursor.execute('''
                INSERT OR REPLACE INTO token_analyses
                (token_address, trader_address, analysis_date, total_bought, total_sold,
                 total_spent_usd, total_received_usd, realized_pnl, realized_pnl_percent,
                 is_early_buyer, is_holding, first_buy_time)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                self.token_address,
                trader.address,
                now,
                trader.total_bought,
                trader.total_sold,
                trader.total_spent_usd,
                trader.total_received_usd,
                trader.realized_pnl,
                trader.realized_pnl_percent,
                1 if trader.first_buy_time else 0,
                1 if trader.is_holding() else 0,
                trader.first_buy_time.isoformat() if trader.first_buy_time else None
            ))

        conn.commit()
        conn.close()

    def find_recurring_traders(self, min_appearances: int = 2) -> list[dict]:
        """
        Trouve les traders qui apparaissent dans plusieurs tokens analysés.
        """
        conn = sqlite3.connect(self.db_path)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT address, total_tokens_analyzed, total_profitable_trades,
                   total_pnl_usd, avg_roi_percent, first_seen, last_seen
            FROM traders
            WHERE total_tokens_analyzed >= ?
            ORDER BY total_profitable_trades DESC, total_pnl_usd DESC
        ''', (min_appearances,))

        results = []
        for row in cursor.fetchall():
            results.append({
                'address': row[0],
                'tokens_analyzed': row[1],
                'profitable_trades': row[2],
                'total_pnl_usd': row[3],
                'avg_roi': row[4],
                'first_seen': row[5],
                'last_seen': row[6]
            })

        conn.close()
        return results

    def print_analysis(self, top_n: int = 10):
        """Affiche un résumé de l'analyse."""
        print(f"\n{'='*60}")
        print(f"ANALYSE DU TOKEN: {self.token_address}")
        print(f"{'='*60}")
        print(f"Wallets uniques analysés: {len(self.wallets)}")

        holders = [w for w in self.wallets.values() if w.is_holding()]
        print(f"Wallets qui hold encore: {len(holders)}")

        profitable = [w for w in self.wallets.values() if w.realized_pnl > 0]
        print(f"Wallets profitables: {len(profitable)}")

        # Top traders
        print(f"\n{'='*60}")
        print(f"TOP {top_n} TRADERS (par profit réalisé)")
        print(f"{'='*60}")

        # Filtrer les insiders pour le top traders
        legit_traders = [
            w for w in self.wallets.values()
            if w.total_bought > 0  # A acheté via DEX
        ]
        legit_traders.sort(key=lambda w: w.realized_pnl, reverse=True)

        for i, trader in enumerate(legit_traders[:top_n], 1):
            status = "🟢 HOLD" if trader.is_holding() else "🔴 SOLD"
            print(f"\n#{i} {trader.address}")
            print(f"   Status: {status}")
            print(f"   Acheté: {trader.total_bought:,.2f} tokens (${trader.total_spent_usd:,.2f})")
            print(f"   Vendu: {trader.total_sold:,.2f} tokens (${trader.total_received_usd:,.2f})")
            print(f"   Holdings: {trader.current_holdings:,.2f} tokens")
            print(f"   PnL réalisé: ${trader.realized_pnl:,.2f} ({trader.realized_pnl_percent:+.1f}%)")
            print(f"   Trades: {trader.buy_count} achats, {trader.sell_count} ventes")

        # Early buyers profitables qui hold (achat via DEX uniquement)
        print(f"\n{'='*60}")
        print(f"EARLY BUYERS LÉGITIMES QUI HOLD")
        print(f"(Achat via DEX, pas via transfert P2P)")
        print(f"{'='*60}")

        early_holders = self.get_early_buyers(max_seconds=600)  # 10 min
        # Filtrer: doit avoir acheté via DEX, pas juste reçu P2P
        early_holders = [
            w for w in early_holders
            if w.total_bought > 0 and w.is_holding() and w.realized_pnl >= 0
        ]
        early_holders.sort(key=lambda w: w.total_bought, reverse=True)

        for i, trader in enumerate(early_holders[:10], 1):
            print(f"\n#{i} {trader.address}")
            print(f"   Premier achat: {trader.first_buy_time}")
            print(f"   Acheté via DEX: {trader.total_bought:,.2f} tokens (${trader.total_spent_usd:,.2f})")
            print(f"   Holdings: {trader.current_holdings:,.2f} tokens")
            print(f"   PnL réalisé: ${trader.realized_pnl:,.2f} ({trader.realized_pnl_percent:+.1f}%)")

        # Insiders potentiels
        print(f"\n{'='*60}")
        print(f"⚠️  INSIDERS POTENTIELS")
        print(f"(Vendent sans avoir acheté via DEX)")
        print(f"{'='*60}")

        insiders = [w for w in self.wallets.values() if w.is_potential_insider]
        insiders.sort(key=lambda w: w.total_received_usd, reverse=True)

        for i, insider in enumerate(insiders[:10], 1):
            sources = list(set(insider.p2p_sources))[:3]  # 3 sources max
            print(f"\n#{i} {insider.address}")
            print(f"   Reçu via P2P: {insider.tokens_received_p2p:,.2f} tokens")
            print(f"   Vendu: {insider.total_sold:,.2f} tokens (${insider.total_received_usd:,.2f})")
            print(f"   Sources: {', '.join([s[:8]+'...' for s in sources])}")


def main():
    """Point d'entrée principal."""
    import sys

    if len(sys.argv) < 2:
        print("Usage: python analyzer.py <chemin_csv>")
        print("       python analyzer.py <chemin_csv> --save")
        print("       python analyzer.py --recurring")
        sys.exit(1)

    analyzer = TokenAnalyzer()

    if sys.argv[1] == '--recurring':
        # Afficher les traders récurrents
        recurring = analyzer.find_recurring_traders(min_appearances=2)
        if not recurring:
            print("Aucun trader récurrent trouvé. Analysez plus de tokens.")
        else:
            print(f"\n{'='*60}")
            print("TRADERS RÉCURRENTS")
            print(f"{'='*60}")
            for t in recurring:
                print(f"\n{t['address'][:8]}...{t['address'][-4:]}")
                print(f"   Tokens analysés: {t['tokens_analyzed']}")
                print(f"   Trades profitables: {t['profitable_trades']}")
                print(f"   PnL total: ${t['total_pnl_usd']:,.2f}")
    else:
        # Analyser un CSV
        csv_path = sys.argv[1]
        save_to_db = '--save' in sys.argv

        print(f"Chargement de {csv_path}...")
        tx_count = analyzer.load_csv(csv_path)
        print(f"{tx_count} transactions chargées.")

        analyzer.print_analysis(top_n=10)

        if save_to_db:
            top_traders = analyzer.get_top_traders(n=20, sort_by='realized_pnl')
            analyzer.save_top_traders_to_db(top_traders)
            print(f"\n✅ Top 20 traders sauvegardés dans {analyzer.db_path}")


if __name__ == '__main__':
    main()
