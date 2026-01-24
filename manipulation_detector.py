#!/usr/bin/env python3
"""
Manipulation Detector - Détection des tokens suspects
- Timing clusters (achats groupés)
- Gini coefficient (concentration des holdings)
- Bundle detection (transactions groupées)
- Transaction size patterns (montants uniformes = bot)

Inspiré de: https://github.com/nothingdao/solana-bundler-detector
"""

import statistics
from dataclasses import dataclass
from datetime import datetime
from typing import Optional
from collections import defaultdict


@dataclass
class ManipulationScore:
    """Score de manipulation d'un token."""
    token_address: str

    # Scores individuels (0-1, 1 = très suspect)
    timing_cluster_score: float = 0.0
    gini_score: float = 0.0
    bundle_score: float = 0.0
    uniform_amount_score: float = 0.0

    # Détails
    timing_clusters: list = None
    gini_coefficient: float = 0.0
    bundles_detected: int = 0
    suspicious_wallets: list = None

    def __post_init__(self):
        if self.timing_clusters is None:
            self.timing_clusters = []
        if self.suspicious_wallets is None:
            self.suspicious_wallets = []

    @property
    def total_score(self) -> float:
        """Score total pondéré (0-100, 100 = très suspect)."""
        weights = {
            'timing': 0.40,
            'gini': 0.10,
            'bundle': 0.30,
            'uniform': 0.20
        }
        score = (
            self.timing_cluster_score * weights['timing'] +
            self.gini_score * weights['gini'] +
            self.bundle_score * weights['bundle'] +
            self.uniform_amount_score * weights['uniform']
        )
        return round(score * 100, 2)

    @property
    def risk_level(self) -> str:
        """Niveau de risque humain."""
        if self.total_score >= 70:
            return "CRITICAL"
        elif self.total_score >= 50:
            return "HIGH"
        elif self.total_score >= 30:
            return "MEDIUM"
        elif self.total_score >= 15:
            return "LOW"
        return "SAFE"

    def to_dict(self) -> dict:
        return {
            "token_address": self.token_address,
            "total_score": self.total_score,
            "risk_level": self.risk_level,
            "timing_cluster_score": round(self.timing_cluster_score * 100, 1),
            "gini_score": round(self.gini_score * 100, 1),
            "bundle_score": round(self.bundle_score * 100, 1),
            "uniform_amount_score": round(self.uniform_amount_score * 100, 1),
            "gini_coefficient": round(self.gini_coefficient, 4),
            "bundles_detected": self.bundles_detected,
            "timing_clusters_count": len(self.timing_clusters),
            "suspicious_wallets_count": len(self.suspicious_wallets)
        }


class ManipulationDetector:
    """Détecteur de manipulation pour tokens Solana."""

    # Seuils de détection
    TIMING_WINDOWS = [30, 60, 300]  # secondes: 30s, 1min, 5min
    MIN_CLUSTER_SIZE = 3  # Minimum de tx pour considérer un cluster
    GINI_THRESHOLD = 0.8  # Au-dessus = très concentré
    UNIFORM_VARIANCE_THRESHOLD = 0.05  # Variance < 5% = suspect

    def __init__(self):
        self.transactions = []
        self.wallets_holdings = {}

    def analyze(self, transactions: list[dict], token_address: str) -> ManipulationScore:
        """
        Analyse complète d'un token pour détecter les manipulations.

        Args:
            transactions: Liste des transactions parsées (format Helius)
            token_address: Adresse du token à analyser

        Returns:
            ManipulationScore avec tous les scores de manipulation
        """
        self.transactions = transactions
        self.token_address = token_address

        # Extraire les achats
        buys = self._extract_buys(transactions, token_address)

        if not buys:
            return ManipulationScore(token_address=token_address)

        # Calculer les scores
        timing_score, timing_clusters = self._analyze_timing_clusters(buys)
        gini_score, gini_coef = self._calculate_gini_score(buys)
        bundle_score, bundles_count, suspicious = self._detect_bundles(transactions, token_address)
        uniform_score = self._detect_uniform_amounts(buys)

        return ManipulationScore(
            token_address=token_address,
            timing_cluster_score=timing_score,
            gini_score=gini_score,
            bundle_score=bundle_score,
            uniform_amount_score=uniform_score,
            timing_clusters=timing_clusters,
            gini_coefficient=gini_coef,
            bundles_detected=bundles_count,
            suspicious_wallets=suspicious
        )

    def _extract_buys(self, transactions: list[dict], token_address: str) -> list[dict]:
        """Extrait les transactions d'achat."""
        buys = []

        for tx in transactions:
            tx_type = tx.get("type", "")
            if tx_type not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                continue

            timestamp = tx.get("timestamp", 0)
            signature = tx.get("signature", "")

            for transfer in tx.get("tokenTransfers", []):
                if transfer.get("mint") != token_address:
                    continue

                to_addr = transfer.get("toUserAccount", "")
                amount = float(transfer.get("tokenAmount", 0))

                # Calculer le SOL dépensé
                sol_amount = 0
                for sol_transfer in tx.get("tokenTransfers", []):
                    if sol_transfer.get("mint", "").startswith("So1111111"):
                        sol_amount += float(sol_transfer.get("tokenAmount", 0))

                if to_addr and amount > 0:
                    buys.append({
                        "wallet": to_addr,
                        "amount": amount,
                        "sol_amount": sol_amount,
                        "timestamp": timestamp,
                        "signature": signature
                    })

        return buys

    def _analyze_timing_clusters(self, buys: list[dict]) -> tuple[float, list]:
        """
        Détecte les clusters temporels d'achats.
        Un cluster = plusieurs achats dans une courte fenêtre = coordonné.
        """
        if len(buys) < self.MIN_CLUSTER_SIZE:
            return 0.0, []

        # Trier par timestamp
        sorted_buys = sorted(buys, key=lambda x: x["timestamp"])

        all_clusters = []
        max_cluster_ratio = 0.0

        for window in self.TIMING_WINDOWS:
            clusters = self._find_clusters(sorted_buys, window)

            for cluster in clusters:
                if len(cluster) >= self.MIN_CLUSTER_SIZE:
                    unique_wallets = len(set(b["wallet"] for b in cluster))

                    # Plus de wallets uniques dans un cluster court = plus suspect
                    if unique_wallets >= self.MIN_CLUSTER_SIZE:
                        ratio = len(cluster) / len(buys)
                        max_cluster_ratio = max(max_cluster_ratio, ratio)

                        all_clusters.append({
                            "window_seconds": window,
                            "transactions": len(cluster),
                            "unique_wallets": unique_wallets,
                            "start_time": cluster[0]["timestamp"],
                            "end_time": cluster[-1]["timestamp"]
                        })

        # Score basé sur le ratio du plus gros cluster
        score = min(1.0, max_cluster_ratio * 2)  # x2 pour amplifier

        return score, all_clusters

    def _find_clusters(self, sorted_buys: list[dict], window_seconds: int) -> list[list]:
        """Trouve les clusters de transactions dans une fenêtre de temps."""
        clusters = []
        current_cluster = []

        for buy in sorted_buys:
            if not current_cluster:
                current_cluster = [buy]
            else:
                time_diff = buy["timestamp"] - current_cluster[0]["timestamp"]
                if time_diff <= window_seconds:
                    current_cluster.append(buy)
                else:
                    if len(current_cluster) >= self.MIN_CLUSTER_SIZE:
                        clusters.append(current_cluster)
                    current_cluster = [buy]

        if len(current_cluster) >= self.MIN_CLUSTER_SIZE:
            clusters.append(current_cluster)

        return clusters

    def _calculate_gini_score(self, buys: list[dict]) -> tuple[float, float]:
        """
        Calcule le coefficient de Gini pour mesurer la concentration.
        Gini = 0: distribution parfaitement égale
        Gini = 1: un seul wallet possède tout
        """
        # Agréger les holdings par wallet
        holdings = defaultdict(float)
        for buy in buys:
            holdings[buy["wallet"]] += buy["amount"]

        amounts = list(holdings.values())

        if len(amounts) < 2:
            return 0.0, 0.0

        # Calcul du coefficient de Gini
        sorted_amounts = sorted(amounts)
        n = len(sorted_amounts)
        total = sum(sorted_amounts)

        if total == 0:
            return 0.0, 0.0

        cumulative_sum = sum((i + 1) * amount for i, amount in enumerate(sorted_amounts))
        gini = (2 * cumulative_sum) / (n * total) - (n + 1) / n

        # Normaliser entre 0 et 1
        gini = max(0, min(1, gini))

        # Score: plus le Gini est haut, plus c'est suspect
        # Mais on ne pénalise que si > seuil
        if gini > self.GINI_THRESHOLD:
            score = (gini - self.GINI_THRESHOLD) / (1 - self.GINI_THRESHOLD)
        else:
            score = 0.0

        return score, gini

    def _detect_bundles(self, transactions: list[dict], token_address: str) -> tuple[float, int, list]:
        """
        Détecte les transactions bundlées (plusieurs achats dans la même tx).
        C'est le signe d'un lancement coordonné ou d'un bot.
        """
        bundles = []
        suspicious_wallets = set()

        for tx in transactions:
            signature = tx.get("signature", "")

            # Compter les transferts du token dans cette tx
            token_transfers = [
                t for t in tx.get("tokenTransfers", [])
                if t.get("mint") == token_address
            ]

            # Si plus de 2 transferts du même token = bundle
            if len(token_transfers) > 2:
                receivers = set()
                for transfer in token_transfers:
                    to_addr = transfer.get("toUserAccount", "")
                    if to_addr:
                        receivers.add(to_addr)

                # Plusieurs destinataires différents = très suspect
                if len(receivers) > 1:
                    bundles.append({
                        "signature": signature,
                        "transfers_count": len(token_transfers),
                        "unique_receivers": len(receivers),
                        "receivers": list(receivers)
                    })
                    suspicious_wallets.update(receivers)

        # Score basé sur le nombre de bundles détectés
        bundle_count = len(bundles)
        if bundle_count == 0:
            score = 0.0
        elif bundle_count == 1:
            score = 0.3
        elif bundle_count <= 3:
            score = 0.6
        else:
            score = 1.0

        return score, bundle_count, list(suspicious_wallets)

    def _detect_uniform_amounts(self, buys: list[dict]) -> float:
        """
        Détecte les montants d'achat uniformes.
        Variance faible = probablement un bot avec des montants fixes.
        """
        if len(buys) < 5:
            return 0.0

        # Analyser les montants SOL (plus significatif que les tokens)
        sol_amounts = [b["sol_amount"] for b in buys if b["sol_amount"] > 0]

        if len(sol_amounts) < 5:
            return 0.0

        try:
            mean = statistics.mean(sol_amounts)
            if mean == 0:
                return 0.0

            # Coefficient de variation (écart-type / moyenne)
            cv = statistics.stdev(sol_amounts) / mean

            # CV faible = montants uniformes = suspect
            if cv < self.UNIFORM_VARIANCE_THRESHOLD:
                score = 1.0 - (cv / self.UNIFORM_VARIANCE_THRESHOLD)
            elif cv < 0.2:
                score = 0.5 * (0.2 - cv) / 0.15
            else:
                score = 0.0

            return max(0, min(1, score))

        except statistics.StatisticsError:
            return 0.0

    def get_detailed_report(self, score: ManipulationScore) -> str:
        """Génère un rapport détaillé de l'analyse."""
        lines = [
            "=" * 60,
            f"MANIPULATION ANALYSIS REPORT",
            "=" * 60,
            f"Token: {score.token_address[:20]}...",
            f"",
            f"OVERALL RISK: {score.risk_level} ({score.total_score}/100)",
            "",
            "BREAKDOWN:",
            f"  Timing Clusters:   {score.timing_cluster_score*100:5.1f}% (weight: 40%)",
            f"  Bundle Detection:  {score.bundle_score*100:5.1f}% (weight: 30%)",
            f"  Uniform Amounts:   {score.uniform_amount_score*100:5.1f}% (weight: 20%)",
            f"  Gini Coefficient:  {score.gini_score*100:5.1f}% (weight: 10%)",
            "",
            "DETAILS:",
            f"  Gini Coefficient: {score.gini_coefficient:.4f}",
            f"  Bundles Detected: {score.bundles_detected}",
            f"  Timing Clusters: {len(score.timing_clusters)}",
            f"  Suspicious Wallets: {len(score.suspicious_wallets)}",
        ]

        if score.timing_clusters:
            lines.append("")
            lines.append("TIMING CLUSTERS:")
            for i, cluster in enumerate(score.timing_clusters[:3], 1):
                lines.append(
                    f"  #{i}: {cluster['transactions']} tx in {cluster['window_seconds']}s "
                    f"({cluster['unique_wallets']} wallets)"
                )

        if score.suspicious_wallets:
            lines.append("")
            lines.append("SUSPICIOUS WALLETS (from bundles):")
            for wallet in score.suspicious_wallets[:5]:
                lines.append(f"  - {wallet[:20]}...")

        lines.append("=" * 60)

        return "\n".join(lines)


def analyze_token_manipulation(api, token_address: str, transactions: list[dict] = None) -> ManipulationScore:
    """
    Fonction helper pour analyser un token.

    Args:
        api: Instance de HeliusAPI
        token_address: Adresse du token
        transactions: Transactions déjà récupérées (optionnel)

    Returns:
        ManipulationScore
    """
    detector = ManipulationDetector()

    if transactions is None:
        # Récupérer les transactions
        print(f"Fetching transactions for {token_address[:20]}...")
        sigs = api.get_signatures_for_address(token_address, limit=1000)
        if sigs:
            sig_list = [s["signature"] for s in sigs]
            transactions = api.parse_transactions(sig_list[:100])
        else:
            transactions = []

    return detector.analyze(transactions, token_address)


# Test
if __name__ == "__main__":
    from helius_api import HeliusAPI
    import sys

    API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"

    if len(sys.argv) < 2:
        token = "DzvTt6hb9AGTsov7Tz2Fk9DfiKN1AfSMZgJMPYMnpump"
    else:
        token = sys.argv[1]

    api = HeliusAPI(API_KEY)

    print(f"\nAnalyzing token: {token}")
    print("Fetching transactions...")

    # Récupérer les transactions
    sigs = api.get_signatures_for_address(token, limit=500)
    print(f"Got {len(sigs)} signatures")

    if sigs:
        sig_list = [s["signature"] for s in sigs]
        transactions = api.parse_transactions(sig_list[:100])
        print(f"Parsed {len(transactions)} transactions")

        # Analyser
        detector = ManipulationDetector()
        score = detector.analyze(transactions, token)

        # Afficher le rapport
        print(detector.get_detailed_report(score))
