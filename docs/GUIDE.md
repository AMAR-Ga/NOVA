# Guide d'utilisation de NOVA

NOVA est une entité de trading autonome pilotée par Claude. Elle naît avec 50 €, paie un loyer chaque jour et meurt si son capital passe sous un seuil. Si elle gagne de l'argent, elle monte en rang : son loyer baisse, ses limites s'élargissent, son cerveau devient plus puissant et elle peut créer des sous-agents.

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

Les clés et l'état du bot sont stockés uniquement sur ton ordinateur, dans **`Documents/NOVA-data`** (ou le dossier indiqué par la variable d'environnement `NOVA_DATA`). Ce dossier est séparé du programme : tu peux retélécharger ou mettre à jour NOVA sans rien perdre. Au premier lancement, un ancien dossier `data/` placé à côté du programme y est copié automatiquement. Ne publie jamais ce dossier.

## Les règles du jeu

**IMPORTANT** : Tous les paramètres sont modifiables, ce qui est présenté est par défaut.

- **Mort** : si la valeur du bot (cash + positions) passe sous le seuil (30 € par défaut), il meurt. Ses positions sont vendues, ce qui reste va au coffre, et il laisse ses derniers mots et une leçon à la génération suivante.
- **Loyer** : 0,50 €/jour par défaut, prélevé en continu et versé dans le **coffre**. Depuis le coffre, tu peux réinvestir l'argent dans le bot, le récupérer ou financer une nouvelle génération.
- **Pressions** : le stress (0-100) additionne huit pressions, chacune visible dans l'interface et dans le contexte du bot : la mort, le loyer, le palier en cours, le **cash dormant** (exposition sous 80 %, avec perte d'XP chaque heure), la **diversification** (moins de 3 positions, moins de 2 familles d'actifs, positions qui bougent toutes ensemble, aucune action quand la bourse est ouverte), le **retard sur le marché** depuis sa naissance (un panier à parts égales de tous les actifs du radar, pour qu'aucun actif ne serve d'aimant), la **faim** (temps sans nouveau record) et la chute depuis le record.
- **XP et rangs** : +20 XP par euro gagné au-dessus de son record, paliers franchis ou ratés, XP perdus quand le cash dort. Larve → Survivant → Trader → Stratège → Architecte → Légende.
- **Paliers** : une échelle d'objectifs (+5 %, +10 %, +20 %… jusqu'à ×10 le capital de naissance), chacun avec une deadline. Palier franchi : +100 XP (plus 50 par niveau), 24 h sans loyer et un trophée. Raté : −75 XP, loyer ×1,5 pendant 48 h, nouvelle tentative.
- **Stop-loss gardés chez le broker** (Alpaca) : en plus du réflexe géré par NOVA, chaque stop-loss est déposé comme un vrai ordre chez Alpaca. Il reste actif même si l'ordinateur est en veille ou éteint ; au retour, NOVA voit qu'il a été exécuté et met ses comptes à jour. Crypto : ordre stop-limite permanent. Actions fractionnées : ordre stop valable la journée, redéposé à chaque séance. La prise de profit reste gérée par NOVA.
- **Appétit pour le risque** (Réglages) : Prudent, Équilibré, Agressif (par défaut en simulation) ou Kamikaze. Le style change le discours du bot, la part de capital qu'il doit oser sur des actifs très volatils comme les memecoins (pression « Manque d'audace » : 0, 10, 30 ou 50 %), la taille maximale de ses positions et le multiplicateur d'XP de ses gains spéculatifs (×1 à ×3). En réel, le profil par défaut est Prudent.
- **Réveil choisi par le bot** : à chaque réflexion, le bot décide quand se réveiller (entre 5 min et 4 h par défaut) et explique pourquoi. Il est réveillé d'office si un réflexe vend, si une position bouge de plus de 5 % ou 30 min avant la deadline de son palier.
- **Bénéfices encaissés récompensés** : chaque vente gagnante rapporte de l'XP (15 par euro), avec un bonus pour les gains d'affilée. Le bot peut aussi régler les réflexes d'une position existante sans la racheter.
- **Outils facultatifs** : avant de décider, le bot peut consulter s'il le juge utile `simuler` (probabilité qu'un TP soit touché avant le SL, par rejeu des bougies récentes), `news` (titres récents via Alpaca ou Yahoo Finance) et `scanner` (cassures, survente, compression de volatilité, croisements de moyennes). Ils l'informent, ils ne décident pas ; chaque consultation coûte un appel à Claude de plus. Idées inspirées de [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (Jake Schincariol, licence MIT).
- **Le monde entier** : cryptos et memecoins (Binance), actions, ETF et indices de toutes les grandes bourses (New York, Paris, Francfort, Amsterdam, Milan, Madrid, Zurich, Londres, Tokyo, Hong Kong), or, pétrole, obligations. Chaque bourse a ses horaires (convertis à l'heure de Paris) et chaque prix est converti en euros. Le radar n'est qu'un échantillon : avec l'outil `chercher`, le bot trouve et achète n'importe quel actif. Le simulateur interne accepte tout. En simulation avec Alpaca Paper ou Binance Testnet, ce que le broker de démo ne sait pas trader (actions européennes, memecoins absents d'Alpaca…) passe automatiquement par le simulateur interne, avec les vrais prix : le bot peut donc tout trader. En argent réel, seul ce que le broker accepte est possible.
- **Mémoire entre les vies** : à sa mort, le bot fait le bilan complet de sa vie (ses 5 meilleurs et 5 pires trades, avec les raisons qu'il avait données) et en tire 5 à 10 leçons, fusionnées dans la « sagesse de la lignée » (10 leçons au plus, avec la génération qui a appris chacune). La génération suivante en hérite, avec une ligne de résumé par vie passée. La mémoire est activable par génération, pour comparer des lignées avec et sans souvenirs. Idée inspirée de [LLM Trading Arena](https://github.com/engrali93/llm-trading-arena) (engrali93, licence MIT).
- **Rapports et exports** (onglet Vies) : un rapport imprimable par vie (résultat, statistiques, courbe, meilleur et pire trade, leçons, pensées, tous les ordres), un rapport de toutes les vies (durées, avec ou sans mémoire, évolution de la sagesse) et des exports CSV pour Excel.
- **Réflexes TP/SL** : chaque achat a une prise de profit et un stop-loss. Ils sont vérifiés toutes les minutes **sans appeler Claude** ; quand un réflexe vend, le bot se réveille dans les 2 minutes pour réinvestir.
- **Sous-agents** : à partir du rang Stratège, le bot peut créer jusqu'à 3 agents spécialisés, chacun avec une partie de son capital, son propre seuil de mort et son propre loyer. Il peut les rappeler.
- **Récompense « cerveau »** : en montant de rang, le bot passe à un modèle Claude plus puissant (désactivable).
- **Option « le bot paie son cerveau »** : le coût de chaque appel API est déduit de son capital.

## Voir NOVA sur ton téléphone

1. Sur l'ordinateur : Réglages → **Accès depuis le téléphone** → choisis un code PIN (6 chiffres ou plus), coche « Autoriser », enregistre.
2. **Ferme NOVA et relance-le.** Windows peut demander d'autoriser Python dans le pare-feu : choisis « Réseaux privés ».
3. Sur le téléphone, connecté au même Wi-Fi, ouvre l'adresse affichée (du type `http://192.168.1.20:8750`) et entre le code.
4. De n'importe où : installe [Tailscale](https://tailscale.com) (gratuit) sur l'ordinateur et le téléphone, et utilise l'adresse Tailscale de l'ordinateur avec le même port.

Depuis le téléphone, les réglages, les connexions, l'armement du réel et la réinitialisation sont impossibles. Le mode « lecture seule » interdit en plus toute action.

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
nova/skills.py       outils facultatifs : simulation, news, scanner
nova/lives.py        mémoire entre les vies, rapports et exports
nova/market.py       données de marché (Binance, Yahoo) et marché de démo
nova/brokers.py      simulateur, Alpaca, Binance
nova/server.py       serveur web local + API JSON
web/                 interface (HTML/CSS/JS sans dépendance)
Documents/NOVA-data  config et état (hors du dossier du programme, privé)
```
