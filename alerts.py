#!/usr/bin/env python3
"""
Système d'alertes pour Solscan Analyzer
- Notifications Telegram
- Notifications Discord (webhook)
- Monitoring des wallets watchlistés
"""

import requests
import time
from datetime import datetime
from database import Database
from helius_api import HeliusAPI

# Configuration - A remplir avec vos tokens
TELEGRAM_BOT_TOKEN = ""  # Obtenez-le via @BotFather
TELEGRAM_CHAT_ID = ""    # Votre chat ID

DISCORD_WEBHOOK_URL = ""  # URL du webhook Discord

# Configuration Helius
HELIUS_API_KEY = "568d4165-e4bf-4719-9f7f-148ec8a2883f"
DB_PATH = "solscan_data.db"


class AlertSystem:
    """Système d'alertes pour les wallets surveillés."""

    def __init__(self, db_path: str = DB_PATH, api_key: str = HELIUS_API_KEY):
        self.db = Database(db_path)
        self.api = HeliusAPI(api_key)
        self.last_check = {}  # Dernière signature vérifiée par wallet

    def send_telegram(self, message: str) -> bool:
        """Envoie un message via Telegram."""
        if not TELEGRAM_BOT_TOKEN or not TELEGRAM_CHAT_ID:
            print("   [Telegram] Non configuré")
            return False

        try:
            url = f"https://api.telegram.org/bot{TELEGRAM_BOT_TOKEN}/sendMessage"
            response = requests.post(url, json={
                "chat_id": TELEGRAM_CHAT_ID,
                "text": message,
                "parse_mode": "HTML"
            }, timeout=10)
            response.raise_for_status()
            return True
        except Exception as e:
            print(f"   [Telegram] Erreur: {e}")
            return False

    def send_discord(self, message: str, embed: dict = None) -> bool:
        """Envoie un message via Discord webhook."""
        if not DISCORD_WEBHOOK_URL:
            print("   [Discord] Non configuré")
            return False

        try:
            payload = {"content": message}
            if embed:
                payload["embeds"] = [embed]

            response = requests.post(DISCORD_WEBHOOK_URL, json=payload, timeout=10)
            response.raise_for_status()
            return True
        except Exception as e:
            print(f"   [Discord] Erreur: {e}")
            return False

    def send_alert(self, alert_type: str, trader_address: str, token_address: str,
                   details: dict) -> bool:
        """Envoie une alerte via tous les canaux configurés."""
        # Créer le message
        if alert_type == "BUY":
            emoji = "🟢"
            action = "ACHAT"
        elif alert_type == "SELL":
            emoji = "🔴"
            action = "VENTE"
        else:
            emoji = "📢"
            action = alert_type

        trader_short = trader_address[:12] + "..."
        token_name = details.get("token_name", "Unknown")
        token_symbol = details.get("token_symbol", "???")
        amount_sol = details.get("amount_sol", 0)

        # Message texte pour Telegram
        telegram_msg = f"""
{emoji} <b>{action}</b> - Wallet Surveillé

<b>Trader:</b> <code>{trader_address}</code>
<b>Token:</b> {token_name} ({token_symbol})
<b>Montant:</b> {amount_sol:.4f} SOL

<a href="https://solscan.io/account/{trader_address}">Voir sur Solscan</a>
"""

        # Embed pour Discord
        discord_embed = {
            "title": f"{emoji} {action} - Wallet Surveillé",
            "color": 0x00ff88 if alert_type == "BUY" else 0xff4444,
            "fields": [
                {"name": "Trader", "value": f"`{trader_short}`", "inline": True},
                {"name": "Token", "value": f"{token_symbol}", "inline": True},
                {"name": "Montant", "value": f"{amount_sol:.4f} SOL", "inline": True},
            ],
            "footer": {"text": f"Token: {token_address[:20]}..."},
            "timestamp": datetime.utcnow().isoformat()
        }

        # Envoyer
        sent = False
        if self.send_telegram(telegram_msg):
            sent = True
        if self.send_discord("", embed=discord_embed):
            sent = True

        # Sauvegarder l'alerte dans la DB
        self.db.create_alert(trader_address, token_address, alert_type, str(details))

        return sent

    def check_wallet_activity(self, wallet_address: str) -> list[dict]:
        """Vérifie les nouvelles activités d'un wallet."""
        new_activities = []

        # Récupérer les dernières transactions
        sigs = self.api.get_signatures_for_address(wallet_address, limit=10)
        if not sigs:
            return []

        # Vérifier si on a déjà vu ces signatures
        last_seen = self.last_check.get(wallet_address)
        if last_seen:
            new_sigs = []
            for sig in sigs:
                if sig["signature"] == last_seen:
                    break
                new_sigs.append(sig)
            sigs = new_sigs

        if not sigs:
            return []

        # Mettre à jour la dernière signature vue
        self.last_check[wallet_address] = sigs[0]["signature"]

        # Parser les nouvelles transactions
        sig_list = [s["signature"] for s in sigs]
        parsed = self.api.parse_transactions(sig_list)

        for tx in parsed:
            tx_type = tx.get("type", "")
            source = tx.get("source", "")

            # Filtrer seulement les swaps
            if tx_type not in ["SWAP", "SWAP_EXACT_IN", "SWAP_EXACT_OUT"]:
                continue

            token_transfers = tx.get("tokenTransfers", [])
            for transfer in token_transfers:
                mint = transfer.get("mint", "")
                from_addr = transfer.get("fromUserAccount", "")
                to_addr = transfer.get("toUserAccount", "")
                amount = transfer.get("tokenAmount", 0)

                # Ignorer wrapped SOL
                if mint.startswith("So1111111"):
                    continue

                # Détecter BUY ou SELL
                if to_addr == wallet_address:
                    # Le wallet reçoit des tokens = ACHAT
                    new_activities.append({
                        "type": "BUY",
                        "token_address": mint,
                        "amount_tokens": amount,
                        "timestamp": tx.get("timestamp"),
                        "signature": tx.get("signature")
                    })
                elif from_addr == wallet_address:
                    # Le wallet envoie des tokens = VENTE
                    new_activities.append({
                        "type": "SELL",
                        "token_address": mint,
                        "amount_tokens": amount,
                        "timestamp": tx.get("timestamp"),
                        "signature": tx.get("signature")
                    })

        return new_activities

    def monitor_watchlist(self, check_interval: int = 60):
        """Surveille les wallets de la watchlist en continu."""
        print(f"\n{'='*60}")
        print("MONITORING DES WALLETS - CTRL+C pour arrêter")
        print(f"{'='*60}")
        print(f"Interval: {check_interval} secondes\n")

        # Vérifier la config
        telegram_ok = bool(TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID)
        discord_ok = bool(DISCORD_WEBHOOK_URL)

        if not telegram_ok and not discord_ok:
            print("⚠️  Aucun canal de notification configuré!")
            print("   Configurez TELEGRAM_BOT_TOKEN/CHAT_ID ou DISCORD_WEBHOOK_URL")
            print("   Les alertes seront sauvegardées en DB mais non envoyées.\n")

        if telegram_ok:
            print("✅ Telegram configuré")
        if discord_ok:
            print("✅ Discord configuré")

        try:
            while True:
                watchlist = self.db.get_watchlist()
                if not watchlist:
                    print(f"[{datetime.now().strftime('%H:%M:%S')}] Watchlist vide...")
                    time.sleep(check_interval)
                    continue

                print(f"[{datetime.now().strftime('%H:%M:%S')}] Vérification de {len(watchlist)} wallets...")

                for wallet in watchlist:
                    address = wallet["address"]
                    label = wallet.get("label", "")

                    activities = self.check_wallet_activity(address)

                    for activity in activities:
                        # Récupérer les infos du token
                        token_info = self.api.get_token_info(activity["token_address"])

                        details = {
                            "token_name": token_info.get("name", "Unknown"),
                            "token_symbol": token_info.get("symbol", "???"),
                            "amount_tokens": activity["amount_tokens"],
                            "amount_sol": 0,  # TODO: calculer depuis le tx
                            "wallet_label": label
                        }

                        print(f"   📢 {activity['type']}: {address[:12]}... -> {details['token_symbol']}")

                        self.send_alert(
                            alert_type=activity["type"],
                            trader_address=address,
                            token_address=activity["token_address"],
                            details=details
                        )

                    time.sleep(0.5)  # Rate limiting

                time.sleep(check_interval)

        except KeyboardInterrupt:
            print("\n\nMonitoring arrêté.")

    def send_pending_alerts(self):
        """Envoie les alertes en attente (non envoyées)."""
        pending = self.db.get_pending_alerts()
        print(f"Alertes en attente: {len(pending)}")

        for alert in pending:
            message = f"""
📢 Alerte en attente

Type: {alert['alert_type']}
Trader: {alert['trader_address'][:20]}...
Token: {alert['token_address'][:20]}...
Date: {alert['created_at']}
"""
            if self.send_telegram(message):
                self.db.mark_alert_sent(alert['id'])
                print(f"   ✅ Alerte {alert['id']} envoyée")
            else:
                print(f"   ❌ Alerte {alert['id']} non envoyée")


def setup_telegram():
    """Guide de configuration Telegram."""
    print("""
╔══════════════════════════════════════════════════════════╗
║          CONFIGURATION TELEGRAM                          ║
╠══════════════════════════════════════════════════════════╣
║                                                          ║
║  1. Ouvrez Telegram et cherchez @BotFather               ║
║  2. Envoyez /newbot et suivez les instructions           ║
║  3. Copiez le token du bot                               ║
║                                                          ║
║  4. Cherchez votre bot et envoyez /start                 ║
║  5. Allez sur: https://api.telegram.org/bot<TOKEN>/      ║
║     getUpdates                                           ║
║  6. Trouvez votre chat_id dans la réponse                ║
║                                                          ║
║  7. Modifiez alerts.py:                                  ║
║     TELEGRAM_BOT_TOKEN = "votre_token"                   ║
║     TELEGRAM_CHAT_ID = "votre_chat_id"                   ║
║                                                          ║
╚══════════════════════════════════════════════════════════╝
""")


def setup_discord():
    """Guide de configuration Discord."""
    print("""
╔══════════════════════════════════════════════════════════╗
║          CONFIGURATION DISCORD                           ║
╠══════════════════════════════════════════════════════════╣
║                                                          ║
║  1. Ouvrez Discord et allez dans les paramètres          ║
║     du serveur                                           ║
║  2. Intégrations > Webhooks > Nouveau webhook            ║
║  3. Nommez-le (ex: "Solscan Alerts")                     ║
║  4. Copiez l'URL du webhook                              ║
║                                                          ║
║  5. Modifiez alerts.py:                                  ║
║     DISCORD_WEBHOOK_URL = "votre_webhook_url"            ║
║                                                          ║
╚══════════════════════════════════════════════════════════╝
""")


def main():
    import sys

    if len(sys.argv) < 2:
        print("Usage:")
        print("  python alerts.py monitor              - Surveiller les wallets")
        print("  python alerts.py test                 - Tester les notifications")
        print("  python alerts.py pending              - Envoyer alertes en attente")
        print("  python alerts.py setup-telegram       - Guide config Telegram")
        print("  python alerts.py setup-discord        - Guide config Discord")
        sys.exit(1)

    alert_system = AlertSystem()

    if sys.argv[1] == 'monitor':
        interval = int(sys.argv[2]) if len(sys.argv) > 2 else 60
        alert_system.monitor_watchlist(check_interval=interval)

    elif sys.argv[1] == 'test':
        print("Test des notifications...")

        # Test Telegram
        print("\n1. Test Telegram:")
        if alert_system.send_telegram("🧪 Test depuis Solscan Analyzer!"):
            print("   ✅ Telegram OK")
        else:
            print("   ❌ Telegram ECHEC (vérifiez la config)")

        # Test Discord
        print("\n2. Test Discord:")
        embed = {
            "title": "🧪 Test Solscan Analyzer",
            "description": "Si vous voyez ce message, Discord est configuré!",
            "color": 0x667eea
        }
        if alert_system.send_discord("", embed=embed):
            print("   ✅ Discord OK")
        else:
            print("   ❌ Discord ECHEC (vérifiez la config)")

    elif sys.argv[1] == 'pending':
        alert_system.send_pending_alerts()

    elif sys.argv[1] == 'setup-telegram':
        setup_telegram()

    elif sys.argv[1] == 'setup-discord':
        setup_discord()

    else:
        print(f"Commande inconnue: {sys.argv[1]}")


if __name__ == '__main__':
    main()
