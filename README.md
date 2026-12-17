# NOVA

**Une expérience d'économie : que fait un agent d'intelligence artificielle quand il doit gérer un capital… pour survivre ?**

NOVA est une simulation de marché financier dans laquelle un agent IA reçoit 50 €, doit payer un loyer chaque jour et « meurt » si son capital tombe sous un seuil. S'il crée de la valeur, il est récompensé : son loyer baisse, ses limites s'élargissent, il peut déléguer à des sous-agents. À sa mort, il transmet ses leçons à la génération suivante.

L'objectif n'est pas de gagner de l'argent. C'est d'**observer comment des incitations économiques (coûts fixes, récompenses, sanctions, concurrence avec le marché) modifient une prise de décision face au risque.**

> ⚠️ Projet éducatif et expérimental. Rien dans ce dépôt ne constitue un conseil en investissement. Le mode recommandé est la **simulation**, avec de l'argent fictif.

---

## Pourquoi j'ai construit NOVA

Je voulais comprendre concrètement des notions que l'on présente souvent de façon abstraite : le risque, la diversification, le coût d'opportunité, l'efficience des marchés. Plutôt que de les lire, j'ai voulu les **mettre en règles** et regarder un agent s'y confronter.

La question de départ : *si l'on donne à un décideur des contraintes proches de celles d'une entreprise (des charges à payer, des objectifs, un risque de faillite), prend-il de meilleures décisions, ou devient-il imprudent sous la pression ?*

J'ai conçu l'ensemble du projet : les règles du jeu, son économie (loyer, paliers, pressions, rangs), les garde-fous et l'architecture. Pour l'écriture du code, je me suis fait aider par Claude (Anthropic), en orchestrant chaque étape : spécifications, choix techniques, tests et corrections.

---

## Les règles, vues comme un économiste

Chaque mécanique du jeu traduit une notion d'économie ou de gestion.

| Mécanique de NOVA | Notion économique |
|---|---|
| **Loyer quotidien** prélevé sur le capital | Coûts fixes : il faut créer de la valeur rien que pour rester à flot |
| **Mort** sous un seuil de capital | Faillite et contrainte de solvabilité |
| **Coffre** qui reçoit le loyer et le capital restant | Rémunération du propriétaire du capital |
| **Comparaison avec un panier équipondéré** de tous les actifs | Benchmark : battre le marché est difficile (hypothèse d'efficience) |
| **Pression de diversification** (nombre de positions, familles d'actifs, corrélation) | Théorie du portefeuille (Markowitz) : réduire le risque sans sacrifier le rendement |
| **Pénalité sur le cash dormant** | Coût d'opportunité de l'argent inutilisé |
| **Paliers à objectifs et deadlines** (bonus si atteints, loyer majoré sinon) | Incitations et contrats : récompenser la performance… au risque de pousser à la prise de risque |
| **Profils de risque** (Prudent → Kamikaze) | Aversion au risque et arbitrage rendement / risque |
| **Stop-loss et prise de profit automatiques** | Gestion du risque et discipline face aux biais émotionnels |
| **Pause si la perte du jour dépasse un seuil** | Règles prudentielles, comparables aux coupe-circuits des bourses |
| **« Le bot paie son cerveau »** : chaque appel à l'IA est déduit du capital | Coût de l'information : mieux s'informer a un prix |
| **Sous-agents** à partir d'un certain rang | Délégation et relation principal-agent |
| **Mémoire entre les générations** | Apprentissage collectif et transmission de l'expérience |

Ce cadre permet de poser des questions concrètes. Un agent sous pression prend-il plus de risques ? La mémoire des générations précédentes améliore-t-elle la survie ? Un objectif trop ambitieux pousse-t-il à l'imprudence (aléa moral) ?

---

## Comment ça fonctionne

```
 Naissance (50 €)
      │
      ▼
 Observation du marché ──► Décision de l'IA (acheter, vendre, attendre, et pourquoi)
      ▲                              │
      │                              ▼
 Réflexes automatiques        Loyer, stress, XP, paliers
 (stop-loss, prise de profit)        │
      │                              ▼
      └──────────── Survie ? ── non ──► Mort : bilan, leçons transmises
                      │                        à la génération suivante
                     oui ──► Montée en rang : loyer plus bas, plus de liberté
```

- **Marché réel ou fictif** : prix réels (cryptos, actions de plusieurs bourses mondiales, ETF, or, obligations), convertis en euros, avec un simulateur interne qui n'engage aucun argent.
- **Décision justifiée** : à chaque réveil, l'agent explique son raisonnement. Toutes les décisions sont enregistrées et consultables.
- **Niveau de stress** de 0 à 100, calculé à partir de neuf pressions pondérées (survie, loyer, palier, cash dormant, diversification, retard sur le marché, faim de record, chute, manque d'audace).
- **Rapports et exports** : un rapport imprimable par vie (résultat, courbe, meilleur et pire trade, leçons) et des exports CSV pour Excel.

---

## Ce que ce projet m'a appris

- **Le risque se gère, il ne s'évite pas.** Un agent trop prudent est pénalisé (cash dormant, loyer), un agent trop audacieux meurt vite. L'équilibre se construit avec des règles.
- **Battre le marché est difficile.** Comparer l'agent à un simple panier équipondéré est un test exigeant.
- **Les incitations ont des effets pervers.** Une récompense mal calibrée peut encourager exactement le comportement que l'on voulait éviter.
- **Concevoir un système, c'est faire des arbitrages** : entre simplicité et réalisme, entre coût de l'information et qualité de la décision.
- **Côté technique** : architecture d'une application (serveur, moteur, interface), utilisation d'API financières et d'une API d'IA, sécurité (clés stockées localement, mode réel verrouillé).

---

## Pistes pour la suite

- Comparer statistiquement des générations **avec et sans mémoire**.
- Mesurer la performance avec des indicateurs standards : rendement, volatilité, perte maximale (*max drawdown*), ratio de Sharpe.
- Tester l'effet de chaque incitation en la désactivant une à une, à la manière d'une expérience contrôlée.

---

## Essayer NOVA

Python 3.9 ou plus récent suffit, aucune bibliothèque à installer.

```bash
python nova.py
```

L'interface s'ouvre dans le navigateur sur `http://127.0.0.1:8750`. Le mode **Démo hors-ligne** (Réglages) permet de tout découvrir sans clé API ni connexion.

📖 Le mode d'emploi complet (connexions, règles détaillées, garde-fous, dépannage) est dans le **[guide d'utilisation](docs/GUIDE.md)**.

## Structure du code

```
nova.py              point d'entrée
nova/engine.py       cycle de vie : loyer, stress, XP, paliers, agents, mort
nova/brain.py        construction du contexte et appel à l'IA
nova/skills.py       outils d'aide à la décision : simulation, actualités, scanner
nova/lives.py        mémoire entre les vies, rapports et exports
nova/market.py       données de marché et marché de démonstration
nova/brokers.py      simulateur interne et connexion aux courtiers
nova/server.py       serveur web local et API JSON
web/                 interface (HTML, CSS, JavaScript, sans dépendance)
```

## Crédits

Certaines idées sont inspirées de [day-trader-skill](https://github.com/Jakeschincariol/day-trader-skill) (Jake Schincariol) et de [LLM Trading Arena](https://github.com/engrali93/llm-trading-arena) (engrali93), tous deux sous licence MIT.

Projet distribué sous [licence MIT](LICENSE).
