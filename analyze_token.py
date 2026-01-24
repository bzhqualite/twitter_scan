#!/usr/bin/env python3
"""
Analyseur de Token Solana via Helius API - Version 2.0
- Calcul SOL corrigé (par direction de transfert)
- Détection multi-pool automatique
- PnL non réalisé avec prix live
- Sauvegarde de tous les traders profitables
"""

import time
from datetime import datetime
from dataclasses import dataclass, field
from helius_api import HeliusAPI
from database import Database

# Configuration
HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"
DB_PATH = "solscan_data.db"

# Wrapped SOL mint
WSOL_MINT = "So11111111111111111111111111111111111111112"


@dataclass
class WalletStats:
    """Statistiques d'un wallet pour un token donné."""
    address: str
    total_bought: float = 0.0
    total_sold: float = 0.0
    total_spent_sol: float = 0.0
    total_received_sol: float = 0.0
    first_buy_time: datetime = None
    last_activity_time: datetime = None
    buy_count: int = 0
    sell_count: int = 0
    tokens_received_p2p: float = 0.0
    tokens_sent_p2p: float = 0.0
    p2p_sources: list = field(default_factory=list)

    @property
    def current_holdings(self) -> float:
        return self.total_bought + self.tokens_received_p2p - self.total_sold - self.tokens_sent_p2p

    @property
    def is_potential_insider(self) -> bool:
        return self.total_bought == 0 and self.tokens_received_p2p > 0 and self.total_sold > 0

    @property
    def avg_buy_price(self) -> float:
        if self.total_bought == 0:
            return 0
        return self.total_spent_sol / self.total_bought

    @property
    def realized_pnl_sol(self) -> float:
        if self.total_sold == 0:
            return 0
        avg_cost = self.avg_buy_price * self.total_sold
        return self.total_received_sol - avg_cost

    @property
    def realized_pnl_percent(self) -> float:
        if self.total_sold == 0 or self.total_spent_sol == 0:
            return 0
        cost_basis = self.avg_buy_price * self.total_sold
        if cost_basis == 0:
            return 0
        return (self.realized_pnl_sol / cost_basis) * 100

    def unrealized_pnl_sol(self, current_price_sol: float) -> float:
        """Calcule le PnL non réalisé basé sur le prix actuel."""
        if self.current_holdings <= 0:
            return 0
        current_value = self.current_holdings * current_price_sol
        cost_basis = self.avg_buy_price * self.current_holdings
        return current_value - cost_basis

    def total_pnl_sol(self, current_price_sol: float) -> float:
        """PnL total = réalisé + non réalisé."""
        return self.realized_pnl_sol + self.unrealized_pnl_sol(current_price_sol)

    def is_holding(self) -> bool:
        return self.current_holdings > 0


class TokenAnalyzer:
    """Analyseur de token via Helius API."""

    def __init__(self, api_key: str = HELIUS_API_KEY, db_path: str = DB_PATH):
        self.api = HeliusAPI(api_key)
        self.db = Database(db_path)
        self.wallets: dict[str, WalletStats] = {}
        self.token_address: str = None
        self.token_name: str = ""
        self.token_symbol: str = ""
        self.token_decimals: int = 6
        self.current_price_sol: float = 0
        self.current_price_usd: float = 0
        self.first_transaction_time: datetime = None
        self.detected_pools: set = set()

    def _get_or_create_wallet(self, address: str) -> WalletStats:
        if address not in self.wallets:
            self.wallets[address] = WalletStats(address=address)
        return self.wallets[address]

    def analyze_token(self, token_address: str, max_transactions: int = 20000) -> int:
        """
        Analyse un token en récupérant toutes ses transactions.
        Retourne le nombre de transactions analysées.
        """
        self.token_address = token_address
        self.wallets = {}
        self.detected_pools = set(self.api.KNOWN_POOLS)

        print(f"\n{'='*60}")
        print(f"ANALYSE DU TOKEN: {token_address}")
        print(f"{'='*60}")

        # Récupérer les infos du token
        print("\n📊 Récupération des infos du token...")
        token_info = self.api.get_token_info(token_address)
        self.token_name = token_info.get("name", "")
        self.token_symbol = token_info.get("symbol", "")
        self.current_price_sol = token_info.get("price_sol", 0)
        self.current_price_usd = token_info.get("price_usd", 0)
        print(f"   Nom: {self.token_name} ({self.token_symbol})")
        print(f"   Prix: ${self.current_price_usd:.8f} ({self.current_price_sol:.10f} SOL)")

        # Récupérer TOUTES les signatures
        print("\n📝 Récupération de TOUTES les transactions...")
        all_signatures = []
        before = None

        while len(all_signatures) < max_transactions:
            sigs = self.api.get_signatures_for_address(token_address, limit=1000, before=before)

            if not sigs:
                break

            all_signatures.extend(sigs)
            print(f"   {len(all_signatures)} signatures récupérées...")

            if len(sigs) < 1000:
                print(f"   ✓ Toutes les transactions récupérées!")
                break

            before = sigs[-1]["signature"]
            time.sleep(0.15)

        if not all_signatures:
            print("   ❌ Aucune transaction trouvée")
            return 0

        # Trier par temps (plus ancien en premier)
        all_signatures.sort(key=lambda x: x.get("blockTime", 0))

        # Premier timestamp
        if all_signatures:
            first_ts = all_signatures[0].get("blockTime")
            if first_ts:
                self.first_transaction_time = datetime.fromtimestamp(first_ts)
                print(f"   Premier tx: {self.first_transaction_time}")

        # Parser les transactions par batch
        print("\n🔍 Parsing des transactions...")
        sig_list = [s["signature"] for s in all_signatures]
        total_parsed = 0
        all_parsed_txs = []

        for i in range(0, len(sig_list), 100):
            batch = sig_list[i:i+100]
            parsed = self.api.parse_transactions(batch)
            all_parsed_txs.extend(parsed)
            total_parsed += len(parsed)
            print(f"   {total_parsed}/{len(sig_list)} transactions parsées...")
            time.sleep(0.15)

        # Détecter les pools automatiquement
        print("\n🏊 Détection des pools...")
        self.detected_pools = self.api.detect_pools_in_transactions(all_parsed_txs, token_address)
        print(f"   {len(self.detected_pools)} pools détectées")

        # Traiter les transactions
        print("\n💹 Analyse des trades...")
        for tx in all_parsed_txs:
            self._process_transaction(tx)

        print(f"\n✅ {total_parsed} transactions analysées")
        print(f"   {len(self.wallets)} wallets uniques")
        return total_parsed

    def _process_transaction(self, tx: dict):
        """Traite une transaction parsée par Helius avec calcul SOL corrigé."""
        tx_type = tx.get("type", "")
        source = tx.get("source", "")
        timestamp = tx.get("timestamp")

        tx_time = None
        if timestamp:
            tx_time = datetime.fromtimestamp(timestamp)

        token_transfers = tx.get("tokenTransfers", [])

        # Séparer les transferts de tokens et de SOL (wrapped)
        token_txs = []
        sol_txs = []

        for transfer in token_transfers:
            mint = transfer.get("mint", "")
            if mint == self.token_address:
                token_txs.append(transfer)
            elif mint == WSOL_MINT or mint.startswith("So1111111"):
                sol_txs.append(transfer)

        # Détecter si c'est un swap
        is_swap = tx_type in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"] or source in [
            "PUMP_AMM", "RAYDIUM", "JUPITER", "ORCA", "METEORA", "PUMP_FUN"
        ]

        for token_tx in token_txs:
            from_addr = token_tx.get("fromUserAccount", "")
            to_addr = token_tx.get("toUserAccount", "")
            token_amount = float(token_tx.get("tokenAmount", 0))

            if not from_addr or not to_addr or token_amount <= 0:
                continue

            # Vérifier si une des adresses est une pool
            from_is_pool = from_addr in self.detected_pools
            to_is_pool = to_addr in self.detected_pools

            # Ignorer les transferts pool-to-pool
            if from_is_pool and to_is_pool:
                continue

            if is_swap:
                # ACHAT: Pool -> Wallet (user reçoit des tokens, envoie du SOL)
                if from_is_pool and not to_is_pool:
                    wallet_addr = to_addr
                    wallet = self._get_or_create_wallet(wallet_addr)

                    # Calculer le SOL dépensé: SOL allant VERS la pool
                    sol_spent = 0
                    for sol_tx in sol_txs:
                        if sol_tx.get("toUserAccount") in self.detected_pools:
                            sol_spent += float(sol_tx.get("tokenAmount", 0))
                        elif sol_tx.get("fromUserAccount") == wallet_addr:
                            sol_spent += float(sol_tx.get("tokenAmount", 0))

                    wallet.total_bought += token_amount
                    wallet.total_spent_sol += sol_spent
                    wallet.buy_count += 1
                    if wallet.first_buy_time is None:
                        wallet.first_buy_time = tx_time
                    wallet.last_activity_time = tx_time

                # VENTE: Wallet -> Pool (user envoie des tokens, reçoit du SOL)
                elif to_is_pool and not from_is_pool:
                    wallet_addr = from_addr
                    wallet = self._get_or_create_wallet(wallet_addr)

                    # Calculer le SOL reçu: SOL venant DE la pool
                    sol_received = 0
                    for sol_tx in sol_txs:
                        if sol_tx.get("fromUserAccount") in self.detected_pools:
                            sol_received += float(sol_tx.get("tokenAmount", 0))
                        elif sol_tx.get("toUserAccount") == wallet_addr:
                            sol_received += float(sol_tx.get("tokenAmount", 0))

                    wallet.total_sold += token_amount
                    wallet.total_received_sol += sol_received
                    wallet.sell_count += 1
                    wallet.last_activity_time = tx_time

                # Swap via aggregator (ni from ni to n'est pool directe)
                else:
                    # Le receveur est l'acheteur
                    if to_addr not in self.detected_pools:
                        buyer = self._get_or_create_wallet(to_addr)
                        sol_spent = sum(float(s.get("tokenAmount", 0)) for s in sol_txs
                                       if s.get("fromUserAccount") == to_addr)
                        buyer.total_bought += token_amount
                        buyer.total_spent_sol += sol_spent
                        buyer.buy_count += 1
                        if buyer.first_buy_time is None:
                            buyer.first_buy_time = tx_time
                        buyer.last_activity_time = tx_time

            else:
                # Transfert P2P (pas via DEX)
                if from_addr not in self.detected_pools:
                    sender = self._get_or_create_wallet(from_addr)
                    sender.tokens_sent_p2p += token_amount
                    sender.last_activity_time = tx_time

                if to_addr not in self.detected_pools:
                    receiver = self._get_or_create_wallet(to_addr)
                    receiver.tokens_received_p2p += token_amount
                    receiver.p2p_sources.append(from_addr)
                    if receiver.first_buy_time is None:
                        receiver.first_buy_time = tx_time
                    receiver.last_activity_time = tx_time

    def get_early_buyers(self, max_seconds: int = 600) -> list[WalletStats]:
        """Retourne les wallets qui ont acheté dans les X premières secondes."""
        if self.first_transaction_time is None:
            return list(self.wallets.values())

        early_buyers = []
        for wallet in self.wallets.values():
            if wallet.first_buy_time is None:
                continue
            delta = (wallet.first_buy_time - self.first_transaction_time).total_seconds()
            if 0 <= delta <= max_seconds:
                early_buyers.append(wallet)

        return early_buyers

    def print_analysis(self, top_n: int = 10):
        """Affiche les résultats de l'analyse."""
        print(f"\n{'='*60}")
        print(f"RÉSULTATS DE L'ANALYSE")
        print(f"{'='*60}")
        print(f"Token: {self.token_name} ({self.token_symbol})")
        print(f"Prix actuel: ${self.current_price_usd:.8f} ({self.current_price_sol:.10f} SOL)")
        print(f"Wallets uniques: {len(self.wallets)}")

        holders = [w for w in self.wallets.values() if w.is_holding()]
        print(f"Wallets qui hold: {len(holders)}")

        profitable = [w for w in self.wallets.values() if w.realized_pnl_sol > 0]
        print(f"Wallets profitables (réalisé): {len(profitable)}")

        # Top traders par PnL total (réalisé + non réalisé)
        print(f"\n{'='*60}")
        print(f"TOP {top_n} TRADERS (par PnL total en SOL)")
        print(f"{'='*60}")

        legit_traders = [
            w for w in self.wallets.values()
            if w.total_bought > 0 and w.address not in self.detected_pools
        ]
        legit_traders.sort(key=lambda w: w.total_pnl_sol(self.current_price_sol), reverse=True)

        for i, trader in enumerate(legit_traders[:top_n], 1):
            status = "🟢 HOLD" if trader.is_holding() else "🔴 SOLD"
            total_pnl = trader.total_pnl_sol(self.current_price_sol)
            unrealized = trader.unrealized_pnl_sol(self.current_price_sol)

            print(f"\n#{i} {trader.address}")
            print(f"   {status}")
            print(f"   Acheté: {trader.total_bought:,.2f} tokens ({trader.total_spent_sol:.4f} SOL)")
            print(f"   Vendu: {trader.total_sold:,.2f} tokens ({trader.total_received_sol:.4f} SOL)")
            if trader.is_holding():
                holding_value = trader.current_holdings * self.current_price_sol
                print(f"   Holdings: {trader.current_holdings:,.2f} tokens (~{holding_value:.4f} SOL)")
            print(f"   PnL réalisé: {trader.realized_pnl_sol:+.4f} SOL ({trader.realized_pnl_percent:+.1f}%)")
            if unrealized != 0:
                print(f"   PnL non-réalisé: {unrealized:+.4f} SOL")
            print(f"   PnL TOTAL: {total_pnl:+.4f} SOL")

        # EARLY BUYERS
        print(f"\n{'='*60}")
        print(f"🚀 EARLY BUYERS (5 premières minutes) - PAR PROFIT TOTAL")
        print(f"{'='*60}")

        early_buyers = self.get_early_buyers(max_seconds=300)
        early_buyers = [
            w for w in early_buyers
            if w.total_bought > 0 and w.address not in self.detected_pools
        ]
        early_buyers.sort(key=lambda w: w.total_pnl_sol(self.current_price_sol), reverse=True)

        for i, trader in enumerate(early_buyers[:15], 1):
            status = "🟢 HOLD" if trader.is_holding() else "🔴 SOLD"
            time_diff = ""
            if trader.first_buy_time and self.first_transaction_time:
                seconds = (trader.first_buy_time - self.first_transaction_time).total_seconds()
                time_diff = f" (+{int(seconds)}s)"
            total_pnl = trader.total_pnl_sol(self.current_price_sol)

            print(f"\n#{i} {trader.address}")
            print(f"   {status} | Entry: {trader.first_buy_time}{time_diff}")
            print(f"   Acheté: {trader.total_bought:,.0f} tokens ({trader.total_spent_sol:.4f} SOL)")
            print(f"   Vendu: {trader.total_sold:,.0f} tokens ({trader.total_received_sol:.4f} SOL)")
            print(f"   PnL réalisé: {trader.realized_pnl_sol:+.4f} SOL")
            if trader.is_holding():
                unrealized = trader.unrealized_pnl_sol(self.current_price_sol)
                print(f"   PnL non-réalisé: {unrealized:+.4f} SOL")
                print(f"   Holdings: {trader.current_holdings:,.0f} tokens")
            print(f"   PnL TOTAL: {total_pnl:+.4f} SOL")

        # Insiders potentiels
        insiders = [w for w in self.wallets.values() if w.is_potential_insider]
        if insiders:
            print(f"\n{'='*60}")
            print(f"⚠️  INSIDERS POTENTIELS ({len(insiders)})")
            print(f"{'='*60}")

            insiders.sort(key=lambda w: w.total_received_sol, reverse=True)
            for i, insider in enumerate(insiders[:5], 1):
                sources = list(set(insider.p2p_sources))[:2]
                print(f"\n#{i} {insider.address}")
                print(f"   Reçu P2P: {insider.tokens_received_p2p:,.2f} tokens")
                print(f"   Vendu: {insider.total_sold:,.2f} ({insider.total_received_sol:.4f} SOL)")
                print(f"   Source: {sources[0][:16]}..." if sources else "   Source: inconnue")

    def save_to_db(self, min_pnl_sol: float = 0.0, min_trades: int = 1):
        """
        Sauvegarde le token et TOUS les traders qui matchent les critères.
        Par défaut: tous les traders avec au moins 1 trade.
        """
        # Sauvegarder le token avec le prix actuel
        holders = len([w for w in self.wallets.values() if w.is_holding()])
        self.db.save_token(
            token_address=self.token_address,
            name=self.token_name,
            symbol=self.token_symbol,
            total_transactions=len(self.wallets),
            total_wallets=len(self.wallets),
            total_holders=holders,
            current_price_sol=self.current_price_sol,
            current_price_usd=self.current_price_usd
        )

        # Sauvegarder TOUS les traders légitimes (pas les pools)
        legit_traders = [
            w for w in self.wallets.values()
            if w.address not in self.detected_pools
            and (w.buy_count + w.sell_count) >= min_trades
        ]

        # Filtrer par PnL minimum si spécifié
        if min_pnl_sol > 0:
            legit_traders = [t for t in legit_traders if t.realized_pnl_sol >= min_pnl_sol]

        saved_count = 0
        for trader in legit_traders:
            # Déterminer si c'est un early buyer
            is_early = False
            if trader.first_buy_time and self.first_transaction_time:
                delta = (trader.first_buy_time - self.first_transaction_time).total_seconds()
                is_early = delta <= 300  # 5 minutes

            self.db.save_trader_stats(
                trader_address=trader.address,
                token_address=self.token_address,
                total_bought=trader.total_bought,
                total_sold=trader.total_sold,
                total_spent_sol=trader.total_spent_sol,
                total_received_sol=trader.total_received_sol,
                realized_pnl_sol=trader.realized_pnl_sol,
                realized_pnl_percent=trader.realized_pnl_percent,
                unrealized_pnl_sol=trader.unrealized_pnl_sol(self.current_price_sol),
                current_holdings=trader.current_holdings,
                is_early_buyer=is_early,
                is_holding=trader.is_holding(),
                first_buy_time=trader.first_buy_time.isoformat() if trader.first_buy_time else None,
                buy_count=trader.buy_count,
                sell_count=trader.sell_count
            )
            saved_count += 1

        print(f"\n✅ Token + {saved_count} traders sauvegardés dans la DB")

    def find_recurring_traders(self, min_appearances: int = 2) -> list[dict]:
        """Trouve les traders récurrents."""
        return self.db.get_recurring_traders(min_appearances)


def main():
    import sys

    if len(sys.argv) < 2:
        print("Usage:")
        print("  python analyze_token.py <token_address>        - Analyser un token")
        print("  python analyze_token.py <token_address> --save - Analyser et sauvegarder")
        print("  python analyze_token.py --recurring            - Voir traders récurrents")
        print("  python analyze_token.py --dashboard            - Lancer le dashboard web")
        print("  python analyze_token.py --top                  - Voir top traders")
        sys.exit(1)

    if sys.argv[1] == '--dashboard':
        from dashboard import run_dashboard
        run_dashboard()
        return

    analyzer = TokenAnalyzer()

    if sys.argv[1] == '--recurring':
        recurring = analyzer.find_recurring_traders(min_appearances=2)
        if not recurring:
            print("Aucun trader récurrent. Analysez plus de tokens.")
        else:
            print(f"\n{'='*60}")
            print("TRADERS RÉCURRENTS (présents sur 2+ tokens)")
            print(f"{'='*60}")
            for i, t in enumerate(recurring[:20], 1):
                print(f"\n#{i} {t['address']}")
                print(f"    Tokens: {t['tokens_analyzed']} | Win: {t['profitable_trades']}/{t['tokens_analyzed']} ({t['win_rate']:.0f}%)")
                print(f"    PnL réalisé: {t['total_pnl_sol']:+.4f} SOL | ROI moyen: {t['avg_roi']:+.1f}%")

    elif sys.argv[1] == '--top':
        top = analyzer.db.get_top_traders(limit=30)
        if not top:
            print("Aucun trader trouvé. Analysez des tokens d'abord.")
        else:
            print(f"\n{'='*60}")
            print("TOP 30 TRADERS (tous tokens confondus)")
            print(f"{'='*60}")
            for i, t in enumerate(top, 1):
                print(f"\n#{i} {t['address']}")
                print(f"    Tokens: {t['tokens_analyzed']} | Win: {t['profitable_trades']}/{t['tokens_analyzed']}")
                print(f"    PnL réalisé: {t['total_pnl_sol']:+.4f} SOL")

    else:
        token_address = sys.argv[1]
        save_to_db = '--save' in sys.argv

        tx_count = analyzer.analyze_token(token_address, max_transactions=20000)

        if tx_count > 0:
            analyzer.print_analysis(top_n=10)

            if save_to_db:
                # Sauvegarder tous les traders avec au moins 1 trade
                analyzer.save_to_db(min_pnl_sol=0, min_trades=1)


if __name__ == '__main__':
    main()
