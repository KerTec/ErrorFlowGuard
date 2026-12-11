# Backtest « ICT à la lettre » pour Pythonista

Il rejoue le script TradingView « ICT à la lettre » (v7.0) bougie de 5 min par bougie de 5 min, sur les vraies
données de Binance (ETHUSDT, BTCUSDT et SOLUSDT, 2 ans). Il compare quatre réglages :

- 24 h/24 + Tout (les réglages que tu utilises) ;
- killzones + Auto (les réglages par défaut) ;
- killzones + Tout ;
- 24 h/24 + Auto.

## Installer (une seule fois)

Colle cette ligne dans la console de Pythonista :

```python
import requests,os,runpy;p=os.path.expanduser('~/Documents/ict_backtest.py');_=open(p,'w',encoding='utf-8').write(requests.get('https://raw.githubusercontent.com/KerTec/ErrorFlowGuard/ict-backtest/ict_backtest/ict_backtest.py').text);_=runpy.run_path(p,run_name='__main__')
```

Ensuite, ouvre `ict_backtest.py` dans Pythonista et appuie sur ▶. Le script se met à jour tout seul à chaque lancement.

## Le token GitHub (pour que Claude lise le bilan)

1. Ouvre https://github.com/settings/tokens/new?scopes=public_repo&description=ict-backtest : la case `public_repo` est déjà cochée.
2. Expiration : 90 jours.
3. *Generate token*, puis copie-le (il commence par `ghp_`).
4. Lance ▶ dans Pythonista : une fenêtre s'ouvre, colle le token dedans. Il reste dans le trousseau de ton iPhone.

Colle-le seulement dans cette fenêtre, jamais dans une conversation. Ce token peut écrire dans tes dépôts publics : supprime-le sur GitHub quand tu n'en as plus besoin.

## Ce qui est envoyé sur la branche `ict-backtest`

- `ict_backtest/resultats/` : le bilan de chaque lancement (JSON).
- `ict_backtest/donnees/` : les bougies de 5 min utilisées, un fichier par semestre (renvoyé seulement s'il a changé), pour rejouer exactement les mêmes tests.

Si le token appartient à un autre compte que KerTec, tout part dans le dépôt public `ict-backtest-resultats` de ce compte.

## Réglages

Ils sont en haut du fichier : `SYMBOLES`, `JOURS`, `CAPITAL`, `RISQUE_PCT`, `ENVOYER`.

Les résultats passés ne garantissent rien pour la suite.
