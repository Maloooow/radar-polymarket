# radar-polymarket

Bot en lecture seule qui surveille les paris publics de Polymarket et envoie une alerte sur Discord quand un compte mise de façon inhabituelle. Il ne parie jamais et n'a aucun portefeuille.

## Ce qu'il signale

Un pari est signalé quand toutes ces conditions sont réunies :

- achat d'au moins 500 $ sur une issue cotée à 20 % ou moins ;
- marché politique ou géopolitique (sport et crypto exclus) ;
- compte créé moins de 7 jours avant le pari, avec 10 paris au plus.

Une alerte renforcée part quand 3 comptes neufs ou plus misent sur la même issue en moins de 24 h.

Une alerte n'est pas une preuve de délit d'initié.

## Fonctionnement

GitHub Actions lance `radar.py` toutes les 5 minutes (avec parfois du retard). L'état entre deux passages est gardé dans le cache d'Actions. Gratuit tant que le dépôt reste public.

Le lien du webhook Discord est dans le secret `DISCORD_WEBHOOK_URL` (Settings > Secrets and variables > Actions). Sans ce secret, les alertes s'affichent seulement dans les journaux d'Actions.

## Réglages

Les seuils se changent avec des variables d'environnement dans `.github/workflows/radar.yml` : `MIN_USD`, `MAX_PRICE`, `MAX_AGE_DAYS`, `MAX_TRADES`, `CLUSTER_MIN`.

## Données

API publiques de Polymarket, sans clé : `data-api.polymarket.com/v2` (paris, profils) et `gamma-api.polymarket.com` (étiquettes des marchés).
