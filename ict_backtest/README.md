# Backtest « ICT à la lettre » pour Pythonista

Il rejoue le script TradingView « ICT à la lettre » (v7.0) bougie de 5 min par bougie de 5 min, sur les vraies
données de Binance (ETHUSDT et BTCUSDT, 180 jours). Il compare quatre réglages :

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

1. Ouvre https://github.com/settings/personal-access-tokens/new
2. Nom : `ict-backtest`. Expiration : 90 jours.
3. Repository access : *Only select repositories*, puis **ErrorFlowGuard**.
4. Permissions → Repository permissions → **Contents : Read and write**.
5. *Generate token*, puis copie-le.
6. Au premier lancement, Pythonista ouvre une fenêtre : colle le token dedans. Il reste dans le trousseau de ton iPhone.

Colle-le seulement dans cette fenêtre, jamais dans une conversation.

## Ce qui est envoyé sur la branche `ict-backtest`

- `ict_backtest/resultats/` : le bilan de chaque lancement (JSON).
- `ict_backtest/donnees/` : les bougies de 5 min utilisées (au plus tous les 2 jours), pour rejouer exactement les mêmes tests.

## Réglages

Ils sont en haut du fichier : `SYMBOLES`, `JOURS`, `CAPITAL`, `RISQUE_PCT`, `ENVOYER`.

Les résultats passés ne garantissent rien pour la suite.
