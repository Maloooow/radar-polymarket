# radar-polymarket

Bot en lecture seule qui surveille les paris publics de Polymarket et envoie une alerte sur Discord quand un compte mise de façon inhabituelle. Il ne parie jamais et n'a aucun portefeuille.

## Ce qu'il signale

Un pari est **suspect** quand toutes ces conditions sont réunies :

- achat d'au moins 100 $ sur une issue cotée à 20 % ou moins ;
- marché politique ou géopolitique (sport et crypto exclus) ;
- compte créé moins de 7 jours avant le pari, avec 10 paris au plus.

Alertes envoyées sur Discord :

- **Pari suspect** d'au moins 500 $, avec une note sur 10 : âge du compte (3 points), mise (3), cote (2), nombre de paris du compte (2).
- **Groupe** : 3 comptes suspects à 500 $ ou plus, ou 5 comptes suspects à 100 $ ou plus, sur la même issue en moins de 24 h.
- **Résultat** : quand un marché se termine, le bot dit combien de comptes suspects avaient raison, et tient un bilan.

- **Lien entre comptes** : quand deux comptes suspects ou plus ont reçu leur argent du même portefeuille personnel. Le bot remonte l'argent sur Polygon (nœud public gratuit `polygon-bor-rpc.publicnode.com`). Les plateformes d'échange, ponts et relais (plus de 1 000 transactions) sont ignorés, car ils financent des milliers de comptes sans rapport.

Tous les paris suspects, leurs résultats et la source de leur argent sont gardés dans `alertes.json`.

Une alerte n'est pas une preuve de délit d'initié.

## Fonctionnement

GitHub Actions lance `radar.py` toutes les 5 minutes (avec parfois du retard). L'état entre deux passages est gardé dans le cache d'Actions. Gratuit tant que le dépôt reste public.

Le lien du webhook Discord est dans le secret `DISCORD_WEBHOOK_URL` (Settings > Secrets and variables > Actions). Sans ce secret, les alertes s'affichent seulement dans les journaux d'Actions.

## Réglages

Les seuils se changent avec des variables d'environnement dans `.github/workflows/radar.yml` : `MIN_USD`, `SMALL_USD`, `MAX_PRICE`, `MAX_AGE_DAYS`, `MAX_TRADES`, `CLUSTER_MIN`, `SMALL_CLUSTER_MIN`.

## Données

API publiques de Polymarket, sans clé : `data-api.polymarket.com/v2` (paris, profils) et `gamma-api.polymarket.com` (étiquettes des marchés).
