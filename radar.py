#!/usr/bin/env python3
"""Radar Polymarket : signale les paris suspects sur Discord.

Lecture seule : le bot ne parie jamais et n'a aucun portefeuille.

Un pari est « suspect » quand toutes ces conditions sont réunies :
- achat d'au moins SMALL_USD $ sur une issue cotée à MAX_PRICE ou moins ;
- marché politique ou géopolitique (sport et crypto exclus) ;
- compte créé moins de MAX_AGE_DAYS jours avant le pari, avec MAX_TRADES paris au plus.

Alertes Discord :
- un pari suspect d'au moins MIN_USD $ ;
- un groupe : CLUSTER_MIN comptes suspects à MIN_USD $ ou plus, ou SMALL_CLUSTER_MIN
  comptes suspects à SMALL_USD $ ou plus, sur la même issue en 24 h ;
- le résultat, quand un marché où des paris suspects ont été vus se termine.

Les paris suspects et leurs résultats sont gardés dans HISTORY_FILE (alertes.json).
"""
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request

DATA = "https://data-api.polymarket.com/v2"
GAMMA = "https://gamma-api.polymarket.com"

MIN_USD = float(os.getenv("MIN_USD", "500"))
MAX_PRICE = float(os.getenv("MAX_PRICE", "0.20"))
MAX_AGE_DAYS = float(os.getenv("MAX_AGE_DAYS", "7"))
MAX_TRADES = int(os.getenv("MAX_TRADES", "10"))
CLUSTER_MIN = int(os.getenv("CLUSTER_MIN", "3"))
SMALL_USD = float(os.getenv("SMALL_USD", "100"))
SMALL_CLUSTER_MIN = int(os.getenv("SMALL_CLUSTER_MIN", "5"))
RESULTS_EVERY = 3600    # vérification des résultats une fois par heure
CLUSTER_WINDOW = 24 * 3600
MAX_PAGES = 60          # 500 paris par page : couvre plusieurs heures entre deux passages
FIRST_LOOKBACK = 15 * 60
OVERLAP = 120           # secondes relues à chaque passage pour ne rien rater
STATE_FILE = os.getenv("STATE_FILE", "state.json")
HISTORY_FILE = os.getenv("HISTORY_FILE", "alertes.json")
WEBHOOK = os.getenv("DISCORD_WEBHOOK_URL", "")

# Étiquettes Polymarket des marchés gardés ou écartés (l'exclusion gagne).
INCLUDE_TAGS = {
    "politics", "geopolitics", "world", "elections", "global-elections",
    "military", "military-action", "military-strikes", "middle-east",
    "foreign-policy", "world-affairs",
}
EXCLUDE_TAGS = {"sports", "crypto", "crypto-prices", "esports"}

UA = {"User-Agent": "radar-polymarket/1.0", "Accept": "application/json"}

# Liens entre comptes : on remonte l'argent des comptes suspects sur Polygon.
RPC = os.getenv("POLYGON_RPC", "https://polygon-bor-rpc.publicnode.com")
TRANSFER = "0xddf252ad1be2c89b69c2b068fc378daa952ba7f163c4a11628f55a4df523b3ef"
COLLATERAL = [  # jeton de mise de Polymarket, USDC.e, USDC
    "0xc011a7e12a19f7b1f670d46f03b03f3342e82dfb",
    "0x2791bca1f2de4661ed88a30c99a7a9449aa84174",
    "0x3c499c542cef5e3811e1192ce70d8cc03d5c3359",
]
ZERO = "0x" + "0" * 40
HUB_NONCE = 1000        # au-delà : plateforme d'échange, pont ou relais, pas une personne
MAX_LOOKUPS = 15        # recherches de source par passage


def get(url, params=None, tries=4):
    if params:
        url += "?" + urllib.parse.urlencode(params, doseq=True)
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=30) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500:
                raise
            wait = e.headers.get("Retry-After", "")
            time.sleep(float(wait) if wait.replace(".", "", 1).isdigit() else 5 * (attempt + 1))
        except urllib.error.URLError:
            time.sleep(5 * (attempt + 1))
    raise RuntimeError(f"échec après {tries} essais : {url}")


def fetch_trades(since, market=None):
    """Achats d'au moins SMALL_USD $ plus récents que `since` (du plus récent au plus ancien)."""
    params = {"limit": 500, "side": "BUY", "filterType": "CASH",
              "filterAmount": int(min(SMALL_USD, MIN_USD))}
    if market:
        params["condition"] = market
    out, cursor = [], None
    for _ in range(MAX_PAGES):
        page = get(f"{DATA}/trades", dict(params, cursor=cursor) if cursor else params)
        rows = page.get("data") or []
        out += [t for t in rows if t["timestamp"] > since]
        cursor = (page.get("pagination") or {}).get("next_cursor")
        if not rows or rows[-1]["timestamp"] <= since or not cursor:
            break
    return out


def market_info(condition_ids, cache):
    """Remplit le cache {condition_id: {"ok": bool, "event": slug}} via l'API Gamma."""
    todo = [c for c in condition_ids if c not in cache]
    for i in range(0, len(todo), 20):
        chunk = todo[i:i + 20]
        rows = get(f"{GAMMA}/markets", {"condition_ids": chunk, "include_tag": "true", "limit": 50}) or []
        # Gamma ne renvoie pas les marchés fermés sans closed=true.
        if len(rows) < len(chunk):
            rows += get(f"{GAMMA}/markets", {"condition_ids": chunk, "include_tag": "true",
                                             "closed": "true", "limit": 50}) or []
        found = {}
        for m in rows:
            tags = {t.get("slug") for t in (m.get("tags") or [])}
            events = m.get("events") or [{}]
            found[m.get("conditionId")] = {
                "ok": bool(tags & INCLUDE_TAGS) and not (tags & EXCLUDE_TAGS),
                "event": events[0].get("slug") or m.get("slug") or "",
                "seen": int(time.time()),
            }
        for c in chunk:
            cache[c] = found.get(c, {"ok": False, "event": "", "seen": int(time.time())})
    return cache


def wallet_info(wallet, cache):
    if wallet not in cache:
        try:
            d = get(f"{DATA}/user-stats", {"user": wallet}).get("data") or {}
        except Exception as e:  # un compte illisible ne doit pas bloquer le passage
            print(f"user-stats {wallet} : {e}")
            d = {}
        cache[wallet] = {"join": d.get("join_date"), "trades": d.get("trades")}
    return cache[wallet]


def rpc(method, params):
    body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params}).encode()
    req = urllib.request.Request(RPC, data=body, headers={"Content-Type": "application/json", **UA})
    for attempt in range(5):
        time.sleep(0.5)  # nœud public gratuit : rester poli
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                d = json.load(r)
            break
        except urllib.error.HTTPError as e:
            # le nœud répond 403 ou 429 par moments quand on va trop vite
            if e.code not in (403, 429) and e.code < 500 or attempt == 4:
                raise
            time.sleep(3 * (attempt + 1))
    if "error" in d:
        raise RuntimeError(d["error"])
    return d["result"]


class Chain:
    """Convertit une date en numéro de bloc Polygon (estimation)."""
    def __init__(self):
        self.latest = int(rpc("eth_blockNumber", []), 16)
        self.t_latest = int(rpc("eth_getBlockByNumber", [hex(self.latest), False])["timestamp"], 16)
        old = rpc("eth_getBlockByNumber", [hex(self.latest - 200000), False])
        self.block_time = (self.t_latest - int(old["timestamp"], 16)) / 200000

    def block_at(self, ts):
        return max(0, min(self.latest, int(self.latest - (self.t_latest - ts) / self.block_time)))


def first_incoming(addr, lo, hi, chunks=5):
    """Premier transfert de jeton de mise reçu par `addr` entre les blocs lo et hi."""
    topic = "0x" + "0" * 24 + addr[2:].lower()
    for _ in range(chunks):
        if lo > hi:
            break
        end = min(lo + 9999, hi)  # le nœud public limite à 10 000 blocs par requête
        logs = rpc("eth_getLogs", [{"fromBlock": hex(lo), "toBlock": hex(end),
                                    "address": COLLATERAL, "topics": [TRANSFER, None, topic]}])
        if logs:
            return logs[0]
        lo = end + 1
    return None


def tx_source(tx_hash, exclude):
    """Premier expéditeur de jetons dans une transaction, hors adresses exclues."""
    for x in rpc("eth_getTransactionReceipt", [tx_hash])["logs"]:
        if x["topics"] and x["topics"][0] == TRANSFER and len(x["topics"]) == 3:
            src = "0x" + x["topics"][1][-40:]
            if src not in exclude:
                return src
    return None


def funding_source(wallet, join, first_ts, chain):
    """Renvoie (adresse, "perso" | "plateforme") de l'argent d'un compte, ou (None, None)."""
    wallet = wallet.lower()
    log = first_incoming(wallet, chain.block_at(join - 3600), chain.block_at(first_ts + 120))
    if not log:
        return None, None
    src = tx_source(log["transactionHash"], {ZERO, wallet})
    if not src:
        return None, None
    code = rpc("eth_getCode", [src, "latest"])
    nonce = int(rpc("eth_getTransactionCount", [src, "latest"]), 16)
    if code != "0x" and nonce <= 5:
        # Adresse de dépôt propre au compte : on remonte d'un cran.
        block = int(log["blockNumber"], 16)
        log2 = first_incoming(src, block - 30000, block, chunks=4)
        src2 = tx_source(log2["transactionHash"], {ZERO, src}) if log2 else None
        if not src2:
            return None, None
        src = src2
        code = rpc("eth_getCode", [src, "latest"])
        nonce = int(rpc("eth_getTransactionCount", [src, "latest"]), 16)
    personal = code == "0x" and nonce <= HUB_NONCE
    return src, ("perso" if personal else "plateforme")


def link_messages(history, chain):
    """Cherche la source de l'argent des nouveaux comptes suspects et signale les sources communes."""
    entries = history.get("en_cours", []) + history.get("termines", [])
    msgs, done = [], 0
    for h in history.get("en_cours", []):
        if "source" in h or done >= MAX_LOOKUPS:
            continue
        done += 1
        try:
            st = get(f"{DATA}/user-stats", {"user": h["compte"]}).get("data") or {}
            src, kind = funding_source(h["compte"], st.get("join_date") or h["date"], h["date"], chain)
        except Exception as e:  # nœud saturé ou compte illisible : on réessaiera
            print(f"source de {h['compte']} : {e}")
            continue
        h["source"], h["type_source"] = src, kind
        if kind != "perso":
            continue
        others = {e["compte"] for e in entries
                  if e.get("source") == src and e["compte"] != h["compte"]}
        if others:
            msgs.append(
                f"🔗 **Lien entre comptes** : {len(others) + 1} comptes suspects ont reçu leur argent "
                f"du même portefeuille.\n"
                f"Dernier en date : mise de {h['mise']:,.0f} $ sur « {h['issue']} », {h['titre']}\n"
                f"Source : https://polygonscan.com/address/{src}"
            )
    return msgs


def note(age, usd, price, trades):
    """Note de suspicion sur 10 : âge du compte (3), mise (3), cote (2), nombre de paris (2)."""
    n = 3 if age < 3600 else 2 if age < 86400 else 1
    n += 3 if usd >= 5000 else 2 if usd >= 1000 else 1 if usd >= 500 else 0
    n += 2 if price <= 0.05 else 1 if price <= 0.12 else 0
    n += 2 if trades <= 1 else 1 if trades <= 3 else 0
    return n


def human_age(seconds):
    h = seconds / 3600
    return f"{h:.0f} h" if h < 48 else f"{h / 24:.0f} jours"


def scan(trades, state, history, now):
    """Renvoie les messages d'alerte ; met à jour `state` et `history`."""
    markets = state.setdefault("markets", {})
    alerted = state.setdefault("alerted", {})
    clusters = state.setdefault("clusters", {})
    opened = history.setdefault("en_cours", [])
    wallets = {}
    msgs = []

    cands = [t for t in trades
             if t.get("side") == "BUY" and 0 < t["price"] <= MAX_PRICE
             and t["size"] * t["price"] >= min(SMALL_USD, MIN_USD)]
    market_info({t["condition_id"] for t in cands}, markets)

    for t in sorted(cands, key=lambda x: x["timestamp"]):
        m = markets.get(t["condition_id"], {})
        if not m.get("ok"):
            continue
        key = f'{t["transaction_hash"]}|{t["token_id"]}|{t["proxy_wallet"]}'
        if key in alerted:
            continue
        w = wallet_info(t["proxy_wallet"], wallets)
        if not w["join"] or w["trades"] is None:
            continue
        age = t["timestamp"] - w["join"]
        if age > MAX_AGE_DAYS * 86400 or w["trades"] > MAX_TRADES:
            continue

        usd = t["size"] * t["price"]
        score = note(age, usd, t["price"], w["trades"])
        alerted[key] = t["timestamp"]
        link = f"https://polymarket.com/event/{m.get('event', '')}"

        # Historique pour vérifier plus tard si le compte avait raison.
        h = next((h for h in opened if h["marche"] == t["condition_id"]
                  and h["issue"] == t["outcome"] and h["compte"] == t["proxy_wallet"]), None)
        if h:
            h["mise"] = round(h["mise"] + usd, 2)
            h["note"] = max(h["note"], score)
        else:
            opened.append({"marche": t["condition_id"], "titre": t["title"], "issue": t["outcome"],
                           "compte": t["proxy_wallet"], "mise": round(usd, 2),
                           "cote": round(t["price"], 4), "note": score, "date": t["timestamp"]})

        if usd >= MIN_USD:
            msgs.append(
                f"🚨 **Pari suspect : {score}/10**\n"
                f"**{t['title']}**\n"
                f"Issue : {t['outcome']} cotée à {t['price'] * 100:.0f} %\n"
                f"Mise : {usd:,.0f} $ (gain possible : {t['size']:,.0f} $)\n"
                f"Compte : {t.get('pseudonym') or 'anonyme'}, créé {human_age(age)} avant ce pari, "
                f"{w['trades']} pari(s) au total\n"
                f"Portefeuille : https://polygonscan.com/address/{t['proxy_wallet']}\n"
                f"Marché : {link}"
            )

        ck = f"{t['condition_id']}|{t['outcome']}"
        c = clusters.setdefault(ck, {"wallets": {}, "last_alert": 0})
        prev = c["wallets"].get(t["proxy_wallet"], [t["timestamp"], 0, 0])
        c["wallets"][t["proxy_wallet"]] = [t["timestamp"], prev[1] + usd, prev[2] + t["size"]]
        recent = {k: v for k, v in c["wallets"].items() if t["timestamp"] - v[0] <= CLUSTER_WINDOW}
        big = sum(1 for v in recent.values() if v[1] >= MIN_USD)
        if ((big >= CLUSTER_MIN or len(recent) >= SMALL_CLUSTER_MIN)
                and t["timestamp"] - c["last_alert"] > CLUSTER_WINDOW):
            c["last_alert"] = t["timestamp"]
            msgs.append(
                f"🔥 **{len(recent)} comptes neufs** misent sur « {t['outcome']} » en moins de 24 h\n"
                f"**{t['title']}**\n"
                f"Cote actuelle : {t['price'] * 100:.0f} %\n"
                f"Total misé : {sum(v[1] for v in recent.values()):,.0f} $ "
                f"(gain possible : {sum(v[2] for v in recent.values()):,.0f} $)\n"
                f"Marché : {link}"
            )

    # Ménage : on oublie ce qui est vieux pour garder un petit fichier d'état.
    for k in [k for k, ts in alerted.items() if now - ts > 3 * 86400]:
        del alerted[k]
    for ck in list(clusters):
        c = clusters[ck]
        c["wallets"] = {k: v for k, v in c["wallets"].items() if now - v[0] <= CLUSTER_WINDOW}
        if not c["wallets"] and now - c["last_alert"] > CLUSTER_WINDOW:
            del clusters[ck]
    for k in [k for k, v in markets.items() if now - v.get("seen", 0) > 30 * 86400]:
        del markets[k]
    return msgs


def check_results(history):
    """Cherche les marchés terminés et note si les comptes suspects avaient raison."""
    opened = history.setdefault("en_cours", [])
    cids = sorted({h["marche"] for h in opened})
    winners = {}
    for i in range(0, len(cids), 20):
        rows = get(f"{GAMMA}/markets", {"condition_ids": cids[i:i + 20], "closed": "true", "limit": 50}) or []
        for m in rows:
            try:
                outs = json.loads(m.get("outcomes") or "[]")
                prices = [float(x) for x in json.loads(m.get("outcomePrices") or "[]")]
            except (ValueError, TypeError):
                continue
            if m.get("umaResolutionStatus") == "resolved" and prices and max(prices) >= 0.99:
                winners[m["conditionId"]] = outs[prices.index(max(prices))]

    score = history.setdefault("bilan", {"gagnants": 0, "perdants": 0})
    done = history.setdefault("termines", [])
    still, by_market = [], {}
    for h in opened:
        win = winners.get(h["marche"])
        if win is None:
            still.append(h)
            continue
        h["gagnant"] = win
        h["juste"] = (win == h["issue"])
        score["gagnants" if h["juste"] else "perdants"] += 1
        done.append(h)
        by_market.setdefault(h["marche"], []).append(h)
    history["en_cours"] = still
    history["termines"] = done[-1000:]

    msgs = []
    for hs in by_market.values():
        ok = sum(h["juste"] for h in hs)
        msgs.append(
            f"📊 **Résultat** : « {hs[0]['titre']} » s'est terminé sur **{hs[0]['gagnant']}**.\n"
            f"{ok} compte(s) suspect(s) sur {len(hs)} avaient raison."
        )
    if by_market:
        total = score["gagnants"] + score["perdants"]
        msgs.append(f"Bilan depuis le début : {score['gagnants']} pari(s) suspect(s) gagnant(s) "
                    f"sur {total} ({100 * score['gagnants'] / total:.0f} %).")
    return msgs


def load(path):
    try:
        with open(path) as f:
            return json.load(f)
    except (FileNotFoundError, json.JSONDecodeError):
        return {}


def save(path, data, **kw):
    with open(path, "w") as f:
        json.dump(data, f, ensure_ascii=False, **kw)


def send(msgs):
    for text in msgs:
        if not WEBHOOK:
            print(text, end="\n\n")
            continue
        body = json.dumps({"content": text[:1990], "username": "Radar Polymarket"}).encode()
        req = urllib.request.Request(WEBHOOK, data=body, method="POST",
                                     headers={"Content-Type": "application/json", "User-Agent": UA["User-Agent"]})
        try:
            urllib.request.urlopen(req, timeout=30).close()
        except urllib.error.HTTPError as e:
            print(f"Discord a refusé l'alerte ({e.code})")
        time.sleep(1.5)  # Discord limite à 30 messages par minute


def main():
    state = load(STATE_FILE)
    history = load(HISTORY_FILE)
    now = int(time.time())
    since = state.get("last_ts", now - FIRST_LOOKBACK) - OVERLAP
    trades = fetch_trades(since)
    msgs = scan(trades, state, history, now)
    if any("source" not in h for h in history.get("en_cours", [])):
        try:
            msgs += link_messages(history, Chain())
        except Exception as e:  # les liens ne doivent pas bloquer les alertes
            print(f"liens entre comptes : {e}")
    if now - state.get("results_ts", 0) >= RESULTS_EVERY:
        state["results_ts"] = now
        try:
            msgs += check_results(history)
        except Exception as e:  # la vérification ne doit pas bloquer les alertes
            print(f"vérification des résultats : {e}")
    if WEBHOOK and not state.get("hello"):
        # Premier passage avec Discord branché : message de confirmation.
        msgs.insert(0, "✅ Radar Polymarket branché. Les paris suspects arriveront ici.")
        state["hello"] = True
    if trades:
        state["last_ts"] = max(state.get("last_ts", 0), max(t["timestamp"] for t in trades))
    else:
        state.setdefault("last_ts", now - OVERLAP)
    save(STATE_FILE, state)
    save(HISTORY_FILE, history, indent=1)
    print(f"{len(trades)} paris lus, {len(msgs)} message(s)")
    send(msgs)


if __name__ == "__main__":
    main()
