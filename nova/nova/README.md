# NOVA — un bot de trading qui doit survivre

NOVA est une entité de trading autonome pilotée par Claude. Elle naît avec 50 €, paie un loyer chaque jour et meurt si son capital passe sous un seuil. Si elle gagne de l'argent, elle monte en rang : son loyer baisse, ses limites s'élargissent, son cerveau devient plus puissant et elle peut créer des sous-agents.

> ⚠️ Projet expérimental. Un bot autonome peut perdre tout l'argent qu'on lui confie, surtout sur les cryptos très volatiles. Commence en simulation et n'alloue en réel que ce que tu acceptes de perdre.

## Démarrer en 2 minutes

1. Installe **Python 3.9 ou plus récent** : https://www.python.org/downloads/ (sous Windows, coche « Add Python to PATH »).
2. Décompresse le dossier `nova`, puis double-clique sur :
   - Windows : `lancer-windows.bat`
   - Mac : `lancer-mac.command` (clic droit → Ouvrir la première fois)
   - Linux : `./lancer-linux.sh`
   
   Tu peux aussi taper `python nova.py` dans un terminal ouvert dans le dossier.
3. Ton navigateur s'ouvre sur http://127.0.0.1:8750. **Laisse la fenêtre du terminal ouverte** : la fermer endort le bot, et ton ordinateur doit rester allumé pour qu'il continue à vivre.

Aucune installation de bibliothèque n'est nécessaire.

## Les trois étapes conseillées

| Étape | Où | Argent | Ce qu'il faut |
|---|---|---|---|
| 1. Démo hors-ligne | Réglages → « Démo hors-ligne » | aucun | rien, marché synthétique accéléré et cerveau sans IA, pour découvrir l'interface |
| 2. Simulation | monde **SIMULATION** | fictif | une clé API Claude. Le simulateur interne utilise les vrais prix (ou Alpaca Paper / Binance Testnet) |
| 3. Réel | monde **RÉEL** | ton argent | un compte broker + des clés + l'armement du mode réel |

Les deux mondes sont totalement séparés : chacun a son bot, son coffre, son historique et son cimetière.

## Connexions

- **Claude** : crée une clé sur https://console.anthropic.com (crédits prépayés, séparés de l'abonnement Claude). Chaque réveil du bot = 1 appel par agent. Avec un réveil toutes les 15 min, ça fait 96 appels par jour : surveille le coût dans l'onglet Coffre.
- **Alpaca Paper** (gratuit) : actions US + crypto, argent fictif. https://alpaca.markets
- **Binance Testnet** (gratuit) : crypto, argent fictif. https://testnet.binance.vision
- **Réel** : Alpaca Live ou Binance. Crée des clés **sans droit de retrait** et, si possible, limitées à ton adresse IP.

Les clés sont stockées uniquement sur ton ordinateur, dans `data/config.json`. Ce dossier est exclu de Git par le `.gitignore` : ne le publie jamais.

## Les règles du jeu

- **Mort** : si la valeur du bot (cash + positions) passe sous le seuil (30 € par défaut), il meurt. Ses positions sont vendues, ce qui reste va au coffre, et il laisse ses derniers mots et une leçon à la génération suivante.
- **Loyer** : 0,50 €/jour par défaut, prélevé en continu et versé dans le **coffre**. Depuis le coffre, tu peux réinvestir l'argent dans le bot, le récupérer ou financer une nouvelle génération.
- **Stress** (0-100) : il dépend de la distance à la mort, des jours de survie restants, de la pression de la mission et de la chute depuis le record. Le bot le voit, l'interface aussi (vitesse du cœur, couleur du noyau).
- **XP et rangs** : +20 XP par euro gagné au-dessus de son record, missions réussies ou ratées. Larve → Survivant → Trader → Stratège → Architecte → Légende.
- **Missions** : un objectif avec une deadline (par exemple « +6 % en 3 jours »). En cas de réussite : +150 XP et 24 h sans loyer. En cas d'échec : −75 XP et loyer ×1,5 pendant 48 h.
- **Sous-agents** : à partir du rang Stratège, le bot peut créer jusqu'à 3 agents spécialisés, chacun avec une partie de son capital, son propre seuil de mort et son propre loyer. Il peut les rappeler.
- **Récompense « cerveau »** : en montant de rang, le bot passe à un modèle Claude plus puissant (désactivable).
- **Option « le bot paie son cerveau »** : le coût de chaque appel API est déduit de son capital.

## Garde-fous

- Position max par actif, montant max par ordre, ordre minimum.
- Pause automatique si la perte du jour dépasse un seuil (25 % en simulation, 15 % en réel par défaut).
- Bouton **Urgence : tout vendre**.
- Le mode réel doit être armé en tapant une phrase de confirmation, et chaque allocation d'argent réel est vérifiée contre le solde du broker.
- Le bot ne voit que l'argent qui lui est alloué, même si ton compte broker contient plus.
- Le serveur n'écoute que sur ton ordinateur (127.0.0.1).

## Dépannage

- **Mac, erreur de certificat SSL** : lance `Install Certificates.command` dans le dossier Applications/Python 3.x.
- **Port occupé** : `python nova.py 8800`.
- **« Données de marché indisponibles »** : vérifie ta connexion. Yahoo Finance (actions) peut parfois refuser des requêtes ; la crypto passe par l'API publique de Binance.
- **Tout recommencer en simulation** : Réglages → Réinitialiser la simulation.

## Structure

```
nova.py              point d'entrée
nova/engine.py       cycle de vie : loyer, stress, XP, missions, agents, mort
nova/brain.py        prompt et appel à l'API Claude (tool use)
nova/market.py       données de marché (Binance, Yahoo) et marché de démo
nova/brokers.py      simulateur, Alpaca, Binance
nova/server.py       serveur web local + API JSON
web/                 interface (HTML/CSS/JS sans dépendance)
data/                config et état (créé au premier lancement, privé)
```
